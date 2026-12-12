"""Keyboard-first filtering of the Telegram chat list."""

from __future__ import annotations

from time import monotonic

import wx

from core.chat_list_placeholder import empty_chat_list_key
from core.chat_row_text import BEFORE, unread_position
from core.utils import normalize_for_search
from ui.conversation_panel.composer import ComposerMixin

from .list_rows import focus_row, focused_index


def filter_chats(chats, query, mode, identity_for):
    words = normalize_for_search(query, mode).split()
    if not words:
        return chats
    found = []
    for chat in chats:
        identity = identity_for(chat.key)
        text = " ".join((chat.title, identity.mention, identity.username, identity.phone)) if identity else chat.title
        text = normalize_for_search(text, mode)
        if all(word in text for word in words):
            found.append(chat)
    return found


def empty_list_key(query, filter_name):
    """What the only row says when a search or a filter leaves no chat, as in WhatsApp."""
    return empty_chat_list_key(query, filter_name, None) or ("chat_list_empty_list" if filter_name != "all" else "")


def match_chat_prefix(titles, current, previous, letter):
    letter = letter.casefold()
    continuing = bool(previous and previous != letter)
    prefix = previous + letter if continuing else letter
    count = len(titles)
    start = current if continuing else current + 1
    for offset in range(count):
        index = (start + offset) % count
        if titles[index].strip().casefold().startswith(prefix):
            return prefix, index
    return prefix, None


class TelegramSearchMixin:
    def _init_chat_search(self):
        self._chat_search_values = {}
        self._chat_jump_prefix = ""
        self._chat_jump_time = 0.0

    def _focus_chat_search(self):
        self.chat_search.SetFocus()

    def _on_chat_search(self, event):
        self._chat_jump_prefix = ""
        self._refresh_chats()

    def _on_chat_list_char(self, event):
        # The native WinZapp chat list already searches the start of each row.
        # This fallback uses the actual name when a preference places unread counts first.
        if unread_position(self.main_window.settings) != BEFORE or event.GetModifiers() & ~wx.MOD_SHIFT:
            event.Skip()
            return
        code = event.GetUnicodeKey()
        if not 0 < code <= 0x10FFFF or not chr(code).isalnum() or ComposerMixin._is_phantom_nvda_char(event):
            event.Skip()
            return
        now = monotonic()
        prefix = self._chat_jump_prefix if now - self._chat_jump_time < 1.0 else ""
        self._chat_jump_prefix, found = match_chat_prefix([chat.title for chat in self._chats],
                                                        focused_index(self.chats_list), prefix, chr(code))
        self._chat_jump_time = now
        if found is not None:
            focus_row(self.chats_list, found, take_focus=True)

    def _on_search_field_key(self, event):
        if event.GetKeyCode() == wx.WXK_DOWN and not event.GetModifiers():
            self._on_chat_search_enter(event)
            return
        event.Skip()

    def _on_chat_search_enter(self, event):
        if self.chats_list.GetItemCount():
            focus_row(self.chats_list, 0, take_focus=True)
        elif self.chat_search.GetValue().strip():
            self.main_window.output(self.i18n.t("no_results"))

    def _clear_chat_search(self):
        if not self.chat_search.GetValue():
            return False
        self.chat_search.ChangeValue("")
        self._refresh_chats()
        return True

    def _clear_search_after_open(self, chat):
        options = self.main_window.settings.get("user_interface", {})
        in_archive = chat.archived and self._open_list == "archive"
        if not in_archive and not options.get("keep_search_after_open", False):
            self._clear_chat_search()

    def _typed_text_target(self, focus):
        if (focus is self.messages_list and self._current_chat is not None
                and (field := self._writing_field()).IsEnabled() and not self._voice_pending()):
            return field
        return None

    def _start_typing(self, focus, event, modifiers):
        target = self._typed_text_target(focus)
        if target is None:
            return False
        if ComposerMixin._is_phantom_nvda_char(event):
            return True
        if modifiers & ~4:
            return False
        char = ComposerMixin._typed_char(event)
        if not char or not char.isalnum():
            return False
        target.SetFocus()
        target.SetInsertionPointEnd()
        target.WriteText(char)
        return True
