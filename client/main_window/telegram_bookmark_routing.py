"""Keep permanent bookmark hotkeys in the provider the user is working in."""


def telegram_bookmark_target(window):
    combined = getattr(window, "combined_chats_panel", None)
    if combined is not None and combined.IsShownOnScreen():
        row = combined.selected()
        if row is None or row.key.account_id != window.account_id:
            return None, None, combined
        return row.key.provider, combined.sources.telegram if row.key.provider == "telegram" else None, combined
    telegram = getattr(window, "telegram_panel", None)
    if telegram is not None and telegram.IsShownOnScreen():
        return "telegram", telegram, None
    return "whatsapp", None, None
