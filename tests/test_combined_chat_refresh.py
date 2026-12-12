from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from core.combined_chats import order_chats

from main_window.combined_chat_directory import CombinedChatDirectory, session_labels
from main_window.combined_chat_menus import run_combined_list_shortcut
from telegram.block_list import TelegramBlockServiceMixin
from telegram.models import ChatKey
from telegram.service_directory import TelegramDirectoryMixin
from ui.combined_chats import CombinedChatsPanel, LIVE_REFRESH_MS, RECONCILE_MS


class TelegramDirectory(TelegramDirectoryMixin, TelegramBlockServiceMixin):
    def __init__(self):
        self.options = {}
        self._lock = RLock()
        self.account_id = "test"
        self.authorization_state = "authorizationStateReady"
        self._init_directory()

    def add_chat(self, chat_id, kind, archived=False):
        positions = [{"order": "3", "list": {"@type": "chatListArchive" if archived else "chatListMain"}}]
        self._chats[chat_id] = {"id": chat_id, "type": kind, "title": "Telegram chat",
                                "unread_count": 3, "positions": positions,
                                "last_message": {"id": 71, "chat_id": chat_id, "date": 4}}


def test_shared_telegram_entries_use_identical_visibility_without_parsing_previews(monkeypatch):
    service = TelegramDirectory()
    service._user_types = {1: "userTypeRegular", 2: "userTypeBot", 3: "userTypeRegular", 5: "userTypeDeleted"}
    for chat_id in (1, 2, 3, 5):
        service.add_chat(chat_id, {"@type": "chatTypePrivate", "user_id": chat_id}, archived=chat_id == 3)
    service._supergroups[4] = {"is_channel": True}
    service.add_chat(4, {"@type": "chatTypeSupergroup", "supergroup_id": 4})
    old = {chat.key.chat_id: (chat.title, chat.last_activity, chat.unread_count) for chat in service.chats()
           if not chat.is_channel}
    assert set(old) == {1, 2}
    monkeypatch.setattr(service, "_chat_preview", Mock(side_effect=AssertionError("full preview parsed")))
    assert {chat_id: (title, last, unread)
            for chat_id, title, last, unread, _, _marked in service.combined_chat_entries()} == old


def make_directory():
    window = SimpleNamespace(account_id="test", account_name="Private", i18n=SimpleNamespace(t=str, language="pl"),
                             registry=SimpleNamespace(list_paired=lambda: [{"id": "test", "name": "Private", "order": 1}]),
                             is_chat_locked=lambda jid: False, is_chat_pinned=lambda jid: False,
                             is_chat_muted=lambda jid: False, _wa_connected=True)
    window.conversations_panel = SimpleNamespace(_all_chats_list=[{"remoteJid": "123@s.whatsapp.net",
                                                                  "t": 2, "unreadCount": 3}],
                                                _all_chat_names=["WhatsApp chat"])
    service = TelegramDirectory()
    service._user_types[1] = "userTypeRegular"
    service.add_chat(1, {"@type": "chatTypePrivate", "user_id": 1})
    window.telegram_panel = SimpleNamespace(_service=service)
    return window, CombinedChatDirectory(window, SimpleNamespace(read_rows=lambda *args: ()))


def test_directory_reuses_unchanged_snapshots_and_tracks_unread_offline_lock_and_logout():
    window, directory = make_directory()
    original = directory.rows()
    assert len(original) == 2 and directory.rows() is original
    assert [row.context for row in original] == ["WhatsApp chat, WhatsApp", "Telegram chat, Telegram"]
    window.conversations_panel._all_chats_list[0]["unreadCount"] = 1
    updated = directory.rows()
    assert updated[0].unread == 1 and updated[1] is original[1]
    service = window.telegram_panel._service
    service._chats[1]["title"] = "New name"
    latest = directory.rows()
    assert latest[1].title == "New name" and latest[0] is updated[0]
    window._wa_connected = False
    assert directory.rows()[0].cached
    window.is_chat_locked = lambda jid: True
    assert directory.rows() == (latest[1],)
    service.authorization_state = "authorizationStateClosed"
    assert directory.rows() == ()


def test_shared_directory_follows_the_telegram_channel_setting():
    window, directory = make_directory()
    service = window.telegram_panel._service
    service._supergroups[12] = {"is_channel": True}
    service.add_chat(12, {"@type": "chatTypeSupergroup", "supergroup_id": 12, "is_channel": True})
    assert {row.key.chat_id for row in directory.rows() if row.key.provider == "telegram"} == {1, 12}
    window.settings = {"user_interface": {"show_channels_in_chat_list": True}}
    assert {row.key.chat_id for row in directory.rows() if row.key.provider == "telegram"} == {1, 12}
    window.settings["user_interface"]["show_channels_in_chat_list"] = False
    assert {row.key.chat_id for row in directory.rows() if row.key.provider == "telegram"} == {1}


def test_multiple_accounts_use_their_own_names_for_both_services():
    window, directory = make_directory()
    accounts = [{"id": "test", "name": "  Prywatne ", "order": 1},
                {"id": "outside", "name": "Studio", "order": 2}]
    window.registry.list_paired = lambda: accounts
    labels = []

    def read_rows(accounts, label_for):
        labels.extend(label_for(accounts[1], provider) for provider in ("telegram", "whatsapp"))
        return ()

    directory.index.read_rows = read_rows
    assert [row.context for row in directory.rows()] == [
        "WhatsApp chat, Prywatne, WhatsApp", "Telegram chat, Prywatne, Telegram",
    ]
    assert labels == ["Studio", "Studio"]
    accounts[1]["name"] = "prywatne"
    assert [row.session for row in directory.rows()] == ["Prywatne (1)", "Prywatne (1)"]
    accounts[0]["name"] = "default"
    assert session_labels(accounts, "Konto {number}") == {"test": "Konto 1", "outside": "prywatne"}


def test_on_show_focuses_the_list_before_starting_the_provider(monkeypatch):
    seen = []
    pending = []
    shown = True
    monkeypatch.setattr(wx, "CallAfter", pending.append)
    monkeypatch.setattr(wx, "CallLater", Mock(return_value=object()))
    panel = SimpleNamespace(
        window=SimpleNamespace(),
        sources=SimpleNamespace(prepare=lambda: seen.append("prepare"),
                                directory=SimpleNamespace(schedule_publish=lambda: seen.append("publish"))),
        restore_focus=lambda: seen.append("focus"),
        IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: shown, _schedule_poll=Mock(),
    )
    panel._prepare_sources = lambda: CombinedChatsPanel._prepare_sources(panel)
    CombinedChatsPanel.on_show(panel)
    assert seen == ["focus"] and len(pending) == 1
    panel._schedule_poll.assert_called_once_with(RECONCILE_MS)
    pending[0]()
    assert seen == ["focus", "prepare", "publish"]
    shown = False
    pending[0]()
    assert seen == ["focus", "prepare", "publish"]


def test_provider_events_batch_and_hidden_windows_skip_directory_scans(monkeypatch):
    class Timer:
        def __init__(self, milliseconds, callback):
            self.delay = milliseconds
            self.callback = callback
            self.stopped = False

        def Stop(self):
            self.stopped = True

    time = SimpleNamespace(seconds=20.0)
    minimized = False
    monkeypatch.setattr("ui.combined_chats.monotonic", lambda: time.seconds)
    monkeypatch.setattr(wx, "CallLater", Timer)
    panel = SimpleNamespace(
        window=SimpleNamespace(IsIconized=lambda: minimized),
        sources=SimpleNamespace(directory=SimpleNamespace(schedule_publish=Mock())),
        IsBeingDeleted=lambda: False, IsShown=lambda: True, IsShownOnScreen=lambda: True,
        _refresh_call=None, _refresh_due=0, _last_refresh=0, _incoming=None, _menu_open=False,
        _resolve_received_request=Mock(),
    )
    panel._poll = lambda: CombinedChatsPanel._poll(panel)
    panel._can_refresh = lambda: CombinedChatsPanel._can_refresh(panel)
    panel._schedule_poll = lambda delay: CombinedChatsPanel._schedule_poll(panel, delay)
    panel.schedule_refresh = lambda: CombinedChatsPanel.schedule_refresh(panel)

    def scan():
        panel._last_refresh = time.seconds

    panel.refresh = Mock(side_effect=scan)
    panel._schedule_poll(RECONCILE_MS)
    slow_timer = panel._refresh_call
    CombinedChatsPanel.directory_changed(panel)
    assert slow_timer.stopped and panel._refresh_call.delay == LIVE_REFRESH_MS
    fast_timer = panel._refresh_call
    time.seconds += 0.1
    CombinedChatsPanel.directory_changed(panel)
    assert panel._refresh_call is fast_timer
    time.seconds += 0.05
    fast_timer.callback()
    panel.refresh.assert_called_once_with()
    assert panel.sources.directory.schedule_publish.call_count == 2
    assert panel._refresh_call.delay == RECONCILE_MS

    time.seconds += 0.1
    panel.schedule_refresh()
    assert panel._refresh_call.delay == 650
    minimized = True
    panel._refresh_call.callback()
    panel.schedule_refresh()
    panel.refresh.assert_called_once_with()
    assert panel._refresh_call.delay == RECONCILE_MS

    minimized = False
    time.seconds += 1
    panel.schedule_refresh()
    assert panel._refresh_call.delay == LIVE_REFRESH_MS


def test_open_request_for_another_account_keeps_the_short_retry():
    panel = SimpleNamespace(search=SimpleNamespace(ChangeValue=Mock()), restore_focus=Mock(),
                            _resolve_received_request=Mock(), _schedule_poll=Mock())
    CombinedChatsPanel.open_received_request(panel, "requested", False)
    panel._schedule_poll.assert_called_once_with(750)


def test_pin_changes_and_rank_follow_the_native_lists_without_new_messages():
    window, directory = make_directory()
    wa = window.conversations_panel
    first_wa = wa._all_chats_list[0]["remoteJid"]
    second_wa = "456@s.whatsapp.net"
    wa._all_chats_list.append({"remoteJid": second_wa, "t": 99})
    wa._all_chat_names.append("Another chat")

    telegram = window.telegram_panel._service
    telegram._user_types[2] = "userTypeRegular"
    telegram.add_chat(2, {"@type": "chatTypePrivate", "user_id": 2})
    first_tg = telegram._chats[1]["positions"][0]
    second_tg = telegram._chats[2]["positions"][0]
    telegram._chats[1]["positions"].append(
        {"order": "200", "list": {"@type": "chatListFolder", "chat_folder_id": 1}, "is_pinned": True}
    )
    initial = directory.rows()
    assert all(row.pin_rank is None for row in initial)

    pins = {first_wa, second_wa}
    window.is_chat_pinned = pins.__contains__
    first_tg.update(order="50", is_pinned=True)
    second_tg.update(order="100", is_pinned=True)
    ranked = {row.key.chat_id: row.pin_rank for row in directory.rows()}
    assert ranked == {first_wa: 0, second_wa: 1, 1: 1, 2: 0}
    assert directory.rows() is directory.rows()

    pins.remove(first_wa)
    first_tg.update(is_pinned=False)
    assert [row.key.chat_id for row in order_chats(directory.rows())][:2] == [second_wa, 2]
    assert {row.key.chat_id for row in directory.rows() if row.pin_rank is None} == {first_wa, 1}


def test_render_skips_unchanged_directory_and_filters_without_rescanning():
    window, directory = make_directory()
    directory.rows = Mock(wraps=directory.rows)
    query = Mock(return_value="")
    replace_rows = Mock()
    refresh_visible = Mock()
    control = SimpleNamespace(replace_rows=replace_rows, refresh_visible=refresh_visible)
    panel = SimpleNamespace(_prefix="", _selected_key=None, _snapshot=None, _chats=[],
                            sources=SimpleNamespace(directory=directory), search=SimpleNamespace(GetValue=query),
                            status=SimpleNamespace(GetLabelText=lambda: "", SetLabelText=Mock()),
                            selected=lambda: None, list=control, i18n=window.i18n)
    panel._render_filter = lambda: CombinedChatsPanel._render_filter(panel)
    CombinedChatsPanel.refresh(panel)
    assert len(panel._chats) == 2 and replace_rows.call_count == 1
    CombinedChatsPanel.refresh(panel)
    assert replace_rows.call_count == 1 and refresh_visible.call_count == 1
    query.return_value = "Telegram"
    CombinedChatsPanel._search_changed(panel, None)
    assert len(panel._chats) == 1 and panel._chats[0].key.provider == "telegram"
    assert replace_rows.call_count == 2 and directory.rows.call_count == 2


def test_list_arrow_does_not_load_telegram_chat_but_a_remapped_action_does():
    chat_lookup = Mock(return_value=SimpleNamespace(is_forum=False))
    handler = Mock()
    telegram = SimpleNamespace(_find_action_for_key=Mock(return_value="chat_pin"), _run_action=handler)
    combined = SimpleNamespace(list=SimpleNamespace(HasFocus=lambda: True), window=SimpleNamespace(settings={}),
                               selected=lambda: SimpleNamespace(key=ChatKey("telegram", "test", 1)),
                               sources=SimpleNamespace(telegram=telegram, telegram_chat=chat_lookup),
                               i18n=SimpleNamespace(t=str))
    down = SimpleNamespace(GetKeyCode=lambda: wx.WXK_DOWN, GetModifiers=lambda: 0)
    assert not run_combined_list_shortcut(combined, down)
    chat_lookup.assert_not_called()
    combined.window.settings["keyboard_shortcuts"] = {"chats.ID_PIN_LIST": [0, wx.WXK_DOWN]}
    assert run_combined_list_shortcut(combined, down)
    handler.assert_called_once_with("shared_chats", "chat_pin")
