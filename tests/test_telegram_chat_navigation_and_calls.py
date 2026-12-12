from dataclasses import replace
from functools import partial
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from main_window.quick_chats import QuickChatsMixin
from telegram import panel_groups, panel_message_view
from telegram.call_history import CallRecord, call_record
from telegram.models import ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_quick_chats import TelegramQuickChatsMixin
from telegram.presentation import message_label
from telegram.profiles import Profile


def chat(chat_id, title, *, kind="chatTypePrivate", topic=None):
    return ChatPreview(ChatKey("telegram", "local", chat_id, topic), title, "", 0, 0, True, kind)


def test_jump_from_chat_list_ignores_previously_open_saved_messages(monkeypatch):
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    saved = chat(10, "Saved messages")
    highlighted = chat(20, "Current selection")
    latest, unread = Mock(), Mock()
    panel = SimpleNamespace(_current_chat=saved, _selected_chat=Mock(return_value=highlighted),
                            _command_view=Mock(return_value="chats"), _open_chat_preview=Mock(),
                            _focus_latest_message=latest, _focus_unread_messages=unread,
                            main_window=SimpleNamespace(output=Mock()), i18n=SimpleNamespace(t=str))
    TelegramChatsMixin._jump_chat_history(panel, "_focus_latest_message")
    panel._open_chat_preview.assert_called_once_with(highlighted, after_open=latest)
    latest.assert_not_called()
    panel._open_chat_preview.reset_mock()
    TelegramChatsMixin._jump_chat_history(panel, "_focus_unread_messages")
    panel._open_chat_preview.assert_called_once_with(highlighted, after_open=unread)

    panel._selected_chat.return_value = None
    panel._open_chat_preview.reset_mock()
    TelegramChatsMixin._jump_chat_history(panel, "_focus_latest_message")
    panel._open_chat_preview.assert_not_called()
    latest.assert_not_called()
    panel.main_window.output.assert_called_once_with("no_chat_open", interrupt=True)

    panel._command_view.return_value = "messages"
    TelegramChatsMixin._jump_chat_history(panel, "_focus_latest_message")
    latest.assert_called_once_with()


def test_history_jump_uses_latest_topic_when_its_forum_row_is_selected(monkeypatch):
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    forum = replace(chat(-100, "Forum", kind="chatTypeSupergroup"), is_forum=True)
    topic = replace(forum, key=ChatKey("telegram", "local", -100, 8), topic_name="Topic")
    panel = SimpleNamespace(_current_chat=topic, _selected_chat=lambda: forum,
                            _command_view=lambda focus: "chats", _open_chat_preview=Mock(),
                            _focus_latest_message=Mock(), _jump_to_forum_topic=Mock())
    TelegramChatsMixin._jump_chat_history(panel, "_focus_latest_message")
    panel._jump_to_forum_topic.assert_called_once_with(forum, panel._focus_latest_message)
    panel._open_chat_preview.assert_not_called()


def test_quick_chat_uses_selected_telegram_row_and_leaves_existing_whatsapp_slot(monkeypatch):
    selected = replace(chat(-100, "Forum", topic=8), topic_name="Topic")
    window = SimpleNamespace(settings={"quick_chats": {"1": "person@s.whatsapp.net"}},
                             save_settings=Mock(), output=Mock())
    panel = SimpleNamespace(main_window=window, _service=SimpleNamespace(account_id="local", chat=Mock()),
                            _selected_chat=lambda: selected, _current_chat=chat(20, "Other"),
                            auth_pane=SimpleNamespace(IsShown=lambda: False), chats_list=object(),
                            i18n=SimpleNamespace(t=lambda key: "{digit}: {name}"), _open_chat_preview=Mock())
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: panel.chats_list)
    TelegramQuickChatsMixin._assign_telegram_quick_chat(panel, 1)
    assert window.settings["quick_chats"] == {
        "1": "person@s.whatsapp.net", "telegram": {"1": {"chat_id": -100, "topic_id": 8}},
    }
    window.save_settings.assert_called_once_with()
    window.output.assert_called_once_with("1: Forum, Topic", interrupt=True)
    panel._service.chat.return_value = selected
    panel._open_chat_by_key = partial(TelegramQuickChatsMixin._open_chat_by_key, panel)
    TelegramQuickChatsMixin._open_telegram_quick_chat(panel, 1)
    panel._service.chat.assert_called_once_with(selected.key)
    panel._open_chat_preview.assert_called_once_with(selected)


def test_frame_quick_chat_routing_uses_only_visible_session():
    visible = SimpleNamespace(IsShownOnScreen=Mock(return_value=True), run_navigation_shortcut=Mock(return_value=True))
    window = SimpleNamespace(telegram_panel=visible, settings={"quick_chats": {"1": "wa-jid"}},
                             _quick_chat_under_focus=Mock(return_value=None), get_chat=Mock(return_value=None),
                             output=Mock(), i18n=SimpleNamespace(t=str))
    QuickChatsMixin._open_quick_chat(window, 1)
    QuickChatsMixin._assign_quick_chat(window, 1)
    assert [item.args[0] for item in visible.run_navigation_shortcut.call_args_list] == [
        "main.quick_chat_open[1]", "main.quick_chat_assign[1]",
    ]
    window.get_chat.assert_not_called()
    window._quick_chat_under_focus.assert_not_called()
    visible.run_navigation_shortcut.reset_mock()
    visible.IsShownOnScreen.return_value = False
    window._open_whatsapp_quick_chat = lambda digit: QuickChatsMixin._open_whatsapp_quick_chat(window, digit)
    QuickChatsMixin._open_quick_chat(window, 1)
    QuickChatsMixin._assign_quick_chat(window, 1)
    window.get_chat.assert_called_once_with("wa-jid")
    window._quick_chat_under_focus.assert_called_once_with()
    visible.run_navigation_shortcut.assert_not_called()


def test_new_chat_uses_saved_contacts_and_creates_only_selected_private_chat(monkeypatch):
    opened = chat(20, "Anna")
    request = Mock(side_effect=({"user_ids": [10, 20]}, {"id": 20}))
    service = SimpleNamespace(own_user_id=10, request=request, remember_chat=Mock(return_value=opened),
                              contact_identities=lambda users: [Profile("Myself", 10), Profile("Anna", 20)])
    picker = Mock(return_value=[20])
    monkeypatch.setattr(panel_groups, "choose", picker)
    panel = SimpleNamespace(_service=service, _can_open_group_dialog=lambda: True, _voice_pending=lambda: False,
                            _after_operation=lambda result, success, *, valid, fallback=None: (
                                success(result) if valid() else None),
                            _on_create_group=Mock(), _on_join_group=Mock(), _on_search_public_groups=Mock(),
                            i18n=SimpleNamespace(t=str), _open_chat_preview=Mock())
    panel_groups.TelegramGroupsMixin._on_new_telegram_chat(panel)
    assert [item.args[0] for item in request.call_args_list] == [
        {"@type": "getContacts"}, {"@type": "createPrivateChat", "user_id": 20, "force": False},
    ]
    choices = picker.call_args.args[3]
    assert [(choice.value, choice.label) for choice in choices] == [(20, "Anna"), (None, "telegram_search_public")]
    panel._open_chat_preview.assert_called_once_with(opened)


def test_call_kind_and_direction_keep_missed_declined_and_group_semantics():
    missed = {"@type": "messageCall", "discard_reason": {"@type": "callDiscardReasonMissed"}}
    assert call_record(missed, False) == CallRecord(False, False, 0, "missed")
    assert call_record(missed, True) == CallRecord(False, False, 0, "unanswered")
    declined = {**missed, "is_video": True, "discard_reason": {"@type": "callDiscardReasonDeclined"}}
    assert call_record(declined, True) == CallRecord(True, False, 0, "declined_by_peer")
    group = {"@type": "messageGroupCall", "duration": 12}
    assert call_record(group, True) == CallRecord(False, True, 12, "made")


def test_video_note_transcript_uses_capability_and_inline_only_after_choosing_it():
    active = chat(20, "Anna")
    item = {"id": 77, "chat_id": 20, "date": 0, "content": {"@type": "messageVideoNote", "video_note": {
        "video": {"id": 21}, "speech_recognition_result": {"@type": "speechRecognitionResultText", "text": "Hello"}}}}
    message = message_from_td(item, "local")
    eligible = panel_message_view.telegram_transcription_available
    assert message.transcript == "Hello" and eligible(message, {})
    assert not eligible(replace(message, transcript=""), {})
    assert eligible(replace(message, transcript=""), {"can_recognize_speech": True})
    i18n = SimpleNamespace(t=lambda key: "Transcription: {text}" if key == "transcription_inline_spoken" else key)
    panel = SimpleNamespace(_current_chat=active, _service=None, _inline_transcripts=set(),
                            i18n=i18n, main_window=SimpleNamespace(settings={}, i18n=i18n),
                            _refresh_messages=Mock(), _set_status=Mock())
    assert "Hello" not in message_label(panel, active, message)
    panel_message_view.TelegramMessageViewMixin._present_telegram_transcript(panel, message, True)
    assert "Transcription: Hello" in message_label(panel, active, message)
    panel._refresh_messages.assert_called_once_with()
