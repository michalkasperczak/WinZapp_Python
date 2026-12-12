"""The news that someone reacted to one of your Telegram messages.

WhatsApp's guards and words (main_window/message_events.py,
_maybe_notify_reaction): the setting "Notify reactions to your messages",
your own reactions never, muted and archived chats as WhatsApp treats them,
WhatsApp's reaction sound, and in front of the user "Anna: reacted with 👍
to: Who's in tomorrow?". Like a Telegram message, it also goes through the
burst limit, and in the background it is the sound alone, unless background
notifications are off or Do Not Disturb is on. TDLib has no notification for
reactions, so the panel builds this from updateMessageUnreadReactions.
"""

from __future__ import annotations

from core.notification_burst import TELEGRAM_LIMITER, notification_allowed
from core.quiet_hours import is_quiet_hours_active

from .models import message_from_td
from .presentation import message_body, reactor_name
from .reactions import USER

#: As much of the reacted message as WhatsApp quotes.
QUOTE_LIMIT = 120


def window_in_front(window) -> bool:
    return (not getattr(window, "_window_hidden", False) and window.IsShown()
            and not window.IsIconized() and window.IsActive())


def chat_in_view(panel, chat) -> bool:
    current = panel._current_chat
    return bool(current is not None and current.key.chat_id == chat.key.chat_id
                and panel.IsShownOnScreen() and panel.messages_pane.IsShown())


def archive_in_view(panel) -> bool:
    return bool(panel.IsShownOnScreen() and panel.chats_pane.IsShown() and panel._open_list == "archive")


def heard_while_muted_or_archived(panel, chat, in_front) -> bool:
    """WhatsApp's rule: a muted chat stays silent unless the setting lets it
    speak while open; an archived one speaks only in front of the user, while
    it is open or the archive is on screen."""
    general = (getattr(panel.main_window, "settings", None) or {}).get("general", {})
    if getattr(chat, "is_muted", False) and general.get("keep_muted_chats_silent_when_open", True):
        return False
    is_open = in_front and chat_in_view(panel, chat)
    if getattr(chat, "is_muted", False) and not is_open:
        return False
    return not getattr(chat, "archived", False) or is_open or (in_front and archive_in_view(panel))


def announce_reactions(panel, chat, message_id, entries, message=None, *, speak=True) -> bool:
    """*entries*: the new (emoji, sender) pairs. *message*: the reacted
    message when the panel has it loaded; otherwise TDLib is asked for it.
    *speak*: False while the message is the focused row, which the screen
    reader reads again by itself. Return whether anything was played."""
    from core.notification_manager import reaction_notifications_enabled

    window = panel.main_window
    service = panel._service
    if service is None or chat is None or chat.is_channel or getattr(chat, "is_blocked", False):
        return False
    if not reaction_notifications_enabled(getattr(window, "settings", None)):
        return False
    own_user_id = getattr(service, "own_user_id", None)
    entries = [(emoji, key) for emoji, key in entries if own_user_id is None or key != (USER, own_user_id)]
    if not entries:
        return False
    in_front = window_in_front(window)
    if ((getattr(chat, "is_muted", False) or getattr(chat, "archived", False))
            and not heard_while_muted_or_archived(panel, chat, in_front)):
        return False
    if not in_front and (is_quiet_hours_active() or not window.settings.get("general", {}).get(
            "notifications_enabled", True)):
        return False
    if not notification_allowed(window, TELEGRAM_LIMITER):
        return False
    if not in_front:
        window.reaction_received_sound.play()
        return True
    if not speak:
        window.reaction_received_sound.play()
        return True
    if message is not None:
        speak_reactions(panel, chat, entries, message)
        return True

    def found(raw):
        reacted = message_from_td(raw, panel.account_id) if raw.get("id") == message_id else None
        speak_reactions(panel, chat, entries, reacted)

    future = service.message_action(chat.key, message_id, "getMessage")
    panel._after_operation(future, found, failed=None, fallback=lambda: speak_reactions(panel, chat, entries, None))
    return True


def reaction_lines(panel, chat, entries, message) -> list[str]:
    """One "title: body" line per reaction, as WhatsApp speaks it."""
    t = panel.i18n.t
    quote = message_body(panel, message, chat=chat)[:QUOTE_LIMIT] if message is not None else ""
    title = chat.title.strip() or t("telegram_unnamed_chat")
    lines = []
    for emoji, key in entries:
        name = reactor_name(panel._service, key)
        if chat.is_group:
            who = t("notif_in_group").format(participant=name or t("unnamed_participant"), group=title)
        else:
            who = name or title
        body = (t("notif_reaction_to_own").format(emoji=emoji, text=quote) if quote
                else t("notif_reaction").format(emoji=emoji))
        lines.append(f"{who}: {body}")
    return lines


def speak_reactions(panel, chat, entries, message):
    window = panel.main_window
    window.reaction_received_sound.play()
    for line in reaction_lines(panel, chat, entries, message):
        window.output(line)
