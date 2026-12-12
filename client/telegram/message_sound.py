"""The sound of a new Telegram message.

The same three cases as WhatsApp's (main_window/message_events.py), each with
its own Sound Events entry so the two messengers can be told apart by ear:
the chat that is open, another chat while the window is in front, and the
window in the background. message_notice.py decides which messages sound.
"""

from core.foreground_sound import CHOICE_NOTIFICATION, SCOPE_ACTIVE, foreground_sound_choice


def play_foreground_sound(window, scope) -> None:
    """*scope*: SCOPE_ACTIVE for the open chat, SCOPE_OTHER for any other."""
    if foreground_sound_choice(window.settings, scope) == CHOICE_NOTIFICATION:
        window.telegram_message_background_sound.play()
    elif scope == SCOPE_ACTIVE:
        window.telegram_message_current_sound.play()
    else:
        window.telegram_message_foreground_sound.play()
