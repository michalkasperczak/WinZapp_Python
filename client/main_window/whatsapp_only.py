"""Window-wide commands that only concern WhatsApp.

The menu bar and the window's own keys work whatever is on screen. While
Telegram or the shared list is there, a command acting on the hidden WhatsApp
session does nothing but say where to use it.
"""

from main_window.content_panels import COMBINED_CHATS_COMMAND, TELEGRAM_COMMAND


def outside_whatsapp(window) -> bool:
    """Telegram or the shared list is on screen."""
    return TELEGRAM_COMMAND.active(window) or COMBINED_CHATS_COMMAND.active(window)


def refuse_outside_whatsapp(window) -> bool:
    """Outside the WhatsApp session, say where the command belongs and return True."""
    if not outside_whatsapp(window):
        return False
    window.output(window.i18n.t("whatsapp_only_command"), interrupt=True)
    return True


def whatsapp_only(window, handler):
    """*handler* of a menu-bar item, and so of its key, for WhatsApp's session alone."""
    def run(event=None):
        if not refuse_outside_whatsapp(window):
            handler(event)
    return run
