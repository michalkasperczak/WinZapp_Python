"""Which playback controls appear after the message list while media plays.

Playing a voice note or video shows a speed button and a duration bar after
the message list, and Tab stops on each. Settings > Audio > Audio playback has
a box for each to leave it out (off by default: both show, as they always
did). Hidden, the speed and seeking shortcuts keep working: they act on the
stream, not on the controls.
"""

SECTION = "audio_playback"
HIDE_PROGRESS_BAR = "hide_progress_bar"
HIDE_SPEED_BUTTON = "hide_speed_button"
AUDIO_SPEED_STEPS = (1.0, 1.5, 2.0)


def configured_speed_index(settings, default_index=0):
    section = settings.get(SECTION)
    if not isinstance(section, dict):
        return default_index
    value = section.get("audio_default_speed", AUDIO_SPEED_STEPS[default_index])
    try:
        return AUDIO_SPEED_STEPS.index(float(value))
    except (ValueError, TypeError):
        return 0


def seek_stream(stream, *, offset=0, edge=None):
    """Seek a BASS playback stream. Its exact end may reject a seek."""
    if stream is None:
        return False
    try:
        length = stream.get_length()
        if length <= 0:
            return False
        if edge is None:
            step = stream.seconds_to_bytes(abs(offset))
            position = stream.get_position() + (-step if offset < 0 else step)
        else:
            position = length - 1 if edge == "end" else 0
        stream.set_position(max(0, min(length - 1, position)))
        return True
    except Exception:
        return False


def voice_sequence_enabled(settings) -> bool:
    return bool(settings.get("user_interface", {}).get("auto_play_voice_in_sequence", True))


def voice_sequence_follows_focus(settings) -> bool:
    return bool(settings.get("user_interface", {}).get("auto_focus_next_audio", True))


def shown(settings) -> tuple[bool, bool]:
    """(speed button shown, duration bar shown). Only an explicit True hides."""
    section = settings.get(SECTION) if isinstance(settings, dict) else None
    section = section if isinstance(section, dict) else {}
    return (section.get(HIDE_SPEED_BUTTON) is not True,
            section.get(HIDE_PROGRESS_BAR) is not True)
