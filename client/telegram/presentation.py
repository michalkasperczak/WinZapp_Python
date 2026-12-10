"""Telegram rows using the same spoken vocabulary and order as WinZapp."""

from __future__ import annotations

from dataclasses import dataclass

from core.chat_row_text import name_with_unread, unread_position
from core.locale_format import preview_time_text
from core.unread_types import show_unread_separator_row, unread_boundary_tone, unread_count_label
from ui.conversation_panel.formatting import FormattingMixin
from ui.conversation_panel.own_sender import hide_own_sender_enabled, row_lead

from .call_history import call_label
from .membership_messages import CONTACT_REGISTERED, is_membership_message, membership_text
from .models import ChatPreview, MessagePreview


@dataclass(frozen=True, slots=True)
class Row:
    key: object
    label: str
    message: MessagePreview | None = None


def posted_by_channel(chat, message) -> bool:
    return bool(chat and message and chat.is_channel and message.sender_is_chat
                and message.sender_id == chat.key.chat_id)


def sender_label(window, service, chat, message) -> str:
    if message.is_outgoing:
        label = getattr(window, "self_reference_label", None)
        return label() if label else window.i18n.t("ui_self_reference_eu")
    if posted_by_channel(chat, message):
        return ""  # The channel's name is already the name of its list.
    if message.sender_id is not None and service is not None:
        name = service.sender_name(message)
        if name:
            return name
    return chat.title if chat is not None and chat.kind == "chatTypePrivate" else ""


_CONTENT_LABELS = {
    "messageAnimation": "telegram_animation",
    "messageSticker": "sticker",
    "messageDice": "telegram_dice",
    "messageLocation": "telegram_location",
    "messageVenue": "telegram_location",
    "messagePinMessage": "telegram_message_pinned",
    "messageBotWriteAccessAllowed": "telegram_bot_write_access",
    "messageForumTopicCreated": "telegram_topic_created",
    "messageForumTopicEdited": "telegram_topic_edited",
}


def message_body(panel, message, *, chat=None) -> str:
    i18n = panel.i18n
    if is_membership_message(message, chat):
        service = panel._service

        def user_name(user_id):
            profile = service.user_identity(user_id) if service is not None else None
            return profile.display_name if profile else ""

        contact = chat.title.strip() if chat is not None and chat.kind == "chatTypePrivate" else ""
        return membership_text(i18n, message, user_name, contact)
    if message.call is not None:
        return call_label(message.call, i18n.t, lambda seconds: FormattingMixin._format_duration(panel, seconds))
    if message.kind in ("messageVoiceNote", "messageAudio"):
        voice_mode = panel.main_window.settings.get("user_interface", {}).get("voice_message_mode", "voice_message")
        key = "message_type_voice_message" if message.kind == "messageVoiceNote" and voice_mode == "voice_message" else "message_type_audio"
        duration = FormattingMixin._format_duration(panel, message.duration)
        body = " ".join(filter(None, (i18n.t(key), duration)))
        return f"{body}, {message.text}" if message.text else body
    media_key = {"messageDocument": "document", "messagePhoto": "photo", "messageVideo": "video",
                 "messageVideoNote": "video"}.get(message.kind)
    if media_key:
        media = " ".join(part for part in (i18n.t(media_key), message.media_name) if part)
        return f"{media}, {message.text}" if message.text else media
    if message.kind == "messageContact":
        return f"{i18n.t('telegram_shared_contact')}, {message.text}" if message.text else i18n.t("telegram_shared_contact")
    detail = message.content_detail
    if message.kind == "messagePoll" and detail:
        return i18n.t("poll_row_question").format(name=detail)
    if message.kind == "messageForumTopicIsClosedToggled":
        return i18n.t("telegram_topic_closed" if detail == "closed" else "telegram_topic_reopened")
    if (label := _CONTENT_LABELS.get(message.kind)):
        return ", ".join(filter(None, (i18n.t(label), detail or message.text)))
    if message.text or detail:
        return message.text or detail
    if message.bot_buttons:
        return i18n.t("telegram_message_bot_actions")
    return i18n.t("telegram_other_message")


def chat_label(panel, chat: ChatPreview) -> str:
    i18n = panel.i18n
    title = chat.title.strip() or i18n.t("telegram_unnamed_chat")
    if chat.is_bot:
        title = f"{title}, {i18n.t('telegram_bot_label')}"
    elif chat.is_channel and panel._open_list != "channels":
        title = f"{title}, {i18n.t('telegram_channel_label')}"
    name = name_with_unread(title, chat.unread_count, i18n, unread_position(panel.main_window.settings))
    last = chat.last_preview
    separator = ", " if last is not None and is_membership_message(last, chat) else " "
    return separator.join(part for part in (name, chat_preview_label(panel, chat)) if part)


def chat_preview_label(panel, chat: ChatPreview) -> str:
    i18n = panel.i18n
    last = chat.last_preview
    if last is None:
        return chat.last_message
    if is_membership_message(last, chat):
        preview = (i18n.t("telegram_contact_joined_telegram_summary")
                   if last.kind == CONTACT_REGISTERED and chat.title.strip() else message_body(panel, last, chat=chat))
        return " ".join(filter(None, (preview.removesuffix('.'), preview_time_text(last.date, i18n))))
    author = sender_label(panel.main_window, panel._service, chat, last)
    preview = message_body(panel, last)
    if author and (last.is_outgoing or chat.is_group):
        preview = f"{author}: {preview}"
    show_status = panel.main_window.settings.get("user_interface", {}).get("show_delivery_status_in_chat_list", True)
    status = receipt_label(i18n, chat, last) if show_status else ""
    return " ".join(part for part in (preview, preview_time_text(last.date, i18n), status) if part)


def receipt_label(i18n, chat, message):
    if message.is_outgoing and message.send_state:
        state = {"messageSendingStatePending": "status_pending", "messageSendingStateFailed": "status_failed"}
        return i18n.t(state[message.send_state]) if message.send_state in state else ""
    if chat is None or chat.is_self:
        return ""
    if message.played:
        return i18n.t("status_played")
    if message.is_outgoing:
        return i18n.t("status_read" if 0 < message.message_id <= chat.last_read_outbox_id else "status_sent")
    return ""


def message_label(panel, chat: ChatPreview | None, message: MessagePreview,
                  quoted: MessagePreview | None = None) -> str:
    window = panel.main_window
    i18n = panel.i18n
    membership = is_membership_message(message, chat)
    sender = "" if membership else sender_label(window, panel._service, chat, message)
    quoted_sender = sender_label(window, panel._service, chat, quoted) if quoted else ""
    replying = i18n.t("replying_to").format(name=quoted_sender) if quoted_sender else ""
    hide_sender = not sender or (message.is_outgoing and hide_own_sender_enabled(window.settings))
    body = message_body(panel, message, chat=chat)
    translate = getattr(panel, "_telegram_translated_body", None)
    if translate is not None:
        body = translate(chat, message, body)
    lead = row_lead(sender, replying, body, hide_sender)
    parts = [f"{i18n.t('message_pinned')}, {lead}" if message.is_pinned else lead]
    if message.transcript and (message.key, message.message_id) in getattr(panel, "_inline_transcripts", ()):
        parts.append(i18n.t("transcription_inline_spoken").format(text=message.transcript))
    date = FormattingMixin._format_date(panel, message.date)
    if date:
        parts.append(date)
    status = "" if membership else receipt_label(i18n, chat, message)
    if status:
        parts.append(status)
    if message.edited:
        parts.append(i18n.t("status_edited"))
    if message.forwarded:
        forwarded = i18n.t("telegram_forwarded")
        parts.append(f"{forwarded}, {message.forward_author}" if message.forward_author else forwarded)
    if quoted:
        parts.append(f"{i18n.t('quoted_message_label')}: {message_body(panel, quoted, chat=chat)}")
    row = ", ".join(parts)
    # In a channel the counts keep changing, and each change would make a
    # screen reader read the focused post again.
    if message.reactions and not (chat is not None and chat.is_channel):
        reactions = ", ".join(f"{emoji}, {count} {i18n.t('total_label')}" for emoji, count in message.reactions)
        row += f". {i18n.t('reactions_label')} {reactions}."
    return row


def timeline_unread(messages, unread_after, unread_hint):
    visible = [message for message in messages if message.kind != "messagePinMessage"]
    if unread_after is None:
        return visible, None, 0
    unread = [index for index, message in enumerate(visible)
              if not message.is_outgoing and message.message_id > unread_after]
    if not unread:
        return visible, None, 0
    hidden = sum(not item.is_outgoing and item.message_id > unread_after
                 for item in messages if item.kind == "messagePinMessage")
    return visible, unread[0], max(unread_hint - hidden, len(unread))


def timeline_rows(panel, chat, messages, unread_after, unread_hint):
    visible, first, count = timeline_unread(messages, unread_after, unread_hint)
    by_id = {message.message_id: message for message in messages}
    settings = getattr(panel.main_window, "settings", None)
    separate = show_unread_separator_row(settings)
    prefix = unread_count_label(count, panel.i18n.t) if count and not unread_boundary_tone(settings) else ""
    rows = []
    for index, message in enumerate(visible):
        quote = by_id.get(message.reply_to_message_id)
        label = message_label(panel, chat, message, quote)
        if index == first and separate:
            rows.append(Row(("unread", chat.key), prefix))
        elif index == first and prefix:
            label = f"{prefix}, {label}"
        rows.append(Row((message.key, message.message_id), label, message))
    return rows, first
