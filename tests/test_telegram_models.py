from telegram.models import ChatKey, chat_from_td, emoji_choices, message_from_td, sort_chats


def test_provider_key_keeps_equal_names_separate():
    telegram = chat_from_td({
        "id": 123, "title": "Anna", "permissions": {"can_send_basic_messages": True},
        "type": {"@type": "chatTypePrivate"}, "positions": [],
    }, "tg-account")
    assert telegram.key == ChatKey("telegram", "tg-account", 123)
    assert telegram.accessible_label(unnamed_label="Unnamed", unread_label="{count} unread") == "Anna"
    assert telegram.accessible_label(service_label="Telegram", unnamed_label="Unnamed",
                                     unread_label="{count} unread") == "Anna, Telegram"
    assert ChatKey("whatsapp", "wa-account", "123@c.us") != telegram.key
    assert len(sort_chats([telegram, telegram])) == 2


def test_reaction_choices_skip_premium_and_keep_deduplicated_user_labels():
    def available(emoji, premium=False):
        return {"type": {"@type": "reactionTypeEmoji", "emoji": emoji}, "needs_premium": premium}

    assert emoji_choices({"top_reactions": [available("👍"), available("❤️", True)],
                          "recent_reactions": [available("👍"), available("😄")]}) == ["👍", "😄"]
    assert not emoji_choices({"top_reactions": [available("👍")], "unavailability_reason": {"@type": "reason"}})


def test_td_chat_not_sent_without_permission_or_secret_chat():
    raw = {"id": 123, "title": "Secret", "permissions": {"can_send_basic_messages": True},
           "type": {"@type": "chatTypeSecret"}}
    assert not chat_from_td(raw, "a").can_send


def test_invalid_telegram_jid_is_rejected():
    try:
        ChatKey("telegram", "a", "123@c.us")
    except ValueError:
        pass
    else:
        raise AssertionError("Telegram must not accept a WhatsApp JID")


def test_document_message_exposes_safe_user_name_and_file_id():
    message = message_from_td({"chat_id": 9, "id": 80, "content": {
        "@type": "messageDocument", "document": {
            "file_name": "report.pdf", "document": {"id": 7},
        },
    }}, "a")
    assert message.media_name == "report.pdf"
    assert message.file_id == 7
    assert message.text == ""


def test_message_reactions_keep_user_facing_emoji_and_counts():
    message = message_from_td({
        "chat_id": 9, "id": 80, "content": {"@type": "messageText",
                                          "text": {"text": "Hello"}},
        "interaction_info": {"reactions": {"reactions": [
            {"type": {"@type": "reactionTypeEmoji", "emoji": "👍"},
             "total_count": 2},
            {"type": {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": "123"},
             "total_count": 1},
        ]}},
    }, "a")
    assert message.reactions == (("👍", 2),)
