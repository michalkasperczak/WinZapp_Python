from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from main_window.shortcuts import ShortcutsMixin
from telegram.list_rows import sync_rows
from telegram.models import ChatKey, ChatPreview, MessagePreview
from telegram.panel_chats import TelegramChatsMixin
from telegram.presentation import Row, chat_preview_label, message_label, timeline_rows
from ui.telegram_panel import TelegramPanel, _AccessibleRows
from ui.dialogs.shortcuts_tab import shortcuts_help_text


def window_and_panel():
    translated = {"ui_self_reference_eu": "Ja", "status_sent": "Wysłana",
                  "status_read": "Przeczytana", "reactions_label": "Reakcje",
                  "total_label": "łącznie", "unread_sep_singular": "Nieprzeczytana wiadomość",
                  "message_type_voice_message": "Wiadomość głosowa", "duration": "czas trwania",
                  "seconds": "sekund"}
    i18n = SimpleNamespace(t=lambda key: translated.get(key, key))
    window = SimpleNamespace(i18n=i18n, settings={}, output=Mock())
    key = ChatKey("telegram", "trial", 5)
    chat = ChatPreview(key, "Ola", "", 0, 0, True, "chatTypePrivate", last_read_outbox_id=11)
    panel = SimpleNamespace(i18n=i18n, main_window=window, _service=None, _current_chat=chat)
    return window, panel, chat


def test_unchanged_native_rows_do_not_repaint_or_move_focus():
    rows = [Row("same", "tekst")]
    control = Mock()
    control.GetFocusedItem.return_value = control.GetFirstSelected.return_value = 0
    control.GetItemCount.return_value = 1
    assert sync_rows(control, rows, list(rows)) == 0
    control.Freeze.assert_not_called()
    control.Focus.assert_not_called()
    control.Select.assert_not_called()


def test_insert_before_the_current_message_preserves_row_identity():
    before = [Row("first", "pierwsza"), Row("last", "wybrana")]
    after = [before[0], Row("new", "nowa"), before[1]]
    control = Mock()
    control.GetFocusedItem.return_value = control.GetFirstSelected.return_value = 1
    control.GetItemCount.return_value = 3
    assert sync_rows(control, before, after) == 2
    control.InsertItem.assert_called_once_with(1, "nowa")
    control.SetItemText.assert_not_called()
    control.DeleteItem.assert_not_called()
    control.Focus.assert_called_once_with(2)


def test_native_control_exposes_full_user_text_and_the_same_sender_as_whatsapp():
    _, panel, chat = window_and_panel()
    message = MessagePreview(chat.key, 90, "A" * 700, 0, False, "messageText", True)
    label = message_label(panel, chat, message)
    accessible = _AccessibleRows("Wiadomości", lambda: [message], lambda _: label)
    assert accessible.GetName(0) == (wx.ACC_OK, "Wiadomości")
    assert accessible.GetName(1) == (wx.ACC_OK, "Ola: " + "A" * 700)
    assert accessible.GetName(2)[0] == wx.ACC_NOT_IMPLEMENTED


def test_message_rows_use_existing_voice_reactions_and_delivery_labels():
    window, panel, chat = window_and_panel()
    message = MessagePreview(chat.key, 11, "", 0, True, "messageVoiceNote", True,
                             file_id=2, reactions=(("👍", 2),), duration=5)
    label = message_label(panel, chat, message)
    assert label == "Ja: Wiadomość głosowa 5 sekund, Przeczytana. Reakcje 👍, 2 łącznie."
    assert chat_preview_label(panel, replace(chat, last_preview=message)) == "Ja: Wiadomość głosowa 5 sekund Przeczytana"
    window.settings["user_interface"] = {"hide_own_sender_in_message_list": True}
    assert message_label(panel, chat, message).startswith("Wiadomość głosowa")


def test_unread_separator_cannot_be_mistaken_for_a_real_message():
    _, panel, chat = window_and_panel()
    previous = MessagePreview(chat.key, 9, "wcześniejsza", 0, False, "messageText", True)
    unread = MessagePreview(chat.key, 11, "nowa", 0, False, "messageText", True)
    rows, separator = timeline_rows(panel, chat, [previous, unread], 9, 1)
    assert separator == 1
    assert rows[1].label == "Nieprzeczytana wiadomość"
    assert rows[1].message is None
    assert rows[-1].message is unread


def test_global_navigation_routes_to_visible_telegram_and_leaves_whatsapp_fallback():
    telegram = Mock()
    telegram.IsShownOnScreen.return_value = True
    signed_in = SimpleNamespace(telegram_panel=telegram, conversations_panel=SimpleNamespace(conversation={}),
                                 _ensure_conversations_panel_visible=Mock(), _show_whatsapp_chats=Mock())
    ShortcutsMixin.on_alt_1(signed_in, None)
    ShortcutsMixin._on_global_alt2(signed_in, None)
    ShortcutsMixin._on_global_alt3(signed_in, None)
    assert [call.args for call in telegram.run_navigation_shortcut.call_args_list] == [
        ("main.ID_ALT_1",), ("main.ID_ALT_2",), ("main.ID_ALT_3",),
    ]
    signed_in._ensure_conversations_panel_visible.assert_not_called()
    telegram.IsShownOnScreen.return_value = False
    ShortcutsMixin.on_alt_1(signed_in, None)
    signed_in._show_whatsapp_chats.assert_called_once_with()


def test_all_other_numbered_shortcuts_stay_in_the_active_telegram_account():
    telegram = Mock()
    telegram.IsShownOnScreen.return_value = True
    telegram.run_navigation_shortcut.return_value = True
    window = SimpleNamespace(telegram_panel=telegram, conversations_panel=Mock(), lock_chat_vault=Mock(),
                             show_locked_chats_panel=Mock())
    handlers = (ShortcutsMixin.on_alt_5, ShortcutsMixin.on_alt_6, ShortcutsMixin.on_alt_7,
                ShortcutsMixin._on_global_communities, ShortcutsMixin._on_global_channels,
                ShortcutsMixin._on_global_starred)
    for handler in handlers:
        handler(window, None)
    assert [call.args[0] for call in telegram.run_navigation_shortcut.call_args_list] == [
        "main.ID_ALT_5", "main.ID_ALT_6", "main.ID_ALT_7", "main.ID_COMMUNITIES", "main.ID_CHANNELS", "main.ID_STARRED",
    ]
    window.lock_chat_vault.assert_not_called()
    window.show_locked_chats_panel.assert_not_called()
    window.conversations_panel.Hide.assert_not_called()


def test_full_help_uses_only_the_active_provider_for_shared_numbered_keys():
    window, _, _ = window_and_panel()
    window.i18n.t = lambda key: (
        "Alt+{letter}: Main navigation" if key == "shortcut_alt_nav_label" else key)
    panel = Mock()
    panel.IsShownOnScreen.return_value = True
    panel.overridden_navigation_shortcuts.return_value = {"main.ID_ALT_6", "main.ID_STARRED"}
    panel.telegram_help_lines.return_value = ["Zapisane wiadomości (Alt+0)"]
    window.telegram_panel = panel
    active = shortcuts_help_text(window, window.i18n)
    assert "Zapisane wiadomości (Alt+0)" in active
    assert "shortcut_alt6_label" not in active and "shortcut_alt0_starred_label" not in active
    assert "shortcut_calls_ctrl_shift_r_label" not in active
    panel.IsShownOnScreen.return_value = False
    inactive = shortcuts_help_text(window, window.i18n)
    assert "shortcut_alt6_label" in inactive and "shortcut_alt0_starred_label" in inactive
    assert "shortcut_calls_ctrl_shift_r_label" in inactive
    assert "Zapisane wiadomości (Alt+0)" not in inactive


def test_open_detail_keeps_the_chats_control_visible():
    pane = SimpleNamespace(Show=Mock(), Layout=Mock())
    chats, messages = [SimpleNamespace(Show=Mock()) for _ in range(2)]
    calls = SimpleNamespace(Show=Mock())
    panel = SimpleNamespace(auth_pane=pane, chats_pane=chats, messages_pane=messages, calls_pane=calls, Layout=Mock())
    TelegramPanel._show_pane(panel, "messages", focus=False)
    pane.Show.assert_called_once_with(False)
    chats.Show.assert_called_once_with(True)
    messages.Show.assert_called_once_with(True)
    calls.Show.assert_called_once_with(False)


def test_alt_three_focuses_and_reads_the_separator_without_opening_a_message():
    window, panel, _ = window_and_panel()
    panel._require_open_chat = lambda: True
    panel._history_ready = True
    panel._history_loading = panel._history_dirty = False
    panel._unread_row = 1
    panel._message_rows = [Row(1, "stara"), Row(2, "Nieprzeczytana wiadomość"), Row(3, "nowa")]
    panel.messages_list = Mock()
    panel.messages_list.GetFocusedItem.return_value = panel.messages_list.GetFirstSelected.return_value = 0
    panel.messages_list.GetItemCount.return_value = 3
    TelegramChatsMixin._focus_unread_messages(panel)
    panel.messages_list.Focus.assert_called_once_with(1)
    window.output.assert_called_once_with("Nieprzeczytana wiadomość", interrupt=True)
