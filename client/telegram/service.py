"""Threaded TDLib service. Callbacks run on the receiver thread."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass
import logging
from time import monotonic, time
from threading import Event, Lock, Thread
from typing import Callable

from .block_list import TelegramBlockServiceMixin
from .chat_mute import TelegramMuteServiceMixin
from .media_files import OutgoingFile
from .models import ChatKey, ExternalReply, forum_topic_id
from .reactions import unread_entries
from .requests import (add_reaction, available_reactions, chat_request, close_chat, download_file,
                       forward_message, get_history, load_chats, message_request, open_chat,
                       open_message_content, read_chat_list, send_file, send_inline_result, send_text,
                       send_voice_note, view_messages)
from .service_directory import TelegramDirectoryMixin


#: TDLib's or Telegram's refusal to let this account remove somebody.
RIGHTS_ERRORS = frozenset(("CHAT_ADMIN_REQUIRED", "USER_ADMIN_INVALID", "Not enough rights",
                           "Not enough rights to restrict/unrestrict chat member"))
#: The only failure texts kept; any other might quote what was asked.
KNOWN_REASONS = RIGHTS_ERRORS | {"TO_LANG_INVALID", "TRANSLATE_REQ_QUOTA_EXCEEDED", "TRANSLATION_TIMEOUT"}


class TelegramError(RuntimeError):
    """A TDLib failure with a numeric status and a reason from KNOWN_REASONS."""

    def __init__(self, message, *, code=None, reason=None):
        super().__init__(message)
        self.code = code
        self.reason = reason

    @classmethod
    def from_response(cls, response):
        code = response.get("code")
        reason = response.get("message") if code in (400, 500) else None
        if reason not in KNOWN_REASONS:
            reason = None
        return cls("Telegram rejected the request", code=code if type(code) is int else None, reason=reason)


@dataclass(frozen=True, slots=True)
class TelegramEvent:
    kind: str
    data: object


#: Seconds after the connection is ready before unread reactions count as
#: news: before that TDLib is still handing over what changed while away.
REACTIONS_SETTLE_SECONDS = 3.0
#: Failures to receive in a row after which the session is given up.
RECEIVE_ATTEMPTS = 5
#: A message dated this many seconds before the connection became ready is
#: one TDLib is catching up on, as WhatsApp judges its own (message_events.py).
CATCH_UP_SECONDS = 60


class TelegramService(TelegramDirectoryMixin, TelegramMuteServiceMixin, TelegramBlockServiceMixin):
    def __init__(self, transport, account_id: str, parameters: dict,
                 on_event: Callable[[TelegramEvent], None]):
        self.transport = transport
        self.account_id = account_id
        self.parameters = parameters
        self.on_event = on_event
        self._lock = Lock()
        self._sponsored_lock = Lock()
        self._sponsored_cache = {}
        # Integer options from updateOption, such as "message_text_length_max".
        self.options: dict[str, int] = {}
        self._slow_mode: dict[int, int] = {}  # supergroup id -> seconds between a member's messages
        self._stop = Event()
        self._closed = Event()
        self._thread: Thread | None = None
        self._sequence = 0
        self._pending: dict[int, Future] = {}
        self._all_chats_load: Future | None = None
        self._init_directory()
        self.authorization_state = "unknown"
        self._connection_state = None
        self._reactions_live_after = None
        self._connected_at = None
        self.offline = False
        self.online = False

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("Telegram service already started")
        self._thread = Thread(target=self._receive_loop, name="WinZapp Telegram", daemon=True)
        self._thread.start()
        self.request({"@type": "getAuthorizationState"})

    def request(self, payload: dict) -> Future:
        future = Future()
        if self._stop.is_set():
            future.set_exception(TelegramError("Telegram is closing"))
            return future
        with self._lock:
            self._sequence += 1
            sequence = self._sequence
            self._pending[sequence] = future
        request = dict(payload, **{"@extra": sequence})
        try:
            self.transport.send(request)
        except Exception as exc:
            with self._lock:
                self._pending.pop(sequence, None)
            future.set_exception(TelegramError("Could not send Telegram request"))
        return future

    def close(self, timeout: float = 5.0) -> None:
        if self._thread is None:
            return
        if not self._stop.is_set():  # The receiver still runs and will see it closed.
            self.set_online(False)
            self.request({"@type": "close"})
            self._closed.wait(timeout)
        self._stop.set()
        self._thread.join(0.5)
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(TelegramError("Telegram closed"))

    def set_offline(self, offline: bool) -> Future:
        """Close TDLib's connections, or let it connect again. What is sent
        while offline waits in its database, also over a restart."""
        self.offline = offline
        return self.request({"@type": "setNetworkType", "type": {
            "@type": "networkTypeNone" if offline else "networkTypeOther"}})

    def set_online(self, online: bool) -> None:
        """Show the user as online, or not. While they are online only on
        another device, TDLib holds its notifications back."""
        if online != self.online:
            self.online = online
            self.request({"@type": "setOption", "name": "online", "value": {
                "@type": "optionValueBoolean", "value": online}})

    def submit_phone(self, phone: str) -> Future:
        return self.request({"@type": "setAuthenticationPhoneNumber", "phone_number": phone})

    def submit_code(self, code: str) -> Future:
        return self.request({"@type": "checkAuthenticationCode", "code": code})

    def submit_password(self, password: str) -> Future:
        return self.request({"@type": "checkAuthenticationPassword", "password": password})

    def submit_email_address(self, address: str) -> Future:
        return self.request({"@type": "setAuthenticationEmailAddress", "email_address": address})

    def submit_email_code(self, code: str) -> Future:
        return self.request({"@type": "checkAuthenticationEmailCode", "code": {
            "@type": "emailAddressAuthenticationCode", "code": code,
        }})

    def load_chats(self, limit: int = 100, *, archived=False) -> Future:
        return self.request(load_chats(limit, archived=archived))

    def load_all_chats(self) -> Future:
        """Load the rest of the main list, until TDLib answers loadChats with
        its "no more chats" error (404). Share work while a load is running."""
        with self._lock:
            if self._all_chats_load is not None and not self._all_chats_load.done():
                return self._all_chats_load
            finished = Future()
            finished.set_running_or_notify_cancel()
            self._all_chats_load = finished

        def load_next(previous=None):
            error = previous.exception() if previous is not None else None
            if getattr(error, "code", None) == 404:
                finished.set_result(None)
            elif error is not None:
                finished.set_exception(error)
            else:
                self.load_chats().add_done_callback(load_next)

        load_next()
        return finished

    def read_all_chats(self) -> tuple[Future, Future]:
        """Mark every chat read: the main list's answer and the archive's."""
        # First: readChatList clears these marks in TDLib alone, which then
        # has none left to clear at Telegram, and they would come back.
        for key in self._marked_unread_keys():
            self.chat_action(key, "toggleChatIsMarkedAsUnread", is_marked_as_unread=False)
        return tuple(self.request(read_chat_list(archived=archived)) for archived in (False, True))

    def history(self, key: ChatKey, *, before_message_id: int = 0, offset: int = 0, limit: int = 50) -> Future:
        self._check_account(key)
        return self.request(get_history(key, before_message_id=before_message_id, offset=offset, limit=limit))

    def open_chat(self, key: ChatKey) -> Future:
        self._check_account(key)
        return self.request(open_chat(key))

    def close_chat(self, key: ChatKey) -> Future:
        self._check_account(key)
        return self.request(close_chat(key))

    def sponsored_messages(self, key: ChatKey) -> Future:
        self._check_account(key)
        with self._sponsored_lock:
            now = monotonic()
            self._sponsored_cache = {chat_id: entry for chat_id, entry in self._sponsored_cache.items()
                                     if entry[0] > now or not entry[1].done()}
            cached = self._sponsored_cache.get(key.chat_id)
            if cached is not None and (not cached[1].done()
                                       or (not cached[1].cancelled() and cached[1].exception() is None)):
                return cached[1]
            request = self.chat_action(key, "getChatSponsoredMessages")
            self._sponsored_cache[key.chat_id] = (now + 300, request)
            return request

    def open_message_content(self, key: ChatKey, message_id: int) -> Future:
        self._check_account(key)
        return self.request(open_message_content(key, message_id))

    def send_text(self, key: ChatKey, text: str, *, reply_to: int | ExternalReply | None = None, entities=()) -> Future:
        self._check_account(key)
        return self.request(send_text(key, text, reply_to=reply_to, entities=entities))

    def send_inline_result(self, key: ChatKey, query_id, result_id: str, *,
                           reply_to: int | ExternalReply | None = None) -> Future:
        self._check_account(key)
        return self.request(send_inline_result(key, query_id, result_id, reply_to=reply_to))

    def add_reaction(self, key: ChatKey, message_id: int, emoji: str) -> Future:
        self._check_account(key)
        return self.request(add_reaction(key, message_id, emoji))

    def available_reactions(self, key: ChatKey, message_id: int) -> Future:
        self._check_account(key)
        return self.request(available_reactions(key, message_id))

    def view_messages(self, key: ChatKey, message_ids: list[int], *, force_read=False) -> Future:
        self._check_account(key)
        return self.request(view_messages(key, message_ids, force_read=force_read))

    def download_file(self, file_id: int, *, wait: bool = False) -> Future:
        return self.request(download_file(file_id, wait=wait))

    def send_file(self, key: ChatKey, file: OutgoingFile, caption: str = "", *,
                  reply_to: int | ExternalReply | None = None) -> Future:
        self._check_account(key)
        return self.request(send_file(key, file, caption, reply_to=reply_to))

    def send_voice_note(self, key: ChatKey, file_path: str, duration: int, *, reply_to: int | ExternalReply | None = None) -> Future:
        self._check_account(key)
        return self.request(send_voice_note(key, file_path, duration, reply_to=reply_to))

    def _check_account(self, key: ChatKey) -> None:
        if key.provider != "telegram" or key.account_id != self.account_id:
            raise ValueError("chat belongs to another account")

    def chat_action(self, key: ChatKey, operation: str, **fields) -> Future:
        self._check_account(key)
        return self.request(chat_request(key, operation, **fields))

    def message_action(self, key: ChatKey, message_id: int, operation: str, **fields) -> Future:
        self._check_account(key)
        return self.request(message_request(key, message_id, operation, **fields))

    def forward(self, destination: ChatKey, source: ChatKey, message_id: int, *, copy: bool) -> Future:
        self._check_account(destination)
        self._check_account(source)
        return self.request(forward_message(destination, source, message_id, copy=copy))

    def process(self, response: dict) -> None:
        """Process one response in receive order; public for fake transport tests."""
        extra = response.get("@extra")
        if extra is not None:
            with self._lock:
                future = self._pending.pop(extra, None)
            if future is not None:
                if response.get("@type") == "error":
                    future.set_exception(TelegramError.from_response(response))
                else:
                    if response.get("@type") == "user" and self._store_user(response):
                        self._emit(TelegramEvent("chats", None))
                    future.set_result(response)
            return
        kind = response.get("@type")
        if kind == "updateAuthorizationState":
            state = (response.get("authorization_state") or {}).get("@type", "unknown")
            self.authorization_state = state
            if state == "authorizationStateWaitTdlibParameters":
                future = self.request(self.parameters)
                future.add_done_callback(self._parameter_result)
            else:
                if state == "authorizationStateClosed":
                    self._closed.set()
                    self._stop.set()
                self._emit(TelegramEvent("authorization", state))
                if state == "authorizationStateReady":
                    self._settle_connection()
                    self.request({"@type": "setOption", "name": "notification_group_count_max",
                                  "value": {"@type": "optionValueInteger", "value": 25}})
                    self.load_chats()
                    self.request_scope_mute()
        elif kind == "updateUser":
            if self._store_user(response.get("user") or {}):
                self._emit(TelegramEvent("chats", None))
        elif kind == "updateUserStatus":
            if self._store_presence(response.get("user_id"), response.get("status")):
                self._emit(TelegramEvent("presence", None))
        elif kind == "updateChatAction":
            self._emit(TelegramEvent("chat_action", response))
        elif kind == "updateActiveEmojiReactions":
            self.active_emoji_reactions = tuple(dict.fromkeys(
                emoji for emoji in response.get("emojis") or () if isinstance(emoji, str) and emoji))
        elif kind == "updateOption" and response.get("name") == "my_id":
            self.own_user_id = int((response.get("value") or {}).get("value") or 0) or None
        elif kind == "updateOption":
            value = response.get("value") or {}
            number = str(value.get("value", "")) if value.get("@type") == "optionValueInteger" else ""
            if number.isdigit():
                self.options[response.get("name")] = int(number)
            else:
                self.options.pop(response.get("name"), None)
        elif kind in ("updateBasicGroup", "updateSupergroup"):
            basic = kind == "updateBasicGroup"
            if self._store_group(response.get("basic_group" if basic else "supergroup") or {}, basic=basic):
                self._emit(TelegramEvent("chats", None))
        elif kind == "updateSupergroupFullInfo":
            info = response.get("supergroup_full_info") or {}
            self.remember_group_member_access(response.get("supergroup_id"), info.get("can_get_members"))
            self._remember_slow_mode(response.get("supergroup_id"), info)
        elif kind == "updateForumTopicInfo":
            info = response.get("info") or {}
            updated, visibility_changed = self._update_topic_info(info)
            if updated:
                self._emit(TelegramEvent("chats", None))
            if visibility_changed:
                self._emit(TelegramEvent("forum_topics_changed", info.get("chat_id")))
        elif kind == "updateForumTopic":
            if self._update_topic_state(response):
                self._emit(TelegramEvent("chats", None))
        elif kind == "updateNewChat":
            chat = response.get("chat") or {}
            if isinstance(chat.get("id"), int):
                with self._lock:
                    self._chats[chat["id"]] = chat
                self.store_block(chat["id"], chat.get("block_list"))
                self._emit(TelegramEvent("chats", None))
        elif kind in ("updateChatTitle", "updateChatLastMessage", "updateChatPosition", "updateChatDraftMessage",
                      "updateChatReadInbox", "updateChatReadOutbox", "updateChatPermissions",
                      "updateChatIsMarkedAsUnread", "updateChatHasProtectedContent", "updateChatViewAsTopics",
                      "updateChatAvailableReactions", "updateChatNotificationSettings"):
            chat_id = response.get("chat_id")
            with self._lock:
                chat = self._chats.get(chat_id)
                if chat is not None:
                    if kind == "updateChatTitle":
                        chat["title"] = response.get("title", "")
                    elif kind == "updateChatLastMessage":
                        chat["last_message"] = response.get("last_message")
                        chat["positions"] = response.get("positions", chat.get("positions", []))
                    elif kind == "updateChatDraftMessage":
                        chat["positions"] = response.get("positions", chat.get("positions", []))
                    elif kind == "updateChatPosition":
                        new_position = response.get("position") or {}
                        list_type = (new_position.get("list") or {}).get("@type")
                        old = [p for p in chat.get("positions", [])
                               if (p.get("list") or {}).get("@type") != list_type]
                        chat["positions"] = old + [new_position]
                    elif kind == "updateChatReadInbox":
                        chat["unread_count"] = response.get("unread_count", 0)
                        chat["last_read_inbox_message_id"] = response.get("last_read_inbox_message_id", 0)
                    elif kind == "updateChatReadOutbox":
                        chat["last_read_outbox_message_id"] = response.get("last_read_outbox_message_id", 0)
                    elif kind == "updateChatPermissions":
                        chat["permissions"] = response.get("permissions")
                    elif kind == "updateChatIsMarkedAsUnread":
                        chat["is_marked_as_unread"] = response.get("is_marked_as_unread", False)
                    elif kind == "updateChatHasProtectedContent":
                        chat["has_protected_content"] = response.get("has_protected_content", False)
                    elif kind == "updateChatViewAsTopics":
                        chat["view_as_topics"] = response.get("view_as_topics", False)
                    elif kind == "updateChatAvailableReactions":
                        chat["available_reactions"] = response.get("available_reactions")
                    elif kind == "updateChatNotificationSettings":
                        chat["notification_settings"] = response.get("notification_settings") or {}
            if chat is not None:
                if kind == "updateChatLastMessage":
                    self._remember_latest_topic_message(response.get("last_message"))
                self._emit(TelegramEvent("chats", None))
        elif kind == "updateChatBlockList":
            self.store_block_update(response.get("chat_id"), response.get("block_list"))
        elif kind == "updateUserFullInfo":
            info = response.get("user_full_info") or {}
            self.store_block_update(response.get("user_id"), info.get("block_list"))
        elif kind == "updateChatActionBar":
            self._store_action_bar(response.get("chat_id"), response.get("action_bar"))
        elif kind == "updateUnreadChatCount":
            self._store_unread_chat_total(response)
        elif kind == "updateScopeNotificationSettings":
            if self._store_scope_mute(response.get("scope"), response.get("notification_settings")):
                self._chats_changed()
        elif kind == "updateNotificationGroup":
            self._emit_message_notifications(response)
        elif kind == "updateNewMessage":
            message = response.get("message")
            self._remember_latest_topic_message(message)
            self._emit(TelegramEvent("message", message))
        elif kind == "updateMessageSendSucceeded":
            self._remember_latest_topic_message(response.get("message"))
            self._emit_send_outcome("sent", response)
        elif kind == "updateMessageSendFailed":
            self._emit_send_outcome("send_failed", response)
        elif kind == "updateConnectionState":
            self._connection_state = (response.get("state") or {}).get("@type")
            self._settle_connection()
            self._emit(TelegramEvent("connection", self._connection_state))
        elif kind in ("updateMessageUnreadReactions", "updateChatUnreadReactionCount"):
            count = response.get("unread_reaction_count", 0)
            with self._lock:
                chat = self._chats.get(response.get("chat_id"))
                previous = chat.get("unread_reaction_count") if chat is not None else None
                if chat is not None:
                    chat["unread_reaction_count"] = count
            if kind == "updateMessageUnreadReactions":
                # The chat's messages with unread reactions, before and after:
                # a reaction to a message that had none raises the count.
                self._emit(TelegramEvent("unread_reactions", {
                    "chat_id": response.get("chat_id"), "message_id": response.get("message_id"),
                    "reactions": unread_entries(response.get("unread_reactions")),
                    "count": count, "previous_count": previous, "live": self._reactions_live()}))
        elif kind in ("updateMessageContent", "updateMessageContentOpened", "updateMessageEdited", "updateDeleteMessages",
                      "updateMessageIsPinned", "updateMessageInteractionInfo"):
            if kind in ("updateMessageContent", "updateMessageEdited") and self._remember_last_message_edit(response):
                self._emit(TelegramEvent("chats", None))
            data = {
                "chat_id": response.get("chat_id"),
                "message_id": response.get("message_id"),
            }
            if kind == "updateMessageInteractionInfo":
                data["interaction"] = True
            if kind == "updateDeleteMessages":
                data["message_ids"] = response.get("message_ids")
                data["from_cache"] = bool(response.get("from_cache"))
                data["is_permanent"] = bool(response.get("is_permanent"))
            self._emit(TelegramEvent("message_changed", data))
        elif kind == "updateFile":
            file = response.get("file") or {}
            self._emit(TelegramEvent("file", {
                "id": file.get("id"),
                "local": file.get("local"),
            }))

    def unread_reaction_count(self, key: ChatKey) -> int:
        """Messages of the chat with reactions you have not seen."""
        self._check_account(key)
        with self._lock:
            value = (self._chats.get(key.chat_id) or {}).get("unread_reaction_count")
        return value if type(value) is int and value > 0 else 0

    def _settle_connection(self):
        ready = self._connection_state in (None, "connectionStateReady")
        self._reactions_live_after = monotonic() + REACTIONS_SETTLE_SECONDS if ready else None
        self._connected_at = time() if ready else None

    def message_is_new(self, date) -> bool:
        """Whether to announce a message: not one TDLib catches up on after a
        start or a network drop (WhatsApp's rule, message_events.py)."""
        return (self.authorization_state == "authorizationStateReady"
                and (type(date) is not int or date >= (self._connected_at or time()) - CATCH_UP_SECONDS))

    def message_is_live(self, date) -> bool:
        """Whether a new message is arriving now, rather than TDLib handing
        over what was missed during a start or a network drop: the connection
        has settled, and the message is not dated well before it came up."""
        connected_at = self._connected_at
        return (self._reactions_live() and connected_at is not None
                and (type(date) is not int or date >= connected_at - CATCH_UP_SECONDS))

    def _reactions_live(self) -> bool:
        """Whether a change of unread reactions is happening now, rather than
        catching up after the start or a reconnection."""
        live_after = self._reactions_live_after
        return (self.authorization_state == "authorizationStateReady"
                and live_after is not None and monotonic() >= live_after)

    def _remember_slow_mode(self, group_id, info):
        delay = info.get("slow_mode_delay")
        boosts = info.get("unrestrict_boost_count") or 0
        if boosts and (info.get("my_boost_count") or 0) >= boosts:
            delay = 0  # Enough boosts from this user lift the group's restrictions, slow mode included.
        if isinstance(group_id, int) and type(delay) is int:
            with self._lock:
                self._slow_mode[group_id] = max(0, delay)

    def slow_mode_delay(self, key: ChatKey) -> int:
        """Seconds a member waits between two messages in this supergroup; 0
        when none applies to this user (no slow mode, or an owner or admin)."""
        kind, group_id = self.group_reference(key)
        if kind != "supergroup":
            return 0
        with self._lock:
            status = ((self._supergroups.get(group_id) or {}).get("status") or {}).get("@type")
            delay = self._slow_mode.get(group_id, 0)
        return 0 if status in ("chatMemberStatusCreator", "chatMemberStatusAdministrator") else delay

    def _emit_message_notifications(self, response):
        soundless = response.get("notification_sound_id") in (0, "0", None)
        for item in response.get("added_notifications") or ():
            content = item.get("type") or {}
            message = content.get("message")
            if (content.get("@type") == "notificationTypeNewMessage" and message
                    and self.authorization_state == "authorizationStateReady"):
                self._emit(TelegramEvent("message_notification", {
                    "message": message, "silent": soundless or bool(item.get("is_silent")),
                    "show_preview": content.get("show_preview", True), "notification_id": item.get("id")}))
        if removed := frozenset(response.get("removed_notification_ids") or ()):
            self._emit(TelegramEvent("notifications_removed", removed))

    def _emit_send_outcome(self, kind, response):
        message = response.get("message") or {}
        data = {
            "chat_id": message.get("chat_id"),
            "old_message_id": response.get("old_message_id"),
            "new_message_id": message.get("id"),
            "content_type": (message.get("content") or {}).get("@type"),
        }
        topic = forum_topic_id(message)
        if topic is not None:
            data["topic_id"] = topic
        if kind == "send_failed":
            data["message"] = message
        self._emit(TelegramEvent(kind, data))

    def _chats_changed(self) -> None:
        self._emit(TelegramEvent("chats", None))

    def _block_changed(self, chat_id) -> None:
        self._emit(TelegramEvent("block_changed", chat_id))

    def _parameter_result(self, future: Future) -> None:
        if future.exception() is not None:
            self._emit(TelegramEvent("error", "tdlib_parameters_failed"))

    def _emit(self, event: TelegramEvent) -> None:
        try:
            self.on_event(event)
        except Exception:
            # A consumer failure is not a network failure. No payload is logged.
            pass

    def _receive_loop(self) -> None:
        failures = 0
        while not self._stop.is_set():
            try:
                response = self.transport.receive(0.25)
                failures = 0
            except Exception as error:
                failures += 1
                logging.warning("[telegram] receiving failed: %s", type(error).__name__)
                if failures < RECEIVE_ATTEMPTS:
                    self._stop.wait(0.2)
                    continue
                self._stop.set()
                try:  # TDLib lets go of its database, so that a new session can open it.
                    self.transport.send({"@type": "close"})
                except Exception:
                    logging.warning("[telegram] could not close the failed session")
                self._emit(TelegramEvent("error", "tdlib_connection_failed"))
                break
            if response is None:
                continue
            try:
                self.process(response)
            except Exception as error:
                # One update lost, not the whole session. Its content is never logged.
                logging.warning("[telegram] %s could not be processed: %s",
                                response.get("@type"), type(error).__name__)
        with self._lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for future in pending:
            if not future.done():
                future.set_exception(TelegramError("Telegram connection ended"))
