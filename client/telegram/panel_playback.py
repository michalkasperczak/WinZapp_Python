"""Play Telegram voice messages through the output device WinZapp uses."""

from __future__ import annotations

from dataclasses import dataclass, field
import logging
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from threading import Event, Lock, Thread

import wx

from core.audio_transcode import transcode_audio_to_wav
from core.playback_controls import seek_stream, voice_sequence_enabled, voice_sequence_follows_focus
from .list_rows import focus_row, focused_index
from .panel_downloads import STALLED_SECONDS
from .panel_audio_speed import SPEED_STEPS, configured_speed, open_speed_stream
from .voice import encoder_path, play_audio


@dataclass
class Playback:
    message: tuple
    file_id: int = 0
    stopped: Event = field(default_factory=Event)
    paused: Event = field(default_factory=Event)
    started: bool = False
    path: Path | None = None
    stream: object | None = None
    timer: object | None = None
    scratch: TemporaryDirectory | None = None
    source: object | None = None
    speed_index: int | None = None
    in_sequence: bool = False


class TelegramPlaybackMixin:
    def _init_playback(self):
        self._playback = None
        self._playback_lock = Lock()

    def audio_playing(self) -> bool:
        """A voice message or other audio is being heard (main_window/default_audio_devices.py)."""
        playback = self._playback
        return playback is not None and playback.started and not playback.paused.is_set()

    def _can_play_message(self, message):
        return bool(self._service and message and message.file_id
                    and message.kind in ("messageVoiceNote", "messageAudio")
                    and (getattr(self.main_window, "sound_system", None) is not None
                         or self._voice_available()))

    def _can_play_selected(self):
        return self._can_play_message(self._selected_message())

    def _play_selected(self):
        message = self._selected_message()
        if self._can_play_message(message) and not self._voice_pending():
            self._play_message(message)

    def _play_message(self, message, *, in_sequence=False):
        identity = message.key, message.message_id
        if self._playback is not None and self._playback.message == identity:
            self.toggle_telegram_playback()
            if self._playback is not None and self._playback.path is None:
                # There is no sound yet to tell which it is now.
                self.main_window.output(self.i18n.t(
                    "telegram_audio_paused" if self._playback.paused.is_set() else "downloading"))
            return
        self._stop_playback()
        playback = Playback(identity, message.file_id, in_sequence=in_sequence)
        self._playback = playback
        self._set_status("telegram_audio_loading", announce=False)
        playback.timer = wx.CallLater(STALLED_SECONDS * 1000, self._audio_finished, playback, False)
        future = self._fetch_file(message.file_id)
        future.add_done_callback(lambda f: wx.CallAfter(self._audio_ready, playback, f))

    def _audio_ready(self, playback, future):
        if self.IsBeingDeleted() or self._playback is not playback or playback.path is not None:
            return
        if future.exception() is not None:
            self._audio_finished(playback, False)
            return
        self._audio_file_update(future.result())

    def _audio_file_update(self, file):
        playback = self._playback
        if playback is None or playback.file_id != file.get("id") or playback.path is not None:
            return
        local = file.get("local") or {}
        path = local.get("path")
        if not path or not local.get("is_downloading_completed"):
            if playback.timer is not None:
                playback.timer.Start()  # It gets on: wait from here again.
            return
        if not Path(path).is_file():
            self._audio_finished(playback, False)
            return
        playback.path = Path(path)
        self._stop_audio_timer(playback)
        if getattr(self.main_window, "sound_system", None) is not None:
            self._open_bass(playback, allow_conversion=True)
        else:
            Thread(target=self._play_audio_worker, args=(playback, path), daemon=True).start()

    def _open_bass(self, playback, *, allow_conversion):
        from sound_lib.effects import Tempo
        from sound_lib.stream import FileStream
        from ui.conversation_panel.audio_playback import _is_output_device_error

        index = configured_speed(self.main_window.settings)

        def open_stream():
            playback.stream, playback.source = open_speed_stream(playback.path, SPEED_STEPS[index], FileStream, Tempo)
            playback.speed_index = index if playback.source is not None else None

        try:
            try:
                open_stream()
            except Exception as error:
                if not (_is_output_device_error(error) and self.main_window.sound_system.handle_playback_failure()):
                    raise
                open_stream()
            if not playback.paused.is_set():
                playback.stream.play()
                self._audio_started(playback)
            self._refresh_action_buttons()
            playback.timer = wx.CallLater(120, self._poll_bass, playback)
        except Exception as error:
            self._free_stream(playback)
            if allow_conversion and not _is_output_device_error(error):
                Thread(target=self._convert_for_bass, args=(playback,), daemon=True).start()
            else:
                logging.info("[telegram] audio output failed (%s)", type(error).__name__)
                self._audio_finished(playback, False)

    def _convert_for_bass(self, playback):
        scratch = TemporaryDirectory(prefix="winzapp-telegram-audio-")
        try:
            source = Path(scratch.name) / "audio"
            shutil.copyfile(playback.path, source)
            converted = transcode_audio_to_wav(str(encoder_path()), str(source))
        except OSError:
            converted = None
        wx.CallAfter(self._converted_for_bass, playback, scratch, converted)

    def _converted_for_bass(self, playback, scratch, converted):
        if self.IsBeingDeleted() or self._playback is not playback:
            scratch.cleanup()
            return
        playback.scratch = scratch
        if not converted:
            self._audio_finished(playback, False)
            return
        playback.path = Path(converted)
        self._open_bass(playback, allow_conversion=False)

    def _poll_bass(self, playback):
        if self.IsBeingDeleted() or self._playback is not playback:
            return
        try:
            finished = playback.started and not playback.paused.is_set() and playback.stream.is_stopped
        except Exception:
            self._audio_finished(playback, False)
            return
        if finished:
            self._audio_finished(playback, True)
        else:
            playback.timer = wx.CallLater(120, self._poll_bass, playback)

    def _play_audio_worker(self, playback, path):
        try:
            with self._playback_lock:
                if playback.stopped.is_set():
                    return
                play_audio(path, playback.stopped, playback.paused,
                           on_start=lambda: wx.CallAfter(self._audio_started, playback))
            ok = True
        except Exception as error:
            logging.info("[telegram] audio output failed (%s)", type(error).__name__)
            ok = False
        wx.CallAfter(self._audio_finished, playback, ok)

    def _audio_started(self, playback):
        if not self.IsBeingDeleted() and self._playback is playback and self._service is not None:
            if not playback.started:
                playback.started = True
                self._service.open_message_content(*playback.message)
            if not playback.paused.is_set():
                self._set_status("telegram_audio_playing", announce=False)

    def _audio_finished(self, playback, ok):
        if self.IsBeingDeleted() or self._playback is not playback:
            return
        self._stop_playback()
        if not ok:
            self._set_status("audio_playback_failed")
        elif not self._play_next_voice_note(playback):
            if playback.in_sequence and voice_sequence_enabled(self.main_window.settings):
                self._play_effect("audio_transition_end_sound")
            if self._status_key in ("telegram_audio_loading", "telegram_audio_playing", "telegram_audio_paused"):
                self._set_status("telegram_connected", announce=False)

    def _play_next_voice_note(self, playback):
        settings = self.main_window.settings
        chat = self._current_chat
        if (not playback.started or not voice_sequence_enabled(settings) or chat is None
                or chat.key != playback.message[0] or self._voice_pending()):
            return False
        previous = None
        for index, row in enumerate(self._message_rows):
            message = row.message
            if message is None:
                continue
            if previous is None:
                if (message.key, message.message_id) == playback.message:
                    if message.kind != "messageVoiceNote":
                        return False
                    previous = index
                continue
            if message.key != chat.key or message.kind != "messageVoiceNote" or not self._can_play_message(message):
                return False
            if (voice_sequence_follows_focus(settings) and self.messages_list.HasFocus()
                    and focused_index(self.messages_list) == previous):
                focus_row(self.messages_list, index, take_focus=True)
            self._play_effect("audio_transition_next_sound")
            self._play_message(message, in_sequence=True)
            return True
        return False

    def toggle_telegram_playback(self):
        playback = self._playback
        if playback is None:
            return False
        try:
            if playback.paused.is_set():
                playback.paused.clear()
                if playback.stream is not None:
                    playback.stream.play()
                    self._audio_started(playback)
                else:
                    self._set_status("telegram_audio_playing" if playback.started else "telegram_audio_loading",
                                     announce=False)
            else:
                playback.paused.set()
                if playback.stream is not None and playback.started:
                    playback.stream.pause()
                self._set_status("telegram_audio_paused", announce=False)
        except Exception:
            self._audio_finished(playback, False)
        return True

    def _seek(self, seconds=0, edge=None):
        stream = self._playback.stream if self._playback is not None else None
        return seek_stream(stream, offset=seconds, edge=edge)

    @staticmethod
    def _stop_audio_timer(playback):
        if playback.timer is not None:
            playback.timer.Stop()
            playback.timer = None

    @staticmethod
    def _free_stream(playback):
        channels = playback.stream, playback.source
        playback.stream = playback.source = None
        for channel in filter(None, channels):
            try:
                channel.free()
            except Exception:
                logging.debug("[telegram] sound stream already unavailable")

    def _stop_playback(self):
        playback, self._playback = self._playback, None
        if playback is not None:
            playback.stopped.set()
            self._stop_audio_timer(playback)
            self._free_stream(playback)
            if playback.scratch is not None:
                playback.scratch.cleanup()
            self._refresh_action_buttons()
