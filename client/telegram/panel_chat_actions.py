"""Chat-level commands using current Telegram list and membership state."""

from __future__ import annotations

import wx

from ui.dialogs.delete_chat_confirm import confirm_delete_chat

from .list_rows import focus_row, focused_index
from .requests import chat_list


class TelegramChatActionsMixin:
    def _init_chat_actions(self):
        self._archive_open = False
        self._list_selection = {}
        self._chat_update_pending = set()

    def _selected_chat(self):
        index = focused_index(self.chats_list)
        return self._chats[index] if 0 <= index < len(self._chats) else None

    def _focus_archive(self):
        if self._service is None or self.auth_pane.IsShown():
            return
        self._pending_message_jump = None
        self._switch_chat_list(True)
        if not self._voice_pending():
            self._show_pane("chats", focus=False)
        focus_row(self.chats_list, max(0, focused_index(self.chats_list)), take_focus=True)
        if not self._chats and self._active_chat_filter() == "all" and not self.chat_search.GetValue().strip():
            self._set_status("telegram_archive_empty")

    def _switch_chat_list(self, archived):
        if self._archive_open == archived:
            return
        current = self._selected_chat()
        self._list_selection[self._archive_open] = current.key if current else None
        self._chat_search_values[self._archive_open] = self.chat_search.GetValue()
        self._archive_open = archived
        self._chat_jump_prefix = ""
        self.chat_search.ChangeValue(self._chat_search_values[archived])
        column = self.i18n.t("archived_chats" if archived else "conversations")
        self.chats_accessible.label = column
        self.chats_list.SetColumn(0, self._list_column(column))
        self._refresh_chats(restore_key=self._list_selection.get(archived))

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
            def deleted(_):
                key = "telegram_chat_deleted"
                self._set_status(key, announce=view != "shared_chats")
                if view == "shared_chats" and parent.IsShownOnScreen():
                    self.main_window.output(t(key))

            self._chat_update(chat.key, request, deleted)

    def _toggle_chat_read(self, view="chats"):
        chat = self._chat_in_view(view) if view == "shared_chats" else self._selected_chat()
        if chat is None or chat.key in self._chat_update_pending:
            return
        service = self._service
        mark_read = bool(chat.is_marked_as_unread or chat.unread_count)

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
