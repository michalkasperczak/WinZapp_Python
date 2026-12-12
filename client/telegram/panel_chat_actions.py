"""Chat-level commands using current Telegram list and membership state."""

from __future__ import annotations

import wx

from ui.dialogs.checkbox_confirm import confirm_with_checkbox
from ui.dialogs.confirmation_prefs import CONFIRM_CLEAR_CHAT, confirmation_enabled, disable_confirmation
from ui.dialogs.delete_chat_confirm import confirm_delete_chat

from .list_rows import focus_row, focused_index
from .panel_reactions import read_chat_reactions
from .reactions import reactions_left_unread
from .requests import chat_list


# The chat lists that share one native control, and the name of each.
CHAT_LISTS = {"chats": "conversations", "archive": "archived_chats", "channels": "channels_title"}
EMPTY_LISTS = {"archive": "telegram_archive_empty", "channels": "channels_none"}


def chats_in_list(service, name, *, show_channels=False, searching=False):
    """The chats *name* shows. The archive keeps its channels. A search finds
    the archived chats too, after the others, as in WhatsApp."""
    if name == "archive":
        return service.chats(archived=True)
    channels = True if name == "channels" else None if show_channels else False
    chats = service.chats(channels=channels)
    return [*chats, *service.chats(archived=True, channels=channels)] if searching else chats


class TelegramChatActionsMixin:
    def _init_chat_actions(self):
        self._open_list = "chats"
        self._channels_loading = None
        self._list_selection = {}
        self._chat_update_pending = set()

    def _selected_chat(self):
        index = focused_index(self.chats_list)
        return self._chats[index] if 0 <= index < len(self._chats) else None

    def _focus_archive(self):
        if self._focus_chat_list("archive"):
            self._announce_empty_list()

    def _focus_channels(self):
        if not self._focus_chat_list("channels"):
            return
        load = self._service.load_all_chats()
        if load is self._channels_loading:
            return
        self._channels_loading = load

        def loaded(_):
            self._refresh_chats()
            self._announce_empty_list()

        # Telegram sends the list in parts. Say that there are no channels
        # only after the last part.
        self._after_operation(load, loaded, valid=lambda: (
            self.IsShownOnScreen() and self.chats_pane.IsShown() and self._open_list == "channels"))

    def _focus_chat_list(self, name):
        if self._service is None or self.auth_pane.IsShown():
            return False
        self._pending_message_jump = None
        self._switch_chat_list(name)
        if not self._voice_pending():
            self._show_pane("chats", focus=False)
        focus_row(self.chats_list, max(0, focused_index(self.chats_list)), take_focus=True)
        return True

    def _announce_empty_list(self):
        if not self._chats and self._active_chat_filter() == "all" and not self.chat_search.GetValue().strip():
            if self._open_list == "channels" and self._service.chats(archived=True, channels=True):
                self._set_status("no_results")  # All of them are in the archive.
            else:
                self._set_status(EMPTY_LISTS[self._open_list])

    def _switch_chat_list(self, name):
        if self._open_list == name:
            return
        current = self._selected_chat()
        self._list_selection[self._open_list] = current.key if current else None
        self._chat_search_values[self._open_list] = self.chat_search.GetValue()
        self._open_list = name
        self._chat_jump_prefix = ""
        self.chat_search.ChangeValue(self._chat_search_values.get(name, ""))
        column = self.i18n.t(CHAT_LISTS[name])
        if self.chats_list.HasFocus():
            # The focus stays in the same control, so a screen reader would
            # read the new row without saying which list it is in.
            self.main_window.output(column.replace("&", ""))
        self.chats_accessible.label = column
        self.chats_list.SetColumn(0, self._list_column(column))
        restore_key = self._list_selection.get(name)
        self._refresh_chats(restore_key=restore_key)
        if restore_key is None:
            focus_row(self.chats_list, 0)

    def _chat_update(self, key, future, success):
        self._chat_update_pending.add(key)

        def finish_result(result):
            self._chat_update_pending.discard(key)
            if callable(success):
                success(result)
            else:
                self._set_status(success)

        def failed():
            self._chat_update_pending.discard(key)
            self._set_status("telegram_action_failed")

        self._after_operation(future, finish_result, fallback=failed)

    def _toggle_chat_pin(self, view="chats"):
        chat = self._chat_in_view(view) if view == "shared_chats" else self._selected_chat()
        if chat is None or chat.key in self._chat_update_pending:
            return
        future = self._service.chat_action(chat.key, "toggleChatIsPinned", is_pinned=not chat.is_pinned,
                                           chat_list=chat_list(chat.archived))
        self._chat_update(chat.key, future, "telegram_chat_unpinned" if chat.is_pinned else "telegram_chat_pinned")

    def _move_chat_archive(self, view="chats"):
        chat = self._chat_in_view(view) if view == "shared_chats" else self._selected_chat()
        if chat is None or chat.key in self._chat_update_pending:
            return
        future = self._service.chat_action(chat.key, "addChatToList", chat_list=chat_list(not chat.archived))
        self._chat_update(chat.key, future, "telegram_chat_restored" if chat.archived else "telegram_chat_archived")

    def _can_delete_chat(self, chat):
        return bool(self._service and self._service.authorization_state == "authorizationStateReady"
                    and chat and chat.can_delete_for_self and chat.key not in self._chat_update_pending
                    and not self._voice_pending())

    def _delete_chat(self, view="chats"):
        chat = self._chat_in_view(view)
        if not self._can_delete_chat(chat):
            return
        service = self._service
        parent = self.main_window.combined_chats_panel if view == "shared_chats" else self
        t = self.i18n.t
        if not confirm_delete_chat(parent, self.main_window, t("delete_confirm_msg"), t("delete_chat"),
                                   t("mark_all_read_dont_show_again"),
                                   yes_label=t("yes_button"), no_label=t("no_button")):
            return
        if (self._service is service and self._selection_is(view, chat.key)
                and self._can_delete_chat(service.chat(chat.key))):
            request = service.chat_action(chat.key, "deleteChatHistory", remove_from_chat_list=True, revoke=False)
            self._chat_update(chat.key, request,
                              lambda _: self._report_chat_change(view, parent, "telegram_chat_deleted"))

    def _report_chat_change(self, view, parent, key):
        self._set_status(key, announce=view != "shared_chats")
        if view == "shared_chats" and parent.IsShownOnScreen():
            self.main_window.output(self.i18n.t(key))

    def _can_clear_chat(self, chat):
        # A forum topic shares one history with the whole chat.
        return self._can_delete_chat(chat) and chat.key.topic_id is None

    def _clear_chat(self, view="chats"):
        """Delete every message for this account only; the chat stays in its list."""
        chat = self._chat_in_view(view)
        if not self._can_clear_chat(chat):
            return
        service = self._service
        parent = self.main_window.combined_chats_panel if view == "shared_chats" else self
        t = self.i18n.t
        if confirmation_enabled(self.main_window, CONFIRM_CLEAR_CHAT):
            confirmed, dont_ask = confirm_with_checkbox(
                parent, t("clear_confirm_msg"), t("clear_chat"), t("mark_all_read_dont_show_again"),
                yes_label=t("yes_button"), no_label=t("no_button"), checked=False, default_yes=True)
            if not confirmed:
                return
            if dont_ask:
                disable_confirmation(self.main_window, CONFIRM_CLEAR_CHAT)
        if view == "current":
            shown = bool(self.IsShownOnScreen() and self.messages_pane.IsShown()
                         and self._current_chat is not None and self._current_chat.key == chat.key)
        else:
            shown = self._selection_is(view, chat.key)
        if self._service is service and shown and self._can_clear_chat(service.chat(chat.key)):
            request = service.chat_action(chat.key, "deleteChatHistory", remove_from_chat_list=False, revoke=False)
            self._chat_update(chat.key, request,
                              lambda _: self._report_chat_change(view, parent, "telegram_chat_cleared"))

    def _toggle_chat_read(self, view="chats"):
        chat = self._chat_in_view(view) if view == "shared_chats" else self._selected_chat()
        if chat is None or chat.key in self._chat_update_pending:
            return
        service = self._service
        # A chat with only reactions you have not seen is marked read too.
        mark_read = bool(chat.is_marked_as_unread or chat.unread_count or reactions_left_unread(service, chat.key))
        if mark_read:
            read_chat_reactions(service, chat.key)

        def set_marker():
            if mark_read and not chat.is_marked_as_unread:
                self._set_status("telegram_marked_read")
                return
            future = service.chat_action(chat.key, "toggleChatIsMarkedAsUnread", is_marked_as_unread=not mark_read)
            status = "telegram_marked_read" if mark_read else "telegram_marked_unread"
            self._chat_update(chat.key, future, status)

        latest = chat.last_preview
        if chat.unread_count and latest is not None and latest.message_id > 0 and not latest.send_state:
            future = service.view_messages(chat.key, [latest.message_id], force_read=True)
            self._chat_update(chat.key, future, lambda _: set_marker())
        elif chat.unread_count:
            # The most recent message may be an outgoing local draft/failed send.
            future = service.history(chat.key)

            def read_history(response):
                messages = response.get("messages") or ()
                latest_id = next((item["id"] for item in messages if item and item.get("id", 0) > 0
                                  and not item.get("sending_state")), None)
                if latest_id is None:
                    self._set_status("telegram_action_failed")
                    return
                read = service.view_messages(chat.key, [latest_id], force_read=True)
                self._chat_update(chat.key, read, lambda _: set_marker())

            self._chat_update(chat.key, future, read_history)
        else:
            set_marker()
