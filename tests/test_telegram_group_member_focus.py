from types import SimpleNamespace
from unittest.mock import Mock

import wx

from telegram import panel_group_members
from telegram.models import ChatKey, ChatPreview
from telegram.panel_dialogs import Choice, TelegramChoiceDialog
from telegram.profiles import Profile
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


def test_group_members_request_result_first_for_both_menu_entry_points(monkeypatch):
    group = ChatPreview(ChatKey("telegram", "local", -20), "Group", "", 0, 0, True, "chatTypeBasicGroup")
    member = {"member_id": {"@type": "messageSenderUser", "user_id": 10}}
    service = SimpleNamespace(group_reference=lambda key: ("basic_group", 20),
                              request=Mock(return_value={"members": [member]}),
                              member_identity=lambda sender: Profile("Member name", 10))
    chooser = Mock(return_value=[])
    monkeypatch.setattr(panel_group_members, "choose", chooser)
    panel = SimpleNamespace(_selected_chat=lambda: group, _current_chat=group, _service=service,
                            _group_selection_is=lambda view, key: key == group.key, i18n=SimpleNamespace(t=str),
                            _after_operation=lambda result, success, **kwargs: success(result))
    for view in ("chats", "current"):
        panel_group_members.TelegramGroupMembersMixin._on_group_members(panel, view)
        assert chooser.call_args.kwargs == {"results_first": True}
        assert [choice.label for choice in chooser.call_args.args[3]] == ["Member name"]
