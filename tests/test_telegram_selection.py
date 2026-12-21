"""Selecting several Telegram messages and chats, and what is done with them.

The panel, its native lists and the service are the real ones. Only TDLib is
not there (the tests answer the requests themselves) and nothing is shown.
"""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.combined_chats import ROW_TEXT_UNITS, utf16_units
from main_window.combined_chat_menus import run_combined_list_shortcut
from telegram import panel_bulk_messages, panel_chat_actions, panel_operations
from telegram.list_rows import focus_row, focused_index
from telegram.models import ChatKey, message_from_td
from telegram.panel_bulk_messages import chunks, unused_path
from telegram.panel_selection import BULK_REQUESTS, mark_selected
from telegram.service import TelegramEvent
from tests.conftest import hidden_frame
from tests.locales import load_strings
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel


STRINGS = load_strings("en-US")
ALL_ALLOWED = {"can_be_copied": True, "can_be_saved": True, "can_be_forwarded": True, "can_be_pinned": True,
               "can_be_deleted_only_for_self": True, "can_be_deleted_for_all_users": True}
CTRL, SHIFT, ALT = wx.ACCEL_CTRL, wx.ACCEL_SHIFT, wx.ACCEL_ALT
BULK = CTRL | ALT | SHIFT
CTRL_SPACE, SPACE, SELECT_ALL = (CTRL, wx.WXK_SPACE), (0, wx.WXK_SPACE), (CTRL | SHIFT, wx.WXK_SPACE)
DOWN, UP, HOME, END = ((SHIFT, key) for key in (wx.WXK_DOWN, wx.WXK_UP, wx.WXK_HOME, wx.WXK_END))
ESCAPE, DELETE = (0, wx.WXK_ESCAPE), (0, wx.WXK_DELETE)
BULK_DELETE = (CTRL | SHIFT, wx.WXK_DELETE)


def raw_message(message_id, text="", *, chat_id=10, **fields):
    return {"id": message_id, "chat_id": chat_id, "date": 1_700_000_000 + message_id,
            "sender_id": {"@type": "messageSenderUser", "user_id": chat_id}, "can_be_saved": True,
            "content": {"@type": "messageText", "text": {"text": text or f"text {message_id}"}}, **fields}


def raw_file(message_id):
    return raw_message(message_id, content={"@type": "messageDocument", "document": {
        "file_name": f"{message_id}.txt", "document": {"id": 1000 + message_id}}})


def key_event(chord):
    event = wx.KeyEvent(wx.wxEVT_CHAR_HOOK)
    event.SetKeyCode(chord[1])
    event.SetControlDown(bool(chord[0] & CTRL))
    event.SetShiftDown(bool(chord[0] & SHIFT))
    event.SetAltDown(bool(chord[0] & ALT))
    event.GetRawKeyCode = lambda: 0  # Never set by wx in a made event: now and then Delete typed a letter.
    return event


class Window(SimpleNamespace):
    """The main window as far as the panel needs it; can be referenced weakly."""


class Telegram:
    """A connected panel, the keys pressed in it and what TDLib is asked."""

    def __init__(self, frame, settings):
        self.spoken, self.sound = [], Mock()
        self.settings = {"user_interface": settings}
        language = SimpleNamespace(t=STRINGS.__getitem__, language="en-US")
        self.window = Window(
            i18n=language, account_id="account", settings=self.settings, self_reference_label=lambda: "Me",
            output=lambda text, **_: self.spoken.append(text), remember_save_folder=Mock(),
            conversations_panel=SimpleNamespace(selection_sound=self.sound), on_f1=Mock(),
            IsShown=lambda: True, IsIconized=lambda: False, IsActive=lambda: True, _update_title=Mock())
        self.panel = panel = TelegramPanel(self.window, frame, (1, "hash"))
        self.window.telegram_panel = panel
        self.service, self.transport, _ = make_service()
        self.service.authorization_state = "authorizationStateReady"
        panel._service = self.service
        panel._set_status("telegram_connected", announce=False)
        panel.IsShownOnScreen = lambda: True
        self.focus = None
        for control in (panel.chats_list, panel.messages_list, panel.composer, panel.chat_search):
            control.HasFocus = lambda control=control: self.focus is control
            control.SetFocus = lambda control=control: setattr(self, "focus", control)
        panel._play_effect = Mock()
        self.properties = {}

    @staticmethod
    def key(chat_id=10):
        return ChatKey("telegram", "account", chat_id)

    def add_chat(self, chat_id, title, *, archived=False, **raw):
        self.service.process({"@type": "updateUser", "user": {
            "id": chat_id, "first_name": title, "type": {"@type": "userTypeRegular"}}})
        self.service.process({"@type": "updateNewChat", "chat": {
            "id": chat_id, "title": title, "type": {"@type": "chatTypePrivate", "user_id": chat_id},
            "can_be_deleted_only_for_self": True, "permissions": {"can_send_basic_messages": True}, "positions": [
                {"order": str(1000 - chat_id), "list": {"@type": "chatListArchive" if archived else "chatListMain"}}],
            **raw}})

    def show_chats(self):
        self.panel._show_pane("chats", focus=False)
        self.panel._refresh_chats()
        self.focus = self.panel.chats_list
        focus_row(self.panel.chats_list, 0)

    def open(self, *messages, chat_id=10):
        """The chat with these messages, the focus on the last."""
        self.panel._current_chat = self.service.chat(self.key(chat_id))
        self.panel._show_pane("messages", focus=False)
        self.show_messages(*messages)
        self.focus = self.panel.messages_list
        focus_row(self.panel.messages_list, len(self.panel._message_rows) - 1)

    def show_messages(self, *messages):
        self.panel._messages = [message_from_td(raw, "account") for raw in messages]
        self.panel._refresh_messages()

    def press(self, *chords):
        """Whether the last key was used: by the panel's hook or, after it, by the list."""
        for chord in chords:
            event = key_event(chord)
            self.panel._telegram_key(event)
            if event.GetSkipped() and self.focus in (self.panel.messages_list, self.panel.chats_list):
                event = key_event(chord)
                self.panel._list_key("messages" if self.focus is self.panel.messages_list else "chats", event)
        return not event.GetSkipped()

    def labels(self, view="messages"):
        control = self.panel._list_for_view(view)
        rows = self.panel._message_rows if view == "messages" else self.panel._chat_rows
        texts = [control.GetItemText(index) for index in range(control.GetItemCount())]
        assert texts == [row.label[:ROW_TEXT_UNITS] for row in rows]  # what is read out is what is shown
        return texts

    def marked(self, view="messages"):
        return [index for index, label in enumerate(self.labels(view)) if label.endswith(" selected")]

    def selected(self, view="messages"):
        return sorted(getattr(key, "chat_id", key) for key in self.panel._selected_items(view))

    def index(self, view="messages"):
        return focused_index(self.panel._list_for_view(view))

    def said(self):
        spoken, self.spoken[:] = self.spoken[:], []
        return spoken

    def requests(self, kind):
        """Those TDLib has not answered yet."""
        return [request for request in self.transport.sent
                if request["@type"] == kind and request["@extra"] in self.service._pending]

    def answer(self, kind, response=None):
        """Answer them all, also those that follow."""
        answered = []
        while waiting := self.requests(kind):
            request = waiting[0]
            self.service.process({**(response(request) if response else {"@type": "ok"}),
                                  "@extra": request["@extra"]})
            answered.append(request)
        return answered

    def answer_rights(self):
        return self.answer("getMessageProperties", lambda request: {
            "@type": "messageProperties", **self.properties.get(request["message_id"], ALL_ALLOWED)})


def refused(request=None):
    return {"@type": "error", "code": 400, "message": "no"}


def only(*rights):
    return {right: right in rights for right in ALL_ALLOWED}


@pytest.fixture
def start(wx_app, monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    frame = hidden_frame()
    panels = []

    def make(**settings):
        telegram = Telegram(frame, settings)
        panels.append(telegram.panel)
        monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: telegram.focus))
        return telegram

    yield make
    for panel in panels:
        panel.Destroy()
    frame.Destroy()


@pytest.fixture(params=["classic", "listbox"])
def chat(start, request):
    """An open chat with messages 1 to 4, the focus on the last."""
    telegram = start(message_list_mode=request.param, show_listbox_item_count=True)
    telegram.add_chat(10, "Anna")
    telegram.open(*map(raw_message, (1, 2, 3, 4)))
    telegram.said()
    return telegram


@pytest.fixture
def chats(start):
    telegram = start()
    for number, title in ((10, "Anna"), (20, "Basia"), (30, "Celina")):
        telegram.add_chat(number, title)
    telegram.show_chats()
    telegram.said()
    return telegram


@pytest.fixture
def ask(monkeypatch):
    """What was asked. *answer* is True, False or the place chosen in a list."""
    asked = SimpleNamespace(questions=[], titles=[], styles=[], choices=[], answer=True)

    def message_box(text, title, style, _parent):
        asked.questions.append(text)
        asked.titles.append(title)
        asked.styles.append(style)
        return wx.YES if asked.answer else wx.NO

    class Choice:
        def __init__(self, _parent, text, _title, choices):
            asked.questions.append(text)
            asked.choices.append(choices)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def ShowModal(self):
            return wx.ID_CANCEL if asked.answer is False else wx.ID_OK

        def GetSelection(self):
            return int(asked.answer)

    monkeypatch.setattr(wx, "MessageBox", message_box)
    monkeypatch.setattr(wx, "SingleChoiceDialog", Choice)
    return asked


# -- Selecting -------------------------------------------------------------


def test_ctrl_space_selects_and_unselects_a_message_as_in_whatsapp(chat):
    plain = chat.labels()
    assert chat.press(CTRL_SPACE)
    assert chat.selected() == [4] and chat.marked() == [3] and chat.index() == 3
    assert chat.labels()[3] == f"{plain[3]} selected"
    assert chat.said() == ["Selected. Selection mode enabled"]
    chat.sound.play.assert_called_once_with()
    chat.press(CTRL_SPACE)
    assert chat.selected() == [] and chat.labels() == plain
    assert chat.said() == ["Unselected. Selection mode disabled"]
    chat.sound.play.assert_called_once_with()


def test_space_plays_until_something_is_selected(chat):
    chat.panel._can_play_selected = lambda: True
    chat.panel._play_selected = Mock()
    chat.press(SPACE)
    chat.panel._play_selected.assert_called_once_with()
    assert chat.selected() == []
    chat.press(CTRL_SPACE)
    focus_row(chat.panel.messages_list, 1)
    chat.press(SPACE)
    assert chat.selected() == [2, 4]
    assert chat.said() == ["Selected. Selection mode enabled", "Selected"]
    chat.press(SPACE)
    assert chat.selected() == [4] and chat.said() == ["Unselected"]
    chat.settings["user_interface"]["space_selects_in_selection_mode"] = False
    chat.press(SPACE)
    assert chat.selected() == [4] and chat.panel._play_selected.call_count == 2


def test_without_the_mode_setting_its_start_and_end_are_not_said(chat):
    chat.settings["user_interface"]["space_selects_in_selection_mode"] = False
    chat.press(CTRL_SPACE, CTRL_SPACE)
    assert chat.said() == ["Selected", "Unselected"]


def test_shift_arrows_extend_the_selection_and_load_more_at_the_edges(chat):
    chat.panel._load_older_history, chat.panel._load_newer_history = Mock(), Mock()
    chat.press(UP, UP)
    assert chat.selected() == [2, 3] and chat.index() == 1
    assert chat.said() == ["Selected. Selection mode enabled", "Selected"]
    chat.press(DOWN)  # already selected: only moves
    assert chat.index() == 2 and chat.said() == []
    chat.panel._load_older_history.assert_not_called()
    focus_row(chat.panel.messages_list, 0)
    chat.panel._load_older_history.reset_mock()
    chat.press(UP)
    chat.panel._load_older_history.assert_called_once_with()
    focus_row(chat.panel.messages_list, 3)
    chat.press(DOWN)
    chat.panel._load_newer_history.assert_called_once_with()
    assert chat.selected() == [2, 3] and chat.said() == []


def test_shift_home_and_end_select_to_the_edge_unless_something_plays(chat):
    chat.panel._load_older_history = Mock()
    focus_row(chat.panel.messages_list, 1)
    chat.press(END)
    assert chat.selected() == [2, 3, 4] and chat.index() == 3
    assert chat.said() == ["Selected. Selection mode enabled"]
    chat.press(HOME)
    assert chat.selected() == [1, 2, 3, 4] and chat.index() == 0
    chat.press(ESCAPE)
    chat.panel._playback = SimpleNamespace(source=object(), stream=Mock(tempo=0), speed_index=0)
    chat.panel._seek = Mock()
    chat.press(HOME, END)
    assert chat.selected() == [] and chat.panel._seek.call_count == 2
    chat.panel._playback = None


def test_ctrl_shift_space_selects_all_and_escape_clears_before_its_own_work(chat):
    chat.panel._on_back = Mock()
    chat.press(SELECT_ALL)
    assert chat.selected() == [1, 2, 3, 4] and chat.marked() == [0, 1, 2, 3]
    chat.press(SELECT_ALL)
    assert chat.selected() == []
    assert chat.said() == ["All selected. Selection mode enabled", "All deselected. Selection mode disabled"]
    chat.press(CTRL_SPACE)
    chat.focus = chat.panel.composer  # as in WhatsApp, from anywhere in the chat
    chat.press(ESCAPE)
    assert chat.selected() == [] and chat.said()[-1] == "All deselected. Selection mode disabled"
    chat.panel._on_back.assert_not_called()
    chat.press(ESCAPE)
    chat.panel._on_back.assert_called_once_with()


def test_escape_leaves_the_selection_alone_when_the_setting_says_so(chat):
    chat.settings["user_interface"]["escape_clears_selection"] = False
    chat.panel._on_back = Mock()
    chat.press(CTRL_SPACE, ESCAPE)
    assert chat.selected() == [4]
    chat.panel._on_back.assert_called_once_with()


def test_the_selection_outlives_new_and_older_messages_and_loses_deleted_ones(chat):
    focus_row(chat.panel.messages_list, 1)
    chat.press(CTRL_SPACE, DOWN)
    chat.show_messages(*map(raw_message, (1, 2, 3, 4, 5)))
    assert chat.marked() == [1, 2] and chat.index() == 2
    chat.show_messages(*map(raw_message, (7, 8)))  # another part of the history
    assert chat.selected() == [2, 3] and chat.marked() == []
    chat.show_messages(*map(raw_message, (1, 2, 3)))
    assert chat.marked() == [1, 2]
    chat.panel._drop_history_messages({3})
    assert chat.selected() == [2]


@pytest.mark.parametrize("leave", [
    lambda panel: panel._close_current_chat(),
    lambda panel: panel.on_hide(),
    lambda panel: panel._release_ui_resources(),
    lambda panel: panel._authorization_state("authorizationStateClosed"),
], ids=["chat left", "Telegram hidden", "account put away", "signed out"])
def test_nothing_stays_selected_after_the_chat_or_the_session_is_left(chat, leave):
    chat.press(CTRL_SPACE)
    chat.window.navigation_panel = Mock()
    leave(chat.panel)
    assert chat.panel._selections.get("messages", {}) == {} and chat.marked() == []


def test_rows_that_are_not_messages_cannot_be_selected(start):
    telegram = start(unread_count_separate_row=True)
    telegram.add_chat(10, "Anna")
    telegram.panel._unread_after, telegram.panel._unread_hint = 1, 1
    telegram.open(raw_message(1), raw_message(2))
    assert len(telegram.labels()) == 3
    focus_row(telegram.panel.messages_list, 1)
    telegram.press(CTRL_SPACE)
    assert telegram.selected() == []
    telegram.press(SELECT_ALL)
    assert telegram.selected() == [1, 2] and telegram.marked() == [0, 2]


def test_the_marker_stays_readable_in_a_long_row_and_goes_where_the_setting_says(start):
    telegram = start(message_list_mode="classic")
    telegram.add_chat(10, "Anna")
    telegram.open(raw_message(1, "long " * 400))
    telegram.press(CTRL_SPACE)
    (label,) = telegram.labels()
    end = telegram.panel._plain_message_rows[0].label[-30:]
    assert "2023" in end and label.endswith(f"{end} selected")  # the time is still read
    assert utf16_units(label) == ROW_TEXT_UNITS
    telegram.settings["user_interface"]["selected_announcement_position"] = "start"
    telegram.panel._refresh_messages()
    (label,) = telegram.labels()
    assert label.startswith("selected ") and label.endswith(end) and utf16_units(label) == ROW_TEXT_UNITS


def test_the_marker_takes_room_from_the_middle_of_a_row_only_when_it_has_to():
    assert mark_selected("a row", "selected", "end", 14) == "a row selected"
    assert mark_selected("a row" * 200, "selected", "end") == "a row" * 200 + " selected"
    row = "\U0001f600" * 252 + " (muted)"  # 512 units
    marked = mark_selected(row, "selected", "end", ROW_TEXT_UNITS)
    assert marked.endswith(" (muted) selected") and "\u2026" in marked and utf16_units(marked) <= ROW_TEXT_UNITS


def test_the_sound_marks_a_selected_row_the_user_lands_on(chat):
    chat.press(CTRL_SPACE)
    chat.sound.reset_mock()
    for row in (2, 3):
        chat.panel._on_message_focused(SimpleNamespace(GetIndex=lambda row=row: row, Skip=Mock()))
    chat.sound.play.assert_called_once_with()
    chat.panel.IsShownOnScreen = lambda: False
    chat.panel._on_message_focused(SimpleNamespace(GetIndex=lambda: 3, Skip=Mock()))
    chat.sound.play.assert_called_once_with()


def test_chats_are_selected_with_the_same_keys(chats):
    chats.press(CTRL_SPACE)
    assert chats.selected("chats") == [10] and chats.marked("chats") == [0]
    chats.press(DOWN)
    assert chats.selected("chats") == [10, 20] and chats.index("chats") == 1
    chats.press(SPACE)
    assert chats.selected("chats") == [10]
    chats.press(END)
    assert chats.selected("chats") == [10, 20, 30]
    chats.press(SELECT_ALL, SELECT_ALL, ESCAPE)
    assert chats.selected("chats") == []
    assert chats.said() == ["Selected. Selection mode enabled", "Selected", "Unselected", "Selected",
                            "All deselected. Selection mode disabled", "All selected. Selection mode enabled",
                            "All deselected. Selection mode disabled"]


def test_space_on_a_chat_is_untouched_while_nothing_shown_is_selected(chats):
    assert not chats.press(SPACE)
    chats.press(CTRL_SPACE)
    chats.said()
    chats.panel.chat_search.ChangeValue("Basia")  # hides the selected chat
    chats.panel._refresh_chats()
    focus_row(chats.panel.chats_list, 0)
    chats.press(SPACE)
    assert chats.selected("chats") == [10] and chats.said() == []


@pytest.fixture
def hidden_chat(chats):
    """Anna selected, and hidden by a search that shows only Basia."""
    chats.press(CTRL_SPACE)
    chats.panel.chat_search.ChangeValue("Basia")
    chats.panel._refresh_chats()
    focus_row(chats.panel.chats_list, 0)
    chats.said()
    return chats


def test_keys_act_on_the_focused_chat_while_no_selected_one_is_listed(hidden_chat, ask, monkeypatch):
    monkeypatch.setattr(panel_chat_actions, "confirm_delete_chat", Mock(return_value=True))
    hidden_chat.press(DELETE)
    (request,) = hidden_chat.answer("deleteChatHistory")
    assert request["chat_id"] == 20 and not ask.questions
    for chord, kind in (((CTRL | SHIFT, ord("Q")), "addChatToList"),
                        ((CTRL | SHIFT, ord("M")), "toggleChatIsMarkedAsUnread")):
        hidden_chat.press(chord)
        (request,) = hidden_chat.answer(kind)
        assert request["chat_id"] == 20
    assert hidden_chat.selected("chats") == [10]


@pytest.mark.parametrize(("chord", "title"), [
    ((BULK, ord("A")), "archive_selected_chats"), ((BULK, ord("R")), "mark_selected_read"),
    ((BULK, ord("U")), "mark_selected_unread")])
def test_commands_without_a_question_ask_about_chats_out_of_sight(hidden_chat, ask, chord, title):
    ask.answer = False
    before = len(hidden_chat.transport.sent)
    hidden_chat.press(chord)
    assert ask.questions == ["Chat: Anna.\nDo this with all the selected Telegram chats? Number of chats: 1.\n"
                             "Of these, not in the list now: 1."]
    assert ask.titles == [STRINGS[title].replace("&", "")] and ask.styles[0] & wx.NO_DEFAULT
    assert len(hidden_chat.transport.sent) == before and hidden_chat.selected("chats") == [10]
    ask.answer = True
    hidden_chat.press(chord)
    assert hidden_chat.selected("chats") == []


def test_muting_chats_out_of_sight_asks_before_the_menu(hidden_chat, ask, monkeypatch):
    hidden_chat.panel._choose_mute_duration = Mock(return_value=None)
    ask.answer = False
    menu_of(hidden_chat, "chats", monkeypatch, choose="Mute selected chats")
    hidden_chat.panel._choose_mute_duration.assert_not_called()
    ask.answer = True
    menu_of(hidden_chat, "chats", monkeypatch, choose="Mute selected chats")
    hidden_chat.panel._choose_mute_duration.assert_called_once()


def test_deleting_one_chat_names_it_and_says_it_is_out_of_sight(hidden_chat, ask):
    hidden_chat.press(BULK_DELETE)
    lines = ask.questions[0].split("\n")
    assert lines[0] == "Chat: Anna." and lines[-1] == "Of these, not in the list now: 1."
    (request,) = hidden_chat.answer("deleteChatHistory")
    assert request["chat_id"] == 10


def test_keys_act_on_the_focused_message_while_no_selected_one_is_listed(chat, ask):
    chat.press(CTRL_SPACE)
    chat.show_messages(*map(raw_message, (7, 8)))  # for example around a quoted message
    focus_row(chat.panel.messages_list, 1)
    chat.panel._delete_selected_message, chat.panel._delete_selection = Mock(), Mock()
    chat.panel._can_play_selected, chat.panel._play_selected = lambda: True, Mock()
    chat.panel._update_message_actions()
    chat.answer_rights()
    chat.press(DELETE, SPACE)
    chat.panel._delete_selected_message.assert_called_once_with()
    chat.panel._play_selected.assert_called_once_with()
    chat.panel._delete_selection.assert_not_called()
    assert chat.selected() == [4]
    chat.show_messages(*map(raw_message, (4, 5)))
    chat.press(DELETE)
    chat.panel._delete_selection.assert_called_once_with()


def test_deleting_messages_out_of_sight_says_so(chat, ask):
    ask.answer = False
    chat.press(UP, SPACE, CTRL_SPACE, DOWN)
    chat.show_messages(*map(raw_message, (4, 5)))
    chat.press(DELETE)
    chat.answer_rights()
    assert ask.questions == ["Delete the selected Telegram messages? Number of messages: 2.\n"
                             "Of these, not in the list now: 1."]


def test_a_message_selected_while_on_its_way_stays_selected(chat):
    chat.show_messages(raw_message(1), raw_message(4, sending_state={"@type": "messageSendingStatePending"}))
    chat.press(CTRL_SPACE)
    chat.panel._on_event_ui(chat.panel._connection_generation, TelegramEvent("sent", {
        "chat_id": 10, "old_message_id": 4, "new_message_id": 40}))
    assert chat.selected() == [40]
    chat.show_messages(raw_message(1), raw_message(40))
    assert chat.marked() == [1]


def test_a_chat_that_leaves_the_list_leaves_the_selection_and_each_list_has_its_own(chats):
    chats.press(SELECT_ALL)
    for order, name in (("0", "chatListMain"), ("7", "chatListArchive")):
        chats.service.process({"@type": "updateChatPosition", "chat_id": 20, "position": {
            "order": order, "list": {"@type": name}}})
    chats.panel._refresh_chats()
    assert chats.selected("chats") == [10, 30] and chats.marked("chats") == [0, 1]
    chats.panel._open_list = "archive"
    chats.panel._refresh_chats()
    assert chats.selected("chats") == [] and chats.marked("chats") == []
    chats.panel._open_list = "chats"
    chats.panel._refresh_chats()
    assert chats.marked("chats") == [0, 1]
    chats.panel.on_hide()
    chats.panel._refresh_chats()
    assert chats.marked("chats") == []


def test_help_describes_the_mode_where_it_works(chats):
    for view in ("chats", "messages"):
        assert STRINGS["telegram_selection_help"] in chats.panel.telegram_help_lines(view)
    assert any("Ctrl+Alt+Shift+C" in line for line in chats.panel.telegram_help_lines("messages"))
    assert STRINGS["telegram_selection_help"] not in chats.panel.telegram_help_lines("calls")


def test_the_shared_list_says_where_chats_can_be_selected():
    window = SimpleNamespace(settings={}, output=Mock(), i18n=SimpleNamespace(t=STRINGS.__getitem__))
    combined = SimpleNamespace(window=window, i18n=window.i18n, list=SimpleNamespace(HasFocus=lambda: True),
                               selected=lambda: SimpleNamespace(key=Telegram.key()))
    assert run_combined_list_shortcut(combined, key_event(CTRL_SPACE))
    window.output.assert_called_once_with(STRINGS["telegram_selection_not_shared"], interrupt=True)


# -- Keys and menu of the bulk actions -------------------------------------


def test_bulk_keys_say_that_nothing_is_selected_and_never_act_in_a_field(chat):
    for letter in "CEFXSYTN":
        assert chat.press((BULK, ord(letter)))
    assert chat.press((BULK, wx.WXK_DELETE))
    assert chat.said() == ["No messages selected."] * 9
    chat.focus = chat.panel.composer  # Ctrl+Alt+Shift+C is how AltGr types a capital letter
    for letter in "CEFXSYTNI":
        assert not chat.press((BULK, ord(letter)))
    assert chat.said() == []


def test_bulk_commands_telegram_lacks_say_so(chat):
    assert chat.press((BULK, ord("I")))  # Summarizing the selection.
    assert chat.said() == [STRINGS["telegram_bulk_unavailable"]]


@pytest.mark.parametrize(("chord", "handler"), [
    ((CTRL, ord("C")), "_copy_selection"), (DELETE, "_delete_selection"),
    ((CTRL | SHIFT, ord("E")), "_forward_selection"), ((CTRL | SHIFT, ord("S")), "_save_selection"),
    ((CTRL, ord("P")), "_pin_selection"), ((CTRL | SHIFT, ord("P")), "_pin_selection"),
])
def test_single_shortcuts_act_on_the_selection_if_the_setting_is_on(chat, chord, handler):
    chat.panel._selected_message = lambda: None  # nothing for the single commands to do
    setattr(chat.panel, handler, Mock())
    chat.press(chord)
    getattr(chat.panel, handler).assert_not_called()
    chat.press(CTRL_SPACE)
    assert chat.press(chord)
    getattr(chat.panel, handler).assert_called_once()
    chat.settings["user_interface"]["bulk_action_shortcuts"] = False
    chat.press(chord)
    getattr(chat.panel, handler).assert_called_once()


def test_a_recording_keeps_its_pause_key(chat):
    chat.panel._pin_selection, chat.panel._toggle_voice_pause = Mock(), Mock()
    chat.press(CTRL_SPACE)
    chat.panel._voice_state = "recording"
    chat.press((CTRL | SHIFT, ord("P")))
    chat.panel._pin_selection.assert_not_called()
    chat.panel._voice_state = "idle"


def menu_of(telegram, view, monkeypatch, choose=None):
    """The entries: a label, [label, submenu's entries] or "-"."""
    handlers, shown = {}, []

    class Menu:
        def __init__(self):
            self.entries = []

        def Append(self, _id, label):
            self.entries.append(label)
            return label

        def AppendSubMenu(self, menu, label):
            self.entries.append([label, menu.entries])

        def AppendSeparator(self):
            self.entries.append("-")

        def Bind(self, _event, handler, item):
            handlers[item] = handler

        def Destroy(self):
            pass

    def popup(menu):
        shown.append(menu.entries)
        for label, handler in handlers.items():
            if choose and label.startswith(choose):
                handler(None)

    monkeypatch.setattr(wx, "Menu", Menu)
    telegram.panel._list_for_view(view).PopupMenu = popup
    telegram.panel._show_action_menu(view, resolve=False)
    return shown[0]


def names(entries):
    return [label.split(" (")[0] for label in entries if isinstance(label, str)]


def test_without_a_selection_the_message_menu_only_gains_select_above_delete(chat, monkeypatch):
    chat.answer_rights()
    menu = menu_of(chat, "messages", monkeypatch)
    labels = names(menu)
    assert labels[:3] == ["Paste into the message editor from the message list", "Reply", "React"]
    place = labels.index(STRINGS["select_message"])
    assert labels[place + 1] == "Delete message"
    assert "-" not in menu and not any(label.endswith(" selected") for label in labels)
    assert labels.count(STRINGS["select_message"]) == 1


def test_the_message_menu_starts_with_the_bulk_actions(chat, monkeypatch):
    chat.press(CTRL_SPACE)
    menu = menu_of(chat, "messages", monkeypatch)
    assert menu[0][0] == "Bulk actions" and menu[1] == "-"
    assert names(menu[0][1]) == [
        "Copy selected", "Forward selected", "Save selected to Saved Messages", "Pin selected", "Unpin selected",
        "Save selected", *(STRINGS[key].replace("&", "") for key in (
            "transcribe_selected", "transcribe_selected_inline", "translate_selected",
            "transcription_bulk_delete_menu")), "Delete selected"]
    assert STRINGS["unselect_message"] in names(menu[2:])


def test_the_chat_menu_has_the_bulk_actions_in_whatsapps_submenu(chats, monkeypatch):
    chats.press(CTRL_SPACE)
    menu = menu_of(chats, "chats", monkeypatch)
    assert menu[0][0] == "Bulk actions" and menu[1] == "-"
    assert names(menu[0][1]) == [STRINGS[key].replace("&", "") for key in (
        "clear_selected_chats", "delete_selected_chats", "archive_selected_chats", "mark_selected_read",
        "mark_selected_unread", "telegram_mute_selected", "telegram_unmute_selected")]


# -- Deleting messages -----------------------------------------------------


def test_delete_asks_once_for_whom_and_says_one_result(chat, ask):
    ask.answer = 1  # for everyone
    chat.press(SELECT_ALL, DELETE)
    chat.said()
    assert not ask.questions  # not before Telegram has said what it allows
    chat.answer_rights()
    assert ask.questions == ["Delete the selected Telegram messages? Number of messages: 4."]
    assert ask.choices == [["Delete for me: 4", "Delete for everyone: 4"]]
    (request,) = chat.answer("deleteMessages")
    assert (request["chat_id"], request["message_ids"], request["revoke"]) == (10, [1, 2, 3, 4], True)
    assert chat.said() == ["Messages deleted: 4."] and chat.selected() == []


def test_delete_for_everyone_where_allowed_and_for_me_elsewhere(chat, ask):
    ask.answer = 1
    chat.properties = {1: only("can_be_deleted_only_for_self"), 2: only("can_be_pinned")}
    chat.press(SELECT_ALL, DELETE)
    chat.said()
    chat.answer_rights()
    assert ask.questions == ["Delete the selected Telegram messages? Number of messages: 3.\n"
                             "Left alone, because Telegram does not allow this: 1."]
    assert ask.choices == [["Delete for me: 3", "Delete for everyone: 2. Delete for me: 1"]]
    requests = chat.answer("deleteMessages", lambda request: {"@type": "ok"} if request["revoke"] else refused())
    assert [(request["message_ids"], request["revoke"]) for request in requests] == [([3, 4], True), ([1], False)]
    # The one left out was in the question; only what failed is in the result.
    assert chat.said() == ["Messages deleted: 2. Could not be done: 1."]


def test_a_failed_message_among_a_supergroups_does_not_spoil_the_count(chat, ask):
    chat.panel._current_chat = replace(chat.panel._current_chat, kind="chatTypeSupergroup")
    failed = {"@type": "messageSendingStateFailed", "error": {}}
    chat.show_messages(raw_message(1, is_outgoing=True, sending_state=failed), *map(raw_message, (2, 3)))
    ask.answer = 0  # for me: Telegram allows that only for the message it never sent
    chat.press(SELECT_ALL, DELETE)
    chat.said()
    chat.answer_rights()
    assert ask.choices == [["Delete for me: 1", "Delete for everyone: 2. Delete for me: 1"]]
    (request,) = chat.answer("deleteMessages")
    assert request["message_ids"] == [1] and chat.said() == ["Messages deleted: 1."]


def test_delete_with_one_possible_scope_is_a_question_defaulting_to_no(chat, ask):
    chat.properties = {number: only("can_be_deleted_only_for_self") for number in (1, 2, 3, 4)}
    ask.answer = False
    chat.press(SELECT_ALL, DELETE)
    chat.answer_rights()
    assert ask.styles[0] & wx.NO_DEFAULT and not ask.choices
    assert not chat.requests("deleteMessages") and chat.selected() == [1, 2, 3, 4]
    ask.answer = True
    chat.press(DELETE)
    chat.answer_rights()
    (request,) = chat.answer("deleteMessages")
    assert request["revoke"] is False


def test_backing_out_of_the_choice_deletes_nothing(chat, ask):
    ask.answer = False
    chat.press(CTRL_SPACE, DELETE)
    chat.answer_rights()
    assert ask.choices and not chat.requests("deleteMessages") and chat.selected() == [4]


def test_delete_says_when_telegram_allows_none_or_fails(chat, ask):
    chat.properties = {4: {}}
    chat.press(CTRL_SPACE, DELETE)
    chat.said()
    chat.answer_rights()
    assert not ask.questions and chat.said() == [STRINGS["telegram_bulk_none_allowed"]] and chat.selected() == [4]
    chat.press(DELETE)
    chat.answer("getMessageProperties", refused)
    assert not ask.questions and chat.said() == [STRINGS["telegram_bulk_none_allowed"]]
    chat.properties = {}
    chat.press(DELETE)
    chat.answer_rights()
    chat.answer("deleteMessages", refused)
    assert chat.said() == ["Telegram could not complete this action."]


@pytest.mark.parametrize("meanwhile", [
    lambda chat: chat.panel._close_current_chat(),
    lambda chat: setattr(chat, "focus", chat.panel.composer),
    lambda chat: setattr(chat.panel, "IsShownOnScreen", lambda: False),
    lambda chat: chat.panel._forget_selected_messages({4}),
    lambda chat: setattr(chat.panel, "_service", None),
], ids=["chat left", "elsewhere", "hidden", "selection changed", "signed out"])
def test_a_late_answer_does_not_open_the_question(chat, ask, meanwhile):
    chat.press(SELECT_ALL, DELETE)
    meanwhile(chat)
    chat.answer_rights()
    assert not ask.questions and not chat.requests("deleteMessages")


def test_more_than_a_hundred_messages_go_in_several_requests(start, ask):
    telegram = start(message_list_mode="listbox")
    telegram.add_chat(10, "Anna")
    telegram.open(*map(raw_message, range(1, 151)))
    ask.answer = 1
    telegram.press(SELECT_ALL, DELETE)
    telegram.said()
    telegram.answer_rights()
    requests = telegram.answer("deleteMessages")
    assert [len(request["message_ids"]) for request in requests] == [100, 50]
    assert telegram.said() == ["Messages deleted: 150."]
    assert chunks([]) == []


# -- Forwarding ------------------------------------------------------------


def forwarded(*ids, refuse=()):
    """TDLib's answer: the copies on their way, None for those refused."""
    return lambda request: {"@type": "messages", "messages": [
        None if number in refuse else {"id": 5000 + number, "chat_id": request["chat_id"], "sending_state": {
            "@type": "messageSendingStatePending"}} for number in ids]}


def outcome(telegram, number, kind="sent"):
    telegram.panel._on_event_ui(telegram.panel._connection_generation, TelegramEvent(kind, {
        "chat_id": 20, "old_message_id": 5000 + number, "new_message_id": 9000 + number}))


@pytest.fixture
def forward(chat):
    chat.add_chat(20, "Basia")
    chat.panel._select_destination = Mock(return_value=Telegram.key(20))
    chat.press(SELECT_ALL, (BULK, ord("E")))
    chat.said()
    return chat


def test_forward_is_reported_once_when_all_have_gone(forward):
    forward.panel._select_destination.assert_called_once_with(
        STRINGS["forward_selected_messages_title"], kind=("messageText",))
    forward.answer_rights()
    (request,) = forward.answer("forwardMessages", forwarded(1, 2, 3, 4))
    assert request["message_ids"] == [1, 2, 3, 4] and (request["chat_id"], request["from_chat_id"]) == (20, 10)
    assert forward.selected() == []
    for number in (1, 2, 3):
        outcome(forward, number)
    assert forward.said() == []
    outcome(forward, 4)
    assert forward.said() == ["4 messages forwarded."] and forward.panel._bulk_sends == {}
    forward.panel._play_effect.assert_called_once_with("message_sent_sound")


def test_forward_counts_what_telegram_refused_or_could_not_send(forward):
    forward.properties = {1: only("can_be_saved")}
    forward.answer_rights()
    (request,) = forward.answer("forwardMessages", forwarded(2, 3, 4, refuse=(3,)))
    assert request["message_ids"] == [2, 3, 4]
    outcome(forward, 2)
    outcome(forward, 4, "send_failed")
    assert forward.said() == ["Message forwarded. Could not be done: 3."]


def test_forward_that_fails_altogether_says_so(forward):
    forward.answer_rights()
    forward.answer("forwardMessages", refused)
    assert forward.said() == ["Telegram could not complete this action."]


def test_forward_goes_silent_once_the_session_has_ended(forward):
    forward.answer_rights()
    (request,) = forward.requests("forwardMessages")
    forward.panel._release_ui_resources()
    forward.panel._service = None
    forward.said()
    forward.service.process({**forwarded(1, 2, 3, 4)(request), "@extra": request["@extra"]})
    assert forward.said() == [] and forward.panel._bulk_sends == {}


def test_forwarding_many_messages_says_at_the_start_that_it_will_take_a_while(start):
    telegram = start()
    for number, title in ((10, "Anna"), (20, "Basia")):
        telegram.add_chat(number, title)
    telegram.open(*map(raw_message, range(1, 13)))
    telegram.panel._select_destination = Mock(return_value=Telegram.key(20))
    telegram.press(SELECT_ALL, (BULK, ord("E")))
    telegram.said()
    telegram.answer_rights()
    assert telegram.requests("forwardMessages") and telegram.said() == [STRINGS["telegram_bulk_in_progress"]]


def test_protected_chats_say_why_nothing_can_be_taken_out(chat):
    chat.panel._current_chat = replace(chat.panel._current_chat, protected=True)
    chat.press(SELECT_ALL)
    chat.said()
    for letter in "CEFS":
        chat.press((BULK, ord(letter)))
    assert chat.said() == [STRINGS["telegram_bulk_protected"]] * 4 and chat.selected() == [1, 2, 3, 4]


def test_save_to_saved_messages_forwards_there(chat):
    chat.add_chat(20, "Saved")
    chat.panel._saved_chat = lambda ready, failed: ready(SimpleNamespace(key=Telegram.key(20)))
    chat.press(CTRL_SPACE, (BULK, ord("F")))
    chat.answer_rights()
    (request,) = chat.requests("forwardMessages")
    assert request["chat_id"] == 20 and request["message_ids"] == [4]


def test_the_destination_must_take_every_kind_selected(chat, monkeypatch):
    text_only = {"can_send_basic_messages": True, "can_send_documents": False}
    chat.add_chat(20, "Basia")
    chat.add_chat(30, "Celina", permissions=text_only)
    monkeypatch.setattr(panel_operations, "choose", chosen := Mock(return_value=None))
    chat.show_messages(raw_message(1), raw_file(2))
    chat.press(SELECT_ALL, (BULK, ord("E")))
    assert [choice.label for choice in chosen.call_args.args[3]] == ["Anna", "Basia"]
    assert chat.selected() == [1, 2] and not chat.requests("forwardMessages")


# -- Copy, save, pin, translate --------------------------------------------


def file_on_disk(path):
    """File 1002 is downloaded to *path*; any other is refused."""
    return lambda request: {"@type": "file", "local": {
        "path": str(path), "is_downloading_completed": True}} if request["file_id"] == 1002 else refused()


def test_copy_joins_the_texts_and_brings_the_files(chat, monkeypatch, tmp_path):
    copied = []
    monkeypatch.setattr(panel_bulk_messages.pyperclip, "copy", copied.append)
    monkeypatch.setattr(panel_bulk_messages, "set_clipboard_files_and_text",
                        lambda paths, text: copied.append((paths, text)) or True)
    chat.press(UP, UP, (CTRL, ord("C")))
    chat.answer_rights()
    lines = copied[0].splitlines()
    assert len(lines) == 2 and lines[0].endswith("Anna: text 2") and lines[1].endswith("Anna: text 3")
    assert chat.said()[-1] == "Messages copied to the clipboard as a single text." and chat.selected() == []

    chat.show_messages(raw_message(1), raw_file(2), raw_file(3))
    chat.press(SELECT_ALL, (BULK, ord("C")))
    chat.answer_rights()
    target = tmp_path / "2.txt"
    target.write_text("x", encoding="utf-8")
    chat.answer("downloadFile", file_on_disk(target))
    paths, text = copied[-1]
    assert list(map(str, paths)) == [str(target)] and text.endswith("text 1")
    assert chat.said()[-1] == "Messages copied. 1 could not be copied."


def test_save_puts_the_files_in_one_folder_and_overwrites_nothing(chat, monkeypatch, tmp_path):
    class Folder:
        def __init__(self, *_, **__):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return None

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(tmp_path)

    class AtOnce:
        def __init__(self, target, **_):
            self.start = target

    monkeypatch.setattr(wx, "DirDialog", Folder)
    monkeypatch.setattr(panel_bulk_messages.threading, "Thread", AtOnce)
    monkeypatch.setattr(panel_bulk_messages, "resolve_save_dialog_folder", lambda settings: "")
    chat.press(CTRL_SPACE, (BULK, ord("S")))
    assert chat.said()[-1] == "None of the selected messages has a file to save"
    chat.show_messages(raw_message(1), raw_file(2), raw_file(3))
    (tmp_path / "source").mkdir()
    source = tmp_path / "source" / "x.txt"
    source.write_text("new", encoding="utf-8")
    (tmp_path / "2.txt").write_text("old", encoding="utf-8")
    chat.press(SELECT_ALL, (BULK, ord("S")))
    chat.answer_rights()
    chat.answer("downloadFile", file_on_disk(source))
    assert {path.name: path.read_text(encoding="utf-8") for path in Path(tmp_path).glob("*.txt")} == {
        "2.txt": "old", "2_1.txt": "new"}
    assert chat.said()[-1] == "Files saved: 1. Could not be done: 1."
    assert unused_path(tmp_path, "new.txt").name == "new.txt"


def test_pin_and_unpin_only_what_needs_it(chat):
    chat.show_messages(raw_message(1, is_pinned=True), raw_message(2), raw_message(3))
    chat.properties = {3: only("can_be_saved")}
    chat.press(SELECT_ALL, (CTRL, ord("P")))
    chat.said()
    chat.answer_rights()
    (request,) = chat.answer("pinChatMessage")
    assert request["message_id"] == 2 and request["only_for_self"] is False
    assert chat.said() == ["Messages pinned. Could not be done: 1."]
    chat.show_messages(raw_message(1, is_pinned=True))
    chat.press(CTRL_SPACE, (BULK, ord("X")))
    assert chat.said()[-1] == "Nothing to do for the selected messages."
    chat.press((CTRL, ord("P")))  # all pinned: the single key unpins them
    chat.answer_rights()
    (request,) = chat.answer("unpinChatMessage")
    assert request["message_id"] == 1 and chat.said() == ["Messages unpinned."]


@pytest.fixture
def translation(chat, monkeypatch):
    monkeypatch.setattr(panel_bulk_messages, "show_message_text", shown := Mock())
    monkeypatch.setattr(panel_bulk_messages, "translation_target", lambda *_: "pl")
    chat.press(CTRL_SPACE, UP, (BULK, ord("Y")))
    chat.answer_rights()
    return chat, shown


def test_translate_shows_the_texts_in_one_window(translation):
    chat, shown = translation
    requests = chat.answer("translateMessageText", lambda request: {
        "@type": "formattedText", "text": "po polsku"} if request["message_id"] == 3 else refused())
    assert [request["message_id"] for request in requests] == [3, 4]
    shown.assert_called_once()
    assert shown.call_args.args[1] == "Anna: po polsku\n\nCould not be done: 1." and chat.selected() == [3, 4]
    assert shown.call_args.kwargs["allow_copy"] is True


def translated(request):
    return {"@type": "formattedText", "text": "po polsku"}


@pytest.mark.parametrize("rights", [refused(), {"@type": "messageProperties", "can_be_saved": False}])
def test_a_translation_telegram_does_not_say_may_be_copied_may_not(chat, monkeypatch, rights):
    monkeypatch.setattr(panel_bulk_messages, "show_message_text", shown := Mock())
    chat.press(CTRL_SPACE, (BULK, ord("Y")))
    chat.answer("getMessageProperties", lambda request: rights)
    chat.answer("translateMessageText", translated)
    assert shown.call_args.kwargs["allow_copy"] is False


def test_more_than_fifty_messages_are_not_translated_and_that_is_said(start, monkeypatch):
    monkeypatch.setattr(panel_bulk_messages, "show_message_text", shown := Mock())
    telegram = start()
    telegram.add_chat(10, "Anna")
    telegram.open(*map(raw_message, range(1, 54)))
    telegram.press(SELECT_ALL, (BULK, ord("Y")))
    telegram.answer_rights()
    assert len(telegram.answer("translateMessageText", translated)) == 50
    assert shown.call_args.args[1].endswith(
        "\n\nAt most 50 messages are translated at a time. Not translated: 3.")
    assert "Could not" not in shown.call_args.args[1]


def test_a_late_translation_does_not_open_a_window(translation):
    chat, shown = translation
    chat.focus = chat.panel.composer
    chat.answer("translateMessageText", translated)
    shown.assert_not_called()


# -- Chats -----------------------------------------------------------------


def test_chats_bulk_keys_say_that_nothing_is_selected(chats):
    for chord in ((BULK, ord("L")), BULK_DELETE, (BULK, ord("A")), (BULK, ord("R")), (BULK, ord("U"))):
        assert chats.press(chord)
    assert chats.said() == ["No chats selected."] * 5
    chats.focus = chats.panel.chat_search
    assert not chats.press((BULK, ord("A")))


def test_archive_sends_one_request_for_each_chat_and_reports_once(chats):
    chats.press(CTRL_SPACE, DOWN, (BULK, ord("A")))
    chats.said()
    requests = chats.answer("addChatToList", lambda request: {"@type": "ok"} if request["chat_id"] == 10
                            else refused())
    assert [(item["chat_id"], item["chat_list"]["@type"]) for item in requests] == [
        (10, "chatListArchive"), (20, "chatListArchive")]
    assert chats.said() == ["Chats archived. Could not be done: 1."]
    assert chats.selected("chats") == [] and not chats.panel._chat_update_pending


def test_unarchive_from_the_archive(chats, monkeypatch):
    chats.add_chat(40, "Dorota", archived=True)
    chats.panel._open_list = "archive"
    chats.panel._refresh_chats()
    focus_row(chats.panel.chats_list, 0)
    chats.press(CTRL_SPACE)
    assert "Unarchive selected chats" in names(menu_of(chats, "chats", monkeypatch)[0][1])
    chats.press((BULK, ord("A")))
    chats.said()
    (request,) = chats.answer("addChatToList")
    assert request["chat_id"] == 40 and request["chat_list"] == {"@type": "chatListMain"}
    assert chats.said() == ["Chats unarchived."]


def test_mark_read_views_the_last_message_that_was_sent(chats):
    chats.add_chat(40, "Dorota", unread_count=2, last_message=raw_message(7, chat_id=40))
    chats.add_chat(50, "Ewa", unread_count=1, is_marked_as_unread=True, last_message=raw_message(
        8, chat_id=50, sending_state={"@type": "messageSendingStatePending"}))
    chats.panel._refresh_chats()
    chats.press(SELECT_ALL, (CTRL | SHIFT, ord("M")))
    chats.said()
    assert [item["chat_id"] for item in chats.requests("getChatHistory")] == [50]
    chats.answer("getChatHistory", lambda request: {"@type": "messages", "messages": [
        {"id": 8, "sending_state": {"@type": "messageSendingStatePending"}}, raw_message(6, chat_id=50)]})
    viewed = chats.answer("viewMessages")
    assert {item["chat_id"]: item["message_ids"] for item in viewed} == {40: [7], 50: [6]}
    assert all(item["force_read"] for item in viewed)
    (unmarked,) = chats.answer("toggleChatIsMarkedAsUnread")
    assert unmarked["chat_id"] == 50 and unmarked["is_marked_as_unread"] is False
    assert chats.said() == ["Chats marked as read."]


def test_the_single_key_marks_unread_when_all_are_read(chats):
    chats.press(CTRL_SPACE, DOWN, (CTRL | SHIFT, ord("M")))
    requests = chats.answer("toggleChatIsMarkedAsUnread")
    assert [(item["chat_id"], item["is_marked_as_unread"]) for item in requests] == [(10, True), (20, True)]
    assert chats.said()[-1] == "Chats marked as unread."


def test_mute_asks_once_for_how_long(chats, monkeypatch):
    chats.service.own_user_id = 30  # Saved Messages cannot be muted
    chats.panel._refresh_chats()
    muted = []
    monkeypatch.setattr(chats.service, "set_chat_mute", lambda key, seconds: muted.append(
        (key.chat_id, seconds)) or chats.service.request({"@type": "mute"}))
    chats.panel._choose_mute_duration = Mock(return_value=3600)
    chats.press(SELECT_ALL)
    chats.said()
    menu_of(chats, "chats", monkeypatch, choose="Mute selected chats")
    chats.panel._choose_mute_duration.assert_called_once()
    chats.answer("mute")
    assert muted == [(10, 3600), (20, 3600)] and chats.said() == ["Chats muted. Could not be done: 1."]
    chats.press(CTRL_SPACE)
    chats.said()
    menu_of(chats, "chats", monkeypatch, choose="Unmute selected chats")
    chats.answer("mute")
    assert muted[-1] == (10, 0) and chats.said() == ["Chats unmuted."]


def test_backing_out_of_the_mute_menu_changes_nothing(chats, monkeypatch):
    monkeypatch.setattr(chats.service, "set_chat_mute", Mock())
    chats.panel._choose_mute_duration = Mock(return_value=None)
    chats.press(CTRL_SPACE)
    menu_of(chats, "chats", monkeypatch, choose="Mute selected chats")
    chats.service.set_chat_mute.assert_not_called()
    assert chats.selected("chats") == [10]


@pytest.mark.parametrize(("chord", "bulk", "removes"), [
    (DELETE, BULK_DELETE, True), ((CTRL | SHIFT, ord("L")), (BULK, ord("L")), False)], ids=["delete", "clear"])
def test_clearing_and_deleting_chats_always_ask_and_only_touch_this_account(chats, ask, chord, bulk, removes):
    chats.add_chat(40, "Dorota", can_be_deleted_only_for_self=False)
    chats.panel._refresh_chats()
    chats.settings["general"] = {"confirm_delete_chat": False, "confirm_clear_chat": False}
    ask.answer = False
    chats.press(SELECT_ALL, bulk)
    assert "Number of chats: 3." in ask.questions[0] and "Left alone" in ask.questions[0]
    assert ask.styles[0] & wx.NO_DEFAULT
    assert not chats.requests("deleteChatHistory") and chats.selected("chats") == [10, 20, 30, 40]
    ask.answer = True
    chats.said()
    chats.press(chord)
    requests = chats.answer("deleteChatHistory", lambda request: refused() if request["chat_id"] == 20
                            else {"@type": "ok"})
    assert [item["chat_id"] for item in requests] == [10, 20, 30]
    assert all(item["revoke"] is False and item["remove_from_chat_list"] is removes for item in requests)
    (said,) = chats.said()
    assert said.endswith("Could not be done: 2.") and chats.selected("chats") == []


def test_chats_that_cannot_be_deleted_say_so_without_a_question(chats, ask):
    chats.add_chat(40, "Dorota", can_be_deleted_only_for_self=False)
    chats.panel._refresh_chats()
    focus_row(chats.panel.chats_list, 3)
    chats.press(CTRL_SPACE, BULK_DELETE)
    assert not ask.questions and chats.said()[-1] == STRINGS["telegram_bulk_none_allowed"]


@pytest.mark.parametrize(("chord", "result"), [
    (BULK_DELETE, "Deleted successfully."), ((BULK, ord("L")), "Chats cleared.")])
def test_saved_messages_are_never_cleared_or_deleted_with_other_chats(chats, ask, chord, result):
    chats.service.own_user_id = 30
    chats.panel._refresh_chats()
    chats.press(SELECT_ALL, chord)
    chats.said()
    assert "Number of chats: 2." in ask.questions[0] and "Saved Messages are left alone." in ask.questions[0]
    assert "Left alone, because" not in ask.questions[0]
    assert [item["chat_id"] for item in chats.answer("deleteChatHistory")] == [10, 20]
    assert chats.said() == [f"{result} Saved Messages are left alone."]
    focus_row(chats.panel.chats_list, 2)
    chats.press(CTRL_SPACE, chord)
    assert chats.said()[-1] == "Saved Messages are left alone." and len(ask.questions) == 1
    assert not chats.requests("deleteChatHistory")


def test_a_session_that_ends_meanwhile_is_neither_asked_nor_reported(start):
    telegram = start()
    for number in range(1, 13):
        telegram.add_chat(number, f"Chat {number}")
    telegram.show_chats()
    telegram.press(SELECT_ALL, (BULK, ord("A")))
    telegram.said()
    assert len(telegram.requests("addChatToList")) == BULK_REQUESTS  # a few at a time
    telegram.panel._service = None
    assert len(telegram.answer("addChatToList")) == BULK_REQUESTS
    assert telegram.said() == []


def test_the_next_request_goes_out_when_one_is_answered(start):
    telegram = start()
    for number in range(1, 13):
        telegram.add_chat(number, f"Chat {number}")
    telegram.show_chats()
    telegram.press(SELECT_ALL, (BULK, ord("A")))
    assert telegram.said()[-1] == STRINGS["telegram_bulk_in_progress"]
    assert len(telegram.answer("addChatToList")) == 12 and telegram.said() == ["Chats archived."]
