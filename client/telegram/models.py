"""Small, provider-qualified values passed from TDLib to the UI."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .bot_buttons import BotButton, message_bot_buttons
from .call_history import CallRecord, call_record
from .channel_info import can_change_channel_info
from .chat_mute import raw_chat_is_muted
from .membership_messages import membership_user_ids
from .message_kinds import checklist_text, message_name
from .message_links import message_links
from .polls import Poll, poll_from_td
from .reactions import ReactionDetail, reaction_fields
from .rich_text import rich_text


@dataclass(frozen=True, slots=True)
class ChatKey:
    provider: str
    account_id: str
    chat_id: int | str
    topic_id: int | None = None

    def __post_init__(self) -> None:
        if self.provider not in ("whatsapp", "telegram"):
            raise ValueError("unsupported provider")
        if not self.account_id:
            raise ValueError("account_id is required")
        if self.provider == "telegram":
            if not isinstance(self.chat_id, int) or isinstance(self.chat_id, bool):
                raise ValueError("Telegram chat_id must be an integer")
            if self.chat_id == 0:
                raise ValueError("Telegram chat_id cannot be zero")
            if self.topic_id is not None and (type(self.topic_id) is not int or not 1 <= self.topic_id < 2**31):
                raise ValueError("invalid Telegram forum topic")
        elif not isinstance(self.chat_id, str) or not self.chat_id:
            raise ValueError("WhatsApp chat_id must be a JID")


@dataclass(frozen=True, slots=True)
class ExternalReply:
    chat: ChatKey
    message_id: int


@dataclass(frozen=True, slots=True)
class ChatPreview:
    key: ChatKey
    title: str
    last_message: str
    last_activity: int
    unread_count: int
    can_send: bool
    kind: str
    can_send_voice: bool = False
    can_send_documents: bool = False
    last_read_inbox_id: int = 0
    last_read_outbox_id: int = 0
    last_preview: MessagePreview | None = None
    member_chat: bool = False
    can_invite: bool = False
    is_pinned: bool = False
    is_marked_as_unread: bool = False
    archived: bool = False
    protected: bool = False
    # The owner, or an admin allowed to change its info, edits a channel.
    can_edit_channel: bool = False
    position: int = 0
    media_permissions: frozenset[str] = frozenset()
    can_join: bool = False
    is_forum: bool = False
    topic_name: str = ""
    is_bot: bool = False
    is_self: bool = False
    can_create_topic: bool = False
    can_delete_for_self: bool = False
    is_channel: bool = False
    is_owner: bool = False
    # Muted now, by its own setting or its chat type's default (chat_mute.py).
    is_muted: bool = False
    # A private chat's person (block_list.py).
    is_blocked: bool = False
    can_block: bool = False

    @property
    def is_group(self) -> bool:
        return self.kind in ("chatTypeBasicGroup", "chatTypeSupergroup") and not self.is_channel

    @property
    def has_membership(self) -> bool:
        """Joined and left, or followed and unfollowed."""
        return self.is_group or self.is_channel

    @property
    def can_leave(self) -> bool:
        return self.has_membership and self.member_chat and not (self.is_channel and self.is_owner)

    @property
    def shows_ads(self) -> bool:
        """Telegram requires its sponsored messages in channels and bot chats."""
        return self.is_bot or self.is_channel

    def accessible_label(self, *, unnamed_label: str, unread_label: str,
                         service_label: str = "") -> str:
        """The caller supplies localized words; model IDs never reach speech."""
        title = self.title.strip() or unnamed_label
        parts = [title]
        if self.unread_count:
            parts.append(unread_label.format(count=self.unread_count))
        if self.last_message:
            parts.append(self.last_message)
        if service_label:
            parts.append(service_label)
        return ", ".join(parts)


@dataclass(frozen=True, slots=True)
class MessagePreview:
    key: ChatKey
    message_id: int
    text: str
    date: int
    is_outgoing: bool
    kind: str
    can_reply: bool
    file_id: int | None = None
    media_name: str = ""
    reactions: tuple[tuple[str, int], ...] = ()
    sender_id: int | None = None
    sender_is_chat: bool = False
    duration: int | None = None
    send_state: str = ""
    send_retry: bool = False  # A failed send TDLib can repeat (resendMessages).
    edited: bool = False
    reply_to_message_id: int | None = None
    can_save: bool = True
    is_pinned: bool = False
    forwarded: bool = False
    forward_author: str = ""
    links: tuple[str, ...] = ()
    bot_buttons: tuple[BotButton, ...] = ()
    played: bool = False
    call: CallRecord | None = None
    mime_type: str = ""
    # TDLib's lasting name of the file (remote.unique_id): a new one when the media is replaced.
    file_unique_id: str = ""
    membership_user_ids: tuple[int, ...] = ()
    chosen_reactions: tuple[str, ...] = ()
    reaction_details: tuple[ReactionDetail, ...] = ()
    can_list_reactions: bool = False
    reaction_tags: bool = False
    unread_reactions: tuple[tuple[str, tuple[str, int]], ...] = ()
    content_detail: str = ""
    via_bot_id: int | None = None
    location: tuple[float, float] | None = None  # Latitude and longitude.
    contact_user_id: int | None = None
    contact_phone: str = ""
    poll: Poll | None = None
    content_label: str = ""  # The string that names a kind of message_kinds.py.
    reply_quote: str = ""  # The part of a message this one answers that its author chose.
    reply_source: MessagePreview | None = None  # The message of another chat or topic that this one answers.
    reply_author: str = ""  # Its author, where Telegram tells the name only.
    link_preview: tuple[str, str] = ("", "")  # The title and description of the page the text links to.
    # A still sticker's picture (WEBP), for the AI description: not a file to save or copy.
    sticker_file_id: int | None = None


SENDING_FAILED = "messageSendingStateFailed"


def is_failed(message) -> bool:
    """An own message TDLib could not send: it stays on this device only."""
    return bool(message is not None and message.is_outgoing and message.send_state == SENDING_FAILED)


def emoji_choices(reactions: dict) -> list[str]:
    """List the ordinary reactions from TDLib in order, without duplicates."""
    if reactions.get("unavailability_reason"):
        return []
    choices = {}
    for section in ("top_reactions", "recent_reactions", "popular_reactions"):
        for reaction in reactions.get(section) or []:
            kind = reaction.get("type") or {}
            if kind.get("@type") == "reactionTypeEmoji" and not reaction.get("needs_premium"):
                emoji = kind.get("emoji")
                if isinstance(emoji, str) and emoji.strip():
                    choices[emoji] = None
    return list(choices)


def sort_chats(chats: list[ChatPreview]) -> list[ChatPreview]:
    """Keep identical contact names separate, with deterministic tie breaking."""
    return sorted(
        chats,
        key=lambda c: (
            not c.is_pinned,
            -c.position if c.is_pinned else 0,
            -c.last_activity,
            c.key.provider,
            c.key.account_id,
            str(c.key.chat_id),
            c.key.topic_id or 0,
        ),
    )


def is_channel_chat(kind: dict, group: dict | None) -> bool:
    return kind.get("@type") == "chatTypeSupergroup" and bool(kind.get("is_channel") or (group or {}).get("is_channel"))


def chat_from_td(raw: dict, account_id: str, *, group=None, archived=False,
                 muted_scopes=frozenset()) -> ChatPreview:
    chat_id = raw.get("id")
    key = ChatKey("telegram", account_id, chat_id)
    last = raw.get("last_message") or {}
    content = last.get("content") or {}
    text = content.get("text") or {}
    last_text = text.get("text", "") if content.get("@type") == "messageText" else ""
    kind = (raw.get("type") or {}).get("@type", "")
    permissions = raw.get("permissions") or {}
    status = (group or {}).get("status") or {}
    role = status.get("@type", "")
    admin = role in ("chatMemberStatusCreator", "chatMemberStatusAdministrator")
    member = role in ("chatMemberStatusAdministrator", "chatMemberStatusMember") or (
        role in ("chatMemberStatusCreator", "chatMemberStatusRestricted") and bool(status.get("is_member")))
    is_channel = is_channel_chat(raw.get("type") or {}, group)
    if role == "chatMemberStatusRestricted":
        permissions = status.get("permissions") or {}
    if is_channel:
        # Only the owner and the admins with this right post in a channel.
        permissions = {}
        admin = role == "chatMemberStatusCreator" or (
            admin and bool((status.get("rights") or {}).get("can_post_messages")))
    write_allowed = (kind == "chatTypePrivate" or member or (kind == "chatTypeBasicGroup" and group is None))
    can_send = write_allowed and (admin or bool(permissions.get("can_send_basic_messages")))
    is_forum = kind == "chatTypeSupergroup" and bool((group or {}).get("is_forum"))
    positions = raw.get("positions") or ()
    list_type = "chatListArchive" if archived else "chatListMain"
    position = next((p for p in positions if (p.get("list") or {}).get("@type") == list_type), {})
    media_permissions = frozenset(
        kind for kind, permission in (
            ("messageAudio", "can_send_audios"), ("messagePhoto", "can_send_photos"),
            ("messageVideo", "can_send_videos"), ("messageVideoNote", "can_send_video_notes"),
            ("messagePoll", "can_send_polls"),
            ("messageSticker", "can_send_other_messages"), ("messageAnimation", "can_send_other_messages"),
        ) if write_allowed and (admin or permissions.get(permission)))
    return ChatPreview(
        key=key,
        title=str(raw.get("title") or ""),
        last_message=last_text,
        last_activity=int(last.get("date") or 0),
        unread_count=max(0, int(raw.get("unread_count") or 0)),
        can_send=can_send,
        kind=kind,
        can_send_voice=write_allowed and (admin or bool(permissions.get("can_send_voice_notes", can_send))),
        can_send_documents=write_allowed and (admin or bool(permissions.get("can_send_documents", can_send))),
        last_read_inbox_id=int(raw.get("last_read_inbox_message_id") or 0),
        last_read_outbox_id=int(raw.get("last_read_outbox_message_id") or 0),
        last_preview=message_from_td(last, account_id) if last.get("id") and last.get("chat_id") == chat_id else None,
        member_chat=member,
        can_invite=member and not is_channel and (role == "chatMemberStatusCreator" or
                               bool((status.get("rights") or {}).get("can_invite_users")) or
                               bool(permissions.get("can_invite_users"))),
        is_pinned=bool(position.get("is_pinned")),
        is_marked_as_unread=bool(raw.get("is_marked_as_unread")),
        archived=archived,
        protected=bool(raw.get("has_protected_content")),
        can_edit_channel=is_channel and can_change_channel_info(status),
        position=int(position.get("order") or 0),
        media_permissions=media_permissions,
        can_join=kind == "chatTypeSupergroup" and not member and role in (
            "chatMemberStatusLeft", "chatMemberStatusCreator", "chatMemberStatusRestricted"),
        is_forum=is_forum,
        is_channel=is_channel,
        is_owner=role == "chatMemberStatusCreator",
        is_muted=raw_chat_is_muted(raw, is_channel, muted_scopes),
        can_delete_for_self=bool(raw.get("can_be_deleted_only_for_self")),
        can_create_topic=is_forum and member and (role == "chatMemberStatusCreator"
                         or bool((status.get("rights") or {}).get("can_manage_topics"))
                         or bool(permissions.get("can_create_topics"))),
    )


def forum_topic_id(raw):
    topic = raw.get("topic_id") or {}
    value = topic.get("forum_topic_id")
    return value if topic.get("@type") == "messageTopicForum" and type(value) is int and 1 <= value < 2**31 else None


def preview_detail(kind, content):
    if kind == "messagePoll":
        question = (content.get("poll") or {}).get("question") or ""
        return question.get("text", "") if isinstance(question, dict) else question
    if kind == "messageSticker":
        return (content.get("sticker") or {}).get("emoji") or ""
    if kind == "messageAnimatedEmoji":
        return content.get("emoji") or ""
    if kind == "messageVenue":
        venue = content.get("venue") or {}
        return ", ".join(filter(None, (venue.get("title"), venue.get("address"))))
    if kind == "messageForumTopicIsClosedToggled":
        return "closed" if content.get("is_closed") else "open"
    if kind in ("messageForumTopicCreated", "messageForumTopicEdited"):
        return content.get("name") or ""
    if kind == "messageCustomServiceAction":
        return content.get("text") or ""
    if kind == "messageRichMessage":
        # The rest of it is there for the asking (getFullRichMessage).
        return "" if (content.get("message") or {}).get("is_full") else "partial"
    return message_name(content)[1]


def shared_location(kind, content):
    if kind == "messageVenue":
        content = content.get("venue") or {}
    place = content.get("location") or {}
    if kind == "messageLiveLocation":
        place = place.get("location") or {}
    point = place.get("latitude"), place.get("longitude")
    return point if all(type(value) in (int, float) for value in point) else None


def message_from_td(raw: dict, account_id: str, *, fallback_topic=None) -> MessagePreview:
    key = ChatKey("telegram", account_id, raw.get("chat_id"), forum_topic_id(raw) or fallback_topic)
    content = raw.get("content") or {}
    content_type = content.get("@type", "")
    formatted = content.get("text" if content_type == "messageText" else "caption") or {}
    text = formatted.get("text", "")
    links = message_links(formatted)
    contact = {}
    if content_type == "messageContact":
        contact = content.get("contact") or {}
        name = " ".join(part for key in ("first_name", "last_name") if (part := contact.get(key)))
        text = ", ".join(filter(None, (name, contact.get("phone_number"))))
    elif content_type == "messageRichMessage":
        text, links = rich_text(content.get("message") or {})
    elif content_type == "messageChecklist":
        text = checklist_text(content)
        links = message_links({"text": text})
    media = {
        "messageDocument": ("document", "document", "file_name"),
        "messageAudio": ("audio", "audio", "file_name"),
        "messageVoiceNote": ("voice_note", "voice", None),
        "messageVideo": ("video", "video", "file_name"),
        "messageVideoNote": ("video_note", "video", None),
        "messageAnimation": ("animation", "animation", "file_name"),
    }.get(content_type)
    file_id = None
    file_unique_id = ""
    media_name = ""
    mime_type = ""
    duration = None
    if media:
        details = content.get(media[0]) or {}
        file = details.get(media[1]) or {}
        file_id = file.get("id")
        file_unique_id = str((file.get("remote") or {}).get("unique_id") or "")
        media_name = str(details.get(media[2]) or "") if media[2] else ""
        mime_type = str(details.get("mime_type") or "")
        duration = details.get("duration")
    elif content_type == "messagePhoto":
        sizes = (content.get("photo") or {}).get("sizes") or []
        file = (sizes[-1].get("photo") or {}) if sizes else {}
        file_id = file.get("id")
        # An edited photo is another file: its kept description is not its own.
        file_unique_id = str((file.get("remote") or {}).get("unique_id") or "")
    elif content_type == "messageSticker" and _still_sticker(content_type, content):
        file_unique_id = str((((content.get("sticker") or {}).get("sticker") or {}).get("remote") or {})
                             .get("unique_id") or "")
    elif content_type == "messageVideoChatEnded":
        duration = content.get("duration")
    reaction_items = (((raw.get("interaction_info") or {}).get("reactions") or {})
                      .get("reactions") or [])
    reactions = tuple(
        (reaction_type["emoji"], max(0, int(item.get("total_count") or 0)))
        for item in reaction_items
        if (reaction_type := item.get("type") or {}).get("@type") == "reactionTypeEmoji"
        and reaction_type.get("emoji")
    )
    chosen_reactions = tuple(
        reaction["emoji"] for item in reaction_items if item.get("is_chosen")
        and (reaction := item.get("type") or {}).get("@type") == "reactionTypeEmoji"
        and reaction.get("emoji")
    )
    sender = raw.get("sender_id") or {}
    sender_is_chat = sender.get("@type") == "messageSenderChat"
    sender_id = sender.get("chat_id" if sender_is_chat else "user_id")
    reply = raw.get("reply_to") or {}
    reply_id = (reply.get("message_id") if reply.get("@type") == "messageReplyToMessage"
                and reply.get("chat_id") in (None, 0, key.chat_id) else None)
    forward = raw.get("forward_info") or {}
    origin = forward.get("origin") or {}
    sending = raw.get("sending_state") or {}
    state = sending.get("@type", "")
    return MessagePreview(
        key=key,
        message_id=int(raw["id"]),
        text=text,
        date=int(raw.get("date") or 0),
        is_outgoing=bool(raw.get("is_outgoing")),
        kind=content_type,
        can_reply=not state and content_type not in ("messageUnsupported", "messageExpiredPhoto", "messageExpiredVideo"),
        file_id=file_id if isinstance(file_id, int) and file_id > 0 else None,
        media_name=media_name,
        mime_type=mime_type,
        file_unique_id=file_unique_id,
        reactions=reactions,
        sender_id=sender_id if isinstance(sender_id, int) else None,
        sender_is_chat=sender_is_chat,
        duration=duration if isinstance(duration, int) else None,
        send_state=state,
        send_retry=state == SENDING_FAILED and bool(sending.get("can_retry")),
        edited=bool(raw.get("edit_date")),
        reply_to_message_id=reply_id if isinstance(reply_id, int) else None,
        can_save=bool(raw.get("can_be_saved", True)),
        is_pinned=bool(raw.get("is_pinned")),
        forwarded=bool(forward),
        forward_author=origin.get("sender_name") or origin.get("author_signature") or "",
        links=links,
        bot_buttons=message_bot_buttons(raw.get("reply_markup"), formatted),
        played=bool((content_type == "messageVoiceNote" and content.get("is_listened"))
                    or (content_type == "messageVideoNote" and content.get("is_viewed"))),
        call=call_record(content, bool(raw.get("is_outgoing"))),
        membership_user_ids=membership_user_ids(raw),
        chosen_reactions=chosen_reactions,
        **reaction_fields(raw),
        content_detail=preview_detail(content_type, content),
        via_bot_id=raw.get("via_bot_user_id") if isinstance(raw.get("via_bot_user_id"), int) else None,
        location=shared_location(content_type, content),
        contact_user_id=contact.get("user_id") or None,
        contact_phone=contact.get("phone_number") or "",
        poll=poll_from_td(content),
        content_label=message_name(content)[0],
        **_reply_fields(reply, key),
        link_preview=_link_preview(content),
        sticker_file_id=_still_sticker(content_type, content),
    )


def _link_preview(content):
    preview = content.get("link_preview") or {}
    return preview.get("title") or "", (preview.get("description") or {}).get("text") or ""


def _still_sticker(content_type, content):
    """The file of a sticker that is one picture (WEBP), or None: an animated
    one (TGS) or a video one (WEBM) has no picture to describe."""
    sticker = (content.get("sticker") or {}) if content_type == "messageSticker" else {}
    if (sticker.get("format") or {}).get("@type") != "stickerFormatWebp":
        return None
    file_id = (sticker.get("sticker") or {}).get("id")
    return file_id if isinstance(file_id, int) and file_id > 0 else None


def _reply_fields(reply, key):
    """What a message tells itself of the one it answers: the part quoted and,
    from another chat or topic, its author and content."""
    if reply.get("@type") != "messageReplyToMessage":
        return {}
    quote, origin = reply.get("quote") or {}, reply.get("origin") or {}
    text = (quote.get("text") or {}).get("text") or ""
    fields = {"reply_quote": text} if quote.get("is_manual") else {}
    if origin:
        kind = origin.get("@type")
        sender = {"@type": "messageSenderUser", "user_id": origin.get("sender_user_id")} if kind == (
            "messageOriginUser") else {"@type": "messageSenderChat", "chat_id": origin.get(
                "sender_chat_id" if kind == "messageOriginChat" else "chat_id")}
        source = message_from_td({"id": 0, "chat_id": reply.get("chat_id") or 0, "sender_id": sender,
                                  "content": reply.get("content") or {}}, key.account_id)
        fields.update(reply_source=replace(source, text=source.text or text),
                      reply_author=origin.get("sender_name") or "")
    return fields
