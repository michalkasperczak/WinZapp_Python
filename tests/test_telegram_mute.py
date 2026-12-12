"""Muting Telegram chats: TDLib's settings, the rows and Alt+Shift+S, as in WhatsApp."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.combined_chat_index import CombinedChatIndex
from core.combined_chats import CombinedChat, ROW_TEXT_UNITS, utf16_units
from main_window.combined_chat_menus import refuse_combined_list_shortcut, run_combined_list_shortcut
from main_window.combined_chats import CombinedChatSources
from telegram.chat_mute import (
    CHANNEL_SCOPE, GROUP_SCOPE, MUTE_FOREVER, PRIVATE_SCOPE, SCOPES, chat_is_muted, chat_mute_settings,
    mute_seconds, notification_scope,
)
from telegram.models import ChatKey, ChatPreview, chat_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_mute import can_mute, mute_status, suffixed_row_label
from tests.test_telegram_panel_commands import Panel
from tests.test_telegram_service import make_service
from ui.combined_chats import CombinedChatsPanel
from ui.conversation_panel.chat_menu import ChatMenuMixin


SOUND = {"use_default_sound": False, "sound_id": "5373001", "use_default_show_preview": False,
         "show_preview": True, "use_default_disable_mention_notifications": False,
         "disable_mention_notifications": True}


def own(mute_for, **fields):
    return {"@type": "chatNotificationSettings", "use_default_mute_for": False, "mute_for": mute_for, **fields}


DEFAULT = {"@type": "chatNotificationSettings", "use_default_mute_for": True, "mute_for": 0}


def add_chat(service, chat_id, kind, settings=DEFAULT, **chat):
    service.process({"@type": "updateNewChat", "chat": {
        "id": chat_id, "title": f"Chat {chat_id}", "type": kind, "notification_settings": settings,
        "positions": [{"list": {"@type": "chatListMain"}, "order": str(chat_id)}],
        "permissions": {"can_send_basic_messages": True}, **chat}})


def private(user_id):
    return {"@type": "chatTypePrivate", "user_id": user_id}


@pytest.fixture
def service():
    service, transport, events = make_service()
    service.process({"@type": "updateUser", "user": {"id": 90, "type": {"@type": "userTypeRegular"}}})
    service.process({"@type": "updateSupergroup", "supergroup": {
        "id": 7, "is_channel": True, "status": {"@type": "chatMemberStatusMember"}}})
    add_chat(service, 9, private(90))
    add_chat(service, -1007, {"@type": "chatTypeSupergroup", "supergroup_id": 7, "is_channel": True})
    service.transport, service.events = transport, events
    return service


def key(chat_id):
    return ChatKey("telegram", "account", chat_id)


def test_tdlib_scopes_and_own_or_default_mute():
    assert notification_scope("chatTypePrivate", False) == PRIVATE_SCOPE
    assert notification_scope("chatTypeBasicGroup", False) == GROUP_SCOPE
    assert notification_scope("chatTypeSupergroup", False) == GROUP_SCOPE
    assert notification_scope("chatTypeSupergroup", True) == CHANNEL_SCOPE
    assert chat_is_muted(own(60), scope_muted=False)
    assert not chat_is_muted(own(0), scope_muted=True)  # An exception to a muted default.
    assert chat_is_muted(DEFAULT, scope_muted=True) and not chat_is_muted(DEFAULT, scope_muted=False)
    assert not chat_is_muted(None, scope_muted=False)
    raw = {"id": 9, "type": private(90), "notification_settings": own(3600)}
    assert chat_from_td(raw, "account").is_muted
    assert not chat_from_td({**raw, "notification_settings": DEFAULT}, "account").is_muted
    assert chat_from_td({**raw, "notification_settings": DEFAULT}, "account", muted_scopes={PRIVATE_SCOPE}).is_muted


def test_a_request_changes_only_the_mute_and_keeps_every_other_setting():
    settings = chat_mute_settings({**DEFAULT, **SOUND}, 28800, scope_muted=False)
    assert settings == {**chat_mute_settings({}, 28800, scope_muted=None), **SOUND}
    assert settings["@type"] == "chatNotificationSettings"
    assert (settings["use_default_mute_for"], settings["mute_for"]) == (False, 28800)
    # td_api.tl 1.8.71 chatNotificationSettings: all 16 fields, so nothing falls to false/0.
    assert len([name for name in settings if not name.startswith("@")]) == 16
    assert settings["use_default_mute_stories"] and settings["use_default_story_sound"]


@pytest.mark.parametrize("scope_muted, use_default", [(False, True), (True, False), (None, False)])
def test_unmuting_returns_to_an_unmuted_default_and_otherwise_unmutes_the_chat_itself(scope_muted, use_default):
    settings = chat_mute_settings(own(MUTE_FOREVER, **SOUND), 0, scope_muted=scope_muted)
    assert (settings["use_default_mute_for"], settings["mute_for"]) == (use_default, 0)
    assert settings["sound_id"] == SOUND["sound_id"]


def test_always_uses_whatsapps_presets_and_is_forever_for_telegram():
    presets = dict(ChatMenuMixin.MUTE_PRESETS)
    assert mute_seconds(presets["mute_always"]) == MUTE_FOREVER == 2**31 - 1
    assert MUTE_FOREVER > 366 * 86400  # td_api.tl: "considered to be muted forever"
    assert mute_seconds(presets["mute_8h"]) == 28800


def test_service_follows_chat_and_scope_updates(service):
    events = service.events
    assert not service.chat(key(9)).is_muted
    events.clear()
    service.process({"@type": "updateChatNotificationSettings", "chat_id": 9, "notification_settings": own(3600)})
    assert service.chat(key(9)).is_muted and events[-1].kind == "chats"
    assert service.muted_chat_ids() == {9}
    # TDLib sends it again with 0 when the time is up.
    service.process({"@type": "updateChatNotificationSettings", "chat_id": 9, "notification_settings": own(0)})
    assert not service.chat(key(9)).is_muted
    events.clear()
    service.process({"@type": "updateScopeNotificationSettings", "scope": {"@type": CHANNEL_SCOPE},
                     "notification_settings": {"mute_for": 600}})
    assert service.chat(key(-1007)).is_muted and not service.chat(key(9)).is_muted
    assert service.muted_chat_ids() == {-1007} and len(events) == 1
    service.process({"@type": "updateScopeNotificationSettings", "scope": {"@type": CHANNEL_SCOPE},
                     "notification_settings": {"mute_for": 500}})
    assert len(events) == 1  # Still muted: the rows do not change.


def test_scope_defaults_are_asked_for_when_telegram_is_ready(service):
    transport = service.transport
    service.process({"@type": "updateAuthorizationState", "authorization_state": {"@type": "authorizationStateReady"}})
    asked = {request["scope"]["@type"]: request["@extra"] for request in transport.sent
             if request["@type"] == "getScopeNotificationSettings"}
    assert set(asked) == set(SCOPES)
    service.process({"@type": "scopeNotificationSettings", "mute_for": 0, "@extra": asked[PRIVATE_SCOPE]})
    service.process({"@type": "error", "code": 500, "@extra": asked[GROUP_SCOPE]})
    service.process({"@type": "scopeNotificationSettings", "mute_for": 9, "@extra": asked[CHANNEL_SCOPE]})
    assert service.chat(key(-1007)).is_muted and not service.chat(key(9)).is_muted
    assert service._known_scopes == {PRIVATE_SCOPE, CHANNEL_SCOPE}


def test_set_chat_mute_sends_the_chats_whole_settings(service):
    transport = service.transport
    service.process({"@type": "updateChatNotificationSettings", "chat_id": 9,
                     "notification_settings": {**DEFAULT, **SOUND}})
    service.set_chat_mute(key(9), 3600)
    request = transport.sent[-1]
    assert request["@type"] == "setChatNotificationSettings" and request["chat_id"] == 9
    assert request["notification_settings"] == chat_mute_settings({**DEFAULT, **SOUND}, 3600, scope_muted=None)
    service.process({"@type": "updateScopeNotificationSettings", "scope": {"@type": PRIVATE_SCOPE},
                     "notification_settings": {"mute_for": 0}})
    service.process({"@type": "updateChatNotificationSettings", "chat_id": 9,
                     "notification_settings": own(3500, **SOUND)})
    service.set_chat_mute(replace(key(9), topic_id=5), 0)  # A topic mutes its whole chat.
    assert transport.sent[-1]["chat_id"] == 9 and "topic_id" not in transport.sent[-1]
    settings = transport.sent[-1]["notification_settings"]
    assert settings["use_default_mute_for"] and settings["mute_for"] == 0 and settings["sound_id"] == "5373001"
    with pytest.raises(ValueError):
        service.set_chat_mute(ChatKey("telegram", "other", 9), 0)


def test_row_ends_with_whatsapps_muted_word_even_after_a_long_post():
    assert suffixed_row_label("Anna Hello 12:00", "muted") == "Anna Hello 12:00 (muted)"
    label = suffixed_row_label("News " + "a" * 900, "muted")
    assert label.endswith(" (muted)") and utf16_units(label) <= ROW_TEXT_UNITS
    panel = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key), _activity_text=lambda chat, **_: "typing",
                            main_window=SimpleNamespace(settings={}), _open_list="chats", _service=None)
    chat = ChatPreview(key(9), "Anna", "Hello", 0, 0, True, "chatTypePrivate")
    assert TelegramChatsMixin._chat_label(panel, chat) == "Anna Hello, typing"
    assert TelegramChatsMixin._chat_label(panel, replace(chat, is_muted=True)) == "Anna Hello, typing (muted)"


def test_shared_list_says_muted_after_pinned():
    row = CombinedChat(key(9), "Anna", "", 23, 2, pin_rank=0, muted=True)
    words = lambda name: "Unread {count}" if name == "telegram_unread_count" else name
    assert row.label(words, "Hi") == "Anna, pinned_suffix, muted, Unread 2, Hi, Telegram"


def test_shared_list_says_muted_for_whatsapp_rows_too():
    from tests.test_combined_chat_refresh import make_directory

    window, directory = make_directory()
    assert not any(row.muted for row in directory.rows())
    window.is_chat_muted = lambda jid: jid == "123@s.whatsapp.net"
    window.telegram_panel._service._chats[1]["notification_settings"] = own(60)
    assert {row.key.provider: row.muted for row in directory.rows()} == {"whatsapp": True, "telegram": True}


def test_other_account_windows_learn_which_shared_rows_are_muted(tmp_path):
    written = []
    writer = CombinedChatIndex(SimpleNamespace(data_dir_for=str), "writer")
    writer._write = lambda path, value: written.append(value)
    rows = [CombinedChat(ChatKey("telegram", "writer", 9), "Muted", muted=True),
            CombinedChat(ChatKey("telegram", "writer", 8), "Loud")]
    writer.publish(rows)
    writer.publish(rows)
    assert len(written) == 1 and written[0]["muted"] == [("telegram", 9)]
    writer.publish([replace(rows[0], muted=False), rows[1]])
    assert len(written) == 2 and written[1]["muted"] == []
    reader = CombinedChatIndex(SimpleNamespace(data_dir_for=str), "reader")
    reader._read = lambda path: {**written[0], "account_id": "writer", "muted": [["telegram", 9], ["bad"], 5]}
    shown = {row.key.chat_id: row.muted for row in reader._read_account_rows(tmp_path, "writer", {"telegram": ""})}
    assert shown == {9: True, 8: False}
    reader._read = lambda path: {**written[0], "account_id": "writer", "muted": None}  # An older window.
    assert not any(row.muted for row in reader._read_account_rows(tmp_path, "writer", {"telegram": ""}))


def test_who_can_be_muted_and_what_is_said():
    chat = ChatPreview(key(9), "Anna", "", 0, 0, True, "chatTypePrivate")
    group = replace(chat, kind="chatTypeSupergroup", member_chat=True)
    assert can_mute(chat) and can_mute(replace(chat, is_bot=True)) and can_mute(group)
    assert not can_mute(replace(chat, is_self=True))  # TDLib: Saved Messages cannot be changed.
    assert not can_mute(replace(group, member_chat=False)) and not can_mute(None)
    assert mute_status(chat, 60) == ("chat_action_muted", "mute_chat_failed")
    assert mute_status(chat, 0) == ("chat_action_unmuted", "unmute_chat_failed")
    channel = replace(group, is_channel=True)
    assert mute_status(channel, 60) == ("channels_muted_done", "channel_mute_failed")
    assert mute_status(channel, 0) == ("channels_unmuted_done", "channel_mute_failed")


KEY_WORDS = {"shortcut_key_alt": "Alt", "shortcut_key_shift": "Shift"}


class MutePanel(Panel):
    def __init__(self):
        super().__init__()
        self.i18n = SimpleNamespace(t=lambda name: KEY_WORDS.get(name, name))
        self._service = SimpleNamespace(authorization_state="authorizationStateReady",
                                        set_chat_mute=Mock(return_value=Future()),
                                        can_view_group_members=lambda key: False)
        self.chats_list = Mock()
        self.messages_list = Mock()
        self._report_chat_change = Mock()
        self.after = []

    def _chat_in_view(self, view):
        return self._current_chat

    def _after_operation(self, future, success, *, fallback):
        self.after.append((success, fallback))


ALT_SHIFT_S = (wx.ACCEL_ALT | wx.ACCEL_SHIFT, ord("S"))


def test_alt_shift_s_menu_and_help_in_the_list_the_open_chat_and_the_shared_list():
    panel = MutePanel()
    assert panel._find_action_for_key("chats", ALT_SHIFT_S, in_chat_list=True) == "chat_mute"
    assert panel._find_action_for_key("messages", ALT_SHIFT_S, in_composer=True) == "chat_mute"
    assert panel._find_action_for_key("messages", ALT_SHIFT_S, in_message_list=True) == "chat_mute"
    assert panel._find_action_for_key("shared_chats", ALT_SHIFT_S, in_chat_list=True) == "chat_mute"
    assert "mute_chat (Alt+Shift+S)" in panel.telegram_help_lines("chats")
    assert "mute_chat (Alt+Shift+S)" in panel.telegram_help_lines("messages")
    current, = (action for action in panel._actions("messages") if action.name == "chat_mute")
    listed, = (action for action in panel._actions("chats") if action.name == "chat_mute")
    assert current.native and current.context and listed.context and not listed.native
    panel._current_chat = replace(panel._current_chat, is_muted=True)
    assert "unmute_chat (Alt+Shift+S)" in panel.telegram_help_lines("chats")
    panel._current_chat = replace(panel._current_chat, is_self=True)
    assert panel._find_action_for_key("chats", ALT_SHIFT_S, in_chat_list=True) is None
    assert not any("Alt+Shift+S" in line for line in panel.telegram_help_lines("chats"))
    panel._current_chat = replace(panel._current_chat, is_self=False)
    panel._chat_update_pending.add(panel._current_chat.key)
    assert panel._find_action_for_key("chats", ALT_SHIFT_S, in_chat_list=True) is None


def test_the_open_chat_keeps_alt_shift_s_where_it_cannot_mute(monkeypatch):
    from telegram import panel_commands

    panel = MutePanel()
    panel.messages_pane = Mock()
    panel._current_chat = replace(panel._current_chat, is_self=True)
    panel._toggle_telegram_mute = Mock()
    table = Mock()
    monkeypatch.setattr(panel_commands, "make_shortcut_table", table)
    panel._bind_message_accelerators()
    entries = table.call_args.args[2]
    assert (*ALT_SHIFT_S, panel.ID_ALT_SHIFT_S) in entries
    handlers = {kwargs["id"]: handler for (_, handler), kwargs in panel.messages_pane.Bind.call_args_list}
    # The pane's own table takes the key, so it cannot open a menu of the window.
    handlers[int(panel.ID_ALT_SHIFT_S)](None)
    panel._toggle_telegram_mute.assert_not_called()
    panel._current_chat = replace(panel._current_chat, is_self=False)
    handlers[int(panel.ID_ALT_SHIFT_S)](None)
    panel._toggle_telegram_mute.assert_called_once_with("current")


class FakeMenu:
    pick = None
    shown = []

    def __init__(self, title=""):
        self.title, self.items, self.callbacks = title, [], {}
        FakeMenu.shown.append(self)

    def Append(self, _id, label):
        self.items.append(label)
        return label

    def Bind(self, _event, callback, item):
        self.callbacks[item] = callback

    def Destroy(self):
        pass

    def popup(self):
        if FakeMenu.pick is not None:
            self.callbacks[FakeMenu.pick](None)


@pytest.fixture
def menu(monkeypatch):
    monkeypatch.setattr(wx, "Menu", FakeMenu)
    FakeMenu.pick, FakeMenu.shown = None, []
    return FakeMenu


@pytest.mark.parametrize("pick, seconds", [("mute_8h", 28800), ("mute_always", MUTE_FOREVER), (None, None)])
def test_muting_asks_how_long_with_whatsapps_menu(menu, pick, seconds):
    panel = MutePanel()
    panel.chats_list.PopupMenu = lambda shown: shown.popup()
    menu.pick = pick
    panel._toggle_telegram_mute("chats")
    shown, = menu.shown
    assert shown.title == "mute_chat_menu_title"
    assert shown.items == [label for label, _ in ChatMenuMixin.MUTE_PRESETS]
    if seconds is None:
        panel._service.set_chat_mute.assert_not_called()
        return
    panel._service.set_chat_mute.assert_called_once_with(panel._current_chat.key, seconds)
    assert panel._current_chat.key in panel._chat_update_pending
    success, fallback = panel.after[0]
    success(None)
    panel._report_chat_change.assert_called_once_with("chats", panel, "chat_action_muted")
    assert not panel._chat_update_pending


def test_unmuting_is_one_step_and_a_failure_says_so(menu):
    panel = MutePanel()
    panel._current_chat = replace(panel._current_chat, is_muted=True, is_channel=True, kind="chatTypeSupergroup",
                                  member_chat=True)
    panel._toggle_telegram_mute("current")
    assert menu.shown == []
    panel._service.set_chat_mute.assert_called_once_with(panel._current_chat.key, 0)
    _, fallback = panel.after[0]
    fallback()
    panel._report_chat_change.assert_called_once_with("current", panel, "channel_mute_failed")
    assert not panel._chat_update_pending


def test_shared_list_offers_mute_and_anchors_the_menu_there(menu):
    panel = MutePanel()
    shared = Mock()
    panel.main_window = SimpleNamespace(settings={}, combined_chats_panel=SimpleNamespace(list=shared))
    assert "chat_mute" in [action.name for action in panel._chat_actions("shared_chats")]
    panel._toggle_telegram_mute("shared_chats")
    shared.PopupMenu.assert_called_once()
    panel.chats_list.PopupMenu.assert_not_called()


def test_a_channel_row_takes_the_channel_word_and_saved_messages_are_never_muted(service):
    panel = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key), _activity_text=lambda chat, **_: "",
                            main_window=SimpleNamespace(settings={}), _open_list="chats", _service=None)
    chat = ChatPreview(key(-1007), "News", "", 0, 0, True, "chatTypeSupergroup", is_channel=True, is_muted=True)
    # WhatsApp's channel list says "channels_muted", which agrees with "channel" in it, ar and ro.
    assert TelegramChatsMixin._chat_label(panel, chat) == "News, telegram_channel_label (channels_muted)"
    service.own_user_id = 90
    service.process({"@type": "updateScopeNotificationSettings", "scope": {"@type": PRIVATE_SCOPE},
                     "notification_settings": {"mute_for": 600}})
    service.process({"@type": "updateChatNotificationSettings", "chat_id": 9, "notification_settings": own(600)})
    assert service.chat(key(9)).is_self and not service.chat(key(9)).is_muted
    assert 9 not in service.muted_chat_ids()


def key_event(code, modifiers):
    return SimpleNamespace(GetKeyCode=lambda: code, GetModifiers=lambda: modifiers, Skip=Mock())


def alt_shift_s():
    return key_event(ord("S"), wx.MOD_ALT | wx.MOD_SHIFT)


@pytest.mark.parametrize("change", ["saved_messages", "left_group", "pending"])
def test_alt_shift_s_on_a_list_never_opens_a_menu_of_the_window(monkeypatch, change):
    # In cs, es, pt and ro Alt+S opens the window's first menu.
    panel = MutePanel()
    panel.composer = Mock()
    panel._command_view = lambda focus: "chats"
    panel._start_typing = Mock(return_value=False)
    panel._run_action = Mock()
    panel._call_actions = lambda: ()
    panel.main_window = SimpleNamespace(settings={}, i18n=panel.i18n, output=Mock())
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: panel.chats_list))
    chat = panel._current_chat
    if change == "saved_messages":
        panel._current_chat = replace(chat, is_self=True)
    elif change == "left_group":
        panel._current_chat = replace(chat, kind="chatTypeSupergroup", member_chat=False)
    else:
        panel._chat_update_pending.add(chat.key)
    assert panel._find_action_for_key("chats", ALT_SHIFT_S, in_chat_list=True) is None
    event = alt_shift_s()
    panel._telegram_key(event)
    event.Skip.assert_not_called()
    panel._run_action.assert_not_called()
    panel.main_window.output.assert_called_once_with("telegram_command_unavailable_here", interrupt=True)
    other = key_event(wx.WXK_F12, wx.MOD_ALT | wx.MOD_SHIFT)
    assert panel._find_action_for_key("chats", (wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_F12), in_chat_list=True) is None
    panel._telegram_key(other)
    other.Skip.assert_called_once_with()


def whatsapp_shared_list(muted):
    row = CombinedChat(ChatKey("whatsapp", "test", "example@s.whatsapp.net"), "Anna")
    chat = {"remoteJid": row.key.chat_id}
    whatsapp = SimpleNamespace(_popup_mute_menu=Mock(), _can_paste_chat_text=lambda chat: False,
                               _chat_pin_action=lambda jid: ("pin_chat", Mock()))
    window = SimpleNamespace(conversations_panel=whatsapp, account_id="test", registry=object(), settings={},
                             i18n=SimpleNamespace(t=lambda name: KEY_WORDS.get(name, name)),
                             get_chat=lambda jid: chat, is_chat_archived=lambda jid: False,
                             is_chat_locked=lambda jid: False, is_chat_muted=lambda jid: muted,
                             output=Mock(), _wa_connected=True)
    shared = SimpleNamespace(HasFocus=lambda: True)
    panel = SimpleNamespace(window=window, i18n=window.i18n, sources=CombinedChatSources(window), list=shared,
                            selected=lambda: row)
    return panel, whatsapp


@pytest.mark.parametrize("muted, label", [(False, "mute_chat (Alt+Shift+S)"), (True, "unmute_chat (Alt+Shift+S)")])
def test_shared_list_alt_shift_s_on_a_whatsapp_row_is_whatsapps_own(muted, label):
    panel, whatsapp = whatsapp_shared_list(muted)
    assert label in CombinedChatsPanel.chat_action_help_lines(panel)
    assert run_combined_list_shortcut(panel, alt_shift_s())
    # WhatsApp asks how long, or unmutes at once, as in its own list.
    whatsapp._popup_mute_menu.assert_called_once_with(panel.selected().key.chat_id, panel.list)
    panel.window._wa_connected = False
    assert run_combined_list_shortcut(panel, alt_shift_s())
    panel.window.output.assert_called_once_with("combined_chats_unavailable")
    assert whatsapp._popup_mute_menu.call_count == 1
    assert not any("Alt+Shift+S" in line for line in CombinedChatsPanel.chat_action_help_lines(panel))


def test_shared_list_leaves_alt_shift_s_on_a_telegram_row_that_cannot_be_muted():
    telegram = MutePanel()
    telegram._current_chat = replace(telegram._current_chat, is_self=True)
    telegram._run_action = Mock()
    row = CombinedChat(telegram._current_chat.key, "Saved Messages")
    chats = {row.key: telegram._current_chat}
    window = SimpleNamespace(settings={}, i18n=telegram.i18n, output=Mock())
    panel = SimpleNamespace(window=window, i18n=window.i18n, list=SimpleNamespace(HasFocus=lambda: True),
                            sources=SimpleNamespace(telegram=telegram, telegram_chat=chats.get),
                            selected=lambda: row)
    assert not run_combined_list_shortcut(panel, alt_shift_s())
    telegram._run_action.assert_not_called()
    window.output.assert_not_called()
    assert refuse_combined_list_shortcut(panel, alt_shift_s())
    window.output.assert_called_once_with("telegram_command_unavailable_here", interrupt=True)
    window.output.reset_mock()
    telegram._current_chat = chats[row.key] = replace(telegram._current_chat, is_self=False)
    assert run_combined_list_shortcut(panel, alt_shift_s())
    telegram._run_action.assert_called_once_with("shared_chats", "chat_mute")
    chats.clear()  # Not loaded in this window.
    assert run_combined_list_shortcut(panel, alt_shift_s())
    window.output.assert_called_once_with("combined_chats_unavailable")
    assert not run_combined_list_shortcut(panel, key_event(ord("S"), wx.MOD_ALT))


@pytest.mark.parametrize("change", ["logged_out", "other_account", "pending", "left_group", "moved"])
def test_nothing_is_muted_when_the_chat_changed_while_the_menu_was_open(menu, change):
    panel = MutePanel()
    service = panel._service
    chat = panel._current_chat = replace(panel._current_chat, kind="chatTypeSupergroup", member_chat=True)

    def popup(shown):
        if change == "logged_out":
            panel._service = None
        elif change == "other_account":
            panel._service = SimpleNamespace(authorization_state="authorizationStateReady", set_chat_mute=Mock())
        elif change == "pending":
            panel._chat_update_pending.add(chat.key)
        elif change == "left_group":
            panel._current_chat = replace(chat, member_chat=False)
        else:
            panel._current_chat = replace(chat, key=key(11))
        shown.popup()

    panel.chats_list.PopupMenu = popup
    menu.pick = "mute_8h"
    panel._toggle_telegram_mute("chats")
    assert len(menu.shown) == 1
    service.set_chat_mute.assert_not_called()
    assert panel.after == []
