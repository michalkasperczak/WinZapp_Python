"""The native list shown by Accounts > All conversations."""

from time import monotonic

import wx

from core.combined_chats import filter_ordered_chats, order_chats, prefix_target
from core.shortcut_catalog import UNREAD_CHAT_SHORTCUTS
from main_window.combined_chat_menus import (
    DELETE_CHAT_SHORTCUT, MUTE_LIST_SHORTCUT, PIN_CHAT_SHORTCUT, chat_command_label,
    refuse_combined_list_shortcut, run_combined_list_shortcut, show_combined_chat_menu, telegram_menu_actions,
)
from main_window.combined_chats import CombinedChatSources
from main_window.content_panels import COMBINED_CHATS_COMMAND
from telegram.list_rows import focus_row, focused_index, say_new_row
from ui.combined_chat_list import CombinedChatList
from ui.shortcut_bindings import event_chord, matches, popup_item_label
from ui.unread_navigation import move_to_unread, unread_direction, unread_help_lines


LIVE_REFRESH_MS = 150
MIN_REFRESH_INTERVAL_MS = 750
OPEN_RETRY_MS = 750
RECONCILE_MS = 5000


class CombinedChatsPanel(wx.Panel):
    def __init__(self, window, parent):
        super().__init__(parent, name="combined-conversations")
        self.window = window
        self.i18n = window.i18n
        self.sources = CombinedChatSources(window)
        self.opened_row = None
        self._selected_key = None
        self._chats = []
        self._snapshot = None
        self._ordered_chats = []
        self._rendered_query = None
        self._refresh_call = None
        self._refresh_due = 0.0
        self._last_refresh = float("-inf")
        self._menu_open = False
        self._incoming = None
        self._prefix = ""
        self._prefix_time = 0

        self.heading = wx.StaticText(self)
        self.list = CombinedChatList(self, self._row_label)
        self.search_label = wx.StaticText(self)
        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER)
        self.status = wx.StaticText(self)
        layout = wx.BoxSizer(wx.VERTICAL)
        for control in (self.heading, self.list, self.search_label, self.search, self.status):
            layout.Add(control, int(control is self.list), wx.EXPAND | wx.ALL, 4)
        self.SetSizer(layout)
        self.refresh_labels()

        self.list.Bind(wx.EVT_SIZE, self._resize_list)
        self.list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._activate)
        self.list.Bind(wx.EVT_CONTEXT_MENU, self._context_menu)
        self.list.Bind(wx.EVT_CHAR, self._jump_by_name)
        self.search.Bind(wx.EVT_TEXT, self._search_changed)
        self.search.Bind(wx.EVT_TEXT_ENTER, lambda event: self.restore_focus())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_shortcut)

    def refresh_labels(self):
        label = self.i18n.t("combined_chats")
        search = self.i18n.t("search_conversations").replace("&", "")
        self.heading.SetLabelText(label)
        self.list.set_accessible_label(label)
        self.search_label.SetLabelText(search)
        self.search.SetName(search)
        self._snapshot = None
        if self.IsShownOnScreen():
            self.refresh()

    def _resize_list(self, event):
        self.list.SetColumnWidth(0, max(1, self.list.GetClientSize().width))
        event.Skip()

    def on_show(self):
        self.restore_focus()
        wx.CallAfter(self._prepare_sources)
        self._schedule_poll(RECONCILE_MS)

    def _prepare_sources(self):
        if not self.IsBeingDeleted() and self.IsShownOnScreen():
            self.sources.prepare()
            self.sources.directory.schedule_publish()

    def can_show(self):
        if self.sources.opening_blocked():
            self.window.output(self.i18n.t("combined_chats_finish_recording"))
            return False
        return True

    def on_hide(self):
        self._incoming = None
        if (row := self.selected()) is not None:
            self._selected_key = row.key
        if self._refresh_call is not None:
            self._refresh_call.Stop()
            self._refresh_call = None

    def directory_changed(self):
        self.schedule_refresh()
        self.sources.directory.schedule_publish()

    def _can_refresh(self):
        return (not self.IsBeingDeleted() and self.IsShownOnScreen()
                and not self.window.IsIconized())

    def schedule_refresh(self):
        if self._can_refresh():
            remaining = MIN_REFRESH_INTERVAL_MS - 1000 * (monotonic() - self._last_refresh)
            self._schedule_poll(round(max(LIVE_REFRESH_MS, remaining)))

    def _schedule_poll(self, delay):
        due = monotonic() + delay / 1000
        if self._refresh_call is not None:
            if self._refresh_due <= due:
                return
            self._refresh_call.Stop()
        self._refresh_due = due
        self._refresh_call = wx.CallLater(delay, self._poll)

    def _poll(self):
        self._refresh_call = None
        if not self.IsBeingDeleted() and self.IsShown():
            if self._can_refresh() and not self._menu_open:
                self.refresh()
                self._resolve_received_request()
            if not self.IsBeingDeleted() and self.IsShown():
                delay = OPEN_RETRY_MS if self._incoming is not None else RECONCILE_MS
                self._schedule_poll(delay)

    def open_received_request(self, key, menu):
        self.search.ChangeValue("")
        self.restore_focus()
        self._incoming = (key, menu, monotonic() + 30)
        self._resolve_received_request()
        if self._incoming is not None:
            self._schedule_poll(OPEN_RETRY_MS)

    def _resolve_received_request(self):
        if self._incoming is None or not self.window.IsActive():
            return
        key, menu, deadline = self._incoming
        index = next((index for index, row in enumerate(self._chats) if row.key == key), -1)
        if index < 0 and monotonic() <= deadline:
            return
        self._incoming = None
        if index < 0:
            self.window.output(self.i18n.t("combined_chats_unavailable"))
            return
        focus_row(self.list, index, take_focus=True)
        if menu:
            self.show_selected_menu()
        else:
            self.open(self._chats[index])

    def refresh(self):
        snapshot = self.sources.directory.rows()
        self._last_refresh = monotonic()
        if snapshot is not self._snapshot:
            self._snapshot = snapshot
            self._ordered_chats = order_chats(snapshot)
            self._rendered_query = None
        if not self._render_filter():
            self.list.refresh_visible()

    def _row_label(self, chat):
        return chat.label(self.i18n.t, self.sources.previews.text_for(chat))

    def _render_filter(self):
        query = self.search.GetValue()
        if query == self._rendered_query:
            return False
        selected = self.selected()
        key = selected.key if selected else self._selected_key
        previous, self._chats = self._chats, filter_ordered_chats(self._ordered_chats, query)
        gone = False
        if self._rendered_query is None and selected is not None and key.provider == "telegram":
            # One that has gone, as when its person was blocked, gives the
            # cursor to the chat below it, or above the last one.
            kept, index = {row.key for row in self._chats}, focused_index(self.list)
            gone = key not in kept
            near = (*previous[index:], *reversed(previous[:index]))
            key = next((row.key for row in near if row.key in kept), key)
        self.list.replace_rows(self._chats, key)
        if gone:
            say_new_row(self.list, self._row_at_cursor, self.window.output)
        self._rendered_query = query
        label = "" if self._chats else self.i18n.t("no_results" if query.strip() else "combined_chats_empty")
        if self.status.GetLabelText() != label:
            self.status.SetLabelText(label)
        return True

    def selected(self):
        index = focused_index(self.list)
        return self._chats[index] if 0 <= index < len(self._chats) else None

    def _row_at_cursor(self):
        chat = self.selected()
        return (chat.key, self._row_label(chat)) if chat else (None, "")

    def restore_focus(self):
        self.refresh()
        focus_row(self.list, max(0, focused_index(self.list)), take_focus=True)

    def owns_open_conversation(self):
        return bool(self.opened_row is not None and self.sources.current_chat_key() == self.opened_row.key)

    def _search_changed(self, event):
        self._prefix = ""
        self._render_filter()

    def _jump_by_name(self, event):
        code = event.GetUnicodeKey()
        if event.HasAnyModifiers() or not 1 <= code <= 0x10ffff or not chr(code).isalpha():
            event.Skip()
            return
        letter, now = chr(code), monotonic()
        index = focused_index(self.list)
        previous = self._prefix if now - self._prefix_time <= 1.0 else ""
        trial = previous + letter
        target = prefix_target(self._chats, trial, max(0, index)) if previous else -1
        if target == -1:
            trial = letter
            target = prefix_target(self._chats, letter, index + 1)
        self._prefix = trial
        self._prefix_time = now
        if target >= 0:
            focus_row(self.list, target, take_focus=True)

    def _activate(self, event):
        index = event.GetIndex()
        if 0 <= index < len(self._chats):
            self.open(self._chats[index])

    def open(self, row, *, navigation=None):
        if not self.can_show():
            return
        if not self.sources.open(row, self, navigation=navigation):
            self.window.output(self.i18n.t("combined_chats_unavailable"))
            self.restore_focus()

    def paste_selected(self, row):
        from ui.clipboard_text import read_clipboard_text

        selected = self.selected() if self.IsShownOnScreen() else None
        if (selected is not None and selected.key == row.key and self.can_show()
                and self.sources.can_paste_text(row) and (text := read_clipboard_text())):
            self.sources.open(row, self, paste_text=text)

    def _context_menu(self, event):
        position = event.GetPosition()
        if position != wx.DefaultPosition:
            index, _ = self.list.HitTest(self.list.ScreenToClient(position))
            if index < 0:
                return
            focus_row(self.list, index, take_focus=True)
        self.show_selected_menu()

    def show_selected_menu(self):
        row = self.selected()
        if row is not None and not self._menu_open:
            self._menu_open = True
            try:
                show_combined_chat_menu(self, row)
            finally:
                self._menu_open = False
                if self.IsShownOnScreen():
                    self.restore_focus()

    def _on_shortcut(self, event):
        self._incoming = None
        if matches(self.window, event, "chats.ID_CTRL_F"):
            self.search.SetFocus()
            self.search.SelectAll()
        elif event_chord(event) == (wx.ACCEL_CTRL, wx.WXK_F1):
            self.show_help()
        elif event_chord(event) == (0, wx.WXK_ESCAPE) and (self.search.HasFocus() or self.search.GetValue()):
            self.search.ChangeValue("")
            self.restore_focus()
        elif self.list.HasFocus() and (direction := unread_direction(self.window, event, UNREAD_CHAT_SHORTCUTS)):
            self._jump_unread_chat(direction)
        elif run_combined_list_shortcut(self, event) or refuse_combined_list_shortcut(self, event):
            return
        else:
            event.Skip()

    def _jump_unread_chat(self, direction):
        move_to_unread(self.window, self.list, self._chats, direction,
                       lambda chat, index: chat.unread > 0 or chat.marked_unread)

    def chat_action_help_lines(self):
        from main_window.quick_chats import whatsapp_quick_chat_choices

        lines = unread_help_lines(self.window, UNREAD_CHAT_SHORTCUTS)
        if (row := self.selected()) is not None:
            if self.sources.can_paste_text(row):
                paste = popup_item_label(self.window, self.i18n.t("paste_text_in_chat"), "chats.paste_text")
                lines.append(paste.replace("\t", "  "))
            if row.key.provider == "whatsapp":
                if (chat := self.sources.editable_whatsapp_chat(row)) is not None:
                    jid = chat["remoteJid"]
                    label, _ = self.sources.whatsapp._chat_pin_action(jid)
                    lines.append(chat_command_label(self.window, label, PIN_CHAT_SHORTCUT))
                    mute = "unmute_chat" if self.window.is_chat_muted(jid) else "mute_chat"
                    lines.append(chat_command_label(self.window, mute, MUTE_LIST_SHORTCUT))
                    lines.append(chat_command_label(self.window, "delete_chat", DELETE_CHAT_SHORTCUT))
                    lines.extend(label for _, label in whatsapp_quick_chat_choices(self.window, chat))
            elif (chat := self.sources.telegram_chat(row.key)) is not None:
                telegram = self.sources.telegram
                lines.extend(telegram._action_label_with_shortcut(action)
                             for action in telegram_menu_actions(telegram, chat))
        return lines

    def show_help(self):
        search = popup_item_label(self.window, self.i18n.t("search_conversations"), "chats.ID_CTRL_F")
        lines = [COMBINED_CHATS_COMMAND.help_label(self.window), search.replace("\t", "  "),
                 self.i18n.t("combined_chats_help"), self.i18n.t("combined_chats_account_views_help"),
                 *self.chat_action_help_lines()]
        wx.MessageBox("\n".join(lines), self.i18n.t("combined_chats"), wx.OK, self)
