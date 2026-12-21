"""Transcribing a Telegram voice message or video on this computer, as in WhatsApp.

The conversation's flow (ui/transcription_flow.py) with what differs for a
Telegram message, the way the Status tab's flow does it
(ui/status_transcription_flow.py). The progress window, the queue of runs
without it, the processor re-run, the result window, the settings and what is
said are that flow's, unchanged.

* **The message** goes to the run in WhatsApp's shape (transcriptions.
  whatsapp_shaped()), so the same messages hold speech: voice notes, video
  notes, audio files, videos and audio or video documents, never animations.
* **The media** is TDLib's own file, read where TDLib keeps it (_Media): one
  TDLib already has is transcribed offline too, as WhatsApp's cached file is;
  otherwise TDLib downloads it, and a cancel stops a download the run started.
  Where Telegram lets nothing be kept, a file the run downloaded is deleted
  afterwards, as the media viewer's is.
* **The text** is kept in telegram/transcriptions.py, by chat and message id.
* **Hidden** is a blocked person's chat: Telegram's lists hide it as the vault
  hides a locked WhatsApp chat, and nothing of its notes is shown or said.
* **Deleted**: a message deleted for good during the run keeps nothing and
  shows nothing. TDLib does not say who deleted it (for everyone, for me, a
  cleared history), so the sentence is WhatsApp's for a message no longer in
  the conversation, not the one for a message deleted for everyone.
* **A late result** (a run without the progress window that ends after the
  user left the chat, Telegram or the window) opens nothing and moves no
  focus: the text is said instead of shown, and so is a failure that would
  have asked a question.
* **Protected content**: where Telegram lets nothing be copied out of a chat,
  the text opens in the read-only text window instead of the result window,
  whose Copy, Save and Insert would take it out; what the result window says
  is said there too.

Nothing here logs a chat, a message id or a word of the text.
"""

from __future__ import annotations

from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import replace
import logging
import os
from pathlib import Path
import time

import wx

from core import conversation_auto_ai
from core.transcription import _fileops, audio_prep, auto_queue, errors, message_run
from core.transcription import stored as stored_transcription
from ui.message_viewer import show_message_text
from ui.transcription_flow import (
    NOT_SAVED_I18N_KEYS, STORE_FAILED_I18N_KEY, MessageTranscriptionFlow, inline_speech, insertion_text,
    result_speech, split_result_notes,
)

from . import transcriptions
from .models import message_from_td
from .panel_content import downloaded_attachment_path
from .panel_downloads import STALLED_SECONDS
from .panel_message_actions import copy_allowed
from .presentation import sender_label
from .reaction_notice import window_in_front

#: Telegram's sentences for media the run could not get (WhatsApp's own name WhatsApp).
_MEDIA_STATUS_I18N_KEYS = {
    message_run.MEDIA_OFFLINE: "telegram_connection_lost",
    message_run.MEDIA_FAILED: "telegram_media_download_failed",
}
#: A blocked person's chat, hidden while the run went on: the text kept or not,
#: and an insertion refused (WhatsApp's sentences name the vault).
HIDDEN_I18N_KEY = "telegram_transcription_hidden_blocked"
HIDDEN_NOT_SAVED_I18N_KEY = "telegram_transcription_hidden_blocked_not_saved"
INSERT_REFUSED_I18N_KEY = "telegram_transcription_insert_refused_blocked"
FLOW_I18N_KEYS = (HIDDEN_I18N_KEY, HIDDEN_NOT_SAVED_I18N_KEY, INSERT_REFUSED_I18N_KEY,
                  *_MEDIA_STATUS_I18N_KEYS.values())

_READY = "authorizationStateReady"
#: How often a run waiting for TDLib looks whether it was cancelled.
_STEP_SECONDS = 0.25
#: How long a run waits for TDLib to say what it has of the file.
_ASK_SECONDS = 10.0


def _current_service(panel):
    """The panel's connection now; None once the panel is gone (closing)."""
    try:
        return getattr(panel, "_service", None) if panel else None
    except RuntimeError:
        return None


def _blocked(service, key) -> bool:
    # A private chat has its user's id (telegram/panel_bookmarks.py).
    return bool(service is not None and getattr(service, "is_blocked", lambda _: False)(key.chat_id))


def keep(settings, store, generation, message, value, existing=False):
    """Storing's SAVE_* answer for *value*, *message*'s transcription, by the
    rules WhatsApp's store answers with. *generation*: the store's when the
    run began; *existing*: a text already kept, only being marked, which the
    cache switches let through."""
    answer, value = keepable(settings, store, generation, message, value, existing)
    if answer == stored_transcription.SAVE_STORED:
        store.put(message, value)
    return answer


def keepable(settings, store, generation, message, value, existing=False):
    """keep()'s answer, and *value* as it would be kept, without keeping it:
    for several kept with one write (store.put_all())."""
    if message.send_state:
        # Its id changes once it is sent: kept under this one, nothing would read it.
        return stored_transcription.SAVE_UNSENT, value
    if store is None or store.generation != generation:
        # Signed out of Telegram meanwhile: not this account's file any more.
        return stored_transcription.SAVE_MISSING, value
    if store.was_deleted(message):
        return stored_transcription.SAVE_WITHDRAWN, value
    if not existing and not stored_transcription.may_cache(settings, value):
        return stored_transcription.SAVE_DISABLED, value
    previous = store.get(message)
    at = stored_transcription.decision_time(value)
    later = stored_transcription.next_decision_time(at if at is not None else time.time(), previous)
    if later != at:
        value = dict(value, at=later)
    return stored_transcription.SAVE_STORED, value


def write_into(field, text):
    """*text* into the message field where its caret is, spaced from what is
    around it, as WhatsApp's result window inserts it; the focus goes there."""
    start, end = field.GetSelection()
    if start != end:
        field.SetInsertionPoint(end)
    position = field.GetInsertionPoint()
    before = field.GetRange(position - 1, position) if position > 0 else ""
    piece = insertion_text(text, before, field.GetRange(position, position + 1))
    if piece:
        field.WriteText(piece)
    field.SetFocus()


def read_marked(marker, _key):
    """message_run's decrypt=: the run's media file only names TDLib's own
    file (_Media.fetch()), which is read in its place, as TDLib keeps it."""
    return Path(marker.decode("utf-8")).read_bytes()


class _Media:
    """Where a run finds its message's media: TDLib's own file.

    Made on the wx thread, used on the run's: message_run calls available()
    (its is_online) and then, when the file is not on disk, fetch(). The
    run's media file holds the path of TDLib's file, read by read_marked()
    in its place, so the recording is never copied: TDLib's file is the only
    one on disk, as it is for the player and the viewer.
    """

    def __init__(self, panel, message, same_account):
        self._panel = panel
        self._message = message
        #: Whether the account is still the one the run started on.
        self._same_account = same_account
        self._progress = getattr(panel, "_download_progress", {})
        #: The run, once it is made: its cancel is heard during a download.
        self.run = None
        #: Whether this run started the download, and so may cancel or delete
        #: it while neither the player nor the viewer has it (_in_use()).
        self.started = False
        self._path = None
        #: Whether TDLib was downloading the file already (for the player or
        #: the viewer) when the run asked; unknown counts as yes.
        self._active = True

    def _service(self):
        service = _current_service(self._panel)
        if (service is None or not self._same_account()
                or getattr(service, "authorization_state", None) != _READY):
            return None
        return service

    def _cancelled(self):
        run = self.run
        return run is not None and run.cancelled

    def _in_use(self):
        """Whether the player or the media viewer has the file now: theirs,
        then, to cancel or delete."""
        file_id = self._message.file_id
        try:
            playback = getattr(self._panel, "_playback", None)
            viewing = getattr(self._panel, "_viewing_file", None)
        except RuntimeError:
            return False  # The panel is gone, and its player and viewer with it.
        return viewing == file_id or getattr(playback, "file_id", None) == file_id

    def _wait(self, future, give_up):
        """*future*'s answer, waited for in short steps: None once the run is
        cancelled or *give_up()* says so."""
        while True:
            try:
                return future.result(timeout=_STEP_SECONDS)
            except FutureTimeout:
                if self._cancelled() or give_up():
                    return None

    def available(self) -> bool:
        """Whether the media can be had: TDLib has the whole file already
        (offline too, as WhatsApp's own cached file), or Telegram is signed in
        and connected to bring it (panel_connection.py)."""
        service, file_id = self._service(), self._message.file_id
        if service is None or not file_id:
            return False
        asked = time.monotonic()
        try:
            file = self._wait(service.request({"@type": "getFile", "file_id": file_id}),
                              lambda: time.monotonic() - asked > _ASK_SECONDS)
        except Exception:
            file = None
        local = (file or {}).get("local") or {}
        if local.get("is_downloading_completed"):
            try:
                self._path = downloaded_attachment_path(file)
                return True
            except OSError:
                pass  # Gone from the disk meanwhile: downloaded again.
        if file is not None:
            self._active = bool(local.get("is_downloading_active"))
        try:
            return not getattr(self._panel, "_connection_lost", False)
        except RuntimeError:
            return False

    def fetch(self, _msg, media_path) -> bool:
        """message_run's fetch_media: the media file names TDLib's file."""
        path = self._path or self._download()
        if path is None:
            return False
        os.makedirs(os.path.dirname(media_path), exist_ok=True)
        with open(media_path, "w", encoding="utf-8") as marker:
            marker.write(str(path))
        return True

    def _download(self):
        service, file_id = self._service(), self._message.file_id
        if service is None or not file_id:
            return None
        self.started = not self._active
        future = service.download_file(file_id, wait=True)
        since = time.monotonic()
        # For as long as the download gets on (panel_downloads._wait_for_file()).
        answer = self._wait(future, lambda: time.monotonic() - max(since, self._progress.get(file_id, 0))
                            > STALLED_SECONDS)
        if answer is None:
            if self.started and self._cancelled() and not self._in_use():
                service.request({"@type": "cancelDownloadFile", "file_id": file_id, "only_if_pending": False})
            return None
        return downloaded_attachment_path(answer)

    def drop(self) -> None:
        """Delete the file this run downloaded (panel_downloads._drop_file())."""
        service = self._service()
        if self.started and service is not None and not self._in_use():
            service.request({"@type": "deleteFile", "file_id": self._message.file_id})


class TelegramTranscriptionFlow(MessageTranscriptionFlow):
    """One transcription of one Telegram message. Built on the wx thread, used once."""

    # Deleted for good may be for everyone, for me or a cleared history: the
    # sentence that is true of all three (see the module docstring).
    _withdrawn_i18n_key = NOT_SAVED_I18N_KEYS[stored_transcription.SAVE_MISSING]

    def __init__(self, panel, message, inline=False, translate_to=""):
        self._message = message
        self._transcriptions = transcriptions.store_of(panel.main_window)
        self._generation = getattr(self._transcriptions, "generation", 0)
        self._media = None
        super().__init__(panel, self._msg, inline)
        service = self._service
        chat = service.chat(replace(message.key, topic_id=None)) if service is not None else None
        self._chat = chat or panel._current_chat
        self._offers_insert = bool(self._chat is not None and self._chat.can_send)
        self._may_copy = copy_allowed(self._chat, message, panel._properties_for(message))
        #: The language to translate the text into instead of showing it.
        self._translate_to = translate_to
        self._folder = ""
        #: While the result window is open (see _hidden_by_vault()).
        self._window_open = False

    @property
    def _service(self):
        """The panel's connection now: a run that waited its turn starts on
        the one the panel has then, not on one closed since."""
        return _current_service(self._panel)

    # The message as the run and stored.py read it, with what is stored for it
    # now: base-class code reads `_msg` again after minutes, as WhatsApp's own
    # flow reads its live record.
    @property
    def _msg(self):
        message, store = self._message, self._transcriptions
        return transcriptions.whatsapp_shaped(message, store.get(message) if store is not None else None)

    @_msg.setter
    def _msg(self, _value):
        pass

    def _same_account(self):
        store = self._transcriptions
        return store is None or store.generation == self._generation

    def targets(self, other):
        return type(other) is type(self) and (other._message.key.chat_id, other._message.message_id) == (
            self._message.key.chat_id, self._message.message_id)

    # ── The run ──────────────────────────────────────────────────────────────

    def _prepare(self):
        self._folder_context = _fileops.private_temp_dir(transcriptions.TEMP_PREFIX)
        self._folder = self._folder_context.__enter__()

    def _cleanup(self):
        media, self._media = self._media, None
        if media is not None and not self._may_copy and not self._message.is_outgoing:
            media.drop()  # Nothing of a chat that lets nothing be kept stays behind.
        context, self._folder_context, self._folder = getattr(self, "_folder_context", None), None, ""
        if context is not None:
            context.__exit__(None, None, None)

    def _make_first_run(self, on_progress, on_finished):
        mw = self._main_window
        stored_models_dir, references = self._install_wide_models()
        media = self._media = _Media(self._panel, self._message, self._same_account)
        run = message_run.MessageTranscription(
            self._msg,
            mw.settings,
            mw.key,
            self._folder,
            self._folder,
            stored_models_dir=stored_models_dir,
            ui_language=getattr(self._i18n, "language", ""),
            external_references=references,
            find_ffmpeg=mw._find_api_ffmpeg,
            is_online=media.available,
            fetch_media=media.fetch,
            decrypt=read_marked,
            on_phase=self._on_phase,
            on_progress=on_progress,
            on_finished=on_finished,
        )
        media.run = run
        self._run = run
        return run

    # ── Where the user is ────────────────────────────────────────────────────

    def _late(self):
        """Whether the result comes when nobody waits for it on screen: the
        chat is not open, or, after a run without the progress window,
        WinZapp is not in front."""
        panel = self._panel
        if not panel or panel.IsBeingDeleted() or not panel.IsShownOnScreen():
            return True
        chat = panel._current_chat
        if chat is None or chat.key != self._message.key:
            return True
        return self._background and not window_in_front(self._main_window)

    def _finish(self, run, result, error):
        if not self._late():
            super()._finish(run, result, error)
            return
        # No question about the processor: it would open over whatever the
        # user is doing. The failure is said instead.
        audio_prep.discard(getattr(run, "prepared_handover", None))
        self._report(run, result, error)

    def _report(self, run, result, error):
        if (error is not None and getattr(error, "code", None) == errors.MEDIA_NOT_DOWNLOADED
                and getattr(run, "media_status", None) in _MEDIA_STATUS_I18N_KEYS):
            self._say_after_focus(self._i18n.t(_MEDIA_STATUS_I18N_KEYS[run.media_status]), failed=True)
            return
        super()._report(run, result, error)

    def _offer_settings(self, sentence):
        if self._late():
            self._say_after_focus(sentence, failed=True)
            return
        super()._offer_settings(sentence)

    def _open_result_window(self, result, announcement, notes):
        if self._hidden_by_vault():
            return
        if self._translate(result.text):
            return
        if self._late():
            spoken, shown = split_result_notes(announcement, notes)
            kept = tuple(note for note in shown if note.i18n_key in (*NOT_SAVED_I18N_KEYS.values(), STORE_FAILED_I18N_KEY))
            self._say_after_focus(inline_speech(self._i18n, result.text, spoken + kept))
            return
        if not self._may_copy:
            self._show_read_only(result, announcement, notes)
            return
        self._window_open = True
        try:
            super()._open_result_window(result, announcement, notes)
        finally:
            self._window_open = False

    def _show_read_only(self, result, announcement, notes):
        """The read-only text window, with the notes above the text as in the
        result window, and what that window says said once it is up: Telegram
        lets nothing be copied out of this chat, and the result window's Copy,
        Save and Insert would."""
        i18n = self._i18n
        _spoken, shown = split_result_notes(announcement, notes)
        name = self._title_name()
        title = (i18n.t("transcription_result_title").format(name=name) if name
                 else i18n.t("transcription_progress_title"))
        text = "\n\n".join((*(i18n.t(note.i18n_key).format(**note.values) for note in shown), result.text))
        show_message_text(self._main_window, text, title=title, allow_copy=False)
        # After the window's own announcement, as the result window says it.
        wx.CallAfter(self._main_window.output, result_speech(i18n, announcement, notes, window=True))

    def _present_inline(self, result, announcement, notes):
        if not self._hidden_by_vault() and self._translate(result.text):
            self._repaint_row()
            return
        super()._present_inline(result, announcement, notes)

    def _translate(self, text):
        """Transcribe and translate: the translation instead of the text."""
        if not self._translate_to or self._late():
            return False
        self._focus_message()
        self._panel._request_telegram_translation(self._message, transcript=text, language=self._translate_to)
        return True

    # ── What differs from a WhatsApp message ─────────────────────────────────

    def _hidden_by_vault(self):
        # Asked again after the result window only to refuse "Insert into the
        # message", with the vault's sentence: Telegram's own is said by
        # _insert_into_message_field(), which asks itself.
        return not self._window_open and _blocked(self._service, self._message.key)

    def _say_hidden_by_vault(self, kept):
        if not kept:
            self._play_error_sound()
        wx.CallAfter(self._main_window.output, self._i18n.t(HIDDEN_I18N_KEY if kept else HIDDEN_NOT_SAVED_I18N_KEY))

    def _withdrawn_now(self):
        store = self._transcriptions
        return bool(store is not None and store.was_deleted(self._message))

    def _save(self, value, existing=False):
        return keep(self._main_window.settings, self._transcriptions, self._generation, self._message, value,
                    existing)

    def _delete(self, on_done):
        message, store = self._message, self._transcriptions
        if store is None or store.generation != self._generation:
            on_done(False)
            return
        entry = store.entry(message)
        value = stored_transcription.tombstone(stored_transcription.next_decision_time(time.time(), store.get(message)))

        def finish(ok):
            if not ok:
                store.restore(message, value, entry)
            on_done(ok)
        try:
            store.put(message, value, on_written=lambda ok: wx.CallAfter(finish, ok))
        except transcriptions.StoreUnreadable:
            on_done(False)

    def _title_name(self):
        chat = self._chat
        title = chat.title.strip() if chat is not None else ""
        if chat is not None and chat.is_group and not self._message.is_outgoing:
            who = sender_label(self._main_window, self._service, chat, self._message)
            if who and who != title:
                return f"{who}, {title}" if title else who
        return title

    def _repaint_row(self):
        panel = self._panel
        chat = panel._current_chat if panel and not panel.IsBeingDeleted() else None
        if chat is not None and chat.key == self._message.key and not self._hidden_by_vault():
            panel._refresh_messages()

    def _focus_message(self):
        if self._hidden_by_vault() or self._late():
            return
        panel = self._panel
        index = panel._message_row_for(self._message.message_id)
        if index is not None:
            panel._focus_message_row(index)
        elif panel.messages_list.IsShown():
            panel.messages_list.SetFocus()

    def _insert_into_message_field(self, text):
        if _blocked(self._service, self._message.key):
            # Blocked while the window was open: its chat was closed, and the
            # message field would carry the text into the next one.
            self._play_error_sound()
            wx.CallAfter(self._main_window.output, self._i18n.t(INSERT_REFUSED_I18N_KEY))
            return
        if self._late():
            return
        field = self._panel._writing_field()
        if not field.IsEnabled():
            self._focus_message()
            return
        write_into(field, text)


# ── The keys ─────────────────────────────────────────────────────────────────


def open_or_transcribe(panel, message):
    """Alt+Shift+T: the saved transcription when there is one, a run otherwise."""
    flow = TelegramTranscriptionFlow(panel, message)
    if stored_transcription.saved_transcription(flow._msg, flow._selection) is not None:
        flow.show_saved()
    else:
        flow.start()


def transcribe_inline(panel, message):
    """Alt+Shift+N (or Enter and Space when they transcribe): into the line."""
    flow = TelegramTranscriptionFlow(panel, message, inline=True)
    if stored_transcription.saved_transcription(flow._msg, flow._selection) is not None:
        flow.inline_saved()
    else:
        flow.start()


def transcribe_again(panel, message):
    TelegramTranscriptionFlow(panel, message).start()


def delete_transcription(panel, message):
    TelegramTranscriptionFlow(panel, message).delete_saved()


def transcribe_and_translate(panel, message, language):
    """A run whose text is then translated (panel_translation.py) instead of shown."""
    TelegramTranscriptionFlow(panel, message, translate_to=language).start()


# ── Runs without a window ────────────────────────────────────────────────────


def run_without_window(panel, message, shaped, same_account, protected, attach, install_models):
    """One run of *message* (*shaped*: as whatsapp_shaped() gave it) on the
    calling thread, with no window, sound or speech: the automatic queue's
    worker or a bulk run's (panel_bulk_transcription.py). (run, result, error).

    *attach(run)* is told of the run before it starts, so that a cancel
    reaches it, and *attach(None)* once it has ended; *install_models()*
    gives the install-wide models folder and references. Where Telegram lets
    nothing be kept (*protected*), a file the run downloaded is deleted
    afterwards."""
    outcome = {}

    def finished(result, error):
        outcome["result"], outcome["error"] = result, error

    mw = panel.main_window
    stored_models_dir, references = install_models()
    media = _Media(panel, message, same_account)
    with _fileops.private_temp_dir(transcriptions.TEMP_PREFIX) as folder:
        run = message_run.MessageTranscription(
            shaped, mw.settings, mw.key, folder, folder,
            stored_models_dir=stored_models_dir,
            ui_language=getattr(mw.i18n, "language", ""),
            external_references=references,
            find_ffmpeg=mw._find_api_ffmpeg,
            is_online=media.available,
            fetch_media=media.fetch,
            decrypt=read_marked,
            on_finished=finished,
        )
        media.run = run
        attach(run)
        try:
            run.start()
            run.join()
        finally:
            attach(None)
            if protected:
                media.drop()
    return run, outcome.get("result"), outcome.get("error")


# ── Automatic transcription of what arrives ──────────────────────────────────


def _auto_wanted(settings) -> bool:
    # WhatsApp's switch and scope: Telegram chats have no box of their own, so
    # under "only the conversations you choose" none is chosen.
    return auto_queue.enabled(settings) and conversation_auto_ai.default_allowed(settings)


def queue_arrival(panel, raw) -> None:
    """A message that just arrived (TDLib's raw updateNewMessage), queued for automatic
    transcription by WhatsApp's rules (auto_queue.eligible()): received,
    recent, short enough, not decided yet. Channel posts are left alone, as
    WhatsApp's channels are, and so are blocked people's chats, as locked ones
    are; muted and archived chats are transcribed, as in WhatsApp."""
    mw = panel.main_window
    try:
        settings = mw.settings
        service = panel._service
        if not _auto_wanted(settings) or service is None or raw.get("is_outgoing"):
            return
        message = message_from_td(raw, panel.account_id)
        if not transcriptions.transcribable(message):
            return
        chat = service.chat(message.key)
        if chat is None or chat.is_channel or _blocked(service, message.key):
            return
        store = transcriptions.store_of(mw)
        if store is None:
            return
        shaped = transcriptions.whatsapp_shaped(message, store.get(message))
        if not auto_queue.eligible(shaped, max_age=auto_queue.local_max_age_seconds(settings)):
            return
        _backend, model = stored_transcription.selection_from_settings(settings)
        if model != "auto" and not stored_transcription.cache_enabled_for(settings, model):
            return
        run = _AutoRun(panel, message, store, shaped, protected=not copy_allowed(chat, message))
        mw._auto_transcription_queue_get().submit(
            ("telegram", message.key.account_id, message.key.chat_id, message.message_id),
            ("telegram", str(message.message_id), run))
    except Exception as exc:
        # Whatever this does must never cost the arrival of a message.
        logging.warning("[transcription] could not queue an automatic Telegram transcription: %s",
                        type(exc).__name__)


class _AutoRun:
    """One automatic run, called on the automatic queue's worker thread
    (main_window/auto_transcription.py): never a window, a sound or speech."""

    def __init__(self, panel, message, store, shaped, protected=False):
        self._panel, self._message, self._store, self._shaped = panel, message, store, shaped
        self._generation = store.generation
        self._protected = protected

    def _same_account(self):
        return self._store.generation == self._generation

    def __call__(self):
        mw = self._panel.main_window
        if (not _auto_wanted(mw.settings) or not self._same_account()
                or _blocked(_current_service(self._panel), self._message.key)):
            return

        def attach(run):
            with mw._auto_transcription_lock_get():
                mw._auto_transcription_current = run
            queue = getattr(mw, "_auto_transcription_queue", None)
            if run is not None and queue is not None and queue.stopped:
                run.cancel()  # Quitting got here first: its cancel missed this run.

        run, result, error = run_without_window(self._panel, self._message, self._shaped, self._same_account,
                                                self._protected, attach, mw._auto_install_wide_models)
        if error is not None:
            mw._auto_transcription_failed(error, getattr(run, "resolution", None))
            return
        mw._auto_pause_notices_get().forget()
        if result is not None and not result.is_empty:
            wx.CallAfter(self.store, result)

    def store(self, result):
        """Back on the wx thread: keep the text in the line, and redraw it."""
        mw, message, store = self._panel.main_window, self._message, self._store
        if not _auto_wanted(mw.settings) or not self._same_account() or store.was_deleted(message):
            return
        if store.get(message) is not None:
            return  # The user got there first (a run by hand, or a deletion).
        value = stored_transcription.with_result(None, stored_transcription.record_from_result(
            result, stored_transcription.next_decision_time(time.time()), inline=True))
        if not stored_transcription.may_cache(mw.settings, value):
            return
        try:
            store.put(message, value)
        except Exception as exc:
            logging.warning("[transcription] storing an automatic Telegram transcription failed: %s",
                            type(exc).__name__)
            return
        panel = self._panel
        if (panel and not panel.IsBeingDeleted() and not _blocked(_current_service(panel), message.key)
                and panel._current_chat is not None and panel._current_chat.key == message.key):
            panel._refresh_messages()
