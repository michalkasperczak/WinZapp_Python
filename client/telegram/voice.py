"""Encode a microphone capture to the OGG/Opus format Telegram expects."""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
from pathlib import Path

from app_paths import resource_path
from core.voice_stereo import opus_encode_args


def encoder_path() -> Path:
    return Path(resource_path("lib", "ffmpeg.exe"))


def encode_note(pcm, rate: int, channels: int, directory: Path) -> tuple[Path, int]:
    """Encode *pcm*, a file of 16-bit samples, which the encoder reads itself."""
    size = pcm.seek(0, os.SEEK_END)
    pcm.seek(0)
    if not size or rate <= 0 or channels <= 0:
        raise ValueError("Empty microphone capture")
    duration = math.ceil(size / (rate * channels * 2))
    directory.mkdir(parents=True, exist_ok=True)
    fd, filename = tempfile.mkstemp(prefix="voice-", suffix=".ogg", dir=directory)
    os.close(fd)
    output = Path(filename)
    try:
        subprocess.run([
            str(encoder_path()), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "s16le", "-ar", str(rate), "-ac", str(channels), "-i", "pipe:0",
            *opus_encode_args(), str(output),
        ], stdin=pcm, capture_output=True, check=True, timeout=max(60, duration),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not output.stat().st_size:
            raise ValueError("Empty voice note")
    except Exception:
        output.unlink(missing_ok=True)
        raise
    return output, duration


def play_audio(path, stopped, paused, on_start) -> None:
    import pyaudio

    rate = 48000
    audio = pyaudio.PyAudio()
    stream = None
    decoder = None
    try:
        stream = audio.open(format=pyaudio.paInt16, channels=1, rate=rate, output=True)
        decoder = subprocess.Popen([
            str(encoder_path()), "-hide_banner", "-loglevel", "error", "-nostdin",
            "-i", path, "-vn", "-f", "s16le", "-ac", "1", "-ar", str(rate), "pipe:1",
        ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        started = False
        while not stopped.is_set():
            if paused.is_set():
                stopped.wait(0.06)
                continue
            data = decoder.stdout.read(4096)
            if not data:
                if decoder.wait(timeout=5):
                    raise ValueError("Audio decoding failed")
                if not started and not stopped.is_set():
                    raise ValueError("Audio contained no decoded frames")
                break
            stream.write(data)
            if not started:
                started = True
                on_start()
    finally:
        try:
            if decoder is not None:
                try:
                    if decoder.poll() is None:
                        decoder.terminate()
                        try:
                            decoder.wait(timeout=2)
                        except subprocess.TimeoutExpired:
                            decoder.kill()
                            decoder.wait(timeout=2)
                finally:
                    decoder.stdout.close()
        finally:
            try:
                if stream is not None:
                    stream.close()
            finally:
                audio.terminate()
