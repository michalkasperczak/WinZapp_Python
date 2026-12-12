from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.combined_chat_index import CombinedChatIndex
from core.combined_chats import CombinedChat, matching_chats, order_chats, prefix_target
from main import MainWindow
from main_window.combined_chats import CombinedChatSources, return_to_combined_chats
from main_window.combined_chat_menus import (
    PIN_CHAT_SHORTCUT, chat_command_label, run_combined_list_shortcut, telegram_menu_actions,
)
from main_window.content_panels import ACCOUNT_NAVIGATION_SHORTCUTS, COMBINED_CHATS_COMMAND
from telegram.models import ChatKey
from telegram.panel_action_catalog import Action
from telegram.panel_operations import TelegramOperationsMixin
from ui.dialogs.shortcuts_tab import shortcuts_help_text, visible_shortcuts
from ui.combined_chats import CombinedChatsPanel
from ui.conversation_panel.chat_menu import ChatMenuMixin
from ui.navigation import NavigationPanel
from ui.shortcut_bindings import navigation_shortcut_label
from ui.telegram_panel import TelegramPanel


def conversation(provider, account, identifier, label, name="Łukasz"):
    return CombinedChat(ChatKey(provider, account, identifier), name, label, 23, 2)


def test_same_contact_is_separate_and_searchable_by_name_service_and_account():
    private = conversation("whatsapp", "private", "example@s.whatsapp.net", "Prywatne")
    second = conversation("whatsapp", "second", "example@s.whatsapp.net", "Example Account")
    telegram = conversation("telegram", "private", 42, "TG")
    chats = [second, private, telegram]
    assert len({chat.key for chat in matching_chats(chats, "lukasz")}) == 3
    assert matching_chats(chats, "Example Account Łukasz") == [second]
    assert matching_chats(chats, "Telegram Ł") == [telegram]
    assert prefix_target(chats, "l", 2) == 2
    assert prefix_target(chats, "Lu", 3) == 0
    labels = {"telegram_unread_count": "Nieprzeczytane: {count}"}
    assert telegram.label(labels.__getitem__) == "Łukasz, Nieprzeczytane: 2, TG, Telegram"


@pytest.mark.parametrize("provider, chat_id, service", [
    ("whatsapp", "example@s.whatsapp.net", "WhatsApp"), ("telegram", 42, "Telegram")])
@pytest.mark.parametrize("account, ending", [("", ""), ("Prywatne", "Prywatne, ")])
def test_a_row_ends_with_the_service_even_after_a_long_message(provider, chat_id, service, account, ending):
    row = replace(conversation(provider, "private", chat_id, account), unread=0)
    assert row.label(str, "Do jutra 20:51") == f"Łukasz, Do jutra 20:51, {ending}{service}"
    for preview in ("a" * 511, "😀" * 511, "a" + "😀" * 511):
        label = row.label(str, preview)
        assert label.startswith(f"Łukasz, {preview[:200]}") and label.endswith(f", {ending}{service}")
        # One unit may stay free where the next emoji did not fit.
        assert len(label.encode("utf-16-le")) // 2 in (510, 511)


@pytest.mark.parametrize("account, expected", [("", "Łukasz, Telegram"), ("TG", "Łukasz, TG, Telegram")])
def test_an_open_telegram_chat_names_the_account_only_when_there_is_one(account, expected):
    row = conversation("telegram", "private", 42, account)
    heading = Mock(GetLabelText=lambda: "")
    window = SimpleNamespace(combined_chats_panel=SimpleNamespace(opened_row=row, owns_open_conversation=lambda: True))
    panel = SimpleNamespace(
        main_window=window, i18n=SimpleNamespace(t=str), chat_heading=heading,
        _current_chat=SimpleNamespace(title="Łukasz", topic_name="", is_group=False),
        composer_label=Mock(), composer_accessible=Mock(), composer=Mock(),
        messages_accessible=Mock(), messages_list=Mock())
    TelegramPanel._refresh_chat_heading(panel)
    heading.SetLabelText.assert_called_once_with(expected)
    panel.messages_list.SetName.assert_called_once_with(f"messages, {expected}")


def test_long_account_name_keeps_the_chat_title_and_service_in_the_native_row():
    account = "😀" * 800 + "Szukane konto"
    row = replace(conversation("telegram", "private", 42, account), unread=0)
    label = row.label(str, "Podgląd")
    assert label.startswith("Łukasz, 😀") and label.endswith(", Telegram")
    assert len(label.encode("utf-16-le")) // 2 <= 511
    assert matching_chats([row], "Szukane Telegram") == [row]


def test_pins_precede_recent_ordinary_chats_and_keep_each_accounts_order():
    wa_first = replace(conversation("whatsapp", "private", "one@s.whatsapp.net", "Prywatne"), pin_rank=0)
    wa_second = replace(conversation("whatsapp", "private", "two@s.whatsapp.net", "Prywatne"),
                        pin_rank=1, timestamp=150)
    tg_first = replace(conversation("telegram", "private", 7, "TG"), pin_rank=0, timestamp=64)
    recent = replace(conversation("telegram", "private", 8, "TG"), timestamp=200)
    assert order_chats([recent, wa_second, tg_first, wa_first]) == [tg_first, wa_first, wa_second, recent]
    assert tg_first.label(lambda key: "Unread {count}" if key == "telegram_unread_count" else key, "Preview") == (
        "Łukasz, pinned_suffix, Unread 2, Preview, TG, Telegram")


def test_menu_keyboard_and_help_share_the_same_command_and_shortcut():
    words = {"shortcut_key_control": "Ctrl", "shortcut_key_alt": "Alt"}
    window = SimpleNamespace(account_id="test", registry=object(), settings={},
                             i18n=SimpleNamespace(t=lambda key: words.get(key, key)),
                             combined_chats_panel=object(), opened=0)

    def execute(event):
        window.opened += 1

    window._on_menu_combined_chats = execute
    window._account_hotkey_slots = {}
    menu = SimpleNamespace(AppendSeparator=lambda: None, Append=lambda _, label: label)
    assert COMBINED_CHATS_COMMAND.add_accounts_item(window, menu, 10) == "combined_chats\tCtrl+Alt+0"
    assert COMBINED_CHATS_COMMAND.help_label(window) == "combined_chats (Ctrl+Alt+0)"
    assert "combined_chats: Ctrl+Alt+0" in shortcuts_help_text(window, window.i18n)
    assert "combined_chats_help" in shortcuts_help_text(window, window.i18n)
    skipped = []
    hotkey = SimpleNamespace(GetModifiers=lambda: wx.MOD_ALT | wx.MOD_CONTROL,
                            GetKeyCode=lambda: ord("0"), Skip=lambda: skipped.append(True))
    MainWindow._on_account_hotkey_char(window, hotkey)
    assert window.opened == 1 and not skipped
    hotkey.GetModifiers = lambda: wx.MOD_CONTROL
    MainWindow._on_account_hotkey_char(window, hotkey)
    assert window.opened == 1 and skipped
    window.combined_chats_panel = None
    assert not any(shortcut.id == "main.combined_chats" for shortcut in visible_shortcuts(window))


def test_index_is_encrypted_and_dispatches_one_time_to_owning_account(tmp_path):
    pytest.importorskip("win32crypt")
    for folder in ("current", "other"):
        (tmp_path / folder).mkdir()
    registry = SimpleNamespace(data_dir_for=lambda name: str(tmp_path / name))
    source = CombinedChatIndex(registry, "current")
    other = CombinedChatIndex(registry, "other")
    wa = conversation("whatsapp", "other", "example@s.whatsapp.net", "Other", "Hidden from disk plaintext")
    tg = conversation("telegram", "other", 7, "TG Other")
    other.publish([wa, replace(tg, pin_rank=0)])
    assert b"Hidden from disk plaintext" not in (tmp_path / "other/combined-chats.dpapi").read_bytes()
    accounts = [{"id": "current"}, {"id": "other"}]
    displayed = list(source.read_rows(accounts, lambda account, provider: account["id"]))
    assert {row.key for row in displayed} == {wa.key, tg.key}
    assert all(row.cached for row in displayed)
    assert {row.key: row.pin_rank for row in displayed} == {wa.key: None, tg.key: 0}
    other.publish([wa, tg])
    assert all(row.pin_rank is None for row in source.read_rows(accounts, lambda account, provider: account["id"]))
    source.request_open(tg.key, menu=True)
    assert source.take_request() is None
    assert other.take_request() == (tg.key, True)
    assert other.take_request() is None
    other.invalidate()
    assert list(source.read_rows(accounts, lambda account, provider: account["id"])) == []


def test_legacy_index_is_readable_without_pin_ranks(tmp_path):
    index = CombinedChatIndex(SimpleNamespace(data_dir_for=str), "reader")
    index._read = lambda path: {"account_id": "old", "entries": [["telegram", 9, "Legacy", 1, 0]]}
    rows = list(index._read_account_rows(tmp_path, "old", {"telegram": "TG"}))
    assert len(rows) == 1 and rows[0].pin_rank is None and rows[0].cached


def test_open_and_return_follow_actual_conversation_and_locked_row_is_refused(monkeypatch):
    row = conversation("whatsapp", "private", "example@s.whatsapp.net", "Prywatne")
    notes = []
    chat = {"remoteJid": row.key.chat_id}
    panel = SimpleNamespace(show_chat_panel=lambda *args, **kwargs: notes.append("show"),
                            navigate_to_conversation=lambda value, **kw: notes.append(value),
                            IsShownOnScreen=lambda: True, conversation=chat,
                            conversation_panel=SimpleNamespace(IsShown=lambda: True))
    window = SimpleNamespace(conversations_panel=panel, account_id="private", registry=object(),
                             is_chat_locked=lambda jid: False, is_chat_archived=lambda jid: False,
                             get_chat=lambda jid: chat)
    combined = SimpleNamespace(opened_row=None, IsShownOnScreen=lambda: False)
    sources = CombinedChatSources(window)
    assert sources.open(row, combined)
    assert notes == ["show", chat] and combined.opened_row == row
    assert sources.current_chat_key() == row.key
    combined.owns_open_conversation = lambda: sources.current_chat_key() == combined.opened_row.key
    window.combined_chats_panel = combined
    monkeypatch.setattr("main_window.combined_chats.open_combined_chats", lambda window: notes.append("list"))
    assert return_to_combined_chats(window) and notes[-1] == "list"
    window.is_chat_locked = lambda jid: True
    assert not sources.open(row, combined)


def test_telegram_menu_capabilities_and_delayed_action_use_shared_selection_only():
    chat = SimpleNamespace(key=ChatKey("telegram", "current", 42), is_forum=True, can_send=True)
    available = Action("profile", "telegram_profile", "_on_profile", args=("shared_chats",))
    restricted = Action("group_members", "telegram_group_members", "_on_group_members", enabled=False)
    native = SimpleNamespace(_chat_actions=lambda view: (available, restricted) if view == "shared_chats" else ())
    assert [action.name for action in telegram_menu_actions(native, chat)] == [
        "open", "forum_topics", "latest", "compose", "profile"]
    chat.is_forum = False
    assert [action.name for action in telegram_menu_actions(native, chat)] == ["open", "profile"]
    native._chat_in_view = lambda view: chat
    assert TelegramOperationsMixin._selection_is(native, "shared_chats", chat.key)
    assert not TelegramOperationsMixin._selection_is(native, "shared_chats", ChatKey("telegram", "other", 42))


ACCOUNT_VIEW_METHODS = {
    "main.ID_ALT_4": MainWindow.on_alt_4,
    "main.ID_ALT_5": MainWindow.on_alt_5,
    "main.ID_ALT_6": MainWindow.on_alt_6,
    "main.ID_ALT_7": MainWindow.on_alt_7,
    "main.ID_COMMUNITIES": MainWindow._on_global_communities,
    "main.ID_CHANNELS": MainWindow._on_global_channels,
    "main.ID_STARRED": MainWindow._on_global_starred,
}


@pytest.mark.parametrize("provider", ["whatsapp", "telegram", None])
def test_account_wide_keys_keep_focus_on_shared_list_regardless_of_selected_provider(provider):
    row = SimpleNamespace(key=SimpleNamespace(provider=provider)) if provider else None
    panel = SimpleNamespace(IsShownOnScreen=lambda: True, selected=Mock(return_value=row))
    window = SimpleNamespace(combined_chats_panel=panel, i18n=SimpleNamespace(t=str), output=Mock())
    assert ACCOUNT_VIEW_METHODS.keys() == ACCOUNT_NAVIGATION_SHORTCUTS
    for action in ACCOUNT_VIEW_METHODS.values():
        action(window, None)
    assert window.output.call_count == len(ACCOUNT_NAVIGATION_SHORTCUTS)
    window.output.assert_called_with("combined_chats_account_views_help", interrupt=True)
    panel.selected.assert_not_called()


def test_shared_row_navigation_and_per_account_calls_keep_their_own_targets():
    row = conversation("telegram", "test", 42, "TG")
    combined = SimpleNamespace(IsShownOnScreen=lambda: True, selected=lambda: row, open=Mock())
    telegram = SimpleNamespace(IsShownOnScreen=lambda: True, run_navigation_shortcut=Mock(return_value=True))
    calls = SimpleNamespace(Show=Mock(), on_show=Mock())
    conversations = SimpleNamespace(conversation=None, Hide=Mock())
    window = SimpleNamespace(combined_chats_panel=combined, telegram_panel=telegram, calls_panel=calls,
                             conversations_panel=conversations, lock_chat_vault=Mock(),
                             content_panel=SimpleNamespace(Layout=Mock()), i18n=SimpleNamespace(t=str), output=Mock())
    MainWindow._on_global_alt2(window, None)
    combined.open.assert_called_once_with(row, navigation="main.ID_ALT_2")
    MainWindow._on_global_alt3(window, None)
    combined.open.assert_called_with(row, navigation="main.ID_ALT_3")
    combined.IsShownOnScreen = lambda: False
    MainWindow.on_alt_6(window, None)
    telegram.run_navigation_shortcut.assert_called_once_with("main.ID_ALT_6")
    calls.on_show.assert_not_called()
    window.telegram_panel = None
    combined.Hide = Mock()
    MainWindow.on_alt_6(window, None)
    calls.on_show.assert_called_once_with()


def test_shared_navigation_names_match_the_keyboard_and_full_help():
    combined = SimpleNamespace(IsShownOnScreen=lambda: True, restore_focus=Mock())
    words = {"shortcut_key_alt": "Alt", "shortcut_alt6_label": "Alt+6: Call History",
             "shortcut_alt1_label": "Alt+1: Chats", "combined_chats": "All conversations"}
    window = SimpleNamespace(combined_chats_panel=combined, settings={},
                             i18n=SimpleNamespace(t=lambda key: words.get(key, key)))
    assert navigation_shortcut_label(window, "calls", "Call History alt+6") == "Call History (WhatsApp)"
    assert navigation_shortcut_label(window, "conversations", "Chats alt+1") == "All conversations Alt+1"
    text = shortcuts_help_text(window, window.i18n)
    assert "Call History: Alt+6" not in text and "All conversations: Alt+1" in text
    assert "combined_chats_account_views_help" in text
    NavigationPanel.on_nav_item_selected(SimpleNamespace(main_window=window, _nav_keys=["conversations"]),
                                        SimpleNamespace(GetIndex=lambda: 0))
    combined.restore_focus.assert_called_once_with()
    combined.IsShownOnScreen = lambda: False
    assert navigation_shortcut_label(window, "calls", "Call History alt+6") == "Call History alt+6"
    assert "Call History: Alt+6" in shortcuts_help_text(window, window.i18n)


def test_whatsapp_pin_uses_the_native_action_and_configured_label_from_the_shared_row(monkeypatch):
    row = conversation("whatsapp", "test", "example@s.whatsapp.net", "Prywatne")
    chat = {"remoteJid": row.key.chat_id}
    pin = Mock()
    unpin = Mock()
    bag = {"chats.ID_PIN_LIST": [2, ord("J")]}
    whatsapp = SimpleNamespace(_on_menu_pin=pin, _on_menu_unpin=unpin, _can_paste_chat_text=lambda chat: True)
    window = SimpleNamespace(conversations_panel=whatsapp, account_id="test", registry=object(),
                             i18n=SimpleNamespace(t=str), settings={"keyboard_shortcuts": bag},
                             get_chat=lambda jid: chat, is_chat_archived=lambda jid: False,
                             is_chat_locked=lambda jid: False, is_chat_pinned=lambda jid: True,
                             is_chat_muted=lambda jid: False, output=Mock(), _wa_connected=True)
    whatsapp.main_window = window
    whatsapp._chat_pin_action = lambda jid: ChatMenuMixin._chat_pin_action(whatsapp, jid)
    panel = SimpleNamespace(window=window, i18n=window.i18n, sources=CombinedChatSources(window),
                            list=SimpleNamespace(HasFocus=lambda: True), selected=lambda: row)
    event = SimpleNamespace(GetKeyCode=lambda: ord("J"), GetModifiers=lambda: wx.MOD_CONTROL)
    menu_label = chat_command_label(window, whatsapp._chat_pin_action(row.key.chat_id)[0], PIN_CHAT_SHORTCUT)
    assert menu_label == "unpin_chat (Ctrl+J)"
    panel.chat_action_help_lines = lambda: CombinedChatsPanel.chat_action_help_lines(panel)
    message = Mock()
    monkeypatch.setattr(wx, "MessageBox", message)
    CombinedChatsPanel.show_help(panel)
    assert menu_label in message.call_args.args[0]
    assert run_combined_list_shortcut(panel, event)
    unpin.assert_called_once_with(row.key.chat_id)
    pin.assert_not_called()
    window.is_chat_pinned = lambda jid: False
    assert run_combined_list_shortcut(panel, event)
    pin.assert_called_once_with(row.key.chat_id)
    window._wa_connected = False
    assert run_combined_list_shortcut(panel, event)
    window.output.assert_called_once_with("combined_chats_unavailable")
    assert pin.call_count == 1
