"""What can be done with several selected Telegram messages at once.

The commands, keys and menu are those of the WhatsApp session
(ui/conversation_panel/bulk_messages.py): one question where one is needed,
and one spoken result however many messages there were. Transcribing them, or
deleting their transcriptions: panel_bulk_transcription.py.
"""

from __future__ import annotations

from concurrent.futures import Future
from functools import partial
import os
from pathlib import Path
import threading
from types import SimpleNamespace

import pyperclip
import wx

from core.message_copy_format import format_copied_message
from core.save_location import resolve_save_dialog_folder
from ui.conversation_panel.bulk_copy_files import set_clipboard_files_and_text
from ui.message_viewer import show_message_text

from .attachment_names import attachment_filename
from .models import is_failed
from .panel_action_catalog import Action
from .panel_bulk_transcription import TelegramBulkTranscriptionMixin
from .panel_downloads import copy_attachment
from .panel_message_actions import copy_allowed, message_delete_scopes, message_identity
from .panel_selection import TelegramSelectionMixin, succeeded
from .panel_translation import (
    _message_text, _translation_error_status, telegram_translation_available, translation_target,
)
from .presentation import sender_label
from .transcriptions import transcript_text


# TDLib's limit for one forwardMessages; deleting keeps to it too.
MESSAGES_PER_REQUEST = 100
# As many as WhatsApp translates in one go.
TRANSLATED_AT_ONCE = 50

# WhatsApp's bulk commands without a Telegram equivalent.
_UNAVAILABLE = Action("unavailable", "", "", keys=("messages.ID_SUMMARIZE_SELECTED",))


def chunks(ids):
    return [ids[start:start + MESSAGES_PER_REQUEST] for start in range(0, len(ids), MESSAGES_PER_REQUEST)]


def downloaded_path(future):
    """The file a downloadFile request brought, or ""."""
    local = (future.result().get("local") or {}) if succeeded(future) else {}
    path = local.get("path") or ""
    return path if path and local.get("is_downloading_completed") and Path(path).is_file() else ""


def unused_path(folder, name):
    base, extension = os.path.splitext(name)
    target, number = Path(folder, name), 1
    while target.exists():
        target, number = Path(folder, f"{base}_{number}{extension}"), number + 1
    return target


class TelegramBulkMessagesMixin(TelegramBulkTranscriptionMixin, TelegramSelectionMixin):
    # {(chat id, message id): batch} of forwarded messages on their way; replaced on every change.
    _bulk_sends = {}

    def _bulk_message_actions(self):
        """On top of the menu while messages are selected, and always there as
        keys: with nothing selected they say so, as in WhatsApp. In the list
        only, as Ctrl+Alt+Shift is also how AltGr types a capital Ć or Ę."""
        selected = bool(self._selected_items("messages"))
        own_chat = bool(self._current_chat and self._current_chat.is_self)

        def action(name, label, handler, *keys, context=True, args=()):
            return Action(name, label, handler, True, keys, list_only=True, context=selected and context, args=args,
                          submenu="mass_actions", bulk=True)

        # Cancel the bulk transcription under way, or show its texts together,
        # whatever is selected, as in WhatsApp.
        run_item = self._bulk_transcription_menu_key()

        return (
            action("copy_selected", "copy_selected", "_copy_selection", "messages.ID_BULK_COPY"),
            action("forward_selected", "forward_selected", "_forward_selection", "messages.ID_BULK_FORWARD"),
            action("save_telegram_selected", "telegram_save_selected_to_saved", "_save_selection_in_telegram",
                   "messages.ID_BULK_STAR", context=not own_chat),
            action("pin_selected", "pin_selected", "_pin_selection", "messages.ID_BULK_PIN", args=(True,)),
            action("unpin_selected", "unpin_selected", "_pin_selection", args=(False,)),
            action("save_selected", "save_selected", "_save_selection", "messages.ID_BULK_SAVE"),
            action("transcribe_selected", "transcribe_selected", "_start_bulk_transcription",
                   "messages.ID_BULK_TRANSCRIBE", args=(False,)),
            action("transcribe_selected_inline", "transcribe_selected_inline", "_start_bulk_transcription",
                   "messages.ID_BULK_TRANSCRIBE_INLINE", args=(True,)),
            action("translate_selected", "translate_selected", "_translate_selection",
                   "messages.ID_TRANSLATE_SELECTED"),
            action("delete_selected_transcriptions", "transcription_bulk_delete_menu",
                   "_delete_selected_transcriptions", "messages.ID_BULK_DELETE_TRANSCRIPTIONS"),
            action("delete_selected", "delete_selected", "_delete_selection", "messages.ID_BULK_DELETE"),
            Action("bulk_transcription", run_item or "bulk_transcription_show_menu", "_bulk_transcription_menu_item",
                   bool(run_item), list_only=True, context=bool(run_item), bulk=True),
        )

    def _is_unavailable_bulk_chord(self, chord):
        return chord in self._action_bindings(_UNAVAILABLE)

    # -- What every one of them needs ----------------------------------------

    def _selected_message_list(self):
        """The selected messages as last seen, oldest first."""
        loaded = {message.message_id: message for message in self._messages}
        return sorted((loaded.get(key, message) for key, message in self._selected_items("messages").items()),
                      key=lambda message: (message.date, message.message_id))

    def _bulk_messages(self):
        messages = self._selected_message_list()
        if not messages:
            self.main_window.output(self.i18n.t("bulk_no_message_selection"), interrupt=True)
        return messages

    def _messages_to_take_out(self):
        """The selected messages, to be copied, forwarded or saved; says so
        when the chat allows none of that."""
        messages = self._bulk_messages()
        if messages and self._current_chat.protected:
            self.main_window.output(self.i18n.t("telegram_bulk_protected"), interrupt=True)
            return []
        return messages

    def _end_message_selection(self, messages):
        """The action on *messages* has begun; it speaks for itself."""
        if self._current_chat is not None and self._current_chat.key == messages[0].key:
            self._clear_selection("messages")

    def _with_message_rights(self, messages, action):
        """*action* gets {message id: what Telegram allows with the message}.
        TDLib answers getMessageProperties from its own database."""
        service = self._service

        def ask(message):
            if message.message_id > 0 and (not message.send_state or is_failed(message)):
                return service.message_action(message.key, message.message_id, "getMessageProperties")
            sending = Future()
            sending.set_result({})
            return sending

        def answered(futures):
            action({message.message_id: future.result() if succeeded(future) else {}
                    for message, future in zip(messages, futures)})

        if service is not None:
            self._run_bulk([partial(ask, message) for message in messages], answered)

    # -- Copy and save -------------------------------------------------------

    def _copy_selection(self):
        messages = self._messages_to_take_out()
        if not messages:
            return
        self._with_message_rights(messages, partial(self._copy_messages, self._current_chat, messages))

    def _copy_messages(self, chat, messages, rights):
        """Texts as one block, a line each, and files as files, as in WhatsApp."""
        t = self.i18n.t
        content = [message for message in messages if message.text or message.file_id]
        allowed = [message for message in content if copy_allowed(chat, message, rights[message.message_id])]
        if not allowed:
            if content:
                self._say_none_allowed()
            else:
                self.main_window.output(t("copy_selected_nothing_to_copy"), interrupt=True)
            return
        text = "\n".join(
            format_copied_message(message.date, sender_label(self.main_window, self._service, chat, message)
                                  or chat.title, message.text, t("datetime_fmt"))
            for message in allowed if not message.file_id)
        files = [message for message in allowed if message.file_id]
        self._end_message_selection(messages)
        if files:
            self._set_status("telegram_download_started")

        def copied(futures):
            paths = [path for future in futures if (path := downloaded_path(future))]
            missing = len(content) - len(allowed) + len(files) - len(paths)
            try:
                if files:
                    done = set_clipboard_files_and_text(paths, text)
                else:
                    pyperclip.copy(text)
                    done = True
            except pyperclip.PyperclipException:
                done = False
            if self.IsShownOnScreen():
                key = ("msg_copy_error" if not done else "messages_copied_bulk_files_partial" if missing
                       else "messages_copied_bulk_files" if files else "messages_copied_bulk")
                self.main_window.output(t(key).format(count=missing), interrupt=True)

        self._run_bulk([partial(self._service.download_file, message.file_id, wait=True) for message in files], copied)

    def _save_selection(self):
        messages = self._messages_to_take_out()
        if not messages:
            return
        files = [message for message in messages if message.file_id]
        if not files:
            self.main_window.output(self.i18n.t("save_as_nothing_to_save_bulk"), interrupt=True)
            return
        service = self._service
        with wx.DirDialog(self, self.i18n.t("select_folder_dialog_title"),
                          defaultPath=resolve_save_dialog_folder(self.main_window.settings),
                          style=wx.DD_DEFAULT_STYLE) as dialog:
            folder = dialog.GetPath() if dialog.ShowModal() == wx.ID_OK else ""
        if not folder or self._service is not service:
            return
        # It takes a file's path and keeps the folder.
        self.main_window.remember_save_folder(os.path.join(folder, "x"))
        self._with_message_rights(files, partial(self._save_messages, files, folder))

    def _save_messages(self, files, folder, rights):
        service = self._service
        chat = service.chat(files[0].key)
        allowed = [message for message in files if copy_allowed(chat, message, rights[message.message_id])]
        if not allowed:
            self._say_none_allowed()
            return
        self._end_message_selection(files)
        self._set_status("telegram_download_started")

        def saved(copies):
            if not self.IsBeingDeleted() and self._service is service:
                for message, path in copies.items():
                    self._remember_saved_attachment(message, path)
                self._report_bulk("telegram_bulk_saved", len(copies), len(files) - len(copies))

        def downloaded(futures):
            sources = [(message, path) for message, future in zip(allowed, futures)
                       if (path := downloaded_path(future))]
            fallback = self.i18n.t("default_filename_generic")

            def save():
                copies = {}
                for message, source in sources:
                    target = unused_path(folder, attachment_filename(message, source, fallback))
                    try:
                        copy_attachment(source, target)
                    except OSError:
                        continue
                    copies[message] = target
                wx.CallAfter(saved, copies)

            threading.Thread(target=save, name="winzapp-telegram-save", daemon=True).start()

        self._run_bulk([partial(service.download_file, message.file_id, wait=True) for message in allowed], downloaded)

    # -- Forward -------------------------------------------------------------

    def _forward_selection(self):
        messages = self._messages_to_take_out()
        if not messages:
            return
        destination = self._select_destination(self.i18n.t("forward_selected_messages_title"),
                                               kind=tuple({message.kind for message in messages}))
        if destination is not None:
            self._forward_messages(messages, destination)

    def _save_selection_in_telegram(self):
        messages = self._messages_to_take_out()
        if not messages:
            return
        if self._current_chat.is_self:
            self._say_none_allowed()
            return
        self._saved_chat(lambda chat: self._forward_messages(messages, chat.key),
                         lambda: self._set_status("telegram_action_failed"))

    def _forward_messages(self, messages, destination):
        service, source = self._service, messages[0].key

        def forward(rights):
            chat = service.chat(source)
            ids = sorted(message.message_id for message in messages
                         if copy_allowed(chat, message, rights[message.message_id])
                         and rights[message.message_id].get("can_be_forwarded"))
            if not ids:
                self._say_none_allowed()
                return
            self._end_message_selection(messages)
            self._say_in_progress(len(ids))
            self._send_forwards(destination, source, ids, len(messages) - len(ids))

        self._with_message_rights(messages, forward)

    def _send_forwards(self, destination, source, ids, left_out):
        """Forward *ids*, at most 100 in a request, the earlier ones first.
        The result is spoken once Telegram has sent them all."""
        service = self._service
        batch = SimpleNamespace(sent=0, failed=left_out, pending=0)
        waiting = chunks(ids)

        def count(result):
            """One forwarded message as TDLib returned it, None if refused."""
            result = result or {"sending_state": {"@type": "messageSendingStateFailed"}}
            state = (result.get("sending_state") or {}).get("@type")
            key = result.get("chat_id"), result.get("id")
            early, _ = self._early_share_events.pop(key, (None, None))
            if state == "messageSendingStateFailed" or early is False:
                batch.failed += 1
            elif state != "messageSendingStatePending" or early:
                batch.sent += 1
            else:
                batch.pending += 1
                self._bulk_sends = {**self._bulk_sends, key: batch}

        def send_next():
            if not waiting:
                self._finish_forwards(batch)
                return
            part = waiting.pop(0)
            batch.pending += 1  # Nothing is reported while a request is out.

            def answered(results):
                batch.pending -= 1
                for result in (*results, *[None] * (len(part) - len(results))):
                    count(result)
                send_next()

            request = service.chat_action(destination, "forwardMessages", from_chat_id=source.chat_id,
                                          message_ids=part, send_copy=False, remove_caption=False)
            self._after_operation(request, lambda response: answered(response.get("messages") or ()),
                                  fallback=lambda: answered(()))

        send_next()

    def _observe_bulk_send(self, event):
        """Whether the message sent, or failed to be, is one of those forwarded together."""
        data = event.data or {}
        key = data.get("chat_id"), data.get("old_message_id") or data.get("message_id")
        batch = self._bulk_sends.get(key)
        if batch is None:
            return False
        self._bulk_sends = {other: value for other, value in self._bulk_sends.items() if other != key}
        batch.pending -= 1
        if event.kind == "sent":
            batch.sent += 1
        else:
            batch.failed += 1
        self._finish_forwards(batch)
        return True

    def _finish_forwards(self, batch):
        if batch.pending:
            return
        self._report_bulk("forward_done" if batch.sent == 1 else "forward_done_multiple", batch.sent, batch.failed)
        if batch.sent:
            self._play_effect("message_sent_sound")

    # -- Pin -----------------------------------------------------------------

    def _selection_all_pinned(self):
        messages = self._selected_message_list()
        return bool(messages) and all(message.is_pinned for message in messages)

    def _pin_selection(self, pin):
        messages = self._bulk_messages()
        targets = [message for message in messages if message.is_pinned is not pin]
        if not targets:
            if messages:
                self.main_window.output(self.i18n.t("mass_nothing_to_do"), interrupt=True)
            return
        service = self._service
        fields = {"disable_notification": True, "only_for_self": False} if pin else {}

        def change(rights):
            allowed = [message for message in targets if rights[message.message_id].get("can_be_pinned")]
            if not allowed:
                self._say_none_allowed()
                return
            self._end_message_selection(messages)
            self._say_in_progress(len(allowed))

            def report(futures):
                done = sum(map(succeeded, futures))
                self._report_bulk("success_pin_bulk" if pin else "success_unpin_bulk", done, len(targets) - done)

            self._run_bulk([partial(service.message_action, message.key, message.message_id,
                                    "pinChatMessage" if pin else "unpinChatMessage", **fields)
                            for message in allowed], report)

        self._with_message_rights(targets, change)

    # -- Translate -----------------------------------------------------------

    def _translate_selection(self):
        """Telegram's own translation of the selected texts, in one window."""
        chat, service = self._current_chat, self._service
        selected = self._bulk_messages()
        # A voice message or video with no text: its saved local transcription.
        transcripts = {message_identity(message): transcript_text(self.main_window, message) for message in selected}
        messages = [message for message in selected
                    if telegram_translation_available(chat, message, transcripts[message_identity(message)])]
        surplus = len(messages) - TRANSLATED_AT_ONCE
        messages = messages[:TRANSLATED_AT_ONCE]
        if not messages:
            if selected:
                self.main_window.output(self.i18n.t("translation_bulk_none"), interrupt=True)
            return
        language = translation_target(self.main_window, self.i18n.language)
        if not language:
            self._set_status("telegram_translation_language_invalid")
            return

        def translate(message):
            if _message_text(message):
                return service.message_action(message.key, message.message_id, "translateMessageText",
                                              to_language_code=language, tone="")
            return service.request({"@type": "translateText", "to_language_code": language, "tone": "", "text": {
                "@type": "formattedText", "text": transcripts[message_identity(message)], "entities": []}})

        def translated(rights, futures):
            if self._status_key == "translation_waiting":
                self._set_status("telegram_connected", announce=False)
            if (self._current_chat is None or self._current_chat.key != chat.key
                    or not self.IsShownOnScreen() or not self.messages_list.HasFocus()):
                return
            parts = []
            for message, future in zip(messages, futures):
                text = future.result().get("text") if succeeded(future) else ""
                if isinstance(text, str) and text.strip():
                    sender = sender_label(self.main_window, service, chat, message)
                    parts.append(f"{sender}: {text.strip()}" if sender else text.strip())
            if not parts:
                error = next((future.exception() for future in futures if not succeeded(future)), None)
                self._set_status(_translation_error_status(error))
                return
            if missing := len(selected) - max(0, surplus) - len(parts):
                parts.append(self.i18n.t("telegram_bulk_failed").format(count=missing))
            if surplus > 0:
                parts.append(self.i18n.t("telegram_bulk_translate_limit").format(
                    limit=TRANSLATED_AT_ONCE, count=surplus))
            # What Telegram has not said may be copied may not be.
            show_message_text(self.main_window, "\n\n".join(parts), title=self.i18n.t("translation_message"),
                              allow_copy=all(rights[message.message_id]
                                             and copy_allowed(chat, message, rights[message.message_id])
                                             for message in messages))

        self._set_status("translation_waiting")
        self._with_message_rights(messages, lambda rights: self._run_bulk(
            [partial(translate, message) for message in messages], partial(translated, rights)))

    # -- Delete --------------------------------------------------------------

    def _delete_selection(self):
        messages = self._bulk_messages()
        if not messages:
            return
        key, ids = self._current_chat.key, self._selected_items("messages").keys()

        def ask(rights):
            # A late answer must not open a question somewhere else.
            if (self._current_chat is not None and self._current_chat.key == key and self.IsShownOnScreen()
                    and self.messages_list.HasFocus() and self._selected_items("messages").keys() == ids):
                self._ask_delete_messages(messages, rights)

        self._with_message_rights(messages, ask)

    def _ask_delete_messages(self, messages, rights):
        t, chat, service = self.i18n.t, self._current_chat, self._service
        for_me, for_everyone = [], []
        for message in messages:
            for revoke, _, _ in message_delete_scopes(chat, rights[message.message_id], message):
                (for_everyone if revoke else for_me).append(message.message_id)
        deletable = {*for_me, *for_everyone}
        if not deletable:
            self._say_none_allowed()
            return
        prompt = t("telegram_bulk_delete_confirm").format(count=len(deletable))
        if len(deletable) < len(messages):
            prompt = f"{prompt}\n{t('telegram_bulk_left_out').format(count=len(messages) - len(deletable))}"
        prompt = "\n".join([prompt, *self._unlisted_note("messages", deletable)])
        revoked, kept = for_everyone, for_me
        if for_me and for_everyone:
            # For everyone where Telegram allows it, only from here where it does not, as in WhatsApp.
            rest = [message_id for message_id in for_me if message_id not in for_everyone]
            choices = [f"{t('delete_for_me')}: {len(for_me)}", f"{t('delete_for_everyone')}: {len(for_everyone)}"]
            if rest:
                choices[1] += f". {t('delete_for_me')}: {len(rest)}"
            with wx.SingleChoiceDialog(self, prompt, t("delete_messages_bulk_title"), choices) as dialog:
                index = dialog.GetSelection() if dialog.ShowModal() == wx.ID_OK else -1
            if index < 0:
                return
            revoked, kept = (for_everyone, rest) if index else ([], for_me)
        elif wx.MessageBox(prompt, t("delete_for_everyone" if for_everyone else "delete_for_me"),
                           wx.YES_NO | wx.NO_DEFAULT, self) != wx.YES:
            return
        if self._service is not service:
            return
        self._end_message_selection(messages)
        requests = [(ids, revoke) for group, revoke in ((revoked, True), (kept, False)) for ids in chunks(group)]
        asked = len(revoked) + len(kept)

        def report(futures):
            done = sum(len(ids) for (ids, _), future in zip(requests, futures) if succeeded(future))
            self._report_bulk("telegram_bulk_deleted", done, asked - done)

        self._run_bulk([partial(service.chat_action, chat.key, "deleteMessages", message_ids=ids, revoke=revoke)
                        for ids, revoke in requests], report)
