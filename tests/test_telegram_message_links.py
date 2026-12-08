"""The URL itself is reachable under a selected Telegram message."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx
import wx.adv

from telegram.models import ChatKey, ChatPreview, MessagePreview
from telegram.panel_content import TelegramContentMixin
from tests.conftest import hidden_frame
from tests.test_telegram_panel_commands import Panel
from ui.message_links import _AccessibleLink, _AccessibleLinkList


KEY = ChatKey("telegram", "test", 42)
FIRST = "https://example.com/first"
SECOND = "https://example.com/" + "a" * 520


class LinkPanel(TelegramContentMixin):
    def __init__(self, parent):
        self.i18n = SimpleNamespace(t=lambda key: {
            "links_section_label": "Linki w tej wiadomości",
            "links_list_label": "Lista linków", "link_copied": "Skopiowano {url}",
        }.get(key, key))
        self.main_window = SimpleNamespace(i18n=self.i18n, output=Mock(), settings={})
        self._current_chat = ChatPreview(KEY, "Test", "", 0, 0, True, "chatTypePrivate")
        self.selected = None
        self.messages_list = Mock()
        self._open_telegram_link = Mock()
        self._create_message_links(parent, wx.BoxSizer(wx.VERTICAL))

    def _selected_message(self):
        return self.selected

    def _properties_for(self, message):
        return {}


@pytest.fixture
def links_panel(wx_app):
    frame = hidden_frame()
    try:
        yield LinkPanel(wx.Panel(frame))
    finally:
        frame.Destroy()


def key_event(control, key, *, ctrl=False):
    return SimpleNamespace(GetEventObject=lambda: control, GetKeyCode=lambda: key,
                           ControlDown=lambda: ctrl, Skip=Mock())


def message(*links, file_id=None):
    return MessagePreview(KEY, 10, "", 0, False, "messageText", True, file_id=file_id, links=links)


def test_single_url_is_a_native_link_and_enter_opens_it(links_panel):
    panel = links_panel
    panel.selected = message(FIRST, FIRST, "file:///unsafe", "https://user:pass@example.com/")
    panel._refresh_message_links()

    link = panel._link_ctrl
    assert isinstance(link, wx.adv.HyperlinkCtrl)
    assert link.GetLabel() == link.GetURL() == FIRST
    # Windows reports focus on child 1, so a screen reader needs its name and role.
    accessible = _AccessibleLink(FIRST)
    assert accessible.GetChildCount() == (wx.ACC_OK, 1)
    assert accessible.GetName(0) == accessible.GetName(1) == (wx.ACC_OK, FIRST)
    assert accessible.GetRole(0) == (wx.ACC_OK, wx.ROLE_SYSTEM_CLIENT)
    assert accessible.GetRole(1) == (wx.ACC_OK, wx.ROLE_SYSTEM_LINK)
    assert panel._links_panel.IsShown()
    assert panel._links_list is None

    panel._on_link_key_down(key_event(link, wx.WXK_RETURN))
    panel._open_telegram_link.assert_called_once_with(FIRST)

    panel._refresh_message_links()
    assert panel._link_ctrl is link


def test_the_focused_accessible_link_opens_the_same_address(links_panel, monkeypatch):
    address = FIRST + "?x=1&y=2"
    panel = links_panel
    panel.selected = message(address)
    panel._refresh_message_links()
    link = panel._link_ctrl
    accessible = link.GetAccessible()
    posted = Mock()
    monkeypatch.setattr(wx, "PostEvent", posted)

    assert accessible.GetName(1) == (wx.ACC_OK, address)
    assert accessible.DoDefaultAction(0) == wx.ACC_NOT_IMPLEMENTED
    posted.assert_not_called()
    assert accessible.DoDefaultAction(1) == wx.ACC_OK
    target, event = posted.call_args.args
    assert target is link and event.GetURL() == address
    panel._on_hyperlink_open(event)
    panel._open_telegram_link.assert_called_once_with(address)


def test_several_urls_share_one_native_list_and_open_the_selected_row(links_panel, monkeypatch):
    panel = links_panel
    panel.selected = message(FIRST, SECOND)
    panel._refresh_message_links()
    control = panel._links_list

    assert panel._link_ctrl is None
    assert control.GetFirstSelected() == 0
    assert control.GetItemCount() == 2
    assert control.GetItemText(0) == FIRST
    accessible = _AccessibleLinkList("Lista linków", [FIRST, SECOND])
    assert accessible.GetName(0) == (wx.ACC_OK, "Lista linków")
    assert accessible.GetName(2) == (wx.ACC_OK, SECOND)

    other_key = key_event(control, wx.WXK_DOWN)
    panel._on_links_list_key_down(other_key)
    other_key.Skip.assert_called_once_with()
    control.Select(1)
    panel._on_links_list_key_down(key_event(control, wx.WXK_NUMPAD_ENTER))
    panel._open_telegram_link.assert_called_once_with(SECOND)

    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: control))
    panel.selected = message()
    panel._refresh_message_links()
    panel.messages_list.SetFocus.assert_called_once_with()
    assert not panel._links_panel.IsShown()
    assert panel._focused_link_url() == ""

    panel.selected = message(FIRST)
    panel._refresh_message_links()
    assert panel._link_ctrl.GetURL() == FIRST


def test_clipboard_and_context_menu_respect_telegram_content_protection(links_panel, monkeypatch):
    panel = links_panel
    panel.selected = message(FIRST)
    panel._refresh_message_links()
    copied = Mock()
    monkeypatch.setattr("ui.message_links.pyperclip.copy", copied)
    ctrl_c = key_event(panel._link_ctrl, ord("C"), ctrl=True)
    assert [name for name, _ in panel._link_menu_actions(FIRST)] == ["open_link", "copy_link"]
    panel._on_link_key_down(ctrl_c)
    copied.assert_called_once_with(FIRST)
    panel.main_window.output.assert_called_once_with(f"Skopiowano {FIRST}")

    panel._current_chat = replace(panel._current_chat, protected=True)
    assert [name for name, _ in panel._link_menu_actions(FIRST)] == ["open_link"]
    panel._on_link_key_down(ctrl_c)
    copied.assert_called_once_with(FIRST)


def test_message_menu_and_help_keep_the_existing_shortcut_without_a_tab_button_for_the_link():
    panel = Panel()
    panel._selected_message = lambda: message(FIRST)
    panel._current_links = [FIRST]
    panel._open_message_content = Mock()
    actions = {action.name: action for action in panel._actions("messages")}
    assert actions["open_content"].enabled and actions["open_content"].context
    assert not actions["open_content"].button
    assert not actions["open_attachment"].enabled
    assert panel._find_action_for_key("messages", (2, wx.WXK_RETURN), in_message_list=True) == "open_content"
    panel._run_action("messages", "open_content")
    panel._open_message_content.assert_called_once_with()
    assert "&links_section_label (&shortcut_key_tab)" in panel.telegram_help_lines("messages")

    panel._selected_message = lambda: message(FIRST, file_id=9)
    actions = {action.name: action for action in panel._actions("messages")}
    assert actions["open_attachment"].enabled and actions["open_attachment"].button
    assert actions["open_attachment"].label == "telegram_open_attachment"
