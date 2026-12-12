"""Telegram's chat list, its New conversation window and the channel info
window, built for real and never shown (CI, hidden desktop)."""

from unittest.mock import Mock

import pytest
import wx

from core.i18n import I18n
from telegram.panel_channels import ChannelInfoDialog
from telegram.panel_dialogs import Choice, ProfileTextDialog, TelegramChoiceDialog
from tests.conftest import destroy_now, hidden_frame
from ui.telegram_panel import TelegramPanel

pytestmark = pytest.mark.wxgui


@pytest.fixture
def frame(wx_app):
    frame = hidden_frame()
    frame.settings = {"general": {"language": "pl"}}
    frame.i18n = I18n(frame)
    frame.account_id, frame.output = "account", Mock()
    yield frame
    destroy_now(frame)


def stops(window):
    """Where Tab stops, in its order."""
    return [child for child in window.GetChildren() if child.IsShown() and child.AcceptsFocusFromKeyboard()]


def press(button):
    event = wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId())
    event.SetEventObject(button)
    button.GetEventHandler().ProcessEvent(event)


# The channel info window

def test_the_info_window_tabs_from_the_text_through_its_buttons_to_close(frame):
    dialog = ChannelInfoDialog(frame, "Informacje", ["Nazwa: News", "Opis: Daily"])
    assert dialog.text.GetValue() == "Nazwa: News\nOpis: Daily" and not dialog.text.IsEditable()
    assert dialog.text.GetName() == "Informacje"
    *stopped, close = stops(dialog)
    assert stopped == [dialog.text, dialog.edit_button, dialog.people_button]
    assert close.GetId() == wx.ID_CLOSE == dialog.GetEscapeId()
    assert dialog.edit_button.GetLabel() == frame.i18n.t("channels_edit")
    assert dialog.people_button.GetLabel() == frame.i18n.t("channels_people")
    dialog.Destroy()


@pytest.mark.parametrize("edit, people", [(True, False), (False, True), (False, False)])
def test_the_info_window_shows_only_the_buttons_it_offers(frame, edit, people):
    dialog = ChannelInfoDialog(frame, "Informacje", ["News"])
    dialog.offer(edit=edit, people=people)
    assert [button in stops(dialog) for button in (dialog.edit_button, dialog.people_button)] == [edit, people]
    dialog.Destroy()


def test_the_info_window_takes_new_text_and_returns_to_its_start(frame):
    dialog = ChannelInfoDialog(frame, "Informacje", ["Nazwa: News", "Opis: Daily"])
    dialog.text.SetInsertionPoint(8)
    dialog.show_lines(["Nazwa: News", "Opis: Daily"])
    assert dialog.text.GetInsertionPoint() == 8  # unchanged: the reader stays where they were
    dialog.show_lines(["Nazwa: World"])
    assert dialog.text.GetValue() == "Nazwa: World" and dialog.text.GetInsertionPoint() == 0
    dialog.Destroy()


def test_a_plain_info_window_has_only_its_text_and_close(frame):
    dialog = ProfileTextDialog(frame, "Profil", ["Anna"])
    assert [type(control) for control in stops(dialog)] == [wx.TextCtrl, wx.Button]
    dialog.Destroy()


# The New conversation window

def test_the_new_chat_windows_buttons_follow_the_list_and_give_their_command(frame):
    commands = (("group", "Utwórz &grupę"), ("join", "Dołącz przez lin&k"))
    dialog = TelegramChoiceDialog(frame, "Nowy czat", "Nowy czat", [Choice(1, "Anna")], commands=commands)
    group, join = dialog.command_buttons
    search, results, *buttons = stops(dialog)
    assert (search, results) == (dialog.search, dialog.results)
    assert buttons[:3] == [group, join, dialog.ok] and buttons[3].GetId() == wx.ID_CANCEL
    assert [group.GetLabel(), join.GetLabel()] == [label for _, label in commands]
    assert dialog.selected_values() == [1]
    ended = dialog.EndModal = Mock()
    press(join)
    ended.assert_called_once_with(wx.ID_OK)
    assert dialog.selected_values() == ["join"]
    dialog.Destroy()


def test_an_ordinary_choice_has_no_such_buttons(frame):
    dialog = TelegramChoiceDialog(frame, "Kontakty", "Kontakty", [Choice(1, "Anna")])
    assert len(stops(dialog)) == 4 and not dialog.command_buttons
    dialog.Destroy()


# The chat list

@pytest.fixture
def panel(frame):
    return TelegramPanel(frame, frame, (1, "hash"))


def test_the_lists_buttons_stand_between_the_search_and_the_list(frame, panel):
    panel._show_pane("chats", focus=False)
    assert stops(panel.chats_pane) == [panel.chat_search, panel.public_search_button, panel.new_chat_button,
                                       panel.chat_filter_button, panel.chats_list]
    for button, label, shortcut in ((panel.new_chat_button, "new_conversation", "Ctrl+N"),
                                    (panel.chat_filter_button, "conv_filter_label", "Alt+Shift+F")):
        assert button.GetLabel() == frame.i18n.t(label)
        assert button.GetAccessible().GetKeyboardShortcut(0) == (wx.ACC_OK, shortcut)


def test_the_search_and_filter_buttons_run_what_left_the_menu(panel):
    searched, filtered = panel._on_search_public, panel._choose_chat_filter = Mock(), Mock()
    panel._service = Mock(authorization_state="authorizationStateReady")
    press(panel.public_search_button)
    press(panel.chat_filter_button)
    searched.assert_called_once_with()
    filtered.assert_called_once_with()
    panel._service = None


def test_the_new_chat_button_opens_the_new_chat_window(panel, monkeypatch):
    opened = panel._on_new_telegram_chat = Mock()
    panel._service = Mock(authorization_state="authorizationStateReady")
    press(panel.new_chat_button)
    opened.assert_called_once_with()
    panel._voice_state = "recording"
    press(panel.new_chat_button)
    opened.assert_called_once_with()
    panel.main_window.output.assert_called_once_with(panel.i18n.t(panel._voice_busy_status()))
    panel._voice_state, panel._service = "idle", None


def test_the_lists_buttons_follow_the_language(frame, panel):
    frame.settings["general"]["language"] = "en-US"
    frame.i18n.get_language()
    panel.refresh_labels()
    assert panel.new_chat_button.GetLabel() == "New chat"
    assert panel.chat_filter_button.GetLabel() == "Filter chats"


def test_the_chat_list_still_gets_the_focus_when_its_pane_is_shown(panel):
    focused = []
    panel.IsShownOnScreen = lambda: True
    panel.chats_list.SetFocus = lambda: focused.append("list")
    panel.new_chat_button.SetFocus = lambda: focused.append("button")
    panel._show_pane("chats", focus=False)
    panel.restore_focus()
    assert focused == ["list"]
