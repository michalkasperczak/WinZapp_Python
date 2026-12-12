"""The people window built for real, never shown (CI, hidden desktop)."""

from unittest.mock import Mock

import pytest
import wx

from core.i18n import I18n
from telegram.people_dialog import TelegramPeopleDialog
from tests.conftest import destroy_now, hidden_frame
from ui.accessible import split_mnemonic

pytestmark = pytest.mark.wxgui


@pytest.fixture
def window(wx_app):
    frame = hidden_frame()
    frame.settings = {"general": {"language": "pl"}}
    frame.i18n = I18n(frame)
    browser = Mock()
    dialog = TelegramPeopleDialog(frame, browser, "Osoby")
    dialog.focus = dialog.list
    dialog.FindFocus = lambda: dialog.focus
    yield dialog, browser
    dialog.stop_search()
    dialog.Destroy()
    destroy_now(frame)


def press(dialog, key, modifiers=0):
    """Whether the window took the key for itself."""
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(key)
    event.SetAltDown(bool(modifiers & wx.MOD_ALT))
    event.SetShiftDown(bool(modifiers & wx.MOD_SHIFT))
    dialog._on_key(event)
    return not event.GetSkipped()


def test_every_control_is_named_by_the_text_created_just_before_it(window):
    dialog, _browser = window
    for control, key in ((dialog.list, "channel_people_list"), (dialog.search, "telegram_people_search")):
        label = control.GetPrevSibling()
        assert isinstance(label, wx.StaticText) and label.GetLabel() == dialog.i18n.t(key)
        assert control.GetName() == split_mnemonic(dialog.i18n.t(key))[0]
    assert dialog.list.GetStrings() == [dialog.i18n.t("loading")] and dialog.list.GetSelection() == 0
    assert dialog.status.GetLabel() == ""  # only the row says it is loading
    stops = [child for child in dialog.GetChildren() if child.AcceptsFocusFromKeyboard()]
    assert stops[:3] == [dialog.list, dialog.search, dialog.write]
    assert stops[3].GetId() == wx.ID_CANCEL
    assert dialog.write.GetLabel() == dialog.i18n.t("telegram_people_write")


def test_rows_come_and_go_under_the_selection(window):
    dialog, _browser = window
    dialog.show_rows(["Anna", "Ola"], "nobody")
    dialog.list.SetSelection(1)
    dialog.append_rows(["Piotr", "Zofia"])
    assert dialog.list.GetStrings() == ["Anna", "Ola", "Piotr", "Zofia"] and dialog.selected_index() == 1
    dialog.remove_row(0, "nobody")
    assert dialog.list.GetStrings()[dialog.selected_index()] == "Ola"
    dialog.remove_row(0, "nobody")
    assert dialog.list.GetStrings()[dialog.selected_index()] == "Piotr"
    dialog.list.SetSelection(1)
    dialog.remove_row(1, "nobody")
    assert dialog.list.GetStrings()[dialog.selected_index()] == "Piotr"
    dialog.remove_row(0, "nobody")
    assert dialog.list.GetStrings() == ["nobody"] and dialog.selected_index() == 0
    dialog.show_rows([], "nothing found")
    assert dialog.list.GetStrings() == ["nothing found"]


def test_the_keys_of_the_list(window):
    dialog, browser = window
    dialog.show_rows(["Anna", "Ola"], "nobody")
    assert press(dialog, wx.WXK_RETURN)
    browser.run_main.assert_called_once_with()
    assert not press(dialog, wx.WXK_RETURN, wx.MOD_ALT)
    assert not press(dialog, wx.WXK_DOWN)
    browser.load_more.assert_not_called()
    dialog.list.SetSelection(1)
    for key in (wx.WXK_DOWN, wx.WXK_PAGEDOWN, wx.WXK_END):
        assert not press(dialog, key)
    assert browser.load_more.call_count == 3
    press(dialog, wx.WXK_UP)
    assert browser.load_more.call_count == 3
    dialog.focus = dialog.write
    assert not press(dialog, wx.WXK_RETURN)
    browser.run_main.assert_called_once_with()


def test_searching_waits_for_a_pause_or_for_enter(window):
    dialog, browser = window
    dialog.focus = dialog.search
    dialog.search.SetValue("Ola")
    browser.search.assert_not_called()
    assert dialog._search_call is not None and dialog._search_call.IsRunning()
    assert press(dialog, wx.WXK_RETURN)
    browser.search.assert_called_once_with("Ola")
    assert dialog._search_call is None
    assert press(dialog, wx.WXK_DOWN) and not press(dialog, wx.WXK_DOWN, wx.MOD_SHIFT)
    dialog.search.SetValue("")
    dialog.finish()
    assert dialog._search_call is None and not dialog.IsModal()


def test_the_list_reports_its_selection_and_its_menu_key(window):
    dialog, browser = window
    dialog.show_rows(["Anna", "Ola"], "nobody")
    event = wx.CommandEvent(wx.wxEVT_LISTBOX, dialog.list.GetId())
    event.SetEventObject(dialog.list)
    dialog.list.GetEventHandler().ProcessEvent(event)
    browser.selection_changed.assert_called_once_with()
    menu = wx.ContextMenuEvent(wx.wxEVT_CONTEXT_MENU, dialog.list.GetId(), wx.DefaultPosition)
    menu.SetEventObject(dialog.list)
    dialog.list.GetEventHandler().ProcessEvent(menu)
    browser.show_menu.assert_called_once_with()
    click = wx.CommandEvent(wx.wxEVT_BUTTON, dialog.write.GetId())
    click.SetEventObject(dialog.write)
    dialog.write.GetEventHandler().ProcessEvent(click)
    browser.write.assert_called_once_with()


def test_write_is_available_only_for_somebody(window):
    dialog, _browser = window
    dialog.enable_write(False)
    assert not dialog.write.IsEnabled()
    dialog.enable_write(True)
    assert dialog.write.IsEnabled()


def test_the_question_before_removing_defaults_to_no(window, monkeypatch):
    dialog, _browser = window
    asked = Mock(side_effect=[wx.YES, wx.NO])
    monkeypatch.setattr(wx, "MessageBox", asked)
    assert dialog.confirm("Usunąć?", "Usuń") and not dialog.confirm("Usunąć?", "Usuń")
    _question, _title, style, parent = asked.call_args.args
    assert style & wx.NO_DEFAULT and style & wx.YES_NO and parent is dialog


def test_the_status_line_is_shown_in_full(window):
    dialog, _browser = window
    dialog.show_status("Wyświetlono osoby: 200 z 5000")
    assert dialog.status.GetLabelText() == "Wyświetlono osoby: 200 z 5000"
