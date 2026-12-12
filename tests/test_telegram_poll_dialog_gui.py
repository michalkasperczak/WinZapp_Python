"""The poll window built for real, never shown (CI, hidden desktop)."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.i18n import I18n
from telegram.poll_dialog import TelegramPollDialog
from telegram.polls import Poll, PollOption
from tests.conftest import destroy_now, hidden_frame

pytestmark = pytest.mark.wxgui

POLL = Poll("Who?", (PollOption("Anna"), PollOption("Bob"), PollOption("Cleo")))


@pytest.fixture
def frame(wx_app):
    frame = hidden_frame()
    frame.settings = {"general": {"language": "en-US"}}
    frame.i18n = I18n(frame)
    frame.output = Mock()
    frame.main_window = frame
    yield frame
    destroy_now(frame)


@pytest.fixture
def opened(frame):
    dialogs = []

    def open_poll(poll=POLL, **kinds):
        calls = SimpleNamespace(vote=Mock(), reload=Mock(), show_voters=Mock())
        dialogs.append(TelegramPollDialog(frame, replace(poll, **kinds), calls.vote, calls.reload, calls.show_voters))
        return dialogs[-1], calls

    yield open_poll
    for dialog in dialogs:
        dialog._timer.Stop()
        dialog.Destroy()


def tick(dialog, row, value=True):
    dialog._list.CheckItem(row, value)  # Which sends its event, as Space does.


def ticked(dialog):
    return [row for row in range(dialog._list.GetItemCount()) if dialog._list.IsItemChecked(row)]


def rows(dialog):
    return [dialog._list.GetItemText(row) for row in range(dialog._list.GetItemCount())]


def said(frame):
    return [call.args[0] for call in frame.output.call_args_list]


def test_the_window_names_its_parts_and_starts_on_the_first_answer(opened):
    dialog, _ = opened()
    assert dialog._details.GetValue().startswith("Who?\n") and rows(dialog) == ["Anna", "Bob", "Cleo"]
    assert dialog._details.GetName() == "Question:" and dialog._list.GetName() == "Options"
    assert dialog._list.GetFirstSelected() == 0
    assert not dialog._voters.IsShown() and dialog._retract.IsShown()  # Anonymous, and may be changed.
    quiz, _ = opened(quiz=True, once=True, anonymous=False)
    assert quiz._voters.IsShown() and not quiz._retract.IsShown()


def test_where_the_window_opens_it_says_what_a_vote_means(opened, frame):
    public, once = (frame.i18n.t(key).rstrip(".") for key in ("telegram_poll_public", "telegram_poll_once"))
    for kinds, name in (({}, "Options"), ({"anonymous": False}, f"Options. {public}"),
                        ({"quiz": True, "once": True}, f"Options. {once}"),
                        ({"once": True, "anonymous": False}, f"Options. {public}. {once}"),
                        ({"once": True, "closed": True}, "Options")):
        dialog, _ = opened(**kinds)
        assert dialog._list.GetName() == name


def test_one_answer_or_several(opened):
    dialog, calls = opened()
    tick(dialog, 0)
    tick(dialog, 2)
    assert ticked(dialog) == [2]
    dialog._on_vote(None)
    assert calls.vote.call_args.args[0] == ["Cleo"]
    dialog, calls = opened(multiple=True)
    tick(dialog, 0)
    tick(dialog, 2)
    dialog._on_vote(None)
    assert calls.vote.call_args.args[0] == ["Anna", "Cleo"]


def test_a_vote_is_reported_and_shown(opened, frame):
    dialog, calls = opened()
    dialog._on_vote(None)
    dialog._on_retract(None)
    assert said(frame) == [frame.i18n.t("telegram_poll_choose"), frame.i18n.t("telegram_poll_not_voted")]
    assert not calls.vote.called
    frame.output.reset_mock()
    tick(dialog, 1)
    dialog._on_vote(None)
    dialog._on_vote(None)
    assert calls.vote.call_count == 1  # The first is still on its way.
    voted = replace(POLL, voters=1, options=(
        PollOption("Anna", 0), PollOption("Bob", 1, 100, True), PollOption("Cleo", 0)))
    done = calls.vote.call_args.args[1]
    done(voted)
    assert rows(dialog) == ["Anna, 0 votes (0%)", "Bob, 1 vote (100%)", "Cleo, 0 votes (0%)"]
    assert said(frame) == [frame.i18n.t("poll_vote_sending"), frame.i18n.t("poll_vote_sent")]
    dialog._on_retract(None)
    assert calls.vote.call_args.args[0] == []
    calls.vote.call_args.args[1](None)
    assert said(frame)[-1] == frame.i18n.t("poll_vote_failed") and ticked(dialog) == [1]


def test_news_of_the_poll_leave_the_ticks_and_the_cursor(opened):
    dialog, _ = opened()
    tick(dialog, 2)
    dialog._list.Select(1)
    dialog._details.SetInsertionPoint(3)
    dialog.show(replace(POLL, voters=9, options=(PollOption("Anna", 0), PollOption("Bob", 9, 100), PollOption("Cleo", 0))))
    assert rows(dialog)[1] == "Bob, 9 votes (100%)" and ticked(dialog) == [2]
    assert dialog._list.GetFirstSelected() == 1 and dialog._details.GetInsertionPoint() == 3
    dialog.show(replace(POLL, options=(PollOption("Dora", None, 0, True), *POLL.options)))
    assert rows(dialog) == ["Anna", "Bob", "Cleo", "Dora"] and ticked(dialog) == [2]
    dialog.show(replace(POLL, options=POLL.options[1:]))
    assert rows(dialog) == ["Bob", "Cleo"] and ticked(dialog) == [1] and dialog._list.GetFirstSelected() == 0
    dialog._list.Select(1)
    dialog.show(replace(POLL, options=POLL.options[:2]))
    assert rows(dialog) == ["Bob", "Anna"] and not ticked(dialog) and dialog._list.GetFirstSelected() == 0


def test_the_row_being_read_is_not_rewritten_by_the_votes_of_others(opened):
    dialog, calls = opened()
    dialog._list.HasFocus = dialog._details.HasFocus = lambda: True
    dialog._list.Focus(1)
    details = dialog._details.GetValue()
    busy = replace(POLL, voters=9, options=(PollOption("Anna", 3, 33), PollOption("Bob", 6, 67), PollOption("Cleo", 0)))
    dialog.show(busy)
    assert rows(dialog) == ["Anna, 3 votes (33%)", "Bob", "Cleo, 0 votes (0%)"]
    assert dialog._details.GetValue() == details
    dialog._list.Focus(0)
    dialog.show(busy)
    assert rows(dialog)[1] == "Bob, 6 votes (67%)"


def test_a_vote_that_the_poll_no_longer_takes_says_why_and_keeps_the_ticks(opened, frame):
    dialog, calls = opened()
    tick(dialog, 1)
    dialog._on_vote(None)
    calls.vote.call_args.args[1](replace(POLL, options=POLL.options[1:]), "telegram_poll_changed")
    assert said(frame) == [frame.i18n.t("telegram_poll_changed")]
    assert rows(dialog) == ["Bob", "Cleo"] and ticked(dialog) == [0]
    dialog._on_vote(None)
    assert calls.vote.call_args.args[0] == ["Bob"]


def test_where_one_cannot_vote_the_ticks_stay_and_it_says_why(opened, frame):
    dialog, calls = opened(closed=True, options=(PollOption("Anna", 1, 100, True), PollOption("Bob", 0)))
    closed = frame.i18n.t("telegram_poll_closed")
    assert dialog._status.GetLabel() == closed and not frame.output.called
    tick(dialog, 1)
    dialog._on_vote(None)
    dialog._on_retract(None)
    assert said(frame) == [closed] * 3 and ticked(dialog) == [0] and not calls.vote.called


def test_the_votes_of_others(opened, frame):
    dialog, calls = opened(anonymous=False)
    dialog._on_voters(None)
    assert said(frame) == [frame.i18n.t("telegram_poll_votes_hidden")] and not calls.show_voters.called
    dialog.show(replace(POLL, anonymous=False, can_list_voters=True))
    dialog._on_voters(None)
    calls.show_voters.assert_called_once_with(dialog, dialog._poll)
