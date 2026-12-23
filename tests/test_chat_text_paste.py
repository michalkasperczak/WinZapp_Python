from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.keyboard_shortcuts import SECTION
from main_window.combined_chats import CombinedChatSources
from telegram.models import ChatKey, ChatPreview
from telegram.panel_chat_actions import TelegramChatActionsMixin
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import TelegramCommandsMixin
from ui import clipboard_text
from ui.conversation_panel import chat_selection
from ui.conversation_panel.chat_selection import ChatSelectionMixin
from ui.dialogs.shortcuts_tab import shortcuts_help_text


@pytest.mark.parametrize("extra_format", [None, wx.DF_FILENAME, wx.DF_BITMAP])
def test_list_clipboard_reads_multiline_unicode_and_ignores_attachment_formats(monkeypatch, extra_format):
    value = "C:\\zdjęcia\\plik.png\u2029Drugi wiersz"
    data = SimpleNamespace(GetText=lambda: value)
    clipboard = Mock(Open=lambda: True, GetData=lambda data: True,
                     IsSupported=lambda kind: kind in (wx.DF_UNICODETEXT, extra_format))
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    monkeypatch.setattr(wx, "DataFormat", lambda value: value)
    monkeypatch.setattr(wx, "TextDataObject", lambda: data)
    expected = "C:\\zdjęcia\\plik.png\r\nDrugi wiersz" if extra_format is None else ""
    assert clipboard_text.read_clipboard_text() == expected
    clipboard.Close.assert_called_once_with()


def test_whatsapp_paste_key_uses_focused_chat_and_focuses_the_draft(monkeypatch):
    class Chats(ChatSelectionMixin):
        pass

    panel = Chats()
    panel.chats_list = [{"remoteJid": "previous@s.whatsapp.net"}, {"remoteJid": "focused@s.whatsapp.net"}]
    panel.conversation = panel.chats_list[0]
    panel.conversations_list = Mock(GetFocusedItem=lambda: 1, GetFirstSelected=lambda: 0)
    panel.message_field = Mock(IsShownOnScreen=lambda: True, IsEnabled=lambda: True, IsEditable=lambda: True)
    panel.main_window = SimpleNamespace(settings={SECTION: {"chats.paste_text": [2, ord("J")]}},
                                        i18n=SimpleNamespace(t=lambda key: "Ctrl" if key == "shortcut_key_control" else key),
                                        is_chat_locked=lambda jid: False)
    panel._recording_starting = panel._is_recording = panel._recorded_audio_temp_path = False
    panel._attachment_panel = Mock(IsShown=lambda: False)
    panel.navigate_to_conversation = Mock(side_effect=lambda chat, **kw: setattr(panel, "conversation", chat))
    monkeypatch.setattr(chat_selection, "read_clipboard_text", lambda: "Nie wysyłaj")
    event = Mock(GetKeyCode=lambda: ord("J"), ControlDown=lambda: True, AltDown=lambda: False,
                 ShiftDown=lambda: False, MetaDown=lambda: False)
    panel._on_conv_list_key_down(event)
    panel.navigate_to_conversation.assert_called_once_with(panel.chats_list[1], take_focus=False)
    panel.message_field.SetFocus.assert_called_once_with()
    panel.message_field.WriteText.assert_called_once_with("Nie wysyłaj")
    assert "paste_text_in_chat: Ctrl+J" in shortcuts_help_text(panel.main_window, panel.main_window.i18n)
    panel.main_window.is_chat_locked = lambda jid: True
    panel._on_conv_list_key_down(event)
    assert panel.navigate_to_conversation.call_count == 1


def test_telegram_paste_callback_requires_an_exact_writable_destination():
    root = ChatKey("telegram", "one", 4)
    parent = ChatPreview(root, "Example bot", "", 0, 0, True, "chatTypePrivate", is_forum=True)
    topic = replace(parent, key=replace(root, topic_id=2))
    panel = SimpleNamespace(_current_chat=parent, composer=Mock())
    panel._writing_field = lambda: panel.composer
    for chat, destination in ((parent, root), (topic, replace(root, topic_id=1)),
                              (topic, replace(root, account_id="another")), (replace(topic, can_send=False), root)):
        panel._current_chat = chat
        TelegramChatsMixin._paste_open_chat_text(panel, destination, "text")
    panel.composer.WriteText.assert_not_called()
    panel._current_chat = topic
    TelegramChatsMixin._paste_open_chat_text(panel, root, "topic draft")
    panel.composer.SetFocus.assert_called_once_with()
    panel.composer.WriteText.assert_called_once_with("topic draft")


def test_telegram_chat_paste_action_uses_same_setting_for_execution_menu_and_help():
    class Panel(TelegramCommandsMixin, TelegramChatsMixin, TelegramChatActionsMixin):
        pass

    panel = Panel()
    panel.i18n = SimpleNamespace(t=str)
    panel.main_window = SimpleNamespace(settings={SECTION: {"chats.paste_text": [2, ord("J")]}}, i18n=panel.i18n)
    panel._service = SimpleNamespace(authorization_state="authorizationStateReady")
    panel._profile_for = lambda view: None
    panel._can_add_contact = lambda profile: False
    panel._voice_pending = lambda: False
    panel._chat_update_pending = set()
    panel._open_list = "chats"
    panel._navigation_actions = lambda view: ()
    selection = ChatPreview(ChatKey("telegram", "one", 4), "Example", "", 0, 0, True, "chatTypePrivate")
    panel._selected_chat = lambda: selection
    # What the AI and translation items' settings are read again for (panel_ai_media.py).
    panel._current_chat, panel._selected_message = None, lambda: None
    panel._paste_selected_chat_text = Mock()
    action = next(a for a in panel._actions("chats") if a.name == "paste_chat_text")
    assert action.enabled and action.context
    assert panel._action_label_with_shortcut(action) in panel.telegram_help_lines("chats")
    assert panel._find_action_for_key("chats", (2, ord("J")), in_chat_list=False) is None
    command = panel._find_action_for_key("chats", (2, ord("J")), in_chat_list=True)
    assert command == action.name
    panel._run_action("chats", command)
    panel._paste_selected_chat_text.assert_called_once_with()
    selection = replace(selection, can_send=False)
    assert panel._find_action_for_key("chats", (2, ord("J")), in_chat_list=True) is None
    assert panel._action_label_with_shortcut(action) not in panel.telegram_help_lines("chats")


def test_shared_list_pastes_locally_without_transferring_the_clipboard_to_other_accounts():
    key = ChatKey("whatsapp", "one", "test@s.whatsapp.net")
    row = SimpleNamespace(key=key, cached=False)
    chat = {"remoteJid": key.chat_id}
    whatsapp = SimpleNamespace(_can_paste_chat_text=lambda chat: True, _paste_chat_text=Mock(), show_chat_panel=Mock())
    window = SimpleNamespace(account_id="one", registry=object(), conversations_panel=whatsapp,
                             _wa_connected=True, is_chat_locked=lambda jid: False, get_chat=lambda jid: chat,
                             is_chat_archived=lambda jid: False)
    sources = CombinedChatSources(window)
    sources.open_from_other_account = Mock()
    combined = SimpleNamespace(opened_row=None)
    assert sources.open(row, combined, paste_text="draft")
    assert combined.opened_row == row
    whatsapp._paste_chat_text.assert_called_once_with(chat, "draft")
    remote = SimpleNamespace(key=replace(key, account_id="other"), cached=True)
    assert not sources.open(remote, combined, paste_text="draft")
    sources.open_from_other_account.assert_not_called()
