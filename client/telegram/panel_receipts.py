"""Show the selected Telegram message's delivery and read information, and
how often it was viewed, forwarded and commented on."""

from __future__ import annotations

import wx

from core.locale_format import preview_time_text

from .channel_info import post_statistics_lines
from .modal_windows import show_modal
from .panel_dialogs import InfoDialog, restore_focus, show_profile_text
from .presentation import message_body, receipt_label, sender_label


class TelegramReceiptsMixin:
    def _show_telegram_message_data(self):
        service, message, chat = self._service, self._selected_message(), self._current_chat
        if service is None or message is None or chat is None:
            return
        def valid():
            return self._selection_is("messages", message.key, message.message_id)

        statistics = []

        def show(extra=()):
            i18n = self.i18n
            current = service.chat(chat.key) or chat
            lines = (sender_label(self.main_window, service, current, message), preview_time_text(message.date, i18n),
                     receipt_label(i18n, current, message), *statistics,
                     message_body(self, message, chat=current) if not message.text else "", *extra)
            self._open_message_data(message, list(filter(None, lines)))

        def counted(raw):
            # TDLib's copy of the message has today's counts; the row's may be old.
            statistics.extend(post_statistics_lines(self.i18n, raw, channel=chat.is_channel))
            self._show_message_receipts(message, show, valid)

        if message.message_id > 0 and not message.send_state:
            future = service.message_action(message.key, message.message_id, "getMessage")
            self._after_operation(future, counted, valid=valid,
                                  fallback=lambda: self._show_message_receipts(message, show, valid))
        else:
            self._show_message_receipts(message, show, valid)

    def _open_message_data(self, message, lines):
        t = self.i18n.t
        if not self._can_report_message(message):
            show_profile_text(self, t("message_data"), lines)
            return
        previous = wx.Window.FindFocus()
        commands = (("report", t("telegram_report_message"), lambda event: self._report_message(message, dialog)),)
        with InfoDialog(self, t("message_data"), lines, commands) as dialog:
            show_modal(dialog)
        restore_focus(previous)

    def _show_message_receipts(self, message, show, valid):
        service = self._service
        properties = self._properties_for(message) or {}
        if message.is_outgoing and properties.get("can_get_read_date"):
            def read_date(result):
                stamp = result.get("read_date") if result.get("@type") == "messageReadDateRead" else None
                if stamp:
                    show([f"{self.i18n.t('status_read')}, {preview_time_text(stamp, self.i18n)}"])
                else:
                    show()
            future = service.message_action(message.key, message.message_id, "getMessageReadDate")
            self._after_operation(future, read_date, valid=valid, fallback=show)
        elif message.is_outgoing and properties.get("can_get_viewers"):
            def viewers(result):
                lines = []
                for entry in result.get("viewers") or ():
                    profile = service.user_identity(entry.get("user_id"))
                    if profile and profile.title:
                        stamp = preview_time_text(entry.get("view_date") or 0, self.i18n)
                        lines.append(f"{profile.title}, {self.i18n.t('status_read')}, {stamp}".rstrip(", "))
                show(lines)
            future = service.message_action(message.key, message.message_id, "getMessageViewers")
            self._after_operation(future, viewers, valid=valid, fallback=show)
        else:
            show()
