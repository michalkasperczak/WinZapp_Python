"""winzapp_tools/telegram_message_sounds.py: the level it measures and the sounds it makes."""

from unittest.mock import Mock

import numpy as np

from winzapp_tools import telegram_message_sounds as tms


def test_a_1_khz_tone_at_minus_20_dbfs_measures_minus_20_lufs():
    t = np.arange(tms.SR) / tms.SR
    tone = 0.1 * np.sin(2 * np.pi * 1000 * t)
    assert abs(tms.momentary_max(np.column_stack([tone, tone])) + 20) < 0.05


def test_the_sounds_are_short_stereo_and_as_loud_as_the_target():
    sounds = tms.render(-25.0)
    assert [name for name, _ in sounds] == [name for name, _ in tms.SOUNDS]
    for _name, stereo in sounds:
        assert stereo.shape[1] == 2 and len(stereo) / tms.SR < 0.25
        assert abs(tms.momentary_max(stereo) + 25) < 0.01
        assert np.abs(stereo).max() < 10 ** (-1 / 20)


def test_each_sound_is_encoded_bit_exact_into_the_given_folder(tmp_path, monkeypatch):
    run = Mock()
    monkeypatch.setattr(tms.subprocess, "run", run)
    assert tms.main(["--ffmpeg", "ffmpeg", "--out", str(tmp_path)]) == 0
    commands = [call.args[0] for call in run.call_args_list]
    assert [command[-1] for command in commands] == [str(tmp_path / name) for name, _ in tms.SOUNDS]
    assert all(command.count("+bitexact") == 2 for command in commands)
