"""Per-chat Telegram translation, without a third-party provider."""

from collections import OrderedDict
from time import monotonic

import wx

from .panel_message_actions import message_identity
from .panel_translation import (
    ASSEMBLED, _message_text, _translation_error_status, telegram_translation_allowed, translation_target,
)


SETTING = "telegram_automatic_translation_chats"
RECENT_MESSAGES = 10
CACHE_LIMIT = 128


def translation_chat_setting(chat):
    if chat and chat.kind != "chatTypeSecret" and not chat.is_self:
        return f"{chat.key.account_id}:{chat.key.chat_id}"
    return ""


def translation_chats(window):
    app = getattr(window, "_app_settings", None)
    if not app:
        return {}
    try:
        read = getattr(app, "get_snapshot", app.get)
        raw = read(SETTING)
    except (OSError, ValueError, RuntimeError):
        return getattr(window, "_telegram_translation_choices", {})
    if not isinstance(raw, dict):
        raw = {}
    window._telegram_translation_choices = raw
    return raw


def automatic_translation_label(window, chat):
    key = translation_chat_setting(chat)
    if not key:
        return ""
    return "translation_auto_off" if translation_chats(window).get(key) is True else "translation_auto_on"


def automatic_candidates(chat, messages):
    return [message for message in reversed(messages) if not message.is_outgoing
            and telegram_translation_allowed(chat, message) and message.kind not in ASSEMBLED
            and _message_text(message)][:RECENT_MESSAGES]


def translation_cache_key(message, target):
    return message_identity(message), target, _message_text(message)


class TelegramAutoTranslationMixin:
    def _toggle_telegram_auto_translation(self, view):
        chat = self._chat_in_view(view)
        key = translation_chat_setting(chat)
        app = getattr(self.main_window, "_app_settings", None)
        if not (key and app and self._service):
            return

        def toggle(raw):
            values = dict(raw) if isinstance(raw, dict) else {}
            if values.pop(key, None) is not True:
                values[key] = True
            return values

        try:
            active = app.update(SETTING, toggle).get(key) is True
        except (OSError, ValueError, RuntimeError):
            self._set_status("telegram_action_failed")
            return
        self._set_status("telegram_auto_translation_on" if active else "telegram_auto_translation_off")
        self.__dict__.pop("_telegram_auto_retry", None)
        if translation_chat_setting(self._current_chat) == key and self.messages_pane.IsShown():
            self._refresh_messages()

    def _telegram_auto_target(self, chat):
        if automatic_translation_label(self.main_window, chat) == "translation_auto_off":
            return translation_target(self.main_window, self.i18n.language)
        return None

    def _apply_telegram_auto_translation(self, chat):
        service, target = self._service, self._telegram_auto_language
        if not (service and target and self.IsShownOnScreen() and self.messages_pane.IsShown()):
            return
        if getattr(self, "_telegram_auto_pending", None) or monotonic() < getattr(self, "_telegram_auto_retry", 0):
            return
        cache = self.__dict__.setdefault("_telegram_auto_results", OrderedDict())
        for message in automatic_candidates(chat, self._messages):
            key = translation_cache_key(message, target)
            if key not in cache:
                break
        else:
            return
        self._telegram_auto_pending = key
        future = service.message_action(*key[0], "translateMessageText", to_language_code=target, tone="")

        def finish(reply=None, *, failed=False):
            if self.IsBeingDeleted() or getattr(self, "_telegram_auto_pending", None) is not key:
                return
            self._telegram_auto_pending = None
            timer.Stop()
            if self._service is not service:
                return
            if failed:
                self._telegram_auto_retry = monotonic() + 60
                if self._current_chat and self._current_chat.key == chat.key and self.IsShownOnScreen():
                    status = _translation_error_status(future.exception()) if future.done() else "telegram_translation_timeout"
                    self._set_status(status)
                return
            result = reply.get("text") or ""
            cache[key] = result.strip() if isinstance(result, str) else ""
            if len(cache) > CACHE_LIMIT:
                cache.popitem(last=False)
            if self._current_chat and self.messages_pane.IsShown():
                self._refresh_messages()

        timer = wx.CallLater(45000, lambda: finish(failed=True))
        self._after_operation(future, finish, fallback=lambda: finish(failed=True))

    def _telegram_translated_body(self, chat, message, original):
        cache = getattr(self, "_telegram_auto_results", None)
        target = getattr(self, "_telegram_auto_language", None)
        if not cache or not target or not telegram_translation_allowed(chat, message):
            return original
        key = translation_cache_key(message, target)
        result = cache.get(key, "")
        if not result or result == key[2]:
            return original
        return f"{original} | {self.i18n.t('translation_result').format(text=result)}"
