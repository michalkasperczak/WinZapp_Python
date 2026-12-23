"""Telegram rows using the same spoken vocabulary and order as WinZapp."""

from __future__ import annotations

from dataclasses import dataclass

from core.chat_row_text import name_with_unread, unread_position
from core.combined_chats import shorten
from core.locale_format import preview_time_text
from core.unread_types import show_unread_separator_row, unread_boundary_tone, unread_count_label
from core.utils import link_preview_text
from ui.conversation_panel.formatting import FormattingMixin
from ui.conversation_panel.own_sender import hide_own_sender_enabled, row_lead

from .call_history import call_label
from .membership_messages import CONTACT_REGISTERED, is_membership_message, membership_text
from .models import ChatPreview, MessagePreview, is_failed
from .polls import poll_row
from .reactions import known_reactor_names, reaction_parts, row_clause, sender_dict


@dataclass(frozen=True, slots=True)
class Row:
    key: object
    label: str
    message: MessagePreview | None = None


def posted_by_channel(chat, message) -> bool:
    return bool(chat and message and chat.is_channel and message.sender_is_chat
                and message.sender_id == chat.key.chat_id)


def own_label(window) -> str:
    label = getattr(window, "self_reference_label", None)
    return label() if label else window.i18n.t("ui_self_reference_eu")


def reactor_name(service, key) -> str:
    return service.member_name(sender_dict(key)) if service is not None else ""


def message_reaction_parts(panel, message) -> list[str]:
    """Each emoji with the names of everyone who used it, when TDLib named
    them all, else with its count (WhatsApp's wording)."""
    service = panel._service
    own_user_id = getattr(service, "own_user_id", None)
    label = own_label(panel.main_window)
    return reaction_parts(message, panel.i18n.t, lambda detail: known_reactor_names(
        detail, own_user_id, lambda key: reactor_name(service, key), label))


def sender_label(window, service, chat, message) -> str:
    if message.is_outgoing:
        return own_label(window)
    if posted_by_channel(chat, message):
        return ""  # The channel's name is already the name of its list.
    if message.sender_id is not None and service is not None:
        name = service.sender_name(message)
        if name:
            return name
    return chat.title if chat is not None and chat.kind == "chatTypePrivate" else ""


# A description is often a whole post: more of it would push the message's own
# text out of a list row cut at 511 characters.
_LINK_DESCRIPTION_UNITS = 200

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
_EXPIRED = {"messageExpiredPhoto": "photo", "messageExpiredVideo": "video", "messageExpiredVideoNote": "video_message",
            "messageExpiredVoiceNote": "message_type_voice_message"}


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
                 "messageVideoNote": "video_message"}.get(message.kind)
    if media_key:
        media = " ".join(part for part in (i18n.t(media_key), message.media_name) if part)
        if message.duration:
            media = f"{media}, {i18n.t('duration')}: {FormattingMixin._format_duration(panel, message.duration)}"
        return f"{media}, {message.text}" if message.text else media
    if message.kind == "messageContact":
        return f"{i18n.t('telegram_shared_contact')}, {message.text}" if message.text else i18n.t("telegram_shared_contact")
    detail = message.content_detail
    if message.kind == "messagePoll" and detail:
        return i18n.t("poll_row_question").format(name=detail)
    if message.kind == "messageForumTopicIsClosedToggled":
        return i18n.t("telegram_topic_closed" if detail == "closed" else "telegram_topic_reopened")
    if message.kind in _EXPIRED:
        return f"{i18n.t(_EXPIRED[message.kind])}, {i18n.t('telegram_expired_media')}"
    if message.kind == "messageVideoChatEnded":
        detail = FormattingMixin._format_duration(panel, message.duration)
    elif message.kind == "messageVideoChatScheduled" and detail:
        detail = FormattingMixin._format_date(panel, int(detail))
    elif message.kind == "messageChatSetMessageAutoDeleteTime" and detail:
        return i18n.t(message.content_label).format(days=detail)
    if (label := message.content_label or _CONTENT_LABELS.get(message.kind)):
        return ", ".join(filter(None, (i18n.t(label), detail, message.text)))
    if message.kind == "messageRichMessage":
        return message.text or i18n.t("telegram_rich_message")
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
    # One marked unread by hand counts as one unread message, as in WhatsApp.
    unread = chat.unread_count or int(chat.is_marked_as_unread)
    name = name_with_unread(title, unread, i18n, unread_position(panel.main_window.settings))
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
    if status and is_failed(last):
        # First, as in the message row: a long text would push it out of a row cut at 511 characters.
        preview, status = f"{status}, {preview}", ""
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
    quoted = quoted or message.reply_source
    quoted_sender, quoted_text = "", message.reply_quote
    if quoted is not None:
        here = chat if quoted.key.chat_id == message.key.chat_id else None
        quoted_sender = sender_label(window, panel._service, here, quoted) or message.reply_author
        if not quoted_text and (quoted.kind or quoted.text):
            quoted_text = message_body(panel, quoted, chat=here)
    replying = i18n.t("replying_to").format(name=quoted_sender) if quoted_sender else ""
    hide_sender = not sender or (message.is_outgoing and hide_own_sender_enabled(window.settings))
    if message.poll is not None:
        # No counts in a channel, as with the reactions below.
        body = poll_row(i18n, message.poll, counts=not (chat is not None and chat.is_channel))
    else:
        body = message_body(panel, message, chat=chat)
    translate = getattr(panel, "_telegram_translated_body", None)
    if translate is not None:
        body = translate(chat, message, body)
    # A local transcription put in the line, worded as in WhatsApp.
    inline = getattr(panel, "_telegram_inline_transcription", None)
    written = inline(message) if inline is not None else ""
    if written:
        label = getattr(panel, "_telegram_inline_label", lambda _message: "transcription_row_label")(message)
        body = f"{body}, {i18n.t(label)}: {written}"
    if message.kind == "messageText" and any(message.link_preview):
        title, description = message.link_preview
        body = link_preview_text({"title": title, "description": shorten(description, _LINK_DESCRIPTION_UNITS)}, body,
                                 window)
    lead = row_lead(sender, replying, body, hide_sender)
    parts = [f"{i18n.t('message_pinned')}, {lead}" if message.is_pinned else lead]
    # First rather than after the date: a classic list row is cut at 511
    # characters, and a long text pushed "not sent" out of it.
    failed = is_failed(message)
    if failed:
        parts[0] = f"{i18n.t('status_failed')}, {parts[0]}"
    date = FormattingMixin._format_date(panel, message.date)
    if date:
        parts.append(date)
    status = "" if membership or failed else receipt_label(i18n, chat, message)
    if status:
        parts.append(status)
    if message.edited:
        parts.append(i18n.t("status_edited"))
    if message.forwarded:
        forwarded = i18n.t("telegram_forwarded")
        parts.append(f"{forwarded}, {message.forward_author}" if message.forward_author else forwarded)
    if quoted_text:
        parts.append(f"{i18n.t('quoted_message_label')}: {quoted_text}")
    row = ", ".join(parts)
    # In a channel the counts keep changing, and each change would make a
    # screen reader read the focused post again.
    if message.reactions and not (chat is not None and chat.is_channel):
        row += row_clause(message_reaction_parts(panel, message), i18n.t)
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
    quote_of = getattr(panel, "_quote_of", lambda message: None)
    settings = getattr(panel.main_window, "settings", None)
    separate = show_unread_separator_row(settings)
    prefix = unread_count_label(count, panel.i18n.t) if count and not unread_boundary_tone(settings) else ""
    rows = []
    for index, message in enumerate(visible):
        quote = by_id.get(message.reply_to_message_id) or quote_of(message)
        label = message_label(panel, chat, message, quote)
        if index == first and separate:
            rows.append(Row(("unread", chat.key), prefix))
        elif index == first and prefix:
            label = f"{prefix}, {label}"
        rows.append(Row((message.key, message.message_id), label, message))
    return rows, first
