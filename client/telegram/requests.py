"""TDLib JSON requests. No WhatsApp identifiers are accepted here."""

from __future__ import annotations

from pathlib import Path

from .media_files import DOCUMENT, OutgoingFile
from .models import ChatKey, ExternalReply


def _chat_id(key: ChatKey) -> int:
    if key.provider != "telegram" or not isinstance(key.chat_id, int):
        raise ValueError("Telegram operation requires a Telegram chat")
    return key.chat_id


def topic_fields(key: ChatKey) -> dict:
    return {"topic_id": {"@type": "messageTopicForum", "forum_topic_id": key.topic_id}} if key.topic_id else {}


def chat_list(archived: bool = False) -> dict:
    return {"@type": "chatListArchive" if archived else "chatListMain"}


def load_chats(limit: int = 100, *, archived: bool = False) -> dict:
    if not 1 <= limit <= 100:
        raise ValueError("limit must be 1..100")
    return {"@type": "loadChats", "chat_list": chat_list(archived), "limit": limit}


def read_chat_list(*, archived: bool = False) -> dict:
    """TDLib goes through the whole list itself, whatever part of it is loaded."""
    return {"@type": "readChatList", "chat_list": chat_list(archived)}


def chat_request(key: ChatKey, operation: str, **fields) -> dict:
    if operation in ("sendMessage", "searchChatMessages", "forwardMessages", "sendChatAction"):
        fields.update(topic_fields(key))
    return {"@type": operation, "chat_id": _chat_id(key), **fields}


def message_request(key: ChatKey, message_id: int, operation: str, **fields) -> dict:
    if message_id <= 0:
        raise ValueError("invalid message")
    return chat_request(key, operation, message_id=message_id, **fields)


def forward_message(key: ChatKey, source: ChatKey, message_id: int, *, copy: bool) -> dict:
    if message_id <= 0 or key.account_id != source.account_id:
        raise ValueError("invalid message or destination")
    return chat_request(key, "forwardMessages", from_chat_id=_chat_id(source),
                        message_ids=[message_id], send_copy=copy, remove_caption=False)


def get_history(key: ChatKey, *, before_message_id: int = 0, limit: int = 50, offset: int = 0) -> dict:
    if not 1 <= limit <= 100 or before_message_id < 0 or not -99 <= offset <= 0 or -offset > limit:
        raise ValueError("invalid history window")
    fields = {"from_message_id": before_message_id, "offset": offset, "limit": limit}
    if key.topic_id is not None:
        return chat_request(key, "getForumTopicHistory", forum_topic_id=key.topic_id, **fields)
    return chat_request(key, "getChatHistory", only_local=False, **fields)


def open_chat(key: ChatKey) -> dict:
    return {"@type": "openChat", "chat_id": _chat_id(key)}


def close_chat(key: ChatKey) -> dict:
    return {"@type": "closeChat", "chat_id": _chat_id(key)}


def open_message_content(key: ChatKey, message_id: int) -> dict:
    return {"@type": "openMessageContent", "chat_id": _chat_id(key), "message_id": message_id}


def input_reply(key, target):
    if isinstance(target, ExternalReply):
        if target.chat.account_id != key.account_id or target.message_id <= 0:
            raise ValueError("invalid external reply")
        return {"@type": "inputMessageReplyToExternalMessage", "chat_id": _chat_id(target.chat),
                "message_id": target.message_id}
    if target <= 0:
        raise ValueError("invalid reply message")
    return {"@type": "inputMessageReplyToMessage", "message_id": target}


def send_text(key: ChatKey, text: str, *, reply_to: int | ExternalReply | None = None, entities=()) -> dict:
    if not text.strip():
        raise ValueError("message is empty")
    result = {
        "@type": "sendMessage", "chat_id": _chat_id(key),
        **topic_fields(key),
        "input_message_content": {
            "@type": "inputMessageText",
            "text": {"@type": "formattedText", "text": text, "entities": list(entities)},
            "clear_draft": True,
        },
    }
    if reply_to is not None:
        result["reply_to"] = input_reply(key, reply_to)
    return result


def send_inline_result(key: ChatKey, query_id, result_id: str, *,
                       reply_to: int | ExternalReply | None = None) -> dict:
    result = {"@type": "sendInlineQueryResultMessage", "chat_id": _chat_id(key), **topic_fields(key),
              "query_id": query_id, "result_id": result_id, "hide_via_bot": False}
    if reply_to is not None:
        result["reply_to"] = input_reply(key, reply_to)
    return result


def add_reaction(key: ChatKey, message_id: int, emoji: str) -> dict:
    if message_id <= 0 or not emoji.strip():
        raise ValueError("invalid reaction")
    return {
        "@type": "addMessageReaction", "chat_id": _chat_id(key),
        "message_id": message_id,
        "reaction_type": {"@type": "reactionTypeEmoji", "emoji": emoji},
        "is_big": False, "update_recent_reactions": True,
    }


def available_reactions(key: ChatKey, message_id: int) -> dict:
    if message_id <= 0:
        raise ValueError("invalid message")
    return {"@type": "getMessageAvailableReactions", "chat_id": _chat_id(key),
            "message_id": message_id, "row_size": 8}


def view_messages(key: ChatKey, message_ids: list[int], *, force_read=False) -> dict:
    if not message_ids or any(value <= 0 for value in message_ids):
        raise ValueError("invalid viewed messages")
    request = {"@type": "viewMessages", "chat_id": _chat_id(key),
               "message_ids": message_ids, "force_read": force_read}
    if key.topic_id is not None:
        # Read in the topic only; guessed from the chat, the whole forum up
        # to these messages would be read.
        request["source"] = {"@type": "messageSourceForumTopicHistory"}
    return request


def download_file(file_id: int, *, wait: bool = False) -> dict:
    if file_id <= 0:
        raise ValueError("invalid file")
    return {"@type": "downloadFile", "file_id": file_id, "priority": 16,
            "offset": 0, "limit": 0, "synchronous": wait}


def send_file(key: ChatKey, file: OutgoingFile, caption: str = "", *,
              reply_to: int | ExternalReply | None = None) -> dict:
    path = Path(file.path)
    if not path.is_file():
        raise ValueError("attachment does not exist")
    kind = file.kind.removeprefix("message")  # inputMessagePhoto holds photo:inputPhoto, which holds photo, and so on.
    field = kind.lower()
    details = {"disable_content_type_detection": True} if file.kind == DOCUMENT else file.details
    result = {
        "@type": "sendMessage", "chat_id": _chat_id(key),
        **topic_fields(key),
        "input_message_content": {
            "@type": f"inputMessage{kind}",
            field: {"@type": f"input{kind}", field: {
                "@type": "inputFileLocal", "path": str(path.resolve()),
            }, **details},
            "caption": {"@type": "formattedText", "text": caption, "entities": []},
        },
    }
    if reply_to is not None:
        result["reply_to"] = input_reply(key, reply_to)
    return result


def send_voice_note(key: ChatKey, file_path: str, duration: int, *, reply_to: int | ExternalReply | None = None) -> dict:
    path = Path(file_path)
    if path.suffix.lower() not in (".ogg", ".mp3", ".m4a") or not path.is_file():
        raise ValueError("voice note must be an OGG, MP3 or M4A file")
    if duration < 0:
        raise ValueError("invalid duration")
    result = {
        "@type": "sendMessage", "chat_id": _chat_id(key),
        **topic_fields(key),
        "input_message_content": {
            "@type": "inputMessageVoiceNote", "voice_note": {
                "@type": "inputVoiceNote", "voice_note": {
                    "@type": "inputFileLocal", "path": str(path.resolve()),
                }, "duration": duration, "waveform": "",
            },
        },
    }
    if reply_to is not None:
        result["reply_to"] = input_reply(key, reply_to)
    return result
