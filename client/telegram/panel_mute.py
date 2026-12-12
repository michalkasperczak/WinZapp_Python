"""Mute and unmute Telegram chats the way WhatsApp's Alt+Shift+S does."""

from __future__ import annotations

import wx

from core.combined_chats import ROW_TEXT_UNITS, shorten, utf16_units
from ui.conversation_panel.chat_menu import ChatMenuMixin

from .chat_mute import mute_seconds
from .panel_action_catalog import Action


MUTE_LIST_SHORTCUT = "chats.ID_MUTE_LIST"


def can_mute(chat) -> bool:
    """TDLib refuses Saved Messages; a group or channel only while one is in it."""
    return bool(chat and not chat.is_self and (chat.member_chat or not chat.has_membership))


def suffixed_row_label(label: str, *words: str) -> str:
    """*words* last ("pinned", "muted"), as in a WhatsApp chat's row. A long
    last post is shortened so that the native row, which keeps ROW_TEXT_UNITS,
    still ends with them."""
    suffix = "".join(f" ({word})" for word in words)
    return shorten(label, ROW_TEXT_UNITS - utf16_units(suffix)) + suffix


def mute_status(chat, mute_for: int) -> tuple[str, str]:
    """What to say when the change is done, and when it failed."""
    if chat.is_channel:
        return ("channels_muted_done" if mute_for else "channels_unmuted_done"), "channel_mute_failed"
    if mute_for:
        return "chat_action_muted", "mute_chat_failed"
    return "chat_action_unmuted", "unmute_chat_failed"


class TelegramMuteMixin:
    def _can_mute_now(self, chat) -> bool:
        ready = bool(self._service and self._service.authorization_state == "authorizationStateReady")
        return ready and can_mute(chat) and chat.key not in self._chat_update_pending

    def _mute_action(self, chat, view):
        """One command for the menu, Ctrl+F1 and the shortcut: unmute a muted
        chat at once, otherwise ask for how long, as in WhatsApp."""
        current = view == "current"
        # In an open chat the pane's own table keeps the key even where the
        # chat cannot be muted, so it never reaches the window's menu bar.
        return Action("chat_mute", "unmute_chat" if chat and chat.is_muted else "mute_chat", "_toggle_telegram_mute",
                      self._can_mute_now(chat), ("messages.ID_ALT_SHIFT_S",) if current else (MUTE_LIST_SHORTCUT,),
                      args=(view,), native=current)

    def _toggle_telegram_mute(self, view="chats"):
        chat = self._chat_in_view(view)
        if not self._can_mute_now(chat):
            return
        if chat.is_muted:
            self._set_telegram_mute(view, chat, 0)
            return
        service = self._service
        mute_for = self._choose_mute_duration(self._mute_menu_anchor(view))
        if mute_for is None or self._service is not service:
            return
        # Telegram updates may have moved the selection or changed the chat
        # while the menu was open.
        chosen = self._chat_in_view(view)
        if chosen is not None and chosen.key == chat.key and self._can_mute_now(chosen):
            self._set_telegram_mute(view, chosen, mute_for)

    def _mute_menu_anchor(self, view):
        if view == "shared_chats":
            return self.main_window.combined_chats_panel.list
        if view == "chats":
            return self.chats_list
        return wx.Window.FindFocus() or self.messages_list

    def _choose_mute_duration(self, control):
        """WhatsApp's own durations and title; None when the menu is closed."""
        t = self.i18n.t
        chosen = []
        menu = wx.Menu(t("mute_chat_menu_title"))
        try:
            for label, preset in ChatMenuMixin.MUTE_PRESETS:
                item = menu.Append(wx.ID_ANY, t(label))
                menu.Bind(wx.EVT_MENU, lambda event, value=preset: chosen.append(value), item)
            control.PopupMenu(menu)
        finally:
            menu.Destroy()
        return mute_seconds(chosen[0]) if chosen else None

    def _set_telegram_mute(self, view, chat, mute_for):
        key = chat.key
        done, failed = mute_status(chat, mute_for)
        parent = self.main_window.combined_chats_panel if view == "shared_chats" else self
        self._chat_update_pending.add(key)
        future = self._service.set_chat_mute(key, mute_for)

        def report(status):
            self._chat_update_pending.discard(key)
            self._report_chat_change(view, parent, status)

        # The row says "muted" once TDLib's update arrives; this says it was done.
        self._after_operation(future, lambda _: report(done), fallback=lambda: report(failed))
