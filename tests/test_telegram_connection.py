"""Losing the connection to Telegram and getting it back, being signed out
elsewhere, and a receiver that stops, announced whichever messenger is on
screen; a short gap says nothing. Nothing connects here."""

import json
import threading
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.accessible_speech import AccessibleSpeechOutput
from main_window.window_chrome import WindowChromeMixin
from telegram import panel_connection
from telegram.models import ChatKey
from telegram.panel_connection import LOST_CHECKS, TelegramConnectionMixin
from telegram.panel_voice import TelegramVoiceMixin
from telegram.service import RECEIVE_ATTEMPTS, TelegramEvent, TelegramService
from telegram.toasts import ToastTarget
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel

READY, UPDATING, CONNECTING = "connectionStateReady", "connectionStateUpdating", "connectionStateConnecting"


class Panel(TelegramConnectionMixin, TelegramVoiceMixin):
    """The real statuses and sign-in states over a panel that is off screen."""

    _set_status = TelegramPanel._set_status
    _connection_problem = TelegramPanel._connection_problem
    _authorization_state = TelegramPanel._authorization_state
    _on_event_ui = TelegramPanel._on_event_ui
    close = TelegramPanel.close

    def __init__(self, *, on_screen=False, active=True, **window):
        self.main_window = SimpleNamespace(**{
            "output": Mock(), "offline_mode_sound": Mock(), "background_mode": False, "_update_title": Mock(),
            "_announce_sync_events_enabled": lambda: True, "settings": {}, "navigation_panel": Mock(),
            "IsShown": lambda: True, "IsIconized": lambda: False, "IsActive": lambda: active,
            "error_sound": Mock(), "telegram_toasts": Mock(), **window})
        self.i18n = SimpleNamespace(t=lambda key: key)
        self._service = Mock(authorization_state="authorizationStateReady")
        self._connection_generation = 1
        self._history_generation = 1
        self._current_chat = None
        self._voice_state = "idle"
        self._voice_send_id = None
        self.messages_pane = Mock()
        self.status = Mock()
        self.connect_button = Mock()
        self.on_screen = on_screen
        for name in ("_connect", "_show_pane", "_clear_auth_controls", "_release_ui_resources", "_drop_selections",
                     "_cancel_history_refresh", "apply_offline_mode", "_refresh_unread_badge", "_schedule_unread_badge",
                     "_refresh_chats", "_finish_viewing", "_cancel_bulk_transcription_now"):
            setattr(self, name, Mock())

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return self.on_screen

    def _chat_in_view(self, _view):
        return None


@pytest.fixture(autouse=True)
def timers(monkeypatch):
    """The armed timers; calling one is its time having come."""
    armed = []

    class Timer:
        def __init__(self, _ms, call, *args):
            self.call = lambda: (armed.remove(self), call(*args))
            armed.append(self)

        def Stop(self):
            armed.remove(self)

    monkeypatch.setattr(panel_connection.wx, "CallLater", Timer)
    monkeypatch.setattr("ui.telegram_panel.wx.IsMainThread", lambda: True)
    return armed


def wait(timers, count=LOST_CHECKS):
    for _ in range(count):
        timers[0].call()


def said(panel):
    return [call.args[0] for call in panel.main_window.output.call_args_list]


def connection(panel, *states):
    for state in states:
        TelegramPanel._on_event_ui(panel, panel._connection_generation, TelegramEvent("connection", state))


@pytest.mark.parametrize("on_screen", [False, True])
def test_a_lost_connection_and_its_return_are_said_once_on_any_screen(timers, on_screen):
    panel = Panel(on_screen=on_screen)
    connection(panel, READY, CONNECTING)
    wait(timers)
    assert said(panel) == ["telegram_connection_lost"]
    panel.main_window.offline_mode_sound.play.assert_called_once_with()
    connection(panel, CONNECTING, UPDATING, CONNECTING, UPDATING)
    assert not timers
    connection(panel, READY, READY)
    assert said(panel) == ["telegram_connection_lost", "telegram_connection_restored"]


@pytest.mark.parametrize("back", [READY, UPDATING])
def test_a_short_gap_says_nothing(timers, back):
    panel = Panel()
    for _ in range(3):
        connection(panel, CONNECTING)
        wait(timers, LOST_CHECKS - 1)
        connection(panel, back)
        assert not timers
    connection(panel, READY)
    assert said(panel) == []


@pytest.mark.parametrize("window, service", [
    ({"_user_offline": True}, {}),  # The user's own doing.
    ({}, {"authorization_state": "authorizationStateWaitPhoneNumber"}),  # Not signed in.
    ({}, None),
])
def test_no_connection_is_not_always_news(timers, window, service):
    panel = Panel(**window)
    panel._service = None if service is None else Mock(**{"authorization_state": "authorizationStateReady", **service})
    connection(panel, CONNECTING)
    wait(timers, 1)
    assert not timers and said(panel) == []


@pytest.mark.parametrize("window, words", [
    ({"_announce_sync_events_enabled": lambda: False}, ["telegram_connection_restored"]),
    ({"background_mode": True}, []),
])
def test_the_connection_is_announced_by_whatsapp_s_settings(timers, window, words):
    panel = Panel(**window)
    connection(panel, CONNECTING)
    wait(timers)
    connection(panel, READY)
    assert said(panel) == words
    panel.main_window.offline_mode_sound.play.assert_not_called()


@pytest.mark.parametrize("on_screen", [False, True])
@pytest.mark.parametrize("states, words", [
    (["authorizationStateLoggingOut", "authorizationStateClosing", "authorizationStateClosed"], "telegram_signed_out"),
    (["authorizationStateClosed"], "telegram_disconnected"),
])
def test_being_signed_out_elsewhere_is_said_once_on_any_screen(timers, on_screen, states, words):
    panel = Panel(on_screen=on_screen)
    connection(panel, CONNECTING)
    for state in states:
        TelegramPanel._on_event_ui(panel, 1, TelegramEvent("authorization", state))
    assert said(panel) == [words]
    assert panel._service is None and not timers


def test_a_failed_session_is_said_and_started_again_only_once(timers):
    panel = Panel()
    service = panel._service
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("error", "tdlib_connection_failed"))
    assert panel._service is None and panel._connection_generation == 2
    service.close.assert_called_once_with()
    panel._release_ui_resources.assert_called_once_with(False)
    assert said(panel) == ["telegram_connection_error"]
    wait(timers, 1)
    panel._connect.assert_called_once_with()
    # Its return is said too, though Telegram is not on screen.
    panel._service = Mock(authorization_state="authorizationStateReady")
    panel._authorization_state("authorizationStateReady")
    connection(panel, READY)
    assert said(panel) == ["telegram_connection_error", "telegram_connected"]
    TelegramPanel._on_event_ui(panel, 2, TelegramEvent("error", "tdlib_connection_failed"))
    assert not timers


@pytest.mark.parametrize("state", ["opening", "recording", "paused", "processing", "ready"])
def test_a_voice_message_not_sent_yet_goes_on_into_the_next_session(timers, state):
    panel = Panel()
    service, panel._voice_state = panel._service, state
    panel._schedule_history_refresh = Mock()
    panel._session_failed()
    service.close.assert_not_called()
    panel._show_pane.assert_not_called()
    assert said(panel) == ["telegram_connection_error"]
    wait(timers, 1)
    service.close.assert_called_once_with()
    panel._release_ui_resources.assert_called_once_with(True)
    panel._connect.assert_called_once_with()
    panel._service = Mock(authorization_state="authorizationStateReady")
    panel._authorization_state("authorizationStateReady")
    panel._show_pane.assert_not_called()
    panel._schedule_history_refresh.assert_called_once_with()
    assert said(panel) == ["telegram_connection_error", "telegram_connected"] and panel._voice_state == state


@pytest.mark.parametrize("shown", [True, False])
def test_connecting_leaves_the_chat_of_a_voice_message_on_screen(monkeypatch, shown):
    monkeypatch.setattr("ui.telegram_panel.TelegramSession", Mock(side_effect=RuntimeError))  # Goes no further.
    panel = Panel()
    panel._voice_state = "ready"
    panel.messages_pane.IsShown.return_value = shown
    TelegramPanel._connect(panel)
    assert [call.args for call in panel._show_pane.call_args_list] == [("auth",)] * (1 if shown else 2)


@pytest.mark.parametrize("keep", [True, False])
def test_only_a_session_that_is_not_started_again_drops_the_voice_message(keep):
    panel = Mock()
    panel.IsBeingDeleted.return_value = False
    TelegramPanel._release_ui_resources(panel, keep)
    assert panel._discard_voice.called != keep


ENDS = [
    (["authorizationStateLoggingOut", "authorizationStateClosed"], "telegram_signed_out"),
    (["error"], "telegram_connection_error"),
]


def end(panel, states):
    for state in states:
        TelegramPanel._on_event_ui(panel, 1, TelegramEvent(*(
            ("error", "tdlib_connection_failed") if state == "error" else ("authorization", state))))


@pytest.mark.parametrize("states, words", ENDS)
@pytest.mark.parametrize("away", [{"active": False}, {"_window_hidden": True}, {"IsIconized": lambda: True},
                                  {"_window_hidden": True, "background_mode": True}])
def test_in_the_background_the_end_of_a_session_is_a_sound_and_a_toast(timers, monkeypatch, states, words, away):
    """The real speech output says nothing while WinZapp is not in front."""
    monkeypatch.setattr("telegram.toasts.sys.platform", "win32")
    voice = Mock()
    speech = AccessibleSpeechOutput(voice, lambda: {}, foreground_getter=lambda: False)
    panel = Panel(**{"output": speech.output, **away})
    end(panel, states)
    voice.get_first_available_output.assert_not_called()
    panel.main_window.error_sound.play.assert_called_once_with()
    panel.main_window.telegram_toasts.send.assert_called_once_with("Telegram", words, ToastTarget(), sound_event="")


@pytest.mark.parametrize("general, shown", [
    ({"notification_content": "name"}, True),  # It names nobody.
    ({"notification_content": "sound"}, False), ({"notifications_enabled": False}, False),
    ({"show_tray_icon": False}, False),
])
def test_the_toast_of_an_ended_session_follows_the_settings_and_else_speech_is_left(general, shown):
    panel = Panel(active=False, settings={"general": general})
    end(panel, ENDS[0][0])
    assert panel.main_window.telegram_toasts.send.called == shown
    assert said(panel) == ([] if shown else ["telegram_signed_out"])
    panel.main_window.error_sound.play.assert_called_once_with()


@pytest.mark.parametrize("states, words", ENDS)
def test_in_front_the_end_of_a_session_is_only_spoken(timers, states, words):
    panel = Panel(on_screen=True)
    end(panel, states)
    assert said(panel) == [words]
    panel.main_window.telegram_toasts.send.assert_not_called()
    panel.main_window.error_sound.play.assert_not_called()


def test_the_toast_of_an_ended_session_goes_once_there_is_one_again():
    panel = Panel()
    panel._authorization_state("authorizationStateReady")
    panel.main_window.telegram_toasts.clear_all.assert_called_once_with()


@pytest.mark.parametrize("meanwhile", [
    lambda panel: setattr(panel, "_service", Mock()),  # The user pressed Connect.
    lambda panel: setattr(panel, "_connection_generation", 9),
    lambda panel: setattr(panel.main_window, "_shutting_down", True),
])
def test_a_session_started_or_put_away_meanwhile_is_left_alone(timers, meanwhile):
    panel = Panel()
    panel._session_failed()
    meanwhile(panel)
    wait(timers, 1)
    panel._connect.assert_not_called()


# ── Offline mode ──────────────────────────────────────────────────────────

class OfflinePanel(TelegramConnectionMixin, TelegramVoiceMixin):
    _voice_state = "idle"

    def __init__(self, offline=False):
        self._service, self.transport, _ = make_service()
        self._service.authorization_state = "authorizationStateReady"
        self.main_window = SimpleNamespace(_user_offline=offline, output=Mock(), settings={}, IsShown=lambda: False)
        self.i18n = SimpleNamespace(t=lambda key: key)

    def _after_operation(self, future, success=None, *, failed, fallback):
        assert failed is None
        self.refused = fallback

    def told(self):
        return [request["type"]["@type"] for request in self.transport.sent if request["@type"] == "setNetworkType"]


def test_offline_mode_takes_telegram_offline_and_back():
    panel = OfflinePanel()
    panel.apply_offline_mode()
    assert panel.told() == []
    for offline in (True, True, False):
        panel.main_window._user_offline = offline
        panel.apply_offline_mode()
    assert panel.told() == ["networkTypeNone", "networkTypeOther"]
    panel._service = None
    panel.apply_offline_mode()


def test_offline_mode_waits_until_the_user_has_signed_in():
    panel = OfflinePanel(offline=True)
    panel._service.authorization_state = "authorizationStateWaitCode"
    panel.apply_offline_mode()
    assert panel.told() == []
    panel._service.authorization_state = "authorizationStateReady"
    panel.apply_offline_mode()
    panel._service.authorization_state = "authorizationStateLoggingOut"
    panel.main_window._user_offline = False
    panel.apply_offline_mode()
    assert panel.told() == ["networkTypeNone", "networkTypeOther"]


class Voice(OfflinePanel):
    """A voice message being sent in the chat on screen."""

    def __init__(self, clip, offline=False):
        super().__init__(offline)
        clip.write_bytes(b"OggS")
        self._current_chat = SimpleNamespace(key=ChatKey("telegram", "account", 7))
        self._voice_state, self._voice_token, self._voice_send_id = "sending", 1, 88
        self._voice_clip, self._voice_events, self._voices_left = (clip, 3), {}, {}
        self._reply_to = self._voice_reply_target = 55
        self.reply_status, self.status = Mock(), []

    def IsBeingDeleted(self):
        return False

    def _set_voice_state(self, state, status=None, *, focus=None, announce=True):
        self._voice_state = state
        self.status.append((status, announce))


def test_a_voice_message_caught_by_offline_mode_lets_its_chat_go(tmp_path):
    clip = tmp_path / "voice.ogg"
    panel = Voice(clip)
    panel.main_window._user_offline = True
    panel.apply_offline_mode()
    assert not panel._voice_pending() and panel._reply_to is None and panel.status == [("status_pending", False)]
    assert clip.is_file()  # Telegram has yet to send it.
    panel._delete_sent_voice(8, 88)  # Another chat's message.
    assert clip.is_file()
    panel._delete_sent_voice(7, 88)
    assert not clip.exists()


@pytest.mark.parametrize("offline, state", [(True, "idle"), (False, "sending")])
def test_a_voice_message_offline_mode_came_before(tmp_path, offline, state):
    panel = Voice(tmp_path / "voice.ogg", offline)
    panel._voice_send_id = None
    panel._leave_voice_to_telegram()
    assert panel._voice_state == "sending"  # Telegram has not taken it over yet.
    taken = Future()
    taken.set_result({"id": 88, "sending_state": {"@type": "messageSendingStatePending"}})
    panel._voice_request_done(1, taken)
    assert panel._voice_state == state


def test_a_voice_message_being_sent_as_the_session_fails_is_left_to_the_next(timers, tmp_path):
    panel = Panel()
    voice = Voice(tmp_path / "voice.ogg")
    for name in ("_current_chat", "_voice_state", "_voice_send_id", "_voice_clip", "_voice_events", "_voices_left",
                 "_reply_to", "_voice_reply_target", "reply_status"):
        setattr(panel, name, getattr(voice, name))
    panel._set_voice_state = lambda state, *_, **__: setattr(panel, "_voice_state", state)
    panel._session_failed()
    assert panel._service is None and not panel._voice_pending()
    assert (tmp_path / "voice.ogg").is_file()


@pytest.mark.parametrize("kind, calls", [("sent", 1), ("send_failed", 0)])
def test_only_a_sent_voice_message_is_deleted(kind, calls):
    panel = Mock(_connection_generation=1, _current_chat=None)
    panel.IsBeingDeleted.return_value = False
    panel.main_window.IsActive.return_value = True
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent(kind, {"chat_id": 7, "old_message_id": 88}))
    assert panel._delete_sent_voice.call_count == calls


def test_a_telegram_that_will_not_go_offline_says_what_offline_mode_covers():
    panel = OfflinePanel(offline=True)
    panel.apply_offline_mode()
    panel.refused()
    panel.main_window.output.assert_called_once_with("telegram_offline_failed")
    panel.apply_offline_mode()  # The next sign-in state tries again.
    assert panel.told() == ["networkTypeNone"] * 2


def test_a_session_started_in_offline_mode_goes_offline_as_soon_as_it_can():
    panel = Panel()
    panel.apply_offline_mode = Mock()
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("authorization", "authorizationStateReady"))
    panel.apply_offline_mode.assert_called_once_with()


@pytest.mark.parametrize("user, whatsapp", [(True, False), (False, True), (False, False)])
def test_the_window_tells_telegram_of_the_mode_the_user_chose(monkeypatch, user, whatsapp):
    monkeypatch.setattr("main_window.window_chrome.wx.IsMainThread", lambda: True)
    telegram = OfflinePanel(offline=user)
    window = SimpleNamespace(_user_offline=user, _auto_offline=whatsapp, offline_mode=False, _update_title=Mock(),
                             telegram_panel=telegram)
    WindowChromeMixin._apply_offline_state(window)
    assert telegram.told() == (["networkTypeNone"] if user else [])
    del window.telegram_panel
    WindowChromeMixin._apply_offline_state(window)


def test_a_voice_message_waits_for_offline_mode_to_end_instead_of_holding_the_chat():
    panel = SimpleNamespace(main_window=SimpleNamespace(_user_offline=True), _voice_clip=("clip", 3), _service=Mock(),
                            _set_voice_state=Mock())
    TelegramVoiceMixin._send_voice(panel)
    panel._service.send_voice_note.assert_not_called()
    panel._set_voice_state.assert_called_once_with("ready", "telegram_voice_offline", focus="send_voice")
    assert panel._voice_clip == ("clip", 3)


# ── The receiver ──────────────────────────────────────────────────────────

class Transport:
    """Answers given in turn; an exception is raised."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.sent = []

    def send(self, request):
        self.sent.append(request)

    def receive(self, _timeout):
        answer = self.answers.pop(0) if self.answers else threading.Event().wait(0.01) or None
        if isinstance(answer, Exception):
            raise answer
        return answer


def run(*answers):
    transport = Transport(*answers)
    events = []
    service = TelegramService(transport, "account", {}, events.append)
    service._stop.wait = lambda _seconds: None
    service.start()
    service._thread.join(5)
    assert not service._thread.is_alive()
    assert not transport.answers  # It ended on its last answer, not on an error of its own.
    return service, transport, events


CLOSED = {"@type": "updateAuthorizationState", "authorization_state": {"@type": "authorizationStateClosed"}}


def test_one_bad_answer_or_update_does_not_end_the_session():
    broken = {"@type": "updateNewChat", "chat": []}
    _, _, events = run(json.JSONDecodeError("bad", "", 0), broken, *[OSError()] * (RECEIVE_ATTEMPTS - 1), CLOSED)
    assert events == [TelegramEvent("authorization", "authorizationStateClosed")]


def test_a_receiver_that_keeps_failing_is_reported_and_its_database_let_go():
    service, transport, events = run(*[OSError()] * RECEIVE_ATTEMPTS)
    assert events == [TelegramEvent("error", "tdlib_connection_failed")]
    assert transport.sent[-1] == {"@type": "close"}
    waited = Mock()
    service._closed.wait = waited
    service.close()  # At once: nothing would come to say it closed.
    waited.assert_not_called()


def test_the_service_tells_how_the_connection_is():
    service, _, events = make_service()
    service.process({"@type": "updateConnectionState", "state": {"@type": CONNECTING}})
    assert events == [TelegramEvent("connection", CONNECTING)]
