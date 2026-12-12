"""Telegram's unread messages in the window title and on the tray icon."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.tray_manager import TrayIcon
from core.unread_badge import DISCOUNT_ARCHIVED_KEY, DISCOUNT_MUTED_KEY
from main_window.window_chrome import WindowChromeMixin
from telegram import unread_badge
from telegram.service import TelegramEvent
from telegram.unread_badge import TelegramUnreadBadgeMixin, telegram_unread
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel


def position(order, *, archived=False):
    return {"list": {"@type": "chatListArchive" if archived else "chatListMain"}, "order": order}


def signed_in():
    service, _, _ = make_service()
    service.process({"@type": "updateAuthorizationState", "authorization_state": {
        "@type": "authorizationStateReady"}})
    service.process({"@type": "updateUser", "user": {
        "id": 7, "first_name": "Anna", "type": {"@type": "userTypeRegular"}}})
    service.process({"@type": "updateSupergroup", "supergroup": {
        "id": 30, "is_channel": True, "status": {"@type": "chatMemberStatusMember"}}})
    group = {"@type": "chatTypeBasicGroup", "basic_group_id": 20}
    for chat in (
        {"id": 7, "type": {"@type": "chatTypePrivate", "user_id": 7}, "unread_count": 2, "positions": [position(5)]},
        {"id": -20, "title": "Family", "type": group, "unread_count": 5, "positions": [position(9)]},
        {"id": -21, "title": "Old", "type": group, "unread_count": 3, "positions": [position(8, archived=True)]},
        {"id": -22, "title": "Muted", "type": group, "unread_count": 4, "positions": [position(3)],
         "notification_settings": {"use_default_mute_for": False, "mute_for": 60}},
        {"id": -1003, "title": "News", "type": {"@type": "chatTypeSupergroup", "supergroup_id": 30,
                                                "is_channel": True}, "unread_count": 900, "positions": [position(2)]},
        {"id": -23, "title": "Read", "type": group, "unread_count": 0, "positions": [position(1)]},
        {"id": -24, "title": "Left", "type": group, "unread_count": 6, "positions": []},
        {"id": -25, "title": "", "type": group, "unread_count": 1, "positions": [position(1)]},
    ):
        service.process({"@type": "updateNewChat", "chat": chat})
    return service


class Window(SimpleNamespace):
    """What the tray icon and the title ask of the main window."""

    def __init__(self, service, **general):
        super().__init__(
            settings={"general": general, "user_interface": {"show_channels_in_chat_list": False}}, telegram_panel=SimpleNamespace(_service=service), chats={},
            i18n=SimpleNamespace(t=lambda key: key), _sync_completed=False, _initial_sync_running=True,
            _deleted_chats=set(), offline_mode=False, _tray_status="", titles=[], GetTitle=lambda: "")

    def _format_title(self, unread):
        return str(unread)

    def SetTitle(self, title):
        self.titles.append(title)


def title(window):
    WindowChromeMixin._update_title(window)
    return window.titles[-1]


def test_the_chats_that_count_come_latest_first_without_channels():
    assert telegram_unread(Window(signed_in())) == [("Family", 5), ("Anna", 2), ("telegram_unnamed_chat", 1)]


@pytest.mark.parametrize("general, names", [
    ({DISCOUNT_ARCHIVED_KEY: False}, ["Family", "Old", "Anna", "telegram_unnamed_chat"]),
    ({DISCOUNT_MUTED_KEY: False}, ["Family", "Anna", "Muted", "telegram_unnamed_chat"]),
])
def test_archived_and_muted_chats_follow_the_settings_of_whatsapp_s(general, names):
    assert [name for name, _ in telegram_unread(Window(signed_in(), **general))] == names


def test_channels_count_once_settings_put_them_in_the_chat_list():
    window = Window(signed_in())
    window.settings["user_interface"] = {"show_channels_in_chat_list": True}
    assert [name for name, _ in telegram_unread(window)] == ["Family", "Anna", "News", "telegram_unnamed_chat"]


def test_the_tray_names_telegram_s_chats_also_while_whatsapp_synchronizes():
    total, names = TrayIcon._get_unread_info(SimpleNamespace(main_window=Window(signed_in())))
    assert total == 8 and names[:2] == ["Family (Telegram)", "Anna (Telegram)"]


def test_the_title_counts_telegram_s_chats_as_it_does_whatsapp_s():
    assert title(Window(signed_in())) == "3"


def test_both_messengers_are_counted_together():
    window = Window(signed_in())
    window._initial_sync_running, window._sync_completed = False, True
    window.chats = {"a@s.whatsapp.net": {"unreadCount": 1, "messages": {"messages": {"records": [{}]}}}}
    window.is_chat_archived = window.is_chat_muted = window.is_chat_locked = lambda jid: False
    window._resolve_contact_name = lambda chat: "Ana"
    assert title(window) == "4"
    total, names = TrayIcon._get_unread_info(SimpleNamespace(main_window=window))
    assert total == 9 and names[0] == "Ana"


@pytest.mark.parametrize("ended", [
    lambda window: setattr(window.telegram_panel, "_service", None),
    lambda window: window.telegram_panel._service.process({
        "@type": "updateAuthorizationState", "authorization_state": {"@type": "authorizationStateWaitPhoneNumber"}}),
    lambda window: setattr(window, "telegram_panel", None),
])
def test_a_session_that_ended_counts_nothing(ended):
    window = Window(signed_in())
    ended(window)
    assert title(window) == "0"
    assert TrayIcon._get_unread_info(SimpleNamespace(main_window=window)) == (0, [])


class Panel(TelegramUnreadBadgeMixin):
    def __init__(self, service):
        self._service = service
        self.main_window = SimpleNamespace(settings={}, telegram_panel=self, _update_title=Mock(),
                                           i18n=SimpleNamespace(t=lambda key: key))

    def IsBeingDeleted(self):
        return False


def test_the_title_is_redrawn_once_a_burst_and_only_when_the_count_changed(monkeypatch):
    calls = []
    monkeypatch.setattr(unread_badge.wx, "CallLater", lambda _ms, call: calls.append(call) or Mock())
    panel = Panel(signed_in())
    for _ in range(5):
        panel._schedule_unread_badge()
    assert len(calls) == 1
    calls.pop()()
    panel.main_window._update_title.assert_called_once_with()
    panel._schedule_unread_badge()
    calls.pop()()
    panel.main_window._update_title.assert_called_once_with()
    panel._service.process({"@type": "updateChatReadInbox", "chat_id": 7, "unread_count": 0})
    panel._refresh_unread_badge()
    assert panel.main_window._update_title.call_count == 2
    panel._service = None
    panel.main_window._shutting_down = True
    panel._refresh_unread_badge()  # The tray icon may be gone by now.
    assert panel.main_window._update_title.call_count == 2


def test_the_tray_icon_changes_soon_but_not_often(monkeypatch):
    waits, now = [], [100.0]
    monkeypatch.setattr(unread_badge.wx, "CallLater", lambda ms, _call: waits.append(ms) or Mock())
    monkeypatch.setattr(unread_badge.time, "monotonic", lambda: now[0])
    panel = Panel(signed_in())
    for moment in (100.0, 101.0, 103.0, 110.0):
        now[0] = moment
        panel._schedule_unread_badge()
        if moment < 103.0:
            panel._service.process({"@type": "updateChatReadInbox", "chat_id": 7, "unread_count": int(moment)})
        panel._refresh_unread_badge()  # At 103 and 110 the count is the same.
    assert waits == [1000, 5000, 4000, 1000]


@pytest.mark.parametrize("kind", ["chats", "authorization"])
def test_the_panel_asks_for_a_new_count(kind):
    panel = Mock()
    panel.IsBeingDeleted.return_value = False
    panel._connection_generation = 1
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent(kind, None))
    panel._schedule_unread_badge.assert_called_once_with()


@pytest.mark.parametrize("end", [
    lambda panel: TelegramPanel._release_ui_resources(panel),
    lambda panel: TelegramPanel._authorization_state(panel, "authorizationStateClosed"),
])
def test_the_count_goes_with_the_session_at_once(end):
    panel = Mock()
    panel.IsBeingDeleted.return_value = False
    panel._connection_generation = 1
    end(panel)
    panel._refresh_unread_badge.assert_called_once_with()
