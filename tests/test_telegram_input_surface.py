from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from telegram.message_links import message_links
from telegram.models import ChatKey, ChatPreview, ExternalReply
from telegram.panel_group_search import public_chat_choices, public_group_request
from telegram.panel_search import TelegramSearchMixin, filter_chats, match_chat_prefix
from telegram.profiles import Profile
from telegram.requests import send_text


def test_chat_letters_are_left_to_the_native_list_but_message_letters_start_composing(monkeypatch):
    from telegram import panel_search

    panel = type("TestPanel", (TelegramSearchMixin,), {"_writing_field": lambda self: self.composer})()
    panel.chats_list, panel.messages_list = object(), object()
    panel.chat_search, panel.composer = Mock(), Mock()
    panel.composer.IsEnabled.return_value = True
    panel._current_chat = object()
    panel._voice_pending = lambda: False
    monkeypatch.setattr(panel_search.ComposerMixin, "_is_phantom_nvda_char", staticmethod(lambda e: False))
    monkeypatch.setattr(panel_search.ComposerMixin, "_typed_char", staticmethod(lambda e: "Ł"))
    event = object()
    assert not panel._start_typing(panel.chats_list, event, 4)
    panel.chat_search.SetFocus.assert_not_called()
    panel.chat_search.WriteText.assert_not_called()
    assert panel._start_typing(panel.messages_list, event, 0)
    panel.composer.SetFocus.assert_called_once_with()
    panel.composer.WriteText.assert_called_once_with("Ł")
    assert not panel._start_typing(panel.messages_list, event, 2)
    assert not panel._start_typing(panel.composer, event, 0)


def test_chat_search_uses_local_title_and_username_with_stock_normalization():
    a = ChatPreview(ChatKey("telegram", "test", 8), "Łukasz z Łodzi", "", 0, 0, True, "chatTypePrivate")
    b = ChatPreview(ChatKey("telegram", "test", 9), "Ola Śmiała", "", 0, 0, True, "chatTypePrivate")
    names = {a.key: Profile(username="lukasz"), b.key: Profile(username="ola")}
    assert filter_chats([a, b], "@lukasz", "off", names.get) == [a]
    assert filter_chats([a, b], "smiała", "nfd", names.get) == [b]


def test_links_include_telegram_text_url_entities_and_utf16_offsets():
    formatted = {"text": "🙂 A https://example.test/ test", "entities": [
        {"offset": 3, "length": 1, "type": {"@type": "textEntityTypeTextUrl", "url": "https://t.me/elsewhere"}},
        {"offset": 5, "length": 21, "type": {"@type": "textEntityTypeUrl"}},
    ]}
    assert message_links(formatted) == ("https://t.me/elsewhere", "https://example.test/")


def test_private_reply_preserves_group_reference_only_within_the_same_account():
    private = ChatKey("telegram", "test", 8)
    group = ChatKey("telegram", "test", -7)
    body = send_text(private, "Answer", reply_to=ExternalReply(group, 51))
    assert body["reply_to"] == {"@type": "inputMessageReplyToExternalMessage", "chat_id": -7, "message_id": 51}
    with pytest.raises(ValueError):
        send_text(private, "Answer", reply_to=ExternalReply(ChatKey("telegram", "other", -7), 51))


def test_public_group_search_uses_official_requests_and_filters_persons_channels_and_forums():
    assert public_group_request(" @example ") == {"@type": "searchPublicChat", "username": "example"}
    assert public_group_request(" Polish discussion ") == {"@type": "searchPublicChats", "query": "Polish discussion"}
    key = ChatKey("telegram", "test", -100005)
    group = ChatPreview(key, "Discussion", "", 0, 0, False, "chatTypeSupergroup")
    person = ChatPreview(ChatKey("telegram", "test", 8), "Person", "", 0, 0, True, "chatTypePrivate")
    chats = {group.key: group, person.key: person}
    service = SimpleNamespace(account_id="test", chat=chats.get, chat_identity=lambda key: Profile(username="example"))
    ids = [8, -200001, -200002, key.chat_id, key.chat_id]
    choices = public_chat_choices(service, ids, groups_only=True)
    assert [(choice.value, choice.label) for choice in choices] == [(group.key, "Discussion, @example")]
    assert [choice.value for choice in public_chat_choices(service, ids, groups_only=False)] == [person.key, group.key]


def test_name_jump_continues_the_prefix_and_cycles_repeated_letters():
    titles = ["Anna", "Emilia", "Emanuela", "Ernest"]
    assert match_chat_prefix(titles, 0, "", "E") == ("e", 1)
    assert match_chat_prefix(titles, 1, "e", "M") == ("em", 1)
    assert match_chat_prefix(titles, 1, "e", "E") == ("e", 2)
    assert match_chat_prefix(titles, 3, "e", "E") == ("e", 1)
