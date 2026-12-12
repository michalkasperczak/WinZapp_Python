"""Keep the Telegram timeline open while TDLib fills it a page at a time."""

from __future__ import annotations

from dataclasses import replace

import wx

from .list_rows import focused_index
from .models import message_from_td
from .panel_quotes import TelegramQuotesMixin
from .panel_read_state import TelegramReadStateMixin
from .panel_selection import TelegramSelectionMixin


def merge_history(messages, incoming, deleted):
    by_id = {message.message_id: message for message in (*messages, *incoming)
             if message.message_id not in deleted}
    return sorted(by_id.values(), key=lambda message: (message.date, message.message_id))


#: Up to this many unread messages load by themselves, in as many pages at most;
#: the rest only as the user goes down.
MAX_UNREAD_FILL = 500
MAX_FILL_PAGES = 6


class TelegramHistoryMixin(TelegramQuotesMixin, TelegramReadStateMixin, TelegramSelectionMixin):
    def _reset_history(self):
        self._cancel_history_refresh()
        self._history_generation += 1
        self._history_ready = self._history_dirty = self._history_loading = False
        self._pending_message_jump = None
        self._older_anchor = self._older_loading = self._older_walk = None
        self._older_done = None
        self._older_attempts = 0
        self._older_end = False
        self._newer_loading = self._newer_done = self._newer_walk = None
        self._history_at_latest = True
        self._unread_anchored = False  # The history was loaded from where the unread messages began.
        # There are unread messages past those loaded: "opened" when the chat
        # was opened (read as they load), "missed" when they came meanwhile.
        self._unread_ahead = ""
        self._fill_pages = 0  # How many more of them load by themselves.
        self._read_when_loaded = 0
        self._quote_path = []
        self._filter_jump_token = None
        self._removed_message_ids = set()
        self._reset_quotes()
        self._messages = []

    def _schedule_history_refresh(self):
        self._history_dirty = True
        if self._history_refresh_call is None and not self._history_loading and self._history_at_latest:
            self._history_refresh_call = wx.CallLater(120, self._flush_history_refresh)
        self._load_unread_ahead()

    def _flush_history_refresh(self):
        self._history_refresh_call = None
        self._load_history()

    def _cancel_history_refresh(self):
        if self._history_refresh_call is not None:
            self._history_refresh_call.Stop()
            self._history_refresh_call = None

    def _history_is_current(self, key, generation):
        return (not self.IsBeingDeleted() and self._service is not None and self._current_chat is not None
                and self._current_chat.key == key and self._history_generation == generation)

    def _load_history(self, anchor=None):
        """Load the newest messages or, when those leave a gap, the ones
        around the message *anchor* from where the gap began; 0 loads the
        newest whatever they leave."""
        if self._service is None or self._current_chat is None or self._history_loading or not self._history_at_latest:
            return
        key, generation = self._current_chat.key, self._history_generation
        self._history_dirty = False
        self._history_loading = True
        window = {"before_message_id": anchor, "offset": -80, "limit": 100} if anchor else {}
        future = self._service.history(key, **window)
        future.add_done_callback(lambda f: wx.CallAfter(self._apply_history, key, generation, f, anchor))

    def _history_page(self, future, key):
        page = [message_from_td(item, self.account_id, fallback_topic=key.topic_id)
                for item in future.result().get("messages") or () if item and item.get("chat_id") == key.chat_id and item.get("id")]
        return [message for message in page if message.key == key]

    def _newest_loaded(self):
        return next((message for message in reversed(self._messages)
                     if message.message_id > 0 and not message.send_state), None)

    def _unread_start_loaded(self, messages):
        """Whether *messages* go back to where the unread ones began."""
        after = self._unread_after
        return (not after or self._unread_anchored or any(message.message_id <= after for message in messages)
                or sum(not message.is_outgoing for message in messages) >= self._unread_hint)

    def _gap_before(self, page):
        """The message from which to load instead of showing *page*, the
        newest messages: the last one read, when the chat is opening and the
        unread ones began before the page; the last one shown, when more came
        than fits in it. Otherwise 0."""
        if not self._history_ready:
            return 0 if self._unread_start_loaded(page) else self._unread_after
        newest = self._newest_loaded()
        return newest.message_id if newest and page and all(
            message.message_id > newest.message_id for message in page) else 0

    def _apply_history(self, key, generation, future, anchor=None):
        if not self._history_is_current(key, generation):
            return
        self._history_loading = False
        opening = not self._history_ready
        try:
            page = self._history_page(future, key)
        except Exception:
            page = None
        if anchor and not page:
            if opening:
                self._unread_anchored = True  # As near as it can be.
            self._load_history(0)
            return
        if page is None:
            self._pending_message_jump = None
            self._set_status("telegram_history_failed")
            return
        latest = self._current_chat.last_preview
        if opening and not page and latest is not None and latest.key == key:
            page = [latest]
        if anchor is None and (gap := self._gap_before(page)):
            self._load_history(gap)
            return
        if anchor:
            self._history_at_latest = bool(latest and any(
                message.message_id >= latest.message_id for message in page))
            if opening:
                self._unread_anchored = True
            if not self._history_at_latest:
                self._unread_ahead = "opened" if opening else "missed"
                self._fill_pages = MAX_FILL_PAGES if self._current_chat.unread_count <= MAX_UNREAD_FILL else 0
        if self._history_at_latest:
            self._unread_ahead = ""
        self._messages = merge_history(self._messages, page, self._removed_message_ids)
        self._history_ready = True
        self._refresh_messages()
        if opening:
            self._read_chat_on_open()
        self._read_loaded_arrival()
        if self._status_key == "telegram_loading_messages":
            self._set_status("telegram_connected" if self._messages else "telegram_no_messages", announce=False)
        if opening and 0 < len(self._messages) < 5:
            self._load_older_history()
        if self._history_dirty and self._history_at_latest:
            self._schedule_history_refresh()
        else:
            jump, self._pending_message_jump = self._pending_message_jump, None
            if jump is not None and self.IsShownOnScreen() and self.messages_list.HasFocus():
                jump()
        self._load_unread_ahead()

    def _load_unread_ahead(self):
        """Go on towards the newest message by itself, for a few pages."""
        if self._unread_ahead and self._fill_pages and self._newer_loading is None and self._load_newer_history():
            self._fill_pages -= 1

    def _load_older_history(self, *, step_back=False, done=None):
        if self._service is None or self._current_chat is None or self._older_end or not self._history_ready:
            return False
        oldest = next((message for message in self._messages if message.message_id > 0 and not message.send_state), None)
        if oldest is None:
            return False
        if step_back:
            selected = self._selected_message()
            self._older_walk = selected.message_id if selected else None
        if done is not None:
            self._older_done = done
        if self._older_loading is not None:
            return True
        key, generation, anchor = oldest.key, self._history_generation, oldest.message_id
        if anchor != self._older_anchor:
            self._older_anchor, self._older_attempts = anchor, 0
        self._older_attempts += 1
        self._older_loading = anchor
        future = self._service.history(key, before_message_id=anchor)
        future.add_done_callback(lambda f: wx.CallAfter(self._apply_older_history, key, generation, anchor, f))
        return True

    def _apply_older_history(self, key, generation, anchor, future):
        if not self._history_is_current(key, generation) or self._older_loading != anchor:
            return
        self._older_loading = None
        try:
            page = [item for item in self._history_page(future, key)
                    if 0 < item.message_id < anchor and item.message_id not in self._removed_message_ids]
        except Exception:
            if self._older_walk is not None:
                self._set_status("telegram_history_failed")
            self._older_walk = None
            finished, self._older_done = self._older_done, None
            if finished is not None:
                finished(False)
            return
        if not page and self._older_attempts < 2:
            self._load_older_history()
            return
        self._older_end = not page
        step, self._older_walk = self._older_walk, None
        finished, self._older_done = self._older_done, None
        if not page:
            if finished is not None:
                finished(False)
            return
        self._messages = merge_history(self._messages, page, self._removed_message_ids)
        self._refresh_messages()
        selected = self._selected_message()
        index = focused_index(self.messages_list)
        if step is not None and selected and selected.message_id == step and index > 0 and self.messages_list.HasFocus():
            self._focus_message_row(index - 1)
        if finished is not None:
            finished(True)

    def _load_newer_history(self, *, step_forward=False, done=None):
        if self._service is None or self._current_chat is None or self._history_at_latest or not self._history_ready:
            return False
        newest = self._newest_loaded()
        if newest is None:
            return False
        if step_forward:
            self._newer_walk = newest.message_id
        if done is not None:
            self._newer_done = done
        if self._newer_loading is not None:
            return True
        key, generation, anchor = newest.key, self._history_generation, newest.message_id
        self._newer_loading = anchor
        future = self._service.history(key, before_message_id=anchor, offset=-99, limit=100)

        def finish():
            if not self._history_is_current(key, generation) or self._newer_loading != anchor:
                return
            self._newer_loading = None
            step, self._newer_walk = self._newer_walk, None
            finished, self._newer_done = self._newer_done, None
            try:
                page = [item for item in self._history_page(future, key)
                        if item.message_id > anchor and item.message_id not in self._removed_message_ids]
            except Exception:
                if step is not None:
                    self._set_status("telegram_history_failed")
                if finished is not None:
                    finished(False)
                return
            latest = self._current_chat.last_preview
            self._history_at_latest = not page or bool(latest and any(item.message_id == latest.message_id for item in page))
            if page:
                self._messages = merge_history(self._messages, page, self._removed_message_ids)
                self._refresh_messages()
                selected = self._selected_message()
                index = focused_index(self.messages_list)
                if step is not None and selected and selected.message_id == step and self.messages_list.HasFocus():
                    self._focus_message_row(index + 1)
                if self._unread_ahead == "opened":
                    self._read_latest_messages()
            newest = self._newest_loaded()
            if newest is None or newest.message_id <= anchor:
                self._fill_pages = 0  # It would be the same page again.
            self._read_loaded_arrival()
            if self._history_at_latest:
                self._unread_ahead = ""
                if self._history_dirty:
                    self._schedule_history_refresh()
            if finished is not None:
                finished(bool(page))
            self._load_unread_ahead()

        future.add_done_callback(lambda _: wx.CallAfter(finish))
        return True

    def _switch_history_window(self, messages):
        self._cancel_history_refresh()
        self._history_generation += 1
        self._history_loading = self._history_dirty = False
        self._older_anchor = self._older_loading = self._older_walk = self._older_done = None
        self._older_end = False
        self._newer_loading = self._newer_done = self._newer_walk = None
        self._unread_anchored, self._fill_pages = False, 0
        self._messages = merge_history([], messages, self._removed_message_ids)
        latest = self._current_chat.last_preview
        self._history_at_latest = bool(latest and any(item.message_id == latest.message_id for item in self._messages))
        if self._history_at_latest:
            self._unread_ahead = ""
        self._history_ready = True
        self._refresh_messages()

    def _return_to_recent_history(self, anchor=0):
        self._switch_history_window(())
        self._history_at_latest = True
        self._history_ready = False
        self._set_status("telegram_loading_messages", announce=False)
        self._load_history(anchor)

    def _drop_history_messages(self, ids):
        if not ids:
            return
        self._removed_message_ids.update(ids)
        self._forget_selected_messages(ids)
        remaining = merge_history(self._messages, (), self._removed_message_ids)
        if remaining != self._messages:
            self._messages = remaining
            self._refresh_messages()

    def _replace_sent_message(self, old_id, new_id, send_state):
        """TDLib gave a message of ours its lasting id. Its row stays the same
        one, so a cursor on it does not move."""
        shown = {message.message_id for message in self._messages}
        if old_id not in shown or new_id in shown or type(new_id) is not int:
            self._drop_history_messages([old_id])
            return
        self._removed_message_ids.add(old_id)
        self._messages = merge_history(
            [replace(message, message_id=new_id, send_state=send_state) if message.message_id == old_id else message
             for message in self._messages], (), self._removed_message_ids)
        self._message_rows = [
            replace(row, key=(row.message.key, new_id))
            if row.message is not None and row.message.message_id == old_id else row for row in self._message_rows]
        self._refresh_messages()

    def _refresh_history_message(self, message_id):
        if not any(item.message_id == message_id for item in self._messages):
            return
        key, generation = self._current_chat.key, self._history_generation
        request = self._service.message_action(key, message_id, "getMessage")

        def update(item):
            if item.get("id") != message_id or item.get("chat_id") != key.chat_id:
                return
            updated = message_from_td(item, self.account_id, fallback_topic=key.topic_id)
            if updated.key != key:
                return
            self._messages = merge_history(self._messages, (updated,), self._removed_message_ids)
            self._refresh_messages()
            self._observe_telegram_transcript(updated)
            if updated.bot_buttons:
                self._follow_updated_bot_menu()

        self._after_operation(request, update, failed=None, valid=lambda: self._history_is_current(key, generation))
