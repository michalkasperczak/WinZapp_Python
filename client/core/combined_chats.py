"""Provider-qualified rows for the shared conversation list."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from unicodedata import category, normalize

from telegram.models import ChatKey


PROVIDER_LABELS = {"whatsapp": "WhatsApp", "telegram": "Telegram"}

# A native list row holds this many UTF-16 units; most emoji take two.
ROW_TEXT_UNITS = 511


@dataclass(frozen=True, slots=True)
class CombinedChat:
    key: ChatKey
    title: str
    session: str = ""
    timestamp: int = 0
    unread: int = 0
    cached: bool = False
    pin_rank: int | None = None
    marked_unread: bool = False
    muted: bool = False

    @property
    def account_service(self):
        provider = PROVIDER_LABELS[self.key.provider]
        return f"{self.session}, {provider}" if self.session else provider

    @property
    def context(self):
        return f"{self.title}, {self.account_service}"

    def label(self, translate, preview=""):
        """The row text. The service is always its last word, so a long
        preview is shortened to leave room for it."""
        labels = []
        if self.pin_rank is not None:
            labels.append(translate("pinned_suffix"))
        # Right after "pinned", in the order of a WhatsApp chat's row.
        if self.muted:
            labels.append(translate("muted"))
        if self.unread:
            labels.append(translate("telegram_unread_count").format(count=self.unread))
        elif self.marked_unread:
            labels.append(translate("telegram_marked_unread").rstrip("."))
        if self.cached:
            labels.append(translate("combined_chats_cached"))
        if preview:
            labels.append(preview)
        ending = f", {PROVIDER_LABELS[self.key.provider]}"
        if self.session:
            # Even an exceptionally long account name leaves room for the
            # chat title. Its full text remains available when searching.
            title_units = min(utf16_units(self.title), ROW_TEXT_UNITS // 2)
            account_units = ROW_TEXT_UNITS - utf16_units(ending) - title_units - 2
            ending = f", {shorten(self.session, account_units)}{ending}"
        body_units = ROW_TEXT_UNITS - utf16_units(ending)
        body = shorten(self.title, body_units)
        for label in labels:
            part = shorten(label, body_units - utf16_units(body) - 2)
            if not part:
                break
            body += f", {part}"
        return body + ending


def utf16_units(text):
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def shorten(text, units):
    """*text* cut to at most *units* UTF-16 units, never through an emoji."""
    if utf16_units(text) <= units:
        return text
    return text.encode("utf-16-le", "surrogatepass")[:2 * max(0, units)].decode("utf-16-le", "ignore")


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
