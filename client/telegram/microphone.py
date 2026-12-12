"""Record PCM for a Telegram voice message off the UI thread."""

from __future__ import annotations

import logging
import shutil
import tempfile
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
#: The disk space left free, besides what the encoded recording will take (at
#: most half of its PCM): a recording goes on while there is more.
_SPARE_DISK_BYTES = 20_000_000


def is_available() -> bool:
    return pyaudio is not None


class MicCapture:
    """The Telegram voice-message microphone. PortAudio's thread writes the
    PCM to a temporary file, so a long recording does not fill the memory;
    ``on_full`` is called once when the disk can take no more of it."""

    def __init__(self, device_name="", on_full=None, audio_module=None):
        self._device_name = device_name or ""
        self._on_full = on_full
        self._audio = audio_module or pyaudio
        self._pa = None
        self._stream = None
        self._lock = threading.Lock()
        self._has_audio = threading.Event()
        self._pcm = None
        self._full = False
        self._paused = False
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

    def finish(self):
        """Stop and release the device; the captured PCM as a file for the
        caller to close (which deletes it), or None."""
        self._release()
        with self._lock:
            pcm, self._pcm = self._pcm, None
        return pcm

    def close(self) -> None:
        """Stop and drop everything captured."""
        pcm = self.finish()
        if pcm is not None:
            pcm.close()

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
                try:
                    self._keep(in_data)
                except OSError:
                    self._full = notify = True
                else:
                    self._has_audio.set()
        if notify and self._on_full is not None:
            try:
                self._on_full()
            except Exception:
                pass
        return (None, getattr(self._audio, "paContinue", 0))

    def _keep(self, data) -> None:
        if self._pcm is None:
            self._pcm = tempfile.TemporaryFile(prefix="winzapp-telegram-voice-", buffering=0)
        if shutil.disk_usage(tempfile.gettempdir()).free < _SPARE_DISK_BYTES + self._pcm.tell() // 2:
            raise OSError("The disk is full")
        self._pcm.write(data)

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
