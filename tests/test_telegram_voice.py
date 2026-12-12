import tempfile

import pytest

from telegram import voice


def pcm_file(data):
    file = tempfile.TemporaryFile(buffering=0)
    file.write(data)
    return file


def test_empty_capture_does_not_create_a_voice_draft(tmp_path):
    with pcm_file(b"") as pcm, pytest.raises(ValueError):
        voice.encode_note(pcm, 16000, 1, tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.skipif(not voice.encoder_path().is_file(), reason="Portable FFmpeg is unavailable")
def test_encodes_pcm_to_real_ogg_opus(tmp_path):
    with pcm_file(b"\0\0" * 8000) as pcm:
        path, duration = voice.encode_note(pcm, 16000, 1, tmp_path)
    assert path.is_file() and duration == 1
    contents = path.read_bytes()
    assert contents.startswith(b"OggS") and b"OpusHead" in contents[:128]
