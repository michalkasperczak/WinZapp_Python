"""Who is blocked in Telegram, and the requests that change it.

The private chat of somebody blocked is in none of the lists of chats
(service_directory.py): they are found in the list of the blocked alone.

TDLib tells of the list in a chat's ``block_list``, in ``updateChatBlockList``
and, for somebody without a chat, in the ``block_list`` of ``userFullInfo``.
A private chat has its person's identifier, so one set of chat identifiers
holds them all.
"""

from __future__ import annotations

from concurrent.futures import Future


#: The other list, blockListStories, only hides stories.
BLOCK_LIST = {"@type": "blockListMain"}
PAGE_SIZE = 100  # the most Telegram gives at once

#: The options of TDLib that name Telegram's own accounts.
_SERVICE_ACCOUNTS = ("telegram_service_notifications_chat_id", "replies_bot_chat_id",
                     "verification_codes_bot_chat_id", "group_anonymous_bot_user_id", "channel_bot_user_id",
                     "anti_spam_bot_user_id")


def sender_chat_id(sender):
    """The chat of a TDLib MessageSender."""
    return sender.get("user_id") or sender.get("chat_id")


class TelegramBlockServiceMixin:
    """The service's half. Uses its lock, chat directory, options and requests."""

    def store_block(self, chat_id, block_list) -> bool:
        """Remember that *chat_id* is on *block_list*; whether that is news."""
        blocked = (block_list or {}).get("@type") == BLOCK_LIST["@type"]
        with self._lock:
            if blocked is (chat_id in self._blocked):
                return False
            (self._blocked.add if blocked else self._blocked.discard)(chat_id)
            return True

    def store_block_update(self, chat_id, block_list):
        """store_block(), and tell the lists."""
        if self.store_block(chat_id, block_list):
            self._chats_changed()
            self._block_changed(chat_id)

    def _store_action_bar(self, chat_id, action_bar):
        with self._lock:
            if chat_id in self._chats:
                self._chats[chat_id]["action_bar"] = action_bar

    def is_blocked(self, chat_id) -> bool:
        with self._lock:
            return chat_id in self._blocked

    def chat_is_listed(self, chat_id) -> bool:
        """Whether the chat is in the chat list or the archive."""
        with self._lock:
            raw = self._chats.get(chat_id)
            return raw is not None and (self._has_position(raw, False) or self._has_position(raw, True))

    def can_block(self, user_id) -> bool:
        """Whether *user_id* may be blocked or unblocked: never the account
        itself or one of Telegram's own."""
        with self._lock:
            return self._can_block(user_id)

    def _can_block(self, user_id):
        """Called under the directory lock."""
        return (self.own_user_id not in (None, user_id)
                and user_id not in (self.options.get(name) for name in _SERVICE_ACCOUNTS)
                and (self._user_types.get(user_id) in ("userTypeRegular", "userTypeBot") or user_id in self._blocked))

    def set_blocked(self, sender, blocked: bool) -> Future:
        block_list = BLOCK_LIST if blocked else None
        future = self.request({"@type": "setMessageSenderBlockList", "sender_id": sender, "block_list": block_list})

        def done(answer):
            # TDLib sends no update for somebody it has no chat with.
            if not answer.cancelled() and answer.exception() is None:
                self.store_block_update(sender_chat_id(sender), block_list)

        future.add_done_callback(done)
        return future

    def blocked_senders(self, offset: int) -> Future:
        return self.request({"@type": "getBlockedMessageSenders", "block_list": BLOCK_LIST, "offset": offset,
                             "limit": PAGE_SIZE})
