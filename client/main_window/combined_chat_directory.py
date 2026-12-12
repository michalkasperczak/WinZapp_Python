"""Lightweight snapshots of the account directories used by the shared list."""

from collections import Counter
import logging

import wx

from core.combined_chats import CombinedChat
from core.listed_chats import channels_listed
from telegram.models import ChatKey


def session_labels(accounts, unnamed_account):
    if len(accounts) < 2:
        return {}
    names = {}
    for account in accounts:
        name = (account.get("name") or "").strip()
        names[account["id"]] = (name if name and name.casefold() != "default"
                                else unnamed_account.format(number=account["order"]))
    collisions = Counter(name.casefold() for name in names.values())
    for account in accounts:
        account_id = account["id"]
        name = names[account_id]
        if collisions[name.casefold()] > 1:
            names[account_id] = f"{name} ({account['order']})"
    return names


class CombinedChatDirectory:
    def __init__(self, window, index):
        self.window = window
        self.index = index
        self._whatsapp_state = None
        self._whatsapp_rows = ()
        self._telegram_state = None
        self._telegram_rows = ()
        self._snapshot = ()
        self._publish_call = None

    def _whatsapp(self, session, language):
        window, panel = self.window, self.window.conversations_panel
        # The WhatsApp chat list keeps these dictionaries live. Read the small
        # set of columns we show so an unread count can change without a rebuild.
        # Check locks against their current state, including phone-side changes.
        is_pinned, is_muted = window.is_chat_pinned, window.is_chat_muted
        # A timed mute ends with no event here, so it is read on every pass.
        entries = tuple((jid, name, chat.get("t"), chat.get("unreadCount"), is_pinned(jid), is_muted(jid))
                        for chat, name in zip(getattr(panel, "_all_chats_list", ()), getattr(panel, "_all_chat_names", ()))
                        if (jid := chat.get("remoteJid")) and not window.is_chat_locked(jid))
        cached = not getattr(window, "_wa_connected", False)
        state = (session, language, cached, entries)
        if self._whatsapp_state != state:
            account_id = window.account_id or "local"
            unnamed = window.i18n.t("combined_chats_unnamed")
            # The full native list already follows the owner's configured pin order.
            ranks = {jid: rank for rank, jid in enumerate(entry[0] for entry in entries if entry[4])}
            self._whatsapp_rows = tuple(CombinedChat(ChatKey("whatsapp", account_id, jid), name or unnamed, session,
                                                     self._seconds(timestamp), int(unread or 0),
                                                     cached=cached, pin_rank=ranks.get(jid), muted=muted)
                                        for jid, name, timestamp, unread, _, muted in entries)
            self._whatsapp_state = state
        return self._whatsapp_rows

    @staticmethod
    def _seconds(value):
        timestamp = int(value or 0)
        return timestamp // 1000 if timestamp > 1_000_000_000_000 else timestamp

    def _telegram(self, session, language):
        service = getattr(getattr(self.window, "telegram_panel", None), "_service", None)
        if service is None or service.authorization_state != "authorizationStateReady":
            self._telegram_state = None
            self._telegram_rows = ()
            return self._telegram_rows
        entries = service.combined_chat_entries(show_channels=channels_listed(getattr(self.window, "settings", None)))
        muted = service.muted_chat_ids()
        state = (service, session, language, entries, muted)
        if self._telegram_state != state:
            unnamed = self.window.i18n.t("telegram_unnamed_chat")
            pinned = sorted((entry for entry in entries if entry[4] is not None),
                            key=lambda entry: (-entry[4], -entry[2], str(entry[0])))
            ranks = {entry[0]: rank for rank, entry in enumerate(pinned)}
            self._telegram_rows = tuple(CombinedChat(ChatKey("telegram", service.account_id, chat_id),
                                                    title.strip() or unnamed, session, last, unread,
                                                    pin_rank=ranks.get(chat_id), marked_unread=marked,
                                                    muted=chat_id in muted)
                                        for chat_id, title, last, unread, _, marked in entries)
            self._telegram_state = state
        return self._telegram_rows

    def _account_labels(self, accounts):
        return session_labels(accounts, self.window.i18n.t("combined_unnamed_account"))

    def _local_rows(self, names):
        window = self.window
        name = names.get(window.account_id, "")
        language = window.i18n.language
        return (*self._whatsapp(name, language), *self._telegram(name, language))

    def rows(self):
        accounts = self.window.registry.list_paired()
        names = self._account_labels(accounts)

        other_rows = self.index.read_rows(accounts, lambda account, _provider: names.get(account["id"], ""))
        snapshot = (*self._local_rows(names), *other_rows)
        if self._snapshot != snapshot:
            self._snapshot = snapshot
        return self._snapshot

    def schedule_publish(self):
        if self._publish_call is None:
            self._publish_call = wx.CallLater(350, self._publish)

    def _publish(self):
        self._publish_call = None
        if self.window.IsBeingDeleted() or getattr(self.window, "_shutting_down", False):
            return
        accounts = self.window.registry.list_paired()
        if len(accounts) < 2:
            return
        try:
            self.index.publish(self._local_rows(self._account_labels(accounts)))
        except OSError:
            logging.warning("[accounts] Could not publish the protected combined list")

    def invalidate_index(self):
        try:
            self.index.invalidate()
        except OSError:
            logging.warning("[accounts] Could not invalidate the protected combined list")
