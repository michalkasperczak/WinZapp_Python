"""Bring files from Telegram: to open, to play, and to save where the user says."""

from concurrent.futures import TimeoutError as FutureTimeout
import os
from pathlib import Path
import shutil
from tempfile import NamedTemporaryFile
import threading
from time import monotonic

import wx

from core.save_dialog_selection import schedule_deselect_extension
from core.save_location import resolve_save_dialog_folder
from .attachment_names import attachment_filename, attachment_wildcard
from .panel_message_actions import copy_allowed

#: For how long a download may bring nothing before it counts as failed.
STALLED_SECONDS = 60
#: A file that is already here, or comes at once, opens without a word.
_SAY_DOWNLOADING_AFTER_MS = 500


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
    def _init_downloads(self):
        self._download_progress = {}  # {file id: when its download last got on}

    def _on_file_progress(self, file):
        self._download_progress[file.get("id")] = monotonic()

    def _fetch_file(self, file_id):
        """Download a file, saying so as WhatsApp does when it takes a moment."""
        service = self._service
        future = service.download_file(file_id, wait=True)

        def announce():
            if not (future.done() or self.IsBeingDeleted()) and self._service is service:
                self.main_window.output(self.i18n.t("downloading"))

        if not future.done():
            wx.CallLater(_SAY_DOWNLOADING_AFTER_MS, announce)
        return future

    def _wait_for_file(self, future, file_id):
        """The answer to a download, however long it takes while it gets on.
        For a thread of its own."""
        while True:
            try:
                return future.result(timeout=STALLED_SECONDS)
            except FutureTimeout:
                if future.done() or monotonic() - self._download_progress.get(file_id, 0) > STALLED_SECONDS:
                    raise

    def _drop_file(self, file_id, future, at_once=False):
        """Delete a file there was only to see, with what has come of it."""
        service = self._service

        def delete():
            if self._service is service:
                service.request({"@type": "deleteFile", "file_id": file_id})

        if not future.done():
            service.request({"@type": "cancelDownloadFile", "file_id": file_id, "only_if_pending": False})
        if at_once:
            delete()
        else:
            wx.CallLater(1000, delete)  # Once the player has let go of it.

    def _report_late(self, key, **fields):
        """Say how something the user waits for ended, wherever they are now."""
        if self.IsBeingDeleted():
            return
        self._set_status(key, announce=False, **fields)
        self.main_window.output(self.i18n.t(key).format(**fields) if fields else self.i18n.t(key))

    def _on_download(self, event=None):
        message, service = self._selected_message(), self._service
        if (service is None or message is None or not message.file_id
                or not copy_allowed(self._current_chat, message, self._properties_for(message))):
            return
        target = self._ask_where_to_save(message)
        if not target or self._service is not service:
            return
        self.main_window.remember_save_folder(target)

        def failed():
            self._report_late("telegram_action_failed")

        def saved():
            self._remember_saved_attachment(message, target)
            self._report_late("telegram_download_complete")

        def downloaded(file):
            def save():
                try:
                    copy_attachment((file.get("local") or {}).get("path") or "", target)
                except OSError:
                    wx.CallAfter(failed)
                else:
                    wx.CallAfter(saved)

            if copy_allowed(service.chat(message.key), message, self._properties_for(message)):
                threading.Thread(target=save, name="winzapp-telegram-save", daemon=True).start()
            else:
                failed()

        self._after_operation(self._fetch_file(message.file_id), downloaded, fallback=failed)

    def _ask_where_to_save(self, message):
        filename = attachment_filename(message, "", self.i18n.t("default_filename_generic"))
        with wx.FileDialog(self, self.i18n.t("save_as"),
                           defaultDir=resolve_save_dialog_folder(self.main_window.settings),
                           defaultFile=filename, wildcard=attachment_wildcard(filename, self.i18n.t("all_files")),
                           style=wx.FD_SAVE | wx.FD_OVERWRITE_PROMPT) as dialog:
            schedule_deselect_extension(Path(filename).stem)
            return dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else ""
