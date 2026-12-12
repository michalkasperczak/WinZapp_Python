"""Who reacted to a Telegram message, in WinZapp's words.

TDLib names up to three recent reactors per emoji inside the message itself
(``messageReaction.recent_sender_ids``). In a private chat that is everyone;
in a group it is everyone while an emoji has three reactors or fewer. The
whole list comes from ``getMessageAddedReactions``, asked for only when the
user opens it (``can_get_added_reactions``). Channel reactions are anonymous.

Senders are kept as hashable keys, ``("user", id)`` or ``("chat", id)``, so a
MessagePreview stays comparable. Pure text and data: no wx, no service calls.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass

from core.group_activity import join_names

USER = "user"
CHAT = "chat"
#: Your own reaction in a list, whatever identity Telegram recorded it under.
OWN = ("own", 0)
#: How many reactions Alt+Shift+E reads, as in WhatsApp.
RECENT_LIMIT = 10


@dataclass(frozen=True, slots=True)
class ReactionDetail:
    emoji: str
    total: int
    chosen: bool = False
    recent: tuple[tuple[str, int], ...] = ()
    used_sender: tuple[str, int] | None = None


def sender_key(raw) -> tuple[str, int] | None:
    raw = raw if isinstance(raw, dict) else {}
    kind = raw.get("@type")
    if kind == "messageSenderUser" and type(raw.get("user_id")) is int:
        return USER, raw["user_id"]
    if kind == "messageSenderChat" and type(raw.get("chat_id")) is int:
        return CHAT, raw["chat_id"]
    return None


def sender_dict(key) -> dict:
    kind, identifier = key
    if kind == CHAT:
        return {"@type": "messageSenderChat", "chat_id": identifier}
    return {"@type": "messageSenderUser", "user_id": identifier}


def reaction_emoji(reaction_type) -> str:
    """Ordinary emoji only; custom emoji and paid stars stay out, as before."""
    reaction_type = reaction_type if isinstance(reaction_type, dict) else {}
    emoji = reaction_type.get("emoji") if reaction_type.get("@type") == "reactionTypeEmoji" else ""
    return emoji if isinstance(emoji, str) else ""


def reaction_fields(raw: dict) -> dict:
    """The MessagePreview fields about who reacted, from a TDLib message."""
    reactions = (raw.get("interaction_info") or {}).get("reactions") or {}
    details = []
    for item in reactions.get("reactions") or ():
        emoji = reaction_emoji(item.get("type"))
        if not emoji:
            continue
        recent = tuple(dict.fromkeys(key for sender in item.get("recent_sender_ids") or ()
                                     if (key := sender_key(sender)) is not None))
        details.append(ReactionDetail(emoji, max(0, int(item.get("total_count") or 0)),
                                      bool(item.get("is_chosen")), recent, sender_key(item.get("used_sender_id"))))
    return {
        "reaction_details": tuple(details),
        "can_list_reactions": bool(reactions.get("can_get_added_reactions")),
        "reaction_tags": bool(reactions.get("are_tags")),
        "unread_reactions": unread_entries(raw.get("unread_reactions")),
    }


def unread_entries(items) -> tuple:
    """(emoji, sender) for each unreadReaction: others' reactions to your
    message that you have not seen yet."""
    return tuple(dict.fromkeys(
        (emoji, key) for item in items or () if isinstance(item, dict)
        and (emoji := reaction_emoji(item.get("type"))) and (key := sender_key(item.get("sender_id"))) is not None))


def is_own(key, own_user_id, detail: ReactionDetail | None = None) -> bool:
    if key == OWN or (own_user_id is not None and key == (USER, own_user_id)):
        return True
    return bool(detail is not None and detail.chosen and key == detail.used_sender)


def details_of(message) -> tuple[ReactionDetail, ...]:
    if message.reaction_details:
        return message.reaction_details
    return tuple(ReactionDetail(emoji, count) for emoji, count in message.reactions)


def detail_reactors(detail: ReactionDetail, own_user_id) -> list:
    """Others in TDLib's order, then OWN when you reacted with this emoji."""
    others = [key for key in detail.recent if not is_own(key, own_user_id, detail)]
    if detail.chosen or len(others) < len(detail.recent):
        others.append(OWN)
    return others


def known_reactor_names(detail: ReactionDetail, own_user_id, name_of, self_label) -> list[str] | None:
    """Everyone who used this emoji, by name; None while anyone is unknown."""
    reactors = detail_reactors(detail, own_user_id)
    if detail.total <= 0 or len(reactors) != detail.total:
        return None
    names = [self_label if key == OWN else name_of(key) for key in reactors]
    return names if all(names) else None


def reaction_parts(message, t, names_for) -> list[str]:
    """"👍, Anna and Me" when everyone is known, else WhatsApp's "😂, 7 total".

    ``names_for(detail)`` gives the names or None. Tags (Saved Messages) are
    not reactions from anyone, so they keep the count."""
    parts = []
    for detail in details_of(message):
        names = None if message.reaction_tags else names_for(detail)
        if names:
            parts.append(f"{detail.emoji}, {join_names(names, t)}")
        else:
            parts.append(f"{detail.emoji}, {detail.total} {t('total_label')}")
    return parts


def row_clause(parts, t) -> str:
    """The end of a message row, joined as WhatsApp joins it."""
    return f". {t('reactions_label')} {', '.join(parts)}." if parts else ""


def button_label(parts, t) -> str:
    """WhatsApp's Reactions button: "Reactions 👍, 1 total. 😂, 2 total." """
    return f"{t('reactions_label')} {'. '.join(parts)}." if parts else t("reactions_label")


def recent_pairs(message, own_user_id) -> list[tuple]:
    """(sender, emoji) for the reactors the message itself names."""
    if message.reaction_tags:
        return []
    return [(key, detail.emoji) for detail in message.reaction_details
            for key in detail_reactors(detail, own_user_id)]


def added_pairs(reactions, own_user_id) -> list[tuple]:
    """(sender, emoji) from getMessageAddedReactions, in TDLib's order."""
    pairs = []
    for item in reactions or ():
        emoji = reaction_emoji(item.get("type"))
        key = sender_key(item.get("sender_id"))
        if not emoji or key is None:
            continue
        pairs.append((OWN if item.get("is_outgoing") or is_own(key, own_user_id) else key, emoji))
    return list(dict.fromkeys(pairs))


def unlisted_counts(message, pairs) -> list[tuple[str, int]]:
    """(emoji, how many reactors of it the list leaves out)."""
    listed = {}
    for _key, emoji in pairs:
        listed[emoji] = listed.get(emoji, 0) + 1
    return [(detail.emoji, detail.total - listed.get(detail.emoji, 0))
            for detail in details_of(message) if detail.total > listed.get(detail.emoji, 0)]


def dialog_contents(pairs, unlisted, name_of, self_label, t):
    """What ReactionsDialog shows: names by key, {key: emoji} in order, and
    one closing line per emoji whose reactors are not all listed.

    The dialog keeps one emoji per key, and one person may add several
    reactions on Telegram, so a key is the (sender, emoji) pair."""
    names, reactions = {}, {}
    for key, emoji in pairs:
        pair = (key, emoji)
        names[pair] = self_label if key == OWN else (name_of(key) or t("unnamed_participant"))
        reactions[pair] = emoji
    more = [t("telegram_reactions_others").format(emoji=emoji, count=count) for emoji, count in unlisted]
    return names, reactions, more


def recent_reactions_text(messages, own_user_id, name_of, self_label, t) -> str:
    """Alt+Shift+E in WhatsApp's words (conversation_panel/message_accels.py):
    "Recent reactions: Anna: 👍, Me: 😂", up to ten, newest message first."""
    lines = []
    for message in reversed(messages):
        for key, emoji in recent_pairs(message, own_user_id):
            name = self_label if key == OWN else (name_of(key) or t("unnamed_participant"))
            lines.append(f"{name}: {emoji}")
            if len(lines) == RECENT_LIMIT:
                return f"{t('recent_reactions')} {', '.join(lines)}"
    return f"{t('recent_reactions')} {', '.join(lines)}" if lines else t("no_reactions_found")


def reactions_left_unread(service, key) -> int:
    """How many messages of the chat have reactions you have not seen, as
    the service last heard from TDLib; 0 when it cannot tell."""
    count = getattr(service, "unread_reaction_count", None)
    value = count(key) if callable(count) else 0
    return value if type(value) is int and value > 0 else 0


def fresh_reactions(current, known, count_rose) -> tuple:
    """The reactions of *current* (a message's unread list) to announce.

    Past a known non-empty list: what is not on it. Otherwise only when the
    chat's count of messages with unread reactions rose, which is what a
    reaction to a message with none does; catching up after the start, or
    TDLib refreshing a cached message when its chat is opened, leaves the
    count as it was. With nothing known about the message at all, one at
    most, so an old list is never read out."""
    if known:
        return tuple(entry for entry in current if entry not in known)
    if not count_rose:
        return ()
    return current if known is not None else current[:1]


class UnreadReactionTracker:
    """The unread reactions known on each of your messages.

    updateMessageUnreadReactions carries the whole new list and no dates, so
    a new reaction is one that was not on the list before. Main thread only."""

    def __init__(self, limit=512):
        self._limit = limit
        self._seen = OrderedDict()

    def update(self, chat_id, message_id, entries, *, loaded=None, count_rose=False) -> tuple:
        """Store the list and return the reactions to announce
        (fresh_reactions). *loaded*: the unread list of the panel's copy of
        the message, for a message this has not seen yet."""
        key = chat_id, message_id
        known = self._seen.pop(key, None)
        if known is None and loaded is not None:
            known = frozenset(loaded)
        current = tuple(dict.fromkeys(entries or ()))
        self._seen[key] = frozenset(current)
        while len(self._seen) > self._limit:
            self._seen.popitem(last=False)
        return fresh_reactions(current, known, count_rose)

    def clear(self):
        self._seen.clear()
