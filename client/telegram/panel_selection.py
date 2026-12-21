"""Selecting several messages or chats with the keys, words, sound and settings
of the WhatsApp session (ui/conversation_panel/chat_list_selection.py).

A selection belongs to the list it was made in: the messages of the open chat,
or the chats of one chat list (chats, archive, channels). It holds message ids
and chat keys rather than rows, so it survives rows being rebuilt; what
Telegram removes leaves it. What can be done with it: panel_bulk_messages.py
and panel_bulk_chats.py.
"""

from __future__ import annotations

from concurrent.futures import Future
from dataclasses import replace

import wx

from core.combined_chats import ROW_TEXT_UNITS, shorten, utf16_units
from core.utils import append_selected_marker
from ui.conversation_panel.chat_list_selection import ChatListSelectionMixin
from ui.conversation_panel.message_list import enter_transcribes_voice

from .list_rows import focus_row, focused_index, say_new_row, sync_rows
from .panel_action_catalog import Action


SELECTION_VIEWS = ("chats", "messages")

# How many requests of one bulk action wait for Telegram at a time.
BULK_REQUESTS = 4

# From this many requests or messages on, a bulk action says that it has begun.
LONG_BULK = 10

# The end of a row (time and status, or "muted") that the "selected" marker
# leaves in a row shortened for it, in UTF-16 units.
ROW_END_UNITS = 100

# Single commands that act on the whole selection while there is one
# ("Replace shortcuts with bulk actions"): shortcut, bulk action, and whether
# only the message list itself gives it that meaning.
_REPLACED = {
    "messages": (("messages.ID_CTRL_C", "copy_selected", True),
                 ("messages.ID_DELETE_MSG", "delete_selected", True),
                 ("messages.ID_CTRL_SHIFT_E", "forward_selected", False),
                 ("messages.ID_CTRL_SHIFT_S", "save_selected", False),
                 ("messages.ID_CTRL_SHIFT_P", "pin_selected", True),
                 ("telegram_list.pin_message", "pin_selected", True),
                 ("messages.ID_ALT_SHIFT_T", "transcribe_selected", True),
                 ("messages.ID_ALT_SHIFT_N", "transcribe_selected_inline", True),
                 ("messages.ID_ALT_SHIFT_DELETE", "delete_selected_transcriptions", True)),
    "chats": (("chats.ID_DELETE_CONV", "delete_selected_chats", True),
              ("chats.ID_CLEAR_LIST", "clear_selected_chats", True),
              ("chats.ID_ARCHIVE_LIST", "archive_selected_chats", True),
              ("chats.ID_TOGGLE_READ_LIST", "read_selected_chats", True)),
}


def mark_selected(label, word, position, units=None):
    """*label* with WhatsApp's "selected" marker. A row kept to *units* loses
    part of its middle rather than the marker or its own end."""
    room = None if units is None else units - utf16_units(word) - 1
    if room is not None and utf16_units(label) > room:
        end = label[-ROW_END_UNITS:]
        while utf16_units(end) > ROW_END_UNITS:
            end = end[1:]
        label = f"{shorten(label, room - utf16_units(end) - 1)}\u2026{end}"
    return append_selected_marker(label, word, position, True)


def succeeded(future) -> bool:
    return not future.cancelled() and future.exception() is None


class TelegramSelectionMixin:
    # {"messages" or the name of a chat list: {message id: message, or chat key: chat key}}.
    # Replaced on every change, never changed in place.
    _selections = {}
    # The rows last shown, without the "selected" marker.
    _plain_message_rows = ()
    _plain_chat_rows = ()
    _changing_chat_rows = False

    _selection_mode_announcement = ChatListSelectionMixin._selection_mode_announcement
    _selection_mode_enabled = ChatListSelectionMixin._selection_mode_enabled
    _bulk_shortcuts_enabled = ChatListSelectionMixin._bulk_shortcuts_enabled
    _escape_clears_selection_enabled = ChatListSelectionMixin._escape_clears_selection_enabled

    # -- State ---------------------------------------------------------------

    def _selected_items(self, view):
        return self._selections.get("messages" if view == "messages" else self._open_list, {})

    def _set_selected_items(self, view, items):
        self._selections = {**self._selections, "messages" if view == "messages" else self._open_list: items}

    def _listed_keys(self, view):
        """The messages or chats the list now shows."""
        if view == "messages":
            return {row.message.message_id for row in self._plain_message_rows if row.message is not None}
        return {chat.key for chat in self._chats}

    def _selection_active(self, view):
        """Whether selection mode is on: something in the list is selected.
        What search, filters or another part of the history hide stays
        selected, but takes no key away from the row in focus."""
        selected = self._selected_items(view)
        return bool(selected) and not selected.keys().isdisjoint(self._listed_keys(view))

    def _selectable_rows(self, view, indexes):
        """The messages or chats at *indexes*; rows that are neither (unread
        messages, someone typing) are left out."""
        if view == "messages":
            messages = filter(None, map(self._message_at, indexes))
            return {message.message_id: message for message in messages}
        return {self._chats[index].key: self._chats[index].key for index in indexes if 0 <= index < len(self._chats)}

    def _forget_selected_messages(self, ids):
        selected = self._selected_items("messages")
        if not selected.keys().isdisjoint(ids):
            self._set_selected_items("messages", {key: value for key, value in selected.items() if key not in ids})

    def _message_id_changed(self, old_id, new_id):
        """A message selected while on its way has been sent, or has failed."""
        selected = self._selected_items("messages")
        if new_id and old_id in selected:
            message = replace(selected[old_id], message_id=new_id)
            self._set_selected_items("messages", {
                **{key: value for key, value in selected.items() if key != old_id}, new_id: message})

    def _prune_selected_chats(self, chats):
        """Chats no longer in the open list, before search and filters, are no longer selected."""
        if selected := self._selected_items("chats"):
            live = {chat.key for chat in chats}
            self._set_selected_items("chats", {key: key for key in selected if key in live})

    def _drop_selections(self):
        """Nothing stays selected behind the user's back: another session is shown, or this one ended."""
        shown = self._selected_items("messages")
        self._selections = {}
        if shown:
            self._repaint_selection("messages")

    # -- Rows ----------------------------------------------------------------

    def _marked_rows(self, rows, view, units):
        selected = self._selected_items(view)
        if not selected:
            return rows
        word = self.i18n.t("selected_suffix")
        position = self.main_window.settings.get("user_interface", {}).get("selected_announcement_position", "end")

        def is_selected(row):
            if view == "messages":
                return row.message is not None and row.message.message_id in selected
            return row.key in selected

        return [replace(row, label=mark_selected(row.label, word, position, units)) if is_selected(row) else row
                for row in rows]

    def _show_chat_rows(self, rows, *, same_view=True):
        """*same_view*: they are of the list, filter and search of the last
        ones, so one that is not there any more has gone."""
        self._plain_chat_rows = rows
        rows = self._marked_rows(rows, "chats", ROW_TEXT_UNITS)
        previous, self._chat_rows = self._chat_rows, rows
        if previous == rows:
            return
        index = focused_index(self.chats_list)
        gone = 0 <= index < len(previous) and all(row.key != previous[index].key for row in rows)
        fallback = min(max(0, index), len(rows) - 1)
        self._changing_chat_rows = True
        try:
            sync_rows(self.chats_list, previous, rows, fallback=fallback, text_limit=ROW_TEXT_UNITS)
        finally:
            self._changing_chat_rows = False
        if gone and same_view:
            say_new_row(self.chats_list, self._chat_row_at_cursor, self.main_window.output)

    def _chat_row_at_cursor(self):
        index = focused_index(self.chats_list)
        row = self._chat_rows[index] if 0 <= index < len(self._chat_rows) else None
        return (row.key, row.label[:ROW_TEXT_UNITS]) if row else (None, "")

    def _repaint_selection(self, view):
        if view == "messages":
            self._set_message_rows(self._plain_message_rows)
        else:
            self._show_chat_rows(self._plain_chat_rows)

    def _play_selection_sound(self):
        sound = getattr(getattr(self.main_window, "conversations_panel", None), "selection_sound", None)
        if sound is not None and self.IsShownOnScreen():
            sound.play()

    def _sound_selected_row(self, view, index):
        """The cue of a row already selected, when the user lands on it."""
        if not self._selected_items(view).keys().isdisjoint(self._selectable_rows(view, (index,))):
            self._play_selection_sound()

    def _on_chat_focused(self, event):
        event.Skip()
        if not self._changing_chat_rows:
            self._sound_selected_row("chats", event.GetIndex())

    # -- Commands ------------------------------------------------------------

    def _change_selection(self, view, items, announcement, *, sound=False):
        was_active = self._selection_active(view)
        self._set_selected_items(view, items)
        self._repaint_selection(view)
        if sound:
            self._play_selection_sound()
        self.main_window.output(self._selection_mode_announcement(
            self.i18n.t(announcement), was_active, self._selection_active(view)), interrupt=True)

    def _clear_selection(self, view):
        """Once a bulk action has begun; it speaks for itself."""
        if self._selected_items(view):
            self._set_selected_items(view, {})
            self._repaint_selection(view)

    def _toggle_row_selection(self, view):
        row = self._selectable_rows(view, (focused_index(self._list_for_view(view)),))
        selected = self._selected_items(view)
        if not row:
            return
        if row.keys() <= selected.keys():
            self._change_selection(view, {key: value for key, value in selected.items() if key not in row}, "unselected")
        else:
            self._change_selection(view, {**selected, **row}, "selected", sound=True)

    def _select_rows(self, view, indexes, target):
        """Move to the row *target* and select the rows at *indexes*."""
        rows = self._selectable_rows(view, indexes)
        if view == "messages":
            self._focus_message_row(target)
            if target == 0:
                self._load_older_history()
        else:
            focus_row(self.chats_list, target, take_focus=True)
        selected = self._selected_items(view)
        if not rows.keys() <= selected.keys():
            self._change_selection(view, {**selected, **rows}, "selected", sound=True)

    def _select_next_row(self, view, step):
        control = self._list_for_view(view)
        index = focused_index(control)
        target = index + step if index >= 0 else 0
        if 0 <= target < control.GetItemCount():
            self._select_rows(view, (target,), target)
        elif view == "messages":
            # The next press goes on with the messages Telegram still has.
            self._load_older_history() if step < 0 else self._load_newer_history()

    def _select_to_edge(self, view, to_end):
        control = self._list_for_view(view)
        count, index = control.GetItemCount(), max(0, focused_index(control))
        if count:
            indexes = range(index, count) if to_end else range(index + 1)
            self._select_rows(view, indexes, count - 1 if to_end else 0)

    def _select_all_rows(self, view):
        rows = self._selectable_rows(view, range(self._list_for_view(view).GetItemCount()))
        selected = self._selected_items(view)
        if rows and rows.keys() <= selected.keys():
            self._change_selection(view, {}, "all_unselected")
        elif rows:
            self._change_selection(view, {**selected, **rows}, "all_selected", sound=True)

    def _selection_actions(self, view):
        """Listed before Space's own command, which it takes only while
        something in the list is selected."""
        messages = view == "messages"
        scope = "message_list" if messages else "chat_selection"
        place = {"list_only": messages, "chat_list_only": not messages, "context": False}
        row = self._selected_message() if messages else self._selected_chat()
        playback = getattr(self._playback, "stream", None) if messages else None
        edges = playback is None  # Shift+Home and Shift+End seek in what is playing.
        return (
            *(() if messages else (self._select_row_action(view),)),
            Action("select_row_mode", "shortcut_select_active", "_toggle_row_selection",
                   bool(row is not None and self._selection_active(view) and self._selection_mode_enabled()),
                   ("message_list.play" if messages else "chat_selection.select_mode",), args=(view,), **place),
            Action("select_next", "shortcut_shift_down_label", "_select_next_row", True, (f"{scope}.select_next",),
                   args=(view, 1), **place),
            Action("select_previous", "shortcut_select_previous", "_select_next_row", True,
                   (f"{scope}.select_previous",), args=(view, -1), **place),
            Action("select_to_start", "shortcut_select_start", "_select_to_edge", edges, (f"{scope}.start",),
                   args=(view, False), **place),
            Action("select_to_end", "shortcut_select_end", "_select_to_edge", edges, (f"{scope}.end",),
                   args=(view, True), **place),
            Action("select_all", "shortcut_ctrl_shift_space_label", "_select_all_rows", True, (f"{scope}.select_all",),
                   args=(view,), **place),
        )

    def _select_row_action(self, view):
        """Also in a message's menu, above Delete as in WhatsApp."""
        if view == "chats":
            return Action("select_row", "shortcut_ctrl_space_label", "_toggle_row_selection", True,
                          ("chat_selection.select",), args=(view,), chat_list_only=True, context=False)
        message = self._selected_message()
        selected = message is not None and message.message_id in self._selected_items(view)
        return Action("select_row", "unselect_message" if selected else "select_message", "_toggle_row_selection",
                      True, ("message_list.select",), args=(view,), list_only=True, context=message is not None)

    def _selection_key(self, view, chord, focus):
        """Keys whose meaning a selection changes: Escape clears it, and the
        single commands take all of it. True when the key was used."""
        if view not in SELECTION_VIEWS:
            return False
        in_list = focus is self._list_for_view(view)
        if view == "messages" and in_list and self._is_unavailable_bulk_chord(chord):
            self.main_window.output(self.i18n.t("telegram_bulk_unavailable"), interrupt=True)
            return True
        if not self._selected_items(view):
            return False
        if chord == (0, wx.WXK_ESCAPE):
            if not self._escape_clears_selection_enabled():
                return False
            self._change_selection(view, {}, "all_unselected")
            return True
        if not self._bulk_shortcuts_enabled() or not self._selection_active(view):
            return False
        for shortcut, name, list_only in _REPLACED[view]:
            if (in_list or not list_only) and chord in self._action_bindings(Action(name, name, "", keys=(shortcut,))):
                if name == "pin_selected":
                    if self._voice_state in ("recording", "paused"):
                        return False  # Ctrl+Shift+P pauses the recording.
                    name = "unpin_selected" if self._selection_all_pinned() else name
                elif name == "read_selected_chats" and not self._selection_has_unread():
                    name = "unread_selected_chats"
                elif name == "transcribe_selected_inline" and enter_transcribes_voice(self):
                    return False  # Alt+Shift+N plays or opens then, as in WhatsApp.
                self._run_action(view, name)
                return True
        return False

    # -- Many requests, one report -------------------------------------------

    def _run_bulk(self, steps, done):
        """Run *steps*, each giving a future, a few at a time; then call
        *done* with all the futures, in order. Nothing more is asked of a
        session that has ended, and *done* is not called then."""
        if not steps:
            done([])
            return
        service = self._service
        futures = [None] * len(steps)
        waiting = iter(range(len(steps)))
        left = len(steps)

        def start():
            index = next(waiting, None)
            if index is None:
                return
            try:
                future = steps[index]()
            except Exception as error:  # noqa: BLE001 - a request that could not be built has failed
                future = Future()
                future.set_exception(error)
            futures[index] = future
            future.add_done_callback(lambda _: wx.CallAfter(finish))

        def finish():
            nonlocal left
            if self.IsBeingDeleted() or self._service is not service:
                return
            left -= 1
            if left:
                start()
            else:
                done(futures)

        for _ in range(min(BULK_REQUESTS, len(steps))):
            start()

    def _say_in_progress(self, count):
        """One word at the start of a bulk action that will take a while."""
        if count >= LONG_BULK and self.IsShownOnScreen():
            self.main_window.output(self.i18n.t("telegram_bulk_in_progress"), interrupt=True)

    def _unlisted_note(self, view, keys):
        """The line of a question that tells of what the list does not show, or nothing."""
        count = len(set(keys) - self._listed_keys(view))
        return [self.i18n.t("telegram_bulk_unlisted").format(count=count)] if count else []

    def _say_none_allowed(self):
        if self.IsShownOnScreen():
            self.main_window.output(self.i18n.t("telegram_bulk_none_allowed"), interrupt=True)

    def _report_bulk(self, key, done, failed, note=""):
        """Say once what came of a bulk action; *key* may take {count}."""
        if not done:
            self._set_status("telegram_action_failed")
            return
        text = self.i18n.t(key).format(count=done)
        if failed:
            text = f"{text} {self.i18n.t('telegram_bulk_failed').format(count=failed)}"
        if note:
            text = f"{text} {note}"
        if self.IsShownOnScreen():
            self.main_window.output(text)
