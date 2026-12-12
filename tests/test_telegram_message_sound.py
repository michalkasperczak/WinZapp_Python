import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import sound_system
from core.foreground_sound import SCOPE_ACTIVE, SCOPE_OTHER
from telegram.message_sound import play_foreground_sound

SCOPES = ("current", "foreground", "background")


def make_window(**settings):
    return SimpleNamespace(settings=settings, **{f"telegram_message_{scope}_sound": Mock() for scope in SCOPES})


def played(window):
    return [scope for scope in SCOPES if getattr(window, f"telegram_message_{scope}_sound").play.called]


@pytest.mark.parametrize("choice, scope, sound", [
    ("other", SCOPE_ACTIVE, "current"), ("active", SCOPE_OTHER, "foreground"),
    ("active", SCOPE_ACTIVE, "background"), ("other", SCOPE_OTHER, "background"),
])
def test_the_foreground_sound_choice_applies_to_telegram_too(choice, scope, sound):
    window = make_window(foreground_sounds={choice: "notification"})
    play_foreground_sound(window, scope)
    assert played(window) == [sound]


def test_telegram_has_its_own_sound_events():
    sounds = os.path.join(os.path.dirname(sound_system.__file__), os.pardir, "sounds")
    default = sound_system.discover_sound_packs(sounds)["default"]
    events = dict(sound_system.SOUND_EVENTS)
    for scope in SCOPES:
        key = f"telegram_message_{scope}"
        assert events[key] == f"{key}.ogg"
        assert sound_system.resolve_sound_event_path(default, default, key).endswith(f"{key}.ogg")


def _pack(folder, *events):
    folder.mkdir()
    for event in events:
        (folder / f"{event}.ogg").write_bytes(b"")
    return {"dir": str(folder), "events": {event: f"{event}.ogg" for event in events}}


def test_a_pack_without_telegram_s_sounds_gets_the_default_pack_s(tmp_path):
    default = _pack(tmp_path / "default", "message_current", "telegram_message_current")
    other = _pack(tmp_path / "other", "message_current")
    path = sound_system.resolve_sound_event_path(other, default, "telegram_message_current")
    assert path == str(tmp_path / "default" / "telegram_message_current.ogg")


def test_with_whatsapp_s_sounds_only_telegram_plays_the_pack_s_whatsapp_message_sounds(tmp_path):
    default = _pack(tmp_path / "default", "message_foreground")
    other = _pack(tmp_path / "other", "message_foreground")
    for active, folder in ((default, "default"), (other, "other")):
        path = sound_system.resolve_sound_event_path(active, default, "telegram_message_foreground")
        assert path == str(tmp_path / folder / "message_foreground.ogg")


def test_the_user_s_own_whatsapp_message_sound_stays_whatsapp_s(tmp_path):
    own = tmp_path / "mine.ogg"
    own.write_bytes(b"")
    events = {"message_background": {"path": str(own)}}
    assert sound_system.sound_event_override_path(events, "telegram_message_background") == ""
    events["telegram_message_background"] = {"path": str(own)}
    assert sound_system.sound_event_override_path(events, "telegram_message_background") == str(own)
