"""Telegram's voice and video messages are transcribed on this computer, the
way WhatsApp's are; Telegram's own transcription (recognizeSpeech) is not used.

The flow, the store and the automatic queue on stubs and a temporary folder,
the row on the real panel (hidden). No model runs and nothing is shown.
"""

from concurrent.futures import Future
import copy
from dataclasses import replace
import os
from pathlib import Path
import re
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock

from cryptography.fernet import Fernet
import pytest
import wx

from core.transcription import errors, message_audio, message_run, stored, temp_sweep
from core.transcription.backend import TranscriptionResult
from core.utils import decrypt_json
from main_window.auto_transcription import AutoTranscriptionMixin
from telegram import transcription_flow, transcriptions
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_message_view import TelegramMessageViewMixin
from telegram.service import TelegramError, TelegramEvent, TelegramService
from telegram.transcription_flow import TelegramTranscriptionFlow, read_marked
from telegram.transcriptions import StoreUnreadable, TelegramTranscriptions
from tests.locales import load_strings
from tests.test_telegram_feature_actions import Panel as ActionsPanel
from tests.test_telegram_selection import start  # noqa: F401 (fixture)
from tests.test_transcription_stored import _Window as WhatsAppWindow
from ui import transcription_flow as conversation_flow

ROOT = Path(__file__).resolve().parents[1]
STRINGS = load_strings("en-US")
KEY = Fernet.generate_key()
ANNA, BOB = 20, 30
AUTO = {"transcription": {"auto_transcribe_received": True}}
TEXT = "See you at five"
SAID = f"Transcription: {TEXT}"
MEDIA = {
    "messageVoiceNote": ("voice_note", {"duration": 4, "mime_type": "audio/ogg", "voice": {"id": 7}}),
    "messageAudio": ("audio", {"duration": 4, "mime_type": "audio/mpeg", "file_name": "a.mp3", "audio": {"id": 7}}),
    "messageVideo": ("video", {"duration": 4, "mime_type": "video/mp4", "file_name": "v.mp4", "video": {"id": 7}}),
    "messageVideoNote": ("video_note", {"duration": 4, "video": {"id": 7}}),
    "messageAnimation": ("animation", {"duration": 3, "mime_type": "video/mp4", "file_name": "g.mp4",
                                       "animation": {"id": 7}}),
}


def raw(kind="messageVoiceNote", message_id=77, chat_id=ANNA, *, mime="", age=0, unique="", **fields):
    """A message as TDLib's updateNewMessage brings it; *unique*: its file's remote.unique_id."""
    remote = {"remote": {"unique_id": unique}} if unique else {}
    if kind == "messageDocument":
        content = {"document": {"mime_type": mime, "file_name": "file", "document": {"id": 7, **remote}}}
    elif kind in MEDIA:
        details = copy.deepcopy(MEDIA[kind][1])
        next(value for value in details.values() if isinstance(value, dict)).update(remote)
        content = {MEDIA[kind][0]: details}
    else:
        content = {"text": {"text": "Hello"}}
    return {"id": message_id, "chat_id": chat_id, "date": int(time.time()) - age, "can_be_saved": True,
            "sender_id": {"@type": "messageSenderUser", "user_id": chat_id},
            "content": {"@type": kind, **content}, **fields}


def message(*args, **kwargs):
    return message_from_td(raw(*args, **kwargs), "account")


def chat(chat_id=ANNA, title="Anna", **fields):
    return replace(ChatPreview(ChatKey("telegram", "account", chat_id), title, "", 0, 0, True, "chatTypePrivate"),
                   **fields)


def result(text=TEXT):
    return TranscriptionResult(text=text, language="en", language_probability=0.9, duration_seconds=4.0,
                               backend="faster_whisper", model_id="small")


def kept(text=TEXT, *, inline=False, at=1.0):
    """A value as a run keeps it."""
    return stored.with_result(None, stored.record_from_result(result(text), at, inline=inline))


class Service:
    """TelegramService as far as a transcription uses it."""

    def __init__(self, *chats, blocked=(), signed_in=True):
        self.chats = {item.key.chat_id: item for item in chats or (chat(),)}
        self.blocked = set(blocked)
        self.authorization_state = "authorizationStateReady" if signed_in else "authorizationStateLoggingOut"
        self.download_file = Mock()
        #: What getFile answers: TDLib has nothing of the file yet.
        self.file = downloading()
        self.requests = []

    def request(self, payload):
        self.requests.append(payload)
        return answered(self.file if payload["@type"] == "getFile" else {"@type": "ok"})

    def asked(self, kind):
        return [payload for payload in self.requests if payload["@type"] == kind]

    def chat(self, key):
        return self.chats.get(key.chat_id)

    def is_blocked(self, chat_id):
        return chat_id in self.blocked


class Panel:
    """What the flow asks of the Telegram panel; Anna's chat is open, WinZapp in front."""

    def __init__(self, folder, *, settings=None, service=None):
        self.spoken = []
        self.in_front = self.shown = True
        self.store = TelegramTranscriptions(folder, KEY)
        self.main_window = SimpleNamespace(
            settings={} if settings is None else settings, key=KEY, _app_settings=None, error_sound=Mock(),
            i18n=SimpleNamespace(t=STRINGS.__getitem__, language="en-US"), _find_api_ffmpeg=lambda: "",
            output=lambda text, **_: self.spoken.append(text), _telegram_transcriptions=self.store,
            IsShown=lambda: True, IsIconized=lambda: False, IsActive=lambda: self.in_front)
        self.account_id = "account"
        self._service = service or Service()
        self._current_chat = self._service.chat(chat().key)
        self._download_progress = {}
        self._connection_lost = False
        self.messages_list = SimpleNamespace(IsShown=lambda: True, SetFocus=Mock())
        self._focus_message_row = Mock()
        self._refresh_messages = Mock()

    def _message_row_for(self, message_id):
        return 3

    def _properties_for(self, message):
        return {}

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return self.shown


@pytest.fixture(autouse=True)
def windows(monkeypatch):
    """wx.CallAfter runs in place; the result window and every question are
    recorded, never shown."""
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args, **kwargs: handler(*args, **kwargs))
    shown = SimpleNamespace(
        result=Mock(return_value=SimpleNamespace(run=Mock(), insert_requested=False, Destroy=Mock())),
        question=Mock(return_value=SimpleNamespace(ShowModal=lambda: wx.ID_NO, Destroy=Mock())))
    monkeypatch.setattr(conversation_flow, "TranscriptionResultDialog", shown.result)
    monkeypatch.setattr(wx, "MessageDialog", shown.question)
    return shown


def downloading(active=False):
    """TDLib's file without its bytes; *active*: downloading for someone else."""
    return {"@type": "file", "id": 7,
            "local": {"path": "", "is_downloading_completed": False, "is_downloading_active": active}}


def completed(path):
    return {"@type": "file", "id": 7,
            "local": {"path": str(path), "is_downloading_completed": True, "is_downloading_active": False}}


def answered(response):
    future = Future()
    if isinstance(response, Exception):
        future.set_exception(response)
    else:
        future.set_result(response)
    return future


def no_focus_moved(panel):
    panel._focus_message_row.assert_not_called()
    panel.messages_list.SetFocus.assert_not_called()


# ── Which messages, and in which shape ──────────────────────────────────────


@pytest.mark.parametrize("kind, mime, expected", [
    ("messageVoiceNote", "", True), ("messageAudio", "", True), ("messageVideo", "", True),
    ("messageVideoNote", "", True), ("messageDocument", "audio/ogg", True), ("messageDocument", "video/mp4", True),
    ("messageDocument", "application/pdf", False), ("messageAnimation", "", False), ("messageText", "", False),
])
def test_the_messages_holding_speech_are_whatsapps(kind, mime, expected):
    assert transcriptions.transcribable(message(kind, mime=mime)) is expected


def test_a_voice_note_reaches_the_run_as_whatsapps_voice_message():
    shaped = transcriptions.whatsapp_shaped(message())
    assert shaped["messageType"] == "audioMessage" and shaped["key"] == {"id": "77", "fromMe": False}
    assert message_audio.media_seconds(shaped) == 4
    assert message_audio.cached_media_path(shaped, "run", "run") == os.path.join("run", "77.msv")


# ── Where the text is kept ──────────────────────────────────────────────────


def test_a_run_keeps_its_text_encrypted_by_chat_and_message_and_it_survives_a_restart(tmp_path):
    panel = Panel(tmp_path)
    voice = message()
    assert TelegramTranscriptionFlow(panel, voice)._store(result()) == stored.SAVE_STORED

    data = (tmp_path / transcriptions.FILE_NAME).read_bytes()
    assert TEXT.encode() not in data and list(decrypt_json(data, KEY)) == [f"{ANNA} 77"]
    panel.main_window._telegram_transcriptions = TelegramTranscriptions(tmp_path, KEY)  # WinZapp started again
    assert transcriptions.transcript_text(panel.main_window, voice) == TEXT
    assert transcriptions.transcript_text(panel.main_window, message(chat_id=BOB)) == ""
    assert transcriptions.transcript_text(panel.main_window, message(message_id=78)) == ""


def test_a_file_that_can_never_be_read_is_set_aside_and_a_new_one_started(tmp_path):
    path = tmp_path / transcriptions.FILE_NAME
    path.write_bytes(b"damaged, or another key's")
    store = TelegramTranscriptions(tmp_path, KEY)

    assert store.get(message()) is None
    store.put(message(), kept())

    aside = tmp_path / (transcriptions.FILE_NAME + transcriptions.UNREADABLE_SUFFIX)
    assert aside.read_bytes() == b"damaged, or another key's"
    assert list(decrypt_json(path.read_bytes(), KEY)) == [f"{ANNA} 77"]


def test_a_file_that_cannot_be_read_now_is_never_written_over_and_is_read_again_later(tmp_path, monkeypatch):
    TelegramTranscriptions(tmp_path, KEY).put(message(), kept())
    path = tmp_path / transcriptions.FILE_NAME
    before = path.read_bytes()
    store = TelegramTranscriptions(tmp_path, KEY)
    window, _panel = clear_window(store)
    readable = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", Mock(side_effect=PermissionError))  # Locked by another program.

    assert store.get(message()) is None
    with pytest.raises(StoreUnreadable):
        store.put(message(message_id=78), kept())
    done = Mock()
    transcriptions.clear(window, stored.drop_all_on_copies, time.time(), transcriptions.present(window), done)
    done.assert_called_once_with(None)
    transcriptions.deleted(window.telegram_panel, {"chat_id": ANNA, "message_ids": [77], "is_permanent": True})

    monkeypatch.setattr(Path, "read_bytes", readable)
    assert path.read_bytes() == before
    store.put(message(message_id=78), kept())
    assert store.get(message()) is None  # Deleted for good meanwhile.
    assert list(decrypt_json(path.read_bytes(), KEY)) == [f"{ANNA} 78"]


def test_nothing_is_kept_for_an_unsent_message_or_once_signed_out(tmp_path):
    panel = Panel(tmp_path)
    unsent = message(is_outgoing=True, sending_state={"@type": "messageSendingStatePending"})
    assert TelegramTranscriptionFlow(panel, unsent)._store(result()) == stored.SAVE_UNSENT

    flow = TelegramTranscriptionFlow(panel, message())
    transcriptions.forget(panel.main_window)
    assert flow._store(result()) == stored.SAVE_MISSING
    assert panel.store.get(message()) is None


def test_rows_get_their_text_back_once_the_file_can_be_read_again(tmp_path, monkeypatch):
    TelegramTranscriptions(tmp_path, KEY).put(message(), kept())
    store = TelegramTranscriptions(tmp_path, KEY)
    now = [100.0]
    monkeypatch.setattr(transcriptions, "_clock", lambda: now[0])
    readable = Path.read_bytes
    monkeypatch.setattr(Path, "read_bytes", Mock(side_effect=PermissionError))
    assert store.get(message()) is None

    monkeypatch.setattr(Path, "read_bytes", readable)
    now[0] += 1
    assert store.get(message()) is None  # Not read again for every row drawn.
    now[0] += transcriptions.RETRY_SECONDS
    assert store.get(message())["text"] == TEXT


def test_signing_out_deletes_every_file_of_the_store_and_a_deletion_asked_before_keeps_nothing(tmp_path):
    panel = Panel(tmp_path)
    panel.store.put(message(), kept())
    for suffix in (".tmp", transcriptions.UNREADABLE_SUFFIX):
        (tmp_path / (transcriptions.FILE_NAME + suffix)).write_bytes(b"left over")
    flow = TelegramTranscriptionFlow(panel, message())

    transcriptions.forget(panel.main_window)
    done = Mock()
    flow._delete(done)

    done.assert_called_once_with(False)
    assert list(tmp_path.iterdir()) == []


def test_with_saved_transcriptions_off_the_text_is_not_kept(tmp_path):
    panel = Panel(tmp_path, settings={"transcription": {"cache_enabled": False}})
    assert TelegramTranscriptionFlow(panel, message())._store(result()) == stored.SAVE_DISABLED
    assert not (tmp_path / transcriptions.FILE_NAME).exists()


def clear_window(store):
    panel = SimpleNamespace(_current_chat=chat(), _refresh_messages=Mock(), main_window=None)
    window = SimpleNamespace(_telegram_transcriptions=store, telegram_panel=panel)
    panel.main_window = window
    return window, panel


def two_models(at=1.0):
    return stored.with_result(kept(at=at), stored.record_from_result(replace(result("Other"), model_id="tiny"), at + 1))


def test_settings_clear_drops_texts_in_telegram_too_counts_results_and_redraws_once_written(tmp_path):
    store = TelegramTranscriptions(tmp_path, KEY)
    store.put(message(), two_models())
    window, panel = clear_window(store)
    done = Mock()

    def other_model(copies, at, present):
        return stored.drop_model_on_copies(copies, "large-v3", None, at, present)
    transcriptions.clear(window, other_model, time.time(), transcriptions.present(window), done)
    done.assert_called_once_with(0)
    panel._refresh_messages.assert_not_called()

    transcriptions.clear(window, stored.drop_all_on_copies, time.time(), transcriptions.present(window), done)
    done.assert_called_with(2)  # Results, as the database counts them.
    panel._refresh_messages.assert_called_once_with()
    assert TelegramTranscriptions(tmp_path, KEY).get(message())["deleted"] is True


def test_settings_clear_spares_only_a_text_kept_after_it_was_asked_for_as_whatsapps_does(tmp_path):
    store = TelegramTranscriptions(tmp_path, KEY)
    asked = time.time()
    store.put(message(), kept(at=asked + 60))  # There when asked, with a clock running ahead.
    window, _panel = clear_window(store)
    present = transcriptions.present(window)
    store.put(message(message_id=78), kept(at=asked + 5))  # Kept while the clear waited.
    done = Mock()

    transcriptions.clear(window, stored.drop_all_on_copies, asked, present, done)

    done.assert_called_once_with(1)
    assert store.get(message())["deleted"] is True
    assert stored.results_of(store.get(message(message_id=78)))


def test_a_settings_clear_that_could_not_be_written_is_undone_and_said_to_have_failed(tmp_path, monkeypatch):
    store = TelegramTranscriptions(tmp_path, KEY)
    store.put(message(), kept())
    window, _panel = clear_window(store)
    monkeypatch.setattr(transcriptions.os, "replace", Mock(side_effect=OSError))
    done = Mock()

    transcriptions.clear(window, stored.drop_all_on_copies, time.time(), transcriptions.present(window), done)

    done.assert_called_once_with(None)
    assert store.get(message())["text"] == TEXT


@pytest.mark.parametrize("written", [True, False])
def test_settings_clear_answers_once_for_whatsapp_and_telegram_together(tmp_path, monkeypatch, written):
    """Telegram's part failing (logged) leaves WhatsApp's done and counted."""
    window = WhatsAppWindow([])
    window.db.cleared = 2
    window._telegram_transcriptions = store = TelegramTranscriptions(tmp_path, KEY)
    store.put(message(), kept())
    if not written:
        monkeypatch.setattr(transcriptions.os, "replace", Mock(side_effect=OSError))
    answers = []

    window.clear_all_transcriptions(answers.append)

    assert answers == ([3] if written else [2])
    assert bool(stored.results_of(store.get(message()))) is not written


# ── The media ───────────────────────────────────────────────────────────────


def run_for(panel, voice):
    """The run the flow makes, its folder and where it looks for the media."""
    flow = TelegramTranscriptionFlow(panel, voice)
    flow._install_wide_models = lambda: ("", ())
    flow._prepare()
    run = flow._make_first_run(lambda fraction: None, lambda result, error: None)
    return flow, run, message_audio.cached_media_path(run._msg, flow._folder, flow._folder)


def ensure(flow, run, media_path):
    """message_run's media step, then the flow's cleanup; the error, if any."""
    try:
        run._ensure_media(media_path)
    except errors.TranscriptionError as error:
        return error
    finally:
        flow._cleanup()
    return None


def test_the_media_is_downloaded_by_tdlib_and_read_where_tdlib_keeps_it(tmp_path):
    source = tmp_path / "voice.oga"
    source.write_bytes(b"OggS-voice")
    panel = Panel(tmp_path)
    panel._service.download_file.return_value = answered(completed(source))
    flow, run, media_path = run_for(panel, message())
    folder = flow._folder
    try:
        run._ensure_media(media_path)
        assert run.media_status == message_run.MEDIA_PRESENT
        # The run's file only names TDLib's: the recording is never copied.
        assert read_marked(Path(media_path).read_bytes(), KEY) == b"OggS-voice"
        temp = message_audio.decrypt_to_temp(media_path, KEY, decrypt=read_marked)
        assert Path(temp).read_bytes() == b"OggS-voice"
        message_audio.discard_temp(temp)
    finally:
        flow._cleanup()

    panel._service.download_file.assert_called_once_with(7, wait=True)
    assert panel._service.asked("cancelDownloadFile") == panel._service.asked("deleteFile") == []
    assert os.path.basename(folder).startswith(transcriptions.TEMP_PREFIX) and not os.path.exists(folder)
    assert transcriptions.TEMP_PREFIX in temp_sweep.PREFIXES  # A folder a crash left is swept at start.


def test_a_file_tdlib_has_already_is_transcribed_offline_too(tmp_path):
    source = tmp_path / "voice.oga"
    source.write_bytes(b"OggS-voice")
    panel = Panel(tmp_path)
    panel._connection_lost = True
    panel._service.file = completed(source)
    flow, run, media_path = run_for(panel, message())
    try:
        run._ensure_media(media_path)
        assert run.media_status == message_run.MEDIA_PRESENT
        assert read_marked(Path(media_path).read_bytes(), KEY) == b"OggS-voice"
    finally:
        flow._cleanup()
    panel._service.download_file.assert_not_called()


def test_a_file_too_big_for_memory_gets_whatsapps_sentence(tmp_path, monkeypatch):
    marker = tmp_path / "77.msv"
    marker.write_text(str(tmp_path / "voice.oga"), encoding="utf-8")
    monkeypatch.setattr(transcription_flow, "Path", lambda _path: SimpleNamespace(read_bytes=Mock(side_effect=MemoryError)))

    with pytest.raises(errors.TranscriptionError) as error:
        message_audio.decrypt_to_temp(str(marker), KEY, decrypt=read_marked)

    assert error.value.code == errors.AUDIO_INCOMPLETE and "MemoryError" in error.value.detail


def use_meanwhile(panel, case):
    """The player or the viewer opening the same file while the run has it."""
    if case == "player took it":
        panel._playback = SimpleNamespace(file_id=7)
    elif case == "viewer took it":
        panel._viewing_file = 7


@pytest.mark.parametrize("case", ["run's own", "already downloading", "player took it", "viewer took it"])
def test_a_cancel_during_the_download_stops_only_a_download_that_is_the_runs_alone(tmp_path, monkeypatch, case):
    monkeypatch.setattr(transcription_flow, "_STEP_SECONDS", 0.01)
    panel = Panel(tmp_path)
    panel._service.file = downloading(active=case == "already downloading")
    flow, run, media_path = run_for(panel, message())

    def download(*_args, **_kwargs):
        # The user cancels while TDLib downloads, and TDLib never answers.
        use_meanwhile(panel, case)
        run.cancel()
        return Future()
    panel._service.download_file.side_effect = download

    error = ensure(flow, run, media_path)

    assert error.code == errors.CANCELLED
    expected = [{"@type": "cancelDownloadFile", "file_id": 7, "only_if_pending": False}] if case == "run's own" else []
    assert panel._service.asked("cancelDownloadFile") == expected


@pytest.mark.parametrize("response", [
    TelegramError("expired"), {"@type": "file", "local": {"path": "", "is_downloading_completed": False}}])
def test_a_download_that_fails_is_said_with_the_download_sentence(tmp_path, response):
    panel = Panel(tmp_path)
    panel._service.download_file.return_value = answered(response)
    flow, run, media_path = run_for(panel, message())

    error = ensure(flow, run, media_path)
    assert run.media_status == message_run.MEDIA_FAILED

    flow._report(run, None, error)
    assert panel.spoken == [STRINGS["telegram_media_download_failed"]]
    panel.main_window.error_sound.play.assert_called_once_with()


@pytest.mark.parametrize("offline", ["signed out", "connection lost"])
def test_offline_nothing_is_downloaded_and_the_connection_is_named(tmp_path, offline):
    panel = Panel(tmp_path, service=Service(signed_in=offline != "signed out"))
    panel._connection_lost = offline == "connection lost"
    flow, run, media_path = run_for(panel, message())

    error = ensure(flow, run, media_path)

    assert run.media_status == message_run.MEDIA_OFFLINE
    panel._service.download_file.assert_not_called()
    flow._report(run, None, error)
    assert panel.spoken == [STRINGS["telegram_connection_lost"]]


def test_a_run_that_waited_its_turn_uses_the_connection_the_panel_has_now(tmp_path):
    source = tmp_path / "voice.oga"
    source.write_bytes(b"OggS-voice")
    panel = Panel(tmp_path)
    closed = panel._service
    flow, run, media_path = run_for(panel, message())
    panel._service = Service()  # Reconnected meanwhile.
    panel._service.download_file.return_value = answered(completed(source))

    assert ensure(flow, run, media_path) is None

    assert run.media_status == message_run.MEDIA_PRESENT
    assert closed.requests == [] and not closed.download_file.called


def test_a_run_from_before_a_sign_out_fetches_nothing_for_the_next_account(tmp_path):
    panel = Panel(tmp_path)
    flow, run, media_path = run_for(panel, message())
    transcriptions.forget(panel.main_window)

    error = ensure(flow, run, media_path)

    assert run.media_status == message_run.MEDIA_OFFLINE
    assert panel._service.requests == [] and not panel._service.download_file.called
    flow._report(run, None, error)
    assert panel.spoken == [STRINGS["telegram_connection_lost"]]


@pytest.mark.parametrize("case", ["downloaded by the run", "downloaded for the player", "player took it",
                                  "viewer took it", "copying allowed"])
def test_where_nothing_may_be_kept_the_file_the_run_downloaded_is_deleted_afterwards(tmp_path, case):
    source = tmp_path / "voice.oga"
    source.write_bytes(b"OggS-voice")
    panel = Panel(tmp_path, service=Service(chat(protected=case != "copying allowed")))
    panel._service.file = downloading(active=case == "downloaded for the player")
    panel._service.download_file.side_effect = lambda *_args, **_kwargs: (
        use_meanwhile(panel, case), answered(completed(source)))[1]
    flow, run, media_path = run_for(panel, message())

    assert ensure(flow, run, media_path) is None

    expected = [{"@type": "deleteFile", "file_id": 7}] if case == "downloaded by the run" else []
    assert panel._service.asked("deleteFile") == expected


# ── Deleting ────────────────────────────────────────────────────────────────


def test_deleting_asks_then_leaves_a_dated_tombstone_a_restart_keeps(tmp_path, windows):
    windows.question.return_value = SimpleNamespace(ShowModal=lambda: wx.ID_YES, Destroy=Mock())
    panel = Panel(tmp_path)
    voice = message()
    panel.store.put(voice, kept(inline=True))

    transcription_flow.delete_transcription(panel, voice)

    assert panel.spoken == [STRINGS["transcription_deleted"]]
    panel._refresh_messages.assert_called_once_with()
    again = TelegramTranscriptions(tmp_path, KEY).get(voice)
    assert again["deleted"] is True and again["at"] > 1.0
    panel.main_window._telegram_transcriptions = TelegramTranscriptions(tmp_path, KEY)
    assert transcriptions.saved_value(panel.main_window, voice) is None
    assert transcriptions.row_text(panel.main_window, voice) == ""


def test_a_deletion_that_could_not_be_written_puts_the_text_back(tmp_path, monkeypatch):
    panel = Panel(tmp_path)
    panel.store.put(message(), kept())
    monkeypatch.setattr(transcriptions.os, "replace", Mock(side_effect=OSError))
    done = Mock()

    TelegramTranscriptionFlow(panel, message())._delete(done)

    done.assert_called_once_with(False)
    assert transcriptions.transcript_text(panel.main_window, message()) == TEXT


def test_a_message_deleted_for_good_takes_its_text_and_a_run_of_it_keeps_nothing(tmp_path, windows):
    panel = Panel(tmp_path)
    panel.store.put(message(message_id=78), kept())
    flow = TelegramTranscriptionFlow(panel, message())

    transcriptions.deleted(panel, {"chat_id": ANNA, "message_ids": [77, 78], "is_permanent": True,
                                   "from_cache": False})
    flow._finish(SimpleNamespace(prepared_handover=None), result(), None)

    assert decrypt_json((tmp_path / transcriptions.FILE_NAME).read_bytes(), KEY) == {}
    windows.result.assert_not_called()
    # TDLib does not say who deleted it: not WhatsApp's "deleted for everyone".
    assert panel.spoken == [STRINGS["transcription_not_saved_missing"]]
    assert panel.store.get(message()) is None


def test_a_deletion_that_could_not_be_written_after_a_message_went_is_only_logged(tmp_path, monkeypatch):
    failed = Mock()
    store = TelegramTranscriptions(tmp_path, KEY, on_failed=failed)
    store.put(message(), kept())
    monkeypatch.setattr(transcriptions.os, "replace", Mock(side_effect=OSError))

    store.remove(ANNA, [77])

    failed.assert_not_called()  # The user asked for nothing: no "not stored".
    assert store.get(message()) is None


@pytest.mark.parametrize("update", [{"is_permanent": False}, {"is_permanent": True, "from_cache": True}])
def test_a_message_only_gone_from_tdlibs_cache_keeps_its_text(tmp_path, update):
    panel = Panel(tmp_path)
    panel.store.put(message(), kept())

    transcriptions.deleted(panel, {"chat_id": ANNA, "message_ids": [77], **update})

    assert panel.store.get(message()) is not None and not panel.store.was_deleted(message())


def test_tdlib_says_which_deletions_are_for_good_and_the_panel_passes_them_on(start, tmp_path):
    events = []
    service = TelegramService(SimpleNamespace(send=lambda payload: None, receive=lambda timeout: None), "account",
                              {"@type": "setTdlibParameters"}, events.append)
    service.process({"@type": "updateDeleteMessages", "chat_id": ANNA, "message_ids": [77], "is_permanent": True,
                     "from_cache": False})
    [deletion] = [event for event in events if event.kind == "message_changed"]
    assert deletion.data["is_permanent"] is True
    telegram = start()
    telegram.window.key = KEY
    telegram.window._telegram_transcriptions = store = TelegramTranscriptions(tmp_path, KEY)
    store.put(message(), kept())

    telegram.panel._on_event_ui(telegram.panel._connection_generation, deletion)

    assert store.get(message()) is None and store.was_deleted(message())


def test_media_replaced_by_an_edit_does_not_carry_the_old_text(tmp_path):
    store = TelegramTranscriptions(tmp_path, KEY)
    window = SimpleNamespace(_telegram_transcriptions=store, settings={})
    before, edited = message(unique="first"), message(unique="second")
    assert (before.file_unique_id, edited.file_unique_id) == ("first", "second")
    store.put(before, kept(inline=True))

    assert transcriptions.row_text(window, edited) == "" and not transcriptions.holds_transcription(window, edited)
    assert transcriptions.whatsapp_shaped(edited, store.get(edited)) == transcriptions.whatsapp_shaped(edited)
    store.put(edited, kept("New words"))
    assert store.get(before) is None and store.get(edited)["text"] == "New words"


def actions_panel(store, kind="messageVoiceNote", **settings):
    panel = ActionsPanel()
    panel.main_window.settings.update(settings)
    panel.main_window._telegram_transcriptions = store
    panel.message = replace(panel.message, kind=kind, text="", file_id=7, duration=4)
    return panel


def context_menu(panel):
    return [action for action in panel._actions("messages") if action.enabled and action.context]


def alt_shift_delete(panel):
    """The key, as the panel routes it (panel_commands.py)."""
    [action] = [action for action in panel._actions("messages") if action.name == "transcription_delete"]
    assert action.enabled and action.keys == ("messages.ID_ALT_SHIFT_DELETE",)
    getattr(TelegramMessageViewMixin, action.handler)(panel)


def test_alt_shift_delete_deletes_a_transcription_of_any_model_after_asking(tmp_path, monkeypatch):
    store = TelegramTranscriptions(tmp_path, KEY)
    panel = actions_panel(store, transcription={"model": "tiny"})
    store.put(panel.message, kept())  # Made by "small", not the model selected now.
    asked = Mock()
    monkeypatch.setattr(transcription_flow, "delete_transcription", asked)

    assert transcriptions.saved_value(panel.main_window, panel.message) is None
    assert "transcription_delete" in [action.name for action in context_menu(panel)]
    alt_shift_delete(panel)

    asked.assert_called_once_with(panel, panel.message)


def test_alt_shift_delete_with_nothing_kept_says_so_and_the_menu_does_not_offer_it(tmp_path, monkeypatch):
    panel = actions_panel(TelegramTranscriptions(tmp_path, KEY))
    asked = Mock()
    monkeypatch.setattr(transcription_flow, "delete_transcription", asked)

    assert "transcription_delete" not in [action.name for action in context_menu(panel)]
    alt_shift_delete(panel)

    asked.assert_not_called()
    panel.main_window.output.assert_called_once_with("transcription_none_to_delete", interrupt=True)


@pytest.mark.parametrize("kind", ["messageVideo", "messageVideoNote"])
@pytest.mark.parametrize("enter_transcribes", [False, True])
def test_a_videos_menu_offers_playing_it_once(tmp_path, kind, enter_transcribes):
    panel = actions_panel(TelegramTranscriptions(tmp_path, KEY), kind,
                          user_interface={"enter_transcribes_voice_messages": enter_transcribes})

    labels = [action.label for action in context_menu(panel)]

    assert labels.count("open_video_menu") == 1
    assert ("transcribe_inline_menu" in labels) is not enter_transcribes


# ── The row ─────────────────────────────────────────────────────────────────


def test_the_row_carries_the_text_once_put_in_the_line_after_a_restart_and_not_after_signing_out(start, tmp_path):
    telegram = start()
    telegram.window.key = KEY
    telegram.window._telegram_transcriptions = store = TelegramTranscriptions(tmp_path, KEY)
    telegram.add_chat(ANNA, "Anna")
    telegram.open(raw(), chat_id=ANNA)
    assert TEXT not in telegram.labels()[-1]

    store.put(message(), kept())  # Read in the result window: the row stays short.
    telegram.panel._refresh_messages()
    assert TEXT not in telegram.labels()[-1]

    store.put(message(), kept(inline=True, at=2.0))
    telegram.window._telegram_transcriptions = TelegramTranscriptions(tmp_path, KEY)  # WinZapp started again
    telegram.panel._refresh_messages()
    assert f", transcription: {TEXT}" in telegram.labels()[-1]

    telegram.panel._authorization_state("authorizationStateLoggingOut")
    telegram.panel._refresh_messages()
    assert TEXT not in telegram.labels()[-1]
    assert not (tmp_path / transcriptions.FILE_NAME).exists()


def test_an_inline_result_goes_into_the_line_and_is_read_where_the_user_is(tmp_path):
    panel = Panel(tmp_path)
    flow = TelegramTranscriptionFlow(panel, message(), inline=True)
    flow._finish(SimpleNamespace(prepared_handover=None), result(), None)

    assert transcriptions.row_text(panel.main_window, message()) == TEXT
    panel._refresh_messages.assert_called_once_with()
    panel._focus_message_row.assert_called_once_with(3)
    assert panel.spoken == [SAID]


# ── A result nobody waits for on screen ─────────────────────────────────────


def test_a_result_in_time_opens_the_result_window_named_after_the_chat(tmp_path, windows):
    panel = Panel(tmp_path)
    TelegramTranscriptionFlow(panel, message())._finish(SimpleNamespace(prepared_handover=None), result(), None)

    windows.result.assert_called_once()
    title, text = windows.result.call_args.args[2:4]
    assert title == "Transcription — Anna" and text == TEXT
    panel._focus_message_row.assert_called_once_with(3)


def leave(panel, where):
    if where == "another chat":
        panel._current_chat = chat(BOB, "Bob")
    elif where == "another window":
        panel.in_front = False
    else:
        panel.shown = False


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("where", ["another chat", "another window", "another tab"])
def test_a_late_result_opens_nothing_moves_no_focus_and_is_read_out(tmp_path, windows, where, inline):
    panel = Panel(tmp_path)
    flow = TelegramTranscriptionFlow(panel, message(), inline=inline)
    flow._background = True  # Run without the progress window.
    leave(panel, where)

    flow._finish(SimpleNamespace(prepared_handover=None), result(), None)

    windows.result.assert_not_called()
    no_focus_moved(panel)
    assert panel.spoken == [SAID]
    assert transcriptions.transcript_text(panel.main_window, message()) == TEXT
    assert transcriptions.row_text(panel.main_window, message()) == (TEXT if inline else "")


@pytest.mark.parametrize("late", [False, True])
def test_translating_a_voice_message_hands_its_text_on_instead_of_opening_a_window(tmp_path, windows, late):
    """"Translate message" on a voice message (panel_translation.py): the
    text goes to the translation; a late one only to the ear, as any late one."""
    panel = Panel(tmp_path)
    translate = Mock()
    flow = TelegramTranscriptionFlow(panel, message(), translate=translate)
    if late:
        flow._background = True
        leave(panel, "another chat")

    flow._finish(SimpleNamespace(prepared_handover=None), result(), None)

    windows.result.assert_not_called()
    if late:
        translate.assert_not_called()
        no_focus_moved(panel)
        assert panel.spoken == [SAID]
    else:
        translate.assert_called_once_with(TEXT)
        panel._focus_message_row.assert_called_once_with(3)


def test_a_late_failure_asks_no_question_and_is_said(tmp_path, windows, monkeypatch):
    monkeypatch.setattr(conversation_flow.narration, "cpu_retry_note",
                        lambda error, device: conversation_flow.narration.Note("transcription_retry_on_cpu_cuda"))
    handover = tmp_path / "converted.wav"
    handover.write_bytes(b"RIFF")
    panel = Panel(tmp_path)
    flow = TelegramTranscriptionFlow(panel, message())
    flow._background = True
    leave(panel, "another chat")
    error = errors.TranscriptionError(errors.CUDA_UNAVAILABLE, "no card")

    flow._finish(SimpleNamespace(prepared_handover=SimpleNamespace(path=str(handover)), device="cuda"), None, error)
    flow._offer_settings(STRINGS["transcription_no_audio"])

    windows.question.assert_not_called()
    no_focus_moved(panel)
    assert len(panel.spoken) == 2 and panel.spoken[1] == STRINGS["transcription_no_audio"]
    assert not handover.exists()


@pytest.mark.parametrize("saved", [False, True])
def test_where_telegram_lets_nothing_be_copied_the_text_opens_read_only_and_is_announced_the_same(
        tmp_path, windows, monkeypatch, saved):
    unfiltered = replace(result(), vad_used=False)  # The warning that must always be said.

    def show(panel):
        if saved:
            panel.store.put(message(), stored.with_result(None, stored.record_from_result(unfiltered, 1.0)))
            transcription_flow.open_or_transcribe(panel, message())
        else:
            TelegramTranscriptionFlow(panel, message())._finish(SimpleNamespace(prepared_handover=None),
                                                                unfiltered, None)
    show(Panel(tmp_path / "copying allowed"))
    said_by_the_result_window = windows.result.call_args.kwargs["spoken"]
    windows.result.reset_mock()
    read_only = Mock()
    monkeypatch.setattr(transcription_flow, "show_message_text", read_only)
    panel = Panel(tmp_path / "protected", service=Service(chat(protected=True)))

    show(panel)

    windows.result.assert_not_called()
    read_only.assert_called_once()
    warning = STRINGS["transcription_note_vad_unavailable"]
    assert read_only.call_args.args[1] == f"{warning}\n\n{TEXT}"  # The notes above the text, as there.
    assert read_only.call_args.kwargs == {"title": "Transcription — Anna", "allow_copy": False}
    assert panel.spoken == [said_by_the_result_window] and warning in said_by_the_result_window
    no_focus_moved(panel)


def test_a_chat_blocked_during_the_run_gets_neither_the_text_nor_the_window(tmp_path, windows):
    service = Service()
    panel = Panel(tmp_path, service=service)
    flow = TelegramTranscriptionFlow(panel, message())
    service.blocked.add(ANNA)

    flow._finish(SimpleNamespace(prepared_handover=None), result(), None)

    windows.result.assert_not_called()
    no_focus_moved(panel)
    panel._refresh_messages.assert_not_called()
    assert panel.spoken == [STRINGS["telegram_transcription_hidden_blocked"]]


# ── Transcribed as it arrives ───────────────────────────────────────────────


def auto_panel(folder, settings=AUTO, service=None):
    panel = Panel(folder, settings=settings, service=service)
    panel.queue = SimpleNamespace(submit=Mock(return_value="accepted"))
    window = panel.main_window
    window._auto_transcription_queue_get = lambda: panel.queue
    window._auto_transcription_lock_get = lambda lock=threading.Lock(): lock
    window._auto_transcription_current = None
    window._auto_install_wide_models = lambda: ("", ())
    window._auto_pause_notices_get = lambda notices=SimpleNamespace(forget=Mock()): notices
    window._auto_transcription_failed = Mock()
    return panel


def queued(panel):
    (key, (provider, message_id, run)), _ = panel.queue.submit.call_args
    assert key == ("telegram", "account", ANNA, 77) and (provider, message_id) == ("telegram", "77")
    return run


@pytest.mark.parametrize("fields", [{}, {"is_muted": True}, {"archived": True}, {"kind": "chatTypeSupergroup"}])
def test_a_fresh_voice_message_is_queued_once_in_any_chat_whatsapp_would(tmp_path, fields):
    panel = auto_panel(tmp_path, service=Service(chat(**fields)))
    transcriptions.arrived(panel, raw())
    panel.queue.submit.assert_called_once()
    assert callable(queued(panel))


@pytest.mark.parametrize("case", ["setting off", "only chosen chats", "own", "old", "decided", "no speech",
                                  "document", "channel", "blocked", "model's cache off"])
def test_what_whatsapp_would_not_transcribe_on_arrival_is_not_queued(tmp_path, case):
    settings = {"transcription": {"auto_transcribe_received": case != "setting off"}}
    if case == "only chosen chats":
        settings["conversation_auto_ai_scope"] = "selected"
    if case == "model's cache off":
        settings["transcription"].update(model="tiny", cache_by_model={"tiny": False})
    open_chat = chat(kind="chatTypeSupergroup", is_channel=True) if case == "channel" else chat()
    panel = auto_panel(tmp_path, settings, Service(open_chat, blocked=[ANNA] if case == "blocked" else []))
    if case == "decided":
        panel.store.put(message(), stored.tombstone(time.time()))
    kind = {"no speech": "messageText", "document": "messageDocument"}.get(case, "messageVoiceNote")

    transcriptions.arrived(panel, raw(kind, mime="audio/ogg", age=3600 if case == "old" else 0,
                                      is_outgoing=case == "own"))

    panel.queue.submit.assert_not_called()


def test_the_panel_hands_every_arriving_message_on(start, tmp_path):
    telegram = start()
    telegram.settings["transcription"] = AUTO["transcription"]
    telegram.window.key = KEY
    telegram.window._telegram_transcriptions = TelegramTranscriptions(tmp_path, KEY)
    telegram.window._auto_transcription_queue_get = lambda: queue
    queue = SimpleNamespace(submit=Mock(return_value="accepted"))
    telegram.add_chat(ANNA, "Anna")

    telegram.panel._on_event_ui(telegram.panel._connection_generation, TelegramEvent("message", raw()))

    (key, _item), _ = queue.submit.call_args
    assert key == ("telegram", "account", ANNA, 77)


class FakeRun:
    """message_run.MessageTranscription, finishing with a text at once."""

    #: Whether it fetches the media first, as the real run does.
    fetches = False
    cancelled = False

    def __init__(self, msg, settings, key, voice_dir, media_dir, *, on_finished, is_online, fetch_media, **_):
        self.msg, self._on_finished, self.resolution = msg, on_finished, None
        self._folder, self._is_online, self._fetch_media = media_dir, is_online, fetch_media

    def cancel(self):
        pass

    def start(self):
        if self.fetches:
            assert self._is_online() and self._fetch_media(self.msg, os.path.join(self._folder, "77.msv"))
        self._on_finished(result(), None)

    def join(self):
        pass


def run_queued(panel, monkeypatch):
    """What the automatic queue's worker does with the item."""
    monkeypatch.setattr(transcription_flow.message_run, "MessageTranscription", FakeRun)
    AutoTranscriptionMixin._run_auto_transcription(panel.main_window, ("telegram", "77", queued(panel)))


def test_the_automatic_text_goes_into_the_line_and_the_open_chat_is_redrawn_silently(tmp_path, monkeypatch):
    panel = auto_panel(tmp_path)
    transcriptions.arrived(panel, raw())
    run_queued(panel, monkeypatch)

    assert transcriptions.row_text(panel.main_window, message()) == TEXT
    panel._refresh_messages.assert_called_once_with()
    assert panel.spoken == [] and panel.main_window._auto_transcription_current is None
    no_focus_moved(panel)


def test_a_decision_made_while_it_waited_stands(tmp_path, monkeypatch):
    panel = auto_panel(tmp_path)
    transcriptions.arrived(panel, raw())
    panel.store.put(message(), stored.tombstone(time.time()))
    run_queued(panel, monkeypatch)

    assert panel.store.get(message())["deleted"] is True
    panel._refresh_messages.assert_not_called()


def test_a_message_deleted_for_good_while_it_waited_keeps_nothing(tmp_path, monkeypatch):
    panel = auto_panel(tmp_path)
    transcriptions.arrived(panel, raw())
    transcriptions.deleted(panel, {"chat_id": ANNA, "message_ids": [77], "is_permanent": True})
    run_queued(panel, monkeypatch)

    assert panel.store.get(message()) is None
    panel._refresh_messages.assert_not_called()


def test_an_automatic_run_where_nothing_may_be_kept_deletes_the_file_it_downloaded(tmp_path, monkeypatch):
    source = tmp_path / "voice.oga"
    source.write_bytes(b"OggS-voice")
    service = Service(chat(protected=True))
    service.download_file.return_value = answered(completed(source))
    panel = auto_panel(tmp_path, service=service)
    transcriptions.arrived(panel, raw())
    monkeypatch.setattr(FakeRun, "fetches", True)
    run_queued(panel, monkeypatch)

    assert service.asked("deleteFile") == [{"@type": "deleteFile", "file_id": 7}]
    assert transcriptions.row_text(panel.main_window, message()) == TEXT


def test_a_chat_blocked_while_it_waited_is_not_transcribed(tmp_path, monkeypatch):
    service = Service()
    panel = auto_panel(tmp_path, service=service)
    transcriptions.arrived(panel, raw())
    service.blocked.add(ANNA)
    made = Mock()
    monkeypatch.setattr(FakeRun, "start", made)
    run_queued(panel, monkeypatch)

    made.assert_not_called()
    assert panel.store.get(message()) is None


# ── Telegram's own transcription ────────────────────────────────────────────


def test_telegrams_own_transcription_is_neither_asked_for_nor_read_anywhere():
    pattern = re.compile(r"recognizeSpeech|speech_recognition_result|can_recognize_speech|SpeechRecognition")
    hits = [str(path.relative_to(ROOT)) for path in (ROOT / "client").rglob("*.py")
            if pattern.search(path.read_text(encoding="utf-8"))]
    assert hits == []
