"""Blocking people in Telegram: what TDLib tells, Ctrl+Shift+B, the window about
a person and the list of the blocked. Without windows; those are
test_telegram_block_gui.py's. Reports are test_telegram_report.py's."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.combined_chats import CombinedChat
from main_window.combined_chat_menus import run_combined_list_shortcut
from telegram import panel_block, panel_blocked_people
from telegram.modal_windows import native_window
from telegram.models import ChatKey
from telegram.panel_blocked_people import BlockedPeople, TelegramBlockedPeopleMixin
from telegram.panel_contacts import TelegramContactActionsMixin
from telegram.panel_group_members import TelegramGroupMembersMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_profiles import TelegramProfilesMixin
from telegram.panel_report import TelegramReportMixin
from tests.test_telegram_channels import CHANNEL, GROUP, add_supergroup
from tests.test_telegram_mute import key_event
from tests.test_telegram_panel_commands import Panel
from tests.test_telegram_people import View as PeopleView
from tests.test_telegram_people import add_user
from tests.test_telegram_service import make_service

ME, ANNA, BOT, GONE, TELEGRAM = 900, 1, 2, 4, 777000
MAIN = {"@type": "blockListMain"}
CTRL_SHIFT_B = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("B"))
TEXTS = {"block_confirm_msg": "block {name}?", "unblock_confirm_msg": "unblock {name}?",
         "telegram_people_shown": "{shown}/{total}", "shortcut_key_control": "Ctrl", "shortcut_key_shift": "Shift"}
I18N = SimpleNamespace(t=lambda key: TEXTS.get(key, key), language="en-US")


def add_private(service, user_id, **chat):
    service.process({"@type": "updateNewChat", "chat": {
        "@type": "chat", "id": user_id, "title": f"Chat {user_id}",
        "type": {"@type": "chatTypePrivate", "user_id": user_id},
        "positions": [{"list": {"@type": "chatListMain"}, "order": "5"}],
        "permissions": {"can_send_basic_messages": True}, **chat}})
    return service.chat(key(user_id))


def key(chat_id):
    return ChatKey("telegram", "account", chat_id)


def make_people():
    service, transport, events = make_service()
    service.transport, service.events = transport, events
    service.authorization_state = "authorizationStateReady"
    service.process({"@type": "updateOption", "name": "my_id", "value": {"@type": "optionValueInteger", "value": ME}})
    service.process({"@type": "updateOption", "name": "telegram_service_notifications_chat_id",
                     "value": {"@type": "optionValueInteger", "value": str(TELEGRAM)}})
    for user_id, name, username in ((ME, "Marek", ""), (ANNA, "Anna", "anna"), (TELEGRAM, "Telegram", "")):
        add_user(service, user_id, name, username)
    add_user(service, BOT, "Weather", "example_weather_bot", kind="userTypeBot")
    add_user(service, GONE, "", kind="userTypeDeleted")
    return service


@pytest.fixture
def service():
    return make_people()


LATER = []  # what wx.CallAfter was given; run by the test, or a failing assert in it would be lost


def settle():
    while LATER:
        action, args = LATER.pop(0)
        action(*args)


@pytest.fixture(autouse=True)
def called_after(monkeypatch):
    LATER.clear()
    monkeypatch.setattr(wx, "CallAfter", lambda action, *args: LATER.append((action, args)))
    monkeypatch.setattr(wx, "CallLater", lambda delay, action, *args: LATER.append((action, args)))
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))


@pytest.fixture
def box(monkeypatch):
    asked = Mock(return_value=wx.YES)
    monkeypatch.setattr(panel_block.wx, "MessageBox", asked)
    return asked


class Desk(Panel, TelegramProfilesMixin, TelegramOperationsMixin, TelegramContactActionsMixin,
           TelegramGroupMembersMixin, TelegramReportMixin, TelegramBlockedPeopleMixin):
    """A Telegram panel over a real service whose answers the test gives."""

    _can_add_contact = TelegramContactActionsMixin._can_add_contact
    _profile_for = TelegramProfilesMixin._profile_for

    def __init__(self, service, chat_id=ANNA):
        super().__init__()
        self._service, self.i18n = service, I18N
        self._current_chat = service.chat(key(chat_id))
        self.said, self.statuses, self.message, self.properties = [], [], None, {}
        self.chats_list, self.composer, self.chat_search = Mock(), Mock(), Mock()
        self._selection_is = lambda *args: True
        self.main_window = SimpleNamespace(settings={}, output=lambda text, **_: self.said.append(text), i18n=I18N,
                                           combined_chats_panel=SimpleNamespace(IsShownOnScreen=lambda: False))
        self._adding_contact, self._sponsor = set(), None
        self._text_answer = Mock(return_value="Anna")
        self._can_open_group_dialog = lambda: True
        self.restore_focus = Mock()
        self.messages_pane = SimpleNamespace(IsShown=lambda: True)
        self._command_view = lambda focus: "messages"
        self._refresh_chats, self._on_back, self._close_current_chat, self._show_pane = (Mock() for _ in range(4))

    def IsEnabled(self):
        return True

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True

    def _call_actions(self):
        return ()

    def _selected_message(self):
        return self.message

    def _properties_for(self, message):
        return self.properties

    def _set_status(self, key, **fields):
        self.statuses.append((key, fields.get("name")))

    def sent(self, name):
        return [request for request in self._service.transport.sent if request["@type"] == name]

    def answer(self, name, number=-1, **result):
        self._service.process({"@type": "ok", **result, "@extra": self.sent(name)[number]["@extra"]})
        settle()

    def refuse(self, name):
        self._service.process({"@type": "error", "code": 400, "message": "", "@extra": self.sent(name)[-1]["@extra"]})
        settle()


# What TDLib tells

def test_a_person_is_blocked_while_on_the_main_block_list(service):
    assert not add_private(service, ANNA).is_blocked
    for block_list, blocked in ((MAIN, True), ({"@type": "blockListStories"}, False), (MAIN, True), (None, False)):
        service.events.clear()
        service.process({"@type": "updateChatBlockList", "chat_id": ANNA, "block_list": block_list})
        assert service.is_blocked(ANNA) is service.chat(key(ANNA)).is_blocked is blocked
        assert [(event.kind, event.data) for event in service.events] == [("chats", None), ("block_changed", ANNA)]
        service.events.clear()
        service.process({"@type": "updateChatBlockList", "chat_id": ANNA, "block_list": block_list})
        assert service.events == []
    assert add_private(service, BOT, block_list=MAIN).is_blocked


def test_somebody_without_a_chat_is_known_by_their_full_info(service):
    service.process({"@type": "updateUserFullInfo", "user_id": ANNA, "user_full_info": {"block_list": MAIN}})
    assert service.is_blocked(ANNA)
    service.process({"@type": "updateUserFullInfo", "user_id": ANNA, "user_full_info": {}})
    assert not service.is_blocked(ANNA)


def test_only_other_people_and_bots_can_be_blocked(service):
    assert add_private(service, ANNA).can_block and add_private(service, BOT).can_block
    assert not add_private(service, ME).can_block and not add_private(service, TELEGRAM).can_block
    assert not add_supergroup(service, GROUP, channel=False).can_block
    assert not service.can_block(GONE) and not service.can_block(None)
    service.store_block(GONE, MAIN)  # may still be unblocked
    assert service.can_block(GONE)


def test_nobody_can_be_blocked_before_telegram_says_which_account_this_is():
    service, _, _ = make_service()
    add_user(service, ANNA, "Anna")
    assert not service.can_block(ANNA)


def test_blocking_is_remembered_once_telegram_agrees(service):
    sender = panel_block.user_sender(ANNA)
    future = service.set_blocked(sender, True)
    request = service.transport.sent[-1]
    assert (request["@type"], request["sender_id"], request["block_list"]) == ("setMessageSenderBlockList", sender, MAIN)
    assert not service.is_blocked(ANNA)
    service.process({"@type": "ok", "@extra": request["@extra"]})
    assert service.is_blocked(ANNA) and future.done()
    service.set_blocked(sender, False)
    request = service.transport.sent[-1]
    assert request["block_list"] is None
    service.process({"@type": "error", "code": 400, "message": "", "@extra": request["@extra"]})
    assert service.is_blocked(ANNA)


# Ctrl+Shift+B

def test_the_command_is_next_to_mute_in_the_menu_and_only_a_key_in_an_open_chat(service):
    add_private(service, ANNA)
    panel = Desk(service)
    panel._chat_in_view = lambda view: panel._current_chat
    names = [action.name for action in panel._chat_actions() if action.enabled and action.context]
    assert names[names.index("chat_mute") + 1] == "chat_block"
    assert "chat_block" in [action.name for action in panel._chat_actions("shared_chats")]
    assert "block_contact (Ctrl+Shift+B)" in panel.telegram_help_lines("chats")
    assert "block_contact (Ctrl+Shift+B)" in panel.telegram_help_lines("messages")
    assert not any(action.context for action in panel._actions("messages") if action.name == "chat_block")
    for view in ("chats", "messages", "shared_chats"):
        assert panel._find_action_for_key(view, CTRL_SHIFT_B, in_chat_list=True) == "chat_block"
    service.store_block(ANNA, MAIN)
    panel._current_chat = service.chat(key(ANNA))
    assert "unblock_contact (Ctrl+Shift+B)" in panel.telegram_help_lines("chats")


@pytest.mark.parametrize("blocked, question, done, failed", [
    (False, "block Chat 1?", "telegram_block_done", "block_contact_failed"),
    (True, "unblock Chat 1?", "telegram_unblock_done_chat", "unblock_contact_failed")])
def test_blocking_asks_first_and_tells_the_result(service, box, blocked, question, done, failed):
    add_private(service, ANNA, block_list=MAIN if blocked else None)
    panel = Desk(service)
    box.return_value = wx.NO
    panel._run_action("chats", "chat_block")
    assert not panel.sent("setMessageSenderBlockList") and panel.statuses == []
    box.return_value = wx.YES
    panel._run_action("chats", "chat_block")
    text, caption, style, parent = box.call_args.args
    assert text == question and parent is panel and style & wx.NO_DEFAULT
    assert caption == ("unblock_contact (Telegram)" if blocked else "block_contact (Telegram)")
    request, = panel.sent("setMessageSenderBlockList")
    assert request["block_list"] == (None if blocked else MAIN) and panel.statuses == []
    panel.answer("setMessageSenderBlockList")
    assert panel.statuses == [(done, "Chat 1")] and service.is_blocked(ANNA) is not blocked
    panel._change_block(panel_block.user_sender(ANNA), "Anna", not blocked, panel)
    panel.refuse("setMessageSenderBlockList")
    assert panel.statuses[-1] == (failed, None)
    assert not panel.sent("deleteChat") and not panel.sent("deleteChatHistory") and not panel.sent("addChatToList")


def test_of_a_chat_that_is_in_no_list_unblocking_says_nothing(service, box):
    add_private(service, ANNA, block_list=MAIN, positions=[])
    panel = Desk(service)
    panel._run_action("chats", "chat_block")
    panel.answer("setMessageSenderBlockList")
    assert panel.statuses == [("telegram_unblock_done", "Chat 1")]


def test_the_result_is_said_only_once_the_question_has_closed(service, box):
    add_private(service, ANNA)
    for answer, said in (("ok", "telegram_block_done"), ("error", "unblock_contact_failed")):
        panel = Desk(service)
        panel._run_action("chats", "chat_block")
        service.process({"@type": answer, "@extra": panel.sent("setMessageSenderBlockList")[-1]["@extra"]})
        action, args = LATER.pop(0)  # wx.CallAfter's
        action(*args)
        assert panel.statuses == [] and len(LATER) == 1  # wx.CallLater's
        settle()
        assert [name for name, _ in panel.statuses] == [said]


@pytest.mark.parametrize("view, asked", [("chats", "Chat 1"), ("messages", "Chat 2"), ("shared_chats", "Chat 900001")])
def test_the_key_is_about_the_chat_of_the_view_it_was_pressed_in(service, box, view, asked):
    add_user(service, 900001, "Ola")
    selected, opened, shared = (add_private(service, user_id) for user_id in (ANNA, BOT, 900001))
    panel = Desk(service, BOT)
    assert panel._current_chat == opened
    panel._selected_chat = lambda: selected
    panel.main_window.combined_chats_panel = SimpleNamespace(
        IsShownOnScreen=lambda: True, selected=lambda: CombinedChat(shared.key, "Ola"),
        sources=SimpleNamespace(telegram_chat=service.chat))
    panel._run_action(view, panel._find_action_for_key(view, CTRL_SHIFT_B, in_chat_list=True))
    box.assert_called_once()
    assert box.call_args.args[0] == f"block {asked}?"
    request, = panel.sent("setMessageSenderBlockList")
    assert request["sender_id"] == panel_block.user_sender(int(asked.split()[1]))


def test_an_account_closed_while_the_question_stood_blocks_nobody(service, box):
    add_private(service, ANNA)
    panel = Desk(service)

    def closed(*args):
        panel._service = None
        return wx.YES

    box.side_effect = closed
    panel._toggle_telegram_block()
    assert not [request for request in service.transport.sent if request["@type"] == "setMessageSenderBlockList"]


@pytest.mark.parametrize("chat_id, said", [
    (GROUP, "telegram_block_people_only"), (CHANNEL, "telegram_block_people_only"),
    (ME, "telegram_block_refused"), (TELEGRAM, "telegram_block_refused")])
def test_the_key_says_why_it_does_nothing(service, box, chat_id, said):
    for user_id in (ME, TELEGRAM):
        add_private(service, user_id)
    add_supergroup(service, GROUP, channel=False)
    add_supergroup(service, CHANNEL)
    panel = Desk(service, chat_id)
    for view, focus in (("chats", panel.chats_list), ("messages", panel.composer), ("messages", panel.messages_list)):
        assert panel._report_unavailable_key(view, CTRL_SHIFT_B, focus)
        assert panel.said.pop() == said
    # And on the same chat in All conversations.
    row = CombinedChat(key(chat_id), "Chat")
    window = SimpleNamespace(settings={}, i18n=I18N, output=Mock())
    combined = SimpleNamespace(window=window, i18n=I18N, list=SimpleNamespace(HasFocus=lambda: True),
                               sources=SimpleNamespace(telegram=panel, telegram_chat=service.chat),
                               selected=lambda: row)
    panel.main_window.combined_chats_panel = SimpleNamespace(IsShownOnScreen=lambda: True, selected=lambda: row,
                                                             sources=combined.sources)
    assert run_combined_list_shortcut(combined, key_event(ord("B"), wx.MOD_CONTROL | wx.MOD_SHIFT))
    window.output.assert_called_once_with(said, interrupt=True)
    box.assert_not_called()


def test_with_no_chat_the_key_is_only_unavailable(service):
    panel = Desk(service)
    assert panel._current_chat is None
    assert panel._report_unavailable_key("chats", CTRL_SHIFT_B, panel.chats_list)
    assert panel.said == ["telegram_command_unavailable_here"]


# The window about a person

class Window:
    """InfoDialog without a window; *play* is what its user does."""

    opened = []
    play = staticmethod(lambda window: None)

    def __init__(self, parent, title, lines, commands):
        self.parent, self.title, self.lines, self.ended = parent, title, lines, None
        self.handlers = {name: handler for name, _, handler in commands}
        self.buttons = {name: Mock(label=label) for name, label, _ in commands}
        self.shown = {}
        Window.opened.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ShowModal(self):
        Window.play(self)
        self.ended = self.ended or wx.ID_CLOSE

    def IsModal(self):
        return self.ended is None

    def IsEnabled(self):
        return True

    def EndModal(self, code):
        self.ended = code

    def show_lines(self, lines):
        self.lines = lines

    def offer(self, **offered):
        self.shown = offered

    def label(self):
        return self.buttons["block"].SetLabel.call_args.args[0]

    def press(self, name):
        assert self.shown[name]
        self.handlers[name](None)


@pytest.fixture
def window(monkeypatch):
    Window.opened, Window.play = [], staticmethod(lambda window: None)
    monkeypatch.setattr(panel_block, "InfoDialog", Window)
    monkeypatch.setattr(panel_block, "restore_focus", Mock())
    return Window


def open_window(panel, play=lambda window: None, view="chats", **info):
    Window.play = staticmethod(play)
    panel._on_profile(view)
    panel.answer("getUserFullInfo", **info)
    return Window.opened[-1]


def test_the_window_about_a_person_blocks_them_and_says_so(service, box, window):
    add_supergroup(service, GROUP, channel=False)
    panel = Desk(service, GROUP)  # a window about the sender of a message, which stays open
    panel.message = SimpleNamespace(key=key(GROUP), message_id=7, sender_id=ANNA, sender_is_chat=False,
                                    is_outgoing=False)
    seen = []

    def play(shown):
        seen.append((list(shown.lines), shown.label(), dict(shown.shown)))
        shown.press("block")
        panel_block.restore_focus.assert_called_once_with(shown.buttons["block"])
        assert box.call_args.args[0] == "block Anna?" and box.call_args.args[3] is shown
        panel.answer("setMessageSenderBlockList")
        seen.append((list(shown.lines), shown.label(), dict(shown.shown)))
        shown.press("block")
        assert box.call_args.args[0] == "unblock Anna?"
        panel.answer("setMessageSenderBlockList")
        seen.append((list(shown.lines), shown.label(), dict(shown.shown)))

    shown = open_window(panel, play, view="messages", bio={"text": "Hi"})
    lines = ["contact_name: Anna", "telegram_username: @anna", "telegram_public_link: https://t.me/anna",
             "about_label: Hi"]
    offered = {"block": True, "report": False, "add_contact": True}
    assert shown.title == "telegram_profile"
    assert list(shown.buttons) == ["report", "block", "add_contact"]  # blocking a stranger ends the first
    assert seen[0] == seen[2] == (lines, "block_contact", offered)
    assert seen[1] == ([lines[0], "telegram_blocked_line", *lines[1:]], "unblock_contact", offered)
    assert [name for name, _ in panel.statuses] == ["telegram_block_done", "telegram_unblock_done"]
    panel._on_back.assert_not_called()
    panel._close_current_chat.assert_not_called()


@pytest.mark.parametrize("view", ["chats", "messages"])
def test_the_window_about_the_person_of_a_chat_goes_with_the_chat(service, box, window, view):
    add_private(service, ANNA)
    panel = Desk(service)
    panel.message = SimpleNamespace(key=key(ANNA), message_id=7, sender_id=ANNA, sender_is_chat=False,
                                    is_outgoing=False)

    def play(shown):
        shown.press("block")
        panel._service.process({"@type": "ok", "@extra": panel.sent("setMessageSenderBlockList")[0]["@extra"]})
        action, args = LATER.pop(0)
        action(*args)
        assert shown.ended == wx.ID_CLOSE
        assert panel.statuses == []  # The screen reader would drop it as the window closes.

    open_window(panel, play, view=view)
    panel._on_back.assert_called_once_with()
    panel._refresh_chats.assert_called_once_with()
    assert panel.statuses == [("telegram_block_done", "Anna")]


def test_the_window_about_a_person_stays_open_when_they_are_unblocked(service, box, window):
    add_private(service, ANNA, block_list=MAIN)
    panel = Desk(service)

    def play(shown):
        shown.press("block")
        panel.answer("setMessageSenderBlockList")
        assert shown.ended is None and shown.label() == "block_contact"

    open_window(panel, play)
    assert panel.statuses == [("telegram_unblock_done_chat", "Anna")]
    panel._on_back.assert_not_called()


def test_somebody_blocked_without_a_chat_is_unblocked_from_a_senders_window(service, box, window):
    add_supergroup(service, GROUP, channel=False)
    panel = Desk(service, GROUP)
    panel.message = SimpleNamespace(key=key(GROUP), message_id=7, sender_id=ANNA, sender_is_chat=False,
                                    is_outgoing=False)
    service.process({"@type": "updateUserFullInfo", "user_id": ANNA, "user_full_info": {"block_list": MAIN}})

    def play(shown):
        assert "telegram_blocked_line" in shown.lines
        shown.press("block")
        assert box.call_args.args[0] == "unblock Anna?"

    open_window(panel, play, view="messages")
    assert panel.sent("setMessageSenderBlockList")[0]["sender_id"] == panel_block.user_sender(ANNA)


def test_the_window_about_oneself_or_telegram_has_nothing_to_press(service, window):
    for user_id in (ME, TELEGRAM):
        add_private(service, user_id)
        shown = open_window(Desk(service, user_id))
        assert not shown.shown["block"] and not shown.shown["report"]


def test_a_right_lost_while_the_window_was_open_is_said(service, box, window):
    add_private(service, ANNA)
    panel = Desk(service)

    def play(shown):
        service.own_user_id = ANNA
        shown.press("block")

    open_window(panel, play)
    box.assert_not_called()
    assert panel.statuses == [("telegram_block_refused", None)]


def test_adding_to_contacts_from_the_window_takes_the_button_away(service, window):
    add_private(service, ANNA)
    panel = Desk(service)

    def play(shown):
        shown.press("add_contact")
        assert panel._text_answer.call_args.kwargs["parent"] is shown
        add_user(service, ANNA, "Anna", "anna", is_contact=True)
        panel.answer("addContact")
        assert not shown.shown["add_contact"]

    open_window(panel, play)
    assert panel.statuses == [("telegram_contact_added", None)]


def test_the_window_opens_only_over_what_it_was_asked_from(service, window):
    add_private(service, ANNA)
    panel = Desk(service)
    panel._on_profile("chats")
    with native_window():
        panel.answer("getUserFullInfo")
    panel._selection_is = lambda *args: False
    panel._on_profile("chats")
    panel.answer("getUserFullInfo")
    assert window.opened == []
    panel._selection_is = lambda *args: True
    panel._on_profile("chats")
    panel.refuse("getUserFullInfo")  # What is known already is still shown.
    assert window.opened[0].lines[0] == "contact_name: Anna"


def test_a_result_after_the_window_is_only_spoken(service, box, window):
    add_private(service, ANNA)
    panel = Desk(service)
    shown = open_window(panel, lambda shown: shown.press("block"))
    lines = list(shown.lines)
    panel._on_back.assert_not_called()
    panel.answer("setMessageSenderBlockList")
    assert panel.statuses == [("telegram_block_done", "Anna")] and shown.lines == lines
    panel._on_back.assert_called_once_with()


# The list of the blocked

class BlockedView(PeopleView):
    def __init__(self, parent=None, browser=None):
        super().__init__(parent, browser)
        self.unblockable = False
        self.finish = Mock()

    def enable_commands(self, enabled):
        self.unblockable = enabled


@pytest.fixture
def blocked(service, monkeypatch):
    monkeypatch.setattr(panel_blocked_people, "is_on_top", lambda view: True)
    panel = Desk(service)
    browser = BlockedPeople(panel, service)
    browser.view = BlockedView(browser=browser)
    browser.load_more()
    return SimpleNamespace(panel=panel, service=service, browser=browser, view=browser.view)


def senders(*user_ids, total=None):
    return {"senders": [panel_block.user_sender(user_id) for user_id in user_ids],
            "total_count": len(user_ids) if total is None else total}


def test_the_list_reads_its_pages_as_one_gets_to_the_end(blocked):
    panel, view = blocked.panel, blocked.view
    request, = panel.sent("getBlockedMessageSenders")
    assert (request["block_list"], request["offset"], request["limit"]) == (MAIN, 0, 100)
    panel.answer("getBlockedMessageSenders", **senders(ANNA, GONE, total=3))
    assert view.rows == ["Anna, @anna", "telegram_deleted_account"] and view.unblockable
    assert view.status == panel.said[-1] == "2/3"
    assert blocked.service.is_blocked(ANNA) and blocked.service.is_blocked(GONE)
    blocked.browser.selection_changed()
    assert len(panel.sent("getBlockedMessageSenders")) == 1
    view.index = 1
    blocked.browser.selection_changed()
    blocked.browser.selection_changed()
    assert panel.sent("getBlockedMessageSenders")[1]["offset"] == 2
    panel.answer("getBlockedMessageSenders", **senders(BOT, total=3))
    assert view.rows[2] == "Weather, @example_weather_bot" and view.status == "3/3"
    view.index = 2
    blocked.browser.selection_changed()
    assert len(panel.sent("getBlockedMessageSenders")) == 2


def test_an_empty_or_failed_list_says_so(blocked):
    panel, view = blocked.panel, blocked.view
    panel.refuse("getBlockedMessageSenders")
    assert view.rows == ["telegram_action_failed"] == panel.said[-1:] and not view.unblockable
    blocked.browser.load_more()
    panel.answer("getBlockedMessageSenders", **senders())
    assert view.rows == ["telegram_blocked_nobody"] == panel.said[-1:] and not view.unblockable
    blocked.browser.show_person()
    blocked.browser.unblock()
    blocked.browser.open_chat()
    assert panel.said[-3:] == ["telegram_blocked_nobody"] * 3


def test_delete_asks_then_unblocks_somebody_whose_chat_is_gone(blocked, box):
    panel, view = blocked.panel, blocked.view
    panel.answer("getBlockedMessageSenders", **senders(ANNA, GONE))
    view.index = 1
    box.return_value = wx.NO
    blocked.browser.unblock()
    assert not panel.sent("setMessageSenderBlockList")
    box.return_value = wx.YES
    blocked.browser.unblock()
    assert box.call_args.args[0] == "unblock telegram_deleted_account?" and box.call_args.args[3] is view
    assert panel.sent("setMessageSenderBlockList")[0]["sender_id"] == panel_block.user_sender(GONE)
    assert len(view.rows) == 2  # until Telegram agrees
    panel.answer("setMessageSenderBlockList")
    assert view.rows == ["Anna, @anna"] and view.status == "1/1" and view.unblockable
    view.index = 0
    blocked.browser.unblock()
    panel.refuse("setMessageSenderBlockList")
    assert view.rows == ["Anna, @anna"] and panel.statuses[-1] == ("unblock_contact_failed", None)
    blocked.browser.unblock()
    panel.answer("setMessageSenderBlockList")
    assert view.rows == ["telegram_blocked_nobody"] and not view.unblockable


def test_enter_opens_the_window_about_the_person_whose_row_goes_once_unblocked(blocked, box, window):
    panel, view = blocked.panel, blocked.view
    panel.answer("getBlockedMessageSenders", **senders(ANNA, BOT))

    def play(shown):
        assert shown.parent is view and shown.label() == "unblock_contact"
        shown.press("block")
        panel.answer("setMessageSenderBlockList")
        assert len(view.rows) == 2 and shown.label() == "block_contact"

    Window.play = staticmethod(play)
    blocked.browser.show_person()
    panel.answer("getUserFullInfo", bio={})
    assert view.rows == ["Weather, @example_weather_bot"]
    # Unblocked only once that window is closed; blocked again, the row stays.
    Window.play = staticmethod(lambda shown: shown.press("block"))
    blocked.browser.show_person()
    panel.answer("getUserFullInfo", bio={})
    assert view.rows == ["Weather, @example_weather_bot"]
    panel.answer("setMessageSenderBlockList")
    assert view.rows == ["telegram_blocked_nobody"]


def test_a_blocked_channel_can_be_unblocked_too(blocked, box, monkeypatch):
    shown = Mock()
    monkeypatch.setattr(panel_blocked_people, "show_profile_text", shown)
    add_supergroup(blocked.service, CHANNEL)
    panel, view = blocked.panel, blocked.view
    sender = {"@type": "messageSenderChat", "chat_id": CHANNEL}
    panel.answer("getBlockedMessageSenders", senders=[sender], total_count=1)
    blocked.browser.show_person()
    assert shown.call_args.args[0] is view and shown.call_args.args[2][0] == "contact_name: Chat -1001"
    blocked.browser.unblock()
    assert panel.sent("setMessageSenderBlockList")[0]["sender_id"] == sender
    panel.answer("setMessageSenderBlockList")
    assert view.rows == ["telegram_blocked_nobody"]
    assert blocked.service.chat_is_listed(CHANNEL)  # as before: a channel is never hidden
    assert panel.statuses == [("telegram_unblock_done", "Chat -1001")]


LAST = {"id": 71, "chat_id": ANNA, "date": 4}


def test_open_chat_shows_a_chat_that_is_known_at_once(blocked):
    panel, view = blocked.panel, blocked.view
    add_private(blocked.service, ANNA, block_list=MAIN, last_message=LAST)
    panel.answer("getBlockedMessageSenders", **senders(ANNA))
    blocked.browser.open_chat()
    assert blocked.browser.chat_to_open.key == key(ANNA)
    view.finish.assert_called_once_with()
    assert not panel.sent("createPrivateChat")


def test_open_chat_asks_telegram_for_one_it_has_not_told_of(blocked):
    panel, view = blocked.panel, blocked.view
    panel.answer("getBlockedMessageSenders", **senders(ANNA, BOT))
    blocked.browser.open_chat()
    request, = panel.sent("createPrivateChat")
    assert (request["user_id"], request["force"]) == (ANNA, False)
    raw = {"@type": "chat", "id": ANNA, "title": "Anna", "type": {"@type": "chatTypePrivate", "user_id": ANNA}}
    panel.answer("createPrivateChat", **raw)
    assert panel.statuses == [("telegram_blocked_no_chat", None)] and blocked.browser.chat_to_open is None
    view.finish.assert_not_called()
    blocked.browser.open_chat()
    panel.answer("createPrivateChat", **raw, last_message=LAST)
    assert blocked.browser.chat_to_open.key == key(ANNA) and blocked.service.is_blocked(ANNA)
    assert blocked.service.chats() == []
    view.finish.assert_called_once_with()
    view.index = 1
    blocked.browser.open_chat()
    panel.refuse("createPrivateChat")
    assert panel.statuses[1:] == [("telegram_blocked_no_chat", None)]


def test_open_chat_of_a_blocked_channel(blocked):
    add_supergroup(blocked.service, CHANNEL)
    panel = blocked.panel
    panel.answer("getBlockedMessageSenders", total_count=1,
                 senders=[{"@type": "messageSenderChat", "chat_id": CHANNEL}])
    blocked.browser.open_chat()
    assert not panel.sent("getChat")  # It is known already, with a message.
    assert blocked.browser.chat_to_open.key == key(CHANNEL)


def test_open_chat_does_nothing_during_a_recording_or_once_the_window_has_gone(blocked, monkeypatch):
    panel, view = blocked.panel, blocked.view
    add_private(blocked.service, ANNA, block_list=MAIN)
    panel.answer("getBlockedMessageSenders", **senders(ANNA))
    panel._voice_state, panel._voice_busy_status = "recording", lambda: "busy"
    blocked.browser.open_chat()
    assert panel.said[-1] == "busy" and not panel.sent("createPrivateChat")
    panel._voice_state = "idle"
    blocked.browser.open_chat()
    monkeypatch.setattr(panel_blocked_people, "is_on_top", lambda view: False)
    panel.answer("createPrivateChat", **{"@type": "chat"}, id=ANNA, last_message=LAST)
    assert blocked.browser.chat_to_open is None and panel.statuses == []
    view.finish.assert_not_called()


def test_a_page_after_the_window_or_the_account_is_gone_is_dropped(blocked):
    view = blocked.view
    blocked.panel._service = None
    request, = [request for request in blocked.service.transport.sent if request["@type"] == "getBlockedMessageSenders"]
    blocked.service.process({"@type": "messageSenders", **senders(ANNA), "@extra": request["@extra"]})
    settle()
    assert view.rows == ["loading"] and blocked.panel.said == []


def test_the_navigation_list_leads_to_the_blocked_people(service, monkeypatch):
    opened = []

    class Dialog(BlockedView):
        @staticmethod
        def play(view):
            opened.append(view)

    monkeypatch.setattr(panel_blocked_people, "BlockedPeopleDialog", Dialog)
    panel = Desk(service)
    assert panel.navigation_row_labels()["blocked_people"] == "telegram_blocked_people"
    assert "telegram_blocked_people" in panel.telegram_help_lines("chats")
    assert not any(action.name == "blocked_people" and action.context for action in panel._actions("chats"))
    panel.run_navigation_row("blocked_people")
    assert len(opened) == 1 and panel.sent("getBlockedMessageSenders")
    with native_window():
        panel.run_navigation_row("blocked_people")
    panel._can_open_group_dialog = lambda: False
    panel.run_navigation_row("blocked_people")
    assert len(opened) == 1
