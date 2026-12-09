"""Make the three Telegram message sounds of the default sound pack.

    python -m winzapp_tools.telegram_message_sounds [--ffmpeg PATH] [--out DIR]

One bubble for the chat that is open, two for another chat while the window is
in front, three small ones while it is in the background. Each is a sine whose
pitch rises exponentially, with an exponential decay. The level matches
message_background.ogg by the highest 400 ms loudness (ITU-R BS.1770), the
measure that fits sounds this short. See
client/sounds/default/telegram_message.SOURCE.md.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf


ROOT = Path(__file__).resolve().parent.parent
PACK = ROOT / "client" / "sounds" / "default"
SR = 44100


def _bubble(f0, f1, sweep, tau, duration, attack=0.003):
    """A sine whose pitch rises exponentially from f0 to f1 over `sweep` seconds."""
    t = np.arange(int(SR * duration)) / SR
    freq = f0 * (f1 / f0) ** np.minimum(t / sweep, 1)
    envelope = np.exp(-np.maximum(t - attack, 0) / tau)
    rise = t < attack
    envelope[rise] = t[rise] / attack
    return envelope * np.sin(2 * np.pi * np.cumsum(freq) / SR)


def _at(total, start, sound):
    out = np.zeros(int(SR * total))
    i = int(SR * start)
    out[i:i + len(sound)] += sound[:len(out) - i]
    return out


def _one():
    return _bubble(350, 1000, 0.05, 0.03, 0.12)


def _two():
    return _at(0.21, 0, _one()) + _at(0.21, 0.075, 0.8 * _bubble(450, 1250, 0.045, 0.028, 0.12))


def _three():
    return (_at(0.22, 0, 0.7 * _bubble(450, 1100, 0.035, 0.022, 0.09))
            + _at(0.22, 0.045, 0.8 * _bubble(550, 1300, 0.035, 0.022, 0.09))
            + _at(0.22, 0.09, _bubble(650, 1500, 0.035, 0.022, 0.09)))


SOUNDS = (
    ("telegram_message_current.ogg", _one),
    ("telegram_message_foreground.ogg", _two),
    ("telegram_message_background.ogg", _three),
)


def _biquad(x, b, a):
    y = np.zeros_like(x)
    x1 = x2 = y1 = y2 = 0.0
    for i, xi in enumerate(x):
        yi = b[0] * xi + b[1] * x1 + b[2] * x2 - a[1] * y1 - a[2] * y2
        x2, x1, y2, y1 = x1, xi, y1, yi
        y[i] = yi
    return y


def _k_weight(x):
    """BS.1770's K-weighting at SR: the formulas libebur128 uses, which give
    the standard's own coefficients at 48 kHz."""
    k = np.tan(np.pi * 1681.974450955533 / SR)
    q = 0.7071752369554196
    vh = 10 ** (3.999843853973347 / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    x = _biquad(x, ((vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0),
                (1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))
    k = np.tan(np.pi * 38.13547087602444 / SR)
    q = 0.5003270373238773
    a0 = 1 + k / q + k * k
    return _biquad(x, (1, -2, 1), (1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))


def momentary_max(stereo):
    """The highest 400 ms loudness in LUFS, windows 10 ms apart."""
    pad = np.zeros((int(SR * 0.4), stereo.shape[1]))
    padded = np.vstack([pad, stereo, pad])
    power = sum(_k_weight(padded[:, ch]) ** 2 for ch in range(stereo.shape[1]))
    window, hop = int(SR * 0.4), int(SR * 0.01)
    csum = np.concatenate([[0], np.cumsum(power)])
    starts = np.arange(0, len(power) - window + 1, hop)
    return -0.691 + 10 * np.log10(((csum[starts + window] - csum[starts]) / window).max())


def _default_ffmpeg():
    bundled = ROOT / "client" / "lib" / "ffmpeg.exe"
    return str(bundled) if bundled.exists() else shutil.which("ffmpeg")


def render(target):
    """Each sound as stereo samples at the `target` loudness, in SOUNDS order."""
    sounds = []
    for name, make in SOUNDS:
        mono = make()
        fade = int(SR * 0.008)
        mono[-fade:] *= np.linspace(1, 0, fade)
        stereo = np.column_stack([mono, mono])
        stereo *= 10 ** ((target - momentary_max(stereo)) / 20)
        peak = 20 * np.log10(np.abs(stereo).max())
        if peak >= -1:
            raise SystemExit(f"{name}: peak {peak:.1f} dBFS, not below -1")
        sounds.append((name, stereo))
    return sounds


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--ffmpeg", default=_default_ffmpeg())
    parser.add_argument("--out", type=Path, default=PACK)
    args = parser.parse_args(argv)
    if not args.ffmpeg:
        parser.error("FFmpeg not found; pass --ffmpeg")
    reference, sr = sf.read(PACK / "message_background.ogg", always_2d=True)
    if sr != SR:
        raise SystemExit(f"message_background.ogg is {sr} Hz, expected {SR}")
    with tempfile.TemporaryDirectory() as tmp:
        for name, stereo in render(momentary_max(reference)):
            wav = Path(tmp) / "sound.wav"
            sf.write(wav, stereo, SR, subtype="PCM_16")
            # Bit-exact, so that the same FFmpeg makes the same bytes.
            subprocess.run([args.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(wav),
                            "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                            "-c:a", "libvorbis", "-q:a", "5", str(args.out / name)], check=True)
            peak = 20 * np.log10(np.abs(stereo).max())
            print(f"{name}: {len(stereo) / SR:.2f} s, peak {peak:.1f} dBFS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
