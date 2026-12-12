"""Telling the user about a new Telegram message: WhatsApp's sounds, words
and settings (main_window/message_events.py) for the open chat, another chat
and the background.

A message in the open chat is announced as it arrives: read at once, it may
never get a notification, which alone tells of a silent send. Any other is
announced on TDLib's own notification, which already knows the mutes of chats, silent
sends and the mentions that break through a mute, but not the mute a forum
topic has of its own.
"""

from __future__ import annotations

from collections import deque
from dataclasses import replace
import logging

from core.conversation_view import archived_chat_stays_silent
from core.foreground_sound import SCOPE_ACTIVE, SCOPE_OTHER
from core.notification_burst import TELEGRAM_LIMITER, notification_allowed
from core.notification_manager import (DEFAULT_GROUP_TOAST_ORDER, announce_background_message,
                                       background_notification_content, format_group_notification_base,
                                       format_notification_body, group_toast_order, notification_content_level,
                                       should_speak_background_message)
from core.quiet_hours import is_quiet_hours_active

from .message_sound import play_foreground_sound
from .models import ChatKey, forum_topic_id, message_from_td
from .presentation import message_body, sender_label
from .reaction_notice import archive_in_view, window_in_front
from .toasts import ToastTarget, announce, telegram_toasts

#: What somebody sends. Service messages ("Anna joined the group") announce
#: nothing, as in WhatsApp.
MESSAGE_KINDS = frozenset((
    "messageText", "messageRichMessage", "messageAnimation", "messageAudio", "messageDocument",
    "messagePaidMedia", "messagePhoto", "messageSticker", "messageVideo", "messageVideoNote", "messageVoiceNote",
    "messageExpiredPhoto", "messageExpiredVideo", "messageExpiredVideoNote", "messageExpiredVoiceNote",
    "messageLiveLocation", "messageLocation", "messageVenue", "messageContact", "messageAnimatedEmoji",
    "messageDice", "messageStakeDice", "messageGame", "messagePoll", "messageStory", "messageChecklist",
    "messageInvoice", "messageGiveaway", "messageGift", "messageUpgradedGift", "messageUnsupported",
))
#: A failed send of these is announced; a failed text is marked in its row.
FILE_KINDS = frozenset((
    "messageDocument", "messagePhoto", "messageVideo", "messageAudio", "messageAnimation", "messageVoiceNote",
    "messageVideoNote"))
#: How much is said of a message that is neither a text nor a file with its caption.
_LONGEST = 300
#: Telegram notifies of a newly pinned message, also in a muted chat.
NOTIFIED_KINDS = MESSAGE_KINDS | {"messagePinMessage"}


def _identity(raw):
    return raw.get("chat_id"), raw.get("id")


def breaks_through_mute(raw) -> bool:
    """A mention of you, a reply to you, or a newly pinned message."""
    return bool(raw.get("contains_unread_mention")
                or (raw.get("content") or {}).get("@type") == "messagePinMessage")


def _is_open(panel, raw) -> bool:
    """The message is in the chat on screen, in a forum in its open topic."""
    chat = panel._current_chat
    return bool(chat is not None and chat.key.chat_id == raw.get("chat_id")
                and chat.key.topic_id == (forum_topic_id(raw) or (1 if chat.is_forum else None))
                and panel.messages_pane.IsShownOnScreen())


def _mention_prefix(service, raw, t) -> str:
    """As WhatsApp starts the title of a reply to you or a mention of you."""
    if not raw.get("contains_unread_mention"):
        return ""
    own = service.user_identity(service.own_user_id)
    content = raw.get("content") or {}
    text = content.get("text") or content.get("caption") or {}
    named = any((entity.get("type") or {}).get("user_id") == service.own_user_id
                for entity in text.get("entities") or ())
    named = named or bool(own and own.username and f"@{own.username}".casefold() in text.get("text", "").casefold())
    return t("notif_replied_to_you") if raw.get("reply_to") and not named else t("notif_mentioned_you")


def notice_title(panel, chat, message, raw, *, toast=False) -> str:
    """Whose message it is: "Anna", "Anna in Family" or a channel's name."""
    t, window, service = panel.i18n.t, panel.main_window, panel._service
    title = chat.title.strip() or t("telegram_unnamed_chat")
    if chat.topic_name:
        title = f"{title}, {t('telegram_topic_label').format(name=chat.topic_name)}"
    anonymous = message.sender_is_chat and message.sender_id == chat.key.chat_id
    if chat.is_group and not anonymous:  # An admin may post as the group itself.
        order = group_toast_order(window.settings) if toast else DEFAULT_GROUP_TOAST_ORDER
        title = format_group_notification_base(
            sender_label(window, service, chat, message) or t("unnamed_participant"), title, order, panel.i18n)
    title = " ".join(filter(None, (_mention_prefix(service, raw, t), title)))
    account = getattr(window, "account_name", None)
    if account and account != "WinZapp" and getattr(window, "_is_multi_account", lambda: False)():
        title = f"[{account}] {title}"
    return title


def notice_body(panel, chat, message, raw) -> str:
    """Files and polls in the words of WhatsApp's notifications, with the
    caption those leave out. Anything else as its row has it."""
    content = raw.get("content") or {}
    match message.kind:
        case "messageVoiceNote" | "messageAudio":
            kind, fields = "audioMessage", {"seconds": message.duration, "ptt": message.kind == "messageVoiceNote"}
        case "messageVideo" | "messageVideoNote":
            kind, fields = "videoMessage", {"seconds": message.duration, "ptv": message.kind == "messageVideoNote"}
        case "messagePhoto":
            kind, fields = "imageMessage", {"caption": message.text}
        case "messageDocument":
            file = (content.get("document") or {}).get("document") or {}
            size = file.get("size") or file.get("expected_size")
            kind, fields = "documentMessage", {"fileName": message.media_name, "fileLength": size}
        case "messagePoll":
            kind, fields = "pollCreationMessage", {"name": message.content_detail}
        case "messageText":
            return message_body(panel, message, chat=chat)
        case _:
            # An article, or a list of tasks, has no end; its beginning says what it is.
            body = message_body(panel, message, chat=chat)
            return body if len(body) <= _LONGEST else body[:_LONGEST].rsplit(None, 1)[0] + "…"
    body = format_notification_body({"messageType": kind, "message": {kind: fields}}, panel.main_window, panel.i18n)
    return body if kind == "imageMessage" or not message.text else f"{body}, {message.text}"


class MessageNotices:
    """One panel's notices, each message announced once. UI thread only."""

    def __init__(self, panel):
        self.panel = panel
        self._announced = deque(maxlen=256)

    def arrived(self, raw) -> None:
        """updateNewMessage: only the open chat's messages are announced from it."""
        if not raw.get("is_outgoing") and window_in_front(self.panel.main_window) and _is_open(self.panel, raw):
            self._announce(raw)

    def notified(self, data) -> None:
        """One message of TDLib's updateNotificationGroup."""
        if not data["silent"]:
            self._announce(data["message"], notified=True, show_preview=data["show_preview"],
                           notification_id=data["notification_id"])

    def send_failed(self, raw) -> None:
        """A message that failed out of the user's sight."""
        if (raw.get("content") or {}).get("@type") in FILE_KINDS:
            message = replace(message_from_td(raw, self.panel.account_id), text="")
            self.not_sent(message.key, message_body(self.panel, message))

    def not_sent(self, key, what) -> None:
        """*what*: the kind of a file, or its name."""
        panel = self.panel
        window, t = panel.main_window, panel.i18n.t
        chat = panel._service.chat(replace(key, topic_id=None)) if panel._service is not None else None
        text = t("telegram_not_sent").format(
            message=what, chat=chat and chat.title.strip() or t("telegram_unnamed_chat"))
        window.error_sound.play()
        announce(window, text, ToastTarget(key), names_chat=True)

    def _announce(self, raw, **options):
        try:
            self._announce_message(raw, **options)
        except Exception:
            logging.debug("Telegram could not announce a message", exc_info=True)

    def _announce_message(self, raw, *, notified=False, show_preview=True, notification_id=None,
                          topic_asked=False):
        panel = self.panel
        window, service, t = panel.main_window, panel._service, panel.i18n.t
        kind = (raw.get("content") or {}).get("@type")
        if (service is None or _identity(raw) in self._announced
                or kind not in (NOTIFIED_KINDS if notified else MESSAGE_KINDS)
                or not service.message_is_new(raw.get("date"))):
            return
        chat = service.chat(ChatKey("telegram", panel.account_id, raw["chat_id"]))
        if chat is None or chat.is_blocked or (raw.get("is_outgoing") and not chat.is_self):
            return  # Of one's own, only a reminder in Saved Messages.
        key = chat.key
        if chat.is_forum:
            key = replace(key, topic_id=forum_topic_id(raw) or 1)
            if notified and not topic_asked and not service.topic_is_loaded(key) and not breaks_through_mute(raw):
                def again(*_):
                    self._announce(raw, notified=True, show_preview=show_preview,
                                   notification_id=notification_id, topic_asked=True)

                panel._load_one_topic(key, None, again, again)  # It may be muted.
                return
            chat = service.chat(key) or chat

        in_front = window_in_front(window)
        is_open = in_front and _is_open(panel, raw)
        general = window.settings.get("general", {})
        speech = window.settings.get("speech_content", {})
        # Of a message TDLib notifies of, only a topic's own mute is left to
        # check; one in the open chat has the announcement of its arrival.
        if ((chat.is_forum if notified else general.get("keep_muted_chats_silent_when_open", True))
                and service.chat_is_muted(chat) and not breaks_through_mute(raw)):
            return
        if chat.archived and archived_chat_stays_silent(is_open, in_front and archive_in_view(panel)):
            return
        if not in_front and not general.get("notifications_enabled", True):
            return
        self._announced.append(_identity(raw))
        if not notification_allowed(window, TELEGRAM_LIMITER):
            return
        # A post of a channel that is not open only plays the sound, whether or not
        # Settings lists channels: WhatsApp drops channel (@newsletter) messages
        # before announcing anything, and with channels listed by default every
        # followed channel would talk.
        sound_only = chat.is_channel
        message = message_from_td(raw, panel.account_id)
        body = notice_body(panel, chat, message, raw)
        if is_open:
            play_foreground_sound(window, SCOPE_ACTIVE)
            if speech.get("speak_active_conv_messages", True):
                sender = sender_label(window, service, chat, message)
                window.output(f"{sender}: {body}" if sender else body)
        elif in_front:
            play_foreground_sound(window, SCOPE_OTHER)
            if speech.get("speak_other_conv_messages", True) and not sound_only:
                window.output(t("fg_new_msg").format(name=notice_title(panel, chat, message, raw)) + f": {body}")
        else:
            level = "sound" if sound_only else notification_content_level(window.settings)
            if level == "full" and not show_preview:
                level = "name"  # Telegram's own "show preview" is off for this chat.
            self._notify_in_background(ToastTarget(key, notification_id), level,
                                       notice_title(panel, chat, message, raw, toast=True), body)

    def _notify_in_background(self, target, level, title, body):
        window, i18n = self.panel.main_window, self.panel.i18n
        toasts = telegram_toasts(window)
        if should_speak_background_message(window.settings, toasts is not None):
            if not is_quiet_hours_active():
                window.telegram_message_background_sound.play()
            if level != "sound":
                announce_background_message(window, i18n, title, "" if level == "name" else body)
        elif level == "sound":
            toasts.send_sound_only(target)
        else:
            toasts.send(*background_notification_content(level, title, body, i18n.t("notif_hidden_message")), target)
