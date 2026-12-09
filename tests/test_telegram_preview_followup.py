from dataclasses import replace
from types import SimpleNamespace

import pytest

from core.keyboard_shortcuts import binding_for, conflicts
from core.shortcut_catalog import SHORTCUTS
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_auto_translation import automatic_candidates, translation_cache_key, translation_chat_setting
from telegram.panel_mentions import Mention, mention_entities, mention_query, move_mentions
from telegram.presentation import chat_preview_label, message_body, message_label


@pytest.mark.parametrize("kind,details,spoken", [
    ("messagePoll", {"poll": {"question": {"text": "Tea or coffee?"}}}, "Poll: Tea or coffee?"),
    ("messageSticker", {"sticker": {"emoji": "🙂"}}, "sticker, 🙂"),
    ("messageCustomServiceAction", {"text": "Bot service message"}, "Bot service message"),
    ("messageForumTopicIsClosedToggled", {"is_closed": True}, "telegram_topic_closed"),
])
def test_previews_and_message_rows_share_content(kind, details, spoken):
    key = ChatKey("telegram", "test", 42)
    message = message_from_td({"id": 1, "chat_id": 42, "content": {"@type": kind, **details}}, "test")
    chat = ChatPreview(key, "Test", "", 0, 0, True, "chatTypePrivate", last_preview=message)
    i18n = SimpleNamespace(t=lambda key: "Poll: {name}" if key == "poll_row_question" else key)
    panel = SimpleNamespace(i18n=i18n, _service=None, main_window=SimpleNamespace(settings={}))
    assert message_body(panel, message, chat=chat) == spoken
    assert spoken in message_label(panel, chat, message)
    assert spoken in chat_preview_label(panel, chat)


def test_native_auto_selection_is_bounded_and_excludes_other_topics_and_outgoing_messages():
    key = ChatKey("telegram", "test", -100)
    chat = ChatPreview(key, "Test", "", 0, 0, True, "chatTypeSupergroup")
    message = message_from_td({"id": 1, "chat_id": -100, "content": {
        "@type": "messageText", "text": {"text": "Bonjour"},
    }}, "test")
    messages = [replace(message, message_id=n) for n in range(1, 21)]
    messages += [replace(message, is_outgoing=True), replace(message, key=replace(key, topic_id=2))]
    assert [row.message_id for row in automatic_candidates(chat, messages)] == list(range(20, 10, -1))
    assert automatic_candidates(replace(chat, kind="chatTypeSecret"), messages) == []
    assert translation_chat_setting(chat) == "test:-100"
    assert translation_cache_key(message, "en") != translation_cache_key(message, "pl")
    assert translation_cache_key(message, "pl") != translation_cache_key(replace(message, text="Salut"), "pl")


def test_mention_search_ignores_email_and_encodes_utf16_offsets_after_a_draft_edit():
    assert not mention_query("user@example")
    assert not mention_query("https://t.me/@alice")
    assert not mention_query("@alice\n")
    assert mention_query("Hello @Zo")[1] == "Zo"
    before = "🙂 @Zofia"
    after = "X " + before
    spans = move_mentions(before, after, (Mention(2, 8, 71),))
    assert mention_entities(after, spans) == [
        {"@type": "textEntity", "offset": 5, "length": 6,
         "type": {"@type": "textEntityTypeMentionName", "user_id": 71}}
    ]
    assert move_mentions(after, after.replace("Zofia", "Zo"), spans) == ()


@pytest.mark.parametrize("id, chord", [
    ("message_list.like", (2, 316)),
    ("telegram_list.pin_message", (2, 80)),
])
def test_new_shortcuts_have_no_conflict_in_active_scope(id, chord):
    shortcut = next(rule for rule in SHORTCUTS if rule.id == id)
    assert binding_for(shortcut, {}, str) == chord
    assert not conflicts(shortcut, chord, {}, SHORTCUTS, str)
