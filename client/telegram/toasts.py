"""Windows toasts for Telegram messages.

WhatsApp's toast manager (core/notification_manager.py) with a queue and a
toast of its own, so that neither messenger replaces, clears or answers the
other's. What a toast was shown for is a ToastTarget, never a WhatsApp
address, and it has no reply, reaction or read buttons: it only opens its
chat in the Telegram view.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
import sys
import time

import wx

from core.notification_manager import (NotificationManager, _ClearRequest, format_toast_unread_suffix,
                                       notification_content_level)
from core.quiet_hours import is_quiet_hours_active

from .models import ChatKey
from .reaction_notice import window_in_front


@dataclass(frozen=True, slots=True)
class ToastTarget:
    key: ChatKey | None = None  # None: the session itself.
    notification_id: int | None = None

    def __str__(self):
        return "Telegram"  # The manager logs it.


class TelegramToasts(NotificationManager):
    TOAST_TAG = "winzapp_tg"
    TOAST_GRP = "winzapp_tg_msgs"

    # What the worker of NotificationManager calls a jid is a ToastTarget in a
    # queued toast and a predicate over targets in a _ClearRequest.

    def _chat_key(self, target):
        return target

    def _remove_toast_for_chat(self, gone):
        if self._last_toast_jid is not None and gone(self._last_toast_jid):
            self._clear_active_toasts()
            self._last_toast = self._last_toast_jid = None

    def _note_clear(self, held_item, request):
        self._remove_toast_for_chat(request.jid)
        if request.jid(held_item[2]):
            self._skip_jids.add(held_item[2])

    def clear_for_chat(self, key):
        self._queue.put(_ClearRequest(lambda target: target.key == key))

    def clear_notifications(self, notification_ids):
        """TDLib's notifications that were read or deleted, here or elsewhere."""
        self._queue.put(_ClearRequest(lambda target: target.notification_id in notification_ids))

    def clear_all(self):
        self._queue.put(_ClearRequest(lambda target: True))

    def on_screen(self) -> bool:
        """A banner of ours may still be on screen. Any thread."""
        return (self._last_toast is not None and self._last_shown_at is not None
                and time.monotonic() - self._last_shown_at < self._TOAST_LIKELY_GONE_SECONDS)

    def _dispatch(self, title, body, target, msg_key=None, *, sound_event=None):
        if is_quiet_hours_active():
            return
        if sound_event is None:  # "": the sender of the toast has played its own.
            wx.CallAfter(self._play_sound)
        if title is None:
            return
        if not self._toaster:
            self._announce_unshown(title, body)
            return
        try:
            from windows_toasts import Toast, ToastAudio, ToastDuration

            if self.on_screen():
                self._clear_active_toasts()
            unread = format_toast_unread_suffix(self._unread_count(target.key), self.i18n)
            toast = Toast()
            toast.tag, toast.group = self.TOAST_TAG, self.TOAST_GRP
            toast.duration = ToastDuration.Short
            toast.text_fields = [title, body, unread] if unread else [title, body]
            toast.audio = ToastAudio(silent=True)
            toast.on_activated = lambda _event: wx.CallAfter(self._do_open, target)
            self._toaster.show_toast(toast)
        except Exception as error:
            logging.warning("[notify] a Telegram toast failed: %s", type(error).__name__)
            self._announce_unshown(title, body)
            return
        self._last_toast, self._last_toast_jid, self._last_shown_at = toast, target, time.monotonic()

    def _unread_count(self, key):
        service = getattr(getattr(self.main_window, "telegram_panel", None), "_service", None)
        if service is None or key is None:
            return 0
        chat = service.chat(ChatKey("telegram", key.account_id, key.chat_id))
        return chat.unread_count if chat is not None else 0

    def _play_sound(self, *_args):
        if not is_quiet_hours_active():
            self.main_window.telegram_message_background_sound.play()

    def _do_open(self, target):
        self.main_window.restore_window()
        wx.CallAfter(self.main_window.telegram_panel.show_chat, target.key)


def telegram_toasts(window) -> TelegramToasts | None:
    """The window's manager, made for its first Telegram toast; None where
    WinZapp shows no Windows toasts."""
    if sys.platform != "win32":
        return None
    toasts = getattr(window, "telegram_toasts", None)
    if toasts is None:
        toasts = window.telegram_toasts = TelegramToasts(window)
    return toasts


def announce(window, text, target, *, names_chat) -> None:
    """Say *text*; in the background, where WinZapp does not speak unless the
    user asked for it, show it. *names_chat*: not while Settings keep the
    content of messages out of notifications."""
    general = window.settings.get("general", {})
    level = notification_content_level(window.settings)
    toasts = None
    if (not window_in_front(window) and general.get("notifications_enabled", True)
            and general.get("show_tray_icon", True) and (level == "full" or level == "name" and not names_chat)):
        toasts = telegram_toasts(window)
    if toasts is None:
        window.output(text)
    else:
        toasts.send("Telegram", text, target, sound_event="")


def clear_all_toasts(window) -> None:
    toasts = getattr(window, "telegram_toasts", None)
    if toasts is not None:
        toasts.clear_all()


def clear_open_chat_toast(window) -> None:
    """Back to the window, whose open Telegram chat has the toast: opening the
    chat again, which would take it away, never comes."""
    toasts = getattr(window, "telegram_toasts", None)
    panel = getattr(window, "telegram_panel", None)
    chat = getattr(panel, "_current_chat", None)
    if toasts is not None and chat is not None and panel.messages_pane.IsShownOnScreen():
        toasts.clear_for_chat(chat.key)
