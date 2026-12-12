"""Account-local conversation and profile directory built from TDLib updates."""

from __future__ import annotations

from dataclasses import replace

from .chat_mute import chat_is_muted, raw_chat_is_muted
from .forum_topics import forum_topic_preview, usable_topic
from .membership_messages import membership_user_ids
from .models import ChatKey, ChatPreview, chat_from_td, forum_topic_id, is_channel_chat, sort_chats
from .profiles import Profile, public_username, user_last_seen, user_online_until, user_profile
from .requests import chat_list


_ADMIN_STATUSES = ("chatMemberStatusCreator", "chatMemberStatusAdministrator")


def group_status(group):
    """The type of this account's status in a group or channel."""
    return (group.get("status") or {}).get("@type")


class TelegramDirectoryMixin:
    def _init_directory(self):
        self._chats = {}
        self._user_types = {}
        self._bots_with_topics = {}
        self._users = {}
        self.membership_name_revision = 0
        self._basic_groups = {}
        self._supergroups = {}
        self._supergroup_member_access = {}
        self._forum_topics = {}
        # TDLib's own count of unread chats, by the type of the chat list.
        self._unread_chat_totals = {}
        self.own_user_id = None
        # Every emoji Telegram accepts as a reaction (updateActiveEmojiReactions).
        self.active_emoji_reactions = ()
        # Chat types whose default is muted now, and those TDLib has told (chat_mute.py).
        self._muted_scopes = self._known_scopes = frozenset()
        self._blocked = set()  # chats on the block list (block_list.py)

    @staticmethod
    def _telegram_position(raw, chat_list_type):
        return next((position for position in raw.get("positions") or ()
                     if position.get("list") == chat_list_type and int(position.get("order") or 0) > 0), None)

    def _is_hidden(self, raw):
        """The chat of a person or bot this account has blocked, who is only
        in the window of the blocked people (panel_blocked_people.py)."""
        return raw.get("id") in self._blocked and (raw.get("type") or {}).get("@type") == "chatTypePrivate"

    def _position(self, raw, chat_list_type):
        """Where the chat stands in a list of WinZapp's, if it is there."""
        return None if self._is_hidden(raw) else self._telegram_position(raw, chat_list_type)

    def _has_position(self, raw, archived):
        return self._position(raw, chat_list(archived)) is not None

    def _group(self, kind):
        if kind.get("@type") == "chatTypeBasicGroup":
            return self._basic_groups.get(kind.get("basic_group_id"))
        return self._supergroups.get(kind.get("supergroup_id"))

    def _listed_kind(self, kind, group):
        match kind.get("@type"):
            case "chatTypePrivate":
                return self._user_types.get(kind.get("user_id")) in ("userTypeRegular", "userTypeBot")
            case "chatTypeBasicGroup":
                return group is None or group.get("is_active", True)
            case "chatTypeSupergroup":
                return group is not None and not group.get("is_direct_messages_group")
            case _:
                return False

    def _is_channel(self, raw):
        kind = raw.get("type") or {}
        return is_channel_chat(kind, self._group(kind))

    def _in_shared_list(self, kind, show_channels):
        """Use the same channel visibility as the account's normal chat list."""
        group = self._group(kind)
        return self._listed_kind(kind, group) and (show_channels or not is_channel_chat(kind, group))

    def _display_title(self, raw):
        title = str(raw.get("title") or "").strip()
        kind = raw.get("type") or {}
        if not title and kind.get("@type") == "chatTypePrivate":
            title = self._user_display_name(kind.get("user_id"))
        return title

    def _user_display_name(self, user_id):
        profile = self._users.get(user_id)
        return profile.display_name if profile else ""

    def _chat_preview(self, raw, archived):
        """Called under the directory lock."""
        kind = raw.get("type") or {}
        group = self._group(kind)
        if not self._listed_kind(kind, group):
            return None
        preview = chat_from_td(raw, self.account_id, group=group, archived=archived,
                               muted_scopes=self._muted_scopes)
        if kind.get("@type") == "chatTypePrivate":
            if not preview.title.strip():
                preview = replace(preview, title=self._display_title(raw))
            user_id = kind.get("user_id")
            preview = replace(preview, is_blocked=user_id in self._blocked, can_block=self._can_block(user_id))
            if self._user_types.get(user_id) == "userTypeBot":
                return replace(preview, is_bot=True, is_forum=user_id in self._bots_with_topics,
                               can_create_topic=self._bots_with_topics.get(user_id, False))
            if user_id == self.own_user_id:
                # TDLib cannot mute Saved Messages, whatever their type's default says.
                return replace(preview, is_self=True, is_muted=False)
        return preview

    def combined_chat_entries(self, *, show_channels=False):
        """List metadata for the shared view, without parsing message previews."""
        with self._lock:
            entries = []
            main_list = chat_list()
            for raw in self._chats.values():
                kind = raw.get("type") or {}
                position = self._position(raw, main_list)
                if position is not None and self._in_shared_list(kind, show_channels):
                    entries.append((raw["id"], self._display_title(raw),
                                    int((raw.get("last_message") or {}).get("date") or 0),
                                    max(0, int(raw.get("unread_count") or 0)),
                                    int(position["order"]) if position.get("is_pinned") else None,
                                    bool(raw.get("is_marked_as_unread"))))
            return entries

    def unread_chats(self, *, channels=False) -> list[tuple[str, int, bool, bool]]:
        """Title, unread messages, whether archived and whether muted, of each
        conversation with unread messages, the latest first."""
        with self._lock:
            unread = []
            for raw in self._chats.values():
                count = raw.get("unread_count") or 0
                position = self._position(raw, chat_list()) or self._position(raw, chat_list(True))
                kind = raw.get("type") or {}
                if count > 0 and position is not None and self._in_shared_list(kind, channels):
                    unread.append((int(position["order"]), (
                        self._display_title(raw), count, not self._has_position(raw, False),
                        raw_chat_is_muted(raw, self._is_channel(raw), self._muted_scopes))))
            return [chat for _, chat in sorted(unread, key=lambda item: -item[0])]

    def unread_chat_count(self) -> int:
        """Unread chats in the main list and the archive, channels included.
        TDLib counts the chats it has not loaded here too."""
        count = 0
        with self._lock:
            unread = [raw for raw in self._chats.values() if raw.get("unread_count") or raw.get("is_marked_as_unread")]
            for archived in (False, True):
                listed = chat_list(archived)
                known = [raw for raw in unread if self._telegram_position(raw, listed)]
                count += max(self._unread_chat_totals.get(listed["@type"], 0), len(known))
                count -= sum(map(self._is_hidden, known))
        return count

    def _store_unread_chat_total(self, update):
        kind = (update.get("chat_list") or {}).get("@type")
        with self._lock:
            self._unread_chat_totals[kind] = int(update.get("unread_count") or 0)

    def _marked_unread_keys(self):
        with self._lock:
            return tuple(ChatKey("telegram", self.account_id, chat_id) for chat_id, raw in self._chats.items()
                         if raw.get("is_marked_as_unread"))

    def muted_chat_ids(self) -> frozenset:
        """The chats muted now, for the shared list's rows. Saved Messages
        are never muted: TDLib refuses to change them."""
        own = self.own_user_id
        with self._lock:
            return frozenset(chat_id for chat_id, raw in self._chats.items()
                             if raw_chat_is_muted(raw, self._is_channel(raw), self._muted_scopes)
                             and not (own is not None and (raw.get("type") or {}).get("user_id") == own))

    def topic_is_loaded(self, key: ChatKey) -> bool:
        with self._lock:
            return (key.chat_id, key.topic_id) in self._forum_topics

    def chat_is_muted(self, chat: ChatPreview) -> bool:
        """A forum topic may have a mute of its own."""
        with self._lock:
            topic = self._forum_topics.get((chat.key.chat_id, chat.key.topic_id)) or {}
        return chat_is_muted(topic.get("notification_settings"), chat.is_muted)

    def combined_chat_preview(self, key: ChatKey, known_revision, *, show_channels=False):
        self._check_account(key)
        with self._lock:
            raw = self._chats.get(key.chat_id)
            if raw is None or not self._has_position(raw, False):
                return None, None
            kind = raw.get("type") or {}
            if not self._in_shared_list(kind, show_channels):
                return None, None
            last = raw.get("last_message") or {}
            sender = last.get("sender_id") or {}
            revision = (last.get("id"), id(raw.get("last_message")), id(last.get("content")),
                        last.get("edit_date"), raw.get("last_read_outbox_message_id"),
                        id(self._users.get(sender.get("user_id"))),
                        (self._chats.get(sender.get("chat_id")) or {}).get("title"), self.own_user_id,
                        self._display_title(raw),
                        tuple(self._user_display_name(user_id) for user_id in membership_user_ids(last)))
            if revision == known_revision:
                return revision, None
            return revision, self._chat_preview(raw, False)

    def _remember_last_message_edit(self, update):
        with self._lock:
            chat = self._chats.get(update.get("chat_id"))
            last = chat.get("last_message") if chat is not None else None
            if not last or last.get("id") != update.get("message_id"):
                return False
            if update.get("@type") == "updateMessageContent":
                chat["last_message"] = {**last, "content": update.get("new_content") or {}}
            else:
                chat["last_message"] = {**last, "edit_date": update.get("edit_date", 0),
                                        "reply_markup": update.get("reply_markup")}
            return True

    def chats(self, *, archived=False, channels=None) -> list[ChatPreview]:
        """*channels* selects only the channels (True) or leaves them out (False)."""
        with self._lock:
            visible = [preview for raw in self._chats.values() if self._has_position(raw, archived)
                       and (channels is None or self._is_channel(raw) is channels)
                       and (preview := self._chat_preview(raw, archived)) is not None]
        return sort_chats(visible)

    def chat(self, key: ChatKey) -> ChatPreview | None:
        self._check_account(key)
        with self._lock:
            raw = self._chats.get(key.chat_id)
            preview = self._chat_preview(raw, self._has_position(raw, True)) if raw is not None else None
            if preview is None or key.topic_id is None:
                return preview
            return forum_topic_preview(preview, self._forum_topics.get((key.chat_id, key.topic_id), {}))

    def remember_forum_topics(self, key: ChatKey, topics):
        self._check_account(key)
        visible = []
        with self._lock:
            for topic in topics:
                info = topic.get("info") or {}
                topic_id = info.get("forum_topic_id")
                if info.get("chat_id") == key.chat_id and type(topic_id) is int and 1 <= topic_id < 2**31:
                    self._forum_topics[(key.chat_id, topic_id)] = topic
                    if usable_topic(info, key.chat_id):
                        visible.append(ChatKey("telegram", self.account_id, key.chat_id, topic_id))
        return visible

    def _remember_latest_topic_message(self, message):
        if not message or not (topic_id := forum_topic_id(message)) or message.get("sending_state"):
            return
        key = message.get("chat_id"), topic_id
        with self._lock:
            if (topic := self._forum_topics.get(key)) is not None:
                previous = topic.get("last_message") or {}
                if message.get("date", 0) >= previous.get("date", 0) and message.get("id", 0) >= previous.get("id", 0):
                    topic["last_message"] = message

    def _update_topic_info(self, info):
        topic, chat_id = info.get("forum_topic_id"), info.get("chat_id")
        with self._lock:
            previous = self._forum_topics.get((chat_id, topic))
            visible = usable_topic(info, chat_id)
            if previous is None:
                return False, visible
            was_visible = usable_topic(previous["info"], chat_id)
            previous["info"] = info
            return True, was_visible != visible

    def _update_topic_state(self, fields):
        key = fields.get("chat_id"), fields.get("forum_topic_id")
        with self._lock:
            stored = self._forum_topics.get(key)
            if stored is None:
                return False
            for name in ("last_read_inbox_message_id", "last_read_outbox_message_id", "is_pinned",
                         "notification_settings"):
                if name in fields:
                    stored[name] = fields[name]
            return True

    def remember_chat(self, raw: dict) -> ChatPreview | None:
        if raw.get("@type") != "chat" or not isinstance(raw.get("id"), int) or not raw["id"]:
            return None
        with self._lock:
            current = self._chats.setdefault(raw["id"], raw)
            return self._chat_preview(current, self._has_position(current, True))

    def user_type(self, user_id):
        with self._lock:
            return self._user_types.get(user_id)

    def is_regular_user(self, user_id):
        return self.user_type(user_id) == "userTypeRegular"

    def _store_presence(self, user_id, status):
        until = user_online_until(status)
        last_seen = user_last_seen(status)
        with self._lock:
            previous = self._users.get(user_id)
            if previous is None or (previous.online_until, previous.last_seen) == (until, last_seen):
                return False
            self._users[user_id] = replace(previous, online_until=until, last_seen=last_seen)
            return True

    def user_identity(self, user_id) -> Profile | None:
        with self._lock:
            return self._users.get(user_id)

    def contact_identities(self, user_ids) -> tuple[Profile, ...]:
        with self._lock:
            return tuple(self._users[user_id] for user_id in user_ids if user_id in self._users
                         and self._users[user_id].title and self._user_types.get(user_id) == "userTypeRegular"
                         and user_id not in self._blocked)

    def chat_identity(self, key: ChatKey) -> Profile | None:
        self._check_account(key)
        with self._lock:
            return self._identity_for_chat(key.chat_id)

    def _identity_for_chat(self, chat_id) -> Profile | None:
        raw = self._chats.get(chat_id)
        if raw is None:
            return None
        kind = raw.get("type") or {}
        title = raw.get("title") or ""
        if kind.get("@type") == "chatTypePrivate":
            return self._users.get(kind.get("user_id"), Profile(title=title))
        group = self._group(kind) or {}
        channel = is_channel_chat(kind, group)
        return Profile(title=title, username=public_username(group), is_channel=channel,
                       is_group=not channel and kind.get("@type") in ("chatTypeBasicGroup", "chatTypeSupergroup"))

    def channel_records(self, key: ChatKey):
        """Copies of the chat and its supergroup as TDLib last described them."""
        self._check_account(key)
        with self._lock:
            raw = self._chats.get(key.chat_id) or {}
            return dict(raw), dict(self._group(raw.get("type") or {}) or {})

    def group_reference(self, key: ChatKey):
        self._check_account(key)
        with self._lock:
            raw = self._chats.get(key.chat_id) or {}
            kind = raw.get("type") or {}
            if kind.get("@type") == "chatTypeBasicGroup":
                return "basic_group", kind.get("basic_group_id")
            if kind.get("@type") == "chatTypeSupergroup":
                return "supergroup", kind.get("supergroup_id")
            return "", None

    def remember_group_member_access(self, group_id, can_get_members):
        if isinstance(group_id, int) and isinstance(can_get_members, bool):
            with self._lock:
                self._supergroup_member_access[group_id] = can_get_members

    def can_view_group_members(self, key: ChatKey) -> bool:
        kind, group_id = self.group_reference(key)
        if kind == "basic_group":
            return bool(group_id)
        with self._lock:
            group = self._supergroups.get(group_id) or {}
            if group.get("is_channel") and group_status(group) not in _ADMIN_STATUSES:
                return False  # only a channel's admins see its followers
            return bool(group_id and self._supergroup_member_access.get(group_id, True))

    def sender_identity(self, message) -> Profile | None:
        self._check_account(message.key)
        with self._lock:
            if message.sender_is_chat:
                return self._identity_for_chat(message.sender_id)
            return self._users.get(message.sender_id)

    def sender_name(self, message) -> str:
        identity = self.sender_identity(message)
        return identity.title if identity else ""

    def member_identity(self, sender: dict) -> Profile | None:
        with self._lock:
            if sender.get("@type") == "messageSenderChat":
                return self._identity_for_chat(sender.get("chat_id"))
            return self._users.get(sender.get("user_id"))

    def member_name(self, sender: dict) -> str:
        identity = self.member_identity(sender)
        return identity.title if identity else ""

    def _store_user(self, user):
        user_id = user.get("id")
        if not isinstance(user_id, int):
            return False
        profile = user_profile(user)
        flags = user.get("type") or {}
        user_type = flags.get("@type", "")
        has_bot_topics = user_type == "userTypeBot" and bool(flags.get("has_topics"))
        allows_topics = bool(flags.get("allows_users_to_create_topics")) if has_bot_topics else None
        with self._lock:
            changed = (self._users.get(user_id) != profile or self._user_types.get(user_id) != user_type
                       or self._bots_with_topics.get(user_id) != allows_topics)
            name_changed = self._user_display_name(user_id) != profile.display_name
            if name_changed:
                self.membership_name_revision += 1
            self._users[user_id] = profile
            self._user_types[user_id] = user_type
            if has_bot_topics:
                self._bots_with_topics[user_id] = allows_topics
            else:
                self._bots_with_topics.pop(user_id, None)
            return name_changed or changed and any((chat.get("type") or {}).get("user_id") == user_id
                                   for chat in self._chats.values())

    def _store_group(self, group, *, basic):
        group_id = group.get("id")
        if not isinstance(group_id, int):
            return False
        with self._lock:
            directory = self._basic_groups if basic else self._supergroups
            previous = directory.get(group_id)
            directory[group_id] = group
            if not basic and previous is not None and group_status(previous) != group_status(group):
                # What Telegram answered about its people holds no longer.
                self._supergroup_member_access.pop(group_id, None)
            return previous != group
