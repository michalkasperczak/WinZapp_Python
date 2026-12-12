"""Telegram polls: what is known of them, their row, and voting. No windows."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram import modal_windows, poll_dialog
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_polls import TelegramPollsMixin, poll_voters
from telegram.polls import option_order, option_text, poll_details, poll_from_td, poll_row, vote_refusal, vote_result
from telegram.presentation import message_label
from ui.dialogs import poll_voters_dialog

KEY = ChatKey("telegram", "test", 42)
TEXTS = {"poll_row_question": "Poll: {name}", "poll_row_options": "{question}. Options: {options}",
         "poll_option_votes": "{name}, {count} votes", "poll_option_vote_one": "{name}, {count} vote",
         "poll_option_votes_percent": "{name}, {count} votes ({percent}%)",
         "poll_option_vote_one_percent": "{name}, {count} vote ({percent}%)",
         "telegram_poll_voters": "voted {count}", "telegram_poll_until": "until {date}",
         "telegram_poll_wrong": "wrong, {answer}", "telegram_poll_explanation": "because {text}"}
I18N = SimpleNamespace(t=lambda key: TEXTS.get(key, key))


def formatted(text):
    return {"@type": "formattedText", "text": text, "entities": []}


def content(votes=(0, 0, 0), chosen=(), **fields):
    names = ("Anna", "Bob", "Cleo")
    total = fields.pop("total_voter_count", sum(votes))
    poll = {"question": formatted("Who?"), "options": [
        {"id": name[0].lower(), "text": formatted(name), "voter_count": count,
         "vote_percentage": 100 * count // max(1, sum(votes)), "is_chosen": index in chosen} for index, (name, count) in enumerate(zip(names, votes))],
        "total_voter_count": total, "can_get_voters": False, "can_see_results": False, "is_anonymous": True,
        "allows_multiple_answers": False, "allows_revoting": True, "option_order": [],
        "type": {"@type": "pollTypeRegular"}, "close_date": 0, "is_closed": False, "vote_restriction_reason": None}
    return {"@type": "messagePoll", "poll": {**poll, **fields}, "description": formatted("")}


def poll(*args, **fields):
    return poll_from_td(content(*args, **fields))


def quiz(correct=(), explanation="", **fields):
    return poll(type={"@type": "pollTypeQuiz", "correct_option_ids": list(correct),
                      "explanation": formatted(explanation)}, **fields)


def test_only_a_poll_is_one():
    assert poll_from_td({"@type": "messageText", "text": formatted("Hello")}) is None


def test_the_row_gives_the_question_and_every_option():
    assert poll_row(I18N, poll(total_voter_count=7)) == "Poll: Who?. Options: Anna; Bob; Cleo"


def test_votes_are_said_only_when_telegram_shows_them():
    shown = poll(votes=(1, 4, 0), chosen=(1,), can_see_results=True)
    assert poll_row(I18N, shown) == "Poll: Who?. Options: Bob, 4 votes; Anna, 1 vote; Cleo, 0 votes"
    assert poll_row(I18N, shown, counts=False) == "Poll: Who?. Options: Bob; Anna; Cleo"
    assert option_text(I18N, shown, 1) == "Bob, 4 votes (80%)"
    # Somebody voted, yet no option has votes: they are only not shown.
    assert poll(total_voter_count=7, can_see_results=True).options[0].votes is None
    assert poll(votes=(1, 4, 0)).options[0].votes is None
    assert poll(can_see_results=True).options[0].votes == 0


def test_the_options_stand_as_telegram_has_them_until_there_are_votes():
    assert option_order(poll(option_order=[2, 0, 1])) == [2, 0, 1]
    assert option_order(poll(option_order=[2, 2, 9])) == [0, 1, 2]
    assert option_order(poll(votes=(1, 4, 1), can_see_results=True, option_order=[2, 0, 1])) == [1, 2, 0]


@pytest.mark.parametrize("fields, refusal", [
    ({}, ""),
    ({"chosen": (0,)}, ""),  # It may be changed.
    ({"chosen": (0,), "allows_revoting": False}, "telegram_poll_once"),
    ({"allows_revoting": False}, ""),
    ({"is_closed": True}, "telegram_poll_closed"),
    ({"vote_restriction_reason": {"@type": "pollVoteRestrictionReasonClosed"}}, "telegram_poll_closed"),
    ({"vote_restriction_reason": {"@type": "pollVoteRestrictionReasonMembershipRequired"}}, "telegram_poll_members"),
    ({"vote_restriction_reason": {"@type": "pollVoteRestrictionReasonScheduled"}}, "telegram_poll_no_vote"),
])
def test_why_one_cannot_vote(fields, refusal):
    assert vote_refusal(poll(**fields)) == refusal


def test_a_quiz_is_answered_once():
    assert not vote_refusal(quiz())
    assert vote_refusal(quiz(chosen=(0,))) == "telegram_poll_once"


def test_what_the_window_says_about_a_poll():
    assert poll_details(I18N, poll(), "tomorrow").split("\n") == [
        "Who?", "telegram_poll_anonymous", "poll_allows_one", "voted 0", "until tomorrow"]
    assert poll_details(I18N, poll(is_closed=True, allows_multiple_answers=True, is_anonymous=False), "yesterday"
                        ).split("\n") == [
        "Who?", "telegram_poll_public", "poll_allows_several", "voted 0", "telegram_poll_closed"]
    answered = quiz((1,), "Bob did", votes=(3, 1, 0), chosen=(0,), can_see_results=True)
    assert poll_details(I18N, answered).split("\n") == [
        "Who?", "telegram_poll_quiz", "telegram_poll_anonymous", "poll_allows_one", "voted 4", "telegram_poll_once",
        "because Bob did"]
    assert option_text(I18N, answered, 1) == "Bob, 1 vote (25%), telegram_poll_correct"
    assert "telegram_poll_once" in poll_details(I18N, quiz())  # Before voting too.


def test_what_is_said_after_voting():
    assert vote_result(I18N, poll(chosen=(1,)), ["b"]) == "poll_vote_sent"
    assert vote_result(I18N, poll(), []) == "telegram_poll_retracted"
    assert vote_result(I18N, quiz((1,), chosen=(1,)), ["b"]) == "telegram_poll_right"
    assert vote_result(I18N, quiz((1, 2), chosen=(0,)), ["a"]) == "wrong, Bob, Cleo"
    assert vote_result(I18N, quiz(), ["a"]) == "poll_vote_sent"  # Telegram did not tell.


def test_a_row_of_a_chat_reads_the_whole_poll_and_in_a_channel_no_counts():
    raw = {"chat_id": 42, "id": 10, "content": content(votes=(1, 4, 0), can_see_results=True)}
    message = message_from_td(raw, "test")
    panel = SimpleNamespace(i18n=I18N, _service=None, main_window=SimpleNamespace(
        i18n=I18N, settings={}, self_reference_label=lambda: "You"))
    chat = ChatPreview(KEY, "Anna", "", 0, 0, True, "chatTypePrivate")
    assert "Options: Bob, 4 votes; Anna, 1 vote; Cleo, 0 votes" in message_label(panel, chat, message)
    channel = replace(chat, kind="chatTypeSupergroup", is_channel=True)
    assert "Options: Bob; Anna; Cleo" in message_label(panel, channel, message)


def user(number):
    return {"@type": "messageSenderUser", "user_id": number}


def test_everyone_s_votes_are_gathered_page_by_page():
    pages = {(0, 0): [1, 2], (0, 2): [3], (1, 0): [3]}
    asked = []

    def request(option_id, offset, limit):
        asked.append((option_id, offset))
        future = Future()
        future.set_result({"total_count": 3 if option_id == 0 else 1, "voters": [
            {"voter_id": user(number)} for number in pages[option_id, offset]]})
        return future

    shown = poll(votes=(3, 1, 0), can_see_results=True, allows_multiple_answers=True)
    result = poll_voters(request, shown, own_user_id=3)
    assert asked == [(0, 0), (0, 2), (1, 0)]  # Nobody voted for the third.
    assert [(vote["sender"]["user_id"], vote["mine"], vote["localIds"]) for vote in result["voters"]] == [
        (1, False, [0]), (2, False, [0]), (3, True, [0, 1])]
    assert result["options"][1] == {"localId": 1, "name": "Bob"}


class Dialog:
    """The poll's window; *steps* run while it is open."""

    steps = ()

    def __init__(self, panel, poll, vote, reload, show_voters):
        self.poll, self.vote, self.reload, self.show_voters = poll, vote, reload, show_voters
        self.done, self.problems = [], []

    def ended(self, poll, problem=""):
        self.done.append(poll)
        self.problems.append(problem)

    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: False

    def ShowModal(self):
        type(self).last = self
        for step in self.steps:
            step(self)


class Panel(TelegramPollsMixin, TelegramOperationsMixin):
    def __init__(self):
        self.requests, self.futures = [], []
        self.i18n = I18N
        self.main_window = SimpleNamespace(output=Mock())
        self.messages_list = SimpleNamespace(IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: True,
                                             HasFocus=lambda: False, SetFocus=Mock())
        self._service = SimpleNamespace(message_action=self.request, own_user_id=3, member_name=lambda sender: "Ola")

    def request(self, key, message_id, operation, **fields):
        assert (key, message_id) == (KEY, 10)
        self.requests.append((operation, fields))
        self.futures.append(Future())
        return self.futures[-1]

    _selection_is = lambda self, view, key, message_id=None: True
    IsBeingDeleted = lambda self: False


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(poll_dialog, "TelegramPollDialog", Dialog)
    monkeypatch.setattr(Dialog, "steps", ())
    monkeypatch.setattr(wx, "GetApp", lambda: None)
    monkeypatch.setattr(wx, "CallAfter", lambda call, *args: call(*args))
    yield Panel()
    assert not modal_windows.any_open()


def message(**fields):
    return message_from_td({"chat_id": 42, "id": 10, "content": content(**fields)}, "test")


def test_a_vote_is_cast_and_the_poll_read_anew(panel):
    def run(dialog):
        dialog.vote(["b"], dialog.ended)
        assert panel.requests == [("getMessage", {})]
        panel.futures[0].set_result({"content": content()})
        assert panel.requests[1:] == [("setPollAnswer", {"option_ids": [1]})] and not dialog.done
        panel.futures[1].set_result({"@type": "ok"})
        assert panel.requests[2:] == [("getMessage", {})]
        panel.futures[2].set_result({"content": content(votes=(0, 1, 0), chosen=(1,), can_see_results=True)})
        assert [done.answered for done in dialog.done] == [True] and dialog.problems == [""]

    Dialog.steps = (run,)
    panel._open_poll(message())
    panel.messages_list.SetFocus.assert_called_once_with()


def changed(**fields):
    """The poll once its first option has been deleted and another added."""
    raw = content(**fields)
    raw["poll"]["options"] = [*raw["poll"]["options"][1:], {"id": "d", "text": formatted("Dora")}]
    return {"content": raw}


@pytest.mark.parametrize("answers, numbers", [(["b"], [0]), (["c", "b"], [0, 1]), ([], [])])
def test_a_vote_goes_to_the_option_the_user_chose_wherever_it_now_stands(panel, answers, numbers):
    def run(dialog):
        dialog.vote(answers, dialog.ended)
        panel.futures[0].set_result(changed())
        assert panel.requests[1:] == [("setPollAnswer", {"option_ids": numbers})]

    Dialog.steps = (run,)
    panel._open_poll(message())


@pytest.mark.parametrize("answers, fields, problem", [
    (["a"], {}, "telegram_poll_changed"), (["a", "b"], {}, "telegram_poll_changed"),
    (["b"], {"is_closed": True}, "telegram_poll_closed")])
def test_a_vote_that_can_no_longer_be_cast_is_not(panel, answers, fields, problem):
    def run(dialog):
        dialog.vote(answers, dialog.ended)
        panel.futures[0].set_result(changed(**fields))

    Dialog.steps = (run,)
    panel._open_poll(message())
    assert len(panel.requests) == 1 and Dialog.last.problems == [problem]
    assert [option.key for option in Dialog.last.done[0].options] == ["b", "c", "d"]


@pytest.mark.parametrize("fails", [0, 1, 2])
def test_a_vote_that_fails_or_cannot_be_read_back(panel, fails):
    def run(dialog):
        dialog.vote(["b"], dialog.ended)
        for index in range(fails):
            panel.futures[index].set_result({"content": content()})
        panel.futures[fails].set_exception(RuntimeError())

    Dialog.steps = (run,)
    panel._open_poll(message())
    assert Dialog.last.done == ([None] if fails < 2 else [Dialog.last.poll])


def test_what_comes_once_the_window_is_closed_is_dropped(panel):
    shown = []
    Dialog.steps = (lambda dialog: dialog.vote(["a"], dialog.ended), lambda dialog: dialog.reload(shown.append))
    panel._open_poll(message())
    for future in panel.futures:
        future.set_result({"content": content()})
    assert not Dialog.last.done and not shown and len(panel.requests) == 2


def test_the_votes_open_in_whatsapp_s_window_of_votes(panel, monkeypatch):
    class Voters:
        def __init__(self, parent, window, message, name_of):
            self.window, self.name_of = window, name_of

        __enter__ = lambda self: self
        __exit__ = lambda self, *exc: False

        def ShowModal(self):
            panel.futures_answer = Future()
            panel.futures_answer.set_result({"total_count": 1, "voters": [{"voter_id": user(3)}]})
            panel._service.message_action = lambda *args, **fields: panel.futures_answer
            data = self.window.fetch_poll_voters({})
            assert [vote["mine"] for vote in data["voters"]] == [True]
            assert self.name_of(user(8)) == "Ola"

    monkeypatch.setattr(poll_voters_dialog, "PollVotersDialog", Voters)
    Dialog.steps = (lambda dialog: dialog.show_voters(dialog, dialog.poll),)
    panel._open_poll(message(votes=(1, 0, 0), can_see_results=True, can_get_voters=True, is_anonymous=False))


def test_a_message_without_a_poll_opens_nothing(panel, monkeypatch):
    monkeypatch.setattr(poll_dialog, "TelegramPollDialog", Mock(side_effect=AssertionError))
    panel._open_poll(message_from_td({"chat_id": 42, "id": 10, "content": {"@type": "messageText"}}, "test"))
