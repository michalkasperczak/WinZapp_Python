"""Replies to messages that are not loaded: what each answers is asked of Telegram, once."""

from __future__ import annotations

import wx

from .models import message_from_td

#: The most messages asked for at a time; the rest follow with the next answer.
MAX_ASKED = 100


class TelegramQuotesMixin:
    _quoted_messages = None
    # A focused reply whose row does not name what it answers until the cursor
    # leaves it: a screen reader would read all of a row that changes again.
    _held_reply = None

    def _reset_quotes(self):
        self._quoted_messages = {}
        self._quotes_asked = set()
        self._held_reply = None

    def _quote_of(self, message):
        """The message that *message* answers, when it is known but not loaded."""
        if not self._quoted_messages or message.message_id == self._held_reply:
            return None
        return self._quoted_messages.get(message.reply_to_message_id)

    def _request_quotes(self):
        service, chat, quotes = self._service, self._current_chat, self._quoted_messages
        if service is None or chat is None or quotes is None:
            return
        loaded = {message.message_id for message in self._messages}
        missing = {message.reply_to_message_id for message in self._messages
                   if message.reply_to_message_id and message.reply_source is None} - loaded - self._quotes_asked
        if not missing:
            return
        asked = sorted(missing)[-MAX_ASKED:]
        self._quotes_asked.update(asked)

        def received(response):
            found = [message_from_td(raw, self.account_id, fallback_topic=chat.key.topic_id)
                     for raw in response.get("messages") or ()
                     if raw and raw.get("chat_id") == chat.key.chat_id and raw.get("id") in asked]
            quotes.update((message.message_id, message) for message in found)
            selected = self._selected_message() if self.messages_list.HasFocus() else None
            if selected is not None and any(message.message_id == selected.reply_to_message_id for message in found):
                self._held_reply = selected.message_id
            if found:
                self._refresh_messages()
            else:
                self._request_quotes()

        self._after_operation(service.chat_action(chat.key, "getMessages", message_ids=asked), received,
                              valid=lambda: self._quoted_messages is quotes,
                              fallback=lambda: self._quotes_asked.difference_update(asked))

    def _release_held_reply(self, index=None):
        """The cursor moved to the row *index*, or is just coming back to the list."""
        if self._held_reply is None:
            return
        if index is None:
            self._held_reply = None
            self._refresh_messages()  # At once: the screen reader reads the row after this.
            return
        message = self._message_at(index)
        if message is None or message.message_id != self._held_reply:
            self._held_reply = None
            wx.CallAfter(self._refresh_messages)
