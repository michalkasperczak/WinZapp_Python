"""What a Telegram channel's info window says, and what its edit sends.

Pure functions over the raw TDLib objects (chat, supergroup,
supergroupFullInfo, message), so every line and request is tested without a
window. The words are WhatsApp's channel keys wherever they mean the same.
"""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import dataclass
from threading import Lock

#: setChatTitle takes 1-128 characters and setChatDescription 0-255 (td_api.tl).
NAME_LIMIT = 128
DESCRIPTION_LIMIT = 255
#: chatAvailableReactions*.max_reaction_count is 1-11; Telegram's default is 11.
MAX_REACTIONS = 11


def can_change_channel_info(status) -> bool:
    """The owner has every right; an admin only when given can_change_info."""
    status = status or {}
    kind = status.get("@type")
    return kind == "chatMemberStatusCreator" or (
        kind == "chatMemberStatusAdministrator" and bool((status.get("rights") or {}).get("can_change_info")))


def role_key(status) -> str:
    status = status or {}
    kind = status.get("@type")
    if kind == "chatMemberStatusCreator":
        return "channels_you_are_owner"
    if kind == "chatMemberStatusAdministrator":
        return "channels_you_are_admin"
    if kind == "chatMemberStatusMember" or (kind == "chatMemberStatusRestricted" and status.get("is_member")):
        return "channels_you_follow"
    return "channels_you_do_not_follow"


def _types(available):
    return [item or {} for item in (available or {}).get("reactions") or ()]


def _emojis(types):
    return tuple(dict.fromkeys(item["emoji"] for item in types if item.get("@type") == "reactionTypeEmoji"
                               and isinstance(item.get("emoji"), str) and item["emoji"]))


def reaction_setting(available) -> tuple[str, tuple[str, ...], int, bool]:
    """("all" | "some" | "none" | "", the plain emoji of "some", how many
    custom emoji it also has, whether paid Star reactions are on). "" when
    TDLib did not say. TDLib lists the Star reaction as reactionTypePaid in
    chatAvailableReactionsSome; chatAvailableReactionsAll excludes it."""
    kind = (available or {}).get("@type")
    if kind == "chatAvailableReactionsAll":
        return "all", (), 0, False
    if kind != "chatAvailableReactionsSome":
        return "", (), 0, False
    types = _types(available)
    emojis = _emojis(types)
    custom = sum(item.get("@type") == "reactionTypeCustomEmoji" for item in types)
    paid = any(item.get("@type") == "reactionTypePaid" for item in types)
    return ("some" if emojis or custom or paid else "none"), emojis, custom, paid


def chosen_reactions_text(i18n, emojis, custom=0, paid=False) -> str:
    """"Only 👍 ❤️", with the custom emoji WinZapp cannot name counted and
    the paid Star reactions named."""
    parts = [" ".join(emojis)] if emojis else []
    if custom:
        parts.append(i18n.t("telegram_channel_reactions_custom").format(count=custom))
    if paid:
        parts.append(i18n.t("telegram_channel_reactions_paid"))
    return i18n.t("telegram_channel_reactions_only").format(emojis=", ".join(parts))


def reactions_text(i18n, available) -> str:
    setting, emojis, custom, paid = reaction_setting(available)
    if setting == "all":
        return i18n.t("channels_reactions_all")
    if setting == "none":
        return i18n.t("channels_reactions_none")
    return chosen_reactions_text(i18n, emojis, custom, paid) if setting else ""


def _label(i18n, key):
    return i18n.t(key).replace("&", "")


def follower_count(group, full_info) -> int:
    """supergroupFullInfo's count, else the one cached with the supergroup;
    both are 0 when Telegram did not say."""
    for record in (full_info or {}, group or {}):
        count = record.get("member_count")
        if type(count) is int and count > 0:
            return count
    return 0


def channel_info_lines(i18n, chat, group, full_info, *, username="", discussion=""):
    """The lines of "Channel info", most wanted first. *full_info* is None
    when getSupergroupFullInfo failed: a line says so, so that a short window
    is not mistaken for a channel without a description."""
    chat, group = chat or {}, group or {}
    verification = group.get("verification_status") or {}
    name = ", ".join(filter(None, (
        str(chat.get("title") or "").strip(),
        i18n.t("channels_verified") if verification.get("is_verified") else "",
        i18n.t("telegram_channel_scam") if verification.get("is_scam") else "",
        i18n.t("telegram_channel_fake") if verification.get("is_fake") else "",
    )))
    lines = [f"{_label(i18n, 'channels_name')}: {name}"] if name else []
    if count := follower_count(group, full_info):
        lines.append(i18n.t("channels_followers").format(count=count))
    if full_info is None:
        lines.append(i18n.t("telegram_channel_details_failed"))
    lines.append(i18n.t(role_key(group.get("status"))))
    if username:
        lines.append(f"{_label(i18n, 'telegram_username')}: @{username}")
        lines.append(f"{_label(i18n, 'telegram_public_link')}: https://t.me/{username}")
    if description := str((full_info or {}).get("description") or "").strip():
        lines.append(f"{_label(i18n, 'channels_description')}: {description}")
    if discussion:
        lines.append(i18n.t("telegram_channel_discussion").format(name=discussion))
    if reactions := reactions_text(i18n, chat.get("available_reactions")):
        lines.append(i18n.t("channels_reactions_line").format(setting=reactions))
    if group.get("sign_messages"):
        lines.append(i18n.t("telegram_channel_signed"))
        if group.get("show_message_sender"):
            lines.append(i18n.t("telegram_channel_signed_profiles"))
    return lines


@dataclass(frozen=True, slots=True)
class ChannelSettings:
    """What the edit dialog shows and changes. *reactions* is a
    reaction_setting() value, "" when unknown."""
    title: str = ""
    description: str = ""
    reactions: str = ""
    emojis: tuple[str, ...] = ()
    sign_messages: bool = False
    show_sender: bool = False
    custom_emojis: int = 0
    paid: bool = False


def channel_settings(chat, group, full_info) -> ChannelSettings:
    """The dialog strips what is typed, so the values it starts from are
    stripped too: an untouched field is never sent as a change."""
    chat, group = chat or {}, group or {}
    reactions, emojis, custom, paid = reaction_setting(chat.get("available_reactions"))
    return ChannelSettings(str(chat.get("title") or "").strip(),
                           str((full_info or {}).get("description") or "").strip(),
                           reactions, emojis, bool(group.get("sign_messages")),
                           bool(group.get("sign_messages") and group.get("show_message_sender")), custom, paid)


def available_reactions(setting, emojis, current):
    """The ChatAvailableReactions to send. WinZapp cannot show or choose
    custom emoji and paid Star reactions, so it never drops them by accident:
    the custom emoji stay with chosen emoji, the Star reaction stays with
    chosen emoji and with none. "all" cannot carry it (td_api.tl: all
    reactions "excluding the paid reaction"), so it turns Star reactions off.
    Emoji already allowed keep their order; new ones follow."""
    current = current or {}
    count = current.get("max_reaction_count")
    count = count if type(count) is int and 1 <= count <= MAX_REACTIONS else MAX_REACTIONS
    if setting == "all":
        return {"@type": "chatAvailableReactionsAll", "max_reaction_count": count}
    types = _types(current)
    paid = [item for item in types if item.get("@type") == "reactionTypePaid"][:1]
    chosen, custom = [], []
    if setting == "some":
        order = _emojis(types)
        wanted = dict.fromkeys(emojis)
        chosen = [{"@type": "reactionTypeEmoji", "emoji": emoji}
                  for emoji in (*(e for e in order if e in wanted), *(e for e in wanted if e not in order))]
        custom = [item for item in types if item.get("@type") == "reactionTypeCustomEmoji"]
    return {"@type": "chatAvailableReactionsSome", "reactions": [*paid, *chosen, *custom],
            "max_reaction_count": count}


def _reaction_identity(item):
    return item.get("@type"), item.get("emoji") or item.get("custom_emoji_id")


def same_reactions(first, second) -> bool:
    """The same setting, whatever the order of its reactions."""
    first, second = first or {}, second or {}
    return first.get("@type") == second.get("@type") and (
        {_reaction_identity(item) for item in _types(first)} == {_reaction_identity(item) for item in _types(second)})


def channel_edit_requests(chat_id, supergroup_id, before: ChannelSettings, after: ChannelSettings,
                          current_reactions=None):
    """(label key of the changed field, TDLib request), only for what changed."""
    requests = []
    if after.title != before.title:
        requests.append(("channels_name", {"@type": "setChatTitle", "chat_id": chat_id, "title": after.title}))
    if after.description != before.description:
        requests.append(("channels_description", {"@type": "setChatDescription", "chat_id": chat_id,
                                                  "description": after.description}))
    if after.reactions:
        wanted = available_reactions(after.reactions, after.emojis, current_reactions)
        if not same_reactions(wanted, current_reactions):
            requests.append(("channels_reactions", {
                "@type": "setChatAvailableReactions", "chat_id": chat_id, "available_reactions": wanted}))
    show_sender = after.sign_messages and after.show_sender
    if (after.sign_messages, show_sender) != (before.sign_messages, before.show_sender):
        requests.append(("telegram_channel_sign_messages", {
            "@type": "toggleSupergroupSignMessages", "supergroup_id": supergroup_id,
            "sign_messages": after.sign_messages, "show_message_sender": show_sender}))
    return requests


def settled(futures) -> Future:
    """A future with one True (done) or False (failed) per future, in order,
    once all of them are finished."""
    combined = Future()
    results = [False] * len(futures)
    remaining = [len(futures)]
    lock = Lock()

    def finished(index, future):
        with lock:
            results[index] = not future.cancelled() and future.exception() is None
            remaining[0] -= 1
            last = remaining[0] == 0
        if last:
            combined.set_result(list(results))

    if not futures:
        combined.set_result([])
    for index, future in enumerate(futures):
        future.add_done_callback(lambda done, index=index: finished(index, done))
    return combined


def edit_result(i18n, labels, results):
    """(status key, its fields): the fields name the changes not saved when
    only some were."""
    failed = [_label(i18n, label) for label, ok in zip(labels, results) if not ok]
    if not failed:
        return "channels_edited", {}
    if len(failed) == len(labels):
        return "channel_edit_failed", {}
    return "telegram_channel_edit_partial", {"changes": ", ".join(failed)}


def post_statistics_lines(i18n, message, *, channel=False):
    """Views, forwards and comments of a message, from its interaction_info.
    A channel post says its views and forwards even when 0; elsewhere only
    what happened is said. Comments only exist with a discussion group."""
    info = (message or {}).get("interaction_info") or {}
    if not info:
        return []
    lines = []
    for key, field in (("telegram_post_views", "view_count"), ("telegram_post_forwards", "forward_count")):
        count = info.get(field)
        if type(count) is int and (count > 0 or channel and count == 0):
            lines.append(i18n.t(key).format(count=count))
    replies = info.get("reply_info")
    if replies:
        count = replies.get("reply_count")
        if type(count) is int and (count > 0 or channel):
            lines.append(i18n.t("telegram_post_comments" if channel else "community_comments_count")
                         .format(count=max(0, count)))
    return lines
