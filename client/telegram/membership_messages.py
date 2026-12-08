"""Decode and name membership service messages from Telegram."""

GROUP_JOIN = frozenset(("messageChatAddMembers", "messageChatJoinByLink", "messageChatJoinByRequest",
                        "messageChatJoinFromCommunity"))
GROUP_LEAVE = "messageChatDeleteMember"
GROUP_OWNER_LEFT = "messageChatOwnerLeft"
CONTACT_REGISTERED = "messageContactRegistered"
MEMBERSHIP_MESSAGES = GROUP_JOIN | {GROUP_LEAVE, GROUP_OWNER_LEFT, CONTACT_REGISTERED}


def is_membership_message(message, chat):
    return message.kind in MEMBERSHIP_MESSAGES and (
        message.kind != GROUP_OWNER_LEFT or bool(chat and chat.is_group))


def membership_user_ids(raw):
    content = raw.get("content") or {}
    kind = content.get("@type")
    if kind == "messageChatAddMembers":
        values = content.get("member_user_ids") or ()
        if not isinstance(values, (tuple, list)):
            return ()
    elif kind == GROUP_LEAVE:
        values = (content.get("user_id"),)
    elif kind in MEMBERSHIP_MESSAGES:
        sender = raw.get("sender_id") or {}
        values = (sender.get("user_id"),) if sender.get("@type") == "messageSenderUser" else ()
    else:
        return ()
    return tuple(dict.fromkeys(value for value in values if type(value) is int and value > 0))


def membership_text(i18n, message, user_name, contact_name=""):
    unknown = i18n.t("telegram_membership_unknown_user")
    users = message.membership_user_ids
    names = tuple(user_name(user_id) for user_id in users)
    name = (names[0] if names else "") or contact_name
    subject = i18n.t("telegram_membership_named_user").format(name=name) if name else unknown
    if message.kind == CONTACT_REGISTERED:
        return i18n.t("telegram_contact_joined_telegram").format(name=subject)
    if message.kind == GROUP_OWNER_LEFT:
        return i18n.t("telegram_member_left_group").format(name=subject)
    if message.kind == GROUP_LEAVE:
        if users and not message.sender_is_chat and message.sender_id == users[0]:
            return i18n.t("telegram_member_left_group").format(name=subject)
        if message.sender_id is None:
            return i18n.t("telegram_member_no_longer_in_group").format(name=name or unknown)
        return i18n.t("telegram_member_removed_group").format(name=name or unknown)
    if len(names) > 1:
        return i18n.t("telegram_members_joined_group").format(names=", ".join(name or unknown for name in names))
    return i18n.t("telegram_member_joined_group").format(name=subject)
