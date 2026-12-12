"""Quick chat shortcuts remain local to the active Telegram account."""

from __future__ import annotations

import wx

from core.quick_chats import QUICK_CHAT_DIGITS, quick_chat_assignment_label

from .models import ChatKey
from .panel_action_catalog import Action, quick_chat_assignment_actions


def telegram_quick_slots(settings):
    all_slots = settings.get("quick_chats")
    telegram = all_slots.get("telegram") if isinstance(all_slots, dict) else None
    return telegram if isinstance(telegram, dict) else {}


def quick_chat_key(settings, account_id, digit):
    value = telegram_quick_slots(settings).get(str(digit))
    if not isinstance(value, dict):
        return None
    try:
        return ChatKey("telegram", account_id, value.get("chat_id"), value.get("topic_id"))
    except ValueError:
        return None


def telegram_quick_chat_name(chat):
    return f"{chat.title}, {chat.topic_name}" if chat.topic_name else chat.title


class TelegramQuickChatsMixin:
    def _telegram_quick_chat_actions(self, view):
        ready = getattr(self._service, "authorization_state", None) == "authorizationStateReady"
        has_chat = None
        if ready and view == "chats":
            has_chat = self._selected_chat()
        elif ready and view == "messages":
            has_chat = self._current_chat
        assigned = telegram_quick_slots(self.main_window.settings) if ready else {}
        return (
            *(Action(f"quick_chat_open_{digit}", "quick_chat_open_shortcut", "_open_telegram_quick_chat",
                     str(digit) in assigned, (f"main.quick_chat_open[{digit}]",), context=False, args=(digit,))
              for digit in QUICK_CHAT_DIGITS),
            *quick_chat_assignment_actions(has_chat, enabled=bool(has_chat)),
        )

    def _assign_telegram_quick_chat(self, digit, chat=None):
        if self._service is None or self.auth_pane.IsShown():
            return
        if chat is None:
            focus = wx.Window.FindFocus()
            if focus is self.chats_list:
                chat = self._selected_chat()
            elif self._command_view(focus) == "messages":
                chat = self._current_chat
        if chat is None:
            self.main_window.output(self.i18n.t("quick_chat_no_focus"), interrupt=True)
            return
        settings = self.main_window.settings
        if not isinstance(settings.get("quick_chats"), dict):
            settings["quick_chats"] = {}
        slots = telegram_quick_slots(settings)
        settings["quick_chats"]["telegram"] = slots
        slots[str(digit)] = {"chat_id": chat.key.chat_id, "topic_id": chat.key.topic_id}
        self.main_window.save_settings()
        name = telegram_quick_chat_name(chat)
        self.main_window.output(self.i18n.t("quick_chat_assigned").format(digit=digit, name=name), interrupt=True)

    def _open_telegram_quick_chat(self, digit):
        service = self._service
        if service is None or self.auth_pane.IsShown():
            return
        key = quick_chat_key(self.main_window.settings, service.account_id, digit)
        if key is None:
            self.main_window.output(self.i18n.t("quick_chat_empty").format(digit=digit), interrupt=True)
            return

        def unavailable():
            self.main_window.output(self.i18n.t("quick_chat_unavailable").format(digit=digit), interrupt=True)

        self._open_chat_by_key(
            key, unavailable,
            lambda: quick_chat_key(self.main_window.settings, service.account_id, digit) == key)

    def show_chat(self, key):
        """Open the chat a Windows notification was shown for, or with None the view."""
        from main_window.content_panels import TELEGRAM_COMMAND

        TELEGRAM_COMMAND.execute(self.main_window)
        # While signing in or disconnected, the view that appeared says so.
        if key is not None and self._service is not None and not self.auth_pane.IsShown():
            self._open_chat_by_key(key, lambda: self._set_status("telegram_action_failed"), lambda: True)

    def _open_chat_by_key(self, key, unavailable, wanted):
        """Open a chat that may not be loaded yet, if it is still *wanted* by then."""
        service = self._service

        def valid():
            return self._service is service and self._can_open_group_dialog() and wanted()

        def open_chat(chat):
            if chat is not None:
                self._open_chat_preview(chat)
            else:
                unavailable()

        if (cached := service.chat(key)) is not None:
            open_chat(cached)
            return
        parent = ChatKey("telegram", service.account_id, key.chat_id)

        def open_result(result):
            chat = service.remember_chat(result)
            if chat is None or chat.key != parent or key.topic_id is None:
                open_chat(chat if chat is not None and chat.key == key else None)
                return

            def open_topic(topic):
                service.remember_forum_topics(parent, [topic])
                open_chat(service.chat(key))

            future = service.chat_action(parent, "getForumTopic", forum_topic_id=key.topic_id)
            self._after_operation(future, open_topic, valid=valid, fallback=unavailable)

        self._after_operation(service.chat_action(parent, "getChat"), open_result, valid=valid, fallback=unavailable)

    def _telegram_quick_chat_assignment_label(self, digit, account_id):
        slots = telegram_quick_slots(self.main_window.settings)
        key = quick_chat_key(self.main_window.settings, account_id, digit)
        lookup = getattr(self._service, "chat", None)
        assigned = lookup(key) if key is not None and lookup else None
        name = telegram_quick_chat_name(assigned) if assigned is not None else None
        return quick_chat_assignment_label(self.i18n, digit, occupied=str(digit) in slots, name=name)
