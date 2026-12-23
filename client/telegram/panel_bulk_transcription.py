"""Transcribing the selected Telegram messages at once, as in WhatsApp.

WhatsApp's bulk transcription (ui/conversation_panel/bulk_transcription.py)
runs here unchanged: the one question with its counts, one message after
another in the background with each start said, a failure counted (or, when
it means "not set up", stopping the run), the cancel, the closing tally, and
the texts together in the result window or in the context menu. The keys are
WhatsApp's too (Ctrl+Alt+Shift+T, N and Delete; panel_bulk_messages.py), and
with "Replace shortcuts with bulk actions" on, Alt+Shift+T, N and Delete
(panel_selection.py). What differs is what reaches a Telegram message:

* **The messages** go to the plan in WhatsApp's shape, with what is stored
  for them (transcriptions.whatsapp_shaped()), so the same ones are run,
  reused or skipped. Each is run as the automatic queue runs one
  (transcription_flow.run_without_window()) and its text kept as a single
  run keeps it (transcription_flow.keep()).
* **Hidden** is a blocked person's chat: blocking them stops the run, as
  locking a WhatsApp chat does, and only Telegram's sentence is said.
* **Gone**: a message deleted for good before its turn, or every one once
  signed out of Telegram, is skipped rather than run.
* **Protected content**: where Telegram lets nothing be copied out of the
  chat, the texts together open in the read-only text window, and a file a
  run downloaded is deleted afterwards.
* **Deleting** the selected messages' transcriptions asks WhatsApp's
  question, No by default, and writes the file once.

Nothing here logs a chat, a message id or a word of the text.
"""

from __future__ import annotations

from dataclasses import replace
import logging
import time

import wx

from core.transcription import bulk, errors
from core.transcription import stored as stored_transcription
from ui.conversation_panel.bulk_transcription import (
    BulkTranscriptionMixin, _BulkRun, note_answer, plan_agreed, start_worker, stored_value,
)
from ui.message_viewer import show_message_text

from . import transcriptions
from .panel_message_actions import copy_allowed
from .presentation import sender_label
from .reaction_notice import window_in_front

#: Said when blocking the person stops the run (WhatsApp's names the vault).
STOPPED_BLOCKED_I18N_KEY = "telegram_bulk_transcription_stopped_blocked"


def _flow():
    """transcription_flow.py, imported when used, as the single keys do: it
    pulls in what a run needs, which nobody should pay for before one."""
    from . import transcription_flow

    return transcription_flow


class TelegramBulkRun(_BulkRun):
    """WhatsApp's run state, with the Telegram messages its WhatsApp-shaped
    ones stand for and the store their texts go to."""

    stopped_hidden_key = STOPPED_BLOCKED_I18N_KEY

    def __init__(self, panel, key, order, the_plan, inline, messages, store, protected=()):
        super().__init__(key, order, len(the_plan.to_run), the_plan.skipped, inline)
        self._panel = panel
        #: {message id as whatsapp_shaped() writes it: the message}.
        self.messages = {str(message.message_id): message for message in messages}
        self.store = store
        self.generation = store.generation
        #: The messages whose downloaded file is deleted after their run.
        self.protected = frozenset(protected)

    @property
    def key(self):
        """The chat's key (WhatsApp's run calls it its jid)."""
        return self.jid

    def message(self, msg):
        return self.messages.get((msg.get("key") or {}).get("id", ""))

    def same_account(self) -> bool:
        return self.store.generation == self.generation

    def hidden(self, main_window) -> bool:
        flow = _flow()
        return flow._blocked(flow._current_service(self._panel), self.jid)

    def gone(self, msg) -> bool:
        message = self.message(msg)
        return message is None or not self.same_account() or self.store.was_deleted(message)

    def shown_in(self, panel) -> bool:
        return panel._bulk_open_chat() == self.jid


class TelegramBulkTranscriptionMixin(BulkTranscriptionMixin):
    """The selected messages transcribed, or their transcriptions deleted."""

    _bulk_transcription = None

    def _bulk_open_chat(self):
        """The key of the chat on screen now, or None."""
        chat = self._current_chat
        if chat is None or self.IsBeingDeleted() or not self.IsShownOnScreen():
            return None
        return chat.key

    def _bulk_transcription_menu_item(self):
        """The context menu's item about the run: cancel it, or show its texts."""
        if self._bulk_transcription_running():
            self._ask_cancel_bulk_transcription()
        else:
            self._on_show_bulk_transcriptions()

    def _start_bulk_transcription(self, inline):
        """Ctrl+Alt+Shift+T (*inline* False) and N (True): the selected
        messages, or, while a run is under way, the offer to cancel it."""
        if self._bulk_transcription_running():
            self._ask_cancel_bulk_transcription()
            return
        messages = self._bulk_messages()
        if not messages:
            return
        mw, chat, service = self.main_window, self._current_chat, self._service
        store = transcriptions.store_of(mw)
        if store is None or chat is None or service is None:
            self._set_status("telegram_action_failed")
            return
        _flow()  # Here, not first on the run's thread.
        selection = stored_transcription.selection_from_settings(mw.settings)
        shaped = [transcriptions.whatsapp_shaped(message, store.get(message)) for message in messages]
        the_plan = bulk.plan(shaped, [item["key"]["id"] for item in shaped], selection)
        generation = store.generation
        if not plan_agreed(self, the_plan) or self._service is not service or store.generation != generation:
            return
        protected = [message.message_id for message in messages
                     if not message.is_outgoing and not copy_allowed(chat, message, self._properties_for(message))]
        order = bulk.run_order(shaped, the_plan, selection)
        run = TelegramBulkRun(self, chat.key, order, the_plan, inline, messages, store, protected)
        self._bulk_transcription = run
        # Like the other bulk actions: the selection is spent.
        self._end_message_selection(messages)
        if inline:
            self._mark_bulk_saved_inline(run.jid, [msg for msg, saved in order if saved])
        start_worker(self, run)

    def _mark_bulk_saved_inline(self, jid, messages):
        """The texts already kept go into their lines at once, written once."""
        run, mw = self._bulk_transcription, self.main_window
        store, now = run.store, time.time()
        selection = stored_transcription.selection_from_settings(mw.settings)
        changes = []
        for msg in messages:
            message = run.message(msg)
            previous = store.get(message)
            value = stored_transcription.saved_transcription(
                transcriptions.whatsapp_shaped(message, previous), selection)
            if value is None or stored_transcription.is_inline(value):
                continue
            answer, marked = _flow().keepable(mw.settings, store, run.generation, message,
                                              stored_transcription.marked_inline(value, previous, now), existing=True)
            if answer == stored_transcription.SAVE_STORED:
                changes.append((message, store.entry(message), marked))
        if not changes:
            return

        def written(ok):
            if ok:
                return
            # As a deletion that could not be written: memory as the file is.
            for message, previous, marked in changes:
                store.restore(message, marked, previous)
            self._refresh_bulk_rows(jid)
            say = getattr(mw, "_say_transcription_not_stored", None)
            if say is not None:
                say()

        try:
            store.put_all([(message, marked) for message, _previous, marked in changes],
                          on_written=lambda ok: wx.CallAfter(written, ok))
        except transcriptions.StoreUnreadable:
            return
        self._refresh_bulk_rows(jid)

    def _refresh_bulk_rows(self, key):
        """The rows drawn again with their texts, in the run's chat only."""
        run = self._bulk_transcription
        if self._bulk_open_chat() == key and not (run is not None and run.hidden(self.main_window)):
            self._refresh_messages()

    # ── On the run's thread ──────────────────────────────────────────────────

    def _bulk_transcribe_one(self, run, msg):
        """(result, error) of one message."""
        message = run.message(msg)

        def attach(job):
            with run.lock:
                run.current = job
            if job is not None and run.cancelled.is_set():
                job.cancel()

        _job, result, error = _flow().run_without_window(
            self, message, msg, run.same_account, message.message_id in run.protected, attach,
            self._bulk_install_wide_models)
        if error is None and result is None:
            error = errors.TranscriptionError(errors.BACKEND_ERROR, "no report")
        return result, error

    # ── Back on the wx thread ────────────────────────────────────────────────

    def _store_bulk_transcription(self, jid, msg, result, inline_run=False, item=None):
        self._keep_run_transcription(self._bulk_transcription, msg, result, inline_run, item)

    def _keep_run_transcription(self, run, msg, result, inline_run=False, item=None):
        """*result* kept for *msg* of *run*: a bulk run, or a summary's voice
        step (panel_ai_summary.py), which keeps its texts as a bulk run does."""
        if run is None or run.hidden(self.main_window):
            # As in WhatsApp: nothing is kept for a chat hidden meanwhile.
            return
        message = run.message(msg)
        try:
            previous = run.store.get(message) if run.same_account() else None
            answer = _flow().keep(self.main_window.settings, run.store, run.generation, message,
                                  stored_value(previous, result, inline_run))
        except Exception as exc:
            logging.warning("[transcription] storing a bulk Telegram transcription failed: %s",
                            type(exc).__name__)
            answer = None
        note_answer(self, item, answer)
        if answer == stored_transcription.SAVE_STORED:
            self._refresh_bulk_rows(run.key)

    def _bulk_shown_entries(self, run):
        def current(msg_id):
            message = run.messages.get(msg_id)
            if message is None or not run.same_account() or run.store.was_deleted(message):
                return None
            return transcriptions.whatsapp_shaped(message, run.store.get(message))

        return bulk.shown_entries(run.entries, current,
                                  stored_transcription.selection_from_settings(self.main_window.settings))

    def _bulk_window_may_open(self, run):
        return run.shown_in(self) and window_in_front(self.main_window)

    def _on_show_bulk_transcriptions(self, event=None, spoken=""):
        """The texts of the run together, each headed by its sender, date and
        time as "Copy selected messages" writes them."""
        run = self._bulk_transcription
        if run is None or run.running or not run.entries:
            return
        mw = self.main_window
        if run.hidden(mw):
            return
        i18n = mw.i18n
        shown = self._bulk_shown_entries(run)
        service = self._service
        chat = service.chat(replace(run.jid, topic_id=None)) if service is not None else None
        if not shown or chat is None:
            # The tally the window would have said, then why it did not open.
            nothing = i18n.t("bulk_transcription_nothing_to_show")
            mw.output(f"{spoken} {nothing}" if spoken else nothing, interrupt=not spoken)
            return
        messages = {record["key"]["id"]: run.messages[record["key"]["id"]] for record, _text in shown}
        text = bulk.combined_text(
            shown, lambda record: sender_label(mw, service, chat, messages[record["key"]["id"]]) or chat.title,
            lambda record: record["messageTimestamp"], i18n.t("datetime_fmt"))
        title = i18n.t("bulk_transcription_window_title")
        if not all(copy_allowed(chat, message, self._properties_for(message)) for message in messages.values()):
            # The result window's Copy, Save and Insert would take the texts
            # out of a chat Telegram lets nothing be copied out of.
            show_message_text(mw, text, title=title, allow_copy=False)
            if spoken:
                wx.CallAfter(mw.output, spoken)
            return
        from ui.dialogs.transcription_result import TranscriptionResultDialog, default_file_name

        dialog = TranscriptionResultDialog(
            mw, mw, title, text, spoken=spoken, default_file=default_file_name(i18n, ""),
            **({} if chat.can_send else {"can_insert": False}))
        try:
            dialog.run()
            insert = dialog.insert_requested
        finally:
            dialog.Destroy()
        if not insert or run.hidden(mw) or self._bulk_open_chat() != run.jid:
            return
        field = self._writing_field()
        if field.IsEnabled():
            _flow().write_into(field, text)

    # ── Deleting ─────────────────────────────────────────────────────────────

    def _delete_selected_transcriptions(self):
        """Ctrl+Alt+Shift+Delete: the saved transcriptions of every model of
        the selected messages, after WhatsApp's one question, No first."""
        messages = self._bulk_messages()
        if not messages:
            return
        mw, i18n = self.main_window, self.i18n
        targets = [message for message in messages if transcriptions.holds_transcription(mw, message)]
        if not targets:
            mw.output(i18n.t("transcription_bulk_delete_none"), interrupt=True)
            return
        store, service = transcriptions.store_of(mw), self._service
        generation = store.generation
        dialog = wx.MessageDialog(
            mw, i18n.t("transcription_bulk_delete_question").format(count=len(targets)),
            i18n.t("transcription_progress_title"), wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION)
        try:
            answer = dialog.ShowModal()
        finally:
            dialog.Destroy()
        if answer != wx.ID_YES or self._service is not service or store.generation != generation:
            return
        key, now = targets[0].key, time.time()
        changes = [(message, store.entry(message),
                    stored_transcription.tombstone(stored_transcription.next_decision_time(now, store.get(message))))
                   for message in targets]

        def written(ok):
            if not ok:
                for message, previous, value in changes:
                    store.restore(message, value, previous)
            self._finish_transcriptions_delete(key, len(changes), len(changes) if ok else 0)

        try:
            store.put_all([(message, value) for message, _previous, value in changes],
                          on_written=lambda ok: wx.CallAfter(written, ok))
        except transcriptions.StoreUnreadable:
            self._finish_transcriptions_delete(key, len(changes), 0)

    def _finish_transcriptions_delete(self, key, count, deleted):
        """WhatsApp's sentence, and the rows drawn again without their texts."""
        if self._bulk_open_chat() == key:
            self._refresh_messages()
        t = self.i18n.t
        if deleted < count:
            self.main_window.output(t("transcription_bulk_delete_partial").format(
                count=deleted, failed=count - deleted), interrupt=True)
        else:
            self.main_window.output(t("transcription_bulk_deleted").format(count=deleted), interrupt=True)
