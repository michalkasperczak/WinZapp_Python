"""What Telegram's less common messages are called, and what they say. No wx.

Each is a string of the catalogue and, after it, a detail that needs no
translating: a name, an amount, a number. presentation.py says it."""

from __future__ import annotations

from .rich_text import DONE

_WHOLE_CURRENCIES = frozenset(("CLP", "ISK", "JPY", "KRW", "PYG", "UGX", "VND"))
_DAY = 24 * 60 * 60


def _dict(content, field):
    return content.get(field) or {}


def _text(value):
    return str((value.get("text") if isinstance(value, dict) else value) or "")


def _stars(count):
    return f"{count} Telegram Stars" if count else ""


def _amount(content):
    currency, amount = content.get("currency") or "", content.get("total_amount") or 0
    if not amount:
        return ""
    if currency == "XTR":
        return _stars(amount)
    return f"{amount} {currency}" if currency in _WHOLE_CURRENCIES else f"{amount / 100:.2f} {currency}"


def _prize(content):
    return _stars(_dict(content, "prize").get("star_count")) or "Telegram Premium"


def _join(*parts):
    return ", ".join(part for part in map(str, parts) if part)


def _upgraded_gift(content):
    gift = _dict(content, "gift")
    return f"{gift['title']} {gift.get('number') or ''}".strip() if gift.get("title") else ""


def _person(user):
    return " ".join(filter(None, (user.get("first_name"), user.get("last_name")))) or user.get("username") or ""


def _days(content):
    seconds = content.get("message_auto_delete_time") or 0
    return f"{seconds / _DAY:g}" if seconds else ""


def _dice(content):
    # What a slot machine shows is not a number.
    emoji, value = content.get("emoji") or "", content.get("value") or ""
    return emoji if emoji == "\N{SLOT MACHINE}" else f"{emoji} {value}".strip()


#: {kind: (string, or a function of the content that picks one; a function of the content for the detail)}
_KINDS = {
    "messageLiveLocation": (lambda c: "telegram_live_location" if c.get("expires_in", 1)
                            else "telegram_live_location_ended", None),
    "messageStory": ("telegram_story", None),
    "messageGame": ("telegram_game", lambda c: _dict(c, "game").get("title")),
    "messageGameScore": ("telegram_game_score", lambda c: c.get("score")),
    "messageDice": ("telegram_dice", _dice),
    "messageStakeDice": ("telegram_dice", _dice),
    "messageChecklist": ("telegram_checklist", None),
    "messageChecklistTasksDone": ("telegram_checklist_changed", None),
    "messageChecklistTasksAdded": ("telegram_checklist_added", lambda c: _join(
        *(_text(task.get("text")) for task in c.get("tasks") or ()))),
    "messageInvoice": ("telegram_invoice", lambda c: _join(_dict(c, "product_info").get("title") or "", _amount(c))),
    "messagePaidMedia": ("telegram_paid_media", lambda c: _stars(c.get("star_count"))),
    "messagePaymentSuccessful": ("telegram_payment", lambda c: _join(_amount(c), c.get("invoice_name") or "")),
    "messagePaymentSuccessfulBot": ("telegram_payment", _amount),
    "messageTonWalletTransfer": ("telegram_payment", lambda c: c.get("comment")),
    "messagePaymentRefunded": ("telegram_payment_refunded", _amount),
    "messagePaidMessagesRefunded": ("telegram_payment_refunded", lambda c: _stars(c.get("star_count"))),
    "messagePaidMessagePriceChanged": ("telegram_price_changed", lambda c: _stars(c.get("paid_message_star_count"))),
    "messageDirectMessagePriceChanged": ("telegram_price_changed", lambda c: _stars(c.get("paid_message_star_count"))),
    "messageGift": ("telegram_gift", lambda c: _text(c.get("text"))),
    "messageUpgradedGift": ("telegram_gift", lambda c: _join(_upgraded_gift(c), _text(c.get("text")))),
    "messageRefundedUpgradedGift": ("telegram_gift", None),
    "messageUpgradedGiftPurchaseOffer": ("telegram_gift", _upgraded_gift),
    "messageUpgradedGiftPurchaseOfferRejected": ("telegram_gift", _upgraded_gift),
    "messageUpgradedGiftOnChainPurchaseOffer": ("telegram_gift", _upgraded_gift),
    "messageGiftedPremium": ("telegram_gift", lambda c: _join("Telegram Premium", _text(c.get("text")))),
    "messagePremiumGiftCode": ("telegram_gift", lambda c: _join("Telegram Premium", _text(c.get("text")))),
    "messageGiftedStars": ("telegram_gift", lambda c: _stars(c.get("star_count"))),
    "messageGiveawayPrizeStars": ("telegram_gift", lambda c: _stars(c.get("star_count"))),
    "messageGiftedGrams": ("telegram_gift", None),
    "messageGiveawayCreated": ("telegram_giveaway", lambda c: _stars(c.get("star_count"))),
    "messageGiveaway": ("telegram_giveaway", lambda c: _join(
        _prize(c), _dict(c, "parameters").get("prize_description") or "")),
    "messageGiveawayCompleted": ("telegram_giveaway_ended", None),
    "messageGiveawayWinners": ("telegram_giveaway_ended", lambda c: _join(_prize(c), c.get("prize_description") or "")),
    "messageVideoChatStarted": ("telegram_video_chat_started", None),
    "messageVideoChatEnded": ("telegram_video_chat_ended", None),
    "messageVideoChatScheduled": ("telegram_video_chat_scheduled", lambda c: c.get("start_date")),
    "messageInviteVideoChatParticipants": ("telegram_video_chat_invitation", None),
    "messageBasicGroupChatCreate": ("telegram_chat_created", lambda c: c.get("title")),
    "messageSupergroupChatCreate": ("telegram_chat_created", lambda c: c.get("title")),
    "messageChatChangeTitle": ("telegram_chat_renamed", lambda c: c.get("title")),
    "messageChatChangePhoto": ("telegram_chat_photo_changed", None),
    "messageChatDeletePhoto": ("telegram_chat_photo_removed", None),
    "messageChatOwnerChanged": ("telegram_chat_owner_changed", None),
    "messageChatUpgradeTo": ("telegram_chat_upgraded", None),
    "messageChatUpgradeFrom": ("telegram_chat_upgraded", None),
    "messageChatHasProtectedContentToggled": (
        lambda c: "telegram_chat_protected" if c.get("new_has_protected_content") else "telegram_chat_unprotected", None),
    "messageChatHasProtectedContentDisableRequested": ("telegram_chat_unprotect_request", None),
    "messageChatSetBackground": ("telegram_chat_background_changed", None),
    "messageChatSetTheme": ("telegram_chat_theme_changed", lambda c: _dict(c, "theme").get("name")),
    "messageChatSetMessageAutoDeleteTime": (
        lambda c: "telegram_auto_delete_on" if c.get("message_auto_delete_time") else "telegram_auto_delete_off", _days),
    "messageChatBoost": ("telegram_chat_boosted", lambda c: c["boost_count"] if c.get("boost_count", 0) > 1 else ""),
    "messageForumTopicIsHiddenToggled": (
        lambda c: "telegram_topic_hidden" if c.get("is_hidden") else "telegram_topic_shown", None),
    "messageChatAddedToCommunity": ("telegram_community_added", None),
    "messageChatRemovedFromCommunity": ("telegram_community_removed", None),
    "messageManagedBotCreated": ("telegram_bot_created", None),
    "messageBotInvite": ("telegram_bot_invitation", None),
    "messageScreenshotTaken": ("telegram_screenshot", None),
    "messageSuggestProfilePhoto": ("telegram_photo_suggested", None),
    "messageSuggestBirthdate": ("telegram_birthdate_suggested", lambda c: ".".join(
        str(part) for field in ("day", "month", "year") if (part := _dict(c, "birthdate").get(field)))),
    "messagePollOptionAdded": ("telegram_poll_option_added", lambda c: _text(c.get("text"))),
    "messagePollOptionDeleted": ("telegram_poll_option_deleted", lambda c: _text(c.get("text"))),
    "messageUsersShared": ("telegram_shared_with_bot", lambda c: _join(*map(_person, c.get("users") or ()))),
    "messageChatShared": ("telegram_shared_with_bot", lambda c: _dict(c, "chat").get("title")),
    "messageWebAppDataSent": ("telegram_shared_with_bot", lambda c: c.get("button_text")),
    "messagePassportDataSent": ("telegram_shared_with_bot", None),
    "messageProximityAlertTriggered": ("telegram_proximity", lambda c: f"{c.get('distance') or 0} m"),
    "messageSuggestedPostApproved": ("telegram_post_approved", None),
    "messageSuggestedPostDeclined": ("telegram_post_declined", lambda c: c.get("comment")),
    "messageSuggestedPostApprovalFailed": ("telegram_post_declined", None),
    "messageSuggestedPostPaid": ("telegram_payment", None),
    "messageSuggestedPostRefunded": ("telegram_payment_refunded", None),
}


def message_name(content) -> tuple[str, str]:
    """The string that names the message, and its detail; ("", "") for a kind
    with a wording of its own (presentation.py)."""
    name, detail = _KINDS.get(content.get("@type"), ("", None))
    return name(content) if callable(name) else name, str((detail(content) if detail else "") or "")


def checklist_text(content) -> str:
    """The name of a checklist and its tasks, a line each."""
    checklist = _dict(content, "list")
    tasks = (f"{DONE} {_text(task.get('text'))}" if task.get("completed_by") else _text(task.get("text"))
             for task in checklist.get("tasks") or ())
    return "\n".join(filter(None, (_text(checklist.get("title")), *tasks)))
