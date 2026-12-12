from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_history import TelegramHistoryMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_timeline_navigation import TelegramTimelineNavigationMixin, matching_neighbor
from telegram.presentation import Row


def raw(message_id, *, chat_id=5, **fields):
    return {"id": message_id, "chat_id": chat_id, "date": message_id,
            "content": {"@type": "messageText", "text": {"text": str(message_id)}}, **fields}


class Panel(TelegramHistoryMixin, TelegramTimelineNavigationMixin, TelegramOperationsMixin):
    def __init__(self):
        self.account_id = "test"
        self.key = ChatKey("telegram", self.account_id, 5)
        self._current_chat = ChatPreview(self.key, "Chat", "", 0, 0, True, "chatTypePrivate",
                                         last_preview=message_from_td(raw(8), self.account_id))
        self._service = SimpleNamespace(history=Mock(side_effect=lambda *a, **k: self.future()),
                                        message_action=Mock(side_effect=lambda *a, **k: self.future()))
        self._history_refresh_call = None
        self._history_generation = 0
        self._reset_history()
        self._unread_after, self._unread_hint = None, 0
        self._status_key = "telegram_loading_messages"
        self._set_status = Mock()
        self.pending = []
        self.selected = None
        self._message_rows = []
        self.focus_steps = []
        self.messages_list = SimpleNamespace(HasFocus=lambda: True, GetItemCount=lambda: len(self._messages),
                                             GetFocusedItem=lambda: self._message_row_for(self.selected))

    def future(self):
        pending = Future()
        self.pending.append(pending)
        return pending

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True

    def _selection_is(self, view, chat_key, message_id):
        return chat_key == self.key and message_id == self.selected

    def _refresh_messages(self):
        self._message_rows = [Row(message.message_id, message.text, message) for message in self._messages]
        if self._messages and not any(message.message_id == self.selected for message in self._messages):
            self.selected = self._messages[-1].message_id

    def _selected_message(self):
        return next((message for message in self._messages if message.message_id == self.selected), None)

    def _focus_message_row(self, index):
        self.selected = self._message_rows[index].message.message_id
        self.focus_steps.append(self.selected)


def test_single_latest_result_preloads_older_moving_one_up_when_requested(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = Panel()
    panel._load_history()
    panel.pending[0].set_result({"messages": [raw(8)]})
    panel._service.history.assert_called_with(panel.key, before_message_id=8)
    assert panel.selected == 8
    assert panel._load_older_history(step_back=True)
    panel.pending[1].set_result({"messages": [raw(8), raw(7), raw(5)]})
    assert [item.message_id for item in panel._messages] == [5, 7, 8]
    assert panel.selected == 7
    panel._load_history()
    panel.pending[2].set_result({"messages": [raw(8)]})
    assert [item.message_id for item in panel._messages] == [5, 7, 8]
    assert panel.selected == 7


def test_partial_history_follows_up_and_stale_page_stays_out_of_next_chat(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = Panel()
    panel._load_history()
    panel.pending[0].set_result({"messages": [raw(8)]})
    panel.pending[1].set_result({"messages": [raw(8)]})
    assert len(panel.pending) == 3
    assert panel._older_loading == 8
    panel._reset_history()
    panel.pending[2].set_result({"messages": [raw(6)]})
    assert not panel._messages


def test_left_loads_unseen_quote_and_right_restores_reply(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = Panel()
    reply = raw(8, reply_to={"@type": "messageReplyToMessage", "message_id": 2, "chat_id": 5})
    panel._switch_history_window([message_from_td(reply, panel.account_id)])
    panel._go_to_quoted_message()
    panel._service.message_action.assert_called_once_with(panel.key, 2, "getMessage")
    panel.pending[0].set_result(raw(2))
    panel.pending[1].set_result({"messages": [raw(3), raw(2), raw(1)]})
    assert panel.selected == 2 and panel._quote_path == [(8, 2)]
    assert not panel._history_at_latest
    panel._return_to_reply()
    panel.pending[2].set_result(reply)
    panel.pending[3].set_result({"messages": [reply, raw(7)]})
    assert panel.selected == 8 and panel._quote_path == [] and panel._history_at_latest


def test_filters_skip_separator_and_do_not_confuse_sender_chat_with_person():
    key = ChatKey("telegram", "test", 5)
    items = [message_from_td(raw(index, **fields), key.account_id) for index, fields in (
        (1, {"sender_id": {"@type": "messageSenderUser", "user_id": 23}}),
        (2, {"sender_id": {"@type": "messageSenderChat", "chat_id": 23}, "forward_info": {"origin": {}}}),
        (3, {"sender_id": {"@type": "messageSenderUser", "user_id": 23}, "content": {
            "@type": "messageText", "text": {"text": "https://example.test/"}}}),
    )]
    rows = [Row(1, "First", items[0]), Row("unread", "Unread"), Row(2, "Second", items[1]), Row(3, "Third", items[2])]
    assert matching_neighbor(rows, items[2], "sender", -1) == 0
    assert matching_neighbor(rows, items[0], "forward", 1) == 2
    assert matching_neighbor(rows, items[0], "media", 1) == 3
    assert matching_neighbor(rows, items[2], "media", 1) is None
