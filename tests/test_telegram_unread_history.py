"""A chat with more unread messages than one page holds opens where they begin,
everything after that is reachable going down, and only what was loaded is
marked read. The panel runs on the real service: what TDLib says about the
chat comes after the message itself, and its answers when they come."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram import message_notice, panel_forum, presentation
from telegram.forum_topics import FIRST_PAGE
from telegram.models import ChatKey
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_forum import TelegramForumMixin
from telegram.panel_history import MAX_FILL_PAGES, TelegramHistoryMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_timeline_navigation import TelegramTimelineNavigationMixin
from telegram.service import TelegramService
from tests.test_telegram_cursor_kept import NativeList
from ui.telegram_panel import TelegramPanel

KEY = ChatKey("telegram", "test", 10)
TOPIC = replace(KEY, topic_id=7)
UNREAD = "unread"


class Timer:
    """wx.CallLater, run by tick()."""

    waiting = []

    def __init__(self, delay, handler):
        self.handler = handler
        self.waiting.append(self)

    def Stop(self):
        if self in self.waiting:
            self.waiting.remove(self)

    @classmethod
    def tick(cls):
        for timer in list(cls.waiting):
            timer.Stop()
            timer.handler()


class Server:
    """TDLib behind the real service. It answers when *pump* is called, with
    the messages there were when it was asked."""

    read_unseen = []  # Marked read without having been loaded.

    def __init__(self, total, unread=0, *, topic=False):
        self.key = TOPIC if topic else KEY
        self.ids, self.read = list(range(1, total + 1)), total - unread
        self.outgoing, self.being_sent = set(), set()
        self.newest_page = 50  # How many of the newest ones TDLib has at hand.
        self.fail = lambda request: False
        self.requests, self.viewed, self.waiting = [], [], []
        self.panel = None
        self.service = TelegramService(self, "test", {}, lambda event: self.panel and self.panel._on_event_ui(1, event))
        self.service.message_is_live = lambda date: True
        self.service.process({"@type": "updateSupergroup", "supergroup": {
            "id": 1, "is_forum": topic, "status": {"@type": "chatMemberStatusMember"}}})
        self.service.process({"@type": "updateNewChat", "chat": {
            "id": KEY.chat_id, "title": "Grupa", "type": {"@type": "chatTypeSupergroup", "supergroup_id": 1},
            "positions": [{"list": {"@type": "chatListMain"}, "order": "1"}],
            "permissions": {"can_send_basic_messages": True},
            "last_message": self.raw(total), "unread_count": unread, "last_read_inbox_message_id": self.read}})
        if topic:
            self.service.remember_forum_topics(KEY, [self.topic()])

    def raw(self, message_id):
        item = {"@type": "message", "id": message_id, "chat_id": KEY.chat_id, "date": message_id,
                "is_outgoing": message_id in self.outgoing,
                "content": {"@type": "messageText", "text": {"text": f"text {message_id}"}}}
        if self.key.topic_id:
            item["topic_id"] = {"@type": "messageTopicForum", "forum_topic_id": self.key.topic_id}
        if message_id in self.being_sent:
            item["sending_state"] = {"@type": "messageSendingStatePending"}
        return item

    def unread(self):
        return sum(item > self.read and item not in self.outgoing for item in self.ids)

    def topic(self):
        return {"@type": "forumTopic", "info": {"chat_id": KEY.chat_id, "forum_topic_id": 7, "name": "Temat"},
                "last_message": self.raw(self.ids[-1]), "unread_count": self.unread(),
                "last_read_inbox_message_id": self.read}

    def read_up_to(self, message_id):
        """Read here, or on the user's other device."""
        self.read = max(self.read, message_id)
        if self.key.topic_id:  # It tells nothing of the number of unread ones.
            self.service.process({"@type": "updateForumTopic", "chat_id": KEY.chat_id, "forum_topic_id": 7,
                                  "last_read_inbox_message_id": self.read})
        else:
            self.service.process({"@type": "updateChatReadInbox", "chat_id": KEY.chat_id,
                                  "unread_count": self.unread(), "last_read_inbox_message_id": self.read})

    def arrives(self, count=1, *, outgoing=False, being_sent=False):
        for _ in range(count):
            message_id = self.ids[-1] + 1
            self.ids.append(message_id)
            if outgoing:
                self.outgoing.add(message_id)
            if being_sent:
                self.being_sent.add(message_id)
            self.service.process({"@type": "updateNewMessage", "message": self.raw(message_id)})
            self.service.process({"@type": "updateChatLastMessage", "chat_id": KEY.chat_id,
                                  "last_message": self.raw(message_id)})
            self.read_up_to(0)

    def send(self, payload):
        kind = payload["@type"]
        if "History" in kind:
            assert payload.get("forum_topic_id") == self.key.topic_id
            self.requests.append((payload["from_message_id"], payload["offset"], payload["limit"]))
        elif kind == "viewMessages" and payload["force_read"]:
            self.viewed.append(max(payload["message_ids"]))
            if self.viewed[-1] not in self.panel.ids() and not (
                    self.panel._history_ready and self.panel._history_at_latest):
                self.read_unseen.append(self.viewed[-1])
        self.waiting.append((payload, list(self.ids)))

    def page(self, ids, start, offset, limit):
        if not start:
            return ids[-self.newest_page:]
        older = [item for item in ids if item < start or offset and item == start]
        newer = [item for item in ids if item > start][:max(0, -offset - (start in ids))]
        return (older + newer)[-limit:]

    def answer(self, request, ids):
        match request["@type"]:
            case "getChatHistory" | "getForumTopicHistory":
                page = self.page(ids, request["from_message_id"], request["offset"], request["limit"])
                return {"@type": "messages", "messages": [self.raw(item) for item in reversed(page)]}
            case "getForumTopic":
                return self.topic()
            case "getMessage":
                return self.raw(request["message_id"])
            case "viewMessages":
                self.read_up_to(max(request["message_ids"]))
        return {"@type": "ok"}

    def pump(self, pages=None):
        """Answer, until *pages* of the history have been given."""
        while self.waiting and pages != 0:
            request, ids = self.waiting.pop(0)
            response = {"@type": "error", "code": 500} if self.fail(request) else self.answer(request, ids)
            self.service.process({**response, "@extra": request["@extra"]})
            if pages and "History" in request["@type"]:
                pages -= 1
            assert len(self.requests) < 60, "it asks for ever"

    def settle(self):
        """All the answers, and what waits for a moment after each of them."""
        self.pump()
        while Timer.waiting:
            Timer.tick()
            self.pump()


class Panel(TelegramChatsMixin, TelegramForumMixin, TelegramHistoryMixin, TelegramOperationsMixin,
            TelegramTimelineNavigationMixin):
    _set_message_rows = TelegramPanel._set_message_rows
    _on_event_ui = TelegramPanel._on_event_ui

    def __init__(self, server, *, focus=True):
        self.account_id = "test"
        self._service, server.panel = server.service, self
        self._connection_generation = 1
        self._current_chat = self._reply_to = self._history_refresh_call = None
        self._history_generation = 0
        self._init_chat_view()
        self._init_forum_view()
        self._message_list_mode = "classic"
        self.i18n = SimpleNamespace(t=lambda key: key)
        self.main_window = SimpleNamespace(settings={"user_interface": {"unread_count_separate_row": True}}, i18n=self.i18n, output=Mock(), _window_hidden=False,
                                           _last_activation_time=0, is_user_away=lambda: False)
        self.messages_list = NativeList()
        self.messages_list.HasFocus = lambda: focus
        self.messages_list.SetFocus = Mock()
        self.messages_pane = SimpleNamespace(IsShown=lambda: True)
        self.auth_pane = SimpleNamespace(IsShown=lambda: False)
        self.composer = Mock(GetValue=lambda: "")
        self.reply_status = Mock()
        for name in ("_update_message_actions", "_view_focused_message", "_apply_telegram_auto_translation",
                     "_observe_call_history_change", "_clear_search_after_open", "_refresh_mention_buttons",
                     "_refresh_chat_heading", "_refresh_action_buttons", "_show_pane", "_focus_opened_chat",
                     "_dismiss_telegram_mentions", "_dismiss_inline_bot", "_stop_sending_activity", "_stop_playback",
                     "_hide_find", "_message_notices", "_schedule_unread_badge"):
            setattr(self, name, Mock())
        self._set_status = Mock(side_effect=lambda key, **options: setattr(self, "_status_key", key))
        self._voice_pending = lambda: False
        self._selected_chat = lambda: None
        self._telegram_auto_target = lambda chat: None
        self.typing = ""
        self._activity_text = lambda chat: self.typing
        self.in_front = True
        self._chat_on_screen_in_front = lambda: self.in_front

    def _refresh_chats(self):
        if self._current_chat is not None:
            self._current_chat = self._service.chat(self._current_chat.key)

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True

    def ids(self):
        return [item.message_id for item in self._messages]

    def keys(self):
        return [row.key[0] if row.message is None else row.message.message_id for row in self._message_rows]

    def focused(self):
        return self.keys()[self.messages_list.focused]


@pytest.fixture(autouse=True)
def program(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx, "CallLater", Timer)
    monkeypatch.setattr(Timer, "waiting", [])
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    monkeypatch.setattr(presentation, "message_label", lambda panel, chat, message, quote=None: message.text)
    monkeypatch.setattr(presentation, "unread_count_label", lambda count, t: f"{count} unread")
    monkeypatch.setattr(Server, "read_unseen", [])
    yield
    assert Server.read_unseen == []


def opening(server, **options):
    panel = Panel(server, **options)
    panel._open_chat_preview(server.service.chat(server.key), choose_topic=False)
    return panel


def opened(total, unread, *, topic=False, **options):
    server = Server(total, unread, topic=topic)
    panel = opening(server, **options)
    server.settle()
    return panel, server


@pytest.mark.parametrize("topic", [False, True])
def test_a_chat_with_200_unread_opens_where_they_begin_and_goes_on_to_the_newest(topic):
    server = Server(1000, 200, topic=topic)
    panel = opening(server)
    server.pump(2)
    # The newest page did not go back far enough: it is not shown, nor read.
    assert server.requests[:2] == [(0, 0, 50), (800, -80, 100)]
    at = panel.keys().index(UNREAD)
    assert panel.keys()[at - 1:at + 2] == [800, UNREAD, 801]
    assert panel._message_rows[at].label == "200 unread" and panel.focused() == UNREAD
    assert server.viewed == [879] and not panel._history_at_latest
    panel.messages_list.Focus(at + 3)  # The user already reads on meanwhile.
    server.settle()
    assert panel.ids() == list(range(panel.ids()[0], 1001))  # No gap.
    assert panel.keys().index(UNREAD) == at and panel.focused() == 803
    assert panel._message_rows[at].label == "200 unread"
    assert panel._history_at_latest and server.viewed[-1] == 1000 and server.viewed == sorted(server.viewed)
    assert server.unread() == 0


def test_a_chat_whose_unread_fit_in_the_newest_page_opens_as_before():
    panel, server = opened(1000, 20)
    assert server.requests == [(0, 0, 50)]
    assert panel.keys()[-21] == UNREAD and panel.focused() == UNREAD
    assert server.viewed == [1000] and panel._history_at_latest


def test_a_page_shorter_than_the_unread_is_not_shown_for_all_of_them():
    # TDLib often answers the first request with the newest message alone.
    server = Server(100, 10)
    server.newest_page = 1
    panel = opening(server)
    server.settle()
    assert panel.keys()[-11:] == [UNREAD, *range(91, 101)] and panel.focused() == UNREAD
    assert panel._history_at_latest and server.viewed == [100]


def test_your_own_messages_among_them_do_not_count_as_unread():
    server = Server(200, 100)
    server.outgoing = set(range(120, 161))
    server.read_up_to(0)
    panel = opening(server)
    server.settle()
    assert panel.keys()[panel.keys().index(UNREAD) + 1] == 101
    assert panel.ids()[-1] == 200 and panel._history_at_latest


def test_nothing_read_yet_opens_at_the_newest_messages():
    panel, server = opened(300, 300)
    assert server.requests == [(0, 0, 50)] and panel.ids()[-1] == 300


def test_a_channel_with_thousands_unread_loads_on_only_as_the_user_goes_down():
    panel, server = opened(6000, 5000)
    assert len(server.requests) == 2 and panel.focused() == UNREAD
    assert panel._message_rows[panel.messages_list.focused].label == "5000 unread"
    last = panel.ids()[-1]
    assert server.viewed == [last] and last < 1100
    panel.messages_list.Focus(len(panel.keys()) - 1)
    assert panel._load_newer_history(step_forward=True)  # Down on the last row.
    server.settle()
    assert panel.focused() == last + 1 and panel.ids()[-1] == last + 98
    assert server.viewed == [last, last + 98] and len(server.requests) == 3


def test_thousands_read_on_another_device_do_not_all_load_when_something_arrives():
    panel, server = opened(6000, 5000)
    asked = len(server.requests)
    server.read_up_to(6000)
    server.settle()
    assert panel._current_chat.unread_count == 0
    for _ in range(3):
        server.arrives()
        server.settle()
    assert len(server.requests) == asked


def test_only_a_few_pages_load_by_themselves_however_few_unread_they_hold():
    server = Server(3000, 2000)
    server.outgoing = set(range(1100, 2900))  # Written on another device: 200 unread among them.
    server.read_up_to(0)
    panel = opening(server)
    server.settle()
    asked = len(server.requests)
    assert asked == 2 + MAX_FILL_PAGES and not panel._history_at_latest
    server.arrives()
    server.settle()
    assert len(server.requests) == asked
    panel._load_newer_history(step_forward=True)
    server.settle()
    assert len(server.requests) == asked + 1


def test_a_page_with_nothing_further_is_not_asked_for_again():
    server = Server(1000, 200)
    server.being_sent = server.outgoing = {880}
    page = server.page
    server.page = lambda ids, start, *window: [880] if start == 879 else page(ids, start, *window)
    panel = opening(server)
    server.settle()
    assert len(server.requests) == 3 and not panel._history_at_latest


def test_what_arrives_before_the_unread_are_loaded_is_not_read_over_their_heads():
    panel, server = opened(6000, 5000)
    viewed = list(server.viewed)
    server.arrives()
    server.settle()
    assert server.viewed == viewed and 6001 not in panel.ids()
    # At the end of the list a reply is read at once, as before.
    panel, server = opened(1000, 200)
    server.arrives()
    assert server.viewed[-1] == 1001
    server.settle()
    assert panel.ids()[-1] == 1001 and panel._history_at_latest


@pytest.mark.parametrize("unread", [0, 20, 200])
def test_a_message_arriving_before_anything_is_loaded_is_read_once_it_is(unread):
    server = Server(1000, unread)
    panel = opening(server)
    server.arrives()
    assert server.viewed == []
    server.settle()
    assert panel.ids()[-1] == 1001 and panel._history_at_latest and server.viewed[-1] == 1001


@pytest.mark.parametrize("pages", [1, 2, 3])
def test_a_message_arriving_while_they_load_is_loaded_and_read_too(pages):
    server = Server(1000, 200)
    panel = opening(server)
    server.pump(pages)
    viewed = list(server.viewed)
    server.arrives()
    assert server.viewed == viewed
    server.settle()
    assert len(server.requests) >= 4  # The third page brings the old newest one, without the new.
    assert panel.ids()[-1] == 1001 and panel._history_at_latest and server.viewed[-1] == 1001
    assert server.unread() == 0


@pytest.mark.parametrize("unread, pages", [(0, 0), (200, 0), (200, 1), (200, 2), (200, 3)])
@pytest.mark.parametrize("leaves", [False, True])
@pytest.mark.parametrize("notified", ["never", "before", "after"])
def test_a_message_arriving_while_they_load_is_announced_once(monkeypatch, unread, pages, leaves, notified):
    monkeypatch.setattr(message_notice, "play_foreground_sound", Mock())
    monkeypatch.setattr(message_notice, "sender_label", lambda *args: "")
    monkeypatch.setattr(message_notice, "message_body", lambda panel, message, chat: message.text)
    server = Server(1000, unread)
    panel = opening(server)
    vars(panel.main_window).update(IsShown=lambda: True, IsIconized=lambda: False, IsActive=lambda: True)
    panel.messages_pane.IsShownOnScreen = lambda: True
    panel._message_notices = message_notice.MessageNotices(panel)
    server.service.message_is_new = lambda date: True
    server.service.authorization_state = "authorizationStateReady"

    def notify():
        server.service.process({"@type": "updateNotificationGroup", "notification_sound_id": "1", "added_notifications": [{
            "id": 3, "type": {"@type": "notificationTypeNewMessage", "message": server.raw(1001)}}]})

    if pages:
        server.pump(pages)
    server.arrives()
    if notified == "before":
        notify()
    if leaves:
        panel._close_current_chat()
    server.settle()
    if notified == "after":
        notify()
    panel.main_window.output.assert_called_once_with("text 1001")
    message_notice.play_foreground_sound.assert_called_once()


def test_a_message_that_just_arrived_is_read_also_when_the_chat_is_closed_at_once():
    server = Server(1000, 200)
    panel = opening(server)
    server.pump(3)
    server.arrives()
    server.pump()
    assert panel.ids()[-1] == 1000 and server.viewed[-1] == 1000
    panel._close_current_chat()
    assert server.viewed[-1] == 1001
    # Not over the heads of those that were not loaded.
    panel, server = opened(6000, 5000)
    server.arrives()
    viewed = list(server.viewed)
    panel._close_current_chat()
    assert server.viewed == viewed


@pytest.mark.parametrize("focus", [False, True])
def test_your_message_sent_among_unread_ones_goes_to_the_end_where_the_answers_are(focus):
    panel, server = opened(6000, 5000, focus=focus)
    server.arrives(outgoing=True, being_sent=True)
    server.settle()
    assert panel.ids() == list(range(5952, 6002)) and panel.focused() == 6001
    panel.messages_list.SetFocus.assert_not_called()
    panel.main_window.output.assert_not_called()
    server.arrives()
    server.settle()
    assert panel.ids()[-1] == 6002 and server.viewed[-1] == 6002


def test_your_message_from_another_device_or_at_the_end_moves_nothing():
    panel, server = opened(6000, 5000)
    before = panel.ids()
    server.arrives(outgoing=True)
    server.settle()
    assert panel.ids() == before and panel.focused() == UNREAD
    panel, server = opened(1000, 200)
    before = panel.ids()
    server.arrives(outgoing=True, being_sent=True)
    server.settle()
    assert panel.ids() == [*before, 1001] and panel.focused() == UNREAD


def test_the_quoted_message_among_unread_ones_does_not_read_the_rest():
    panel, server = opened(6000, 5000)
    viewed = list(server.viewed)
    panel.messages_list.Focus(0)
    panel._go_to_message_id(panel._selected_message(), 500, Mock())
    server.settle()
    assert panel.focused() == 500 and max(panel.ids()) < 1000
    server.arrives()
    server.settle()
    assert server.viewed == viewed


def test_who_is_typing_stands_after_the_newest_message_only():
    panel, server = opened(6000, 5000)
    panel.main_window.settings = {"user_interface": {"show_typing_row": True}}
    panel.typing = "Ala pisze"
    panel._refresh_messages()
    assert panel.keys()[-1] == panel.ids()[-1]
    panel._focus_latest_message()
    server.settle()
    assert panel.keys()[-2:] == [6000, "activity"] and panel.focused() == 6000


def open_topic(panel, monkeypatch, way):
    panel._topic_orders[KEY] = (replace(KEY, topic_id=8), TOPIC)
    panel._topic_cursors[KEY] = FIRST_PAGE, {FIRST_PAGE}
    if way == "picker":
        monkeypatch.setattr(panel_forum, "choose", lambda *args, **options: [TOPIC])
        panel._open_topic_list(panel._service.chat(KEY))
    else:
        panel._current_chat = replace(panel._service.chat(TOPIC), key=replace(KEY, topic_id=8))
        panel._step_topic(1)


@pytest.mark.parametrize("focus", [True, False])  # The user may have left the list by then.
@pytest.mark.parametrize("way", ["picker", "step"])
def test_a_topic_opens_where_its_unread_messages_begin(monkeypatch, way, focus):
    server = Server(1000, 0, topic=True)
    panel = Panel(server, focus=focus)
    server.arrives(200)  # TDLib does not tell how many of them the topic has now.
    assert server.service.chat(TOPIC).unread_count == 0
    open_topic(panel, monkeypatch, way)
    panel.messages_list.SetFocus.reset_mock()
    server.pump(2)
    assert panel.focused() == UNREAD and panel.keys()[panel.messages_list.focused + 1] == 1001
    assert panel._message_rows[panel.messages_list.focused].label == "200 unread"
    assert server.viewed == [1079]  # Not the whole topic.
    server.settle()
    assert panel.focused() == UNREAD and panel.ids()[-1] == 1200 and server.viewed[-1] == 1200
    panel.messages_list.SetFocus.assert_not_called()
    assert len(panel.main_window.output.mock_calls) == (way == "step")  # "Opened topic" is not cut short.


@pytest.mark.parametrize("way", ["picker", "step"])
@pytest.mark.parametrize("failing", [False, True])
def test_a_topic_without_unread_messages_opens_at_the_newest(monkeypatch, way, failing):
    server = Server(1000, 0, topic=True)
    server.fail = lambda request: failing and request["@type"] == "getForumTopic"
    panel = Panel(server)
    open_topic(panel, monkeypatch, way)
    server.settle()
    assert panel.focused() == 1000 and panel.ids()[-1] == 1000


def test_a_message_arriving_while_the_topic_is_asked_about_is_read_once_it_is_there(monkeypatch):
    server = Server(1000, 200, topic=True)
    panel = Panel(server)
    open_topic(panel, monkeypatch, "picker")
    server.arrives()
    server.settle()
    assert panel.focused() == UNREAD and panel.ids()[-1] == 1001 and server.viewed[-1] == 1001


def test_a_topic_left_before_telegram_tells_about_it_is_left_alone(monkeypatch):
    server = Server(1000, 200, topic=True)
    panel = Panel(server)
    open_topic(panel, monkeypatch, "picker")
    panel._close_current_chat()
    server.settle()
    assert panel._current_chat is None and panel._messages == [] and not panel._history_loading
    assert server.requests == server.viewed == []


def test_more_messages_missed_in_an_open_chat_than_a_page_holds_leave_no_gap_and_stay_unread():
    panel, server = opened(1000, 0)
    panel.in_front = False  # WinZapp in the background, the computer asleep.
    panel.messages_list.Focus(len(panel.keys()) - 1)
    server.arrives(300)
    server.settle()
    assert panel.ids() == list(range(panel.ids()[0], 1301)) and panel._history_at_latest
    assert panel.focused() == 1000 and server.viewed == []


def test_a_refresh_without_a_gap_is_a_single_request():
    panel, server = opened(100, 0)
    before = len(server.requests)
    server.arrives()
    server.settle()
    assert len(server.requests) == before + 1 and panel.ids()[-1] == 101


@pytest.mark.parametrize("empty", [False, True])
def test_where_telegram_gives_nothing_from_there_the_newest_are_shown(empty):
    server = Server(1000, 200)
    page = server.page
    if empty:
        server.page = lambda ids, start, *window: [] if start else page(ids, start, *window)
    else:
        server.fail = lambda request: request.get("from_message_id") == 800
    panel = opening(server)
    server.settle()
    assert panel.ids() == list(range(951, 1001)) and panel._history_ready
    assert panel._history_at_latest and not panel._unread_ahead
    panel._set_status.assert_called_with("telegram_connected", announce=False)
    panel._focus_unread_messages()  # And it does not ask again and again.
    server.settle()
    assert panel.focused() == UNREAD


def test_no_history_at_all_says_so():
    server = Server(1000, 200)
    server.fail = lambda request: True
    panel = opening(server)
    server.settle()
    panel._set_status.assert_called_with("telegram_history_failed")


def test_a_failed_page_further_on_is_asked_for_again_going_down():
    server = Server(1000, 200)
    panel = opening(server)
    server.pump(2)
    server.fail = lambda request: True
    server.settle()
    assert panel.ids()[-1] == 879 and not panel._history_at_latest
    server.fail = lambda request: False
    panel.messages_list.Focus(len(panel.keys()) - 1)
    panel._load_newer_history(step_forward=True)
    server.settle()
    assert panel.ids()[-1] == 1000 and panel.focused() == 880


def test_a_failed_page_further_on_is_asked_for_again_when_something_arrives():
    server = Server(1000, 200)
    panel = opening(server)
    server.pump(2)
    server.fail = lambda request: True
    server.settle()
    server.fail = lambda request: False
    server.arrives()
    server.settle()
    assert panel.ids()[-1] == 1001 and panel._history_at_latest and server.viewed[-1] == 1001


def test_down_on_the_last_row_while_the_next_page_is_on_its_way_still_moves():
    server = Server(1000, 200)
    panel = opening(server)
    server.pump(2)
    panel.messages_list.Focus(len(panel.keys()) - 1)
    assert panel.focused() == 879
    requests = len(server.requests)
    assert panel._load_newer_history(step_forward=True) and len(server.requests) == requests
    server.pump(1)
    assert panel.focused() == 880
    server.settle()
    assert panel.focused() == 880


def test_a_reply_while_missed_messages_load_is_read_with_them():
    panel, server = opened(1000, 0)
    panel.in_front = False
    server.arrives(300)
    Timer.tick()
    server.pump(2)
    assert panel._unread_ahead == "missed"
    panel.in_front = True
    server.arrives()
    assert server.viewed == []
    server.settle()
    assert panel.ids()[-1] == 1301 and server.viewed[-1] == 1301


def test_leaving_a_chat_not_loaded_to_the_end_does_not_read_the_rest():
    panel, server = opened(6000, 5000)
    viewed = list(server.viewed)
    panel._read_after_away = (KEY, 6001)
    panel._read_before_closing()
    assert server.viewed == viewed


def test_another_chat_opened_meanwhile_is_left_alone():
    server = Server(1000, 200)
    panel = opening(server)
    server.pump(2)
    panel._close_current_chat()
    panel._current_chat = replace(server.service.chat(KEY), key=replace(KEY, chat_id=11))
    server.pump()
    assert panel._messages == [] and not panel._unread_ahead and not panel._unread_anchored
    assert server.viewed == [879]


def test_the_newest_and_then_back_to_the_unread():
    panel, server = opened(6000, 5000)
    panel._focus_latest_message()
    server.settle()
    assert panel.focused() == 6000 and panel.ids() == list(range(5951, 6001))
    assert UNREAD not in panel.keys()  # It would stand above the 50 newest ones.
    panel._focus_unread_messages()
    server.settle()
    assert panel.focused() == UNREAD
    assert panel.keys()[panel.messages_list.focused + 1] == 1001
    panel.main_window.output.assert_called_once_with("5000 unread", interrupt=True)
    # Already loaded, it is simply reached, also before the end is.
    panel.messages_list.Focus(len(panel.keys()) - 1)
    requests = len(server.requests)
    panel._focus_unread_messages()
    assert panel.focused() == UNREAD and len(server.requests) == requests


def test_the_next_unread_message_is_found_past_those_loaded():
    panel, server = opened(6000, 5000)
    panel._jump_unread_message(1)
    assert panel.focused() == 1001
    last = panel.ids()[-1]
    panel.messages_list.Focus(len(panel.keys()) - 1)
    panel._jump_unread_message(1)
    assert panel.focused() == last
    server.settle()
    assert panel.focused() == last + 1
    panel.main_window.output.assert_not_called()


def test_from_an_old_message_the_next_unread_one_is_the_first():
    panel, server = opened(6000, 5000)
    panel._switch_history_window(panel._messages[:5])
    panel._jump_unread_message(1)
    server.settle()
    assert panel.focused() == 1001


def test_the_next_unread_key_says_when_there_are_no_more():
    panel, server = opened(1000, 200)
    panel.messages_list.Focus(len(panel.keys()) - 1)
    panel._jump_unread_message(1)
    panel.main_window.output.assert_called_once_with("no_unread_in_direction")
    panel, server = opened(6000, 5000)
    server.fail = lambda request: True
    panel.messages_list.Focus(len(panel.keys()) - 1)
    panel._jump_unread_message(1)
    server.settle()
    panel.main_window.output.assert_called_once_with("no_unread_in_direction")


def test_going_up_from_the_newest_brings_the_unread_row_back_once_it_is_reached():
    panel, server = opened(6000, 600)
    panel._focus_latest_message()
    server.settle()
    assert UNREAD not in panel.keys()
    for _ in range(12):
        panel._load_older_history()
        server.settle()
    assert panel.keys()[panel.keys().index(UNREAD) + 1] == 5401


def test_unread_messages_that_are_all_your_own_do_not_load_for_ever():
    server = Server(1000, 200)
    server.outgoing = set(range(801, 1001))
    panel = opening(server)
    server.settle()
    panel._focus_unread_messages()
    server.settle()
    panel.main_window.output.assert_called_once_with("no_unread_in_conv", interrupt=True)
