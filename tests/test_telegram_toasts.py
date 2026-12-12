"""Telegram's Windows toasts: their own queue, tag and chats, opened in the
Telegram view and cleared when their chat is read. Nothing is shown by
Windows here."""

import queue
import sys
import time
import types
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core import notification_manager
from core.notification_manager import NotificationManager
from main_window import content_panels
from main_window.window_lifecycle import WindowLifecycleMixin
from telegram import toasts as toasts_module
from telegram.models import ChatKey
from telegram.panel_quick_chats import TelegramQuickChatsMixin
from telegram.service import TelegramEvent
from telegram.toasts import TelegramToasts, ToastTarget, clear_all_toasts, clear_open_chat_toast, telegram_toasts
from ui.telegram_panel import TelegramPanel

ANNA, GROUP = ChatKey("telegram", "account", 7), ChatKey("telegram", "account", -20)


class Toaster:
    def __init__(self):
        self.shown, self.removed = [], []

    def show_toast(self, toast):
        self.shown.append(toast)

    def remove_toast_group(self, group):
        self.removed.append(group)


class Window(SimpleNamespace):
    def __init__(self, **extra):
        super().__init__(settings={}, telegram_message_background_sound=Mock(), output=Mock(), restore_window=Mock(),
                         message_queue=Mock(), send_reaction=Mock(), navigate_to_conversation_jid=Mock(),
                         telegram_panel=SimpleNamespace(
                             show_chat=Mock(), _service=SimpleNamespace(chat=lambda key: SimpleNamespace(unread_count=2)),
                             _current_chat=SimpleNamespace(key=ANNA),
                             messages_pane=SimpleNamespace(IsShownOnScreen=lambda: True)), **extra)


@pytest.fixture(autouse=True)
def no_windows(monkeypatch):
    library = types.ModuleType("windows_toasts")
    library.ToastInputTextBox = library.ToastButton = None
    library.Toast = library.ToastAudio = lambda **fields: SimpleNamespace(**fields)
    library.ToastDuration = SimpleNamespace(Short="short")
    monkeypatch.setitem(sys.modules, "windows_toasts", library)
    monkeypatch.setattr(toasts_module.wx, "CallAfter", lambda call, *args: call(*args))
    monkeypatch.setattr(toasts_module, "is_quiet_hours_active", lambda: False)
    monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda: False)


@pytest.fixture
def manager(monkeypatch):
    """The real manager without its thread, registry key and WinRT toaster."""
    monkeypatch.setattr(notification_manager, "I18n", lambda window: SimpleNamespace(
        get_language=lambda: None, t=lambda key: {"unread_sep_plural": "{count} unread",
                                                  "fg_new_msg": "New message from {name}"}.get(key, key)))
    monkeypatch.setattr(TelegramToasts, "_register_aumid_registry", lambda self: None)
    monkeypatch.setattr(TelegramToasts, "_COALESCE_SETTLE_SECONDS", 0)
    monkeypatch.setattr(notification_manager.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    manager = TelegramToasts(Window())
    manager._setup_toaster = lambda: None
    manager._toaster = Toaster()
    return manager


def run(manager):
    """What the worker thread would do with everything queued."""
    manager._queue.put(None)
    manager._worker_loop()
    manager._queue = queue.Queue()


def test_a_toast_says_who_wrote_what_and_plays_telegram_s_sound(manager):
    manager.send("Anna", "Hello", ToastTarget(ANNA, 3))
    manager._dispatch(*manager._queue.get()[:3])
    toast = manager._toaster.shown[0]
    assert toast.text_fields == ["Anna", "Hello", "✉️ 2 unread"]
    assert toast.audio.silent and toast.tag != NotificationManager.TOAST_TAG and toast.group == TelegramToasts.TOAST_GRP
    assert TelegramToasts.TOAST_GRP != NotificationManager.TOAST_GRP
    manager.main_window.telegram_message_background_sound.play.assert_called_once_with()


def test_activating_a_toast_only_opens_its_telegram_chat(manager):
    manager._dispatch("Family", "Hello", ToastTarget(GROUP, 3))
    toast, window = manager._toaster.shown[0], manager.main_window
    toast.on_activated(SimpleNamespace(arguments="do_reply", inputs={"reply_box": "hi"}))
    window.restore_window.assert_called_once_with()
    window.telegram_panel.show_chat.assert_called_once_with(GROUP)
    for whatsapp in (window.message_queue.enqueue, window.send_reaction, window.navigate_to_conversation_jid):
        whatsapp.assert_not_called()


def test_the_toast_of_the_session_itself_opens_the_telegram_view(manager):
    manager._dispatch("Telegram", "Signed out", ToastTarget(), sound_event="")
    toast = manager._toaster.shown[0]
    assert toast.text_fields == ["Telegram", "Signed out"]
    toast.on_activated(None)
    manager.main_window.telegram_panel.show_chat.assert_called_once_with(None)


def test_do_not_disturb_silences_the_whole_toast(manager, monkeypatch):
    monkeypatch.setattr(toasts_module, "is_quiet_hours_active", lambda: True)
    manager._dispatch("Anna", "Hello", ToastTarget(ANNA))
    assert not manager._toaster.shown
    manager.main_window.telegram_message_background_sound.play.assert_not_called()


def test_the_sound_only_level_shows_nothing(manager):
    manager.send_sound_only(ToastTarget(ANNA))
    manager._dispatch(*manager._queue.get()[:3])
    assert not manager._toaster.shown
    manager.main_window.telegram_message_background_sound.play.assert_called_once_with()


def test_a_toast_whose_sender_played_its_own_sound_plays_none(manager):
    manager._dispatch("Telegram", "Not sent", ToastTarget(ANNA), sound_event="")
    assert len(manager._toaster.shown) == 1
    manager.main_window.telegram_message_background_sound.play.assert_not_called()


@pytest.mark.parametrize("toaster", [None, SimpleNamespace(show_toast=Mock(side_effect=RuntimeError))])
def test_a_toast_windows_does_not_show_is_spoken(manager, toaster):
    manager._toaster = toaster
    manager._dispatch("Anna", "Hello", ToastTarget(ANNA))
    manager.main_window.output.assert_called_once_with("New message from Anna: Hello")



@pytest.mark.parametrize("clear, cleared", [
    (lambda manager: manager.clear_for_chat(ANNA), True),
    (lambda manager: manager.clear_for_chat(GROUP), False),
    (lambda manager: manager.clear_notifications(frozenset((2, 3))), True),
    (lambda manager: manager.clear_notifications(frozenset((2, 4))), False),
    (lambda manager: manager.clear_all(), True),
])
def test_reading_a_chat_takes_its_toast_away(manager, clear, cleared):
    manager.send("Anna", "Hello", ToastTarget(ANNA, 3))
    run_shown = manager._queue.get()
    manager._dispatch(*run_shown[:3])
    manager._toaster.removed.clear()
    clear(manager)
    run(manager)
    assert manager._toaster.removed == ([TelegramToasts.TOAST_GRP] if cleared else [])


@pytest.mark.parametrize("notification_id, shown", [(3, 0), (4, 1)])
def test_a_toast_read_while_it_waits_is_never_shown(manager, notification_id, shown):
    item = ("Anna", "Hello", ToastTarget(ANNA, notification_id), None, time.monotonic())
    manager._queue.put(item)
    manager.clear_notifications(frozenset((3,)))
    coalesce = manager._coalesce_pending
    manager._coalesce_pending = lambda held: _until_shutdown(manager, coalesce, held)
    run(manager)
    assert len(manager._toaster.shown) == shown


def _until_shutdown(manager, coalesce, held):
    """The worker's shutdown mark goes last, behind what waits in the queue."""
    waiting = []
    while (item := manager._queue.get()) is not None:
        waiting.append(item)
    for item in waiting:
        manager._queue.put(item)
    result = coalesce(held)
    manager._queue.put(None)
    return result


def test_the_log_never_names_the_chat():
    assert str(ToastTarget(ANNA, 3)) == "Telegram"


def test_there_is_one_manager_made_for_the_first_toast(monkeypatch):
    made = Mock()
    monkeypatch.setattr(toasts_module, "TelegramToasts", made)
    monkeypatch.setattr(toasts_module.sys, "platform", "win32")
    window = SimpleNamespace()
    clear_all_toasts(window)
    made.assert_not_called()
    assert telegram_toasts(window) is telegram_toasts(window)
    made.assert_called_once_with(window)
    clear_all_toasts(window)
    made.return_value.clear_all.assert_called_once_with()
    monkeypatch.setattr(toasts_module.sys, "platform", "darwin")
    assert telegram_toasts(window) is None


def test_coming_back_to_the_window_clears_the_toast_of_the_chat_on_screen():
    window = Window(telegram_toasts=Mock())
    clear_open_chat_toast(window)
    window.telegram_toasts.clear_for_chat.assert_called_once_with(ANNA)
    window.telegram_panel.messages_pane = SimpleNamespace(IsShownOnScreen=lambda: False)
    clear_open_chat_toast(window)
    clear_open_chat_toast(SimpleNamespace(telegram_panel=None))
    window.telegram_toasts.clear_for_chat.assert_called_once()


@pytest.mark.parametrize("active", [True, False])
def test_the_window_clears_it_as_it_becomes_active(active):
    window = Window(telegram_toasts=Mock(), _refresh_accounts_menu_if_stale=Mock(), _sync_online_presence=Mock())
    WindowLifecycleMixin._apply_window_activate(window, active)
    assert window.telegram_toasts.clear_for_chat.call_args_list == ([((ANNA,),)] if active else [])


def test_whatsapp_s_toast_does_not_wait_behind_telegram_s(manager, monkeypatch):
    whatsapp = NotificationManager(Window(chats={}, telegram_toasts=manager))
    whatsapp._toaster, whatsapp._last_shown_at = Toaster(), time.monotonic() - 60
    whatsapp._dispatch("Ana", "oi", "a@s.whatsapp.net")
    assert whatsapp._toaster.removed == []  # No Telegram banner on screen.
    whatsapp._last_shown_at = time.monotonic() - 60
    manager._dispatch("Anna", "Hello", ToastTarget(ANNA))
    whatsapp._dispatch("Ana", "oi", "a@s.whatsapp.net")
    assert whatsapp._toaster.removed == [TelegramToasts.TOAST_GRP]


def test_the_panel_clears_what_telegram_says_was_read():
    window = SimpleNamespace(telegram_toasts=Mock())
    panel = SimpleNamespace(IsBeingDeleted=lambda: False, _connection_generation=1, main_window=window)
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("notifications_removed", frozenset((3,))))
    window.telegram_toasts.clear_notifications.assert_called_once_with(frozenset((3,)))
    del window.telegram_toasts
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("notifications_removed", frozenset((3,))))


@pytest.mark.parametrize("end", [
    lambda panel: TelegramPanel._release_ui_resources(panel),
    lambda panel: TelegramPanel._authorization_state(panel, "authorizationStateClosed"),
])
def test_no_toast_outlives_the_session(end):
    panel = Mock()
    panel.IsBeingDeleted.return_value = False
    panel._connection_generation = 1
    end(panel)
    panel.main_window.telegram_toasts.clear_all.assert_called_once_with()


class Panel(TelegramQuickChatsMixin):
    def __init__(self, chat=None, *, signed_in=True):
        self.main_window = SimpleNamespace()
        self._service = Mock()
        self._service.chat.return_value = chat
        self.auth_pane = SimpleNamespace(IsShown=lambda: not signed_in)
        self._open_chat_preview, self._set_status = Mock(), Mock()
        self._after_operation = Mock()


@pytest.mark.parametrize("signed_in", [True, False])
def test_a_toast_s_chat_opens_in_the_telegram_view(monkeypatch, signed_in):
    execute = Mock()
    monkeypatch.setattr(content_panels, "TELEGRAM_COMMAND", SimpleNamespace(execute=execute))
    chat = SimpleNamespace(key=ANNA)
    panel = Panel(chat, signed_in=signed_in)
    panel.show_chat(ANNA)
    execute.assert_called_once_with(panel.main_window)
    assert panel._open_chat_preview.call_count == int(signed_in)


def test_the_view_alone_opens_no_chat(monkeypatch):
    execute = Mock()
    monkeypatch.setattr(content_panels, "TELEGRAM_COMMAND", SimpleNamespace(execute=execute))
    panel = Panel()
    panel.show_chat(None)
    execute.assert_called_once_with(panel.main_window)
    panel._service.chat.assert_not_called()


def test_a_toast_s_chat_that_is_gone_says_so(monkeypatch):
    monkeypatch.setattr(content_panels, "TELEGRAM_COMMAND", SimpleNamespace(execute=Mock()))
    panel = Panel()
    panel.show_chat(ANNA)
    panel._after_operation.call_args.kwargs["fallback"]()
    panel._set_status.assert_called_once_with("telegram_action_failed")
    panel._open_chat_preview.assert_not_called()
