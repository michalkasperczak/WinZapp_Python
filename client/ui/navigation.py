from ui.shortcut_bindings import set_shortcut_label
import os
import sys
import wx
from core.conversation_view import ARCHIVED, MAIN
from main_window.combined_chats import return_to_combined_chats
from main_window.content_panels import (
    COMBINED_CHATS_COMMAND, TELEGRAM_COMMAND, alt1_opens_combined_chats, service_navigation_rows,
)
from traceback import format_exc
from core.sound_system import SoundSystem
from telegram.panel_unavailable_keys import refuse_chat_command
from ui.conversations import ConversationsPanel
from ui.shortcut_bindings import command_key_event, event_chord, navigation_shortcut_label


class NavigationPanel(wx.Panel):
    def __init__(self, main_window, parent):
        super().__init__(parent)

        self.main_window = main_window
        self.parent = parent

        self.init_UI()

    def init_UI(self):
        sizer = wx.BoxSizer(wx.VERTICAL)

        self.nav_label = wx.StaticText(self, label=self.main_window.i18n.t("main_nav"))
        sizer.Add(self.nav_label, 0, wx.LEFT | wx.TOP, 5)

        self.nav_list = wx.ListCtrl(self, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.nav_list.InsertColumn(0, self.main_window.i18n.t("main_nav"), width=180)

        self._nav_keys = []
        self.rebuild_items()

        self.nav_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self.on_nav_item_selected)
        self.nav_list.Bind(wx.EVT_CHAR_HOOK, self._on_nav_char_hook)
        self.nav_list.Bind(wx.EVT_KEY_DOWN, self._on_nav_key_down)
        self.nav_list.Bind(wx.EVT_SET_FOCUS, self._on_nav_list_focus)
        self.nav_list.Focus(0)
        self.nav_list.Select(0)
        sizer.Add(self.nav_list, 1, wx.EXPAND | wx.ALL, 5)

        self.SetSizer(sizer)

    def refresh_labels(self):
        """Update all translatable labels after a language change."""
        i18n = self.main_window.i18n
        set_shortcut_label(self, self.nav_label, 'main.ID_ALT_NAV', i18n.t("main_nav"))
        col = wx.ListItem()
        col.SetText(i18n.t("main_nav"))
        self.nav_list.SetColumn(0, col)
        self.rebuild_items()

    def rebuild_items(self):
        """Show the destinations for the visible conversation service."""
        previous_key = None
        focused = self.nav_list.GetFocusedItem()
        if 0 <= focused < len(getattr(self, "_nav_keys", [])):
            previous_key = self._nav_keys[focused]

        keys = ["conversations", "archived"]
        if getattr(
            self.main_window, "chat_lock_navigation_visible", lambda: False
        )():
            keys.append("locked")
        keys.extend(["status", "calls", "communities", "channels", "contacts", "starred", "settings"])
        i18n = self.main_window.i18n
        labels = {
            "conversations": f"{i18n.t('conversations')} alt+1",
            "archived": i18n.t("archived_chats_nav"),
            "locked": i18n.t("locked_chats_nav"),
            "status": i18n.t("status_nav"),
            "calls": i18n.t("calls_nav"),
            "contacts": i18n.t("contacts_nav"),
            "communities": i18n.t("communities_nav"),
            "channels": i18n.t("channels_nav"),
            "starred": i18n.t("starred_nav"),
            "settings": f"{i18n.t('settings')} {i18n.t('settings_shortcut')}",
        }
        service_rows = service_navigation_rows(self.main_window)
        self.shows_service_rows = bool(service_rows)
        labels = service_rows or {
            key: navigation_shortcut_label(self.main_window, key, labels[key]) for key in keys
        }
        keys = list(labels)
        if keys == getattr(self, "_nav_keys", []) and all(
            self.nav_list.GetItemText(i) == labels[key] for i, key in enumerate(keys)
        ):
            return
        self.nav_list.Freeze()
        try:
            self.nav_list.DeleteAllItems()
            for key in keys:
                self.nav_list.Append((labels[key],))
        finally:
            self.nav_list.Thaw()
        self._nav_keys = keys
        self.refresh_archived_label()
        target = keys.index(previous_key) if previous_key in keys else 0
        if keys:
            self.nav_list.Focus(target)
            self.nav_list.Select(target)

    def refresh_archived_label(self):
        """Update the "Conversas arquivadas" nav item to reflect how many
        archived conversations currently have unread messages.

        Archived chats are deliberately excluded from the window-title
        unread count (see MainWindow._update_title()) — this is where that
        count surfaces instead, so it is not simply hidden information.
        """
        if "archived" not in getattr(self, "_nav_keys", []):
            return
        i18n = self.main_window.i18n
        count = self.main_window.get_archived_unread_count()
        if count <= 0:
            label = i18n.t("archived_chats_nav")
        elif count == 1:
            label = i18n.t("archived_chats_nav_unread_singular")
        else:
            label = i18n.t("archived_chats_nav_unread_plural").format(count=count)
        label = navigation_shortcut_label(self.main_window, 'archived', label)
        index = self._nav_keys.index("archived")
        if self.nav_list.GetItemText(index) != label:
            self.nav_list.SetItemText(index, label)

    def _on_nav_list_focus(self, event):
        # The WhatsApp chat may have been opened from All conversations
        # while focus was in the content pane.
        self.rebuild_items()
        event.Skip()

    def _on_nav_char_hook(self, event):
        """Beside Telegram or All conversations, a chat's command says that it
        does nothing here rather than open a menu of the window."""
        window = self.main_window
        if service_navigation_rows(window) is None or not refuse_chat_command(window, event_chord(event), "", "chats"):
            event.Skip()

    def _on_nav_key_down(self, event):
        if event_chord(event) == (wx.ACCEL_CTRL, wx.WXK_F1):
            rows = service_navigation_rows(self.main_window)
            if rows is not None or alt1_opens_combined_chats(self.main_window):
                self.rebuild_items()
                labels = [self.nav_list.GetItemText(i) for i in range(len(self._nav_keys))]
                title = self.main_window.i18n.t("main_nav").replace("&", "")
                wx.MessageBox("\n".join(labels), title, wx.OK, self)
                return
        event = command_key_event(self, 'navigation', event)
        if event.GetKeyCode() == wx.WXK_SPACE:
            idx = self.nav_list.GetFocusedItem()
            if idx >= 0:
                self.nav_list.Select(idx)
                class _E:
                    def GetIndex(self): return idx
                self.on_nav_item_selected(_E())
        else:
            event.Skip()

    def on_nav_item_selected(self, event):
        index = event.GetIndex()
        mw = self.main_window
        if index < 0 or index >= len(self._nav_keys):
            return
        key = self._nav_keys[index]

        if key == "combined_chats":
            COMBINED_CHATS_COMMAND.execute(mw)
            return
        if key == "conversations" and return_to_combined_chats(mw):
            return
        if key == "telegram":
            TELEGRAM_COMMAND.execute(mw)
            return
        if key == "whatsapp":
            mw._show_whatsapp_chats()
            return
        if key.startswith("telegram:"):
            if TELEGRAM_COMMAND.active(mw):
                mw.telegram_panel.run_navigation_row(key.removeprefix("telegram:"))
            return

        if key == "settings":
            mw.open_settings()
            return

        if key == "locked":
            mw.show_locked_chats_panel()
            return

        if key == "contacts":
            # a panel, as Communities (main_window/content_panels.py)
            from main_window.content_panels import show_contacts
            show_contacts(mw)
            return

        if key == "communities":
            # a panel, the same switch as Alt+8 (main_window/content_panels.py)
            from main_window.content_panels import show_communities
            show_communities(mw)
            return

        if key == "channels":
            from main_window.content_panels import show_channels
            show_channels(mw)
            return

        if key == "starred":
            from ui.dialogs.starred_messages import show_starred_messages
            show_starred_messages(mw, mw)
            return

        lock_vault = getattr(mw, "lock_chat_vault", None)
        if lock_vault is not None:
            lock_vault(silent=True, show_conversations=False)

        # Read before the panels are hidden: choosing the chat panel that is
        # already on screen switches nothing, so its open conversation stays.
        staying = mw.conversations_panel._detail_on_screen()

        # Hide all content panels, show the right one
        mw.conversations_panel.Hide()
        if hasattr(mw, "archived_conversations_panel"):
            mw.archived_conversations_panel.Hide()
        if hasattr(mw, "locked_conversations_panel"):
            mw.locked_conversations_panel.Hide()
        from main_window.content_panels import hide_side_panels
        hide_side_panels(mw)

        if key == "conversations":
            # Brings the chat list back (an archived chat's detail pane hid
            # it) and hides any conversation that belongs to another panel.
            mw.conversations_panel.show_chat_panel(MAIN, focus=False, keep=staying)
            mw.conversations_panel.conversations_list.SetFocus()
            if (mw.conversations_panel.conversations_list.GetFocusedItem() != -1
                    and mw.conversations_panel.conversations_list.GetItemCount() > 0):
                mw.output(
                    mw.conversations_panel.conversations_list.GetItemText(
                        mw.conversations_panel.conversations_list.GetFocusedItem()
                    ),
                    interrupt=True,
                )
        elif key == "archived" and hasattr(mw, "archived_conversations_panel"):
            mw.conversations_panel.show_chat_panel(ARCHIVED, keep=staying)
        elif key == "status" and hasattr(mw, "status_panel"):
            mw.status_panel.Show()
            mw.content_panel.Layout()
            mw.status_panel._add_status_btn.SetFocus()
            mw.status_panel.on_show()
        elif key == "calls" and hasattr(mw, "calls_panel"):
            mw.calls_panel.Show()
            mw.content_panel.Layout()
            mw.calls_panel.on_show()
