"""The people window of a Telegram group or channel, without a window: what
is listed, read, said and offered (PeopleBrowser and people.py). The window
itself is test_telegram_people_dialog_gui.py's."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram import panel_group_members, panel_operations
from telegram.modal_windows import end_windows
from telegram.models import ChatKey
from telegram.panel_contacts import TelegramContactActionsMixin
from telegram.panel_group_members import PeopleBrowser, TelegramGroupMembersMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.people import (CHAT, DELETED, USER, PeopleList, Person, can_remove, main_command, person_commands,
                             person_from_td, person_label, summary)
from telegram.profiles import Profile
from telegram.service import TelegramError
from tests.test_telegram_channels import CHANNEL, GROUP, add_supergroup
from tests.test_telegram_feature_actions import Panel as CatalogPanel
from tests.test_telegram_service import make_service
from ui import telegram_panel
from ui.telegram_panel import TelegramPanel

OWNER = {"@type": "chatMemberStatusCreator", "is_member": True}
MEMBER = {"@type": "chatMemberStatusMember"}
BASIC = -55
ME = 900
TEXTS = {"telegram_people_shown": "{shown}/{total}", "channel_people_title": "People of {name}",
         "telegram_people_remove_confirm": "remove {name} from {chat}?",
         "telegram_people_block_confirm": "block {name} in {chat}?", "telegram_people_removed": "{name} removed",
         "telegram_people_remove_deleted": "remove this deleted account from {chat}?",
         "telegram_people_blocked": "{name} blocked", "telegram_people_remove_failed": "{name} not removed",
         "telegram_people_no_rights": "{name}: no rights", "telegram_people_write": "&Write",
         "telegram_group_owner": "group owner", "group_admin": "group admin", "channel_role_owner": "owner",
         "channel_role_admin": "admin", "shortcut_key_enter": "Enter"}
I18N = SimpleNamespace(t=lambda key: TEXTS.get(key, key))


def admin(*, restrict=True, can_be_edited=False):
    return {"@type": "chatMemberStatusAdministrator", "can_be_edited": can_be_edited,
            "rights": {"can_restrict_members": restrict}}


def member(user_id, status=MEMBER):
    return {"@type": "chatMember", "member_id": {"@type": "messageSenderUser", "user_id": user_id}, "status": status}


def add_user(service, user_id, name, username="", kind="userTypeRegular", **fields):
    service.process({"@type": "updateUser", "user": {
        "id": user_id, "first_name": name, "type": {"@type": kind},
        "usernames": {"active_usernames": [username] if username else []}, **fields}})


def private_chat(user_id):
    return {"@type": "chat", "id": user_id, "title": "Anna",
            "type": {"@type": "chatTypePrivate", "user_id": user_id},
            "permissions": {"can_send_basic_messages": True}}


class View:
    """TelegramPeopleDialog without a window; *play* is what its user does."""

    play = staticmethod(lambda view: None)

    def __init__(self, parent=None, browser=None, title=""):
        self.browser, self.title = browser, title
        self.rows, self.index, self.status, self.writable = ["loading"], 0, "loading", False
        self.yes, self.questions, self.menus, self.chosen = True, [], [], ""
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True

    def ShowModal(self):
        type(self).play(self)

    def IsModal(self):
        return not self.closed

    def IsEnabled(self):
        return True

    def EndModal(self, code):
        self.closed = True

    def selected_index(self):
        return self.index

    def show_rows(self, rows, placeholder, selected=0):
        self.rows, self.index = list(rows) or [placeholder], selected

    def append_rows(self, rows):
        self.rows += rows

    def remove_row(self, index, placeholder):
        del self.rows[index]
        self.rows = self.rows or [placeholder]
        self.index = min(self.index, len(self.rows) - 1)

    def show_status(self, text):
        self.status = text

    def enable_write(self, enabled):
        self.writable = enabled

    def popup(self, entries):
        assert self.browser._asking  # nothing may close the window under its menu
        self.menus.append(dict(entries))
        return self.chosen

    def confirm(self, question, title):
        self.questions.append((question, title))
        return self.yes

    def finish(self):
        self.closed = True

    def stop_search(self):
        pass


class Panel(TelegramGroupMembersMixin, TelegramOperationsMixin, TelegramContactActionsMixin):
    def __init__(self, service, chat=None):
        self._service, self._current_chat, self.i18n = service, chat, I18N
        self.said, self.statuses = [], []
        self._selected_chat = lambda: self._current_chat
        self.combined = SimpleNamespace(
            can_show=Mock(return_value=True), IsShownOnScreen=lambda: True, selected=lambda: None,
            sources=SimpleNamespace(telegram_chat=service.chat))
        self.main_window = SimpleNamespace(output=self.said.append, combined_chats_panel=self.combined)
        self.restore_focus = Mock()
        self._adding_contact = set()
        self._text_answer = Mock(return_value="Ania")
        self._focus_composer = Mock()
        self._schedule_chat_refresh = Mock()
        self.recording = False
        self.shown = True

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return self.shown

    def _set_status(self, key, **kwargs):
        self.statuses.append(key)

    def _voice_pending(self):
        return self.recording

    def _voice_busy_status(self):
        return "recording_in_progress"

    def _open_chat_preview(self, chat):
        self._current_chat = chat


class Stage:
    """A service with people in it, and the people window over it."""

    def __init__(self, monkeypatch, chat_id=CHANNEL, status=OWNER):
        monkeypatch.setattr(wx, "CallAfter", lambda action, *args: action(*args))
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
        self.service, self.transport, _ = make_service()
        self.service.own_user_id = ME
        for user_id, name, username in ((ME, "Marek", ""), (1, "Anna", "anna"), (2, "Ola", ""), (3, "Piotr", "")):
            add_user(self.service, user_id, name, username)
        add_user(self.service, 4, "", kind="userTypeDeleted")
        if chat_id == BASIC:
            self.service.process({"@type": "updateBasicGroup", "basic_group": {
                "id": 55, "is_active": True, "status": status}})
            self.service.process({"@type": "updateNewChat", "chat": {
                "@type": "chat", "id": BASIC, "title": "Family", "type": {
                    "@type": "chatTypeBasicGroup", "basic_group_id": 55}, "positions": []}})
            self.chat = self.service.chat(ChatKey("telegram", "account", BASIC))
        else:
            self.chat = add_supergroup(self.service, chat_id, status, channel=chat_id == CHANNEL)
        self.panel = Panel(self.service, self.chat)
        kind, group_id = self.service.group_reference(self.chat.key)
        self.browser = PeopleBrowser(self.panel, self.service, self.chat, kind, group_id, "chats")
        self.view = self.browser.view = View(browser=self.browser)

    def sent(self, name):
        return [request for request in self.transport.sent if request["@type"] == name]

    def answer(self, name, number=-1, **result):
        request = self.sent(name)[number]
        self.service.process({"@type": "result", **result, "@extra": request["@extra"]})

    def refuse(self, name, message="", code=400):
        self.service.process({"@type": "error", "code": code, "message": message,
                              "@extra": self.sent(name)[-1]["@extra"]})

    def open(self, members=(), total=None):
        """The window open, with the first people already read."""
        self.browser.start()
        self.answer("getSupergroupFullInfo", can_get_members=True)
        self.page(members, total)
        return self

    def page(self, members, total=None, number=-1):
        self.answer("getSupergroupMembers", number, members=list(members),
                    total_count=len(members) if total is None else total)


FOUR = [member(ME, OWNER), member(1), member(2, admin()), member(3)]


@pytest.fixture
def stage(monkeypatch):
    return Stage(monkeypatch).open(FOUR)


@pytest.fixture
def large(monkeypatch):
    """A channel of which Telegram has given only the first page."""
    return Stage(monkeypatch).open(FOUR, total=500)


# Rows

def person(kind=USER, number=1, status="chatMemberStatusMember", **fields):
    return Person(kind, number, "Anna", status=status, **fields)


def test_a_row_says_name_username_and_role_but_never_an_id():
    profiles = {1: Profile("Anna", 1, username="anna"), 2: Profile("Ola", 2), 3: Profile("", 3, username="jan"),
                4: Profile("", 4)}

    def rows(channel):
        people = [person_from_td(raw, lambda sender: profiles.get(sender.get("user_id")), lambda user_id: "", I18N)
                  for raw in (member(1, OWNER), member(2, admin()), member(3), member(4))]
        return [person_label(one, I18N, channel=channel) for one in people]

    assert rows(False) == ["Anna, @anna, group owner", "Ola, group admin", "@jan", "unknown_contact"]
    assert rows(True)[:2] == ["Anna, @anna, owner", "Ola, admin"]


@pytest.mark.parametrize("raw", [
    {}, {"member_id": {"@type": "messageSenderUser", "user_id": 0}}, {"member_id": {"@type": "somethingNew"}},
    member(77),  # somebody Telegram told nothing about
])
def test_who_cannot_be_named_has_no_row(raw):
    assert person_from_td(raw, lambda sender: None, lambda user_id: None, I18N) is None


@pytest.mark.parametrize("kind", ["userTypeDeleted", "userTypeUnknown"])
def test_a_deleted_account_is_called_that(kind):
    one = person_from_td(member(4), lambda sender: Profile("", 4), lambda user_id: kind, I18N)
    assert one.kind == DELETED and person_label(one, I18N, channel=True) == "telegram_deleted_account"


def test_a_chat_among_the_members_goes_by_its_title():
    raw = {"member_id": {"@type": "messageSenderChat", "chat_id": -9}, "status": OWNER}
    one = person_from_td(raw, lambda sender: Profile("News"), lambda user_id: None, I18N)
    assert one.kind == CHAT and one.sender() == raw["member_id"]


# What may be done with each

@pytest.mark.parametrize("mine, one, allowed", [
    (OWNER, person(), True),
    (OWNER, person(kind=DELETED), True),
    (OWNER, person(status="chatMemberStatusRestricted"), True),
    (OWNER, person(status="chatMemberStatusAdministrator", can_be_edited=True), True),
    (admin(), person(), True),
    (admin(restrict=False), person(), False),
    (admin(), person(status="chatMemberStatusAdministrator"), False),
    (admin(), person(status="chatMemberStatusCreator"), False),
    (OWNER, person(number=ME), False),
    (OWNER, person(kind=CHAT), False),
    (OWNER, person(status="chatMemberStatusBanned"), False),
    (OWNER, person(status="chatMemberStatusLeft"), False),
    (OWNER, person(status=""), False),
    (MEMBER, person(), False),
    ({}, person(), False),
    (None, person(), False),
])
def test_who_may_be_removed(mine, one, allowed):
    assert can_remove(one, mine, ME) is allowed


def test_nobody_is_removed_while_this_account_is_unknown():
    assert not can_remove(person(), OWNER, None)


@pytest.mark.parametrize("one, fields, commands", [
    (person(mention="@anna"), {"can_add": True, "removable": True, "can_block": True},
     ("write", "profile", "copy_name", "copy_username", "add_contact", "remove", "block")),
    (person(), {"removable": True}, ("write", "profile", "copy_name", "remove")),
    (person(number=ME, mention="@me"), {}, ("profile", "copy_name", "copy_username")),
    (person(kind=CHAT), {}, ("profile", "copy_name")),
    # Who has no account cannot come back, so there is nothing to block.
    (person(kind=DELETED), {"removable": True, "can_block": True}, ("remove",)),
    (person(kind=DELETED), {"can_block": True}, ()),
])
def test_commands_offered(one, fields, commands):
    assert person_commands(one, own_user_id=ME, **fields) == commands


@pytest.mark.parametrize("commands, main", [
    (("write", "profile"), "write"), (("profile", "copy_name"), "profile"), (("remove", "block"), ""), ((), "")])
def test_enter_never_removes_anybody(commands, main):
    assert main_command(commands) == main


# Pages

def test_pages_are_put_together_without_repeating_anybody():
    people = PeopleList()
    assert people.add([person(number=1), person(number=2)], received=3, total=6) == people.people
    assert people.more and people.offset == 3
    assert [one.sender_id for one in people.add([person(number=2), person(number=3)], received=2, total=6)] == [3]
    assert people.more
    assert people.add([person(number=3)], received=1, total=9) == [] and not people.more
    assert people.total == 9 and len(people.people) == 3


def test_a_removed_person_leaves_the_count_and_the_next_page_moves_up():
    people = PeopleList()
    people.add([person(number=1), person(number=2)], received=2, total=5)
    assert people.remove(person(number=1).key) == 0
    assert (people.total, people.offset, len(people.people)) == (4, 1, 1)
    assert people.remove(person(number=1).key) == -1 and people.total == 4


def test_the_summary_says_when_telegram_keeps_people_to_itself():
    people = PeopleList()
    people.add([person()], received=1, total=1)
    assert summary(people, I18N) == "1/1"
    people = PeopleList()
    people.add([person()], received=1, total=5000)
    assert summary(people, I18N) == "1/5000"
    people.add([], received=0, total=5000)
    assert summary(people, I18N) == "1/5000. telegram_people_partial"
    assert not people.complete
    found = PeopleList("an")
    found.add([person()], received=1, total=3)
    found.add([], received=0, total=3)
    assert summary(found, I18N) == "1/3"


# Reading

def test_a_channel_is_read_once_telegram_allows_it(stage):
    request, = stage.sent("getSupergroupMembers")
    assert request["filter"] == {"@type": "supergroupMembersFilterRecent"}
    assert (request["supergroup_id"], request["offset"], request["limit"]) == (1001, 0, 200)
    assert stage.view.rows == ["Marek, owner", "Anna, @anna", "Ola, admin", "Piotr"]
    assert stage.view.status == "4/4" and stage.panel.said == ["4/4"]


def test_a_refusal_is_the_lists_only_row(monkeypatch):
    stage = Stage(monkeypatch)
    stage.browser.start()
    stage.answer("getSupergroupFullInfo", can_get_members=False)
    assert stage.view.rows == ["channel_people_unavailable"] and not stage.sent("getSupergroupMembers")
    stage.browser.search("anna")
    assert stage.view.rows == ["channel_people_unavailable"] and not stage.sent("getSupergroupMembers")
    assert not stage.service.can_view_group_members(stage.chat.key)


@pytest.mark.parametrize("request_name", ["getSupergroupFullInfo", "getSupergroupMembers"])
def test_a_failed_first_read_says_so(monkeypatch, request_name):
    stage = Stage(monkeypatch)
    stage.browser.start()
    if request_name == "getSupergroupMembers":
        stage.answer("getSupergroupFullInfo", can_get_members=True)
    stage.refuse(request_name)
    assert stage.view.rows == ["channel_people_unavailable"]
    assert stage.panel.said == ["channel_people_unavailable"]
    assert stage.browser.selected() is None and not stage.view.writable


def test_the_last_row_brings_the_next_page_and_keeps_the_selection(monkeypatch):
    stage = Stage(monkeypatch).open([member(1), member(2)], total=4)
    assert stage.view.status == "2/4"
    stage.browser.selection_changed()
    assert len(stage.sent("getSupergroupMembers")) == 1
    stage.view.index = 1
    stage.browser.selection_changed()
    stage.browser.load_more()  # a second key while the page is on its way
    assert [request["offset"] for request in stage.sent("getSupergroupMembers")] == [0, 2]
    stage.page([member(3)], total=4)
    assert stage.view.rows == ["Anna, @anna", "Ola", "Piotr"] and stage.view.index == 1
    stage.browser.load_more()
    stage.page([], total=4)
    stage.browser.load_more()
    assert len(stage.sent("getSupergroupMembers")) == 3
    assert stage.panel.said == ["2/4", "3/4", "3/4. telegram_people_partial"]


def test_a_failed_next_page_keeps_the_people_and_may_be_tried_again(monkeypatch):
    stage = Stage(monkeypatch).open([member(1)], total=2)
    stage.browser.load_more()
    stage.refuse("getSupergroupMembers")
    assert stage.view.rows == ["Anna, @anna"] and stage.panel.said[-1] == "channel_people_unavailable"
    stage.browser.load_more()
    stage.page([member(2)], total=2)
    assert stage.view.rows == ["Anna, @anna", "Ola"] and stage.panel.said[-1] == "2/2"


def test_people_known_whole_are_searched_here_by_role_too(monkeypatch):
    for chat_id in (CHANNEL, GROUP):
        stage = Stage(monkeypatch, chat_id).open([member(1), member(2, admin())], total=3)
        stage.browser.search("ola")
        assert len(stage.sent("getSupergroupMembers")) == 2  # somebody is missing yet
        stage.page([member(2, admin())])
        stage.browser.search("")
        stage.browser.load_more()
        stage.page([member(3)], total=3)
        assert stage.view.status == "3/3"
        stage.browser.search("admin")
        assert len(stage.view.rows) == 1 and stage.view.rows[0].startswith("Ola") and stage.view.status == "1/1"
        stage.browser.search("iot")
        assert stage.view.rows == ["Piotr"]
        assert len(stage.sent("getSupergroupMembers")) == 3


def test_telegram_searches_a_channel_and_a_late_answer_is_not_shown(large):
    stage = large
    stage.browser.search("ol")
    assert stage.view.rows == ["loading"] and stage.browser.selected() is None
    stage.browser.search("  piotr ")
    assert [request["filter"].get("query") for request in stage.sent("getSupergroupMembers")] == [None, "ol", "piotr"]
    stage.page([member(3)], number=2)
    assert stage.view.rows == ["Piotr"] and stage.view.status == "1/1"
    stage.page([member(2)], number=1)
    assert stage.view.rows == ["Piotr"]
    stage.browser.search("piotr")
    stage.browser.search("")
    assert len(stage.view.rows) == 4 and stage.view.status == "4/500"
    assert len(stage.sent("getSupergroupMembers")) == 3


def test_a_search_nobody_matches_says_no_results(large):
    stage = large
    stage.browser.search("xyz")
    stage.page([])
    assert stage.view.rows == ["no_results"] and stage.panel.said[-1] == "no_results" and not stage.view.writable


def test_a_search_typed_before_the_people_arrive_is_still_made(monkeypatch):
    stage = Stage(monkeypatch)
    stage.browser.start()
    stage.browser.search("anna")
    assert stage.view.rows == ["loading"]
    stage.answer("getSupergroupFullInfo", can_get_members=True)
    request, = stage.sent("getSupergroupMembers")
    assert request["filter"] == {"@type": "supergroupMembersFilterSearch", "query": "anna"}


def test_a_small_group_comes_whole_and_is_searched_here(monkeypatch):
    stage = Stage(monkeypatch, BASIC)
    stage.browser.start()
    stage.answer("getBasicGroupFullInfo", members=[member(ME, OWNER), member(1), member(4)])
    assert stage.view.rows == ["Marek, group owner", "Anna, @anna", "telegram_deleted_account"]
    assert stage.view.status == "3/3"
    stage.browser.search("ANNA @an")
    assert stage.view.rows == ["Anna, @anna"] and stage.view.status == "1/1"
    stage.browser.search("nobody")
    assert stage.view.rows == ["no_results"]
    stage.browser.search("")
    assert stage.view.status == "3/3"
    assert not stage.sent("getSupergroupMembers")


def test_a_small_group_searched_before_it_arrives(monkeypatch):
    stage = Stage(monkeypatch, BASIC)
    stage.browser.start()
    stage.browser.search("ola")
    assert stage.view.rows == ["loading"]
    stage.answer("getBasicGroupFullInfo", members=[member(1), member(2)])
    assert stage.view.rows == ["Ola"]


@pytest.mark.parametrize("gone", ["closed", "other account"])
def test_people_arriving_late_go_nowhere(monkeypatch, gone):
    stage = Stage(monkeypatch)
    stage.browser.start()
    stage.answer("getSupergroupFullInfo", can_get_members=True)
    if gone == "closed":
        stage.browser.view = None
    else:
        stage.panel._service = None
    stage.page([member(1)])
    assert stage.view.rows == ["loading"] and not stage.panel.said


# Writing

def test_enter_opens_the_chat_with_the_selected_person(stage):
    stage.view.index = 1
    stage.browser.selection_changed()
    assert stage.view.writable
    stage.browser.run_main()
    stage.browser.run_main()
    request, = stage.sent("createPrivateChat")
    assert request["user_id"] == 1 and request["force"] is False
    stage.answer("createPrivateChat", **private_chat(1))
    assert stage.view.closed and stage.browser.write_to.key == ChatKey("telegram", "account", 1)


def test_a_chat_that_will_not_open_leaves_the_window_as_it_is(stage):
    stage.view.index = 1
    stage.browser.write()
    stage.refuse("createPrivateChat")
    assert not stage.view.closed and stage.panel.said[-1] == "telegram_action_failed"
    stage.browser.write()
    assert len(stage.sent("createPrivateChat")) == 2


def test_writing_waits_for_the_voice_message(stage):
    stage.view.index = 1
    stage.panel.recording = True
    stage.browser.run_main()
    assert stage.panel.said[-1] == "recording_in_progress" and not stage.sent("createPrivateChat")


def test_on_ones_own_row_enter_shows_the_profile(stage):
    shown = stage.panel._open_person_info = Mock()
    stage.browser.selection_changed()
    assert not stage.view.writable
    stage.browser.run_main()
    stage.answer("getUserFullInfo", bio={"text": "Hi"})
    (user_id, info), options = shown.call_args
    assert user_id == ME and info["bio"] == {"text": "Hi"}
    assert options == {"parent": stage.view, "note": "owner"}


@pytest.mark.parametrize("panel_shown", [True, False])
def test_the_window_gives_way_to_the_chat_and_its_message_field(monkeypatch, panel_shown):
    import main_window.content_panels as content_panels

    side_panel = Mock()
    monkeypatch.setattr(content_panels, "show_side_panel", side_panel)
    stage = Stage(monkeypatch)
    stage.panel.shown = panel_shown
    browsers = []

    class Writing(View):
        @staticmethod
        def play(view):
            browsers.append(view.browser)
            stage.answer("getSupergroupFullInfo", can_get_members=True)
            stage.page([member(1)])
            view.browser.run_main()
            stage.answer("createPrivateChat", **private_chat(1))

    monkeypatch.setattr(panel_group_members, "TelegramPeopleDialog", Writing)
    stage.panel._on_group_members("chats")
    assert stage.panel._current_chat.key == ChatKey("telegram", "account", 1)
    stage.panel._focus_composer.assert_called_once_with()
    assert browsers[0].view is None
    assert side_panel.called is not panel_shown


def test_a_recording_anywhere_keeps_the_shared_list_from_opening_the_chat(stage):
    stage.browser.opened_from = "shared_chats"
    stage.panel.combined.can_show.return_value = False
    stage.view.index = 1
    stage.browser.run_main()
    assert not stage.sent("createPrivateChat")


# The other commands

def test_the_menu_names_the_commands_and_runs_the_chosen_one(stage, monkeypatch):
    copied = Mock()
    monkeypatch.setattr(panel_operations.pyperclip, "copy", copied)
    stage.view.index, stage.view.chosen = 1, "copy_username"
    stage.browser.show_menu()
    assert stage.view.menus == [{
        "write": "Write (Enter)", "profile": "telegram_profile", "copy_name": "telegram_people_copy_name",
        "copy_username": "telegram_copy_username", "add_contact": "add_contact",
        "remove": "telegram_people_remove_channel", "block": "telegram_people_block"}]
    stage.view.chosen = "copy_name"
    stage.browser.show_menu()
    assert [call.args for call in copied.call_args_list] == [("@anna",), ("Anna",)]


def test_a_menu_left_without_a_choice_does_nothing(stage):
    stage.view.index = 1
    before = len(stage.transport.sent)
    stage.browser.show_menu()
    assert len(stage.transport.sent) == before and not stage.view.questions


def test_a_group_says_member_rather_than_channel(monkeypatch):
    stage = Stage(monkeypatch, GROUP).open([member(1)])
    stage.browser.show_menu()
    assert stage.view.menus[0]["remove"] == "remove_member"
    assert stage.browser.title() == "telegram_group_members: Chat -1002"


def test_a_channels_window_is_titled_by_its_followers(stage):
    assert stage.browser.title() == "People of Chat -1001"


def test_a_row_without_commands_only_says_itself(monkeypatch):
    stage = Stage(monkeypatch, status=admin(restrict=False)).open([member(4)])
    stage.browser.show_menu()
    stage.browser.run_main()
    assert not stage.view.menus and stage.panel.said[-2:] == ["telegram_deleted_account"] * 2


def test_a_stranger_can_be_saved_as_a_contact(stage):
    stage.view.index, stage.view.chosen = 1, "add_contact"
    stage.browser.show_menu()
    assert stage.panel._text_answer.call_args.kwargs == {"parent": stage.view}
    request, = stage.sent("addContact")
    assert request["user_id"] == 1 and not request["share_phone_number"]
    stage.answer("addContact")
    assert stage.panel.statuses == ["telegram_contact_added"]


def test_a_contact_is_not_offered_again(stage):
    add_user(stage.service, 1, "Anna", is_contact=True)
    assert "add_contact" not in stage.browser.commands(stage.browser.shown.people[1])


# Removing

def take_out(stage, command="remove", index=1):
    stage.view.index, stage.view.chosen = index, command
    stage.browser.show_menu()


def test_removing_asks_first_and_no_changes_nothing(stage):
    stage.view.yes = False
    take_out(stage)
    assert stage.view.questions == [("remove Anna, @anna from Chat -1001?", "telegram_people_remove_channel")]
    assert not stage.sent("setChatMemberStatus") and len(stage.view.rows) == 4


def test_a_removed_follower_leaves_the_list_and_may_come_back(stage):
    take_out(stage)
    request, = stage.sent("setChatMemberStatus")
    assert request["chat_id"] == CHANNEL and request["status"] == {"@type": "chatMemberStatusLeft"}
    assert request["member_id"] == {"@type": "messageSenderUser", "user_id": 1}
    assert len(stage.view.rows) == 4  # nothing until Telegram agrees
    assert stage.panel.said[-1] == "telegram_people_removing"
    assert "remove" not in stage.browser.commands(stage.browser.selected())  # nor a second request
    stage.answer("setChatMemberStatus")
    assert stage.view.rows == ["Marek, owner", "Ola, admin", "Piotr"] and stage.view.status == "3/3"
    assert stage.panel.said[-1] == "Anna removed"
    assert not stage.sent("banChatMember")


def test_removing_and_blocking_is_a_ban(stage):
    take_out(stage, "block", 3)
    assert stage.view.questions == [("block Piotr in Chat -1001?", "telegram_people_block")]
    request, = stage.sent("banChatMember")
    assert request["member_id"]["user_id"] == 3
    assert request["banned_until_date"] == 0 and request["revoke_messages"] is False
    stage.answer("banChatMember")
    assert stage.panel.said[-1] == "Piotr blocked" and "Piotr" not in stage.view.rows


def test_the_question_tells_apart_people_of_one_name(monkeypatch):
    stage = Stage(monkeypatch)
    add_user(stage.service, 5, "Anna", "anna2")
    stage.open([member(1), member(5, admin(can_be_edited=True))])
    stage.view.yes = False
    take_out(stage, "block", 0)
    take_out(stage, "block", 1)
    assert [question for question, _title in stage.view.questions] == [
        "block Anna, @anna in Chat -1001?", "block Anna, @anna2, admin in Chat -1001?"]


def test_the_menu_and_the_question_are_about_the_person_they_were_opened_for(large):
    """People arriving under an open menu or question must not change whom it removes."""
    stage = large
    asked = []

    def popup(entries):
        stage.browser.search("piotr")
        stage.page([member(3)])
        stage.view.index = 0
        return "block"

    def confirm(question, title):
        asked.append(question)
        stage.browser.search("ola")
        stage.page([member(2)])
        return True

    stage.view.popup, stage.view.confirm = popup, confirm
    stage.view.index = 1
    stage.browser.show_menu()
    assert asked == ["block Anna, @anna in Chat -1001?"]
    request, = stage.sent("banChatMember")
    assert request["member_id"] == {"@type": "messageSenderUser", "user_id": 1}
    stage.answer("banChatMember")
    assert stage.panel.said[-1] == "Anna blocked" and stage.view.rows == ["Ola"]
    stage.browser.search("")
    assert stage.view.rows == ["Marek, owner", "Ola, admin", "Piotr"]


def test_a_deleted_account_has_a_question_of_its_own(monkeypatch):
    stage = Stage(monkeypatch).open([member(4)])
    take_out(stage, index=0)
    assert stage.view.questions == [
        ("remove this deleted account from Chat -1001?", "telegram_people_remove_channel")]
    assert "block" not in stage.view.menus[0]
    request, = stage.sent("setChatMemberStatus")
    assert request["member_id"]["user_id"] == 4


def test_a_small_group_has_no_blocking(monkeypatch):
    stage = Stage(monkeypatch, BASIC)
    stage.browser.start()
    stage.answer("getBasicGroupFullInfo", members=[member(1)])
    assert {"remove", "block"} & set(stage.browser.commands(stage.browser.selected())) == {"remove"}


def test_somebody_found_by_search_leaves_the_whole_list_too(stage):
    stage.browser.search("piotr")
    take_out(stage, index=0)
    stage.answer("setChatMemberStatus")
    assert stage.view.rows == ["no_results"] and stage.view.status == "no_results"
    stage.browser.search("")
    assert stage.view.status == "3/3" and "Piotr" not in stage.view.rows


@pytest.mark.parametrize("message, said", [
    ("CHAT_ADMIN_REQUIRED", "Anna: no rights"),
    ("Not enough rights to restrict/unrestrict chat member", "Anna: no rights"),
    ("SOMETHING_ELSE", "Anna not removed")])
def test_a_refused_removal_says_why_and_keeps_the_row(stage, message, said):
    take_out(stage)
    stage.refuse("setChatMemberStatus", message)
    assert stage.panel.said[-1] == said and len(stage.view.rows) == 4
    assert "remove" in stage.browser.commands(stage.browser.selected())


def test_a_right_lost_while_the_question_stood_stops_the_removal(stage):
    def lose_right(question, title):
        add_supergroup(stage.service, CHANNEL, admin(restrict=False))
        return True

    stage.view.confirm = lose_right
    take_out(stage)
    assert stage.panel.said[-1] == "Anna: no rights" and not stage.sent("setChatMemberStatus")


def test_the_result_is_said_after_the_window_is_closed(stage):
    take_out(stage)
    stage.browser.view = None
    stage.answer("setChatMemberStatus")
    assert stage.panel.said[-1] == "Anna removed"


def test_another_accounts_removal_is_not_spoken(stage):
    take_out(stage)
    said = list(stage.panel.said)
    stage.panel._service = None
    stage.answer("setChatMemberStatus")
    assert stage.panel.said == said


def test_no_error_text_but_a_known_refusal_is_kept():
    reason = lambda message, code=400: TelegramError.from_response({"code": code, "message": message}).reason
    assert reason("USER_ADMIN_INVALID") == "USER_ADMIN_INVALID"
    assert reason("Anna +48123") is None and reason("CHAT_ADMIN_REQUIRED", 406) is None


# Where it is opened

@pytest.mark.parametrize("status, offered", [
    (OWNER, True), (admin(restrict=False), True), (MEMBER, False), ({"@type": "chatMemberStatusLeft"}, False)])
def test_a_channels_people_are_offered_to_its_admins_at_once(monkeypatch, status, offered):
    stage = Stage(monkeypatch, status=status)
    assert stage.service.can_view_group_members(stage.chat.key) is offered


def test_a_new_role_forgets_what_telegram_said_about_the_old_one(monkeypatch):
    stage = Stage(monkeypatch, GROUP, MEMBER)
    key = stage.chat.key
    stage.service.remember_group_member_access(1002, False)
    add_supergroup(stage.service, GROUP, MEMBER, channel=False, member_count=5)
    assert not stage.service.can_view_group_members(key)
    add_supergroup(stage.service, GROUP, OWNER, channel=False)
    assert stage.service.can_view_group_members(key)


def test_the_menus_offer_a_groups_people(monkeypatch):
    stage = Stage(monkeypatch, GROUP)
    panel = CatalogPanel()
    panel._sponsor = None
    panel._current_chat = stage.chat
    for allowed in (True, False):
        panel._service.can_view_group_members = lambda key: allowed
        for view in ("chats", "messages"):
            action, = (one for one in panel._actions(view) if one.name == "group_members")
            assert (action.label, action.enabled) == ("telegram_group_members", allowed)


def test_the_shared_list_offers_a_groups_people(monkeypatch):
    stage = Stage(monkeypatch, GROUP)
    panel = CatalogPanel()
    panel._chat_in_view = lambda view: stage.chat
    action, = (one for one in panel._chat_actions("shared_chats") if one.name == "group_members")
    assert action.enabled and action.args == ("shared_chats",)


@pytest.mark.parametrize("view", ["chats", "shared_chats", "current"])
def test_every_entry_point_opens_the_window(monkeypatch, view):
    """Each for the chat of its own view: here only that view has one."""
    stage = Stage(monkeypatch, GROUP)
    panel, opened = stage.panel, []
    panel._current_chat = stage.chat if view == "current" else None
    panel._selected_chat = lambda: stage.chat if view == "chats" else None
    panel.combined.selected = lambda: SimpleNamespace(key=stage.chat.key) if view == "shared_chats" else None

    class Opened(View):
        @staticmethod
        def play(window):
            opened.append((window.browser.opened_from, window.title, len(stage.sent("getSupergroupFullInfo"))))

    monkeypatch.setattr(panel_group_members, "TelegramPeopleDialog", Opened)
    for other in ("chats", "shared_chats", "current"):
        panel._on_group_members(other)
    assert opened == [(view, "telegram_group_members: Chat -1002", 1)]


def test_nothing_opens_for_a_plain_follower_or_a_private_chat(monkeypatch):
    stage = Stage(monkeypatch, status=MEMBER)
    dialog = Mock()
    monkeypatch.setattr(panel_group_members, "TelegramPeopleDialog", dialog)
    stage.panel._on_group_members("chats")
    add_user(stage.service, 1, "Anna")
    stage.panel._current_chat = stage.service.remember_chat(private_chat(1))
    stage.panel._on_group_members("current")
    stage.panel._current_chat = None
    stage.panel._on_group_members("current")
    dialog.assert_not_called()


@pytest.mark.parametrize("ending", [
    lambda panel: TelegramPanel._release_ui_resources(panel),  # this account is put away
    lambda panel: TelegramPanel._authorization_state(panel, "authorizationStateClosed"),  # ended on another device
])
def test_the_windows_close_with_their_account(monkeypatch, ending):
    end = Mock()
    monkeypatch.setattr(telegram_panel, "end_windows", end)
    panel = Mock(_connection_generation=1)
    panel.IsBeingDeleted.return_value = panel.IsShownOnScreen.return_value = False
    ending(panel)
    end.assert_called_once_with()


def test_the_window_waits_for_the_question_on_top_of_it_to_close(monkeypatch):
    stage, closed = Stage(monkeypatch), []

    class Asking(View):
        @staticmethod
        def play(view):
            stage.browser, stage.view = view.browser, view
            stage.answer("getSupergroupFullInfo", can_get_members=True)
            stage.page(FOUR)
            take_out(stage)
            closed.append(view.closed)

        def confirm(self, question, title):
            stage.panel._service = None
            end_windows()
            closed.append(self.closed)
            return True

    monkeypatch.setattr(panel_group_members, "TelegramPeopleDialog", Asking)
    stage.panel._on_group_members("chats")
    assert closed == [False, True] and not stage.sent("setChatMemberStatus")


@pytest.mark.parametrize("shown", [True, False])
def test_an_account_ended_under_the_window_leaves_the_focus_on_the_sign_in(monkeypatch, shown):
    stage = Stage(monkeypatch)

    class Ended(View):
        @staticmethod
        def play(window):
            stage.panel._service, stage.panel.shown = None, shown

    monkeypatch.setattr(panel_group_members, "TelegramPeopleDialog", Ended)
    stage.panel._on_group_members("chats")
    assert stage.panel.restore_focus.called is shown


def test_a_chat_opening_late_does_not_close_the_window_under_a_menu(stage, monkeypatch):
    stage.view.index = 1
    stage.browser.write()
    stage.view.popup = lambda entries: stage.answer("createPrivateChat", **private_chat(1)) or ""
    stage.browser.show_menu()
    assert not stage.view.closed and stage.browser.write_to is None
