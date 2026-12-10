"""Per-account quick-chat slots, stored without contact names."""

QUICK_CHAT_DIGITS = (*range(1, 10), 0)


def quick_chat_assignment_id(digit):
    return f"main.quick_chat_assign[{digit}]"


def quick_chat_assignment_label(i18n, digit, *, occupied=False, name=None):
    action = i18n.t("quick_chat_assign_menu").format(digit=digit)
    if name:
        name = " ".join(name.split())
    if name:
        state = i18n.t("quick_chat_slot_current").format(name=name)
    elif occupied:
        state = i18n.t("quick_chat_slot_unavailable")
    else:
        state = i18n.t("quick_chat_slot_free")
    return f"{action}. {state}"


def slots_from_settings(settings):
    slots = settings.get("quick_chats", {}) if isinstance(settings, dict) else {}
    if not isinstance(slots, dict):
        return {}
    return {str(d): jid for d in range(10)
            if isinstance((jid := slots.get(str(d))), str) and jid}
