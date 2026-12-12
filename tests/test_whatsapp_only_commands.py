"""While Telegram or the shared list is on screen, no window-wide key or menu
item acts on the hidden WhatsApp session: one that concerns WhatsApp alone says
where it belongs, Ctrl+Alt+Shift+M reads Telegram's chats, and Alt+T in the
shared list is about its selected row. No windows."""

import itertools
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import wx

from core.combined_chats import CombinedChat
from core.conversation_view import MAIN
from main import MainWindow
from main_window import window_chrome
from main_window.whatsapp_only import outside_whatsapp, refuse_outside_whatsapp, whatsapp_only
from telegram.models import ChatKey
from ui import shortcut_bindings
from ui.conversation_panel.bookmarks import BookmarksMixin

SCREENS = ("whatsapp", "telegram", "shared")


def window(screen, **attributes):
    def panel(name):
        return SimpleNamespace(IsShownOnScreen=lambda: screen == name, mark_all_chats_read=Mock(),
                               run_navigation_shortcut=Mock(return_value=True))

    return SimpleNamespace(telegram_panel=panel("telegram"), combined_chats_panel=panel("shared"), output=Mock(),
                           settings={}, i18n=SimpleNamespace(t=lambda key: key), **attributes)


@pytest.mark.parametrize("screen", SCREENS)
def test_a_whatsapp_command_runs_only_in_the_whatsapp_session(screen):
    win, handler, event = window(screen), Mock(), object()
    whatsapp_only(win, handler)(event)
    if screen == "whatsapp":
        handler.assert_called_once_with(event)
        win.output.assert_not_called()
        assert not outside_whatsapp(win)
    else:
        handler.assert_not_called()
        win.output.assert_called_once_with("whatsapp_only_command", interrupt=True)


def test_without_telegram_everything_is_whatsapp():
    bare = SimpleNamespace(output=Mock())
    assert not refuse_outside_whatsapp(bare)
    bare.output.assert_not_called()


def test_on_a_telegram_screen_only_the_whatsapp_menu_items_refuse(monkeypatch):
    """Every menu-bar item, chosen while Telegram is on screen. No menu is built."""
    ids = itertools.count(1000)
    monkeypatch.setattr(wx, "NewIdRef", lambda: next(ids))
    monkeypatch.setattr(wx, "MenuBar", Mock)
    monkeypatch.setattr(wx, "Menu", Mock)
    monkeypatch.setattr(window_chrome, "profile_is_local", lambda _window: True)
    monkeypatch.setattr(window_chrome.pending_install, "has_pending", lambda _window: False)
    monkeypatch.setattr(window_chrome.pending_install, "install_pending", Mock())
    monkeypatch.setattr(shortcut_bindings, "refresh_menu_shortcuts", lambda _window: None)
    win = Mock(account_id="test", registry=Mock(list=lambda: []), i18n=SimpleNamespace(t=lambda key: key),
               telegram_panel=SimpleNamespace(IsShownOnScreen=lambda: True),
               combined_chats_panel=SimpleNamespace(IsShownOnScreen=lambda: False))
    win._add_whatsapp_accounts_item = lambda menu: MainWindow._add_whatsapp_accounts_item(win, menu)
    MainWindow._build_menubar(win)
    names = {value: name for name, value in vars(win).items() if name.startswith("_ID_")}
    names.update({int(item): f"accounts {next(iter(action))}" for item, action in win._accounts_menu_id_map.items()})
    refused, acted = set(), set()
    for (event, handler), item in win.Bind.call_args_list:
        if event is wx.EVT_MENU:
            win.output.reset_mock()
            handler(None)
            said = win.output.call_args == call("whatsapp_only_command", interrupt=True)
            (refused if said else acted).add(names[item["id"]])
    assert refused == {
        "_ID_DISCONNECT", "_ID_RESYNC_ALL", "_ID_RESYNC_CONVERSATION", "_ID_SYNC_MEDIA", "_ID_RECONNECT_NOW",
        "_ID_FORCE_REINSTALL_WPP"}
    # A new menu item has to be put in one of the two groups.
    assert acted == {
        "_ID_MARK_ALL_READ", "_ID_SETTINGS", "_ID_WA_SETTINGS", "_ID_EXPORT_SETTINGS", "_ID_IMPORT_SETTINGS",
        "_ID_EXIT", "_ID_OFFLINE_MENU", "_ID_SHORTCUTS", "_ID_FORCE_UPDATE", "_ID_FORCE_REINSTALL_ZIP",
        "_ID_INSTALL_PENDING", "_ID_WHATS_NEW", "_ID_WHATS_NEW_SINCE", "_ID_ABOUT", "_ID_HELP_GUIDE",
        "_ID_WHATSAPP", "_ID_TELEGRAM", "_ID_COMBINED_CHATS",
        "accounts open_switch", "accounts open_manager", "accounts close_current"}


def ctrl(key, *, shift=False):
    modifiers = wx.MOD_CONTROL | (wx.MOD_SHIFT if shift else 0)
    return SimpleNamespace(GetKeyCode=lambda: ord(key), GetModifiers=lambda: modifiers, Skip=Mock())


def bookmark_window(screen, *, bookmarks, provider="whatsapp", open_jid=None, recording=False, view="chats",
                    chats=None):
    """A window with a WhatsApp bookmark per digit, and its steps in the order they come."""
    steps = Mock()
    panel = SimpleNamespace(_msg_bookmarks=bookmarks, conversation={"remoteJid": open_jid} if open_jid else None,
                            _on_bookmark_set_or_jump=steps.jump, _on_bookmark_remove=steps.remove,
                            reveal_open_conversation=steps.reveal, show_chat_panel=steps.show,
                            messages_list=SimpleNamespace(SetFocus=steps.focus))
    telegram = SimpleNamespace(IsShownOnScreen=lambda: screen == "telegram", _telegram_bookmark_ready=lambda digit: False,
                               _telegram_bookmark_command=steps.telegram, _command_view=lambda focus: view)
    row = CombinedChat(ChatKey(provider, "test", "a@s.whatsapp.net" if provider == "whatsapp" else 9), "Anna")
    combined = SimpleNamespace(IsShownOnScreen=lambda: screen == "shared", selected=lambda: row, opened_row=row,
                               can_show=lambda: not recording, sources=SimpleNamespace(telegram=telegram))
    win = window(screen, conversations_panel=panel, account_id="test", _bookmark_hotkey_panel=lambda: panel,
                 chats={"a@s.whatsapp.net": {"remoteJid": "a@s.whatsapp.net"}} if chats is None else chats)
    win.telegram_panel, win.combined_chats_panel = telegram, combined
    win._show_whatsapp_for_bookmark = lambda *args: MainWindow._show_whatsapp_for_bookmark(win, *args)
    return win, steps


@pytest.mark.parametrize("open_jid, shown", [
    (None, [call.show(MAIN, focus=False)]),  # The jump opens the bookmark's chat from the chat list.
    ("b@s.whatsapp.net", [call.show(MAIN, focus=False)]),
    ("a@s.whatsapp.net", [call.reveal(), call.focus()]),  # The bookmark is in the open conversation.
])
def test_a_whatsapp_bookmark_from_the_shared_list_is_followed_in_whatsapp_s_view(open_jid, shown):
    win, steps = bookmark_window("shared", bookmarks={3: ("a@s.whatsapp.net", "message")}, open_jid=open_jid)
    event = ctrl("3")
    MainWindow._on_bookmark_hotkey_char(win, event)
    assert steps.mock_calls == [*shown, call.jump(3)]
    assert win.combined_chats_panel.opened_row is None
    event.Skip.assert_not_called()
    win.output.assert_not_called()


def test_a_bookmark_never_opens_a_whatsapp_chat_behind_the_shared_list():
    """While a recording keeps the list in place, nothing is opened behind it."""
    win, steps = bookmark_window("shared", bookmarks={3: ("a@s.whatsapp.net", "message")}, recording=True)
    MainWindow._on_bookmark_hotkey_char(win, ctrl("3"))
    assert steps.mock_calls == []


def test_a_failed_whatsapp_bookmark_jump_leaves_the_user_on_the_shared_list():
    """The bookmark's chat is gone: nothing hid All conversations, so the
    focus is still on its list, and WhatsApp's own jump says so."""
    win, steps = bookmark_window("shared", bookmarks={3: ("a@s.whatsapp.net", "message")}, chats={})
    row, panel = win.combined_chats_panel.opened_row, win.conversations_panel
    panel.main_window = win
    panel._on_bookmark_set_or_jump = lambda digit: BookmarksMixin._on_bookmark_set_or_jump(panel, digit)
    MainWindow._on_bookmark_hotkey_char(win, ctrl("3"))
    assert steps.mock_calls == []
    assert win.combined_chats_panel.opened_row is row
    assert win.output.call_args_list == [call("bookmark_not_found", interrupt=True)]


@pytest.mark.parametrize("screen, provider", [("telegram", "whatsapp"), ("shared", "telegram")])
def test_a_whatsapp_bookmark_is_left_alone_where_the_digit_is_telegram_s(screen, provider):
    win, steps = bookmark_window(screen, bookmarks={3: ("a@s.whatsapp.net", "message")}, provider=provider)
    event = ctrl("3")
    MainWindow._on_bookmark_hotkey_char(win, event)
    assert steps.mock_calls == []
    event.Skip.assert_called_once_with()


def test_in_whatsapp_a_bookmark_jumps_as_before():
    win, steps = bookmark_window("whatsapp", bookmarks={3: ("a@s.whatsapp.net", "message")})
    MainWindow._on_bookmark_hotkey_char(win, ctrl("3"))
    assert steps.mock_calls == [call.jump(3)]
    other = ctrl("4")
    MainWindow._on_bookmark_hotkey_char(win, other)
    other.Skip.assert_called_once_with()


@pytest.mark.parametrize("screen, provider, view, done, said", [
    ("whatsapp", "whatsapp", "chats", call.remove(0), False),
    ("telegram", "whatsapp", "messages", call.telegram(0, remove=True), False),
    ("telegram", "whatsapp", "chats", None, True),  # As Ctrl+Shift+1 to 9 in Telegram's chat list.
    ("shared", "whatsapp", "chats", None, True),  # And in All conversations.
    ("shared", "telegram", "chats", None, True),
])
def test_ctrl_shift_0_removes_or_says_why_it_cannot(monkeypatch, screen, provider, view, done, said):
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    win, steps = bookmark_window(screen, bookmarks={}, provider=provider, view=view)
    MainWindow._on_bookmark_zero_hotkey(win, None)
    assert steps.mock_calls == ([done] if done else [])
    assert win.output.call_args_list == ([call("telegram_command_unavailable_here", interrupt=True)] if said else [])


@pytest.mark.parametrize("screen", SCREENS)
def test_mark_all_read_is_about_the_session_on_screen(screen):
    win = window(screen, chats={"a@s.whatsapp.net": {"unreadCount": 3}}, mark_conversations_as_read=Mock())
    win.settings["user_interface"] = {"confirm_mark_all_read": False}
    MainWindow._on_mark_all_read(win)
    assert win.mark_conversations_as_read.called is (screen == "whatsapp")
    assert win.telegram_panel.mark_all_chats_read.called is (screen == "telegram")
    if screen == "shared":
        win.output.assert_called_once_with("mark_all_read_shared_list", interrupt=True)


WHATSAPP, TELEGRAM, REMOTE = (ChatKey("whatsapp", "test", "a@s.whatsapp.net"), ChatKey("telegram", "test", 9),
                              ChatKey("whatsapp", "other", "b@s.whatsapp.net"))


@pytest.mark.parametrize("key, spoken", [(WHATSAPP, "presence of a"), (TELEGRAM, None),
                                         (REMOTE, "presence_unavailable"), (None, "combined_chats_empty")])
def test_alt_t_in_the_shared_list_is_about_its_selected_row(key, spoken):
    hidden = SimpleNamespace(conversation={"remoteJid": "hidden@s.whatsapp.net"})
    win = window("shared", conversations_panel=hidden, account_id="test")
    win._presence_announcement_for_chat = lambda chat: f"presence of {chat['remoteJid'][0]}"
    telegram = Mock()
    win.combined_chats_panel.selected = lambda: CombinedChat(key, "Anna") if key else None
    win.combined_chats_panel.sources = SimpleNamespace(
        telegram=telegram, telegram_chat=lambda asked: object() if asked == TELEGRAM else None,
        whatsapp_chat=lambda asked: {"remoteJid": asked.chat_id} if asked == WHATSAPP else None)
    MainWindow._on_global_alt_t(win, None)
    if spoken is None:
        telegram._speak_telegram_presence.assert_called_once_with(view="shared_chats")
        win.output.assert_not_called()
    else:
        win.output.assert_called_once_with(spoken)
        telegram._speak_telegram_presence.assert_not_called()


def test_alt_t_on_telegram_is_still_telegrams():
    win = window("telegram", conversations_panel=SimpleNamespace(conversation={"remoteJid": "hidden"}))
    MainWindow._on_global_alt_t(win, None)
    win.telegram_panel.run_navigation_shortcut.assert_called_once_with("main.ID_ALT_T")
    win.output.assert_not_called()
