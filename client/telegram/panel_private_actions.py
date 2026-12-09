"""Private replies from groups and copies in Telegram Saved Messages."""

from __future__ import annotations

from .models import ExternalReply
from .panel_message_actions import copy_allowed, message_identity


class TelegramPrivateActionsMixin:
    def _saved_chat(self, action, failed):
        service = self._service

        def create(user_id):
            if not isinstance(user_id, int) or not user_id:
                failed()
                return
            request = service.request({"@type": "createPrivateChat", "user_id": user_id, "force": False})

            def result(raw):
                chat = service.remember_chat(raw)
                if chat is None:
                    failed()
                else:
                    action(chat)

            self._after_operation(request, result, fallback=failed)

        if service.own_user_id:
            create(service.own_user_id)
        else:
            self._after_operation(service.request({"@type": "getMe"}), lambda user: create(user.get("id")), fallback=failed)

    def _open_saved_messages(self):
        if not self._can_open_group_dialog() or self._voice_pending():
            return

        def opened(chat):
            if self._can_open_group_dialog() and not self._voice_pending():
                self._open_chat_preview(chat)

        self._saved_chat(opened, lambda: self._set_status("telegram_action_failed"))

    def _can_reply_privately(self, message):
        return bool(self._service and self._current_chat and self._current_chat.is_group
                    and message and not message.is_outgoing and not message.sender_is_chat and message.sender_id
                    and self._service.is_regular_user(message.sender_id) and not self._voice_pending())

    def _on_reply_privately(self):
        source = self._selected_message()
        if not self._can_reply_privately(source):
            return
        service = self._service
        allowed = (self._properties_for(source) or {}).get("can_be_replied_in_another_chat")
        future = service.request({"@type": "createPrivateChat", "user_id": source.sender_id, "force": False})

        def opened(raw):
            chat = service.remember_chat(raw)
            if chat is None or not chat.can_send or self._voice_pending():
                self._set_status("telegram_action_failed")
                return
            self._open_chat_preview(chat)
            if self._current_chat is None or self._current_chat.key != chat.key:
                return
            if allowed:
                self._reply_to = ExternalReply(source.key, source.message_id)
                label = self.i18n.t("telegram_replying")
                self.reply_status.SetLabel(label)
                self.main_window.output(label)
                self._refresh_action_buttons()
            self._focus_composer()

        self._after_operation(future, opened,
                              valid=lambda: self._selection_is("messages", *message_identity(source)))

    def _save_in_telegram(self):
        message = self._selected_message()
        if (message is None or self._saving_to_telegram or self._service is None
                or self._current_chat is None or self._current_chat.is_self):
            return
        service = self._service
        self._saving_to_telegram = True

        def failed():
            self._saving_to_telegram = False
            self._set_status("telegram_action_failed")

        def save_to_chat(destination):
            source = service.chat(message.key)
            if destination.key == message.key or not copy_allowed(source, message):
                failed()
                return
            request = service.forward(destination.key, message.key, message.message_id, copy=False)

            def queued(response):
                self._saving_to_telegram = False
                messages = response.get("messages") or ()
                self._observe_share_result(messages[0] if messages else None)

            self._after_operation(request, queued, fallback=failed)

        self._saved_chat(save_to_chat, failed)
