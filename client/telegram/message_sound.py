"""The sound of a new Telegram message.

The same three cases as WhatsApp's (main_window/message_events.py), each with
its own Sound Events entry so the two messengers can be told apart by ear:
the chat that is open, another chat while the window is in front, and the
window in the background. Telegram decides which messages notify at all
(muted chats, silent messages); this only picks the sound.
"""

from core.foreground_sound import CHOICE_NOTIFICATION, SCOPE_ACTIVE, SCOPE_OTHER, foreground_sound_choice
from core.notification_burst import notification_allowed
from core.quiet_hours import is_quiet_hours_active


def play_message_sound(panel, data) -> None:
    """`data`: the chat_id and, in a forum, the topic_id of the new message."""
    window = panel.main_window
    # A reply that arrives as several messages, or a reconnect, sounds for its first few only.
    if not notification_allowed(window):
        return
    in_front = (not getattr(window, "_window_hidden", False) and window.IsShown()
                and not window.IsIconized() and window.IsActive())
    if not in_front:
        if not is_quiet_hours_active():
            window.telegram_message_background_sound.play()
        return
    scope = (SCOPE_ACTIVE if _is_open(panel._current_chat, data or {})
             and panel.messages_pane.IsShownOnScreen() else SCOPE_OTHER)
    if foreground_sound_choice(window.settings, scope) == CHOICE_NOTIFICATION:
        window.telegram_message_background_sound.play()
    elif scope == SCOPE_ACTIVE:
        window.telegram_message_current_sound.play()
    else:
        window.telegram_message_foreground_sound.play()


def _is_open(chat, data) -> bool:
    """The message is in the open chat, and in a forum in its open topic,
    as the panel decides for the message itself."""
    if chat is None or chat.key.chat_id != data.get("chat_id"):
        return False
    return chat.key.topic_id == (data.get("topic_id") or (1 if chat.is_forum else None))
