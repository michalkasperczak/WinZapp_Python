from types import SimpleNamespace
from unittest.mock import Mock

from main_window.content_panels import TELEGRAM_COMMAND, close_telegram
from main_window.window_chrome import WindowChromeMixin
from ui.telegram_panel import TelegramPanel


def test_accounts_menu_exposes_the_same_command_as_help_and_dispatch(monkeypatch):
    from main_window import content_panels

    panel = SimpleNamespace(on_show=Mock())
    translator = SimpleNamespace(t=lambda key: {"telegram_nav": "Telegram"}[key])
    window = SimpleNamespace(telegram_panel=None, i18n=translator)
    menu = Mock()
    assert TELEGRAM_COMMAND.add_accounts_item(window, menu, 8) is None
    menu.AppendSeparator.assert_not_called()
    menu.Append.assert_not_called()

    window.telegram_panel = panel
    menu.Append.return_value = object()
    assert TELEGRAM_COMMAND.add_accounts_item(window, menu, 8) is menu.Append.return_value
    menu.Append.assert_called_once_with(8, "Telegram")
    assert TELEGRAM_COMMAND.help_key == "telegram_help_entry"

    show = Mock(return_value=panel)
    monkeypatch.setattr(content_panels, "show_side_panel", show)
    WindowChromeMixin._on_menu_telegram(window, None)
    show.assert_called_once_with(window, "telegram_panel")
    panel.on_show.assert_called_once_with()


def test_focus_returns_to_current_telegram_view():
    def pane(shown):
        return SimpleNamespace(IsShown=lambda: shown)

    panel = SimpleNamespace(auth_pane=pane(False), messages_pane=pane(True),
                            chats_pane=pane(False), calls_pane=pane(False), _show_pane=Mock())
    TelegramPanel.restore_focus(panel)
    panel._show_pane.assert_called_once_with("messages")
    panel.messages_pane, panel.calls_pane = pane(False), pane(True)
    panel._show_pane.reset_mock()
    TelegramPanel.restore_focus(panel)
    panel._show_pane.assert_called_once_with("calls")


def test_telegram_close_error_does_not_interrupt_main_shutdown(caplog):
    broken = SimpleNamespace(close=Mock(side_effect=RuntimeError("close failed")))
    close_telegram(SimpleNamespace(telegram_panel=broken))
    assert "could not close the local session" in caplog.text


def key_event(digit, *, alt=True):
    return SimpleNamespace(GetKeyCode=lambda: ord(digit), ControlDown=lambda: True,
                            AltDown=lambda: alt, ShiftDown=lambda: False, Skip=Mock())


def test_account_shortcuts_switch_views_and_keep_the_bookmark_keys(monkeypatch):
    from main_window import content_panels

    panel = SimpleNamespace(on_show=Mock(), IsShownOnScreen=lambda: False)
    window = SimpleNamespace(telegram_panel=panel, account_id="wa", _account_hotkey_slots={1: "wa"},
                             settings={}, i18n=SimpleNamespace(t=lambda key: "Telegram"),
                             _show_whatsapp_chats=Mock(), _switch_to_account=Mock())
    window._return_to_whatsapp = lambda target: WindowChromeMixin._return_to_whatsapp(window, target)
    window._on_menu_telegram = lambda event: WindowChromeMixin._on_menu_telegram(window, event)
    show = Mock(return_value=panel)
    monkeypatch.setattr(content_panels, "show_side_panel", show)
    assert TELEGRAM_COMMAND.menu_label(window) == "Telegram\tCtrl+Alt+2"
    assert TELEGRAM_COMMAND.help_label(window) == "Telegram (Ctrl+Alt+2)"

    event = key_event("2")
    WindowChromeMixin._on_account_hotkey_char(window, event)
    show.assert_called_once_with(window, "telegram_panel")
    event.Skip.assert_not_called()

    panel.IsShownOnScreen = lambda: True
    panel.restore_focus = Mock()
    WindowChromeMixin._on_account_hotkey_char(window, event)
    panel.restore_focus.assert_called_once_with()
    show.assert_called_once()

    WindowChromeMixin._on_account_hotkey_char(window, key_event("1"))
    window._show_whatsapp_chats.assert_called_once_with()
    window._switch_to_account.assert_not_called()
    bookmark = key_event("2", alt=False)
    WindowChromeMixin._on_account_hotkey_char(window, bookmark)
    bookmark.Skip.assert_called_once_with()


def test_telegram_uses_the_next_free_account_slot_or_the_menu_only():
    window = SimpleNamespace(telegram_panel=object(), _account_hotkey_slots={1: "wa1", 2: "wa2"})
    assert TELEGRAM_COMMAND.shortcut_id(window) == "main.account[3]"
    window._account_hotkey_slots = dict.fromkeys(range(1, 10), "wa")
    assert TELEGRAM_COMMAND.shortcut_id(window) is None


def test_accounts_menu_offers_whatsapp_beside_telegram(monkeypatch):
    """A user who does not use Ctrl+Alt and the account's number gets back from
    Telegram through the menu: the account row says the account's name, not
    WhatsApp."""
    import wx

    window = SimpleNamespace(telegram_panel=None, combined_chats_panel=None, account_id="wa2",
                             _account_hotkey_slots={1: "wa1", 2: "wa2"}, settings={},
                             i18n=SimpleNamespace(t=lambda key: key), _ID_WHATSAPP=11,
                             Bind=Mock(), _return_to_whatsapp=Mock(return_value=True),
                             _show_whatsapp_chats=Mock())
    window._whatsapp_menu_label = lambda: WindowChromeMixin._whatsapp_menu_label(window)
    window._on_menu_whatsapp = lambda event: WindowChromeMixin._on_menu_whatsapp(window, event)
    menu = Mock()
    assert WindowChromeMixin._add_whatsapp_accounts_item(window, menu) is None
    menu.Append.assert_not_called()

    window.telegram_panel = object()
    item = WindowChromeMixin._add_whatsapp_accounts_item(window, menu)
    assert item is menu.Append.return_value
    menu.AppendSeparator.assert_called_once_with()
    menu.Append.assert_called_once_with(11, "WhatsApp\tCtrl+Alt+2")
    window.Bind.assert_called_once_with(wx.EVT_MENU, window._on_menu_whatsapp, id=11)

    telegram_menu = Mock()
    TELEGRAM_COMMAND.add_accounts_item(window, telegram_menu, 8, separator=False)
    telegram_menu.AppendSeparator.assert_not_called()
    assert TELEGRAM_COMMAND.menu_label(window) == "telegram_nav\tCtrl+Alt+3"

    window._account_hotkey_slots = {}
    assert WindowChromeMixin._whatsapp_menu_label(window) == "WhatsApp"

    WindowChromeMixin._on_menu_whatsapp(window, None)
    window._return_to_whatsapp.assert_called_once_with("wa2")
    window._show_whatsapp_chats.assert_not_called()
    window._return_to_whatsapp.return_value = False
    WindowChromeMixin._on_menu_whatsapp(window, None)
    window._show_whatsapp_chats.assert_called_once_with()
