"""Record PCM for a Telegram voice message off the UI thread."""

from __future__ import annotations

import logging
import threading

from core.audio_devices import (
    fallback_input_device_indices,
    find_input_device_index,
    recording_configs_for,
)

try:
    import pyaudio
except ImportError:  # no wheel for this Python: the panel says "unavailable"
    pyaudio = None

_FRAMES_PER_BUFFER = 4096
_FIRST_AUDIO_TIMEOUT = 2.0
_MAX_CAPTURE_SECONDS = 300


def is_available() -> bool:
    return pyaudio is not None


class MicCapture:
    """The Telegram voice-message microphone. ``chunks`` fills from PortAudio's thread."""

    def __init__(self, device_name="", on_full=None, audio_module=None):
        self._device_name = device_name or ""
        self._on_full = on_full
        self._audio = audio_module or pyaudio
        self._pa = None
        self._stream = None
        self._lock = threading.Lock()
        self._has_audio = threading.Event()
        self._bytes = 0
        self._full = False
        self._paused = False
        self.chunks = []
        self.rate = 0
        self.channels = 0

    # ── Worker thread ────────────────────────────────────────────────────────

    def open(self) -> bool:
        """Open the stream and start capturing; False when no device would."""
        if self._audio is None:
            return False
        try:
            self._pa = self._audio.PyAudio()
            index = (find_input_device_index(self._device_name, self._pa)
                     if self._device_name else None)
            if self._try_open(index):
                return True
            if index is not None and self._try_open(None):
                return True
            for other in fallback_input_device_indices(self._pa, exclude=(index,)):
                if self._try_open(other):
                    logging.info("[telegram] opened an enumerated input device instead")
                    return True
        except Exception as exc:
            # The type only: a driver's text can name the device.
            logging.warning("[telegram] could not open the microphone: %s",
                            type(exc).__name__)
        self.close()
        return False

    def wait_for_audio(self) -> bool:
        """Wait on the worker for the first input buffer after opening."""
        return self._has_audio.wait(_FIRST_AUDIO_TIMEOUT)

    def finish(self) -> list:
        """Stop and release the device; the PCM chunks captured."""
        self._release()
        with self._lock:
            chunks, self.chunks = self.chunks, []
        return chunks

    def close(self) -> None:
        """Stop and drop everything captured."""
        self._release()
        with self._lock:
            self.chunks = []

    def set_paused(self, paused: bool) -> None:
        """Keep the device open and stop retaining input while paused."""
        with self._lock:
            self._paused = paused

    # ── Internals ────────────────────────────────────────────────────────────

    def _try_open(self, device_index) -> bool:
        for rate, channels in recording_configs_for(device_index, self._pa,
                                                    prefer_stereo=False):
            stream = None
            try:
                stream = self._pa.open(
                    rate=rate, channels=channels, format=self._audio.paInt16,
                    input=True, input_device_index=device_index,
                    frames_per_buffer=_FRAMES_PER_BUFFER,
                    stream_callback=self._callback, start=False,
                )
                self.rate, self.channels = rate, channels
                stream.start_stream()
                self._stream = stream
                return True
            except Exception:
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
                continue
        return False

    def _callback(self, in_data, frame_count, time_info, status):
        # PortAudio's thread: keep it short.
        notify = False
        with self._lock:
            if in_data and not self._full and not self._paused:
                self.chunks.append(in_data)
                if self._bytes == 0:
                    self._has_audio.set()
                self._bytes += len(in_data)
                limit = self.rate * self.channels * 2 * _MAX_CAPTURE_SECONDS
                if limit > 0 and self._bytes >= limit:
                    self._full = notify = True
        if notify and self._on_full is not None:
            try:
                self._on_full()
            except Exception:
                pass
        return (None, getattr(self._audio, "paContinue", 0))

    def _release(self) -> None:
        stream, self._stream = self._stream, None
        pa, self._pa = self._pa, None
        if stream is not None:
            try:
                stream.stop_stream()
                stream.close()
            except Exception:
                pass
        if pa is not None:
            try:
                pa.terminate()
            except Exception:
                pass
