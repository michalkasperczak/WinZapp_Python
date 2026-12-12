"""Telegram shows the user online when WhatsApp would: WinZapp in front, the
user not away. Nothing connects and no window opens here."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from main_window.away import AwayMixin
from main_window.window_lifecycle import WindowLifecycleMixin
from telegram import panel_connection
from telegram.panel_connection import OFFLINE_AFTER, TelegramConnectionMixin
from telegram.service import TelegramEvent
from tests.test_telegram_connection import CLOSED, run
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel

READY = "authorizationStateReady"


class Panel(TelegramConnectionMixin):
    _leave_voice_to_telegram = Mock()

    def __init__(self, **window):
        self._service, self.transport, _ = make_service()
        self._service.authorization_state = READY
        self._after_operation = Mock()
        self.main_window = SimpleNamespace(**{
            "settings": {}, "_user_offline": False, "_window_hidden": False, "active": True, "iconized": False,
            "shown": True, "away": False, "IsShown": lambda: self.main_window.shown,
            "IsIconized": lambda: self.main_window.iconized, "IsActive": lambda: self.main_window.active,
            "is_user_away": lambda: self.main_window.away, **window})

    def told(self):
        return [request["value"]["value"] for request in self.transport.sent
                if request["@type"] == "setOption" and request["name"] == "online"]


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    clock = SimpleNamespace(now=100.0)
    monkeypatch.setattr(panel_connection.time, "monotonic", lambda: clock.now)
    return clock


AWAY = [("active", False), ("iconized", True), ("shown", False), ("_window_hidden", True), ("away", True)]


def test_the_option_is_telegram_s_and_is_sent_only_when_it_changes():
    service, transport, _ = make_service()
    service.set_online(False)
    service.set_online(True)
    service.set_online(True)
    (request,) = transport.sent
    request.pop("@extra")
    assert request == {"@type": "setOption", "name": "online",
                       "value": {"@type": "optionValueBoolean", "value": True}}


@pytest.mark.parametrize("name, value", AWAY)
def test_online_in_front_and_offline_a_little_after(clock, name, value):
    panel = Panel()
    panel.sync_online()
    assert panel.told() == [True]
    setattr(panel.main_window, name, value)
    clock.now += OFFLINE_AFTER - 1
    panel.sync_online()
    assert panel.told() == [True]
    clock.now += 1
    panel.sync_online()
    assert panel.told() == [True, False]
    setattr(panel.main_window, name, not value)
    panel.sync_online()
    assert panel.told() == [True, False, True]


def test_alt_tab_there_and_back_says_nothing(clock):
    panel = Panel()
    for _ in range(6):
        panel.main_window.active = not panel.main_window.active
        panel.sync_online()
        clock.now += OFFLINE_AFTER - 1
    assert panel.told() == [True]


@pytest.mark.parametrize("name, value", AWAY)
def test_a_session_that_starts_out_of_sight_stays_offline(name, value):
    panel = Panel(**{name: value})
    panel.sync_online()
    assert panel.told() == []


@pytest.mark.parametrize("state", [None, "authorizationStateWaitCode", "authorizationStateLoggingOut"])
def test_nothing_is_said_without_a_signed_in_session(state):
    panel = Panel()
    panel._service.authorization_state = state
    panel.sync_online()
    panel._service = None if state is None else panel._service
    panel.sync_online()
    assert panel.told() == []


def test_signing_in_in_front_is_online_at_once():
    panel = Mock(_connection_generation=1)
    panel.IsBeingDeleted.return_value = False
    panel.apply_offline_mode = (real := Panel()).apply_offline_mode
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("authorization", READY))
    assert real.told() == [True]


def test_offline_mode_is_offline_at_once_before_the_network_goes():
    panel = Panel()
    panel.sync_online()
    panel.main_window._user_offline = True
    panel.apply_offline_mode()
    panel.sync_online()
    assert [request["@type"] for request in panel.transport.sent] == ["setOption", "setOption", "setNetworkType"]
    assert panel.told() == [True, False]
    panel.main_window._user_offline = False
    panel.apply_offline_mode()
    assert panel.told() == [True, False, True]


def test_closing_is_offline_at_once():
    panel = Panel()
    panel.sync_online()
    panel.main_window._shutting_down = True
    panel.sync_online()
    assert panel.told() == [True, False]


@pytest.mark.parametrize("online", [True, False])
def test_a_session_closed_while_online_says_so_first(online):
    service, transport, _ = run(RuntimeError(), CLOSED)
    service._stop.clear()
    service._closed.set()
    service.set_online(online)
    service.close()
    sent = [request["@type"] for request in transport.sent if request["@type"] in ("setOption", "close")]
    assert sent == (["setOption", "setOption"] if online else []) + ["close"]
    assert service.online is False


def test_it_is_looked_at_with_whatsapp_s_presence_and_every_few_seconds():
    panel = Panel()
    WindowLifecycleMixin._sync_online_presence(SimpleNamespace(telegram_panel=panel))
    assert panel.told() == [True]
    for telegram in ({}, {"telegram_panel": None}, {"telegram_panel": (ticked := Panel())}):
        AwayMixin._on_away_timer(SimpleNamespace(_refresh_away_state=Mock(), **telegram), None)
    assert ticked.told() == [True]
