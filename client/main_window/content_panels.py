"""The content panels that are not chat lists: Status, Calls, Communities,
Channels, Contacts and Telegram. One content panel is on screen at a time.

Every place that puts a chat list (or a conversation) on screen hides these
first; it used to name Status and Calls one by one in eight places, and a
panel missing from one of them stayed on screen under the conversation.
`hide_side_panels()` is that list, kept here once. `show_side_panel()` is
the switch Alt+8, Alt+9 and the navigation list make to Communities and
Channels: the same as Alt+6 makes to Calls.
"""

from dataclasses import dataclass
import logging


@dataclass(frozen=True, slots=True)
class SidePanelCommand:
    navigation_key: str
    panel_name: str
    label_key: str
    help_key: str
    fixed_shortcut: str = ""

    def available(self, window):
        return getattr(window, self.panel_name, None) is not None

    def active(self, window):
        panel = getattr(window, self.panel_name, None)
        return bool(panel is not None and getattr(panel, "IsShownOnScreen", lambda: False)())

    def selected(self, window):
        """The panel is the one the window shows, also while the window itself
        is hidden in the tray (active() is False then)."""
        panel = getattr(window, self.panel_name, None)
        shown = getattr(panel, "IsShown", None) or getattr(panel, "IsShownOnScreen", None)
        return bool(shown is not None and shown())

    def shortcut_id(self, window):
        if self.fixed_shortcut:
            return self.fixed_shortcut if self.available(window) else None
        slots = getattr(window, "_account_hotkey_slots", None)
        if self.available(window) and slots is not None:
            slot = next((digit for digit in range(1, 10) if digit not in slots), None)
            if slot is not None:
                return f"main.account[{slot}]"
        return None

    def menu_label(self, window):
        from ui.shortcut_bindings import popup_item_label

        label = window.i18n.t(self.label_key)
        shortcut = self.shortcut_id(window)
        return popup_item_label(window, label, shortcut) if shortcut else label

    def help_label(self, window):
        label, _, shortcut = self.menu_label(window).partition("\t")
        return f"{label} ({shortcut})" if shortcut else label

    def add_accounts_item(self, window, menu, item_id, separator=True):
        if not self.available(window):
            return None
        if separator:
            menu.AppendSeparator()
        return menu.Append(item_id, self.menu_label(window))

    def execute(self, window):
        panel = getattr(window, self.panel_name, None)
        if self.active(window):
            panel.restore_focus()
            return panel
        if panel is not None and not getattr(panel, "can_show", lambda: True)():
            return None
        panel = show_side_panel(window, self.panel_name)
        if panel is not None:
            panel.on_show()
        return panel


TELEGRAM_COMMAND = SidePanelCommand(
    "telegram", "telegram_panel", "telegram_nav", "telegram_help_entry")
COMBINED_CHATS_COMMAND = SidePanelCommand(
    "combined_chats", "combined_chats_panel", "combined_chats", "combined_chats_help", "main.combined_chats")
SERVICE_NAVIGATION_PANELS = (TELEGRAM_COMMAND, COMBINED_CHATS_COMMAND)


def alt1_opens_combined_chats(window):
    if COMBINED_CHATS_COMMAND.selected(window):
        return True
    if TELEGRAM_COMMAND.selected(window):
        return False
    panel = getattr(window, "combined_chats_panel", None)
    return bool(getattr(panel, "owns_open_conversation", lambda: False)())


def service_navigation_rows(window):
    """The destinations available from the active Telegram or shared view."""
    from ui.shortcut_bindings import navigation_shortcut_label

    t = window.i18n.t
    if COMBINED_CHATS_COMMAND.selected(window):
        rows = {"combined_chats": navigation_shortcut_label(window, "conversations", t("combined_chats"))}
        if TELEGRAM_COMMAND.available(window):
            rows["telegram"] = TELEGRAM_COMMAND.help_label(window)
    elif TELEGRAM_COMMAND.selected(window):
        return {f"telegram:{name}": label
                for name, label in window.telegram_panel.navigation_row_labels().items()}
    else:
        return None
    rows["whatsapp"] = "WhatsApp"
    rows["settings"] = navigation_shortcut_label(window, "settings", f"{t('settings')} {t('settings_shortcut')}")
    return rows


ACCOUNT_NAVIGATION_SHORTCUTS = frozenset((
    "main.ID_ALT_4", "main.ID_ALT_5", "main.ID_ALT_6", "main.ID_ALT_7",
    "main.ID_COMMUNITIES", "main.ID_CHANNELS", "main.ID_STARRED",
))


#: attribute names on the main window, in the content sizer's order
SIDE_PANELS = ("status_panel", "calls_panel", "communities_panel", "channels_panel",
               "contacts_panel", "telegram_panel", "combined_chats_panel")
#: the chat lists, which show_chat_panel() switches between
CHAT_LIST_PANELS = ("archived_conversations_panel", "locked_conversations_panel")


def side_panels(mw):
    """The side panels this window has, in order."""
    return [panel for panel in (getattr(mw, name, None) for name in SIDE_PANELS)
            if panel is not None]


def hide_side_panels(mw, keep=None):
    """Hide every side panel but *keep*."""
    to_service = keep is not None and any(
        keep is getattr(mw, command.panel_name, None) for command in SERVICE_NAVIGATION_PANELS)
    for panel in side_panels(mw):
        if panel is not keep:
            panel.Hide()
            on_hide = getattr(panel, "on_hide", None)
            if on_hide is not None:
                on_hide()
    if not to_service:
        restore_whatsapp_navigation(mw)


def restore_whatsapp_navigation(mw):
    """Give the navigation list WhatsApp's own rows back once the Telegram or
    shared view is hidden. Asks the list what it shows, not the screen: the
    view may already be hidden, or the whole window may be in the tray."""
    navigation = getattr(mw, "navigation_panel", None)
    if getattr(navigation, "shows_service_rows", False) is True:
        navigation.rebuild_items()


def refresh_navigation_labels(mw):
    navigation = getattr(mw, "navigation_panel", None)
    if navigation is not None:
        navigation.rebuild_items()


def show_side_panel(mw, name):
    """Make the side panel *name* the one on screen and return it (None when
    the window has none): the locked chats lock again, an open conversation
    closes as a panel switch closes it (its typing and presence stop), and
    every other panel hides. The caller calls its on_show()."""
    panel = getattr(mw, name, None)
    if panel is None:
        return None
    lock = getattr(mw, "lock_chat_vault", None)
    if lock is not None:
        lock(silent=True, show_conversations=False)
    conversations = mw.conversations_panel
    if conversations.conversation is not None:
        conversations.close_conversation_for_panel_switch()
        # left for a panel, not with Esc: nothing comes back to Channels later
        mw._channel_opened_from_window = ""
    conversations.Hide()
    for other in CHAT_LIST_PANELS:
        chat_list = getattr(mw, other, None)
        if chat_list is not None:
            chat_list.Hide()
    hide_side_panels(mw, keep=panel)
    panel.Show()
    mw.content_panel.Layout()
    if any(name == command.panel_name for command in SERVICE_NAVIGATION_PANELS):
        refresh_navigation_labels(mw)
    return panel


def show_contacts(mw):
    """The navigation list's Contacts (issue #770)."""
    panel = show_side_panel(mw, "contacts_panel")
    if panel is not None:
        panel.on_show()
    return panel


def close_telegram(window):
    panel = getattr(window, "telegram_panel", None)
    if panel is not None:
        try:
            panel.close()
        except Exception:
            logging.exception("[telegram] could not close the local session")


def show_communities(mw, select=""):
    """Alt+8, the navigation list's Communities, and a community opened from
    the chat list (*select*: its jid, shown with its groups)."""
    panel = show_side_panel(mw, "communities_panel")
    if panel is not None:
        panel.on_show(select=select)
    return panel


def show_channels(mw, keep=""):
    """Alt+9, the navigation list's Channels, and Esc in a channel opened
    from there (*keep*: that channel, selected again)."""
    panel = show_side_panel(mw, "channels_panel")
    if panel is not None:
        panel.on_show(keep=keep)
    return panel
