from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock
from threading import Event

import pytest

from telegram.microphone import MicCapture
from main_window.chat_events import ChatEventsMixin
from telegram import voice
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


def test_voice_intermediate_status_stays_visible_without_speech():
    panel = SimpleNamespace(_voice_state="recording", _stop_sending_activity=Mock(),
                            _refresh_action_buttons=Mock(), _set_status=Mock(),
                            recording_speech_is_muted=lambda: False)
    TelegramVoiceMixin._set_voice_state(panel, "processing", "telegram_preparing_voice", announce=False)
    panel._set_status.assert_called_once_with("telegram_preparing_voice", announce=False)
    panel._stop_sending_activity.assert_called_once_with()
    TelegramVoiceMixin._set_voice_state(panel, "idle", "telegram_message_sent")
    panel._set_status.assert_called_with("telegram_message_sent", announce=True)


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
