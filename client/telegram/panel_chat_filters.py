"""Optional filters for the currently displayed Telegram chat list."""

from __future__ import annotations

from math import ceil
from time import time

import wx

from core.shortcut_catalog import TELEGRAM_CHAT_FILTERS
from .modal_windows import show_modal
from .panel_dialogs import restore_focus


CHAT_FILTERS = tuple((name, label, tuple(key for key in (f"telegram_chats.filter_{name}", stock) if key))
                     for name, label, stock in TELEGRAM_CHAT_FILTERS)


def available_filters(list_name):
    """Every filter, or the ones that can match something in the channels list."""
    if list_name == "channels":
        return tuple(entry for entry in CHAT_FILTERS if entry[0] in ("all", "unread"))
    return CHAT_FILTERS


def filter_chat_type(chats, filter_name, identity_for, *, self_id=None, now=0):
    if filter_name == "unread":
        return [chat for chat in chats if chat.unread_count or chat.is_marked_as_unread], None
    if filter_name == "groups":
        return [chat for chat in chats if chat.is_group], None
    if filter_name == "individual":
        return [chat for chat in chats if chat.kind == "chatTypePrivate" and not chat.is_bot], None
    if filter_name == "bots":
        return [chat for chat in chats if chat.is_bot], None
    if filter_name not in ("contacts", "online"):
        return chats, None
    private = [(chat, identity_for(chat.key)) for chat in chats if chat.kind == "chatTypePrivate" and not chat.is_bot]
    if filter_name == "contacts":
        return [chat for chat, user in private if user and user.is_contact], None
    visible = [(chat, user.online_until) for chat, user in private
               if user and user.user_id != self_id and user.online_until > now]
    return [chat for chat, _ in visible], min((until for _, until in visible), default=None)


class TelegramChatFiltersMixin:
    def _init_chat_filters(self):
        self._chat_filter_by_list = {}
        self._online_filter_timer = None

    def _active_chat_filter(self):
        return self._chat_filter_by_list.get(self._open_list, "all")

    def _set_chat_filter(self, name):
        self._chat_filter_by_list[self._open_list] = name
        self._refresh_chats()
        label = next(label for key, label, _ in CHAT_FILTERS if key == name)
        self.main_window.output(self.i18n.t(label).replace("&", ""), interrupt=True)

    def _choose_chat_filter(self):
        focus = wx.Window.FindFocus()
        filters = available_filters(self._open_list)
        labels = [self._action_label_with_shortcut(action) for action in self._filter_actions(ready=True)]
        title = self.i18n.t("conv_filter_label").replace("&", "")
        with wx.SingleChoiceDialog(self, title, title, labels) as dialog:
            dialog.SetSelection(next(index for index, (key, _, _) in enumerate(filters)
                                     if key == self._active_chat_filter()))
            index = dialog.GetSelection() if show_modal(dialog) == wx.ID_OK else -1
        restore_focus(focus)
        if 0 <= index < len(filters):
            self._set_chat_filter(filters[index][0])

    def _cancel_online_filter_refresh(self):
        if self._online_filter_timer is not None:
            self._online_filter_timer.Stop()
            self._online_filter_timer = None

    def _filtered_chat_types(self, chats):
        self._cancel_online_filter_refresh()
        now = time()
        filtered, next_expiry = filter_chat_type(chats, self._active_chat_filter(), self._service.chat_identity,
                                                 self_id=self._service.own_user_id, now=now)
        if next_expiry and self.IsShownOnScreen():
            delay = max(50, ceil((next_expiry - now) * 1000))
            self._online_filter_timer = wx.CallLater(delay, self._expire_chat_presence)
        return filtered

    def _expire_chat_presence(self):
        self._online_filter_timer = None
        if not self.IsBeingDeleted() and self.IsShownOnScreen() and self._active_chat_filter() == "online":
            self._refresh_chats()

    def _clear_chat_filters(self):
        if self._active_chat_filter() == "all" and not self.chat_search.GetValue():
            return False
        self._chat_filter_by_list[self._open_list] = "all"
        self.chat_search.ChangeValue("")
        self._chat_jump_prefix = ""
        self._refresh_chats()
        self.main_window.output(self.i18n.t("filters_cleared"), interrupt=True)
        return True
