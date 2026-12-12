"""The window about a person and the list of the blocked, built for real and
never shown (CI, hidden desktop)."""

from unittest.mock import Mock

import pytest
import wx

from core.i18n import I18n
from telegram.panel_dialogs import InfoDialog
from telegram.people_dialog import BlockedPeopleDialog
from tests.conftest import destroy_now, hidden_frame
from tests.test_telegram_people_dialog_gui import press
from tests.test_telegram_selection import chats, raw_message, start  # noqa: F401 (fixtures)
from ui.accessible import split_mnemonic

pytestmark = pytest.mark.wxgui


@pytest.fixture
def frame(wx_app):
    frame = hidden_frame()
    frame.settings = {"general": {"language": "pl"}}
    frame.i18n = I18n(frame)
    yield frame
    destroy_now(frame)


@pytest.fixture
def blocked(frame):
    browser = Mock()
    dialog = BlockedPeopleDialog(frame, browser)
    dialog.focus = dialog.list
    dialog.FindFocus = lambda: dialog.focus
    yield dialog, browser
    dialog.Destroy()


def test_the_list_of_the_blocked_is_named_and_says_it_is_loading(blocked):
    dialog, _ = blocked
    assert dialog.GetTitle() == "Zablokowane osoby"
    assert dialog.list.GetPrevSibling().GetLabel() == dialog.i18n.t("channel_people_list")
    assert dialog.list.GetName() == split_mnemonic(dialog.i18n.t("channel_people_list"))[0]
    assert dialog.list.GetStrings() == [dialog.i18n.t("loading")] and not dialog.unblock.IsEnabled()
    dialog.show_rows(["Anna", "Ola"], "nobody")
    dialog.enable_commands(True)
    stops = [child for child in dialog.GetChildren() if child.AcceptsFocusFromKeyboard()]
    assert stops[:3] == [dialog.list, dialog.unblock, dialog.open_chat] and stops[3].GetId() == wx.ID_CANCEL
    assert [button.GetLabel() for button in (dialog.unblock, dialog.open_chat)] == ["Odblokuj", "Otwórz czat"]
    dialog.enable_commands(False)
    assert not dialog.unblock.IsEnabled() and not dialog.open_chat.IsEnabled()


def test_the_keys_of_the_list_of_the_blocked(blocked):
    dialog, browser = blocked
    dialog.show_rows(["Anna", "Ola"], "nobody")
    assert press(dialog, wx.WXK_RETURN)
    browser.show_person.assert_called_once_with()
    assert press(dialog, wx.WXK_DELETE)
    browser.unblock.assert_called_once_with()
    assert not press(dialog, wx.WXK_DELETE, wx.MOD_SHIFT) and not press(dialog, wx.WXK_DOWN)
    browser.load_more.assert_not_called()
    dialog.list.SetSelection(1)
    assert not press(dialog, wx.WXK_DOWN)
    browser.load_more.assert_called_once_with()
    dialog.focus = dialog.unblock  # Enter presses the button there
    assert not press(dialog, wx.WXK_RETURN) and not press(dialog, wx.WXK_DELETE)


def test_the_buttons_of_the_list_of_the_blocked(blocked):
    dialog, browser = blocked
    dialog.enable_commands(True)
    for button in (dialog.unblock, dialog.open_chat):
        button.ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
    browser.unblock.assert_called_once_with()
    browser.open_chat.assert_called_once_with()
    dialog.finish()  # not shown: nothing to close


def test_the_window_about_a_person_shows_only_what_can_be_done(frame):
    pressed = []
    commands = [(name, name.title(), lambda event, name=name: pressed.append(name))
                for name in ("report", "block", "add_contact")]
    dialog = InfoDialog(frame, "Profil", ["Nazwa: Anna"], commands)
    try:
        dialog.offer(block=True, report=False, add_contact=True)
        assert [button.IsShown() for button in dialog.buttons.values()] == [False, True, True]
        stops = [child for child in dialog.GetChildren() if child.IsShown() and child.AcceptsFocusFromKeyboard()]
        assert stops[:3] == [dialog.text, dialog.buttons["block"], dialog.buttons["add_contact"]]
        assert stops[3].GetId() == wx.ID_CLOSE == dialog.GetEscapeId()
        dialog.offer(block=True, report=True, add_contact=False)
        stops = [child for child in dialog.GetChildren() if child.IsShown() and child.AcceptsFocusFromKeyboard()]
        assert stops[:3] == [dialog.text, dialog.buttons["report"], dialog.buttons["block"]]
        assert dialog.text.GetName() == "Profil" and not dialog.text.IsEditable()
        button = dialog.buttons["block"]
        button.ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
        assert pressed == ["block"]
        dialog.text.SetInsertionPointEnd()
        dialog.show_lines(["Nazwa: Anna"])  # the same text leaves the cursor where it is
        assert dialog.text.GetInsertionPoint() == dialog.text.GetLastPosition()
        dialog.show_lines(["Nazwa: Anna", "To konto jest przez Ciebie zablokowane."])
        assert dialog.text.GetInsertionPoint() == 0 and "zablokowane" in dialog.text.GetValue()
    finally:
        dialog.Destroy()


def test_blocking_from_the_open_window_changes_its_text_and_button(frame, monkeypatch):
    from telegram import panel_block
    from telegram.modal_windows import any_open
    from tests.test_telegram_block import ANNA, Desk, add_private, make_people

    service = make_people()
    add_private(service, ANNA)
    panel = Desk(service)
    panel.i18n = frame.i18n
    asked = Mock(return_value=wx.YES)
    monkeypatch.setattr(panel_block.wx, "MessageBox", asked)
    seen = []

    def use():
        dialog, = (child for child in frame.GetChildren() if isinstance(child, InfoDialog))
        button = dialog.buttons["block"]
        try:
            seen.append((button.GetLabel(), dialog.text.GetValue().splitlines()[1:2]))
            button.ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
            service.process({"@type": "ok", "@extra": panel.sent("setMessageSenderBlockList")[0]["@extra"]})
            wx.CallLater(600, finish, dialog)  # after the result has been said
        except Exception:
            dialog.EndModal(wx.ID_CANCEL)
            raise

    def finish(dialog):
        button = dialog.buttons["block"]
        seen.append((button.GetLabel(), dialog.text.GetValue().splitlines()[1:2], button.IsShown()))
        dialog.EndModal(wx.ID_CLOSE)

    call = wx.CallLater(50, use)
    try:
        panel._open_person_info(ANNA, {}, parent=frame)
    finally:
        call.Stop()
    assert asked.call_args.args[:2] == ("Czy na pewno chcesz zablokować Anna?", "Zablokuj (Telegram)")
    assert seen == [("Zablokuj", ["Nazwa użytkownika: @anna"]),
                    ("Odblokuj", ["To konto jest przez Ciebie zablokowane."], True)]
    assert panel.statuses == [("telegram_block_done", "Anna")] and not any_open()


def test_blocking_in_the_window_about_the_person_of_the_open_chat_closes_both(chats, monkeypatch):  # noqa: F811
    from telegram.modal_windows import any_open

    panel, service = chats.panel, chats.service
    service.own_user_id = 900
    monkeypatch.setattr(wx, "MessageBox", Mock(return_value=wx.YES))
    chats.open(raw_message(1))
    panel.composer.ChangeValue("begun")
    chats.said()
    said = []

    def use():
        dialog, = (child for child in panel.GetChildren() if isinstance(child, InfoDialog))
        try:
            button = dialog.buttons["block"]
            button.ProcessEvent(wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId()))
            chats.answer("setMessageSenderBlockList")
            said.extend(chats.said())
        finally:
            giving_up.append(wx.CallLater(2000, lambda: dialog and dialog.IsModal() and dialog.EndModal(wx.ID_CANCEL)))

    giving_up = []
    call = wx.CallLater(50, use)
    try:
        panel._open_person_info(10, {})
        closed_by_itself = giving_up[0].IsRunning()
    finally:
        call.Stop()
        for other in giving_up:
            other.Stop()
    assert closed_by_itself and not any_open() and said == []
    assert panel._current_chat is None and not panel.messages_pane.IsShown()
    assert chats.focus is panel.chats_list and chats.labels("chats") == ["Basia", "Celina"]
    assert [text for text, _ in panel._drafts.values()] == ["begun"]
    loop = wx.GUIEventLoop()
    with wx.EventLoopActivator(loop):
        wx.CallLater(700, loop.Exit)
        loop.Run()
    assert chats.said() == ["Blocked: Anna. You will find them in Blocked people."]
