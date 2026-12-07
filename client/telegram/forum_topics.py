"""Provider-qualified topic previews and wire options for Telegram forums."""

from __future__ import annotations

from dataclasses import replace

from .models import ChatKey, message_from_td


_OFFSET_FIELDS = ("offset_date", "offset_message_id", "offset_forum_topic_id")
FIRST_PAGE = (0, 0, 0)


def forum_list_fields(cursor):
    return {"query": "", "limit": 100, **dict(zip(_OFFSET_FIELDS, cursor, strict=True))}


def forum_next_cursor(response):
    return tuple(response.get(f"next_{field}") or 0 for field in _OFFSET_FIELDS)


def latest_topic_key(chat):
    preview = chat.last_preview
    return preview.key if preview and preview.key.topic_id is not None else None


def topic_activity(topic):
    message = topic.last_preview
    return topic.last_activity, message.message_id if message else 0, topic.key.topic_id


def usable_topic(info, chat_id):
    candidate = info.get("forum_topic_id")
    return (info.get("chat_id") == chat_id and type(candidate) is int and 1 <= candidate < 2**31
            and bool(info.get("name")) and not info.get("is_hidden"))


def forum_topic_preview(parent, topic):
    info = topic.get("info") or {}
    if not parent.is_forum or not usable_topic(info, parent.key.chat_id):
        return None
    key = ChatKey("telegram", parent.key.account_id, parent.key.chat_id, info["forum_topic_id"])
    last = topic.get("last_message") or {}
    latest = message_from_td(last, key.account_id, fallback_topic=key.topic_id) if last.get("id") and last.get(
        "chat_id") == key.chat_id else None
    writable = not info.get("is_closed", False)
    return replace(parent, key=key, topic_name=info["name"], last_preview=latest if latest and latest.key == key else None,
                   last_message=latest.text if latest and latest.key == key else "",
                   last_activity=latest.date if latest else int(info.get("creation_date") or 0),
                   unread_count=max(0, topic.get("unread_count") or 0),
                   last_read_inbox_id=topic.get("last_read_inbox_message_id") or 0,
                   last_read_outbox_id=topic.get("last_read_outbox_message_id") or 0,
                   can_send=parent.can_send and writable, can_send_voice=parent.can_send_voice and writable,
                   can_send_documents=parent.can_send_documents and writable,
                   media_permissions=parent.media_permissions if writable else frozenset())
