"""Somebody blocked in Telegram is in no list of chats, only among the blocked
people. The panel, its native lists and the service are the real ones."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.combined_chats import CombinedChat
from telegram import panel_block, panel_blocked_people, panel_operations
from telegram.list_rows import focus_row
from telegram.modal_windows import native_window
from telegram.models import ChatKey
from telegram.panel_group_search import public_chat_choices
from telegram.unread_badge import telegram_unread
from tests.test_combined_chat_previews import RecordingList
from tests.test_telegram_block import BlockedView, Window
from tests.test_telegram_selection import ALT, CTRL, CTRL_SPACE, SHIFT, chats, raw_message, start  # noqa: F401
from ui.combined_chats import CombinedChatsPanel

MAIN, STORIES = {"@type": "blockListMain"}, {"@type": "blockListStories"}
BLOCK = (CTRL | SHIFT, ord("B"))
ANNA, BASIA, CELINA, DARIA, EWA, FAMILY, ME = 10, 20, 30, 40, 50, -20, 900
SET_BLOCK = "setMessageSenderBlockList"


def told(telegram, chat_id, block_list):
    """TDLib says so, as after blocking on the phone."""
    telegram.service.process({"@type": "updateChatBlockList", "chat_id": chat_id, "block_list": block_list})


def add_group(telegram, chat_id):
    telegram.service.process({"@type": "updateNewChat", "chat": {
        "id": chat_id, "title": "Family", "type": {"@type": "chatTypeBasicGroup", "basic_group_id": 20},
        "unread_count": 1, "positions": [{"order": "1", "list": {"@type": "chatListMain"}}]}})


def found(telegram):
    """Everyone in the lists WinZapp shows of chats and people, and what it counts."""
    service = telegram.service
    everyone = (ANNA, BASIA, CELINA, DARIA, EWA)
    ids = lambda chats: [chat.key.chat_id for chat in chats]  # noqa: E731
    return {"chats": ids(service.chats()), "archive": ids(service.chats(archived=True)),
            "all conversations": sorted(chat_id for chat_id, *_ in service.combined_chat_entries()),
            "contacts": [person.user_id for person in service.contact_identities(everyone)],
            "public search": [choice.value.chat_id for choice in public_chat_choices(
                service, everyone, groups_only=False)],
            "title and tray": [title for title, _ in telegram_unread(telegram.window)],
            "mark all read": service.unread_chat_count()}


def drafts(telegram):
    return {key.chat_id: text for key, (text, _) in telegram.panel._drafts.items()}


def shown(telegram):
    """The open chat, if any, and the list or field with the focus."""
    panel = telegram.panel
    names = {panel.chats_list: "list", panel.messages_list: "messages", panel.composer: "field"}
    return panel.messages_pane.IsShown() and panel._current_chat.key.chat_id, names.get(telegram.focus)


@pytest.fixture
def telegram(chats, monkeypatch):  # noqa: F811
    """Anna, Basia and Celina in the chat list, which follows what TDLib tells."""
    panel = chats.panel
    panel._schedule_chat_refresh, panel._schedule_unread_badge = panel._refresh_chats, Mock()
    chats.service.on_event = lambda event: panel._on_event_ui(panel._connection_generation, event)
    chats.service.own_user_id = ME
    panel._refresh_chats()
    chats.window.telegram_toasts = Mock()
    chats.asked, chats.later = Mock(return_value=wx.YES), []
    monkeypatch.setattr(wx, "MessageBox", chats.asked)
    monkeypatch.setattr(wx, "CallLater", lambda delay, action, *args: chats.later.append((delay, action)) or Mock())
    return chats


def wait(telegram):
    """What is said once it is time to."""
    telegram.said()
    later, telegram.later[:] = sorted(telegram.later, key=lambda call: call[0]), []
    for _, action in later:
        action()
    return telegram.said()


def block(telegram, *, block_list=MAIN):
    """Ctrl+Shift+B, Yes and Telegram's answer."""
    telegram.said()
    assert telegram.press(BLOCK)
    request, = telegram.answer(SET_BLOCK)
    assert request["block_list"] == block_list


# In no list


def test_somebody_blocked_is_in_no_list_and_counts_nowhere(telegram):
    telegram.add_chat(DARIA, "Daria", unread_count=2, archived=True)
    telegram.add_chat(EWA, "Ewa", unread_count=3)
    telegram.service.process({"@type": "updateUnreadChatCount", "chat_list": {"@type": "chatListMain"},
                              "unread_count": 4})
    before = found(telegram)
    everyone = [ANNA, BASIA, CELINA, DARIA, EWA]
    assert before == {"chats": [ANNA, BASIA, CELINA, EWA], "archive": [DARIA],
                      "all conversations": [ANNA, BASIA, CELINA, EWA], "contacts": everyone,
                      "public search": everyone, "title and tray": ["Ewa"], "mark all read": 5}
    for chat_id in (ANNA, DARIA, EWA):
        told(telegram, chat_id, MAIN)
    assert found(telegram) == {"chats": [BASIA, CELINA], "archive": [], "all conversations": [BASIA, CELINA],
                               "contacts": [BASIA, CELINA], "public search": [BASIA, CELINA],
                               "title and tray": [], "mark all read": 3}
    assert telegram.labels("chats") == ["Basia", "Celina"]
    telegram.panel.chat_search.ChangeValue("a")  # A search looks in the archive too.
    telegram.panel._refresh_chats()
    assert telegram.labels("chats") == ["Basia", "Celina"]
    telegram.panel.chat_search.ChangeValue("")
    telegram.panel._set_chat_filter("unread")
    assert telegram.labels("chats") == ["No unread chats."]
    telegram.panel._set_chat_filter("all")
    for chat_id in (ANNA, DARIA, EWA):
        told(telegram, chat_id, None)
    assert found(telegram) == before
    assert telegram.labels("chats") == ["Anna", "Basia", "Celina", "Ewa 3 unread messages"]
    assert not [request for request in telegram.transport.sent
                if request["@type"] in ("addChatToList", "deleteChatHistory", "deleteChat", "viewMessages")]


def test_somebody_blocked_before_their_chat_is_loaded_never_appears(telegram):
    telegram.add_chat(DARIA, "Daria", block_list=MAIN, unread_count=2)
    telegram.service.process({"@type": "updateUserFullInfo", "user_id": EWA, "user_full_info": {"block_list": MAIN}})
    telegram.add_chat(EWA, "Ewa", block_list=MAIN, positions=[])
    for update in ({"@type": "updateChatPosition", "chat_id": EWA,
                    "position": {"order": "2000", "list": {"@type": "chatListMain"}}},
                   {"@type": "updateChatReadInbox", "chat_id": EWA, "unread_count": 4},
                   {"@type": "updateChatLastMessage", "chat_id": DARIA, "last_message": raw_message(7, chat_id=DARIA),
                    "positions": [{"order": "3000", "list": {"@type": "chatListMain"}}]}):
        telegram.service.process(update)
    telegram.panel._refresh_chats()
    assert telegram.labels("chats") == ["Anna", "Basia", "Celina"]
    assert found(telegram)["title and tray"] == [] and found(telegram)["mark all read"] == 0
    told(telegram, EWA, None)
    told(telegram, DARIA, None)  # with the positions that came meanwhile
    assert found(telegram)["chats"] == [DARIA, ANNA, BASIA, CELINA, EWA]


def test_the_list_of_the_blocked_that_telegram_gives_hides_them_too(telegram, monkeypatch):
    class Dialog(BlockedView):
        @staticmethod
        def play(view):
            telegram.answer("getBlockedMessageSenders", lambda request: {
                "@type": "messageSenders", "total_count": 1, "senders": [panel_block.user_sender(BASIA)]})

    monkeypatch.setattr(panel_blocked_people, "BlockedPeopleDialog", Dialog)
    telegram.panel._browse_blocked_people()
    assert telegram.labels("chats") == ["Anna", "Celina"]


def test_the_details_of_a_person_that_say_so_hide_them_too(telegram):
    telegram.service.process({"@type": "updateUserFullInfo", "user_id": BASIA, "user_full_info": {"block_list": MAIN}})
    assert telegram.labels("chats") == ["Anna", "Celina"]


def test_a_bot_is_hidden_but_not_one_kept_from_stories_nor_a_group_or_channel(telegram):
    add_group(telegram, FAMILY)
    telegram.service.process({"@type": "updateUser", "user": {
        "id": DARIA, "first_name": "Daria", "type": {"@type": "userTypeBot"}}})
    telegram.service.process({"@type": "updateNewChat", "chat": {
        "id": DARIA, "title": "Daria", "type": {"@type": "chatTypePrivate", "user_id": DARIA},
        "positions": [{"order": "500", "list": {"@type": "chatListMain"}}]}})
    assert found(telegram)["chats"] == [FAMILY, ANNA, BASIA, CELINA, DARIA]
    told(telegram, ANNA, STORIES)
    told(telegram, DARIA, MAIN)
    told(telegram, FAMILY, MAIN)
    assert found(telegram)["chats"] == [FAMILY, ANNA, BASIA, CELINA]
    assert found(telegram)["all conversations"] == [FAMILY, ANNA, BASIA, CELINA]
    assert found(telegram)["title and tray"] == ["Family"]


def test_nothing_can_be_forwarded_to_somebody_blocked(telegram, monkeypatch):
    choose = Mock(return_value=None)
    monkeypatch.setattr(panel_operations, "choose", choose)
    told(telegram, BASIA, MAIN)
    telegram.panel._select_destination("forward")
    assert [choice.value.chat_id for choice in choose.call_args.args[3]] == [ANNA, CELINA]


def test_a_row_never_says_blocked(telegram):
    told(telegram, ANNA, MAIN)
    chat = telegram.service.chat(telegram.key())  # still there for a link, or their open chat
    assert chat.is_blocked and telegram.panel._chat_label(chat) == "Anna"


def test_a_notification_of_theirs_still_on_screen_is_taken_away(telegram):
    told(telegram, BASIA, MAIN)
    telegram.window.telegram_toasts.clear_for_chat.assert_called_once_with(telegram.key(BASIA))


# The cursor and the selection


@pytest.mark.parametrize("row, left, cursor", [
    (0, ["Basia", "Celina"], 0), (1, ["Anna", "Celina"], 1), (2, ["Anna", "Basia"], 1)])
def test_blocking_from_the_list_moves_to_the_neighbouring_chat(telegram, row, left, cursor):
    focus_row(telegram.panel.chats_list, row)
    name = telegram.labels("chats")[row]
    block(telegram)
    assert telegram.asked.call_args.args[0].startswith(f"Are you sure you want to block {name}")
    assert telegram.labels("chats") == left and telegram.index("chats") == cursor
    assert shown(telegram) == (False, "list")
    assert wait(telegram) == [f"Blocked: {name}. You will find them in Blocked people.", left[cursor]]


def gone(telegram, chat_id, list_name="chatListMain"):
    """Telegram took the chat out of the list, as when it is deleted or archived."""
    telegram.service.process({"@type": "updateChatPosition", "chat_id": chat_id,
                              "position": {"order": "0", "list": {"@type": list_name}}})


def test_the_chat_that_comes_under_the_cursor_is_said_whatever_took_the_other_away(telegram):
    focus_row(telegram.panel.chats_list, 1)
    gone(telegram, BASIA)
    assert telegram.index("chats") == 1 and telegram.said() == []
    assert wait(telegram) == ["Celina"]
    telegram.press(CTRL_SPACE)  # said as it is shown
    told(telegram, ANNA, MAIN)  # another row than the cursor's
    assert telegram.labels("chats") == ["Celina selected"] and wait(telegram) == []
    telegram.add_chat(DARIA, "Daria")
    telegram.panel._refresh_chats()
    assert wait(telegram) == []
    gone(telegram, CELINA)
    gone(telegram, DARIA)
    assert wait(telegram) == []  # none is left


def test_of_several_that_go_at_once_only_the_one_left_is_said(telegram):
    gone(telegram, ANNA)
    gone(telegram, BASIA)
    assert wait(telegram) == ["Celina"]


def test_in_the_archive_and_with_a_filter_the_same(telegram):
    for chat_id, name in ((DARIA, "Daria"), (EWA, "Ewa")):
        telegram.add_chat(chat_id, name, archived=True)
    telegram.panel._focus_archive()
    assert telegram.labels("chats") == ["Daria", "Ewa"] and wait(telegram) == []
    gone(telegram, DARIA, "chatListArchive")
    assert wait(telegram) == ["Ewa"]
    telegram.panel._focus_chat_list("chats")
    telegram.panel._set_chat_filter("unread")
    assert wait(telegram) == []  # The filter is another list, whose name is said.
    telegram.service.process({"@type": "updateChatReadInbox", "chat_id": BASIA, "unread_count": 1})
    telegram.panel._refresh_chats()
    telegram.later.clear()
    telegram.service.process({"@type": "updateChatReadInbox", "chat_id": BASIA, "unread_count": 0})
    telegram.panel._refresh_chats()
    assert wait(telegram) == ["No unread chats."]


def test_nothing_is_said_to_somebody_who_is_elsewhere_or_has_moved_on(telegram):
    told(telegram, ANNA, MAIN)
    focus_row(telegram.panel.chats_list, 1)  # the screen reader has said that one
    assert wait(telegram) == []
    told(telegram, CELINA, MAIN)
    telegram.focus = telegram.panel.chat_search
    assert wait(telegram) == []
    for control in (telegram.panel.chat_search, telegram.panel.composer):
        told(telegram, ANNA, None)
        focus_row(telegram.panel.chats_list, 0)
        telegram.focus = control
        told(telegram, ANNA, MAIN)
        telegram.focus = telegram.panel.chats_list  # which is then read anyway
        assert wait(telegram) == []


def test_typing_a_search_says_nothing(telegram):
    telegram.focus = telegram.panel.chat_search
    for text in ("b", "ba", ""):
        telegram.panel.chat_search.ChangeValue(text)
        telegram.panel._refresh_chats()
    telegram.focus = telegram.panel.chats_list
    telegram.panel.chat_search.ChangeValue("cel")
    telegram.panel._refresh_chats()
    telegram.panel._clear_chat_search()
    assert wait(telegram) == []


def test_unblocked_they_are_back_in_place_and_the_cursor_stays_on_its_chat(telegram):
    told(telegram, ANNA, MAIN)
    focus_row(telegram.panel.chats_list, 1)
    assert telegram.panel._selected_chat().title == "Celina"
    told(telegram, ANNA, None)
    assert telegram.labels("chats") == ["Anna", "Basia", "Celina"]
    assert telegram.panel._selected_chat().title == "Celina" and telegram.index("chats") == 2
    assert wait(telegram) == []


def test_the_last_chat_of_all_leaves_an_empty_list(telegram):
    for chat_id in (ANNA, BASIA, CELINA):
        told(telegram, chat_id, MAIN)
    assert telegram.labels("chats") == [] and telegram.panel._selected_chat() is None
    assert not telegram.press(BLOCK) or not telegram.requests(SET_BLOCK)


def test_somebody_selected_who_is_blocked_is_no_longer_selected(telegram):
    telegram.press(CTRL_SPACE)
    focus_row(telegram.panel.chats_list, 1)
    telegram.press(CTRL_SPACE)
    told(telegram, ANNA, MAIN)
    assert telegram.selected("chats") == [BASIA] and telegram.marked("chats") == [0]
    told(telegram, BASIA, MAIN)
    assert telegram.selected("chats") == []
    told(telegram, BASIA, None)
    assert telegram.selected("chats") == [] and telegram.marked("chats") == []


def all_conversations(*rows):
    """The shared list over *rows*: (identifier, or a JID) and a name."""
    def row(identifier):
        return CombinedChat(ChatKey("telegram" if isinstance(identifier, int) else "whatsapp", "account", identifier),
                            str(identifier))

    panel = SimpleNamespace(_chats=[], _selected_key=None, _rendered_query="", search=Mock(), status=Mock(),
                            i18n=SimpleNamespace(t=str), list=RecordingList(lambda chat: chat.title), said=[])
    panel.window = SimpleNamespace(output=panel.said.append)
    panel._row_label = lambda chat: chat.title
    panel._row_at_cursor = lambda: CombinedChatsPanel._row_at_cursor(panel)
    panel.search.GetValue.return_value = ""

    def show(*identifiers, focus=None):
        panel._ordered_chats, panel._rendered_query = [row(identifier) for identifier in identifiers], None
        panel.selected = lambda: CombinedChatsPanel.selected(panel)
        CombinedChatsPanel._render_filter(panel)
        if focus is not None:
            panel.list.focus = panel.list.selection = focus
        return panel.list.focus

    panel.show = show
    return panel


@pytest.fixture
def due(monkeypatch):
    later = []
    monkeypatch.setattr(wx, "CallLater", lambda delay, action: later.append(action))
    return later


@pytest.mark.parametrize("focus, left, cursor, said", [
    (1, (ANNA, "w", CELINA), 1, ["w"]), (3, (ANNA, BASIA, "w"), 2, ["w"]), (0, (BASIA, "w", CELINA), 0, ["20"]),
    (1, (CELINA, ANNA, "w"), 2, ["w"]),        # the others may move at the same time
    (1, (ANNA, BASIA, "w"), 1, []),            # still there: the cursor stays on it
    (1, (BASIA, ANNA, "w"), 0, []), (1, (), -1, [])])
def test_the_same_in_all_conversations(due, focus, left, cursor, said):
    panel = all_conversations()
    panel.show(ANNA, BASIA, "w", CELINA, focus=focus)
    assert panel.show(*left) == cursor or not left
    for action in due:
        action()
    assert panel.said == said


def test_in_all_conversations_nothing_is_said_where_the_list_is_not_in_focus(due):
    panel = all_conversations()
    panel.show(ANNA, BASIA, "w", focus=0)
    panel.list.HasFocus = lambda: False
    panel.show(BASIA, "w")
    assert due == []


def test_a_whatsapp_chat_gone_from_all_conversations_leaves_the_cursor_where_it_did(due):
    panel = all_conversations()
    panel.show(ANNA, "v", "w", CELINA, focus=2)
    assert panel.show(ANNA, "v", CELINA) == 0 and due == []


# Their open chat


@pytest.fixture
def anna(telegram):
    """Anna's chat open with a message begun in it."""
    telegram.open(raw_message(1), raw_message(2))
    telegram.panel.composer.ChangeValue("begun")
    telegram.said()
    return telegram


@pytest.mark.parametrize("control", ["composer", "messages_list"])
def test_blocking_in_the_open_chat_leaves_it_for_the_list_and_keeps_the_draft(anna, control):
    anna.focus = getattr(anna.panel, control)
    block(anna)
    assert anna.panel._current_chat is None and shown(anna) == (False, "list")
    assert anna.labels("chats") == ["Basia", "Celina"] and anna.panel._selected_chat().title == "Basia"
    assert drafts(anna) == {ANNA: "begun"}
    assert wait(anna) == ["Blocked: Anna. You will find them in Blocked people."]
    assert not anna.requests("sendMessage")
    anna.panel._open_chat_preview(anna.service.chat(anna.key()))
    assert anna.panel.composer.GetValue() == "begun"
    block(anna, block_list=None)  # now unblocked, and their chat stays open
    assert shown(anna)[0] == ANNA and anna.panel.composer.GetValue() == "begun"
    assert anna.labels("chats") == ["Anna", "Basia", "Celina"]
    assert wait(anna) == ["Unblocked: Anna. The chat is back in its place."]


def test_blocking_in_the_window_about_the_person_closes_both(anna, monkeypatch):
    monkeypatch.setattr(panel_block, "InfoDialog", Window)
    monkeypatch.setattr(panel_block, "restore_focus", Mock())
    ended = []

    def play(window):
        window.press("block")
        anna.answer(SET_BLOCK)
        ended.append(window.ended)

    monkeypatch.setattr(Window, "play", staticmethod(play))
    anna.focus = anna.panel.composer
    anna.panel._open_person_info(ANNA, {})
    assert ended == [wx.ID_CLOSE] and shown(anna) == (False, "list")
    assert anna.labels("chats") == ["Basia", "Celina"] and drafts(anna) == {ANNA: "begun"}
    assert anna.said() == []  # The window that closes would cut it short.
    assert wait(anna) == ["Blocked: Anna. You will find them in Blocked people."]


def test_blocking_on_the_phone_leaves_the_reader_where_they_are(anna):
    anna.focus = anna.panel.messages_list
    told(anna, ANNA, MAIN)
    assert shown(anna) == (ANNA, "messages") and anna.labels() == anna.labels() and len(anna.labels()) == 2
    assert anna.panel.composer.GetValue() == "begun" and anna.said() == []
    assert anna.labels("chats") == ["Basia", "Celina"]
    anna.panel._on_back()
    assert shown(anna) == (False, "list") and anna.labels("chats") == ["Basia", "Celina"]
    assert drafts(anna) == {ANNA: "begun"}


def test_blocking_from_the_list_closes_their_chat_beside_it_without_moving(anna):
    anna.focus = anna.panel.chats_list
    focus_row(anna.panel.chats_list, 0)
    block(anna)
    assert anna.panel._current_chat is None and shown(anna) == (False, "list")
    assert anna.labels("chats") == ["Basia", "Celina"] and anna.index("chats") == 0
    assert drafts(anna) == {ANNA: "begun"}


def test_blocking_somebody_else_leaves_the_open_chat(anna):
    anna.focus = anna.panel.chats_list
    focus_row(anna.panel.chats_list, 2)
    block(anna)
    assert shown(anna) == (ANNA, "list") and anna.labels("chats") == ["Anna", "Basia"]
    assert anna.panel.composer.GetValue() == "begun"


@pytest.mark.parametrize("control", ["chats_list", "messages_list"])
@pytest.mark.parametrize("busy", ["recording", "window"])
def test_a_recording_is_not_lost_nor_a_window_left_behind_the_chat_goes_when_it_is_left(anna, busy, control):
    """Either begun while Telegram was answering."""
    anna.focus = getattr(anna.panel, control)
    focus_row(anna.panel.chats_list, 0)
    assert anna.press(BLOCK)
    where = shown(anna)
    if busy == "recording":
        anna.panel._voice_pending = lambda: True
        anna.answer(SET_BLOCK)
    else:
        with native_window():
            anna.answer(SET_BLOCK)
    assert where[0] == ANNA and shown(anna) == where
    assert wait(anna)[0] == "Blocked: Anna. You will find them in Blocked people."
    anna.panel._voice_pending = lambda: False
    anna.panel._on_back()
    assert shown(anna) == (False, "list") and anna.labels("chats") == ["Basia", "Celina"]


def test_with_telegram_off_screen_the_chat_closes_without_taking_the_focus(anna):
    anna.focus = anna.panel.messages_list
    assert anna.press(BLOCK)
    anna.panel.IsShownOnScreen = lambda: False
    anna.focus = elsewhere = object()
    anna.answer(SET_BLOCK)
    assert anna.panel._current_chat is None and anna.focus is elsewhere
    assert drafts(anna) == {ANNA: "begun"}


# The way to it


def test_their_chat_opens_from_the_list_of_the_blocked_and_leads_back_to_the_chats(telegram, monkeypatch):
    class Dialog(BlockedView):
        @staticmethod
        def play(view):
            telegram.answer("getBlockedMessageSenders", lambda request: {
                "@type": "messageSenders", "total_count": 1, "senders": [panel_block.user_sender(ANNA)]})
            view.browser.open_chat()

    told(telegram, ANNA, MAIN)
    telegram.service.process({"@type": "updateChatLastMessage", "chat_id": ANNA, "last_message": raw_message(2),
                              "positions": [{"order": "990", "list": {"@type": "chatListMain"}}]})
    monkeypatch.setattr(panel_blocked_people, "BlockedPeopleDialog", Dialog)
    telegram.panel._browse_blocked_people()
    assert shown(telegram) == (ANNA, "messages")
    assert telegram.labels("chats") == ["Basia", "Celina"]
    telegram.panel._on_back()
    assert shown(telegram) == (False, "list") and telegram.index("chats") == 0
    assert telegram.labels("chats") == ["Basia", "Celina"]
