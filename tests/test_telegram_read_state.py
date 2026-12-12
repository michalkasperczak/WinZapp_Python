"""A Telegram chat is read when WhatsApp's open conversation would be
(main_window/message_events.py, conversation_navigation.py, away.py): when it
is opened, when a message arrives in it while WinZapp is in front, and when
the user comes back from away (also when the key that brings them back is
Escape closing the chat). A message arriving while WinZapp is in the
background, or one TDLib catches up on after a network drop, stays unread
until the user reaches it. A forum topic is read alone. No windows."""

import logging
import time
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from main_window.away import AwayMixin
from telegram import panel_operations, service as service_module
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_history import TelegramHistoryMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_read_state import READ_ON_ARRIVAL_AFTER, TelegramReadStateMixin
from telegram.requests import view_messages
from telegram.service import TelegramEvent
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel

KEY = ChatKey("telegram", "account", 7)


def message(message_id, *, outgoing=False, pending=False):
    raw = {"id": message_id, "chat_id": KEY.chat_id, "is_outgoing": outgoing, "date": message_id,
           "sender_id": {"@type": "messageSenderUser", "user_id": 1 if outgoing else 7},
           "content": {"@type": "messageText", "text": {"text": f"message {message_id}"}}}
    if pending:
        raw["sending_state"] = {"@type": "messageSendingStatePending"}
    return message_from_td(raw, "account")


class Panel(TelegramChatsMixin, TelegramHistoryMixin):
    def __init__(self, *, active=True, shown=True, pane=True, away=False, activated=0.0, unread=1, marked=False,
                 live=True, key=KEY, forum=False):
        self.main_window = SimpleNamespace(
            _window_hidden=False, IsShown=lambda: True, IsIconized=lambda: False, IsActive=lambda: active,
            is_user_away=lambda: away, _last_activation_time=activated, settings={})
        self._service = Mock()
        self._service.message_is_live.return_value = live
        self._current_chat = ChatPreview(key, "Ola", "", 0, unread, True, "chatTypeSupergroup" if forum
                                         else "chatTypePrivate", is_bot=not forum, is_forum=forum,
                                         is_marked_as_unread=marked)
        self._service.chat.return_value = self._current_chat
        self.messages_pane = SimpleNamespace(IsShown=lambda: pane)
        self._shown = shown
        self._messages = []
        self._history_ready = self._history_at_latest = True

    def IsShownOnScreen(self):
        return self._shown


def test_a_reply_in_the_open_chat_is_read_at_once_while_winzapp_is_in_front():
    panel = Panel()
    panel._read_arrived_message(42, 1_000)
    # force_read: read even if the chat is closed right after (Escape at once).
    panel._service.view_messages.assert_called_once_with(KEY, [42], force_read=True)
    panel._service.message_is_live.assert_called_once_with(1_000)


@pytest.mark.parametrize("options", [
    {"active": False},  # WinZapp in the background: unread until the user gets to it.
    {"shown": False},  # The Telegram view is not on screen.
    {"pane": False},  # The chat stays open behind another list.
    {"away": True},  # Nobody is there (away mode).
    {"activated": "now"},  # Just came back: WhatsApp waits 5 seconds.
    {"live": False},  # TDLib catching up after a start or a network drop.
])
def test_a_reply_nobody_can_be_looking_at_stays_unread(options):
    if options.get("activated") == "now":
        options = {"activated": time.time()}
    panel = Panel(**options)
    panel._read_arrived_message(42)
    panel._service.view_messages.assert_not_called()


def test_the_wait_after_coming_back_is_whatsapp_s():
    assert READ_ON_ARRIVAL_AFTER == 5.0
    panel = Panel(activated=time.time() - READ_ON_ARRIVAL_AFTER - 1)
    panel._read_arrived_message(42)
    panel._service.view_messages.assert_called_once()


class EventPanel(Panel):
    """What TelegramPanel._on_event_ui touches for a new message."""

    def __init__(self, **options):
        super().__init__(**options)
        self._connection_generation = 1
        self._observe_call_history_change = Mock()
        self._message_notices = Mock()
        self._unread_after = None
        self._unread_hint = 0
        self._history_dirty = False
        self._schedule_history_refresh = Mock()

    def IsBeingDeleted(self):
        return False


def raw_message(message_id, *, outgoing=False, chat_id=KEY.chat_id, topic=None):
    raw = {"@type": "message", "id": message_id, "chat_id": chat_id, "is_outgoing": outgoing, "date": 1_000,
           "content": {"@type": "messageText", "text": {"text": "Gotowe."}}}
    if topic is not None:
        raw["topic_id"] = {"@type": "messageTopicForum", "forum_topic_id": topic}
    return raw


def test_a_new_message_event_in_the_open_chat_reads_it_and_keeps_the_unread_row():
    panel = EventPanel()
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message", raw_message(42)))
    panel._service.view_messages.assert_called_once_with(KEY, [42], force_read=True)
    panel._service.message_is_live.assert_called_once_with(1_000)
    # As WhatsApp keeps its separator: where the new messages begin stays marked.
    assert panel._unread_after == 0 and panel._unread_hint == 1
    panel._schedule_history_refresh.assert_called_once_with()


@pytest.mark.parametrize("raw", [raw_message(43, outgoing=True), raw_message(44, chat_id=8)])
def test_your_own_messages_and_other_chats_are_not_read_by_arriving(raw):
    panel = EventPanel()
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message", raw))
    panel._service.view_messages.assert_not_called()


def test_opening_a_chat_reads_it_up_to_its_newest_message():
    panel = Panel(unread=2)
    panel._messages = [message(5), message(9), message(10, outgoing=True, pending=True)]
    panel._read_chat_on_open()
    panel._service.view_messages.assert_called_once_with(KEY, [9], force_read=True)
    panel._service.chat_action.assert_not_called()


def test_opening_a_chat_marked_as_unread_clears_the_mark():
    panel = Panel(unread=0, marked=True)
    panel._messages = [message(5)]
    panel._read_chat_on_open()
    panel._service.view_messages.assert_not_called()
    panel._service.chat_action.assert_called_once_with(KEY, "toggleChatIsMarkedAsUnread", is_marked_as_unread=False)


def test_opening_a_read_chat_sends_nothing():
    panel = Panel(unread=0)
    panel._messages = [message(5)]
    panel._read_chat_on_open()
    panel._service.view_messages.assert_not_called()
    panel._service.chat_action.assert_not_called()


def test_only_the_first_history_page_of_an_opened_chat_reads_it():
    raw = {"id": 9, "chat_id": KEY.chat_id, "date": 9, "content": {"@type": "messageText", "text": {"text": "Hej"}}}
    panel = SimpleNamespace(account_id="account", _current_chat=SimpleNamespace(key=KEY, last_preview=None),
                            _history_is_current=lambda *args: True, _history_ready=False, _history_dirty=False,
                            _removed_message_ids=set(), _messages=[], _refresh_messages=Mock(), _status_key="",
                            _pending_message_jump=None, _read_chat_on_open=Mock(), _load_older_history=Mock(),
                            _gap_before=lambda page: 0, _load_unread_ahead=Mock(), _read_loaded_arrival=Mock(),
                            _history_at_latest=True)
    panel._history_page = lambda future, key: TelegramHistoryMixin._history_page(panel, future, key)
    history = Future()
    history.set_result({"messages": [raw]})
    TelegramHistoryMixin._apply_history(panel, KEY, 1, history)
    TelegramHistoryMixin._apply_history(panel, KEY, 1, history)  # A new message refreshes it.
    panel._read_chat_on_open.assert_called_once_with()


def test_back_from_away_the_open_chat_is_read_as_whatsapp_s_is():
    panel = Panel(unread=1)
    panel._messages = [message(5), message(9)]
    panel.read_open_chat_after_away()
    panel._service.view_messages.assert_called_once_with(KEY, [9], force_read=True)
    for options in ({"active": False}, {"pane": False}, {"unread": 0}):
        quiet = Panel(**options)
        quiet._messages = [message(5)]
        quiet.read_open_chat_after_away()
        quiet._service.view_messages.assert_not_called()


def test_escape_that_ends_away_and_closes_the_chat_reads_what_came_meanwhile():
    # The return from away is handled after the key that ends it; when that key
    # is Escape, the chat is already closed by then.
    panel = Panel(away=True)
    panel._read_arrived_message(42, 1_000)
    panel._service.view_messages.assert_not_called()
    panel.main_window.is_user_away = lambda: False  # The key press ends being away.
    panel._read_before_closing()
    panel._service.view_messages.assert_called_once_with(KEY, [42], force_read=True)
    panel._read_before_closing()  # Read once.
    panel._service.view_messages.assert_called_once()


def test_what_came_while_away_is_read_once_on_return_and_not_again_on_closing():
    panel = Panel(away=True)
    panel._messages = [message(42)]
    panel._read_arrived_message(42)
    panel.main_window.is_user_away = lambda: False
    panel.read_open_chat_after_away()
    panel._read_before_closing()
    panel._service.view_messages.assert_called_once_with(KEY, [42], force_read=True)


@pytest.mark.parametrize("change", ["still away", "other chat", "background"])
def test_closing_does_not_read_what_came_while_away_otherwise(change):
    panel = Panel(away=True, active=change != "background")
    panel._read_arrived_message(42)
    if change != "still away":
        panel.main_window.is_user_away = lambda: False
    if change == "other chat":
        panel._current_chat = ChatPreview(ChatKey("telegram", "account", 8), "Ktoś", "", 0, 1, True,
                                          "chatTypePrivate")
    panel._read_before_closing()
    panel._service.view_messages.assert_not_called()
    assert panel._read_after_away is None


def test_closing_the_chat_reads_what_came_while_away_before_closing_it():
    panel = Mock(_current_chat=SimpleNamespace(key=KEY, shows_ads=False), _reply_to=None, _drafts={})
    panel.composer.GetValue.return_value = ""
    TelegramChatsMixin._close_current_chat(panel)
    assert [name for name, *_ in panel.mock_calls if name in ("_read_before_closing", "_service.close_chat")]         == ["_read_before_closing", "_service.close_chat"]


def test_the_end_of_away_reaches_the_telegram_panel():
    telegram = Mock()
    owner = SimpleNamespace(_sync_online_presence=Mock(), _read_open_conversation_after_away=Mock(),
                            telegram_panel=telegram)
    AwayMixin._on_away_ended(owner)
    owner._read_open_conversation_after_away.assert_called_once_with()
    telegram.read_open_chat_after_away.assert_called_once_with()
    AwayMixin._on_away_ended(SimpleNamespace(_sync_online_presence=Mock(), _read_open_conversation_after_away=Mock()))


TOPIC = ChatKey("telegram", "account", -1007, 3)


def test_a_forum_topic_is_read_alone():
    request = view_messages(TOPIC, [42], force_read=True)
    assert request["source"] == {"@type": "messageSourceForumTopicHistory"}
    assert request["chat_id"] == -1007 and request["message_ids"] == [42]
    # Outside a forum, TDLib guesses the source from the open chat, as before.
    assert "source" not in view_messages(KEY, [42])


def test_a_message_in_another_topic_of_the_open_forum_is_not_read():
    panel = EventPanel(key=TOPIC, forum=True)
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message", raw_message(50, chat_id=-1007, topic=4)))
    panel._service.view_messages.assert_not_called()
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message", raw_message(51, chat_id=-1007, topic=3)))
    panel._service.view_messages.assert_called_once_with(TOPIC, [51], force_read=True)


def test_opening_a_topic_reads_the_topic_and_clears_the_chat_s_mark():
    panel = Panel(key=TOPIC, forum=True, unread=1, marked=True)
    panel._messages = [message(5)]
    panel._read_chat_on_open()
    panel._service.view_messages.assert_called_once_with(TOPIC, [5], force_read=True)
    panel._service.chat_action.assert_called_once_with(TOPIC, "toggleChatIsMarkedAsUnread",
                                                       is_marked_as_unread=False)


def test_the_service_tells_a_live_message_from_one_caught_up_after_a_drop(monkeypatch):
    clock, wall = [100.0], [50_000.0]
    monkeypatch.setattr(service_module, "monotonic", lambda: clock[0])
    monkeypatch.setattr(service_module, "time", lambda: wall[0])
    service, _transport, _events = make_service()
    assert not service.message_is_live(50_000)  # Not signed in yet.
    service.process({"@type": "updateAuthorizationState",
                     "authorization_state": {"@type": "authorizationStateReady"}})
    service.process({"@type": "updateConnectionState", "state": {"@type": "connectionStateUpdating"}})
    clock[0] += 60
    assert not service.message_is_live(50_000)  # Still catching up.
    service.process({"@type": "updateConnectionState", "state": {"@type": "connectionStateReady"}})
    assert not service.message_is_live(50_000)  # Settling.
    clock[0] += service_module.REACTIONS_SETTLE_SECONDS
    wall[0] += 600
    assert service.message_is_live(50_600)
    assert service.message_is_live(50_000 - service_module.CATCH_UP_SECONDS)
    # Sent long before the connection came back: missed while offline.
    assert not service.message_is_live(50_000 - service_module.CATCH_UP_SECONDS - 1)
    assert service.message_is_live(None)


def test_a_failure_reading_telegram_does_not_stop_whatsapp_s_return_from_away(caplog):
    telegram = Mock()
    telegram.read_open_chat_after_away.side_effect = RuntimeError("gone")
    owner = SimpleNamespace(_sync_online_presence=Mock(), _read_open_conversation_after_away=Mock(),
                            telegram_panel=telegram)
    with caplog.at_level(logging.ERROR):
        AwayMixin._on_away_ended(owner)
    owner._read_open_conversation_after_away.assert_called_once_with()
    assert "Telegram" in caplog.text


# ── Mark all chats as read ────────────────────────────────────────────────────


def raw_chat(chat_id, *, unread=0, marked=False, archived=False):
    return {"id": chat_id, "unread_count": unread, "is_marked_as_unread": marked, "positions": [
        {"list": {"@type": "chatListArchive" if archived else "chatListMain"}, "order": "1"}]}


def test_unread_chats_are_counted_in_both_lists_also_the_ones_not_loaded():
    service, _, _ = make_service()
    for raw in (raw_chat(1, unread=3), raw_chat(2), raw_chat(3, marked=True), raw_chat(4, unread=1, archived=True)):
        service.process({"@type": "updateNewChat", "chat": raw})
    assert service.unread_chat_count() == 3
    for kind, count in (("chatListMain", 120), ("chatListArchive", 7), ("chatListFolder", 50)):
        service.process({"@type": "updateUnreadChatCount", "chat_list": {"@type": kind}, "unread_count": count})
    assert service.unread_chat_count() == 127
    for kind in ("chatListMain", "chatListArchive"):
        service.process({"@type": "updateUnreadChatCount", "chat_list": {"@type": kind}, "unread_count": 0})
    service.process({"@type": "updateChatReadInbox", "chat_id": 1, "unread_count": 0})
    assert service.unread_chat_count() == 2  # A total that is behind never hides the chats known here.


def test_reading_every_chat_covers_the_archive_and_the_chats_marked_by_hand():
    service, transport, _ = make_service()
    service.process({"@type": "updateNewChat", "chat": raw_chat(3, marked=True)})
    service.read_all_chats()
    sent = [{name: value for name, value in request.items() if name != "@extra"} for request in transport.sent]
    # In this order: after readChatList TDLib would not pass the mark on.
    assert sent == [{"@type": "toggleChatIsMarkedAsUnread", "chat_id": 3, "is_marked_as_unread": False},
                    {"@type": "readChatList", "chat_list": {"@type": "chatListMain"}},
                    {"@type": "readChatList", "chat_list": {"@type": "chatListArchive"}}]


class AllChatsPanel(TelegramReadStateMixin, TelegramOperationsMixin):
    def __init__(self, unread=5, answer=True):
        self.i18n = SimpleNamespace(t=lambda key: key + " {count}" if key.endswith("confirm") else key)
        self.main_window = SimpleNamespace(output=Mock(), telegram_toasts=Mock())
        self._refresh_unread_badge = Mock()
        self.chats, self.archive = Future(), Future()
        self._service = SimpleNamespace(
            authorization_state="authorizationStateReady", unread_chat_count=lambda: unread,
            read_all_chats=Mock(return_value=(self.chats, self.archive)))
        self.said = []
        if answer is not None:
            self._confirm_mark_all_read = Mock(return_value=answer)

    def IsBeingDeleted(self):
        return False

    def _set_status(self, key, **fields):
        self.said.append((key, fields))


@pytest.fixture
def at_once(monkeypatch):
    monkeypatch.setattr(panel_operations.wx, "CallAfter", lambda handler, *args: handler(*args))


def test_every_chat_is_read_after_a_yes_and_said_once_both_lists_are_done(at_once):
    panel = AllChatsPanel()
    panel.mark_all_chats_read()
    panel._confirm_mark_all_read.assert_called_once_with(5)
    panel._service.read_all_chats.assert_called_once_with()
    panel.chats.set_result({"@type": "ok"})
    assert panel.said == []
    panel.main_window.telegram_toasts.clear_all.assert_not_called()
    panel.archive.set_result({"@type": "ok"})
    assert panel.said == [("telegram_mark_all_read_done", {"count": 5})]
    panel.main_window.telegram_toasts.clear_all.assert_called_once_with()
    panel._refresh_unread_badge.assert_called_once_with()


@pytest.mark.parametrize("failing", ["chats", "archive"])
def test_a_list_that_could_not_be_read_is_reported(at_once, failing):
    panel = AllChatsPanel()
    panel.mark_all_chats_read()
    for name in ("chats", "archive"):
        if name == failing:
            getattr(panel, name).set_exception(RuntimeError("no"))
        else:
            getattr(panel, name).set_result({})
    assert panel.said == [("telegram_action_failed", {})]
    panel.main_window.telegram_toasts.clear_all.assert_not_called()


def test_no_reads_nothing():
    panel = AllChatsPanel(answer=False)
    panel.mark_all_chats_read()
    panel._service.read_all_chats.assert_not_called()


def test_nothing_unread_is_said_without_asking():
    panel = AllChatsPanel(unread=0)
    panel.mark_all_chats_read()
    panel._confirm_mark_all_read.assert_not_called()
    panel.main_window.output.assert_called_once_with("telegram_mark_all_read_none", interrupt=True)


@pytest.mark.parametrize("service", [None, SimpleNamespace(authorization_state="authorizationStateWaitCode")])
def test_before_signing_in_there_is_nothing_to_read(service):
    panel = AllChatsPanel()
    panel._service = service
    panel.mark_all_chats_read()
    panel._confirm_mark_all_read.assert_not_called()
    panel.main_window.output.assert_called_once_with("telegram_command_unavailable_here", interrupt=True)


@pytest.mark.parametrize("change", ["logged_out", "other_account"])
def test_a_yes_after_the_account_is_gone_reads_nothing(change):
    panel = AllChatsPanel()
    service = panel._service

    def answer(count):
        if change == "logged_out":
            service.authorization_state = "authorizationStateLoggingOut"
        else:
            panel._service = SimpleNamespace(authorization_state="authorizationStateReady", read_all_chats=Mock())
        return True

    panel._confirm_mark_all_read = answer
    panel.mark_all_chats_read()
    service.read_all_chats.assert_not_called()
    if change == "other_account":
        panel._service.read_all_chats.assert_not_called()


def test_a_late_answer_for_another_account_is_not_said(at_once):
    panel = AllChatsPanel()
    panel.mark_all_chats_read()
    panel._service = None
    panel.chats.set_result({})
    panel.archive.set_result({})
    assert panel.said == []
    panel.main_window.telegram_toasts.clear_all.assert_not_called()


@pytest.mark.parametrize("button, confirmed", [(wx.ID_OK, True), (wx.ID_CANCEL, False)])
def test_the_question_names_telegram_and_the_number_and_defaults_to_no(monkeypatch, button, confirmed):
    made = []

    class Dialog:
        def __init__(self, parent, message, title, style):
            made.append((message, title, style, self))
            self.SetOKCancelLabels, self.Destroy = Mock(), Mock()

        def ShowModal(self):
            return button

    monkeypatch.setattr(wx, "MessageDialog", Dialog)
    panel = AllChatsPanel(answer=None)
    assert panel._confirm_mark_all_read(12) is confirmed
    (message, title, style, dialog), = made
    assert (message, title) == ("telegram_mark_all_read_confirm 12", "menu_mark_all_read")
    # OK and Cancel under the names Yes and No: Windows closes such a box on Escape.
    assert style & (wx.OK | wx.CANCEL | wx.CANCEL_DEFAULT) == wx.OK | wx.CANCEL | wx.CANCEL_DEFAULT
    dialog.SetOKCancelLabels.assert_called_once_with("yes_button", "no_button")
    dialog.Destroy.assert_called_once_with()
