"""Common completion and destination selection for user-initiated actions."""

from __future__ import annotations

import wx
import pyperclip

from .panel_dialogs import Choice, choose


def accepts(chat, kind):
    if chat.is_forum and not chat.key.topic_id:
        return False
    if kind == "messageVoiceNote":
        return chat.can_send_voice
    if kind == "messageDocument":
        return chat.can_send_documents
    if kind in ("messageAudio", "messagePhoto", "messageVideo", "messageVideoNote", "messagePoll",
                "messageSticker", "messageAnimation"):
        return kind in chat.media_permissions
    return chat.can_send


class TelegramOperationsMixin:
    def _chat_in_view(self, view):
        if view == "chats":
            return self._selected_chat()
        if view == "shared_chats":
            combined = getattr(self.main_window, "combined_chats_panel", None)
            if combined is not None and combined.IsShownOnScreen() and (row := combined.selected()) is not None:
                return combined.sources.telegram_chat(row.key)
            return None
        return self._current_chat

    def _after_operation(self, future, success=None, *, failed="telegram_action_failed", valid=None, fallback=None):
        service = self._service

        def finish():
            if self.IsBeingDeleted() or self._service is not service or (valid is not None and not valid()):
                return
            try:
                result = future.result()
            except Exception:
                if fallback is not None:
                    fallback()
                elif failed:
                    self._set_status(failed)
            else:
                if callable(success):
                    success(result)
                elif success:
                    self._set_status(success)

        future.add_done_callback(lambda _: wx.CallAfter(finish))

    def _selection_is(self, view, chat_key, message_id=None):
        if view == "shared_chats":
            chat = self._chat_in_view(view)
            return chat is not None and chat.key == chat_key
        if not self.IsShownOnScreen() or self.auth_pane.IsShown():
            return False
        if view == "chats":
            chat = self._selected_chat()
            return bool(chat and chat.key == chat_key)
        if view == "calls":
            call = self._selected_call()
            return bool(call and call.key == chat_key and call.message_id == message_id)
        message = self._selected_message()
        return bool(self.messages_pane.IsShown() and message and message.key == chat_key
                    and message.message_id == message_id)

    def _copy_to_clipboard(self, value, done="telegram_copied"):
        if not value:
            return
        try:
            pyperclip.copy(value)
        except pyperclip.PyperclipException:
            self._set_status("msg_copy_error")
        else:
            self._set_status(done)

    def _select_destination(self, title, *, kind="messageText"):
        """*kind*: what is to be sent there, a message's kind or several."""
        service = self._service
        if service is None:
            return None
        kinds = (kind,) if isinstance(kind, str) else kind
        chats = (*service.chats(), *service.chats(archived=True))
        choices = []
        for chat in chats:
            if not all(accepts(chat, item) for item in kinds):
                continue
            identity = service.chat_identity(chat.key)
            title_label = chat.title.strip() or self.i18n.t("telegram_unnamed_chat")
            label = ", ".join(part for part in (
                title_label, self.i18n.t("telegram_channel_label") if chat.is_channel else "",
                identity.mention if identity else "", self.i18n.t("archived_chats") if chat.archived else "",
            ) if part)
            choices.append(Choice(chat.key, label))
        if not choices:
            self._set_status("telegram_no_destinations")
            return None
        picked = choose(self, title.replace("&", ""), self.i18n.t("conversations").replace("&", ""), choices)
        if not picked or self._service is not service:
            return None
        current = service.chat(picked[0])
        if current is None or not all(accepts(current, item) for item in kinds):
            self._set_status("telegram_no_destinations")
            return None
        return current.key
