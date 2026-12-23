"""In Telegram a key with nothing to do says so, and never goes on to the
window, where Alt+Shift+C opens a menu. Typing, editing, moving about and the
window's own keys are left alone. No windows."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import wx

from core.keyboard_shortcuts import SECTION, binding_for
from core.combined_chats import CombinedChat
from core.shortcut_catalog import SHORTCUTS
from telegram.models import ChatKey, MessagePreview
from tests.test_telegram_panel_commands import Panel
from ui.combined_chats import CombinedChatsPanel
from ui.navigation import NavigationPanel

ALT, CTRL, SHIFT = wx.ACCEL_ALT, wx.ACCEL_CTRL, wx.ACCEL_SHIFT
HERE, TELEGRAM = "telegram_command_unavailable_here", "telegram_command_unavailable"
# Every locale has its own letters there.
MNEMONICS = {"type_message": "Napisz wiadomość &do", "messages": "&Wiadomości", "main_nav": "&Nawigacja",
             "calls_create_call_link_button": "U&twórz link"}


class KeyPanel(Panel):
    def __init__(self):
        super().__init__()
        self.main_window.output = Mock()
        self.i18n = SimpleNamespace(t=lambda key: MNEMONICS.get(key, key))
        self.main_window.i18n = self.i18n
        self._service.can_view_group_members = lambda key: False
        for name in ("messages_list", "chats_list", "composer", "chat_search", "call_list", "button"):
            setattr(self, name, object())
        self.calls_pane = SimpleNamespace(current_list=lambda: self.call_list)
        self.message = MessagePreview(self.key, 21, "Hello", 0, False, "messageText", True)
        self.properties = {}
        self._request_message_properties = Mock()

    def _selected_message(self):
        return self.message

    def _properties_for(self, message):
        return self.properties

    def _call_actions(self):
        return ()

    def _profile_for(self, view):
        return None

    _voice_busy_status = lambda self: f"voice {self._voice_state}"

    def press(self, view, focus, mod, key):
        """What was said, or None when the key went on to the window."""
        self.main_window.output.reset_mock()
        chord = mod, ord(key) if isinstance(key, str) else key
        handled = self._report_unavailable_key(view, chord, getattr(self, focus) if focus else None)
        assert handled is self.main_window.output.called
        if handled:
            (said,), options = self.main_window.output.call_args
            assert options == {"interrupt": True}
            return said
        return None


@pytest.mark.parametrize("view, focus, mod, key, said", [
    ("messages", "messages_list", ALT | SHIFT, "P", TELEGRAM),  # Opened File in some languages.
    ("messages", "composer", ALT | SHIFT, "P", TELEGRAM),
    ("messages", "composer", ALT, "U", TELEGRAM),
    ("messages", "button", CTRL | SHIFT, "H", TELEGRAM),
    ("chats", "chats_list", CTRL | SHIFT, "T", TELEGRAM),
    ("chats", "chats_list", ALT | SHIFT, "P", TELEGRAM),
    ("calls", "call_list", ALT | SHIFT, "P", TELEGRAM),
    # Telegram has these, only not here or not now.
    ("messages", "composer", ALT | SHIFT, "C", HERE),
    ("chats", "chats_list", ALT | SHIFT, "C", HERE),  # No phone number.
    ("chats", "chats_list", 0, wx.WXK_DELETE, HERE),
    ("chats", "chats_list", CTRL | SHIFT, "L", HERE),
    ("chats", "chats_list", CTRL, "V", HERE),
    ("messages", "composer", CTRL | SHIFT, "D", HERE),  # Nothing is known of the contact.
    ("messages", "composer", ALT | SHIFT, "D", HERE),  # A command of the message list.
    ("messages", "composer", ALT | SHIFT, "Y", HERE),  # Translating from here, too.
    ("messages", "composer", CTRL | SHIFT, "1", HERE),  # So is removing a bookmark.
    ("messages", "messages_list", 0, wx.WXK_DELETE, HERE),
    ("messages", "messages_list", CTRL, "O", HERE),
    ("messages", "messages_list", SHIFT, wx.WXK_RETURN, HERE),
    ("messages", "messages_list", CTRL, wx.WXK_RETURN, HERE),
    ("messages", "messages_list", CTRL | SHIFT, "S", "save_as_nothing_to_save"),
    # The transcription keys say what WhatsApp's say.
    ("messages", "messages_list", ALT | SHIFT, "T", "transcription_no_audio"),
    ("messages", "messages_list", ALT | SHIFT, "N", "transcription_no_audio"),
    # Alt+Shift+Delete is on for any message and says so itself, as in WhatsApp
    # (test_telegram_local_transcription.py).
    ("messages", "messages_list", ALT, wx.WXK_LEFT, None),
    ("messages", "messages_list", CTRL, wx.WXK_UP, HERE),  # No sender to follow.
])
def test_a_command_key_with_nothing_to_do_says_so(monkeypatch, view, focus, mod, key, said):
    from telegram import panel_action_catalog

    monkeypatch.setattr(panel_action_catalog, "can_follow_sender", lambda chat, message: False)
    panel = KeyPanel()
    panel._can_delete_chat = panel._can_clear_chat = panel._can_paste_chat_text = lambda chat: False
    assert panel.press(view, focus, mod, key) == said


@pytest.mark.parametrize("view, focus, mod, key", [
    # The window's own keys; the first two say that they are WhatsApp's.
    ("chats", "chats_list", 0, wx.WXK_F5), ("chats", "chats_list", SHIFT, wx.WXK_F5),
    # It goes to a Telegram bookmark from anywhere in the window.
    ("messages", "messages_list", CTRL, "3"), ("messages", "composer", CTRL, "3"), ("chats", "chats_list", CTRL, "3"),
    ("messages", "composer", CTRL | ALT, "0"),
    ("messages", "messages_list", CTRL | ALT | SHIFT, "M"), ("messages", "composer", CTRL, ","),
    ("messages", "composer", CTRL, "="), ("chats", "chats_list", CTRL, wx.WXK_F4),
    ("messages", "composer", CTRL | SHIFT, wx.WXK_F2), ("chats", "chats_list", 0, wx.WXK_F1),
    ("messages", "composer", ALT, wx.WXK_F4), ("messages", "composer", ALT, wx.WXK_SPACE),
    # Pausing audio is for either messenger's, whichever plays; offline mode is for both.
    ("messages", "messages_list", CTRL | ALT | SHIFT, "P"),
    *((view, focus, CTRL | ALT | SHIFT, "O") for view, focus in (
        ("messages", "messages_list"), ("messages", "composer"), ("messages", "button"), ("chats", "chats_list"),
        ("chats", "chat_search"), ("calls", "call_list"))),
    # Opening a menu of the window from a list.
    ("chats", "chats_list", ALT, "C"), ("chats", "chats_list", ALT, "E"), ("messages", "messages_list", ALT, "P"),
    # Typing and editing.
    ("messages", "composer", 0, "A"), ("messages", "composer", SHIFT, "A"), ("messages", "composer", 0, wx.WXK_DELETE),
    ("messages", "composer", CTRL | SHIFT, wx.WXK_DELETE), ("messages", "composer", SHIFT, wx.WXK_RETURN),
    ("messages", "composer", CTRL, "A"), ("messages", "composer", CTRL, "C"), ("messages", "composer", CTRL, "V"),
    ("messages", "composer", CTRL, "X"), ("messages", "composer", CTRL, "Z"), ("chats", "chat_search", CTRL, "V"),
    ("messages", "composer", CTRL | ALT, "C"), ("messages", "composer", CTRL | ALT | SHIFT, "C"),  # "ć" and "Ć"
    ("messages", "composer", CTRL | ALT | SHIFT, "S"), ("chats", "chat_search", CTRL | ALT | SHIFT, "L"),
    # The same letters find a row in a list.
    *(("chats", "chats_list", CTRL | ALT | SHIFT, letter) for letter in "ACELNSX"),
    ("chats", "chats_list", CTRL | ALT, "S"), ("messages", "messages_list", CTRL | ALT | SHIFT, "S"),
    ("calls", "call_list", CTRL | ALT | SHIFT, "L"),
    ("messages", "composer", CTRL, wx.WXK_RIGHT), ("messages", "composer", ALT, wx.WXK_UP),
    ("messages", "button", CTRL, "C"),  # The list of links copies its address.
    # Moving about and selecting.
    *(("messages", "messages_list", mod, key) for mod, key in (
        (0, wx.WXK_UP), (0, wx.WXK_LEFT), (SHIFT, wx.WXK_DOWN), (SHIFT, wx.WXK_HOME), (0, wx.WXK_SPACE),
        (CTRL, wx.WXK_SPACE), (CTRL | SHIFT, wx.WXK_SPACE), (0, wx.WXK_TAB), (CTRL, wx.WXK_TAB), (0, wx.WXK_ESCAPE),
        (0, wx.WXK_RETURN), (CTRL, wx.WXK_PAGEDOWN), (0, "K"))),
    ("chats", "chats_list", SHIFT, wx.WXK_RETURN), ("chats", "chats_list", CTRL, wx.WXK_UP),
    ("chats", "chats_list", SHIFT, wx.WXK_F10),
    ("messages", None, 0, wx.WXK_DELETE),
])
def test_other_keys_are_left_alone(view, focus, mod, key):
    assert KeyPanel().press(view, focus, mod, key) is None


@pytest.mark.parametrize("view, focus", [("messages", "messages_list"), ("messages", "composer"),
                                         ("chats", "chats_list"), ("calls", "call_list")])
def test_no_alt_shift_key_of_a_whatsapp_chat_reaches_the_menu_bar(view, focus):
    panel = KeyPanel()
    chords = {binding_for(row, {}, panel.i18n.t) for row in SHORTCUTS
              if row.scope in ("chats", "archived", "messages") and row.mod == ALT | SHIFT}
    assert len(chords) > 25
    for mod, key in chords - {(ALT | SHIFT, wx.WXK_DELETE)}:  # Which opens no menu.
        done = panel._find_action_for_key(view, (mod, key), in_message_list=focus == "messages_list",
                                          in_chat_list=focus == "chats_list", in_composer=focus == "composer")
        assert done or panel.press(view, focus, mod, key), (mod, key)


def test_the_keys_are_the_ones_the_user_has_set():
    panel = KeyPanel()
    settings = panel.main_window.settings[SECTION] = {"messages.ID_ALT_SHIFT_P": [ALT | SHIFT, ord("W")]}
    assert panel.press("messages", "composer", ALT | SHIFT, "P") is None
    assert panel.press("messages", "composer", ALT | SHIFT, "W") == TELEGRAM
    settings["messages.ID_ALT_SHIFT_P"] = None
    assert panel.press("messages", "composer", ALT | SHIFT, "W") is None
    # A command of the window moved onto one of them wins.
    settings["main.ID_CTRL_COMMA"] = [ALT | SHIFT, ord("Y")]
    assert panel.press("messages", "composer", ALT | SHIFT, "Y") is None


def test_a_telegram_command_moved_onto_such_a_letter_still_says_so():
    panel = KeyPanel()
    panel._can_delete_chat = lambda chat: False
    panel.main_window.settings[SECTION] = {"chats.ID_DELETE_CONV": [CTRL | ALT | SHIFT, ord("S")]}
    assert panel.press("chats", "chats_list", CTRL | ALT | SHIFT, "S") == HERE


def test_alt_e_and_delete_say_why_when_it_is_certain():
    panel = KeyPanel()
    edit, delete = (("messages", "messages_list", ALT, "E"), ("messages", "messages_list", 0, wx.WXK_DELETE))
    panel.properties = None
    assert panel.press(*edit) == panel.press(*delete) == "telegram_checking_message"
    panel._request_message_properties.assert_called_with(panel.message)
    panel.properties = {}
    assert panel.press(*edit) == "telegram_edit_own_only"
    assert panel.press(*delete) == HERE
    panel.message = replace(panel.message, is_outgoing=True)
    assert panel.press(*edit) == HERE
    panel.message = None
    assert panel.press(*edit) == HERE


def test_what_may_not_be_taken_out_of_a_protected_chat_says_so():
    panel = KeyPanel()
    keys = ((CTRL, "C"), (CTRL | SHIFT, "S"), (CTRL | SHIFT, "E"), (CTRL, wx.WXK_RETURN))
    panel._current_chat = replace(panel._current_chat, protected=True)
    assert {panel.press("messages", "messages_list", *key) for key in keys} == {"telegram_bulk_protected"}
    panel._current_chat, panel.message = replace(panel._current_chat, protected=False), None
    assert panel.press("messages", "messages_list", CTRL | SHIFT, "S") == "save_as_nothing_to_save"


def test_what_has_to_wait_for_the_voice_message_says_so():
    panel = KeyPanel()
    panel._voice_state = "sending"
    assert panel.press("messages", "composer", CTRL, "W") == "voice sending"
    assert panel.press("messages", "composer", CTRL, "R") == "voice sending"
    assert panel.press("chats", "chats_list", CTRL, "N") == "voice sending"
    assert panel.press("messages", "composer", CTRL, "N") == "voice sending"
    panel._voice_state = "idle"
    assert panel.press("chats", "chats_list", CTRL, "W") == HERE


def test_the_next_topic_key_says_when_there_is_none():
    panel = KeyPanel()
    panel._can_step_topic = lambda direction: False
    assert panel.press("messages", "composer", CTRL, wx.WXK_PAGEDOWN) is None  # A chat without topics.
    panel._current_chat = replace(panel._current_chat, key=replace(panel.key, topic_id=3))
    assert panel.press("messages", "composer", CTRL, wx.WXK_PAGEDOWN) == HERE


def key_event(mod, key):
    modifiers = (wx.MOD_ALT if mod & ALT else 0) | (wx.MOD_CONTROL if mod & CTRL else 0) | (
        wx.MOD_SHIFT if mod & SHIFT else 0)
    return SimpleNamespace(GetKeyCode=lambda: ord(key) if isinstance(key, str) else key,
                           GetModifiers=lambda: modifiers, Skip=Mock())


@pytest.mark.parametrize("name", ["_telegram_mentions", "_inline_bot_list"])
@pytest.mark.parametrize("mod, key, said, ran", [
    (ALT | SHIFT, "P", TELEGRAM, None), (ALT | SHIFT, "D", HERE, None), (ALT, "U", TELEGRAM, None),
    (CTRL, "W", None, "back"),  # As from the message field.
    (0, wx.WXK_DOWN, None, None), (0, "A", None, None), (SHIFT, "A", None, None), (0, wx.WXK_TAB, None, None),
    (CTRL | ALT | SHIFT, "S", None, None), (CTRL, ",", None, None),
])
def test_the_lists_of_people_and_of_results_say_so_too(monkeypatch, name, mod, key, said, ran):
    panel = KeyPanel()
    panel._command_view = lambda focus: "messages"
    panel._start_typing = Mock(return_value=False)
    panel._run_action = Mock()
    panel._telegram_mentions, panel._inline_bot_list = Mock(), Mock()
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: getattr(panel, name)))
    event = key_event(mod, key)
    panel._telegram_key(event)
    assert panel.main_window.output.call_args_list == ([call(said, interrupt=True)] if said else [])
    assert panel._run_action.call_args_list == ([call("messages", ran)] if ran else [])
    assert event.Skip.called is not bool(said or ran)
    if not mod and not said:
        panel._start_typing.assert_not_called()


@pytest.mark.parametrize("shown", ["telegram_panel", "combined_chats_panel", None])
@pytest.mark.parametrize("mod, key, said", [
    (ALT | SHIFT, "P", True), (ALT | SHIFT, "C", True), (CTRL | SHIFT, "T", True), (0, wx.WXK_F3, True),
    (0, wx.WXK_DOWN, False), (0, wx.WXK_RETURN, False), (0, wx.WXK_SPACE, False), (CTRL, wx.WXK_F1, False),
    (0, "A", False), (0, wx.WXK_F5, False), (CTRL, "3", False), (ALT, "3", False), (ALT, "N", False),
    (CTRL | ALT | SHIFT, "S", False), (CTRL | ALT | SHIFT, "M", False),
])
def test_the_main_navigation_says_so_beside_telegram_alone(shown, mod, key, said):
    window = SimpleNamespace(settings={}, output=Mock(), i18n=SimpleNamespace(t=lambda key: MNEMONICS.get(key, key)))
    if shown:
        setattr(window, shown, SimpleNamespace(IsShown=lambda: True, navigation_row_labels=dict))
    event = key_event(mod, key)
    NavigationPanel._on_nav_char_hook(SimpleNamespace(main_window=window), event)
    assert event.Skip.called is not bool(said and shown)
    assert window.output.call_args_list == ([call(HERE, interrupt=True)] if said and shown else [])


@pytest.mark.parametrize("view, swallowed", [("messages", True), ("auth", False)])
def test_the_key_hook_keeps_such_a_key_from_the_window(monkeypatch, view, swallowed):
    panel = KeyPanel()
    panel._command_view = lambda focus: view
    panel._start_typing = Mock(return_value=False)
    panel._telegram_mentions = panel._inline_bot_list = Mock(IsShown=lambda: False)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: panel.messages_list))
    event = SimpleNamespace(GetKeyCode=lambda: ord("P"), GetModifiers=lambda: wx.MOD_ALT | wx.MOD_SHIFT, Skip=Mock())
    panel._telegram_key(event)
    assert event.Skip.called is not swallowed
    assert panel.main_window.output.called is swallowed


@pytest.mark.parametrize("enabled", [True, False])
def test_alt_d_in_a_chat_one_cannot_write_to_says_so(enabled):
    panel = KeyPanel()
    panel.composer = Mock(IsEnabled=lambda: enabled)
    panel._require_open_chat = lambda: True
    panel._focus_composer()
    assert panel.composer.SetFocus.called is enabled
    assert panel.main_window.output.called is not enabled


def shared_list(provider, *, focus="list"):
    key = ChatKey(provider, "test", 9 if provider == "telegram" else "a@s.whatsapp.net")
    telegram = KeyPanel()
    telegram._chat_in_view = lambda view: telegram._current_chat
    window = SimpleNamespace(settings={}, i18n=telegram.i18n, output=Mock(), account_id="test")
    panel = SimpleNamespace(
        window=window, i18n=window.i18n, selected=lambda: CombinedChat(key, "Anna"), paste_selected=Mock(),
        list=SimpleNamespace(HasFocus=lambda: focus == "list"),
        search=SimpleNamespace(HasFocus=lambda: focus == "search", GetValue=lambda: ""),
        sources=SimpleNamespace(telegram=telegram, telegram_chat=lambda key: telegram._current_chat,
                                editable_whatsapp_chat=lambda row: None, can_paste_text=lambda row: False,
                                opening_blocked=lambda: False))
    return panel, window


@pytest.mark.parametrize("provider", ["whatsapp", "telegram"])
@pytest.mark.parametrize("focus, mod, key, said", [
    ("list", 0, wx.WXK_DELETE, True), ("list", ALT | SHIFT, "C", True), ("list", CTRL | SHIFT, "T", True),
    ("list", CTRL, "V", True), ("list", ALT | SHIFT, "P", True), ("list", ALT | SHIFT, "2", True),
    ("search", CTRL | SHIFT, "T", True),
    ("list", 0, wx.WXK_F5, False), ("list", CTRL, "3", False), ("list", ALT, "3", False), ("list", ALT, "W", False),
    ("list", 0, wx.WXK_DOWN, False), ("list", SHIFT, wx.WXK_RETURN, False), ("list", CTRL | ALT, "0", False),
    ("search", 0, wx.WXK_DELETE, False), ("search", CTRL, "V", False), ("search", CTRL | ALT | SHIFT, "L", False),
    ("list", CTRL | ALT | SHIFT, "L", False), ("list", CTRL | ALT | SHIFT, "A", False),
    ("list", CTRL | ALT | SHIFT, "O", False), ("search", CTRL | ALT | SHIFT, "O", False),
])
def test_the_shared_list_says_so_too(provider, focus, mod, key, said):
    panel, window = shared_list(provider, focus=focus)
    telegram = panel.sources.telegram
    telegram._can_delete_chat = lambda chat: False
    event = key_event(mod, key)
    CombinedChatsPanel._on_shortcut(panel, event)
    assert event.Skip.called is not said
    assert [args.args for args in window.output.call_args_list] == ([(HERE,)] if said else [])
    panel.paste_selected.assert_not_called()
