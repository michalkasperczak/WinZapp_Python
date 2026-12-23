"""Local transcriptions of Telegram messages, kept on this computer.

A WhatsApp transcription lives inside the message's own encrypted record
(core/transcription/stored.py). A Telegram message lives in TDLib's database,
which has no room for it, so the text has a file of its own next to that
database: ``<account>/telegram/transcriptions.wz``, encrypted with the
account's key like every other file WinZapp writes. One value per message,
keyed by chat and message id, in stored.py's own format (the text and its
model, the mark that it shows in the message's line, a deletion's tombstone),
so every rule of that module applies unchanged. Each value is kept with the
file it was made from (TDLib's remote.unique_id): media replaced by an edit
keeps the message id, and the old text is then not the message's any more.

The two defences docs/traps/transcription.md asks for hold by construction:
nothing Telegram sends is ever written here, so no copy from the server can
replace a text or bring back a deleted one, and a row looks its text up by id
each time it is drawn.

The values are read on first use and kept in memory, which is changed on the
wx thread only; each change is written whole on MainWindow's transcription
write queue (one thread, in order), into a temporary file that then replaces
the old one. A file that cannot be read now (locked, a disk error) is never
written over: nothing in it is offered, and storing fails, until a later
attempt reads it (a row drawn asks again, at most every few seconds). One that can never be read (damaged, or written under
another key) is set aside as ``transcriptions.wz.unreadable`` and a new one is
started, as nothing would ever read the old one again.

A message deleted for good (TDLib's updateDeleteMessages, is_permanent) takes
its value with it. Signing out of Telegram deletes the file: another account's
chats and messages have ids of their own, and one of them could otherwise show
this one's text.

Nothing here logs a chat, a message id or a word of the text.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
import time

from core.transcription import auto_queue, message_audio, stored
from core.utils import decrypt_json, encrypt_json

FILE_NAME = "transcriptions.wz"
#: A file that could never be read, kept aside instead of written over.
UNREADABLE_SUFFIX = ".unreadable"
#: The private folder a run downloads its media into (core/transcription/temp_sweep.py).
TEMP_PREFIX = "winzapp-telegram-transcription-"
#: How long a file that could not be read is left alone before a row asks again.
RETRY_SECONDS = 5.0
_clock = time.monotonic

_VOICE = ("messageVoiceNote", "messageAudio")
_VIDEO = ("messageVideo", "messageVideoNote")


class StoreUnreadable(Exception):
    """The file is there and could not be read: nothing is written over it."""


def whatsapp_shaped(message, value=None) -> dict:
    """*message* (a MessagePreview) in the shape the transcription code reads.

    message_run, message_audio and auto_queue know WhatsApp's records, and so
    know which messages hold speech: a voice note or an audio file is an
    audioMessage, a video or a video note a videoMessage, and a document is one
    when its type is audio or video. An animation (a GIF) has no sound and is
    none of them. *value*: the transcription stored for it, if any.
    """
    kind = message.kind
    msg_type = ("audioMessage" if kind in _VOICE else "videoMessage" if kind in _VIDEO
                else "documentMessage" if kind == "messageDocument" else kind)
    shaped = {
        "key": {"id": str(message.message_id), "fromMe": bool(message.is_outgoing)},
        "messageType": msg_type,
        "message": {msg_type: {"seconds": message.duration or 0, "mimetype": message.mime_type or ""}},
        "messageTimestamp": message.date,
    }
    if value is not None:
        shaped[stored.TRANSCRIPTION_KEY] = value
    return shaped


def transcribable(message) -> bool:
    """Whether *message* holds speech to transcribe, by WhatsApp's rule."""
    return message is not None and message_audio.is_transcribable(whatsapp_shaped(message))


def _value(main_window, message):
    # A picture's or a video's AI description put in its line is kept here too
    # (panel_ai_media.py), as in WhatsApp.
    kept = transcribable(message) or (message is not None and bool(message.file_id or message.sticker_file_id))
    store = store_of(main_window) if kept else None
    return store.get(message) if store is not None else None


def saved_value(main_window, message):
    """The transcription of *message* the model selected now made, or None."""
    value = _value(main_window, message)
    if value is None:
        return None
    return stored.saved_transcription(whatsapp_shaped(message, value),
                                      stored.selection_from_settings(getattr(main_window, "settings", None)))


def holds_transcription(main_window, message) -> bool:
    """Whether a transcription of any model is kept for *message*: what
    Alt+Shift+Delete deletes (ui/conversation_panel/transcription_delete.py)."""
    return bool(stored.results_of(_value(main_window, message)))


def transcript_text(main_window, message) -> str:
    """The saved transcription's text, to translate; "" when there is none."""
    value = saved_value(main_window, message) if transcribable(message) else None
    return value["text"].strip() if value is not None else ""


def enter_transcribes(panel, message) -> bool:
    """Whether Enter and Space transcribe *message* into its line rather than
    play or open it (Settings > User interface, as for WhatsApp)."""
    from ui.conversation_panel.message_list import enter_transcribes_voice

    return transcribable(message) and enter_transcribes_voice(panel)


def inline_toggle_label(panel, message) -> str:
    """The Alt+Shift+N item's name, WhatsApp's: transcribe into the line, or,
    when Enter does that, play or open."""
    from ui.conversation_panel.message_list import enter_transcribes_voice
    from ui.conversation_panel.message_menu import inline_toggle_menu_key

    if not transcribable(message):
        return "transcribe_inline_menu"
    return inline_toggle_menu_key(whatsapp_shaped(message), enter_transcribes_voice(panel))


def row_label_key(main_window, message) -> str:
    """The word before the row's text: "description" for an AI description,
    "transcription" otherwise (stored.inline_row_label_key())."""
    return stored.inline_row_label_key({stored.TRANSCRIPTION_KEY: _value(main_window, message)},
                                       stored.selection_from_settings(getattr(main_window, "settings", None)))


def row_text(main_window, message) -> str:
    """The text *message*'s row carries after its body, or "" (stored.inline_row_text())."""
    value = _value(main_window, message)
    if value is None:
        return ""
    return stored.inline_row_text({stored.TRANSCRIPTION_KEY: value},
                                  stored.selection_from_settings(getattr(main_window, "settings", None)))


def arrived(panel, raw) -> None:
    """A message that just arrived (TDLib's updateNewMessage), transcribed
    when Settings > Local transcription says so (transcription_flow.
    queue_arrival()). Cheap when it does not."""
    if auto_queue.enabled(getattr(getattr(panel, "main_window", None), "settings", None)):
        from .transcription_flow import queue_arrival

        queue_arrival(panel, raw)


def deleted(panel, data) -> None:
    """TDLib's updateDeleteMessages: messages deleted for good take their
    transcriptions with them, and a run of one of them keeps nothing."""
    if not data.get("is_permanent") or data.get("from_cache"):
        return
    store = store_of(getattr(panel, "main_window", None))
    if store is not None:
        store.remove(data.get("chat_id"), data.get("message_ids") or ())


class TelegramTranscriptions:
    """The transcriptions of one Telegram account. Used on the wx thread."""

    def __init__(self, folder, key, submit=None, on_failed=None):
        self.path = Path(folder) / FILE_NAME
        self._key = key
        self._submit = submit
        self._on_failed = on_failed
        #: {"chat message": {"file": remote.unique_id, "value": stored value}}
        self._values = None
        self._readable = True
        self._read_at = 0.0
        #: The messages deleted for good while WinZapp runs (remove()).
        self._deleted = set()
        #: Changes when the account's transcriptions are forgotten, so that a
        #: run started before keeps nothing in the next account's file.
        self.generation = 0

    @staticmethod
    def _id(chat_id, message_id) -> str:
        return f"{int(chat_id)} {int(message_id)}"

    def _name(self, message) -> str:
        return self._id(message.key.chat_id, message.message_id)

    def _read(self):
        """(entries, whether the file could be read)."""
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return {}, True
        except OSError as exc:
            logging.warning("[transcription] the Telegram transcriptions could not be read: %s",
                            type(exc).__name__)
            return {}, False
        try:
            entries = decrypt_json(data, self._key)
            if not isinstance(entries, dict):
                raise ValueError("not a dict")
        except Exception as exc:
            logging.warning("[transcription] the Telegram transcriptions were unreadable and are set aside: %s",
                            type(exc).__name__)
            try:
                os.replace(self.path, self.path.with_name(self.path.name + UNREADABLE_SUFFIX))
            except OSError as error:
                logging.warning("[transcription] setting the Telegram transcriptions aside failed: %s",
                                type(error).__name__)
                return {}, False
            return {}, True
        # Messages deleted for good while the file could not be read go now.
        return {name: entry for name, entry in entries.items()
                if isinstance(entry, dict) and stored.decision_time(entry.get("value")) is not None
                and name not in self._deleted}, True

    def _reread(self) -> None:
        self._values, self._readable = self._read()
        self._read_at = _clock()

    def _loaded(self) -> dict:
        """The entries, read on first use; a file that could not be read is
        asked again, but not on every row drawn."""
        if self._values is None or (not self._readable and _clock() - self._read_at >= RETRY_SECONDS):
            self._reread()
        return self._values

    def _usable(self):
        """The entries to change, the file read again if it could not be
        before; None while it still cannot."""
        if self._values is None or not self._readable:
            self._reread()
        return self._values if self._readable else None

    def get(self, message):
        """The stored value of *message* (a tombstone included), or None, also
        when it was made from a file the message no longer has."""
        entry = self._loaded().get(self._name(message))
        if entry is None or entry.get("file", "") != (message.file_unique_id or ""):
            return None
        return entry["value"]

    def entry(self, message):
        """What is kept under *message*'s id, whatever file it was made from,
        for restore()."""
        return self._loaded().get(self._name(message))

    def put(self, message, value, on_written=None) -> None:
        """Keep *value* now, and on disk once the queue gets to it.
        *on_written(ok)* is called on the writing thread; without it a failed
        write calls *on_failed()* there."""
        self.put_all(((message, value),), on_written)

    def put_all(self, changes, on_written=None) -> None:
        """put() of every (message, value) of *changes*, written once."""
        values = self._usable()
        if values is None:
            raise StoreUnreadable()
        for message, value in changes:
            values[self._name(message)] = {"file": message.file_unique_id or "", "value": value}
        self._write(on_written)

    def restore(self, message, value, previous) -> None:
        """Put back the entry *previous* (entry()) where *value*, whose write
        failed, still is."""
        values, name = self._loaded(), self._name(message)
        entry = values.get(name)
        if entry is None or entry.get("value") is not value:
            return
        if previous is None:
            del values[name]
        else:
            values[name] = previous

    def was_deleted(self, message) -> bool:
        """Whether *message* was deleted for good while WinZapp ran."""
        return self._name(message) in self._deleted

    def remove(self, chat_id, message_ids) -> None:
        """Messages deleted for good: their values go, and none is kept for them again."""
        try:
            names = {self._id(chat_id, message_id) for message_id in message_ids}
        except (TypeError, ValueError):
            return
        self._deleted.update(names)
        values = self._loaded()
        gone = [name for name in names if name in values] if self._readable else []
        for name in gone:
            del values[name]
        if gone:
            # Nothing the user asked for: a failure is only logged (_write()),
            # and the file is written whole again with the next change.
            self._write(lambda ok: None)

    def present(self) -> list:
        """The values held now, for clear()'s *present* (stored.values_on())."""
        return [entry["value"] for entry in self._loaded().values()] if self._readable else []

    def clear(self, clear_on_copies, decided_at, present):
        """Settings' "delete saved transcriptions": *clear_on_copies* is the
        clear MainWindow applies to the messages in memory
        (stored.drop_all_on_copies() or drop_model_on_copies()), applied
        here the same way, in memory: (results dropped, undo() for a write
        that fails), the count None when the file cannot be read."""
        values = self._usable()
        if values is None:
            return None, {}
        records = {name: {"key": {"id": name}, stored.TRANSCRIPTION_KEY: entry["value"]}
                   for name, entry in values.items()}
        dropped, undo = 0, {}
        for name in clear_on_copies(list(records.values()), decided_at, present):
            old = values[name]
            new = dict(old, value=records[name][stored.TRANSCRIPTION_KEY])
            dropped += len(stored.results_of(old["value"])) - len(stored.results_of(new["value"]))
            values[name] = new
            undo[name] = (old, new)
        return dropped, undo

    def undo(self, undo) -> None:
        """A clear whose write failed: the entries it changed as they were."""
        values = self._loaded()
        for name, (old, new) in undo.items():
            if values.get(name) is new:
                values[name] = old

    def forget(self) -> None:
        """Every transcription of the account gone, the files too."""
        self._values, self._readable = {}, True
        self._deleted.clear()
        self.generation += 1
        paths = [self.path.with_name(self.path.name + suffix) for suffix in ("", ".tmp", UNREADABLE_SUFFIX)]

        def work():
            for path in paths:
                try:
                    path.unlink(missing_ok=True)
                except OSError as exc:
                    logging.warning("[transcription] the Telegram transcriptions could not be deleted: %s",
                                    type(exc).__name__)
        self._run(work)

    def save(self, on_written) -> None:
        """Write what memory holds; *on_written(ok)* on the writing thread."""
        self._write(on_written)

    def _write(self, on_written) -> None:
        snapshot, path, key, on_failed = dict(self._values), self.path, self._key, self._on_failed

        def work():
            ok = True
            pending = path.with_name(path.name + ".tmp")
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                pending.write_bytes(encrypt_json(snapshot, key))
                os.replace(pending, path)
            except Exception as exc:
                ok = False
                logging.warning("[transcription] writing the Telegram transcriptions failed: %s",
                                type(exc).__name__)
            if on_written is not None:
                on_written(ok)
            elif not ok and on_failed is not None:
                on_failed()
        self._run(work)

    def _run(self, work) -> None:
        if self._submit is not None:
            try:
                self._submit(work)
                return
            except RuntimeError:
                pass  # The queue was shut down: quitting. Written here instead.
        work()


def store_of(main_window):
    """The transcriptions of the account the window is signed in to, made on
    first use; None where there is no account (no key, no data folder)."""
    store = getattr(main_window, "_telegram_transcriptions", None)
    if store is not None:
        return store
    key = getattr(main_window, "key", None)
    if not key:
        return None
    from app_paths import data_path
    try:
        folder = data_path("telegram")
    except RuntimeError:
        return None
    queue = getattr(main_window, "_transcription_write_queue", None)

    def failed():
        import wx
        say = getattr(main_window, "_say_transcription_not_stored", None)
        if say is not None:
            wx.CallAfter(say)

    store = TelegramTranscriptions(folder, key, submit=getattr(queue, "submit", None), on_failed=failed)
    main_window._telegram_transcriptions = store
    return store


def forget(main_window) -> None:
    """Signing out of Telegram: the account's transcriptions go with it."""
    store = store_of(main_window)
    if store is not None:
        store.forget()


def present(main_window) -> list:
    """What the account holds when Settings' clear is asked for."""
    store = store_of(main_window)
    return store.present() if store is not None else []


def clear(main_window, clear_on_copies, decided_at, present_values, on_done) -> None:
    """Settings' "delete saved transcriptions" in Telegram too, by the rule
    MainWindow applies to the messages in memory. *on_done(count)* on the wx
    thread: the results dropped once the file holds it, None (logged) when it
    could not be read or written. The open chat's rows are drawn again."""
    store = store_of(main_window)
    if store is None:
        on_done(0)
        return

    def finished(ok):
        if not ok:
            logging.warning("[transcription] the Telegram transcriptions were not cleared: the write failed")
            store.undo(undo)
        panel = getattr(main_window, "telegram_panel", None)
        if panel and getattr(panel, "_current_chat", None) is not None:
            panel._refresh_messages()
        on_done(dropped if ok else None)

    def written(ok):
        import wx
        wx.CallAfter(finished, ok)

    dropped, undo = store.clear(clear_on_copies, decided_at, present_values)
    if dropped is None:
        logging.warning("[transcription] the Telegram transcriptions were not cleared: the file could not be read")
    if dropped is None or not undo:
        on_done(dropped)
        return
    store.save(written)
