"""Telegram's "Clear chat" empties the history for this account and keeps the chat in its list."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from main_window.combined_chat_menus import run_combined_list_shortcut, telegram_menu_actions
from telegram.models import ChatKey, chat_from_td
from tests.test_telegram_panel_commands import Panel


CLEAR = (6, ord("L"))  # Ctrl+Shift+L, WinZapp's "clear chat" in the list and in a conversation


def clear_key():
    return SimpleNamespace(GetKeyCode=lambda: ord("L"), GetModifiers=lambda: 6)


def clear_panel(monkeypatch, *, archived=False, answers=((True, False),)):
    panel = Panel()
    chat = chat_from_td({"id": 10, "type": {"@type": "chatTypePrivate"}, "title": "Sample",
                         "can_be_deleted_only_for_self": True}, "test", archived=archived)
    panel._current_chat = chat
    panel._open_list = "archive" if archived else "chats"
    panel._service.chat = Mock(side_effect=lambda key: panel._current_chat)
    panel._service.chat_action = Mock(return_value="request")
    panel._chat_in_view = lambda _: panel._current_chat
    panel._selection_is = lambda view, key: panel._current_chat.key == key
    panel._chat_update = Mock()
    panel._set_status = Mock()
    panel._can_paste_chat_text = lambda chat: False
    panel._active_chat_filter = lambda: "all"
    panel.IsShownOnScreen = lambda: True
    panel.messages_pane = SimpleNamespace(IsShown=lambda: True)
    panel.i18n.t = lambda key: key
    panel.main_window.i18n = panel.i18n
    panel.main_window.output = Mock()
    panel.main_window.save_settings = Mock()
    confirm = Mock(side_effect=list(answers))
    monkeypatch.setattr("telegram.panel_chat_actions.confirm_with_checkbox", confirm)
    return panel, confirm


def report(panel):
    """Let Telegram answer the pending request successfully."""
    key, request, success = panel._chat_update.call_args.args
    assert key == panel._current_chat.key and request == "request"
    success({})


@pytest.mark.parametrize("view", ["chats", "archived", "shared_chats"])
def test_ctrl_shift_l_clears_a_listed_chat_only_after_yes(monkeypatch, view):
    panel, confirm = clear_panel(monkeypatch, archived=view == "archived", answers=((False, False), (True, False)))
    chat = panel._current_chat
    row = SimpleNamespace(key=chat.key)
    sources = SimpleNamespace(telegram=panel, telegram_chat=lambda _: panel._current_chat)
    combined = SimpleNamespace(list=Mock(HasFocus=lambda: True), window=panel.main_window, selected=lambda: row,
                               sources=sources, i18n=panel.i18n, IsShownOnScreen=lambda: True)
    panel.main_window.combined_chats_panel = combined
    if view == "shared_chats":
        actions = telegram_menu_actions(panel, chat)
        run = lambda: run_combined_list_shortcut(combined, clear_key())
    else:
        actions = panel._actions("chats")
        run = lambda: panel._run_action("chats", panel._find_action_for_key("chats", CLEAR, in_chat_list=True))
    action = next(action for action in actions if action.name == "chat_clear")
    assert action.enabled and action.context and action.label == "clear_chat"
    assert panel._find_action_for_key("shared_chats" if view == "shared_chats" else "chats", CLEAR) is None

    run()
    panel._service.chat_action.assert_not_called()
    run()
    panel._service.chat_action.assert_called_once_with(
        chat.key, "deleteChatHistory", remove_from_chat_list=False, revoke=False)
    assert confirm.call_args.args[0] is (combined if view == "shared_chats" else panel)
    assert confirm.call_args.args[1:3] == ("clear_confirm_msg", "clear_chat")
    report(panel)
    panel._set_status.assert_called_once_with("telegram_chat_cleared", announce=view != "shared_chats")
    if view == "shared_chats":
        panel.main_window.output.assert_called_once_with("telegram_chat_cleared")


def test_ctrl_shift_l_in_an_open_chat_clears_it(monkeypatch):
    panel, confirm = clear_panel(monkeypatch)
    action = next(action for action in panel._actions("messages") if action.name == "chat_clear")
    assert action.enabled and not action.list_only and action.args == ("current",)
    assert panel._find_action_for_key("messages", CLEAR, in_composer=True) == "chat_clear"

    panel._run_action("messages", "chat_clear")

    panel._service.chat_action.assert_called_once_with(
        panel._current_chat.key, "deleteChatHistory", remove_from_chat_list=False, revoke=False)
    report(panel)
    panel._set_status.assert_called_once_with("telegram_chat_cleared", announce=True)


@pytest.mark.parametrize("view", ["current", "chats", "shared_chats"])
def test_nothing_is_cleared_when_another_chat_is_shown_after_the_question(monkeypatch, view):
    panel, confirm = clear_panel(monkeypatch)
    panel.main_window.combined_chats_panel = SimpleNamespace(IsShownOnScreen=lambda: True)
    other = replace(panel._current_chat, key=ChatKey("telegram", "test", 11))

    def answer(*args, **kwargs):
        panel._current_chat = other
        return True, False

    confirm.side_effect = answer
    panel._clear_chat(view)
    confirm.assert_called_once()
    panel._service.chat_action.assert_not_called()


def test_a_group_with_topics_can_be_cleared_from_the_chat_list(monkeypatch):
    panel, confirm = clear_panel(monkeypatch)
    panel._current_chat = replace(panel._current_chat, kind="chatTypeSupergroup", is_forum=True)
    panel._service.can_view_group_members = lambda key: False
    assert next(action for action in panel._actions("chats") if action.name == "chat_clear").enabled
    panel._clear_chat("chats")
    panel._service.chat_action.assert_called_once_with(
        panel._current_chat.key, "deleteChatHistory", remove_from_chat_list=False, revoke=False)


@pytest.mark.parametrize("change", [
    {"can_delete_for_self": False},
    {"key": ChatKey("telegram", "test", 10, 5)},  # A forum topic: the history belongs to every topic.
])
def test_clear_is_offered_only_where_telegram_allows_it(monkeypatch, change):
    panel, confirm = clear_panel(monkeypatch)
    panel._current_chat = replace(panel._current_chat, **change)
    for view in ("chats", "messages"):
        assert not next(action for action in panel._actions(view) if action.name == "chat_clear").enabled
    panel._clear_chat("current")
    confirm.assert_not_called()
    panel._service.chat_action.assert_not_called()


def test_dont_ask_again_is_shared_with_whatsapp_clear(monkeypatch):
    panel, confirm = clear_panel(monkeypatch, answers=((True, True),))
    panel._clear_chat("chats")
    assert panel.main_window.settings["user_interface"]["confirm_clear_chat"] is False
    panel.main_window.save_settings.assert_called_once_with()
    panel._chat_update_pending.clear()
    panel._clear_chat("chats")
    confirm.assert_called_once()
    assert panel._service.chat_action.call_count == 2
