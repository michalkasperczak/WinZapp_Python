"""Searching inside an open Telegram chat: WhatsApp's bar and keys, Telegram's own search of the history."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.i18n import I18n
from telegram import panel_find
from telegram.models import ChatKey
from telegram.panel_find import TelegramFindMixin
from telegram.requests import chat_request
from tests.conftest import destroy_now, hidden_frame
from tests.test_telegram_history_navigation import Panel as HistoryPanel
from tests.test_telegram_history_navigation import raw
from tests.test_telegram_panel_commands import Panel as CommandsPanel


class FindPanel(TelegramFindMixin, HistoryPanel):
    """The cursor in the messages is self.selected; the bar is a field's text."""

    def __init__(self):
        HistoryPanel.__init__(self)
        self.text = "kot"
        self._find_field = SimpleNamespace(GetValue=lambda: self.text)
        self._find_open = lambda: True
        self._service.chat_action = Mock(side_effect=lambda *a, **k: self.future())
        self._view_focused_message = self._update_message_actions = Mock()
        self.main_window = SimpleNamespace(output=Mock())
        self.i18n = SimpleNamespace(t=lambda key: "{current} of {total}" if key == "search_result" else key)
        self.messages_list.EnsureVisible = Mock()
        self.messages_list.SetFocus = Mock()

    def show(self, *ids):
        """The messages shown, the cursor on the last."""
        self._switch_history_window([self.message(number) for number in ids])
        self.selected = ids[-1]

    def message(self, number):
        from telegram.models import message_from_td

        return message_from_td(raw(number), self.account_id)

    def found(self, *ids, total=None, older=0):
        self.pending[-1].set_result({"messages": [raw(number) for number in ids], "next_from_message_id": older,
                                     "total_count": len(ids) if total is None else total})

    def said(self):
        calls = [call.args[0] for call in self.main_window.output.call_args_list]
        self.main_window.output.reset_mock()
        return calls


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx, "CallLater", Mock())
    panel = FindPanel()
    monkeypatch.setattr(panel_find, "focus_row", lambda control, row: setattr(
        panel, "selected", panel._message_rows[row].message.message_id))
    panel.show(2, 4, 6, 8)
    return panel


def test_the_first_result_is_the_newest_and_the_next_ones_are_older_round_to_the_first(panel):
    panel._find_next()
    panel._service.chat_action.assert_called_once_with(
        panel.key, "searchChatMessages", query="kot", from_message_id=0, offset=0, limit=100)
    assert panel.said() == []
    panel.found(6, 4, 2)
    assert (panel.selected, panel.said()) == (6, ["1 of 3"])
    for step, selected, said in ((panel._find_next, 4, "2 of 3"), (panel._find_next, 2, "3 of 3"),
                                 (panel._find_next, 6, "1 of 3"), (panel._find_previous, 2, "3 of 3"),
                                 (panel._find_previous, 4, "2 of 3")):
        step()
        assert (panel.selected, panel.said()) == (selected, [said])
    panel._service.chat_action.assert_called_once()
    panel._service.history.assert_not_called()
    panel.messages_list.SetFocus.assert_not_called()


def test_a_result_that_is_not_loaded_brings_the_history_around_it(panel):
    panel._find_next()
    panel.found(8, 1)
    panel._find_next()
    panel._service.history.assert_called_once_with(panel.key, before_message_id=1, offset=-15, limit=40)
    assert panel.selected == 8
    panel.pending[-1].set_result({"messages": [raw(3), raw(1)]})
    assert [message.message_id for message in panel._messages] == [1, 3]
    assert (panel.selected, panel.said()) == (1, ["1 of 2", "2 of 2"])
    panel._find_previous()  # Back among the newest, loaded again.
    panel.pending[-1].set_exception(RuntimeError("x"))
    assert (panel.selected, panel.said()) == (8, ["1 of 2"])


def test_more_results_are_fetched_when_those_known_run_out(panel):
    panel._find_next()
    panel.found(8, 6, total=3, older=6)
    panel._find_previous()  # The oldest is not known yet.
    panel._find_next()
    assert panel.said() == ["1 of 3", "1 of 3", "2 of 3"]
    panel._find_next()
    assert panel._service.chat_action.call_args.kwargs["from_message_id"] == 6
    panel.found(6, 2)
    assert (panel.selected, panel.said()) == (2, ["3 of 3"])
    panel._find_next()
    assert (panel.selected, panel.said()) == (8, ["1 of 3"])


def test_a_last_page_that_brings_nothing_new_ends_the_results(panel):
    panel._find_next()
    panel.found(8, 6, total=7, older=6)
    panel._find_next()
    panel._find_next()
    panel.found(6, older=6)
    assert (panel.selected, panel.said()) == (8, ["1 of 7", "2 of 7", "1 of 2"])


def test_no_results_and_no_text_are_said(panel):
    panel._find_next()
    panel.found()
    assert panel.said() == ["search_no_results"]
    panel._find_previous()
    assert panel.said() == ["search_no_results"]
    panel._service.chat_action.assert_called_once()
    panel.text = "  "
    panel._find_next()
    panel._find_open = lambda: False
    panel.text = "kot"
    panel._find_next()
    assert panel.said() == ["search_no_results"] * 2


def test_another_text_is_another_search(panel):
    panel._find_next()
    panel.found(8, 4)
    panel._find_next()
    panel.text = "pies"
    panel._find_previous()
    assert panel._service.chat_action.call_args.kwargs["query"] == "pies"
    panel.found(6)
    assert (panel.selected, panel.said()) == (6, ["1 of 2", "2 of 2", "1 of 1"])


@pytest.mark.parametrize("change", ["chat", "text", "cursor", "bar", "session"])
def test_a_late_answer_moves_nothing(panel, change):
    panel._find_next()
    search = panel.pending[-1]
    if change == "chat":
        panel._current_chat = replace(panel._current_chat, key=ChatKey("telegram", "test", 6))
    elif change == "text":
        panel.text = "kotek"
    elif change == "cursor":
        panel.selected = 4
    elif change == "bar":
        panel._find = None
    else:
        panel._service = Mock()
    before = panel.selected
    search.set_result({"messages": [raw(6)], "total_count": 1})
    assert panel.selected == before and panel.said() == []
    panel._set_status.assert_not_called()


def test_a_history_page_that_comes_late_moves_nothing(panel):
    panel._find_next()
    panel.found(1)
    panel.selected = 4
    panel.pending[-1].set_result({"messages": [raw(1)]})
    assert [message.message_id for message in panel._messages] == [2, 4, 6, 8]
    assert panel.selected == 4 and panel.said() == []


def test_a_key_held_down_asks_once_and_moves_once(panel):
    for _ in range(30):
        panel._find_next()
    assert len(panel.pending) == 1 and panel.said() == []
    panel.found(8, 1)
    assert (panel.selected, panel.said()) == (8, ["1 of 2"])
    for _ in range(30):
        panel._find_next()
    assert len(panel.pending) == 2 and panel._service.history.call_count == 1
    panel.pending[-1].set_result({"messages": [raw(1)]})
    assert (panel.selected, panel.said()) == (1, ["2 of 2"])
    panel._find_next()
    assert panel.said() == []  # The newest messages are being loaded again.
    assert len(panel.pending) == 3


def test_the_key_pressed_again_after_the_cursor_moved_still_finds(panel):
    panel._find_next()
    panel.selected = 4
    panel._find_next()
    panel.found(6)
    assert len(panel.pending) == 1 and (panel.selected, panel.said()) == (6, ["1 of 1"])


def test_after_an_answer_too_late_the_key_works_again_at_once(panel):
    panel._find_next()
    panel.selected = 4
    panel.found(6)
    assert panel.said() == []
    panel._find_next()
    assert len(panel.pending) == 1 and (panel.selected, panel.said()) == (6, ["1 of 1"])


@pytest.mark.parametrize("change, said", [(None, ["telegram_searching"]), ("answer", []), ("closed", [])])
def test_a_search_that_takes_long_says_so(panel, change, said):
    panel._find_next()
    (_, handler, *args), _ = wx.CallLater.call_args
    if change == "answer":
        panel.found()
        panel.said()
    elif change == "closed":
        panel._find = None
    handler(*args)
    assert panel.said() == said


def test_a_result_deleted_meanwhile_is_passed_over(panel):
    panel._find_next()
    panel.found(8, 6, 4)
    panel._drop_history_messages([6])
    panel._find_next()
    assert (panel.selected, panel.said()) == (4, ["1 of 3", "2 of 2"])
    panel._drop_history_messages([4, 8])
    panel._find_next()
    assert panel.said() == ["search_no_results"]


def test_a_result_deleted_while_the_history_around_it_loads_is_passed_over(panel):
    panel._find_next()
    panel.found(1, 4)
    panel._drop_history_messages([1])
    panel.pending[-1].set_result({"messages": [raw(1), raw(3)]})
    assert (panel.selected, panel.said()) == (4, ["1 of 1"])
    assert [message.message_id for message in panel._messages] == [2, 4, 6, 8]


def test_a_search_that_failed_says_so_and_can_be_tried_again(panel):
    panel._find_next()
    panel.pending[-1].set_exception(RuntimeError("x"))
    panel._set_status.assert_called_once_with("telegram_action_failed")
    panel._find_next()
    panel.found(6)
    assert (panel.selected, panel.said()) == (6, ["1 of 1"])


def test_a_topic_is_searched_alone():
    key = ChatKey("telegram", "test", -100005, 7)
    request = chat_request(key, "searchChatMessages", query="kot")
    assert request["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 7}


def test_results_of_another_topic_are_left_out(panel):
    panel._find_next()
    panel.pending[-1].set_result({"messages": [raw(6, chat_id=9), raw(4), None], "total_count": 2})
    assert (panel.selected, panel.said()) == (4, ["1 of 1"])


def test_the_keys_are_whatsapp_s():
    panel = CommandsPanel()
    for chord, name in (((wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("F")), "search_in_chat"), ((0, wx.WXK_F3), "find_next"),
                        ((wx.ACCEL_SHIFT, wx.WXK_F3), "find_previous"), ((0, wx.WXK_ESCAPE), "back")):
        assert panel._find_action_for_key("messages", chord, in_composer=True) == name
    panel._find_panel = Mock(IsShown=lambda: True)
    assert panel._find_action_for_key("messages", (0, wx.WXK_ESCAPE)) == "close_find"
    panel.main_window.settings["user_interface"] = {"escape_clears_message_search": False}
    assert panel._find_action_for_key("messages", (0, wx.WXK_ESCAPE)) == "back"


# --- The real bar ------------------------------------------------------------

@pytest.fixture
def telegram(wx_app):
    from ui.telegram_panel import TelegramPanel

    frame = hidden_frame()
    frame.settings = {"general": {"language": "en-US"}}
    frame.i18n = I18n(frame)
    frame.account_id, frame.output = "account", Mock()
    panel = TelegramPanel(frame, frame, (1, "hash"))
    panel._service = Mock(authorization_state="authorizationStateReady", options={})
    panel._service.chat_action.return_value = Future()
    panel._current_chat = replace(HistoryPanel()._current_chat, key=ChatKey("telegram", "account", 5))
    panel._show_pane("messages", focus=False)
    yield panel
    panel._service = None
    destroy_now(frame)


@pytest.mark.wxgui
def test_the_bar_stands_before_the_messages_and_goes_away_with_its_text(telegram):
    panel = telegram
    assert not panel._find_panel.IsShown()
    panel._run_action("messages", "search_in_chat")
    assert panel._find_panel.IsShown()
    children = list(panel.messages_pane.GetChildren())
    assert children.index(panel._find_panel) < children.index(panel.messages_list)
    assert [child.GetLabel() for child in panel._find_panel.GetChildren() if child is not panel._find_field] == [
        panel.i18n.t(key) for key in ("search_close", "search_in_conv", "search_prev_result", "search_next_result")]
    panel._find_field.ChangeValue("kot")
    for button, name, shortcut in ((panel._find_next_button, "_find_next", "F3"),
                                   (panel._find_previous_button, "_find_previous", "Shift+F3")):
        assert button.GetAccessible().GetKeyboardShortcut(0) == (wx.ACC_OK, shortcut)
    panel._run_action("messages", "close_find")
    panel.main_window.output.assert_called_once_with(panel.i18n.t("message_search_cleared"), interrupt=True)
    assert not panel._find_panel.IsShown() and panel._find_field.GetValue() == ""


@pytest.mark.wxgui
def test_enter_in_the_bar_goes_on_and_shift_enter_goes_back(telegram, monkeypatch):
    panel = telegram
    panel._find_step = Mock()
    for shift, step in ((False, 1), (True, -1)):
        event = wx.KeyEvent(wx.wxEVT_KEY_DOWN)
        event.SetKeyCode(wx.WXK_RETURN)
        event.SetShiftDown(shift)
        event.SetEventObject(panel._find_field)
        panel._find_field.GetEventHandler().ProcessEvent(event)
        panel._find_step.assert_called_once_with(step)
        panel._find_step.reset_mock()


@pytest.mark.wxgui
def test_leaving_the_chat_closes_the_bar(telegram):
    panel = telegram
    panel._open_find()
    panel._find_field.ChangeValue("kot")
    panel._find_next()
    panel._close_current_chat()
    assert not panel._find_panel.IsShown() and panel._find is None
