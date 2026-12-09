"""Save the selected Telegram media through WinZapp's native file dialog."""

import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
import threading

import wx

from core.save_dialog_selection import schedule_deselect_extension
from core.save_location import resolve_save_dialog_folder
from .attachment_names import attachment_filename, attachment_wildcard
from .panel_message_actions import copy_allowed


def copy_attachment(source, target):
    target = Path(target)
    with NamedTemporaryFile(dir=target.parent, prefix=".winzapp-save-", delete=False) as handle:
        pending = Path(handle.name)
    try:
        shutil.copyfile(source, pending)
        os.replace(pending, target)
    finally:
        pending.unlink(missing_ok=True)


class TelegramDownloadsMixin:
    def _on_download(self, event=None):
        message = self._selected_message()
        if (self._service is None or not copy_allowed(self._current_chat, message, self._properties_for(message))
                or message.file_id is None or self._pending_file_id is not None):
            return
        self._pending_file_id = message.file_id
        self._pending_download_message = message
        self._refresh_action_buttons()
        future = self._pending_download_future = self._service.download_file(message.file_id)
        future.add_done_callback(lambda result: wx.CallAfter(self._on_download_response, result))

    def _on_download_response(self, future):
        if self.IsBeingDeleted() or future is not self._pending_download_future or self._pending_file_id is None:
            return
        try:
            file = future.result()
        except Exception:
            self._clear_pending_download()
            self._set_status("telegram_action_failed")
            return
        if not self._on_download_file_update(file):
            self._set_status("telegram_download_started")

    def _on_download_file_update(self, file):
        if self._pending_download_message is None or self._pending_file_id != file.get("id"):
            return False
        local = file.get("local") or {}
        if not local.get("is_downloading_completed"):
            return False
        self._finish_download(local.get("path", ""))
        return True

    def _clear_pending_download(self):
        self._pending_file_id = None
        self._pending_download_message = None
        self._pending_download_future = None
        self._update_message_actions()

    def _finish_download(self, source):
        message = self._pending_download_message
        service = self._service
        self._pending_download_message = None
        self._pending_download_future = None

        def still_available():
            return (self._service is service and service is not None and message is not None
                    and self._group_selection_is("current", message.key)
                    and copy_allowed(service.chat(message.key), message, self._properties_for(message)))

        if not still_available():
            self._clear_pending_download()
            return
        if not source or not Path(source).is_file():
            self._clear_pending_download()
            self._set_status("telegram_action_failed")
            return

        filename = attachment_filename(message, source, self.i18n.t("default_filename_generic"))
        wildcard = attachment_wildcard(filename, self.i18n.t("all_files"))
        with wx.FileDialog(self, self.i18n.t("save_as"),
                           defaultDir=resolve_save_dialog_folder(self.main_window.settings),
                           defaultFile=filename, wildcard=wildcard,
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            schedule_deselect_extension(Path(filename).stem)
            target = dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else None
        if not target or not still_available():
            self._clear_pending_download()
            return

        self.main_window.remember_save_folder(target)

        def finished(status):
            if not self.IsBeingDeleted() and self._service is service:
                self._clear_pending_download()
                self._set_status(status)

        def save():
            try:
                copy_attachment(source, target)
            except OSError:
                wx.CallAfter(finished, "telegram_action_failed")
            else:
                wx.CallAfter(finished, "telegram_download_complete")

        threading.Thread(target=save, name="winzapp-telegram-save", daemon=True).start()
