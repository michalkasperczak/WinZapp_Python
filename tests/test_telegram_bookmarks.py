"""Telegram numbered bookmark actions without opening desktop windows."""

from types import SimpleNamespace
from unittest.mock import Mock

from core.shortcut_catalog import SHORTCUTS
from main_window.telegram_bookmark_routing import telegram_bookmark_target
from telegram.models import ChatKey
from telegram.panel_bookmarks import TelegramBookmarksMixin


class Panel(TelegramBookmarksMixin):
    def __init__(self):
        self.key = ChatKey("telegram", "local", 20, 7)
        self._current_chat = SimpleNamespace(key=self.key)
        self._service = SimpleNamespace(authorization_state="authorizationStateReady", chat=Mock())
        self._message = SimpleNamespace(key=self.key, message_id=971)
        self.main_window = SimpleNamespace(settings={}, output=Mock())
        self.i18n = SimpleNamespace(t=lambda key: key + " {digit}")
        self.messages_list = SimpleNamespace(HasFocus=Mock(return_value=True), SetFocus=Mock(),
                                             GetFocusedItem=lambda: 1, GetItemCount=lambda: 5, GetItemText=lambda i: "test message")
        self._message_row_for = Mock(return_value=4)
        self._open_chat_preview = Mock()
        self._focus_history_message = Mock()
        self.IsShownOnScreen = Mock(return_value=True)

    def _selected_message(self):
        return self._message


def test_temporary_bookmark_reuses_the_history_jump_and_auto_removes_after_success():
    panel = Panel()
    panel.main_window.settings["user_interface"] = {"remove_temp_bookmarks_after_use": True}
    panel._telegram_bookmark_command(0, temporary=True)
    assert panel._telegram_temporary_bookmarks == {0: (panel.key, 971)}
    panel._telegram_bookmark_command(0, temporary=True)
    key, message_id, found, valid, failed = panel._focus_history_message.call_args.args
    assert (key, message_id) == (panel.key, 971) and valid()
    found()
    assert panel._telegram_temporary_bookmarks == {}
    panel.main_window.output.assert_called_with("temp_bookmark_jumped 0", interrupt=True)


def test_permanent_bookmark_opens_the_saved_topic_and_cancelled_focus_leaves_it_available():
    panel = Panel()
    panel._telegram_bookmark_command(4)
    panel._current_chat = SimpleNamespace(key=ChatKey("telegram", "local", 20, 8))
    panel._service.chat.return_value = SimpleNamespace(key=panel.key)
    panel._telegram_bookmark_command(4)
    panel._service.chat.assert_called_once_with(panel.key)
    assert panel._open_chat_preview.call_args.kwargs["choose_topic"] is False
    panel._open_chat_preview.call_args.kwargs["after_open"]()
    assert panel._focus_history_message.call_args.args[:2] == (panel.key, 971)
    panel.messages_list.HasFocus.return_value = False
    assert not panel._focus_history_message.call_args.args[3]()
    assert panel._telegram_bookmarks == {4: (panel.key, 971)}
    panel._telegram_bookmark_command(4, remove=True)
    assert panel._telegram_bookmarks == {}


def test_bookmark_commands_reuse_shortcuts_and_context_matches_slot_state():
    panel = Panel()
    panel.messages_list.HasFocus.return_value = False
    panel._telegram_bookmark_command(4)
    assert not panel._telegram_bookmark_store(False)
    panel.messages_list.HasFocus.return_value = True
    panel._telegram_bookmark_command(4, temporary=True)
    actions = {action.name: action for action in panel._telegram_bookmark_actions(panel._message)}
    keys = {shortcut.id for shortcut in SHORTCUTS}
    assert len(actions) == 40
    assert all(action.keys[0] in keys and action.list_only for action in actions.values())
    assert actions["ID_TEMP_BOOKMARK_REMOVE[4]"].context
    assert not actions["ID_TEMP_BOOKMARK_REMOVE[5]"].context


def test_shared_bookmark_context_cannot_route_a_row_from_another_account():
    local = SimpleNamespace(key=ChatKey("telegram", "local", 20))
    other = SimpleNamespace(key=ChatKey("telegram", "other", 20))
    telegram = Mock()
    combined = SimpleNamespace(IsShownOnScreen=lambda: True, selected=Mock(side_effect=[other, local]),
                               sources=SimpleNamespace(telegram=telegram))
    frame = SimpleNamespace(account_id="local", combined_chats_panel=combined)
    assert telegram_bookmark_target(frame) == (None, None, combined)
    assert telegram_bookmark_target(frame) == ("telegram", telegram, combined)
