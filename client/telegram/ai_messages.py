"""Telegram messages as WhatsApp's AI and translation code reads them.

WhatsApp's AI window (core/ai_media), its summaries and its text translation
read WhatsApp's message records: the kind in "messageType", the text in
"conversation" or a media record's "caption", the chat and id in "key". A
Telegram message (a MessagePreview) is given to them in that shape, so that
the same messages are offered the same actions, with the same placeholders
and limits. Its media comes from TDLib (media_loader()), as the local
transcription's does (transcription_flow._Media).

Nothing here logs a chat, a message id or a word of the text.
"""

from __future__ import annotations

from dataclasses import replace
from concurrent.futures import TimeoutError as FutureTimeout
import os
import time

from core.ai_media.config import MAX_SOURCE_BYTES, eligible_kind
from core.ai_media.errors import DescriptionError
from core.transcription import stored

#: The record type WhatsApp gives each kind of Telegram message. A GIF is a
#: video, as WhatsApp's are; a document is one by its type (a PDF for the AI).
_TYPES = {
    "messageText": "conversation",
    "messagePhoto": "imageMessage",
    "messageSticker": "stickerMessage",
    "messageVideo": "videoMessage", "messageVideoNote": "videoMessage", "messageAnimation": "videoMessage",
    "messageVoiceNote": "audioMessage", "messageAudio": "audioMessage",
    "messageDocument": "documentMessage",
    "messageLocation": "locationMessage", "messageVenue": "locationMessage",
    "messageContact": "contactMessage",
    "messagePoll": "pollCreationMessage",
    "messageCall": "call_log",
}
#: What TDLib does not say of a photo or a still sticker.
_MIME = {"messagePhoto": "image/jpeg", "messageSticker": "image/webp"}

_STEP_SECONDS = 0.25
_ASK_SECONDS = 10.0


def chat_jid(key) -> str:
    """The chat's address in WhatsApp's records: one per chat, its topics
    included, and never one of WhatsApp's."""
    return f"telegram:{key.account_id}:{key.chat_id}"


def summary_jid(key) -> str:
    """The address of a chat, or of one forum topic, for WhatsApp's summary:
    leaving the topic drops a summary as leaving the chat does."""
    jid = chat_jid(key)
    return jid if key.topic_id is None else f"{jid}/{key.topic_id}"


def summarizable(message) -> bool:
    """Whether a summary reads *message*: a kind WhatsApp's has (a text, a
    photo, a voice message...), not a note of what happened in the chat."""
    return message is not None and message.kind in _TYPES


def shaped(message, value=None) -> dict:
    """*message* as a WhatsApp record; *value*: its stored transcription."""
    kind = message.kind
    msg_type = _TYPES.get(kind, kind)
    # A shared contact's text is put together from its name and number.
    text = "" if kind == "messageContact" else " ".join(message.text.split())
    if msg_type == "conversation":
        body = {"conversation": text}
    else:
        inner = {"mimetype": message.mime_type or _MIME.get(kind, ""), "seconds": message.duration or 0}
        if text:
            inner["caption"] = text
        body = {msg_type: inner}
    record = {
        "key": {"remoteJid": chat_jid(message.key), "id": str(message.message_id),
                "fromMe": bool(message.is_outgoing)},
        "messageType": msg_type,
        "message": body,
        "messageTimestamp": message.date,
    }
    if value is not None:
        record[stored.TRANSCRIPTION_KEY] = value
    return record


def ai_kind(message):
    """The kind WhatsApp's AI window takes *message* as, or None: a photo, a
    still sticker, a video, a voice message or audio, or a PDF, with its file."""
    if message is None or message.message_id <= 0 or message.send_state:
        return None
    if not (message.file_id or message.sticker_file_id):
        return None
    return eligible_kind(shaped(message))


def ai_mime(message) -> str:
    return message.mime_type or _MIME.get(message.kind, "")


class _Cancel:
    """transcription_flow._Media's run: cancelled with the AI operation."""

    def __init__(self, operation):
        self._operation = operation

    @property
    def cancelled(self):
        operation = self._operation
        return bool(operation.cancelled.is_set() or getattr(operation, "timed_out", False))


def media_loader(panel, message, kind):
    """WhatsApp's loader for the AI window (ui/conversation_panel/ai_actions.py
    _ai_loader()): the bytes of *message*'s file, called on the request's
    thread with its operation. Never more than the kind's limit: a file TDLib
    says is larger is not downloaded at all."""
    from . import transcription_flow as flow

    limit = MAX_SOURCE_BYTES[kind]
    if message.file_id is None:
        message = replace(message, file_id=message.sticker_file_id)
    service = flow._current_service(panel)

    def same_account():
        return flow._current_service(panel) is service

    def loader(operation):
        if service is None or not same_account():
            raise DescriptionError("media")
        asked = time.monotonic()
        future = service.request({"@type": "getFile", "file_id": message.file_id})
        while True:
            operation.check()
            try:
                file = future.result(timeout=_STEP_SECONDS)
                break
            except FutureTimeout:
                if time.monotonic() - asked > _ASK_SECONDS:
                    raise DescriptionError("media") from None
            except Exception:
                raise DescriptionError("media") from None
        if max(int(file.get("size") or 0), int(file.get("expected_size") or 0)) > limit:
            raise DescriptionError("media_size")
        media = flow._Media(panel, message, same_account)
        media.run = _Cancel(operation)
        if not media.available():
            raise DescriptionError("media")
        path = media._path or media._download()
        operation.check()
        if path is None:
            raise DescriptionError("media")
        try:
            if os.path.getsize(path) > limit:
                raise DescriptionError("media_size")
            with open(path, "rb") as stream:
                data = stream.read(limit + 1)
        except OSError:
            raise DescriptionError("media") from None
        if len(data) > limit:
            raise DescriptionError("media_size")
        return data
    return loader
