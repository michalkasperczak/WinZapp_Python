from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_presence import TelegramPresenceMixin
from telegram.presentation import chat_label, receipt_label
from telegram.requests import chat_request


KEY = ChatKey("telegram", "local", 23, 8)
CHAT = ChatPreview(KEY, "Group", "", 0, 0, True, "chatTypeSupergroup", last_read_outbox_id=13)


def test_telegram_statuses_use_the_states_actually_reported_by_tdlib():
    t = SimpleNamespace(t=str)
    message = message_from_td({"chat_id": 23, "id": 12, "is_outgoing": True, "content": {
        "@type": "messageVoiceNote", "is_listened": True, "voice_note": {}}}, KEY.account_id, fallback_topic=KEY.topic_id)
    assert message.played
    assert receipt_label(t, CHAT, message) == "status_played"
    assert receipt_label(t, CHAT, replace(message, played=False)) == "status_read"
    assert receipt_label(t, CHAT, replace(message, message_id=15, played=False)) == "status_sent"
    assert receipt_label(t, replace(CHAT, is_self=True), message) == ""
    assert receipt_label(t, CHAT, replace(message, send_state="messageSendingStatePending")) == "status_pending"
    panel = SimpleNamespace(i18n=t, _service=None, main_window=SimpleNamespace(settings={}, i18n=t))
    row = replace(CHAT, last_preview=message)
    assert "status_played" in chat_label(panel, row)
    panel.main_window.settings["user_interface"] = {"show_delivery_status_in_chat_list": False}
    assert "status_played" not in chat_label(panel, row)


class Panel(TelegramPresenceMixin):
    def __init__(self):
        self._init_presence()
        self._current_chat = CHAT
        self.account_id = KEY.account_id
        self._service = SimpleNamespace(own_user_id=99, chat=lambda key: CHAT,
                                        member_identity=lambda sender: SimpleNamespace(title="Alicja"), chat_action=Mock())
        labels = {"typing_text": "{name} pisze...", "recording_text": "{name} nagrywa..."}
        self.i18n = SimpleNamespace(t=lambda key: labels.get(key, key))
        self.main_window = SimpleNamespace(settings={}, output=Mock(), IsActive=lambda: True)
        self.messages_pane = SimpleNamespace(IsShownOnScreen=lambda: True)
        self._schedule_chat_refresh = Mock()
        self._refresh_messages = Mock()


def test_speech_honors_typing_and_recording_settings_and_topic_identity(monkeypatch):
    from telegram import panel_presence

    monkeypatch.setattr(panel_presence.wx, "CallLater", Mock())
    panel = Panel()
    fields = {"chat_id": KEY.chat_id, "topic_id": {"@type": "messageTopicForum", "forum_topic_id": KEY.topic_id},
              "sender_id": {"@type": "messageSenderUser", "user_id": 42}, "action": {"@type": "chatActionTyping"}}
    panel.main_window.settings = {"speech_content": {"announce_recording": False, "announce_group_multiple_activity": False},
                                  "user_interface": {"show_typing_row": True}}
    panel._handle_chat_action(fields)
    panel._handle_chat_action(fields)
    panel.main_window.output.assert_called_once_with("Alicja pisze...")
    panel._refresh_messages.assert_called_once()
    panel._handle_chat_action({**fields, "action": {"@type": "chatActionRecordingVoiceNote"}})
    assert panel._activity_text(CHAT) == "Alicja nagrywa..."
    assert panel.main_window.output.call_count == 1
    assert not panel._activity_text(replace(CHAT, key=replace(KEY, topic_id=9)))
    panel._handle_chat_action({**fields, "action": {"@type": "chatActionCancel"}})
    assert not panel._activity_text(CHAT)


def test_outgoing_activity_is_throttled_and_stopped_for_the_correct_topic(monkeypatch):
    from telegram import panel_presence

    monkeypatch.setattr(panel_presence.wx, "CallLater", Mock())
    monkeypatch.setattr(panel_presence, "monotonic", lambda: 10)
    panel = Panel()
    panel._send_activity("chatActionTyping")
    panel._send_activity("chatActionTyping")
    panel._stop_sending_activity()
    calls = panel._service.chat_action.call_args_list
    assert [call.args for call in calls] == [(KEY, "sendChatAction"), (KEY, "sendChatAction")]
    assert [call.kwargs["action"]["@type"] for call in calls] == ["chatActionTyping", "chatActionCancel"]
    assert chat_request(KEY, "sendChatAction")["topic_id"]["forum_topic_id"] == KEY.topic_id
