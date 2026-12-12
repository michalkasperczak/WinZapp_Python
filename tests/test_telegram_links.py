"""Telegram's own links open in WinZapp. No windows."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram import panel_content, panel_links
from telegram.models import ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_content import TelegramContentMixin, message_content_choices, openable_url
from telegram.panel_groups import TelegramGroupsMixin
from telegram.panel_links import is_telegram_link
from telegram.panel_operations import TelegramOperationsMixin

HERE = ChatPreview(ChatKey("telegram", "test", 42), "Anna", "", 0, 0, True, "chatTypePrivate")
THERE = ChatPreview(ChatKey("telegram", "test", -100), "News", "", 0, 0, True, "chatTypeSupergroup", is_channel=True)
FORUM = replace(THERE, is_channel=False, is_forum=True)
TOPIC = replace(FORUM, key=replace(FORUM.key, topic_id=7))


class Panel(TelegramContentMixin, TelegramGroupsMixin, TelegramOperationsMixin):
    """Requests are answered by hand, by name."""

    account_id = "test"

    def __init__(self):
        self.said, self.asked, self.statuses = [], {}, []
        self.busy, self.shown = False, True
        self.i18n = SimpleNamespace(t=str)
        self.main_window = SimpleNamespace(output=lambda text, **options: self.said.append(text))
        self._current_chat = HERE
        self.known = {HERE.key: HERE}
        self._service = SimpleNamespace(
            request=lambda payload: self.ask(payload.pop("@type"), payload), chat=self.known.get,
            chat_action=lambda key, operation, **fields: self.ask(operation, {"key": key, **fields}),
            remember_chat=lambda raw: raw.get("chat"))
        self._open_chat_preview, self._send_bot_start = Mock(), Mock()
        self._open_saved_messages, self._load_one_topic = Mock(), Mock()

    def ask(self, operation, fields):
        self.asked[operation] = fields, Future()
        return self.asked[operation][1]

    def answer(self, operation, result=None):
        self.asked.pop(operation)[1].set_result(result or {})

    def refuse(self, operation):
        self.asked.pop(operation)[1].set_exception(RuntimeError())

    def follow(self, address, kind=None, **link):
        self._open_telegram_link(address)
        assert self.asked["getInternalLinkType"][0] == {"link": address}
        if kind:
            self.answer("getInternalLinkType", {"@type": f"internalLinkType{kind}", **link})

    _set_status = lambda self, key, announce=True: self.statuses.append(key)
    _can_open_group_dialog = lambda self: self.shown and self._service is not None
    _voice_pending = lambda self: self.busy
    _voice_busy_status = lambda self: "recording_in_progress"
    IsBeingDeleted = lambda self: False


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda call, *args: call(*args))
    later, opened = [], []
    monkeypatch.setattr(wx, "CallLater", lambda delay, call: later.append(call))
    monkeypatch.setattr(panel_content.os, "startfile", opened.append)
    panel = Panel()
    panel.later, panel.opened = later, opened
    return panel


@pytest.mark.parametrize("url, own", [
    ("https://t.me/news", True), ("https://T.ME/news/5", True), ("http://telegram.me/news", True),
    ("https://anna.t.me/", True), ("https://www.t.me/news", True), ("tg://resolve?domain=news", True),
    ("https://t.me.evil.test/news", False), ("https://evil.test/t.me/news", False), ("https://notme.t.test/", False),
])
def test_which_links_are_telegram_s(url, own):
    assert is_telegram_link(url) is own and openable_url(url) == url


def test_a_tg_link_of_a_message_can_be_opened():
    message = MessagePreview(HERE.key, 10, "", 0, False, "messageText", True, links=("tg://resolve?domain=news",))
    assert message_content_choices(HERE, message) == (("tg://resolve?domain=news",), False)
    for bad in ("tg:resolve?domain=news", "tg://", "ton://transfer/x"):
        assert openable_url(bad) == ""


def test_a_public_chat_opens_here(panel):
    panel.follow("https://t.me/news", "PublicChat", chat_username="news")
    assert panel.asked["searchPublicChat"][0] == {"username": "news"}
    panel.answer("searchPublicChat", {"chat": THERE})
    panel._open_chat_preview.assert_called_once_with(THERE)
    assert not panel.opened and not panel.statuses


@pytest.mark.parametrize("kind", ["Theme", "VideoChat", "WebApp", "UnknownDeepLink"])
def test_what_cannot_be_opened_here_goes_to_the_browser(panel, kind):
    panel.follow("https://t.me/x/y", kind)
    assert panel.opened == ["https://t.me/x/y"] and not panel.asked
    panel.follow("tg://x", kind)  # No browser knows these.
    assert len(panel.opened) == 1 and panel.statuses == ["telegram_link_unsupported"]


def test_a_link_telegram_does_not_know_goes_to_the_browser(panel):
    panel.follow("https://t.me/iv?url=x")
    panel.refuse("getInternalLinkType")
    panel.follow("https://t.me/nobody", "PublicChat", chat_username="nobody")
    panel.refuse("searchPublicChat")
    assert panel.opened == ["https://t.me/iv?url=x", "https://t.me/nobody"]
    panel._service = None
    panel._open_telegram_link("https://t.me/news")
    assert panel.opened[2:] == ["https://t.me/news"]


def test_an_answer_that_comes_after_the_user_went_elsewhere_opens_nothing(panel):
    for leave in (lambda: setattr(panel, "_current_chat", THERE), lambda: setattr(panel, "shown", False),
                  lambda: setattr(panel, "busy", True)):
        panel._current_chat, panel.shown, panel.busy = HERE, True, False
        panel.follow("https://t.me/news", "PublicChat", chat_username="news")
        leave()
        panel.answer("searchPublicChat", {"chat": THERE})
        panel.later.pop()()
    panel._open_chat_preview.assert_not_called()
    assert not panel.opened and not panel.said
    panel._open_telegram_link("https://t.me/news")
    assert panel.said == ["recording_in_progress"] and not panel.asked


def test_a_slow_link_says_that_it_is_loading(panel):
    panel.follow("https://t.me/news", "PublicChat", chat_username="news")
    panel.later[-1]()
    assert panel.said == ["loading"]
    panel.answer("searchPublicChat", {"chat": THERE})
    panel.later[-1]()
    assert len(panel.said) == 1


@pytest.mark.parametrize("link", ["tg:join?invite=AbC_1-x", "https://t.me/+AbC_1-x", "https://t.me/joinchat/AbC_1-x"])
def test_an_invitation_asks_before_joining(panel, monkeypatch, link):
    asked = Mock(return_value=wx.NO)
    monkeypatch.setattr(wx, "MessageBox", asked)
    panel.follow("tg://join?invite=AbC_1-x", "ChatInvite", invite_link=link)
    assert panel.asked["checkChatInviteLink"][0] == {"invite_link": "https://t.me/+AbC_1-x"}
    panel.answer("checkChatInviteLink", {"type": {"@type": "inviteLinkChatTypeChannel"}, "title": "News"})
    assert asked.call_count == 1 and asked.call_args.args[2] & wx.NO_DEFAULT and not panel.asked


def test_an_invitation_to_a_chat_of_the_user_opens_it(panel):
    panel.known[THERE.key] = replace(THERE, member_chat=True)
    panel._open_telegram_link("https://t.me/+AbC_1")
    panel.answer("checkChatInviteLink", {"chat_id": -100, "type": {"@type": "inviteLinkChatTypeChannel"}})
    panel._open_chat_preview.assert_called_once_with(panel.known[THERE.key])


@pytest.mark.parametrize("answer, starts", [(wx.NO, 0), (wx.YES, 1)])
def test_a_bot_is_started_only_when_the_user_says_so(panel, monkeypatch, answer, starts):
    bot = replace(THERE, kind="chatTypePrivate", is_channel=False, is_bot=True)
    monkeypatch.setattr(wx, "MessageBox", Mock(return_value=answer))
    panel.follow("https://t.me/a_bot?start=7", "BotStart", bot_username="a_bot", start_parameter="7")
    panel.answer("searchPublicChat", {"chat": bot})
    assert panel._send_bot_start.call_args_list == [((panel._service, bot, "7"),)] * starts
    panel._open_chat_preview.assert_called_once_with(bot)


def test_a_phone_number_and_a_user_s_link_open_a_chat(panel):
    panel.follow("https://t.me/+48123456789", "UserPhoneNumber", phone_number="48123456789")
    assert panel.asked["searchUserByPhoneNumber"][0]["phone_number"] == "48123456789"
    panel.answer("searchUserByPhoneNumber", {"id": 9})
    assert panel.asked.pop("createPrivateChat")[0]["user_id"] == 9
    panel.follow("tg://contact?token=x", "UserToken", token="x")
    panel.answer("searchUserByToken", {"id": 8})
    assert panel.asked["createPrivateChat"][0]["user_id"] == 8
    panel.answer("createPrivateChat", {"chat": THERE})
    panel._open_chat_preview.assert_called_once_with(THERE)


def raw_message(message_id=5, **fields):
    return {"id": message_id, "chat_id": -100, "content": {"@type": "messageText", "text": {"text": "Hi"}}, **fields}


def follow_to_message(panel, **info):
    panel.follow("https://t.me/news/5", "Message", url="tg:resolve?domain=news&post=5")
    assert panel.asked["getMessageLinkInfo"][0] == {"url": "tg:resolve?domain=news&post=5"}
    panel.answer("getMessageLinkInfo", {"chat_id": -100, "topic_id": None, "message": None, **info})


def test_a_message_link_opens_its_chat_there(panel):
    panel._open_chat_at = Mock()
    follow_to_message(panel, message=raw_message())
    assert panel.asked["getChat"][0] == {"key": THERE.key}
    panel.answer("getChat", {"chat": THERE})
    panel._open_chat_at.assert_called_once_with(THERE, message_from_td(raw_message(), "test"))
    panel.known[THERE.key] = THERE
    follow_to_message(panel, message=raw_message())
    assert panel._open_chat_at.call_count == 2 and not panel.statuses


def test_a_link_to_a_message_that_is_not_there_says_so(panel):
    follow_to_message(panel, chat_id=0)
    assert panel.statuses == ["telegram_link_not_available"]
    follow_to_message(panel)
    panel.refuse("getChat")
    assert panel.statuses == ["telegram_link_not_available"] * 2
    panel.known[THERE.key] = THERE
    follow_to_message(panel)
    panel._open_chat_preview.assert_called_once_with(THERE)
    assert len(panel.statuses) == 3


def test_a_message_of_a_topic_opens_in_it(panel):
    panel._open_chat_at = Mock()
    panel.known[FORUM.key] = FORUM
    topic = {"@type": "messageTopicForum", "forum_topic_id": 7}
    follow_to_message(panel, topic_id=topic, message=raw_message(topic_id=topic))
    (key, _, opened, _), _ = panel._load_one_topic.call_args
    assert key == TOPIC.key
    opened(TOPIC)
    chat, message = panel._open_chat_at.call_args.args
    assert chat == TOPIC and message.key == TOPIC.key
    panel.known[TOPIC.key] = TOPIC
    follow_to_message(panel, topic_id=topic)  # A link to the topic itself.
    panel._open_chat_preview.assert_called_once_with(TOPIC)
    assert not panel.statuses


class HistoryPanel(Panel):
    def __init__(self, rows=()):
        super().__init__()
        self._history_ready, self._history_loading, self._history_generation = False, True, 3
        self._pending_message_jump = None
        self.rows, self.focused, self.window = list(rows), [], None
        self.in_list = False
        self.messages_list = SimpleNamespace(HasFocus=lambda: self.in_list,
                                             SetFocus=lambda: setattr(self, "in_list", True))
        self._service.history = lambda key, **window: self.ask("history", window)
        self._open_chat_preview = lambda chat, *, choose_topic, after_open: after_open()

    def _message_row_for(self, message_id):
        return self.rows.index(message_id) if message_id in self.rows else None

    def _switch_history_window(self, messages):
        self.window = self.rows = sorted(message.message_id for message in messages)

    _focus_message_row = lambda self, index: self.focused.append(self.rows[index])
    _history_page = lambda self, future, key: [message_from_td(raw, "test") for raw in future.result()["messages"]]
    _history_is_current = lambda self, key, generation: key == THERE.key and generation == self._history_generation


@pytest.fixture
def history(panel):
    history = HistoryPanel()
    history._open_chat_at(THERE, message_from_td(raw_message(), "test"))
    history._history_ready, history._history_loading = True, False
    return history


def test_the_linked_message_is_focused_once_the_chat_has_loaded(history):
    assert not history.focused and not history.asked
    history.rows = [4, 5, 6]
    history._pending_message_jump()
    assert history.focused == [5] and not history.asked


def test_an_old_linked_message_is_loaded_with_what_is_around_it(history):
    history.rows = [90, 91]
    history._pending_message_jump()
    assert history.asked["history"][0]["before_message_id"] == 5
    history.answer("history", {"messages": [raw_message(4), raw_message(6)]})
    assert history.window == [4, 5, 6] and history.focused == [5]
    history.rows = []
    history._pending_message_jump()
    history.refuse("history")
    assert history.window == [5] and history.focused == [5, 5]


def test_an_old_message_of_the_chat_already_open_is_found_from_a_link_under_the_list(panel):
    history = HistoryPanel([90, 91])
    history._history_ready, history._history_loading = True, False
    assert not history.messages_list.HasFocus()  # The link's own control has it.
    history._open_chat_at(THERE, message_from_td(raw_message(), "test"))
    history.answer("history", {"messages": [raw_message(4), raw_message(6)]})
    assert history.focused == [5]


@pytest.mark.parametrize("left", ["chat", "list"])
def test_the_cursor_is_not_moved_when_the_chat_is_left_meanwhile(history, left):
    history._pending_message_jump()
    if left == "chat":
        history._history_generation += 1
    else:
        history.in_list = False
    history.answer("history", {"messages": [raw_message(4)]})
    assert history.window is None and not history.focused
