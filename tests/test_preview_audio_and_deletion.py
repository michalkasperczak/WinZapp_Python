"""The preview's voice sequence and destructive commands use their normal panel routes."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from main_window.combined_chat_menus import run_combined_list_shortcut, telegram_menu_actions
from telegram.models import ChatKey, MessagePreview, chat_from_td
from telegram.panel_message_actions import TelegramMessageActionsMixin
from telegram.panel_playback import Playback, TelegramPlaybackMixin
from tests.test_telegram_panel_commands import Panel
from ui.combined_chats import CombinedChatsPanel


class PlaybackPanel(TelegramPlaybackMixin):
    def __init__(self, kinds, options, *, list_has_focus, focused_row=0):
        self.key = ChatKey("telegram", "test", 10)
        self._current_chat = SimpleNamespace(key=self.key)
        self._messages = [
            MessagePreview(self.key, i + 1, "", i, False, kind, True, file_id=i + 10)
            for i, kind in enumerate(kinds)
        ]
        self._message_rows = [SimpleNamespace(message=self._messages[0]), SimpleNamespace(message=None)]
        self._message_rows.extend(SimpleNamespace(message=message) for message in self._messages[1:])
        self.main_window = SimpleNamespace(settings={"user_interface": options}, sound_system=object())
        self.messages_list = Mock(HasFocus=lambda: list_has_focus, GetFocusedItem=lambda: focused_row,
                                  GetItemCount=lambda: len(self._message_rows), GetFirstSelected=lambda: focused_row)
        self._service = object()
        self._status_key = "telegram_audio_playing"
        self._playback = Playback((self.key, 1), started=True)
        self._set_status = Mock()
        self._refresh_action_buttons = Mock()
        self._play_effect = Mock()
        self._play_message = Mock()

    def IsBeingDeleted(self):
        return False

    def _voice_pending(self):
        return False


@pytest.mark.parametrize(("options", "has_focus", "focused_row", "advance", "move_focus"), [
    ({}, True, 0, True, True),
    ({"auto_play_voice_in_sequence": False}, True, 0, False, False),
    ({"auto_focus_next_audio": False}, True, 0, True, False),
    ({}, False, 0, True, False),
    ({}, True, 2, True, False),
])
def test_telegram_chains_only_when_enabled(options, has_focus, focused_row, advance, move_focus):
    panel = PlaybackPanel(["messageVoiceNote", "messageVoiceNote"], options,
                          list_has_focus=has_focus, focused_row=focused_row)
    panel._audio_finished(panel._playback, True)

    if advance:
        panel._play_message.assert_called_once_with(panel._messages[1], in_sequence=True)
        panel._play_effect.assert_called_once_with("audio_transition_next_sound")
    else:
        panel._play_message.assert_not_called()
        panel._play_effect.assert_not_called()
    if move_focus:
        panel.messages_list.Focus.assert_called_once_with(2)
        panel.messages_list.EnsureVisible.assert_called_once_with(2)
    else:
        panel.messages_list.Focus.assert_not_called()


@pytest.mark.parametrize(("kind", "situation"), [
    ("messageText", "normal"), ("messageAudio", "normal"), ("messageVoiceNote", "failed"),
    ("messageVoiceNote", "other_chat"), ("messageVoiceNote", "stale_callback"),
])
def test_telegram_playback_stops_at_a_non_voice_row_or_in_another_context(kind, situation):
    panel = PlaybackPanel(["messageVoiceNote", kind, "messageVoiceNote"], {}, list_has_focus=True)
    playback = panel._playback
    if situation == "other_chat":
        panel._current_chat.key = ChatKey("telegram", "test", 11)
    elif situation == "stale_callback":
        panel._stop_playback()
    panel._audio_finished(playback, situation != "failed")
    panel._play_message.assert_not_called()
    panel.messages_list.Focus.assert_not_called()


def delete_key():
    return SimpleNamespace(GetKeyCode=lambda: wx.WXK_DELETE, GetModifiers=lambda: 0)


@pytest.mark.parametrize("view", ["chats", "archived", "shared_chats"])
def test_telegram_delete_chat_matches_shortcut_menu_help_and_account(monkeypatch, view):
    panel = Panel()
    chat = chat_from_td({"id": 10, "type": {"@type": "chatTypePrivate"}, "title": "Sample",
                         "can_be_deleted_only_for_self": True}, "test", archived=view == "archived")
    panel._current_chat = chat
    panel._open_list = "archive" if chat.archived else "chats"
    panel._service.chat = Mock(return_value=chat)
    panel._service.chat_action = Mock()
    panel._chat_in_view = lambda _: panel._current_chat
    panel._chat_update = Mock()
    panel._selection_is = lambda view, key: panel._current_chat.key == key
    panel._can_paste_chat_text = lambda chat: False
    panel._action_label = lambda action: action.label
    panel.i18n.t = lambda key: {"shortcut_key_delete": "Delete"}.get(key, key)
    panel.auth_pane = SimpleNamespace(IsShown=lambda: False)
    panel.chats_list = Mock()
    panel.chats_pane = Mock()
    panel._active_chat_filter = lambda: "all"
    panel.main_window.i18n = panel.i18n
    panel._chat_list_label = lambda: "conversations"
    confirm = Mock(side_effect=[False, True])
    monkeypatch.setattr("telegram.panel_chat_actions.confirm_delete_chat", confirm)
    row = SimpleNamespace(key=chat.key)
    sources = SimpleNamespace(telegram=panel, telegram_chat=lambda _: panel._current_chat)
    combined = SimpleNamespace(list=Mock(HasFocus=lambda: True), window=panel.main_window,
                               selected=lambda: row, sources=sources, i18n=panel.i18n)
    panel.main_window.combined_chats_panel = combined

    command_view = "shared_chats" if view == "shared_chats" else "chats"
    chord = (0, wx.WXK_DELETE)
    assert panel._find_action_for_key(command_view, chord) is None
    if view == "shared_chats":
        actions = telegram_menu_actions(panel, chat)
        run = lambda: run_combined_list_shortcut(combined, delete_key())
    else:
        actions = panel._actions("chats")
        run = lambda: panel._run_action("chats", panel._find_action_for_key("chats", chord, in_chat_list=True))
    action = next(action for action in actions if action.name == "chat_delete")
    assert action.enabled and action.context
    assert panel._action_label_with_shortcut(action) == "delete_chat (Delete)"

    run()
    panel._service.chat_action.assert_not_called()
    run()
    panel._service.chat_action.assert_called_once_with(
        chat.key, "deleteChatHistory", remove_from_chat_list=True, revoke=False)
    assert confirm.call_args.args[0] is (combined if view == "shared_chats" else panel)

    panel._current_chat = replace(chat, can_delete_for_self=False)
    assert panel._find_action_for_key(command_view, chord, in_chat_list=True) is None


def test_whatsapp_combined_delete_acts_on_the_selected_chat_and_appears_in_help(monkeypatch):
    chat = {"remoteJid": "test@s.whatsapp.net"}
    row = SimpleNamespace(key=ChatKey("whatsapp", "test", chat["remoteJid"]))
    whatsapp = Mock()
    whatsapp._chat_pin_action.return_value = ("pin_chat", Mock())
    sources = SimpleNamespace(whatsapp=whatsapp, editable_whatsapp_chat=Mock(return_value=chat),
                              can_paste_text=lambda _: False)
    i18n = SimpleNamespace(t=lambda key: {"shortcut_key_delete": "Delete"}.get(key, key))
    window = SimpleNamespace(i18n=i18n, settings={}, is_chat_muted=lambda jid: False,
                             is_chat_locked=lambda jid: False)
    combined = SimpleNamespace(window=window, list=Mock(HasFocus=lambda: True),
                               sources=sources, selected=lambda: row, i18n=i18n)
    combined.chat_action_help_lines = lambda: CombinedChatsPanel.chat_action_help_lines(combined)
    help_box = Mock()
    monkeypatch.setattr(wx, "MessageBox", help_box)

    CombinedChatsPanel.show_help(combined)
    assert "delete_chat (Delete)" in help_box.call_args.args[0]
    assert "mute_chat (Alt+Shift+S)" in help_box.call_args.args[0]
    assert run_combined_list_shortcut(combined, delete_key())
    whatsapp._on_menu_delete_chat.assert_called_once_with(chat["remoteJid"], parent=combined)
    sources.editable_whatsapp_chat.return_value = None
    assert not run_combined_list_shortcut(combined, delete_key())


@pytest.mark.parametrize(("index", "modal_result", "expected"), [
    (0, wx.ID_OK, False), (1, wx.ID_OK, True), (0, wx.ID_CANCEL, None),
])
def test_telegram_deletes_only_after_confirming_the_scope(monkeypatch, index, modal_result, expected):
    message = SimpleNamespace(key=ChatKey("telegram", "test", 10), message_id=17, is_outgoing=True,
                              send_state="")
    properties = {"can_be_deleted_only_for_self": True, "can_be_deleted_for_all_users": True}
    panel = SimpleNamespace(_selected_message=lambda: message, _properties_for=lambda _: properties,
                            _current_chat=SimpleNamespace(kind="chatTypePrivate"), i18n=SimpleNamespace(t=str),
                            _service=Mock(), _after_operation=Mock(),
                            _with_message_right=lambda message, permission, action: action(properties))
    chooser = Mock()
    chooser.__enter__ = Mock(return_value=chooser)
    chooser.__exit__ = Mock(return_value=False)
    chooser.ShowModal.return_value = modal_result
    chooser.GetSelection.return_value = index
    dialog = Mock(return_value=chooser)
    monkeypatch.setattr(wx, "SingleChoiceDialog", dialog)
    extra_prompt = Mock()
    monkeypatch.setattr(wx, "MessageBox", extra_prompt)

    TelegramMessageActionsMixin._delete_selected_message(panel)

    assert dialog.call_args.args[3] == ["delete_for_me", "delete_for_everyone"]
    extra_prompt.assert_not_called()
    if expected is None:
        panel._service.chat_action.assert_not_called()
    else:
        panel._service.chat_action.assert_called_once_with(
            message.key, "deleteMessages", message_ids=[17], revoke=expected)
