from concurrent.futures import Future
from subprocess import CalledProcessError
from types import SimpleNamespace
from unittest.mock import Mock
from threading import Event

import pytest

from telegram.microphone import MicCapture
from main_window.chat_events import ChatEventsMixin
from telegram import microphone, panel_voice, voice
from telegram.panel_playback import Playback, TelegramPlaybackMixin
from telegram.panel_voice import TelegramVoiceMixin


def test_telegram_audio_takes_global_pause_only_when_that_panel_is_visible_and_playing():
    telegram = Mock()
    telegram.IsShownOnScreen.return_value = True
    whatsapp = Mock()
    window = SimpleNamespace(telegram_panel=telegram, conversations_panel=whatsapp)
    telegram.toggle_telegram_playback.return_value = True
    ChatEventsMixin._on_global_toggle_audio_playback(window, None)
    whatsapp.toggle_current_audio_playback.assert_not_called()
    telegram.toggle_telegram_playback.return_value = False
    ChatEventsMixin._on_global_toggle_audio_playback(window, None)
    whatsapp.toggle_current_audio_playback.assert_called_once_with()


def test_global_pause_can_reach_telegram_after_the_view_loses_focus():
    telegram = Mock()
    telegram.IsShownOnScreen.return_value = False
    whatsapp = Mock()
    window = SimpleNamespace(telegram_panel=telegram, conversations_panel=whatsapp)
    whatsapp.toggle_current_audio_playback.return_value = False
    ChatEventsMixin._on_global_toggle_audio_playback(window, None)
    telegram.toggle_telegram_playback.assert_called_once_with()

    telegram.reset_mock()
    whatsapp.toggle_current_audio_playback.return_value = True
    ChatEventsMixin._on_global_toggle_audio_playback(window, None)
    telegram.toggle_telegram_playback.assert_not_called()


def test_voice_send_waits_for_server_update_and_keeps_reply_and_audio_on_failure(tmp_path):
    class Panel(TelegramVoiceMixin):
        def IsBeingDeleted(self):
            return False

    clip = tmp_path / "voice.ogg"
    clip.write_bytes(b"OggS")
    panel = Panel()
    panel._set_voice_state = Mock()
    panel.reply_status = Mock()
    panel._voice_token = 1
    panel._reply_to = panel._voice_reply_target = 55
    panel._voice_state = "sending"
    panel._voice_send_id = None
    panel._voice_events = {}
    panel._voice_clip = (clip, 3)
    request_result = Future()
    request_result.set_result({"id": 88, "sending_state": {"@type": "messageSendingStatePending"}})
    panel._voice_request_done(1, request_result)
    panel._set_voice_state.assert_not_called()
    assert panel._observe_voice_send({"old_message_id": 88, "content_type": "messageVoiceNote"}, False)
    panel._set_voice_state.assert_called_once_with("ready", "telegram_voice_send_failed", focus="send_voice")
    assert panel._reply_to == 55 and clip.is_file()


def test_pausing_microphone_does_not_store_paused_audio():
    capture = MicCapture(audio_module=SimpleNamespace(paContinue=0))
    capture.rate, capture.channels = 16000, 1
    capture._callback(b"before", 3, None, 0)
    capture.set_paused(True)
    capture._callback(b"paused", 3, None, 0)
    capture.set_paused(False)
    capture._callback(b"after!", 3, None, 0)
    assert capture.finish() == [b"before", b"after!"]


def test_microphone_open_is_not_ready_until_a_nonempty_buffer_arrives(monkeypatch):
    monkeypatch.setattr(microphone, "_FIRST_AUDIO_TIMEOUT", 0)
    monkeypatch.setattr(microphone, "recording_configs_for", lambda *a, **k: [(48000, 1)])
    capture = MicCapture(audio_module=SimpleNamespace(paContinue=0, paInt16=8))
    stream = Mock()
    capture._pa = Mock()
    capture._pa.open.return_value = stream

    assert capture._try_open(0)
    assert capture._pa.open.call_args.kwargs["start"] is False
    stream.start_stream.assert_called_once_with()
    capture._callback(b"", 0, None, 0)
    assert not capture.wait_for_audio()

    capture._callback(b"\0\0", 1, None, 0)
    assert capture.wait_for_audio()
    assert capture.finish() == [b"\0\0"]


@pytest.mark.parametrize("opened,has_audio,expected_error", [
    (False, False, "voice_recording_device_failed"),
    (True, False, "telegram_voice_no_audio"),
    (True, True, None),
])
def test_record_command_reports_ready_only_after_microphone_delivers_audio(
        monkeypatch, opened, has_audio, expected_error):
    capture = Mock()
    capture.open.return_value = opened
    capture.wait_for_audio.return_value = has_audio
    monkeypatch.setattr(panel_voice, "MicCapture", lambda *_, **__: capture)
    monkeypatch.setattr(panel_voice.wx, "CallAfter", lambda fn, *args: fn(*args))
    panel = SimpleNamespace(_stop_voice=Mock(), _voice_token=1,
                            IsBeingDeleted=lambda: False, _voice_state="opening",
                            _set_voice_state=Mock(), _play_effect=Mock(return_value=False))
    panel._voice_opened = lambda *args: TelegramVoiceMixin._voice_opened(panel, *args)

    TelegramVoiceMixin._open_voice_worker(panel, 1, "")

    if expected_error is None:
        panel._set_voice_state.assert_called_once_with("recording", "recording_in_progress", announce=True)
        assert panel._voice_capture is capture
    else:
        panel._set_voice_state.assert_called_once_with("idle", expected_error, focus="record")
        panel._play_effect.assert_not_called()
    assert capture.close.call_count == int(opened and not has_audio)
    assert capture.wait_for_audio.call_count == int(opened)


@pytest.mark.parametrize("chunks,status", [
    ([], "telegram_voice_no_audio"),
    ([b"\0\0"], "telegram_voice_encode_failed"),
])
def test_quick_stop_and_encoder_failure_get_distinct_statuses(monkeypatch, tmp_path, chunks, status):
    capture = SimpleNamespace(finish=lambda: chunks, rate=48000, channels=1)
    encode = Mock(side_effect=CalledProcessError(1, "ffmpeg"))
    monkeypatch.setattr(panel_voice, "encode_note", encode)
    monkeypatch.setattr(panel_voice, "data_path", lambda *parts: str(tmp_path.joinpath(*parts)))
    monkeypatch.setattr(panel_voice.wx, "CallAfter", lambda fn, *args: fn(*args))
    panel = SimpleNamespace(_voice_state="processing", IsBeingDeleted=lambda: False, _voice_token=1,
                            _set_voice_state=Mock(), _send_voice=Mock())
    panel._voice_encoded = lambda *args: TelegramVoiceMixin._voice_encoded(panel, *args)

    TelegramVoiceMixin._encode_voice_worker(panel, 1, capture)

    panel._set_voice_state.assert_called_once_with("idle", status, focus="record")
    panel._send_voice.assert_not_called()
    assert encode.call_count == int(bool(chunks))


def test_voice_intermediate_status_stays_visible_without_speech():
    panel = SimpleNamespace(_voice_state="recording", _stop_sending_activity=Mock(),
                            _refresh_action_buttons=Mock(), _set_status=Mock(),
                            recording_speech_is_muted=lambda: False)
    TelegramVoiceMixin._set_voice_state(panel, "processing", "telegram_preparing_voice", announce=False)
    panel._set_status.assert_called_once_with("telegram_preparing_voice", announce=False)
    panel._stop_sending_activity.assert_called_once_with()
    TelegramVoiceMixin._set_voice_state(panel, "idle", "telegram_message_sent")
    panel._set_status.assert_called_with("telegram_message_sent", announce=True)


@pytest.mark.parametrize("record_shown", [True, False])
def test_a_finished_recording_leaves_the_focus_in_the_field_when_record_is_not_there(record_shown):
    record = Mock(IsShown=lambda: record_shown)
    panel = SimpleNamespace(_voice_state="processing", _stop_sending_activity=Mock(),
                            _refresh_action_buttons=Mock(), _set_status=Mock(),
                            recording_speech_is_muted=lambda: False, _focus_after_hidden_button=Mock(),
                            messages_pane=Mock(IsShownOnScreen=lambda: True), _action_buttons={"record": record})
    TelegramVoiceMixin._set_voice_state(panel, "idle", "telegram_message_sent", focus="record")
    # The field still holds text, so Send stands where Record would be.
    assert record.SetFocus.called == record_shown
    assert panel._focus_after_hidden_button.called == (not record_shown)


@pytest.mark.parametrize("state, status", [
    ("opening", "recording_in_progress"), ("recording", "recording_in_progress"), ("paused", "recording_paused"),
    ("processing", "telegram_preparing_voice"), ("ready", "telegram_voice_ready"),
    ("sending", "telegram_sending_message"),
])
def test_what_waits_for_a_voice_message_hears_where_it_is(state, status):
    assert TelegramVoiceMixin._voice_busy_status(SimpleNamespace(_voice_state=state)) == status


def test_pausing_before_the_download_is_done_does_not_announce_playback_as_started():
    playback = Playback(("chat", 88))
    panel = SimpleNamespace(_playback=playback, _set_status=Mock())
    assert TelegramPlaybackMixin.toggle_telegram_playback(panel)
    panel._set_status.assert_called_with("telegram_audio_paused", announce=False)
    assert TelegramPlaybackMixin.toggle_telegram_playback(panel)
    panel._set_status.assert_called_with("telegram_audio_loading", announce=False)


def test_playback_accepts_a_later_tdlib_file_update_and_uses_winzapp_output(tmp_path):
    clip = tmp_path / "audio.ogg"
    clip.write_bytes(b"OggS")
    pending = Playback(("chat", 88), file_id=25)
    panel = SimpleNamespace(_playback=pending, main_window=SimpleNamespace(sound_system=object()),
                            _open_bass=Mock(), _stop_audio_timer=Mock())
    TelegramPlaybackMixin._audio_file_update(panel, {"id": 71, "local": {
        "path": str(clip), "is_downloading_completed": True}})
    TelegramPlaybackMixin._audio_file_update(panel, {"id": 25, "local": {
        "path": str(clip), "is_downloading_completed": False}})
    panel._open_bass.assert_not_called()
    ready = {"id": 25, "local": {"path": str(clip), "is_downloading_completed": True}}
    TelegramPlaybackMixin._audio_file_update(panel, ready)
    TelegramPlaybackMixin._audio_file_update(panel, ready)
    panel._open_bass.assert_called_once_with(pending, allow_conversion=True)
    assert pending.path == clip


@pytest.mark.skipif(not voice.encoder_path().is_file(), reason="Portable FFmpeg is unavailable")
def test_playback_decodes_real_ogg_and_notifies_only_after_sending_pcm(tmp_path, monkeypatch):
    import pyaudio

    clip, _ = voice.encode_note([b"\0\0" * 1000], 16000, 1, tmp_path)
    stream, output = Mock(), Mock()
    output.open.return_value = stream
    monkeypatch.setattr(pyaudio, "PyAudio", lambda: output)
    on_start = Mock(side_effect=lambda: stream.write.assert_called())
    voice.play_audio(str(clip), Event(), Event(), on_start)
    on_start.assert_called_once_with()
    output.terminate.assert_called_once_with()
