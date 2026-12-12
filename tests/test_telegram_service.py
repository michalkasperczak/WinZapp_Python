from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from telegram.models import ChatKey
from telegram.panel_events import queue_panel_events
from telegram.service import TelegramEvent, TelegramService, TelegramError
from ui.telegram_panel import TelegramPanel


class FakeTransport:
    def __init__(self):
        self.sent = []

    def send(self, payload):
        self.sent.append(payload)

    def receive(self, timeout):
        return None


def make_service():
    transport = FakeTransport()
    events = []
    service = TelegramService(transport, "account", {"@type": "setTdlibParameters"}, events.append)
    return service, transport, events


def test_responses_match_request_and_do_not_leak_error():
    service, transport, _ = make_service()
    future = service.request({"@type": "getChat", "chat_id": 9})
    extra = transport.sent[-1]["@extra"]
    service.process({"@type": "error", "@extra": extra, "message": "secret name"})
    with pytest.raises(TelegramError) as err:
        future.result()
    assert "secret name" not in str(err.value)


def test_directory_event_burst_queues_one_refresh_and_preserves_other_events():
    pending, delivered = [], []
    receive = queue_panel_events(lambda *call: pending.append(call), delivered.append)
    chats = TelegramEvent("chats", None)
    authorization = TelegramEvent("authorization", "authorizationStateReady")
    receive(authorization)
    for _ in range(500):
        receive(chats)
    assert len(pending) == 2
    for callback, event in pending:
        callback(event)
    assert delivered == [authorization, chats]
    receive(chats)
    assert len(pending) == 3


def test_shared_connection_does_not_render_the_hidden_native_telegram_list():
    panel = SimpleNamespace(IsShownOnScreen=lambda: False, _set_status=Mock(), _show_pane=Mock(),
                            _connection_lost=False, _refresh_chats=Mock(), _service=SimpleNamespace(load_chats=Mock()),
                            _voice_keeps_chat=lambda: False, main_window=SimpleNamespace(navigation_panel=Mock()))
    TelegramPanel._authorization_state(panel, "authorizationStateReady")
    panel._refresh_chats.assert_not_called()
    panel._service.load_chats.assert_called_once_with(archived=True)
    panel.IsShownOnScreen = lambda: True
    TelegramPanel._authorization_state(panel, "authorizationStateReady")
    panel._refresh_chats.assert_called_once_with()
    panel.main_window.navigation_panel.rebuild_items.assert_called_once_with()


def test_authentication_and_chat_updates():
    service, transport, events = make_service()
    service.process({"@type": "updateAuthorizationState", "authorization_state": {
        "@type": "authorizationStateWaitTdlibParameters"}})
    assert transport.sent[-1]["@type"] == "setTdlibParameters"
    service.process({"@type": "updateAuthorizationState", "authorization_state": {
        "@type": "authorizationStateWaitPhoneNumber"}})
    assert events[-1] == TelegramEvent("authorization", "authorizationStateWaitPhoneNumber")
    service.process({"@type": "updateUser", "user": {
        "id": 90, "type": {"@type": "userTypeRegular"}}})
    service.process({"@type": "updateNewChat", "chat": {
        "id": 9, "title": "Anna", "positions": [{"list": {"@type": "chatListMain"},
                                                 "order": "9007199254740993"}],
        "type": {"@type": "chatTypePrivate", "user_id": 90},
        "permissions": {"can_send_basic_messages": True},
    }})
    assert [c.title for c in service.chats()] == ["Anna"]
    service.process({"@type": "updateChatTitle", "chat_id": 9, "title": "Ania"})
    assert [c.title for c in service.chats()] == ["Ania"]
    service.process({"@type": "updateChatPosition", "chat_id": 9,
                     "position": {"list": {"@type": "chatListMain"}, "order": "18", "is_pinned": True}})
    assert service.combined_chat_entries() == [(9, "Ania", 0, 0, 18, False)]
    service.process({"@type": "updateChatPosition", "chat_id": 9,
                     "position": {"list": {"@type": "chatListMain"}, "order": "0"}})
    assert service.chats() == []
    assert service.combined_chat_entries() == []


def test_account_isolation():
    service, transport, _ = make_service()
    with pytest.raises(ValueError):
        service.send_text(ChatKey("telegram", "other", 9), "Hello")
    assert transport.sent == []


def test_channel_of_unknown_membership_and_secret_chat_are_not_exposed():
    service, _, _ = make_service()
    for chat_id, kind in ((1, "chatTypeSupergroup"), (2, "chatTypeSecret")):
        service.process({"@type": "updateNewChat", "chat": {
            "id": chat_id, "title": "Unsupported",
            "type": {"@type": kind, "is_channel": chat_id == 1},
            "positions": [{"list": {"@type": "chatListMain"}, "order": 4}],
            "permissions": {"can_send_basic_messages": True},
        }})
    assert service.chats() == []


def test_private_bots_are_visible_and_load_sponsored_messages_in_their_own_account(monkeypatch):
    service, transport, _ = make_service()
    service.process({"@type": "updateUser", "user": {
        "id": 91, "type": {"@type": "userTypeBot", "has_topics": True}}})
    service.process({"@type": "updateNewChat", "chat": {
        "id": 11, "title": "Bot", "type": {"@type": "chatTypePrivate", "user_id": 91},
        "positions": [{"list": {"@type": "chatListMain"}, "order": 4}],
        "permissions": {"can_send_basic_messages": True},
    }})
    initial, = service.chats()
    assert initial.is_bot and initial.is_forum and not initial.is_group
    assert not service.is_regular_user(91)
    assert transport.sent == []
    from telegram import service as service_module
    monkeypatch.setattr(service_module, "monotonic", lambda: 60)
    request = service.sponsored_messages(initial.key)
    sent, = transport.sent
    assert sent["@type"] == "getChatSponsoredMessages" and sent["chat_id"] == initial.key.chat_id
    assert service.sponsored_messages(initial.key) is request
    service.process({"@type": "sponsoredMessages", "messages": [], "@extra": sent["@extra"]})
    monkeypatch.setattr(service_module, "monotonic", lambda: 359)
    assert service.sponsored_messages(initial.key) is request
    monkeypatch.setattr(service_module, "monotonic", lambda: 360)
    assert service.sponsored_messages(initial.key) is not request
    with pytest.raises(ValueError):
        service.sponsored_messages(ChatKey("telegram", "other", 11))


def test_message_send_confirmation_and_reaction_updates():
    service, _, events = make_service()
    service.process({"@type": "updateMessageSendSucceeded", "old_message_id": -1,
                     "message": {"chat_id": 9, "id": 10}})
    service.process({"@type": "updateMessageSendFailed", "old_message_id": -2,
                     "message": {"chat_id": 9, "id": 11, "content": {"@type": "messageVoiceNote"}}})
    service.process({"@type": "updateMessageInteractionInfo", "chat_id": 9,
                     "message_id": 10, "interaction_info": {}})
    assert events == [
        TelegramEvent("sent", {"chat_id": 9, "old_message_id": -1, "new_message_id": 10, "content_type": None}),
        TelegramEvent("send_failed", {"chat_id": 9, "old_message_id": -2, "new_message_id": 11,
                                      "content_type": "messageVoiceNote", "message": {
                                          "chat_id": 9, "id": 11, "content": {"@type": "messageVoiceNote"}}}),
        TelegramEvent("message_changed", {"chat_id": 9, "message_id": 10, "interaction": True}),
    ]
