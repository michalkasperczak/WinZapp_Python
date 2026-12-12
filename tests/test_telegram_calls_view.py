from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from core.call_log import TAB_ALL, TAB_ANSWERED, TAB_DECLINED, TAB_MISSED, TAB_ONGOING
from telegram.call_history import call_history_request
from telegram.models import ChatPreview
from telegram.panel_call_history import TelegramCallHistoryMixin
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_contacts import TelegramContactActionsMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_profiles import TelegramProfilesMixin
from telegram.profiles import Profile
from telegram.service import TelegramEvent
from ui.telegram_calls_pane import TelegramCallsPane
from ui.telegram_panel import TelegramPanel, _AccessibleRows


def item(number, *, chat_id=20, result="", outgoing=False, duration=0, ongoing=False):
    return {"id": number, "chat_id": chat_id, "date": 0, "is_outgoing": outgoing, "content": {
        "@type": "messageGroupCall" if ongoing else "messageCall",
        "discard_reason": {"@type": result}, "duration": duration, "is_active": ongoing}}


class CallsPane:
    def __init__(self):
        self.tab = TAB_ALL
        self.visible = False
        self.rows = []
        self.can_continue = False
        self.control = SimpleNamespace(IsShownOnScreen=lambda: True, HasFocus=lambda: True, SetFocus=Mock())
        self.focus_list = Mock()
        self.step_filter = Mock()

    def current_tab(self):
        return self.tab

    def current_list(self):
        return self.control

    def IsShown(self):
        return self.visible

    IsShownOnScreen = IsShown

    def selected_call(self):
        return self.rows[0].message if self.rows else None

    def display_rows(self, tab, rows, *, more):
        assert tab == self.tab
        self.rows, self.can_continue = rows, more


class Panel(TelegramCallHistoryMixin, TelegramCommandsMixin, TelegramProfilesMixin, TelegramContactActionsMixin,
            TelegramOperationsMixin):
    def __init__(self):
        self.calls_pane = CallsPane()
        self.auth_pane = SimpleNamespace(IsShown=lambda: False)
        self._init_call_history()
        self.requests, self.blocked = [], set()
        self.profile = Profile("Anna", 20, "Anna", "", "", "example")
        self._service = SimpleNamespace(account_id="local", authorization_state="authorizationStateReady",
                                        request=self._request, chat_identity=lambda key: self.profile,
                                        is_regular_user=lambda user: True, own_user_id=5, chat=Mock(),
                                        is_blocked=lambda chat_id: chat_id in self.blocked)
        self._adding_contact = set()
        self.i18n = SimpleNamespace(t=str)
        self.main_window = SimpleNamespace(i18n=self.i18n, settings={}, output=Mock(), on_f1=Mock())
        self._current_chat = None
        self._open_list = "chats"
        self._context_waiter = self._pending_message_jump = None
        self.composer = object()
        self.messages_list = object()
        self.chats_list = object()
        self._switch_chat_list = Mock()
        self._open_chat_preview = Mock()
        self._copy_to_clipboard = Mock()
        self._show_profile_info = Mock()
        self._voice_state = "idle"

    def _request(self, payload):
        result = Future()
        self.requests.append((payload, result))
        return result

    def _show_pane(self, view, *, focus=True):
        assert view in ("chats", "calls")
        self.calls_pane.visible = view == "calls"

    def _voice_pending(self):
        return self._voice_state != "idle"

    def _stop_sending_activity(self):
        pass

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True


def test_calls_reopen_with_cached_rows_and_keep_published_labels(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel._open_telegram_call_history()
    assert panel.calls_pane.IsShown()
    panel.calls_pane.focus_list.assert_called_once_with()
    assert panel.calls_pane.rows[0].label == "loading"
    assert panel.requests[0][0] == call_history_request()
    panel.requests[0][1].set_result({"messages": [item(200, duration=15)], "next_offset": "next"})
    row, = panel.calls_pane.rows
    assert row.label.startswith("Anna, call_log_answered_voice")
    assert "200" not in row.label
    assert panel.calls_pane.can_continue

    panel._show_pane("chats")
    panel._open_telegram_call_history()
    assert panel.calls_pane.rows == [row]
    assert len(panel.requests) == 1
    panel._run_action("calls", "more_calls")
    assert panel.requests[-1][0] == call_history_request("next")
    panel.requests[-1][1].set_result({"messages": [item(200, duration=15), item(199)], "next_offset": "next"})
    assert [row.message.message_id for row in panel.calls_pane.rows] == [200, 199]
    assert not panel.calls_pane.can_continue


def test_the_calls_with_somebody_blocked_are_left_out_until_they_are_unblocked(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel._open_telegram_call_history()
    panel.requests[0][1].set_result({"messages": [item(200, duration=15)]})
    chat_id = panel._selected_call().key.chat_id
    panel.main_window.telegram_toasts = Mock()
    panel.account_id, panel._connection_generation = "local", 1
    panel._schedule_unread_badge = panel._schedule_chat_refresh = Mock()
    changed = lambda: TelegramPanel._on_event_ui(panel, 1, TelegramEvent("block_changed", chat_id))  # noqa: E731
    panel.blocked.add(chat_id)
    changed()
    assert [row.label for row in panel.calls_pane.rows] == ["calls_empty"] and panel._selected_call() is None
    panel.blocked.clear()
    changed()
    assert panel._selected_call().message_id == 200


def test_presets_use_separate_tdlib_searches_and_preserve_rows_on_failure(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel._open_telegram_call_history()
    panel.requests[-1][1].set_result({"messages": [item(301, outgoing=True, duration=32), item(300, ongoing=True)]})
    for tab, expected in ((TAB_ANSWERED, 301), (TAB_ONGOING, 300)):
        panel.calls_pane.tab = tab
        panel._on_call_filter_changed(SimpleNamespace(Skip=Mock()))
        assert panel._selected_call().message_id == expected
        assert len(panel.requests) == 1
    panel.calls_pane.tab = TAB_MISSED
    panel._show_current_call_tab()
    assert panel.requests[-1][0] == call_history_request(missed=True)
    panel.requests[-1][1].set_result({"messages": [item(201, result="callDiscardReasonMissed"),
                                                    item(202, result="callDiscardReasonMissed", outgoing=True),
                                                    item(203, result="callDiscardReasonDeclined")]})
    assert [row.message.message_id for row in panel.calls_pane.rows] == [201]
    panel.calls_pane.tab = TAB_DECLINED
    panel._show_current_call_tab()
    assert [row.message.message_id for row in panel.calls_pane.rows] == [203]
    assert len(panel.requests) == 2
    panel._run_action("calls", "refresh_calls")
    panel.requests[-1][1].set_exception(RuntimeError("offline"))
    assert panel.calls_pane.rows[0].message.message_id == 203
    panel.main_window.output.assert_called_once_with("telegram_action_failed", interrupt=True)


def test_call_events_refresh_only_history_and_never_steal_focus_when_hidden(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel._open_telegram_call_history()
    panel.requests[-1][1].set_result({"messages": [item(200)]})
    panel._observe_call_history_change("message", {"content": {"@type": "messageText"}})
    assert len(panel.requests) == 1
    panel._show_pane("chats")
    panel._observe_call_history_change("message_changed", {"chat_id": 20, "message_ids": [200]})
    assert len(panel.requests) == 1
    assert not panel.calls_pane.IsShown()
    panel._open_telegram_call_history()
    assert len(panel.requests) == 2
    assert panel.requests[-1][0] == call_history_request()
    panel.requests[-1][1].set_result({"messages": []})
    assert panel._selected_call() is None


def test_window_alt_six_opens_calls_alt_one_restores_chats_and_escape_keeps_calls(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel.chats_list = SimpleNamespace(GetItemCount=lambda: 0, HasFocus=lambda: False, SetFocus=Mock())
    panel._focus_chats = TelegramChatsMixin._focus_chats.__get__(panel)
    assert panel.run_navigation_shortcut("main.ID_ALT_6")
    assert panel._command_view(panel.calls_pane.control) == "calls"
    monkeypatch.setattr(wx.Window, "FindFocus", panel.calls_pane.current_list)
    escape_key = SimpleNamespace(GetKeyCode=lambda: wx.WXK_ESCAPE, Skip=Mock())
    panel._telegram_key(escape_key)
    assert panel.calls_pane.IsShown()
    escape_key.Skip.assert_not_called()
    assert panel.run_navigation_shortcut("main.ID_ALT_1")
    assert not panel.calls_pane.IsShown()
    panel.chats_list.SetFocus.assert_called_once_with()
    panel.requests[-1][1].set_result({"messages": [item(300)]})
    assert not panel.calls_pane.IsShown()


def test_active_calls_pane_hides_both_chat_controls_in_main_window():
    panel = SimpleNamespace(auth_pane=Mock(), chats_pane=Mock(), messages_pane=Mock(), calls_pane=Mock(), Layout=Mock())
    TelegramPanel._show_pane(panel, "calls", focus=False)
    panel.auth_pane.Show.assert_called_once_with(False)
    panel.chats_pane.Show.assert_called_once_with(False)
    panel.messages_pane.Show.assert_called_once_with(False)
    panel.calls_pane.Show.assert_called_once_with(True)


def test_call_lists_expose_the_selected_filter_as_the_accessible_name():
    labels = {"telegram_calls_list_all": "Wszystkie połączenia",
              "telegram_calls_list_missed": "Nieodebrane połączenia"}
    control = SimpleNamespace(owner=SimpleNamespace(i18n=SimpleNamespace(t=labels.__getitem__)))
    for tab, expected in ((TAB_ALL, "Wszystkie połączenia"), (TAB_MISSED, "Nieodebrane połączenia")):
        name = TelegramCallsPane.list_label(control, tab)
        accessible = _AccessibleRows(name, list, str)
        assert accessible.GetName(0) == (wx.ACC_OK, expected)
        assert accessible.GetRole(0) == (wx.ACC_OK, wx.ROLE_SYSTEM_LIST)


def test_call_context_menu_help_and_key_dispatch_use_same_provider_actions(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel._open_telegram_call_history()
    panel.requests[-1][1].set_result({"messages": [item(200)]})
    message = panel._selected_call()
    panel._service.chat.return_value = ChatPreview(message.key, "Anna", "", 0, 0, True, "chatTypePrivate")
    calls = {action.name: action for action in panel._actions("calls")}
    open_label = panel._action_label_with_shortcut(calls["open_call_chat"])
    assert open_label in panel.telegram_help_lines("calls")
    assert panel._find_action_for_key("calls", (0, wx.WXK_RETURN), in_call_list=True) == "open_call_chat"
    assert panel._find_action_for_key("calls", (0, wx.WXK_RETURN)) is None
    assert panel._find_action_for_key("calls", (wx.ACCEL_CTRL, wx.WXK_TAB)) == "next_call_filter"
    panel._run_action("calls", "next_call_filter")
    panel.calls_pane.step_filter.assert_called_once_with(1)
    assert calls["call_contact"].enabled
    assert not any("return_call" in action.label for action in calls.values())

    labels = []
    callbacks = {}

    class Menu:
        def Append(self, identifier, label):
            labels.append(label)
            return label

        def AppendSubMenu(self, submenu, label):
            labels.append(label)

        def Bind(self, event, callback, label):
            callbacks[label] = callback

        def Destroy(self):
            pass

    monkeypatch.setattr(wx, "Menu", Menu)
    panel.calls_pane.control.PopupMenu = lambda menu: callbacks["telegram_profile"](None)
    panel._show_action_menu("calls")
    assert {open_label, "telegram_profile", "add_contact", "telegram_copy", "telegram_copy_username"} <= set(labels)
    assert not any("&" in label or "\t" in label for label in labels)
    assert not any(label.startswith("conversations") for label in labels)
    profile_view, profile, key, valid = panel._show_profile_info.call_args.args
    assert (profile_view, profile, key) == ("calls", panel.profile, message.key)
    assert valid()

    panel._run_action("calls", "open_call_chat")
    panel._open_chat_preview.assert_called_once()
    assert panel._open_chat_preview.call_args.args[0].key == message.key


def test_add_contact_from_call_history_is_bound_to_the_selected_telegram_user(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda action: action())
    panel = Panel()
    panel._text_answer = Mock(return_value="Anna")
    panel._set_status = Mock()
    panel._open_telegram_call_history()
    panel.requests[-1][1].set_result({"messages": [item(200)]})
    panel._run_action("calls", "call_contact")
    payload, operation = panel.requests[-1]
    assert payload["@type"] == "addContact"
    assert payload["user_id"] == 20 and not payload["share_phone_number"]
    assert not next(action for action in panel._call_actions() if action.name == "call_contact").enabled
    operation.set_result({"@type": "ok"})
    panel._set_status.assert_called_once_with("telegram_contact_added")
