import os
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import sound_system
from telegram import message_sound
from telegram.models import ChatKey, ChatPreview

SCOPES = ("current", "foreground", "background")


def make_window(active=True, hidden=False, iconized=False, **settings):
    return SimpleNamespace(settings=settings, _window_hidden=hidden, IsShown=lambda: True,
                           IsIconized=lambda: iconized, IsActive=lambda: active,
                           **{f"telegram_message_{scope}_sound": Mock() for scope in SCOPES})


def make_panel(window, shown=True, chat=None):
    chat = chat or ChatPreview(ChatKey("telegram", "account", 7), "Bot", "", 0, 0, True, "chatTypePrivate")
    return SimpleNamespace(main_window=window, _current_chat=chat,
                           messages_pane=SimpleNamespace(IsShownOnScreen=lambda: shown))


def played(window):
    return [scope for scope in SCOPES if getattr(window, f"telegram_message_{scope}_sound").play.called]


def arrive(panel, chat_id=7, topic_id=None):
    message_sound.play_message_sound(panel, {"chat_id": chat_id, "topic_id": topic_id})


@pytest.fixture(autouse=True)
def no_quiet_hours(monkeypatch):
    monkeypatch.setattr(message_sound, "is_quiet_hours_active", lambda: False)


@pytest.mark.parametrize("window, chat_id, shown, sound", [
    (dict(), 7, True, "current"),  # The open chat, a bot's reply for one.
    (dict(), 8, True, "foreground"),
    (dict(), 7, False, "foreground"),  # Open, but behind another view.
    (dict(active=False), 7, True, "background"),
    (dict(hidden=True), 7, True, "background"),  # In the tray.
    (dict(iconized=True), 7, True, "background"),
])
def test_a_telegram_message_sounds_like_where_it_arrived(window, chat_id, shown, sound):
    window = make_window(**window)
    arrive(make_panel(window, shown), chat_id)
    assert played(window) == [sound]


@pytest.mark.parametrize("open_topic, topic_id, sound", [
    (4, 4, "current"),
    (4, 5, "foreground"),  # Another topic of the same forum.
    (1, None, "current"),  # General carries no topic of its own.
])
def test_in_a_forum_only_the_open_topic_is_the_current_chat(open_topic, topic_id, sound):
    window = make_window()
    chat = ChatPreview(ChatKey("telegram", "account", 7, open_topic), "Forum", "", 0, 0, True,
                       "chatTypeSupergroup", is_forum=True)
    arrive(make_panel(window, chat=chat), topic_id=topic_id)
    assert played(window) == [sound]


@pytest.mark.parametrize("choice, chat_id", [("active", 7), ("other", 8)])
def test_the_foreground_sound_choice_applies_to_telegram_too(choice, chat_id):
    window = make_window(foreground_sounds={choice: "notification"})
    arrive(make_panel(window), chat_id)
    assert played(window) == ["background"]


def test_quiet_hours_silence_only_the_background(monkeypatch):
    monkeypatch.setattr(message_sound, "is_quiet_hours_active", lambda: True)
    window = make_window(active=False)
    arrive(make_panel(window))
    assert played(window) == []
    # In front of the user there is no toast for Windows to silence, as for WhatsApp.
    window = make_window()
    arrive(make_panel(window))
    assert played(window) == ["current"]


def test_a_burst_sounds_for_its_first_messages_only(monkeypatch):
    monkeypatch.setattr(message_sound, "notification_allowed", lambda window: False)
    window = make_window()
    arrive(make_panel(window))
    assert played(window) == []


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
