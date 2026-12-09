"""The active Telegram view owns its navigation and audible message alerts."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from main_window.content_panels import hide_side_panels, show_side_panel
from main_window.shortcuts import ShortcutsMixin
from telegram.service import TelegramEvent
from tests.test_navigation_communities import _Nav
from tests.test_telegram_panel_commands import Panel
from tests.test_telegram_service import make_service
from ui.dialogs.shortcuts_tab import shortcuts_help_text
from ui.navigation import NavigationPanel
from ui.telegram_panel import TelegramPanel


def panel_for(window, **kwargs):
    panel = Panel()
    panel.main_window = window
    panel.i18n = window.i18n
    panel.visible = False
    panel.IsShownOnScreen = lambda: panel.visible
    panel.Hide = lambda: setattr(panel, "visible", False)
    panel.Show = lambda: setattr(panel, "visible", True)
    for name, value in kwargs.items():
        setattr(panel, name, value)
    return panel


def test_native_navigation_and_help_show_only_telegram_destinations(monkeypatch):
    nav = _Nav(lock_visible=True)
    window = nav.main_window
    window.navigation_panel = nav
    window.settings["keyboard_shortcuts"] = {"main.ID_ALT_4": [2, ord("J")]}
    telegram = panel_for(window, _focus_archive=Mock(), telegram_help_lines=lambda: [])
    window.telegram_panel = telegram
    window.combined_chats_panel = SimpleNamespace(IsShownOnScreen=lambda: False, Hide=Mock(),
                                                 owns_open_conversation=lambda: True)
    window.conversations_panel = SimpleNamespace(conversation=None, Hide=Mock())
    window.content_panel = SimpleNamespace(Layout=Mock())
    nav.rebuild_items()
    assert "channels" in nav._nav_keys

    show_side_panel(window, "telegram_panel")
    assert nav._nav_keys == ["telegram:chats", "telegram:archive", "telegram:calls", "telegram:channels",
                             "telegram:saved_messages"]
    archive = window.i18n.t("archived_chats") + " (Ctrl+J)"
    assert nav.nav_list.rows[1] == archive
    assert archive in shortcuts_help_text(window, window.i18n).splitlines()
    assert window.i18n.t("telegram_saved_messages") in nav.nav_list.rows[4]

    nav.on_nav_item_selected(SimpleNamespace(GetIndex=lambda: 1))
    telegram._focus_archive.assert_called_once_with()
    assert telegram.run_navigation_shortcut("main.ID_ALT_4")
    assert telegram._focus_archive.call_count == 2

    help_box = Mock()
    monkeypatch.setattr(wx, "MessageBox", help_box)
    event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_F1, GetModifiers=lambda: wx.MOD_CONTROL)
    NavigationPanel._on_nav_key_down(nav, event)
    assert help_box.call_args.args[0].splitlines() == nav.nav_list.rows

    nav.nav_list.Focus(2)
    nav.rebuild_items()
    assert nav.nav_list.GetFocusedItem() == 2
    telegram._service.authorization_state = "authorizationStateWaitCode"
    nav.rebuild_items()
    assert nav._nav_keys == ["telegram:chats"]
    assert nav.nav_list.GetFocusedItem() == 0
    telegram._focus_archive.reset_mock()
    telegram.run_navigation_row("archive")
    telegram._focus_archive.assert_not_called()

    hide_side_panels(window)
    assert "channels" in nav._nav_keys and "locked" in nav._nav_keys


def test_shared_navigation_offers_explicit_services_and_opens_telegram():
    nav = _Nav()
    window = nav.main_window
    window.navigation_panel = nav
    window.conversations_panel = SimpleNamespace(conversation=None, Hide=Mock())
    window.content_panel = SimpleNamespace(Layout=Mock())
    telegram = panel_for(window, on_show=Mock())
    window.telegram_panel = telegram
    shared = SimpleNamespace(visible=True, on_hide=Mock())
    shared.IsShownOnScreen = lambda: shared.visible
    shared.Hide = lambda: setattr(shared, "visible", False)
    window.combined_chats_panel = shared
    nav.rebuild_items()
    assert nav._nav_keys == ["combined_chats", "telegram", "whatsapp", "settings"]

    nav.on_nav_item_selected(SimpleNamespace(GetIndex=lambda: 1))

    telegram.on_show.assert_called_once_with()
    assert not shared.visible
    assert "telegram:archive" in nav._nav_keys


def test_alt1_stays_in_telegram_even_for_a_chat_opened_from_the_shared_list():
    window = _Nav().main_window
    window._show_whatsapp_chats = Mock()
    telegram = panel_for(window, _focus_chats=Mock())
    telegram.Show()
    window.telegram_panel = telegram
    window.combined_chats_panel = SimpleNamespace(
        IsShownOnScreen=lambda: False, owns_open_conversation=lambda: True, can_show=Mock())

    ShortcutsMixin.on_alt_1(window, None)

    telegram._focus_chats.assert_called_once_with()
    window.combined_chats_panel.can_show.assert_not_called()
    window._show_whatsapp_chats.assert_not_called()


@pytest.mark.parametrize(("update_kind", "notification_kind", "sound_id", "silent", "plays"), [
    ("updateNotificationGroup", "notificationTypeNewMessage", "-1", False, True),
    ("updateNotificationGroup", "notificationTypeNewPushMessage", "252", False, True),
    ("updateNotificationGroup", "notificationTypeNewMessage", "0", False, False),
    ("updateNotificationGroup", "notificationTypeNewMessage", "-1", True, False),
    ("updateNotificationGroup", "notificationTypeNewCall", "-1", False, False),
    ("updateActiveNotifications", "notificationTypeNewMessage", "-1", False, False),
])
def test_tdlib_message_notification_plays_one_sound_even_when_telegram_is_hidden(
        monkeypatch, update_kind, notification_kind, sound_id, silent, plays):
    service, transport, events = make_service()
    service.process({"@type": "updateAuthorizationState", "authorization_state": {
        "@type": "authorizationStateReady"}})
    option = next(request for request in transport.sent if request.get("name") == "notification_group_count_max")
    assert option["value"]["value"] > 0
    events.clear()

    notification = {"is_silent": silent, "type": {"@type": notification_kind}}
    service.process({"@type": update_kind, "chat_id": 5, "notification_sound_id": sound_id,
                     "added_notifications": [notification, notification]})

    monkeypatch.setattr("telegram.message_sound.is_quiet_hours_active", lambda: False)
    sound = Mock()
    window = SimpleNamespace(settings={}, IsShown=lambda: True, IsIconized=lambda: False, IsActive=lambda: False,
                             telegram_message_background_sound=sound)
    panel = SimpleNamespace(IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: False,
                            _connection_generation=1, main_window=window)
    assert events == ([TelegramEvent("message_notification", {"chat_id": 5, "topic_id": None})] if plays else [])
    for event in events:
        TelegramPanel._on_event_ui(panel, 1, event)
    assert sound.play.call_count == int(plays)


def test_a_message_notification_names_the_forum_topic_of_the_latest_message():
    service, _transport, events = make_service()
    service.process({"@type": "updateAuthorizationState", "authorization_state": {
        "@type": "authorizationStateReady"}})
    events.clear()

    def notification(topic):
        message = {"topic_id": {"@type": "messageTopicForum", "forum_topic_id": topic}}
        return {"is_silent": False, "type": {"@type": "notificationTypeNewMessage", "message": message}}
    service.process({"@type": "updateNotificationGroup", "chat_id": 5, "notification_sound_id": "-1",
                     "added_notifications": [notification(3), notification(4)]})
    assert events == [TelegramEvent("message_notification", {"chat_id": 5, "topic_id": 4})]


def test_startup_reconnects_only_when_there_is_a_saved_telegram_session(tmp_path, monkeypatch):
    monkeypatch.setattr("ui.telegram_panel.data_path", lambda: tmp_path)
    panel = SimpleNamespace(_service=None, IsBeingDeleted=lambda: False, _connect=Mock())
    TelegramPanel.start_background_session(panel)
    panel._connect.assert_not_called()

    session_dir = tmp_path / "telegram"
    session_dir.mkdir()
    (session_dir / "database-key.dpapi").touch()
    TelegramPanel.start_background_session(panel)
    panel._connect.assert_called_once_with()
    panel._service = object()
    TelegramPanel.start_background_session(panel)
    panel._connect.assert_called_once_with()
