"""Provider-qualified rows for the shared conversation list."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from unicodedata import category, normalize

from telegram.models import ChatKey


PROVIDER_LABELS = {"whatsapp": "WhatsApp", "telegram": "Telegram"}


@dataclass(frozen=True, slots=True)
class CombinedChat:
    key: ChatKey
    title: str
    session: str = ""
    timestamp: int = 0
    unread: int = 0
    cached: bool = False
    pin_rank: int | None = None

    @property
    def context(self):
        provider = PROVIDER_LABELS[self.key.provider]
        if self.session:
            return f"{self.title}, {self.session}, {provider}"
        return f"{self.title}, {provider}"

    def label(self, translate, preview=""):
        labels = [self.context]
        if self.pin_rank is not None:
            labels.append(translate("pinned_suffix"))
        if self.unread:
            labels.append(translate("telegram_unread_count").format(count=self.unread))
        if self.cached:
            labels.append(translate("combined_chats_cached"))
        if preview:
            labels.append(preview)
        return ", ".join(labels)


def matching_chats(chats, query):
    return filter_ordered_chats(order_chats(chats), query)


def filter_ordered_chats(chats, query):
    terms = searchable(query).split()
    if not terms:
        return chats
    matches = []
    for chat in chats:
        text = searchable(chat.context)
        if all(term in text for term in terms):
            matches.append(chat)
    return matches


def order_chats(chats):
    # Each account supplies its own pin ranks. Equal ranks across accounts
    # use the same activity and name order as ordinary conversations.
    return sorted(chats, key=lambda chat: (chat.pin_rank is None, chat.pin_rank or 0,
                                           -chat.timestamp, searchable(chat.title),
                                           chat.key.account_id, chat.key.provider, str(chat.key.chat_id)))


def prefix_target(chats, text, start):
    if not chats:
        return -1
    wanted = searchable(text)
    for offset in range(len(chats)):
        index = (start + offset) % len(chats)
        if searchable(chats[index].title).startswith(wanted):
            return index
    return -1


@lru_cache(maxsize=8192)
def searchable(text):
    return "".join(character for character in normalize("NFKD", text.casefold().replace("ł", "l"))
                   if category(character) != "Mn")
