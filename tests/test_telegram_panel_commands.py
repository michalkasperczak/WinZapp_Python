from types import SimpleNamespace
from unittest.mock import Mock

import wx

from core.keyboard_shortcuts import conflicts
from core.shortcut_catalog import SHORTCUTS, TELEGRAM_CHAT_FILTERS
from telegram.panel_chat_actions import TelegramChatActionsMixin
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_content import TelegramContentMixin
from telegram.models import ChatKey, ChatPreview, MessagePreview


class Panel(TelegramCommandsMixin, TelegramChatsMixin, TelegramContentMixin, TelegramChatActionsMixin):
    def __init__(self):
        self._service = SimpleNamespace(authorization_state="authorizationStateReady")
        self.key = ChatKey("telegram", "test", 10)
        self._current_chat = ChatPreview(self.key, "Sample", "", 0, 0, True, "chatTypePrivate", True, True)
        self._open_list = "chats"
        self._reply_to = None
        self._pending_file_id = None
        self._voice_state = "idle"
        self._reaction_pending = False
        self._chat_update_pending = set()
        self._saving_to_telegram = False
        self._messages = []
        self._playback = None
        self.main_window = SimpleNamespace(settings={})
        self._on_reply = Mock()
        self._show_action_menu = Mock()
        self._action_buttons = {"reply": Mock(), "record": Mock()}
        self.i18n = SimpleNamespace(t=lambda key: "&" + key)

    def _selected_message(self):
        return MessagePreview(self.key, 21, "Hello", 0, False, "messageText", True)

    def _selected_chat(self):
        return self._current_chat

    def _profile_for(self, view):
        return None

    def _properties_for(self, selected):
        return None

    def _can_return_to_reply(self, selected):
        return False

    def _can_reply_privately(self, selected):
        return False

    def _can_add_contact(self, profile):
        return False

    def _can_step_topic(self, direction):
        return False

    def _speed_label(self):
        return "telegram_speed_normal"

    def _speed_available(self):
        return False

    def _voice_available(self):
        return True

    def _voice_pending(self):
        return self._voice_state != "idle"

    def _can_play_selected(self):
        return False


def test_context_actions_buttons_and_dispatch_share_reply_permissions():
    panel = Panel()
    action = next(action for action in panel._actions("messages") if action.name == "reply")
    assert action.enabled and panel._action_label(action) == "telegram_reply"
    panel._refresh_action_buttons()
    panel._action_buttons["reply"].SetLabel.assert_called_with("telegram_reply")
    panel._action_buttons["reply"].Enable.assert_called_with(True)
    panel._run_action("messages", "reply")
    panel._on_reply.assert_called_once_with()
    from dataclasses import replace
    panel._current_chat = replace(panel._current_chat, can_send=False)
    panel._refresh_action_buttons()
    panel._action_buttons["reply"].Enable.assert_called_with(False)
    panel._run_action("messages", "reply")
    panel._on_reply.assert_called_once_with()


def test_keyboard_routes_shift_f10_to_message_menu():
    panel = Panel()
    event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_F10, ShiftDown=lambda: True, Skip=Mock())
    panel._list_key("messages", event)
    panel._show_action_menu.assert_called_once_with("messages")
    event.Skip.assert_not_called()


def test_ctrl_r_uses_winzapp_semantics_and_record_button_can_prepare_a_draft():
    panel = Panel()
    chord = (2, ord("R"))
    assert panel._find_action_for_key("messages", chord) == "record"
    panel._voice_state = "opening"
    assert panel._find_action_for_key("messages", chord) is None
    actions = {action.name: action for action in panel._actions("messages") if action.enabled}
    assert "record" not in actions and "send_voice" not in actions
    assert "discard_voice" in actions
    for state in ("recording", "paused", "ready"):
        panel._voice_state = state
        actions = {action.name: action for action in panel._actions("messages") if action.enabled}
        assert "back" not in actions
        assert panel._find_action_for_key("messages", chord) == "send_voice"
        if state == "recording":
            assert actions["record"].label == "telegram_stop_recording"
            assert panel._find_action_for_key("messages", (6, ord("P"))) == "pause_voice"


def test_reply_override_is_shared_by_the_key_menu_and_contextual_help():
    panel = Panel()
    panel.main_window.settings["keyboard_shortcuts"] = {"messages.ID_ALT_R": [2, ord("J")]}
    assert panel._find_action_for_key("messages", (1, ord("R"))) is None
    assert panel._find_action_for_key("messages", (2, ord("J"))) == "reply"
    reply = next(action for action in panel._actions("messages") if action.name == "reply")
    assert panel._action_label_with_shortcut(reply) in panel.telegram_help_lines("messages")
    assert panel._find_action_for_key("messages", (2, ord("C")), in_composer=True) is None


def test_audio_follows_the_winzapp_message_list_binding_and_leaves_composer_space_alone():
    panel = Panel()
    panel._can_play_selected = lambda: True
    assert panel._find_action_for_key("messages", (0, wx.WXK_SPACE), in_message_list=True) == "play"
    assert panel._find_action_for_key("messages", (0, wx.WXK_SPACE), in_composer=True) is None
    assert panel._find_action_for_key("messages", (0, wx.WXK_RETURN), in_message_list=True) is None
    panel.main_window.settings["keyboard_shortcuts"] = {"message_list.play": [1, ord("P")]}
    play = next(action for action in panel._actions("messages") if action.name == "play")
    assert panel._find_action_for_key("messages", (1, ord("P")), in_message_list=True) == "play"
    assert panel._find_action_for_key("messages", (0, wx.WXK_SPACE), in_message_list=True) is None
    assert panel._action_label_with_shortcut(play) in panel.telegram_help_lines("messages")


def test_native_message_list_uses_space_and_enter_uses_the_same_playback_action(monkeypatch):
    monkeypatch.setattr(wx, 'GetKeyState', lambda key: False)
    panel = Panel()
    panel._can_play_selected = lambda: True
    panel._play_selected = Mock()
    event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_SPACE, Skip=Mock())
    panel._list_key("messages", event)
    panel._play_selected.assert_called_once_with()
    event.Skip.assert_not_called()

    voice = object()
    panel._message_at = Mock(return_value=voice)
    panel._can_play_message = lambda message: message is voice
    panel._play_message = Mock()
    panel._on_activate_message(SimpleNamespace(GetIndex=lambda: 3))
    panel._message_at.assert_called_once_with(3)
    panel._play_message.assert_called_once_with(voice)


def test_navigation_help_and_routing_use_the_main_shortcut_catalog():
    panel = Panel()
    panel._focus_chats = Mock()
    panel._jump_chat_history = Mock()
    panel._open_telegram_call_history = Mock()
    for digit, name in (("1", "chats"), ("2", "latest"), ("3", "unread"), ("6", "calls")):
        action = next(action for action in panel._actions("messages") if action.name == name)
        assert panel._find_action_for_key("messages", (1, ord(digit))) == name
        assert panel._action_label_with_shortcut(action) in panel.telegram_help_lines("messages")
        assert panel.run_navigation_shortcut(f"main.ID_ALT_{digit}")
        handler = getattr(panel, action.handler)
        handler.assert_called_once_with(*action.args)
        handler.reset_mock()


def test_telegram_filter_digits_share_actions_with_help_and_stay_on_chat_list():
    panel = Panel()
    panel._set_chat_filter = Mock()
    bindings = {binding.id: binding for binding in SHORTCUTS}
    help_lines = panel.telegram_help_lines("chats")
    for digit, (name, _, _) in enumerate(TELEGRAM_CHAT_FILTERS, 1):
        chord = wx.ACCEL_ALT | wx.ACCEL_SHIFT, ord(str(digit))
        action_name = f"filter_{name}"
        assert panel._find_action_for_key("chats", chord, in_chat_list=True) == action_name
        assert panel._find_action_for_key("chats", chord) is None
        assert panel._find_action_for_key("messages", chord, in_message_list=True) is None
        action = next(action for action in panel._actions("chats") if action.name == action_name)
        assert panel._action_label_with_shortcut(action) in help_lines
        assert not conflicts(bindings[action.keys[0]], chord, {}, SHORTCUTS, panel.i18n.t)
        panel._run_action("chats", action_name)
        panel._set_chat_filter.assert_called_once_with(name)
        panel._set_chat_filter.reset_mock()


def test_new_chat_and_quick_slots_use_existing_key_catalog_and_help():
    panel = Panel()
    panel._on_new_telegram_chat = Mock()
    panel._assign_telegram_quick_chat = Mock()
    panel._open_telegram_quick_chat = Mock()
    assert panel._find_action_for_key("chats", (wx.ACCEL_CTRL, ord("N")), in_chat_list=True) == "new_chat"
    panel._run_action("chats", "new_chat")
    panel._on_new_telegram_chat.assert_called_once_with()
    panel.main_window.settings["quick_chats"] = {"5": "wa", "telegram": {"1": {"chat_id": 10}}}
    for view in ("chats", "messages"):
        actions = {action.name: action for action in panel._actions(view)}
        assert actions["quick_chat_open_1"].enabled
        assert not actions["quick_chat_open_5"].enabled
        assert panel._action_label_with_shortcut(actions["quick_chat_open_1"]) in panel.telegram_help_lines(view)
        assert panel._find_action_for_key(view, (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, wx.WXK_F1)) == "quick_chat_open_1"
        assert panel._find_action_for_key(view, (wx.ACCEL_CTRL | wx.ACCEL_ALT | wx.ACCEL_SHIFT,
                                                 wx.WXK_F10)) == "quick_chat_assign_0"
    assert panel.run_navigation_shortcut("main.quick_chat_assign[0]")
    panel._assign_telegram_quick_chat.assert_called_once_with(0)
    assert panel.run_navigation_shortcut("main.quick_chat_open[1]")
    panel._open_telegram_quick_chat.assert_called_once_with(1)


def test_composer_follows_winzapp_send_and_newline_bindings():
    panel = Panel()
    panel.composer = Mock()
    panel._on_send_text = Mock()
    event = SimpleNamespace(GetKeyCode=lambda: wx.WXK_RETURN, ShiftDown=lambda: True, Skip=Mock())
    panel._composer_key(event)
    panel.composer.WriteText.assert_called_once_with("\n")
    panel._on_send_text.assert_not_called()
    event.ShiftDown = lambda: False
    panel._composer_key(event)
    panel._on_send_text.assert_called_once_with()
    event.Skip.assert_not_called()


def test_message_pin_and_like_apply_only_on_the_message_list():
    panel = Panel()
    panel._properties_for = lambda selected: {"can_be_pinned": True, "can_be_forwarded": True}
    panel._toggle_message_pin = Mock()
    panel._on_react = Mock()
    assert panel._find_action_for_key("messages", (2, ord("P")), in_message_list=True) == "message_pin"
    assert panel._find_action_for_key("messages", (2, wx.WXK_RIGHT), in_message_list=True) == "like"
    assert panel._find_action_for_key("messages", (2, ord("P")), in_composer=True) is None
    assert panel._find_action_for_key("messages", (2, wx.WXK_RIGHT), in_composer=True) is None
    panel._run_action("messages", "message_pin")
    panel._run_action("messages", "like")
    panel._toggle_message_pin.assert_called_once_with()
    panel._on_react.assert_called_once_with(None, "👍")
    actions = {action.name: action for action in panel._actions("messages")}
    assert panel._action_shortcut_names(actions["like"])
    assert panel._action_shortcut_names(actions["message_pin"])
