"""Record, send, or discard a Telegram voice note."""

from __future__ import annotations

import logging
from subprocess import CalledProcessError
from pathlib import Path
from threading import Thread

import wx

from app_paths import data_path
from .microphone import MicCapture, is_available
from .voice import encode_note, encoder_path


class TelegramVoiceMixin:
    def _init_voice(self):
        self._voice_state = "idle"
        self._voice_token = 0
        self._voice_capture = None
        self._voice_clip = None
        self._voice_send_id = None
        self._voice_events = {}
        self._voices_left = {}  # (chat id, message id) -> the file Telegram is still to send.
        self._voice_supported = is_available() and encoder_path().is_file()
        self._voice_send_after_encoding = False
        self._voice_disk_full = False
        self._voice_reply_target = None

    def _voice_available(self):
        return self._voice_supported

    def _voice_busy_status(self):
        """What to say when something has to wait for the voice message."""
        return {"paused": "recording_paused", "processing": "telegram_preparing_voice",
                "ready": "telegram_voice_ready", "sending": "telegram_sending_message"}.get(
                    self._voice_state, "recording_in_progress")

    def _voice_pending(self):
        return self._voice_state != "idle"

    def voice_recording_active(self) -> bool:
        """The microphone is open: for what stands aside while the user records
        (main_window/calls.py, away.py)."""
        return self._voice_state in ("opening", "recording", "paused")

    def recording_speech_is_muted(self) -> bool:
        return (self._voice_state in ("recording", "paused") and bool(
            self.main_window.settings.get("speech_content", {}).get("silence_while_recording", False)))

    def _voice_record_or_stop(self):
        if self._voice_state in ("recording", "paused"):
            self._stop_voice()
            return
        if self._voice_state != "idle" or not self._voice_available():
            return
        self._stop_playback()
        self._voice_token += 1
        token = self._voice_token
        self._set_voice_state("opening")
        device = getattr(self.main_window, "effective_input_device_name", "")
        Thread(target=self._open_voice_worker, args=(token, device), daemon=True).start()

    def _open_voice_worker(self, token, device):
        capture = MicCapture(device, on_full=lambda: wx.CallAfter(self._stop_full_voice, token))
        if not capture.open():
            wx.CallAfter(self._voice_opened, token, None, "voice_recording_device_failed")
        elif capture.wait_for_audio():
            wx.CallAfter(self._voice_opened, token, capture)
        else:
            capture.close()
            logging.warning("[telegram] microphone opened but delivered no audio")
            wx.CallAfter(self._voice_opened, token, None, "telegram_voice_no_audio")

    def _voice_opened(self, token, capture, error=None):
        if token != self._voice_token or self.IsBeingDeleted():
            if capture:
                Thread(target=capture.close, daemon=True).start()
            return
        if self._voice_state == "discarding":
            self._release_voice(token, capture)
            return
        if capture is None:
            self._set_voice_state("idle", error, focus="record")
            return
        self._voice_capture = capture
        sounded = self._play_effect("voicemsg_startrecording_sound")
        self._set_voice_state("recording", "recording_in_progress", announce=not sounded)

    def _toggle_voice_pause(self):
        if self._voice_state not in ("recording", "paused"):
            return
        paused = self._voice_state == "recording"
        self._voice_capture.set_paused(paused)
        self._set_voice_state("paused" if paused else "recording",
                              "recording_paused" if paused else "recording_in_progress")

    def _voice_send_command(self):
        if self._voice_state in ("recording", "paused"):
            self._stop_voice(send=True)
        elif self._voice_state == "ready":
            self._send_voice()

    def _stop_full_voice(self, token):
        """The disk can take no more of the recording: what there is is kept
        and the user told, with the focus left where it is."""
        if token == self._voice_token and self._voice_state in ("recording", "paused"):
            self._stop_voice(disk_full=True)

    def _stop_voice(self, *, send=False, disk_full=False):
        if self._voice_state not in ("recording", "paused"):
            return
        self._voice_send_after_encoding = send
        self._voice_disk_full = disk_full
        capture, self._voice_capture = self._voice_capture, None
        self._set_voice_state("processing", "telegram_preparing_voice", announce=False)
        Thread(target=self._encode_voice_worker, args=(self._voice_token, capture), daemon=True).start()

    def _encode_voice_worker(self, token, capture):
        audio = None
        error = "telegram_voice_encode_failed"
        try:
            pcm = capture.finish()
            if pcm is not None:
                with pcm:
                    audio = encode_note(pcm, capture.rate, capture.channels,
                                        Path(data_path("telegram", "voice-drafts")))
                error = None
            else:
                logging.warning("[telegram] voice recording ended without audio")
                error = "telegram_voice_no_audio"
        except CalledProcessError as exc:
            logging.warning("[telegram] voice encoder exited with code %s", exc.returncode)
        except Exception as exc:
            logging.warning("[telegram] could not prepare voice recording: %s", type(exc).__name__)
        wx.CallAfter(self._voice_encoded, token, audio, error)

    def _voice_encoded(self, token, audio, error):
        if token != self._voice_token or self.IsBeingDeleted() or self._voice_state == "discarding":
            if audio is not None:
                audio[0].unlink(missing_ok=True)
            if token == self._voice_token and not self.IsBeingDeleted():
                self._set_voice_state("idle", focus="record")
            return
        if audio is None:
            self._set_voice_state("idle", error, focus=None if self._voice_disk_full else "record")
            return
        self._voice_clip = audio
        if self._voice_disk_full:
            self._set_voice_state("ready", "telegram_voice_disk_full")
        elif self._voice_send_after_encoding and self._service and self._current_chat:
            self._set_voice_state("ready")
            self._send_voice()
        else:
            self._set_voice_state("ready", "telegram_voice_ready", focus="send_voice", announce=False)

    def _discard_voice(self):
        state = self._voice_state
        if state in ("opening", "processing"):
            self._set_voice_state("discarding")
        elif state in ("recording", "paused"):
            capture, self._voice_capture = self._voice_capture, None
            self._set_voice_state("discarding")
            self._release_voice(self._voice_token, capture)
        elif state == "ready":
            self._clear_voice_clip()
            self._set_voice_state("idle", focus="record")

    def _release_voice(self, token, capture):
        def release():
            if capture is not None:
                capture.close()
            wx.CallAfter(self._voice_released, token)

        Thread(target=release, daemon=True).start()

    def _voice_released(self, token):
        if token == self._voice_token and not self.IsBeingDeleted():
            self._set_voice_state("idle", focus="record")

    def _set_voice_state(self, state, status=None, focus=None, *, announce=True):
        previous = self._voice_state
        self._voice_state = state
        if state == "recording" and previous != state:
            self._send_activity("chatActionRecordingVoiceNote")
        elif previous == "recording" and state != previous:
            self._stop_sending_activity()
        self._refresh_action_buttons()
        if status:
            self._set_status(status, announce=announce and not self.recording_speech_is_muted())
        if focus and self.messages_pane.IsShownOnScreen():
            button = self._action_buttons[focus]
            if button.IsShown():
                button.SetFocus()
            else:  # Record is not there while the field holds text.
                self._focus_after_hidden_button()

    def _clear_voice_clip(self):
        clip, self._voice_clip = self._voice_clip, None
        if clip is not None:
            try:
                clip[0].unlink(missing_ok=True)
            except OSError:
                pass

    def _send_voice(self):
        if getattr(self.main_window, "_user_offline", False):
            # Not sent until offline mode ends, it would hold the chat open all that time.
            self._set_voice_state("ready", "telegram_voice_offline", focus="send_voice")
            return
        path, duration = self._voice_clip
        self._voice_send_id = None
        self._voice_events.clear()
        key = self._current_chat.key
        reply_to = self._reply_to
        self._voice_reply_target = reply_to
        self._set_voice_state("sending", "telegram_sending_message", announce=False)
        try:
            future = self._service.send_voice_note(key, str(path), duration, reply_to=reply_to)
        except (OSError, ValueError):
            self._finish_voice_send(False)
            return
        token = self._voice_token
        future.add_done_callback(lambda f: wx.CallAfter(self._voice_request_done, token, f))

    def _voice_request_done(self, token, future):
        if token != self._voice_token or self._voice_state != "sending" or self.IsBeingDeleted():
            return
        if future.exception() is not None:
            self._finish_voice_send(False)
            return
        response = future.result()
        self._voice_send_id = response.get("id")
        state = response.get("sending_state")
        if (state or {}).get("@type") == "messageSendingStateFailed":
            self._finish_voice_send(False)
            return
        if not state:
            self._finish_voice_send(True)
        elif self._voice_send_id in self._voice_events:
            self._finish_voice_send(self._voice_events[self._voice_send_id])
        elif getattr(self.main_window, "_user_offline", False):
            self._leave_voice_to_telegram()

    def _leave_voice_to_telegram(self):
        """Let go of the chat of a voice message being sent. TDLib sends it by
        itself once offline mode ends, or the session is started again."""
        if self._voice_state == "sending" and self._voice_send_id is not None:
            self._voices_left[self._current_chat.key.chat_id, self._voice_send_id] = self._voice_clip[0]
            self._voice_clip = None
            self._finish_voice_send(True, "status_pending")

    def _delete_sent_voice(self, chat_id, message_id):
        if (path := self._voices_left.pop((chat_id, message_id), None)) is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def _observe_voice_send(self, data, succeeded):
        if self._voice_state != "sending" or not data.get("old_message_id"):
            return False
        if self._voice_send_id == data["old_message_id"]:
            self._finish_voice_send(succeeded)
            return True
        if self._voice_send_id is None and data.get("content_type") == "messageVoiceNote":
            self._voice_events[data["old_message_id"]] = succeeded
            return True
        return False

    def _finish_voice_send(self, succeeded, status="status_sent"):
        self._voice_events.clear()
        self._voice_send_id = None
        if succeeded:
            if self._reply_to == self._voice_reply_target:
                self._reply_to = None
                self.reply_status.SetLabel("")
            self._clear_voice_clip()
            self._set_voice_state("idle", status, announce=False)
        else:
            self._set_voice_state("ready", "telegram_voice_send_failed", focus="send_voice")
        self._voice_reply_target = None
