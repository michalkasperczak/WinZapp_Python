"""Reporting to Telegram's moderators: reportChat asks one thing after another,
and nothing is sent unasked. No windows."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import telegram.panel_receipts as panel_receipts
from telegram import panel_report
from telegram.models import MessagePreview
from telegram.panel_receipts import TelegramReceiptsMixin
from tests.locales import registered_locale_codes
from tests.mnemonics import load_strings, mnemonic
from tests.test_telegram_block import (ANNA, BOT, ME, Desk, add_private, called_after, key, make_people,
                                       open_window, window)
from tests.test_telegram_channels import CHANNEL, GROUP, add_supergroup

TEXTS = {"telegram_report_confirm": "report {name}?", "telegram_report_spam_confirm": "{name} spam?",
         "telegram_report_message_confirm": "report a message of {name}?",
         "telegram_report_reason_line": "because: {reason}", "telegram_report_comment_line": "says: {comment}"}
SENT, CANCELLED, FAILED = "telegram_reported", "telegram_report_cancelled", "telegram_action_failed"
SPAM_BAR = {"@type": "chatActionBarReportAddBlock"}


def options(*texts, title="Why?"):
    return {"@type": "reportChatResultOptionRequired", "title": title,
            "options": [{"@type": "reportOption", "id": f"id {text}", "text": text} for text in texts]}


def comment(*, optional):
    return {"@type": "reportChatResultTextRequired", "option_id": "id text", "is_optional": optional}


OK = {"@type": "reportChatResultOk"}


class Reporting(Desk):
    """*picks* are what the user chooses in turn, None for Escape; *yes* the
    answers to the questions asked before each step."""

    def __init__(self, service, monkeypatch, chat_id):
        super().__init__(service, chat_id)
        self.i18n = SimpleNamespace(t=lambda name: TEXTS.get(name, name), language="en-US")
        self.main_window.i18n, self.main_window.self_reference_label = self.i18n, lambda: "You"
        self.window, self.on_top = object(), True
        self.picks, self.yes, self.shown, self.questions = [], [], [], []
        self.done = Mock()
        monkeypatch.setattr(panel_report, "choose", self.choose)
        monkeypatch.setattr(panel_report, "confirm", self.confirm)
        monkeypatch.setattr(panel_report, "is_on_top", lambda window: self.on_top)
        self._text_answer = Mock()

    def choose(self, parent, title, label, choices, *, results_first):
        assert parent is self.window and results_first
        self.shown.append((title, [choice.label for choice in choices]))
        pick = self.picks.pop(0)
        return [choice.value for choice in choices if choice.label == pick]

    def confirm(self, parent, question, title):
        assert title == "telegram_report_title" and parent is self.window
        self.questions.append(question)
        return self.yes.pop(0)

    def report(self, user_id=BOT, name="Weather", message=None):
        self._report_person(user_id, name, message, self.window, self.done)

    def requests(self):
        return [(sent["option_id"], sent["message_ids"], sent["text"]) for sent in self.sent("reportChat")]


@pytest.fixture
def service():
    return make_people()


@pytest.fixture
def bot(service, monkeypatch):
    add_private(service, BOT, can_be_reported=True)
    return Reporting(service, monkeypatch, BOT)


def test_every_step_names_what_is_reported_and_why_before_it_is_sent(bot):
    bot.report()
    assert bot.requests() == [("", [], "")] and bot.sent("reportChat")[0]["chat_id"] == BOT
    assert bot.questions == [] and bot.said == ["loading"]  # the first request only asks for the reasons
    bot.picks, bot.yes = ["Scam"], [True]
    bot.answer("reportChat", **options("Violence", "Scam"))
    assert bot.shown == [("Why?", ["Violence", "Scam"])]
    assert bot.questions == ["report Weather?\nbecause: Scam"]
    bot.picks, bot.yes = ["Phishing"], [True]
    bot.answer("reportChat", **options("Phishing", "Other", title=""))
    assert bot.shown[-1][0] == "telegram_report_title"
    bot._text_answer.return_value, bot.yes = " It asked for my code. ", [True]
    bot.answer("reportChat", **comment(optional=True))
    assert bot._text_answer.call_args.args == ("telegram_report_title", "telegram_report_comment_optional")
    assert bot._text_answer.call_args.kwargs == {"parent": bot.window, "limit": 1024}
    assert bot.questions[-1] == "report Weather?\nbecause: Scam, Phishing\nsays: It asked for my code."
    assert bot.requests() == [("", [], ""), ("id Scam", [], ""), ("id Phishing", [], ""),
                              ("id text", [], "It asked for my code.")]
    assert bot.statuses == []
    bot.answer("reportChat", **OK)
    assert bot.statuses == [(SENT, None)]
    bot.done.assert_called_once_with()


@pytest.mark.parametrize("pick, yes", [(None, True), ("Scam", False)])
def test_a_reason_not_chosen_or_not_confirmed_is_not_sent(bot, pick, yes):
    bot.report()
    bot.picks, bot.yes = [pick], [yes]
    bot.answer("reportChat", **options("Scam"))
    assert len(bot.requests()) == 1 and bot.statuses == [(CANCELLED, None)]
    bot.done.assert_not_called()


@pytest.mark.parametrize("text, yes", [(None, True), ("Because", False)])
def test_a_comment_not_written_or_not_confirmed_is_not_sent(bot, text, yes):
    bot.report()
    bot._text_answer.return_value, bot.yes = text, [yes]
    bot.answer("reportChat", **comment(optional=True))
    assert len(bot.requests()) == 1 and bot.statuses == [(CANCELLED, None)]


def test_a_comment_may_be_left_out_only_where_telegram_lets_it(bot):
    bot.report()
    bot._text_answer.return_value, bot.yes = "", [True]
    bot.answer("reportChat", **comment(optional=True))
    assert bot.questions == ["report Weather?"] and bot.requests()[-1] == ("id text", [], "")
    bot._text_answer.side_effect, bot.yes = [" ", "Because"], [True]
    bot.answer("reportChat", **comment(optional=False))
    assert bot._text_answer.call_args.args[1] == "telegram_report_comment"
    assert bot.statuses == [("telegram_report_comment_needed", None)]
    assert bot.requests()[-1] == ("id text", [], "Because")


def test_a_failure_or_an_unknown_answer_is_said(bot):
    bot.report()
    bot.refuse("reportChat")
    bot.report()
    bot.answer("reportChat", **{"@type": "reportChatResultNew"})
    assert bot.statuses == [(FAILED, None)] * 2


@pytest.mark.parametrize("answer", [options("Scam"), comment(optional=True)])
def test_an_answer_once_the_window_is_not_on_top_opens_nothing_and_says_so(bot, answer):
    bot.report()
    bot.on_top = False  # closed, or another window is over it
    bot.answer("reportChat", **answer)
    assert bot.shown == bot.questions == [] and bot.statuses == [(CANCELLED, None)]
    bot._text_answer.assert_not_called()


def test_a_report_accepted_after_the_window_was_closed_is_still_said(bot):
    bot.report()
    bot.on_top = False
    bot.answer("reportChat", **OK)
    assert bot.statuses == [(SENT, None)]


def test_an_account_closed_under_the_question_reports_nothing(bot):
    bot.report()
    bot.yes = [True]

    def closed(*args, **kwargs):
        bot._service = None
        return [{"id": "x", "text": "Scam"}]

    panel_report.choose = closed
    service = bot._service
    bot.answer("reportChat", **options("Scam"))
    assert len([sent for sent in service.transport.sent if sent["@type"] == "reportChat"]) == 1
    assert bot.statuses == []


# A stranger who wrote first: there the first request already is the report

@pytest.mark.parametrize("yes", [False, True])
def test_spam_is_reported_only_after_asking(service, monkeypatch, yes):
    add_private(service, ANNA)
    panel = Reporting(service, monkeypatch, ANNA)
    service.process({"@type": "updateChatActionBar", "chat_id": ANNA, "action_bar": SPAM_BAR})
    panel.yes = [yes]
    panel.report(ANNA, "Anna")
    assert panel.questions == ["Anna spam?"] and panel.requests() == ([("", [], "")] if yes else [])
    assert panel.said == []  # no reasons to wait for
    if yes:
        panel.answer("reportChat", **OK)
        assert panel.statuses == [(SENT, None)]


@pytest.mark.parametrize("chat, how", [
    ({}, ""), ({"action_bar": {"@type": "chatActionBarAddContact"}}, ""), ({"action_bar": SPAM_BAR}, "spam"),
    ({"action_bar": {"@type": "chatActionBarReportSpam"}}, "spam"),
    ({"can_be_reported": True}, "reasons"), ({"can_be_reported": True, "action_bar": SPAM_BAR}, "spam"),
    # That report would be about who sent the invitation.
    ({"can_be_reported": True, "action_bar": {"@type": "chatActionBarBotInvite"}}, "")])
def test_what_telegram_lets_one_report(service, monkeypatch, chat, how):
    add_private(service, BOT, **chat)
    assert Reporting(service, monkeypatch, BOT)._how_to_report(BOT) == how


def test_the_window_about_a_person_offers_a_report_where_there_is_one(service, window):
    add_private(service, ANNA, action_bar=SPAM_BAR)
    panel = Desk(service)
    panel._report_person = Mock()

    def play(shown):
        shown.press("report")
        (user_id, name, message, parent, done), _ = panel._report_person.call_args
        assert (user_id, name, message, parent) == (ANNA, "Anna", None, shown)
        service.process({"@type": "updateChatActionBar", "chat_id": ANNA, "action_bar": None})
        done()
        assert not shown.shown["report"]

    assert open_window(panel, play).shown["block"]


def test_a_right_to_report_lost_meanwhile_is_said(service, monkeypatch):
    add_private(service, ANNA)
    panel = Reporting(service, monkeypatch, ANNA)
    panel.report(ANNA, "Anna")
    assert panel.requests() == [] and panel.statuses == [("telegram_command_unavailable_here", None)]
    panel.done.assert_called_once_with()


# Messages

def group_message(**fields):
    fields = {"sender_id": ANNA, **fields}
    return MessagePreview(key(GROUP), 21, "Buy now", 0, fields.pop("outgoing", False), "messageText", True, **fields)


@pytest.fixture
def group(service, monkeypatch):
    add_supergroup(service, GROUP, channel=False)
    panel = Reporting(service, monkeypatch, GROUP)
    panel.message, panel.properties = group_message(), {"can_report_chat": True}
    return panel


def test_the_window_about_a_sender_reports_the_message_it_was_opened_from(group):
    assert group._how_to_report(ANNA, group.message) == "message"
    assert group._how_to_report(ME, group.message) == group._how_to_report(ANNA) == ""
    group.report(ANNA, "Anna", group.message)
    assert group.requests() == [("", [21], "")] and group.sent("reportChat")[0]["chat_id"] == GROUP
    assert group.said == ["loading"]
    group.picks, group.yes = ["Spam"], [True]
    group.answer("reportChat", **options("Spam"))
    assert group.questions == ["report a message of Anna?\nbecause: Spam"]
    assert group.requests()[-1] == ("id Spam", [21], "")


def test_the_window_about_the_sender_of_the_selected_message_gets_that_message(group, window):
    group._report_person = Mock()

    def play(shown):
        shown.press("report")
        assert group._report_person.call_args.args[:3] == (ANNA, "Anna", group.message)

    open_window(group, play, view="messages")
    group._report_person.assert_called_once()
    # From the chat list there is no message to report.
    add_private(group._service, ANNA)
    group._current_chat = group._service.chat(key(ANNA))
    assert not open_window(group).shown["report"]


@pytest.mark.parametrize("message, properties", [
    (group_message(), {}), (group_message(), None), (group_message(outgoing=True), {"can_report_chat": True})])
def test_a_message_telegram_will_not_take_is_not_reported(group, message, properties):
    group.message, group.properties = message, properties
    assert group._how_to_report(ANNA, message) == ""
    group._report_message(message, group.window)
    assert group.requests() == [] and group.statuses == [("telegram_command_unavailable_here", None)]


def test_when_telegram_wants_messages_the_user_is_told_where_to_choose_them(bot):
    bot.report()
    bot.answer("reportChat", **{"@type": "reportChatResultMessagesRequired"})
    assert bot.statuses == [("telegram_report_needs_message", None)]


class Receipts(TelegramReceiptsMixin, Reporting):
    pass


def test_message_info_has_the_button_only_where_the_message_can_be_reported(service, window, monkeypatch):
    plain = Mock()
    monkeypatch.setattr(panel_receipts, "show_profile_text", plain)
    monkeypatch.setattr(panel_receipts, "InfoDialog", window)
    add_supergroup(service, CHANNEL)
    panel = Receipts(service, monkeypatch, CHANNEL)
    message = MessagePreview(key(CHANNEL), 9, "News", 0, False, "messageText", True, sender_id=CHANNEL,
                             sender_is_chat=True)
    panel._open_message_data(message, ["Chat -1001"])
    plain.assert_called_once_with(panel, "message_data", ["Chat -1001"])
    panel.properties = {"can_report_chat": True}

    def play(shown):
        shown.handlers["report"](None)

    window.play = staticmethod(play)
    panel._open_message_data(message, ["Chat -1001"])
    assert window.opened[0].title == "message_data" and list(window.opened[0].buttons) == ["report"]
    assert panel.requests() == [("", [9], "")]


@pytest.mark.parametrize("locale", registered_locale_codes())
@pytest.mark.parametrize("label", ["telegram_report", "telegram_report_message"])
def test_the_buttons_letters_do_not_collide(locale, label):
    strings = load_strings(locale)
    letters = [mnemonic(strings[name]) for name in (label, "close")]
    assert None not in letters and len(set(letters)) == 2
    for name in ("block_contact", "unblock_contact"):  # beside them, without a letter
        assert mnemonic(strings[name]) is None
