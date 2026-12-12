"""Texts longer than one Telegram message, and sends that failed."""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import replace
from functools import partial
from math import ceil

import wx

from ui.conversation_panel.formatting import FormattingMixin

from .long_text import (CAPTION_LIMIT, TEXT_LIMIT, SendRefused, length_limit, send_in_order, sent_length,
                        split_text)
from .models import SENDING_FAILED, is_failed

# The entities a sent text can carry (those TDLib lets a client set); links,
# hashtags and the like Telegram finds in the text again by itself.
MANUAL_ENTITIES = frozenset({
    "textEntityTypeBold", "textEntityTypeItalic", "textEntityTypeUnderline", "textEntityTypeStrikethrough",
    "textEntityTypeSpoiler", "textEntityTypeCustomEmoji", "textEntityTypeBlockQuote",
    "textEntityTypeExpandableBlockQuote", "textEntityTypeCode", "textEntityTypePre", "textEntityTypePreCode",
    "textEntityTypeTextUrl", "textEntityTypeMentionName", "textEntityTypeDateTime",
})


def resend_kind(message, limit) -> str:
    """How a failed message can go again: in parts when it was too long for
    one (TDLib cannot resend that), else as TDLib resends it, else not at all."""
    if not is_failed(message):
        return ""
    if message.kind == "messageText" and sent_length(message.text) > limit:
        return "parts"
    return "resend" if message.send_retry else ""


def slow_mode_delay(service, key) -> int:
    """Seconds this user waits between two messages in the chat, or 0."""
    delay = getattr(service, "slow_mode_delay", None)
    value = delay(key) if callable(delay) else 0
    return value if type(value) is int and value > 0 else 0


def _drop_refused(service, key, error):
    """TDLib answered a part with a message that had already failed: that
    copy goes, as its text is still to be sent."""
    if isinstance(error, SendRefused) and type(message_id := error.message.get("id")) is int:
        service.chat_action(key, "deleteMessages", message_ids=[message_id], revoke=False)


class TelegramLongTextMixin:
    # (id of the service, chat key, message id) of the failed messages being sent again.
    _resending = frozenset()

    def _resend_pending(self, message) -> bool:
        return message is not None and (id(self._service), message.key, message.message_id) in self._resending

    def _split_allowed(self, service, key, limit) -> bool:
        """Whether a text too long for one message may go as several: not
        where slow mode lets this user send only one message at a time."""
        if not slow_mode_delay(service, key):
            return True
        wx.MessageBox(self.i18n.t("telegram_slow_mode_too_long").format(limit=limit), self.i18n.t("send_message"),
                      wx.OK | wx.ICON_WARNING, self)
        return False

    def _send_composer_text(self, key, text, entities=()):
        """Send the field's text. One too long for a message goes in parts,
        each once TDLib accepted the one before, the reply with the first; the
        field is emptied only when TDLib accepted all of them."""
        service = self._service
        limit = length_limit(service)
        parts = split_text(text, limit, entities)
        if len(parts) == 1:
            options = {"entities": list(entities)} if entities else {}
            future = service.send_text(key, text, reply_to=self._reply_to, **options)
            future.add_done_callback(lambda f: wx.CallAfter(self._finish_send, key, f, text))
            return
        if not self._split_allowed(service, key, limit):
            self._sending = False  # The text stays in the field, to be shortened.
            self._refresh_send_button()
            self._set_status("telegram_action_failed", announce=False)
            return
        self.main_window.output(self.i18n.t("telegram_sending_in_parts").format(count=len(parts)))
        steps = [partial(service.send_text, key, part.text, reply_to=self._reply_to if index == 0 else None,
                         entities=part.entities) for index, part in enumerate(parts)]
        send_in_order(steps, lambda count, error: wx.CallAfter(
            self._finish_text_parts, service, key, text, parts, count, error))

    def _finish_text_parts(self, service, key, text, parts, count, error):
        _drop_refused(service, key, error)
        if error is None or count == 0:
            outcome = Future()
            if error is None:
                outcome.set_result(None)
            else:
                outcome.set_exception(error)
            self._finish_send(key, outcome, text)
            return
        # The first parts went, with the reply: only the rest is left to send.
        self._sending = False
        offset = parts[count].start
        rest = text[offset:]
        previous, spans = self._mention_drafts.get(key, ("", ()))
        spans = tuple(replace(span, start=span.start - offset, end=span.end - offset)
                      for span in spans if span.start >= offset) if previous == text else ()
        current = self._current_chat
        if current is not None and current.key == key:
            if self.composer.GetValue() == text:
                self.composer.ChangeValue(rest)
                self.composer.SetInsertionPointEnd()
                self._set_mention_draft(key, rest, spans)
            self._reply_to = None
            self.reply_status.SetLabel("")
            self._refresh_action_buttons()
            self._schedule_history_refresh()
        else:
            draft = self._drafts.get(key)
            if draft is not None and draft[0] == text:
                self._drafts[key] = (rest, None)
                self._set_mention_draft(key, rest, spans)
        self._refresh_send_button()
        self._set_status("telegram_action_failed", announce=False)
        self.main_window.output(self.i18n.t("telegram_parts_not_all_sent").format(sent=count, count=len(parts)))

    def _caption_parts(self, service, key, caption):
        """A caption too long for Telegram goes as text before the file, as in
        Telegram Desktop: the parts of that text, none when it fits. None,
        after saying why, where slow mode allows only one message at a time."""
        caption_limit = length_limit(service, CAPTION_LIMIT)
        if sent_length(caption) <= caption_limit:
            return []
        return split_text(caption, length_limit(service)) if self._split_allowed(service, key, caption_limit) else None

    def _ask_edited_text(self, text, option=TEXT_LIMIT):
        """The edit field, again with the same text while it is too long:
        an edit cannot be split, and what was typed must not be lost.
        None when cancelled."""
        limit = length_limit(self._service, option)
        title = self.i18n.t("edit_message")
        while True:
            with wx.TextEntryDialog(self, self.i18n.t("type_message").replace("&", ""), title, text,
                                    style=wx.OK | wx.CANCEL | wx.TE_MULTILINE) as dialog:
                if dialog.ShowModal() != wx.ID_OK:
                    return None
                text = dialog.GetValue()
            count = sent_length(text)
            if count <= limit:
                return text
            wx.MessageBox(self.i18n.t("telegram_edit_too_long").format(count=count, limit=limit), title,
                          wx.OK | wx.ICON_WARNING, self)

    def _resend_selected_message(self):
        """Send the selected failed message again, once: a second press while
        it is on its way does nothing. TDLib's state is read afresh first,
        for the wait Telegram set and for the text with its mentions."""
        message, service = self._selected_message(), self._service
        if service is None or self._resend_pending(message):
            return
        limit = length_limit(service)
        kind = resend_kind(message, limit)
        if not kind or kind == "parts" and not self._split_allowed(service, message.key, limit):
            return
        identity = (id(service), message.key, message.message_id)
        self._resending = self._resending | {identity}

        def finish(status=None):
            self._resending = self._resending - {identity}
            if status:
                self._set_status(status)

        def fetched(raw):
            if (raw.get("sending_state") or {}).get("@type") != SENDING_FAILED:
                finish()  # Sent or deleted meanwhile.
            elif kind == "resend":
                self._resend_failed(service, message, raw, finish)
            else:
                self._resend_in_parts(service, message, raw, limit, finish)

        self._after_operation(service.message_action(message.key, message.message_id, "getMessage"), fetched,
                              fallback=lambda: finish("telegram_action_failed"))

    def _resend_failed(self, service, message, raw, finish):
        try:
            wait = ceil(float((raw.get("sending_state") or {}).get("retry_after") or 0))
        except (TypeError, ValueError):
            wait = 0
        if wait > 0:
            finish()
            self.main_window.output(self.i18n.t("telegram_resend_wait").format(
                time=FormattingMixin._format_duration(self, wait)))
            return
        future = service.chat_action(message.key, "resendMessages", message_ids=[message.message_id],
                                     quote=None, paid_message_star_count=0)
        self._after_operation(future, lambda response: finish(
            "resend_started" if any(response.get("messages") or ()) else "telegram_action_failed"),
            fallback=lambda: finish("telegram_action_failed"))

    def _resend_in_parts(self, service, message, raw, limit, finish):
        """A failed text too long for one message, in parts as from the field:
        its mentions and formatting kept, the reply with the first part."""
        content = (raw.get("content") or {}).get("text") or {}
        entities = [entity for entity in content.get("entities") or ()
                    if (entity.get("type") or {}).get("@type") in MANUAL_ENTITIES]
        reply = raw.get("reply_to") or {}
        reply_to = reply.get("message_id") if (reply.get("@type") == "messageReplyToMessage"
                                               and reply.get("chat_id") in (None, 0, message.key.chat_id)) else None
        if type(reply_to) is not int or reply_to <= 0:
            reply_to = None
        parts = split_text(content.get("text") or "", limit, entities)
        self.main_window.output(self.i18n.t("telegram_sending_in_parts").format(count=len(parts)))
        steps = [partial(service.send_text, message.key, part.text, reply_to=reply_to if index == 0 else None,
                         entities=part.entities) for index, part in enumerate(parts)]

        def finished(count, error):
            _drop_refused(service, message.key, error)
            if error is None:
                # As resendMessages does: the failed copy goes once TDLib accepted the text.
                service.chat_action(message.key, "deleteMessages", message_ids=[message.message_id], revoke=False)
            wx.CallAfter(after, error)

        def after(error):
            if not self.IsBeingDeleted():
                finish("telegram_action_failed" if error is not None else "resend_started")

        send_in_order(steps, finished)
