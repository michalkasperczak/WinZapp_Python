"""Back in WhatsApp, the navigation list is WhatsApp's own again.

show_chat_panel() (Ctrl+Alt+1, "WhatsApp" in the shared view's list, Alt+1) hid
the Telegram panel without rebuilding the list, so Channels, Communities,
Status and the rest stayed out of reach behind Telegram's four rows.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.conversation_view import ARCHIVED, MAIN
from main_window.content_panels import hide_side_panels, show_side_panel
from main_window.shortcuts import ShortcutsMixin
from tests.test_navigation_communities import _Nav
from tests.test_telegram_service_navigation import panel_for
from ui.conversation_panel.panel_visibility import ConversationPanelVisibilityMixin


class _Chats(ConversationPanelVisibilityMixin):
    conversation = None

    def __init__(self, window):
        self.main_window = window
        self.conversation_panel = Mock()
        self.conversations_label = Mock()
        self.conversations_list = Mock()
        self.Show = self.Hide = self.Layout = Mock()
        self.IsShown = lambda: False
        self._restore_conversation_selection = Mock()


def _window(on_screen=True):
    nav = _Nav()
    window = nav.main_window
    window.navigation_panel = nav
    window.lock_chat_vault = Mock()
    window.content_panel = SimpleNamespace(Layout=Mock())
    window.conversations_panel = _Chats(window)
    for name in ("telegram_panel", "combined_chats_panel"):
        panel = panel_for(window, on_hide=Mock())
        panel.IsShown = lambda panel=panel: panel.visible
        panel.IsShownOnScreen = lambda panel=panel: panel.visible and window.on_screen
        setattr(window, name, panel)
    window.on_screen = on_screen
    nav.rebuild_items()
    return window, nav, list(nav._nav_keys), list(nav.nav_list.rows)


@pytest.mark.parametrize("view", ["telegram_panel", "combined_chats_panel"])
def test_returning_to_whatsapp_brings_back_every_original_row(view):
    window, nav, keys, rows = _window()
    assert {"archived", "status", "calls", "communities", "channels", "contacts", "starred"} <= set(keys)
    show_side_panel(window, view)
    assert nav._nav_keys != keys

    ShortcutsMixin._show_whatsapp_chats(window)

    assert nav._nav_keys == keys
    assert nav.nav_list.rows == rows


@pytest.mark.parametrize("shown", [MAIN, ARCHIVED])
def test_telegram_then_shared_view_then_whatsapp(shown):
    window, nav, keys, _ = _window()
    show_side_panel(window, "telegram_panel")
    show_side_panel(window, "combined_chats_panel")
    show_side_panel(window, "telegram_panel")
    window.conversations_panel.show_chat_panel(shown, focus=False)
    assert nav._nav_keys == keys


@pytest.mark.parametrize("leave", [
    hide_side_panels, lambda window: window.conversations_panel.show_chat_panel(MAIN, focus=False)])
def test_a_whatsapp_chat_opened_while_the_window_is_in_the_tray(leave):
    window, nav, keys, _ = _window()
    show_side_panel(window, "telegram_panel")
    window.on_screen = False
    nav.rebuild_items()
    assert "telegram:chats" in nav._nav_keys  # still Telegram's view
    leave(window)
    assert nav._nav_keys == keys
