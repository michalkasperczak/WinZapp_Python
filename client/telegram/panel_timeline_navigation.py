"""Navigate Telegram message relationships without changing the compose field."""

from __future__ import annotations

from .models import message_from_td


MAX_SEARCH_PAGES = 8


def is_private_conversation(chat):
    return chat is not None and chat.kind in ("chatTypePrivate", "chatTypeSecret")


def sender_identity(message, *, private):
    if private:
        return message.is_outgoing
    if message.sender_id is not None:
        return message.sender_id, message.sender_is_chat
    return None


def can_follow_sender(chat, message):
    return bool(chat and message and (is_private_conversation(chat) or
                (chat.is_group and sender_identity(message, private=False) is not None)))


def matching_neighbor(rows, start, kind, direction, *, private=False):
    row_index = next((index for index, row in enumerate(rows) if row.message == start), None)
    if row_index is None:
        return None
    sender = sender_identity(start, private=private) if kind == "sender" else None
    stop = -1 if direction < 0 else len(rows)
    for index in range(row_index + direction, stop, direction):
        message = rows[index].message
        if message is None:
            continue
        if kind == "sender":
            if sender is not None and sender_identity(message, private=private) == sender:
                return index
        elif kind == "forward":
            if message.forwarded:
                return index
        elif message.file_id or message.links:
            return index
    return None


class TelegramTimelineNavigationMixin:
    def _jump_filtered(self, kind, direction):
        origin = self._selected_message()
        if origin is None:
            return
        private = kind == "sender" and is_private_conversation(self._current_chat)
        token = self._filter_jump_token = object()

        def find(remaining):
            if (self._filter_jump_token is not token or not self.messages_list.HasFocus()
                    or not self._selection_is("messages", origin.key, origin.message_id)):
                return
            current = self._selected_message()
            position = matching_neighbor(self._message_rows, current, kind, direction, private=private)
            if position is not None:
                self._focus_message_row(position)
                return
            loader = self._load_older_history if direction < 0 else self._load_newer_history
            if remaining and loader(done=lambda success: find(remaining - 1 if success else 0)):
                return
            self._set_status("telegram_more_to_search" if remaining == 0 and not (
                self._older_end if direction < 0 else self._history_at_latest) else "no_results")

        find(MAX_SEARCH_PAGES)

    def _message_row_for(self, message_id):
        return next((index for index, row in enumerate(self._message_rows)
                     if row.message and row.message.message_id == message_id), None)

    def _show_history_around(self, target, response):
        """Show the history loaded around the message *target* instead of what is shown."""
        nearby = [message_from_td(raw, self.account_id, fallback_topic=target.key.topic_id)
                  for raw in response.get("messages") or ()
                  if raw and raw.get("chat_id") == target.key.chat_id and raw.get("id")]
        self._switch_history_window([*(row for row in nearby if row.key == target.key), target])

    def _go_to_message_id(self, origin, message_id, when_focused):
        def origin_visible():
            return (self.messages_list.HasFocus()
                    and self._selection_is("messages", origin.key, origin.message_id))

        self._focus_history_message(origin.key, message_id, when_focused, origin_visible,
                                    lambda: self._set_status("goto_quoted_error"))

    def _focus_history_message(self, key, message_id, when_focused, valid, failed):
        service = self._service
        if service is None or message_id in self._removed_message_ids:
            failed()
            return

        def focus_target():
            index = self._message_row_for(message_id)
            if index is None:
                return False
            when_focused()
            self._focus_message_row(index)
            return True

        if focus_target():
            return
        generation = self._history_generation

        def still_current():
            return self._history_is_current(key, generation) and valid()

        def received(item):
            if item.get("id") != message_id or item.get("chat_id") != key.chat_id:
                failed()
                return
            target = message_from_td(item, self.account_id, fallback_topic=key.topic_id)
            if target.key != key:
                failed()
                return

            def show_context(response):
                if message_id in self._removed_message_ids:
                    failed()
                    return
                self._show_history_around(target, response)
                focus_target()

            history = service.history(key, before_message_id=message_id, offset=-15, limit=40)
            self._after_operation(history, show_context, valid=still_current, fallback=lambda: show_context({}))

        request = service.message_action(key, message_id, "getMessage")
        self._after_operation(request, received, fallback=failed, valid=still_current)

    def _go_to_quoted_message(self):
        selected = self._selected_message()
        if selected and selected.reply_to_message_id:
            path = selected.message_id, selected.reply_to_message_id
            self._go_to_message_id(selected, path[1], lambda: self._quote_path.append(path))

    def _can_return_to_reply(self, selected):
        return bool(self._quote_path and selected and selected.message_id == self._quote_path[-1][1])

    def _return_to_reply(self):
        selected = self._selected_message()
        if self._can_return_to_reply(selected):
            self._go_to_message_id(selected, self._quote_path[-1][0], self._quote_path.pop)
