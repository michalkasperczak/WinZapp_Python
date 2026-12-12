"""Replies to Telegram messages that are not loaded, quoted fragments and link previews, in the message rows."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.models import ChatPreview, message_from_td
from telegram.presentation import message_label, timeline_rows
from tests.test_telegram_history_navigation import Panel as HistoryPanel
from tests.test_telegram_history_navigation import raw

TEXTS = {"quoted_message_label": "quoted message", "replying_to": "replying to {name}"}


def reply(message_id, to, **fields):
    return raw(message_id, reply_to={"@type": "messageReplyToMessage", "chat_id": 5, "message_id": to, **fields})


class Panel(HistoryPanel):
    """A group chat whose rows are the real ones, with their changes counted."""

    def __init__(self):
        HistoryPanel.__init__(self)
        self.focused = True
        self.messages_list.HasFocus = lambda: self.focused
        self._service.chat_action = Mock(side_effect=lambda *a, **k: self.future())
        self._service.sender_name = lambda message: {7: "Ania", 9: "Kanał"}.get(message.sender_id, "")
        self._current_chat = ChatPreview(self.key, "Grupa", "", 0, 0, True, "chatTypeSupergroup")
        self.main_window = SimpleNamespace(settings={}, i18n=SimpleNamespace(t=lambda key: key))
        self.i18n = SimpleNamespace(t=lambda key: TEXTS.get(key, key))

    def _refresh_messages(self):
        self._message_rows, _ = timeline_rows(self, self._current_chat, self._messages, None, 0)
        self._request_quotes()

    def show(self, *raws):
        self._switch_history_window([message_from_td(item, self.account_id) for item in raws])

    def label(self, message_id):
        return next(row.label for row in self._message_rows if row.message.message_id == message_id)

    def asked(self):
        return [call.kwargs["message_ids"] for call in self._service.chat_action.call_args_list]


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    return Panel()


def from_ania(message_id):
    return raw(message_id, sender_id={"@type": "messageSenderUser", "user_id": 7})


def test_the_messages_answered_are_asked_for_at_once_and_named_as_loaded_ones(panel):
    panel.selected = 30
    panel.show(raw(19), reply(20, 2), reply(21, 3), reply(22, 2), reply(23, 19), raw(30))
    assert panel.asked() == [[2, 3]]
    assert "quoted" not in panel.label(20) and "quoted message: 19" in panel.label(23)
    panel.pending[0].set_result({"messages": [from_ania(2), None]})
    for message_id in (20, 22):
        assert "replying to Ania" in panel.label(message_id)
        assert panel.label(message_id).endswith("quoted message: 2")
    assert "quoted" not in panel.label(21)
    panel._refresh_messages()
    assert panel.asked() == [[2, 3]]


def test_only_a_hundred_are_asked_for_at_a_time_the_newest_first(panel):
    panel.show(*(reply(message_id, message_id - 500) for message_id in range(600, 720)))
    assert panel.asked() == [list(range(120, 220))]
    panel.pending[0].set_result({"messages": [None] * 100})
    assert panel.asked()[1:] == [list(range(100, 120))]
    panel.pending[1].set_result({"messages": []})
    assert len(panel.asked()) == 2


def test_the_row_being_read_does_not_change_until_the_cursor_leaves_it(panel):
    panel.selected = 20
    panel.show(reply(20, 2), reply(21, 2))
    panel.pending[0].set_result({"messages": [from_ania(2)]})
    assert "quoted" not in panel.label(20) and "quoted message: 2" in panel.label(21)
    panel._message_at = lambda index: panel._message_rows[index].message
    panel._refresh_messages()
    panel._release_held_reply(0)
    assert "quoted" not in panel.label(20)
    panel._release_held_reply(1)
    assert "quoted message: 2" in panel.label(20)


def test_the_row_changes_at_once_when_the_list_does_not_have_the_cursor_or_gets_it(panel):
    panel.selected, panel.focused = 20, False
    panel.show(reply(20, 2))
    panel.pending[0].set_result({"messages": [from_ania(2)]})
    assert "quoted message: 2" in panel.label(20)
    panel._held_reply = 20
    panel._refresh_messages()
    assert "quoted" not in panel.label(20)
    panel._release_held_reply()
    assert "quoted message: 2" in panel.label(20)


def test_a_failure_is_tried_again_only_with_the_next_refresh(panel):
    panel.show(reply(20, 2))
    panel.pending[0].set_exception(RuntimeError())
    assert panel.asked() == [[2]]
    panel._set_status.assert_not_called()
    panel._refresh_messages()
    assert panel.asked() == [[2], [2]]


def test_an_answer_for_a_chat_left_meanwhile_is_dropped(panel):
    panel.show(reply(20, 2))
    panel._reset_history()
    panel._refresh_messages = Mock()
    panel.pending[0].set_result({"messages": [from_ania(2)]})
    panel._refresh_messages.assert_not_called()
    assert panel._quoted_messages == {}


def test_a_message_of_another_chat_in_the_answer_is_not_taken(panel):
    panel.show(reply(20, 2))
    panel.pending[0].set_result({"messages": [raw(2, chat_id=6)]})
    assert "quoted" not in panel.label(20)


def label(item, chat=None, **settings):
    panel = Panel()
    panel.main_window.settings = settings
    return message_label(panel, chat or panel._current_chat, message_from_td(item, "test"))


def test_a_quoted_fragment_is_read_instead_of_the_whole_message(panel):
    quote = {"text": {"text": "tylko to"}, "is_manual": True}
    panel.show(raw(2), reply(20, 2, quote=quote))
    assert panel.label(20).endswith("quoted message: tylko to")
    quote["is_manual"] = False
    panel.show(raw(2), reply(20, 2, quote=quote))
    assert panel.label(20).endswith("quoted message: 2")


@pytest.mark.parametrize("origin, author", [
    ({"@type": "messageOriginUser", "sender_user_id": 7}, "Ania"),
    ({"@type": "messageOriginHiddenUser", "sender_name": "Ktoś"}, "Ktoś"),
    ({"@type": "messageOriginChat", "sender_chat_id": 9}, "Kanał"),
    ({"@type": "messageOriginChannel", "chat_id": 9, "message_id": 4}, "Kanał"),
])
def test_a_reply_to_another_chat_says_who_and_what(origin, author):
    text = {"@type": "messageText", "text": {"text": "tam"}}
    said = label(reply(20, 4, chat_id=9, origin=origin, content=text))
    assert f"replying to {author}" in said and said.endswith("quoted message: tam")


def test_a_reply_to_another_chat_without_its_content_reads_what_there_is(panel):
    origin = {"@type": "messageOriginChannel", "chat_id": 9, "message_id": 4}
    quote = {"text": {"text": "początek"}, "is_manual": False}
    assert label(reply(20, 4, chat_id=9, origin=origin, quote=quote)).endswith("quoted message: początek")
    said = label(reply(20, 4, chat_id=9, origin=origin))
    assert "replying to Kanał" in said and "quoted message" not in said
    panel.show(reply(20, 4, chat_id=9, origin=origin), reply(21, 4, origin=origin))
    assert panel.asked() == []


def link(title="Tytuł", description="Opis"):
    item = raw(20)
    item["content"]["link_preview"] = {"title": title, "description": {"text": description}}
    return item


def test_a_link_reads_its_preview_before_the_text_as_in_whatsapp():
    assert "Tytuł. Opis. 20" in label(link())
    assert "Tytuł. 20" in label(link(description=""))
    assert "Tytuł" not in label(link(), user_interface={"show_link_previews": False})
    assert "x" * 200 in label(link(description="x" * 999)) and "x" * 201 not in label(link(description="x" * 999))


def test_a_preview_stays_out_of_what_is_copied():
    assert message_from_td(link(), "test").text == "20"
