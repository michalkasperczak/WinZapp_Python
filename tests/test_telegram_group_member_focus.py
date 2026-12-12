from types import SimpleNamespace
from unittest.mock import Mock

import wx

from telegram.panel_dialogs import Choice, TelegramChoiceDialog
from ui.accessible import AccessibleMessagesListControl


def test_group_member_picker_starts_with_first_member_and_search_follows_in_tab_order(monkeypatch):
    results, search, layout = Mock(), Mock(), Mock()
    subject = SimpleNamespace(results=results, search=search, _visible=[Choice(1, "A member")])
    monkeypatch.setattr(wx, "StaticText", lambda dialog, label: label)
    TelegramChoiceDialog._layout_picker_fields(subject, layout, "Search", "Members", True)
    assert [call.args[0] for call in layout.Add.call_args_list] == ["Members", results, "Search", search]
    search.MoveAfterInTabOrder.assert_called_once_with(results)
    TelegramChoiceDialog._focus_initial_control(subject, True)
    results.SetFocus.assert_called_once_with()
    search.SetFocus.assert_not_called()

    subject._visible = []
    TelegramChoiceDialog._focus_initial_control(subject, True)
    search.SetFocus.assert_called_once_with()


def test_other_pickers_keep_their_search_first_order(monkeypatch):
    results, search, layout = Mock(), Mock(), Mock()
    subject = SimpleNamespace(results=results, search=search, _visible=[Choice(1, "A contact")])
    monkeypatch.setattr(wx, "StaticText", lambda dialog, label: label)
    TelegramChoiceDialog._layout_picker_fields(subject, layout, "Search", "Contacts", False)
    assert [call.args[0] for call in layout.Add.call_args_list] == ["Search", search, "Contacts", results]
    search.MoveAfterInTabOrder.assert_not_called()
    TelegramChoiceDialog._focus_initial_control(subject, False)
    search.SetFocus.assert_called_once_with()


def test_result_first_picker_names_the_list_and_focuses_it_after_showing():
    label = AccessibleMessagesListControl("Tematy")
    assert label.GetName(0) == (wx.ACC_OK, "Tematy")
    assert label.GetName(1)[0] == wx.ACC_NOT_IMPLEMENTED
    dialog = SimpleNamespace(IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: False,
                             _focus_initial_control=Mock())
    TelegramChoiceDialog._focus_visible_results(dialog)
    dialog._focus_initial_control.assert_not_called()
    dialog.IsShownOnScreen = lambda: True
    TelegramChoiceDialog._focus_visible_results(dialog)
    dialog._focus_initial_control.assert_called_once_with(True)
