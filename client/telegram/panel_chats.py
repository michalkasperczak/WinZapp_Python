"""Chat and message actions of the Telegram panel."""

from __future__ import annotations

from dataclasses import replace

import wx

from core.listed_chats import channels_listed
from core.unread_types import show_unread_separator_row, unread_boundary_tone, unread_count_label

from .panel_mentions import mention_entities
from .list_rows import focus_row, focused_index, sync_rows
from .membership_messages import MEMBERSHIP_MESSAGES
from .models import emoji_choices
from .panel_chat_actions import EMPTY_LISTS, chats_in_list
from .panel_message_actions import copy_allowed
from .panel_operations import accepts
from .panel_search import filter_chats
from .presentation import Row, chat_label, message_label, timeline_rows, timeline_unread
from ui.clipboard_text import read_clipboard_text
from ui.conversation_panel.typing_row import typing_row_enabled
from ui.unread_navigation import move_to_unread, play_unread_boundary


class TelegramChatsMixin:
    def _init_chat_view(self):
        self._chat_rows = []
        self._message_rows = []
        self._membership_name_revision = None
        self._chat_refresh_call = None
        self._unread_row = None
        self._unread_after = None
        self._unread_hint = 0
        self._reset_history()
        self._changing_message_rows = False
        self._drafts = {}

    def _focus_chats(self):
        if self.auth_pane.IsShown():
            self.restore_focus()
            return
        self._pending_message_jump = None
        self._switch_chat_list("chats")
        if self.calls_pane.IsShown():
            self._show_pane("chats", focus=False)
        index = focused_index(self.chats_list)
        focus_row(self.chats_list, max(0, index), take_focus=True)

    def _require_open_chat(self):
        if self._current_chat is not None:
            if not self.messages_pane.IsShown():
                self._show_pane("messages", focus=False)
                if self._history_dirty:
                    self._schedule_history_refresh()
            return True
        self.main_window.output(self.i18n.t("no_chat_open"), interrupt=True)
        return False

    def _focus_composer(self):
        if self._require_open_chat() and self.composer.IsEnabled():
            self.composer.SetFocus()

    def _focus_chat_composer(self):
        selected = self._selected_chat()
        if selected and selected.is_forum:
            self._jump_to_forum_topic(selected, self._focus_composer, composing=True)
        else:
            self._focus_composer()

    def _can_paste_chat_text(self, chat):
        return bool(chat and self._service and (chat.can_send or chat.can_create_topic)
                    and not self._voice_pending())

    def _paste_selected_chat_text(self):
        chat = self._selected_chat()
        if self._can_paste_chat_text(chat) and (text := read_clipboard_text()):
            self._open_chat_preview(chat, after_open=lambda: self._paste_open_chat_text(chat.key, text))

    def _paste_message_list_text(self):
        if self._current_chat is not None and (text := read_clipboard_text()):
            self._paste_open_chat_text(self._current_chat.key, text)

    def _paste_open_chat_text(self, key, text, *, overwrite=False):
        chat = self._current_chat
        if not (chat and (chat.key == key or key.topic_id is None and replace(chat.key, topic_id=None) == key)
                and accepts(chat, "messageText")
                and self.composer.IsShownOnScreen() and self.composer.IsEnabled() and self.composer.IsEditable()):
            return False
        self.composer.SetFocus()
        if overwrite:
            self.composer.SetValue(text)
            self.composer.SetInsertionPointEnd()
        else:
            self.composer.WriteText(text)
        return True

    def _focus_messages(self):
        if self._require_open_chat():
            index = focused_index(self.messages_list)
            focus_row(self.messages_list, index, take_focus=True)

    def _focus_message_row(self, index):
        focus_row(self.messages_list, index, take_focus=True)
        self._view_focused_message(index)
        self._update_message_actions()

    def _focus_opened_chat(self):
        mode = self.main_window.settings.get("user_interface", {}).get("focus_on_open", "message_field")
        if mode == "unread_or_last" or not self.composer.IsEnabled():
            self._focus_messages()
        else:
            self._focus_composer()

    def _jump_chat_history(self, jump_handler):
        jump = getattr(self, jump_handler)
        if self._command_view(wx.Window.FindFocus()) != "chats":
            jump()
            return
        selected = self._selected_chat()
        if selected is None:
            self.main_window.output(self.i18n.t("no_chat_open"), interrupt=True)
            return
        if selected.is_forum and jump_handler == "_focus_latest_message":
            self._jump_to_forum_topic(selected, jump)
            return
        current = self._current_chat
        if (selected.is_forum and current and current.key.topic_id is not None
                and replace(current.key, topic_id=None) == selected.key):
            jump()
            return
        self._open_chat_preview(selected, after_open=jump)

    def _focus_latest_message(self):
        if not self._require_open_chat():
            return
        if not self._history_at_latest:
            self._pending_message_jump = self._focus_latest_message
            self.messages_list.SetFocus()
            self._return_to_recent_history()
            return
        if not self._history_ready or self._history_dirty or self._history_loading:
            self._pending_message_jump = self._focus_latest_message
            self.messages_list.SetFocus()
            if self._history_dirty and not self._history_loading:
                self._schedule_history_refresh()
            return
        if not self._messages:
            self.main_window.output(self.i18n.t("chat_is_empty"), interrupt=True)
            return
        index = next((i for i in range(len(self._message_rows) - 1, -1, -1)
                      if self._message_rows[i].message is not None), None)
        if index is not None:
            focus_row(self.messages_list, index, take_focus=True)

    def _focus_unread_messages(self):
        if not self._require_open_chat():
            return
        if not getattr(self, "_history_at_latest", True):
            self._pending_message_jump = self._focus_unread_messages
            self.messages_list.SetFocus()
            self._return_to_recent_history()
            return
        if not self._history_ready or self._history_dirty or self._history_loading:
            self._pending_message_jump = self._focus_unread_messages
            self.messages_list.SetFocus()
            if self._history_dirty and not self._history_loading:
                self._schedule_history_refresh()
            return
        if self._unread_row is None:
            self.main_window.output(self.i18n.t("no_unread_in_conv"), interrupt=True)
            return
        index = self._unread_row
        settings = getattr(self.main_window, "settings", None)
        if show_unread_separator_row(settings):
            # timeline_rows() made it a row of its own: like WhatsApp, focus
            # it and always read it.
            self._focus_message_row(index)
            self.main_window.output(self._message_rows[index].label, interrupt=True)
            return
        already_focused = self.messages_list.HasFocus() and focused_index(self.messages_list) == index
        self._focus_message_row(index)
        if unread_boundary_tone(settings):
            _, _, count = timeline_unread(self._messages, self._unread_after, self._unread_hint)
            if count:
                self.main_window.output(unread_count_label(count, self.i18n.t), interrupt=False)
        elif already_focused:
            self.main_window.output(self._message_rows[index].label, interrupt=True)

    def _jump_unread_message(self, direction, *, from_start=False):
        if not self._require_open_chat():
            return
        if not self._history_at_latest and direction > 0:
            self._pending_message_jump = lambda: self._jump_unread_message(direction, from_start=True)
            self._return_to_recent_history()
            return
        if not self._history_ready or self._history_loading or self._history_dirty:
            self._pending_message_jump = lambda: self._jump_unread_message(direction, from_start=from_start)
            if self._history_dirty and not self._history_loading:
                self._schedule_history_refresh()
            return
        after = self._unread_after
        move_to_unread(self.main_window, self.messages_list, self._message_rows, direction,
                       lambda row, index: after is not None and row.message is not None
                       and not row.message.is_outgoing and row.message.message_id > after,
                       from_start=from_start)

    def _jump_unread_chat(self, direction):
        move_to_unread(self.main_window, self.chats_list, self._chats, direction,
                       lambda chat, index: bool(chat.unread_count or chat.is_marked_as_unread))

    def _play_unread_cue(self, index):
        rows = self._message_rows
        identity = rows[index].key if 0 <= index < len(rows) else None
        play_unread_boundary(self, index, self._unread_row, identity)

    def _chat_label(self, chat):
        activity = self._activity_text(chat, include_topics=True)
        label = chat_label(self, chat)
        return f"{label}, {activity}" if activity else label

    def _schedule_chat_refresh(self):
        if self.IsShownOnScreen() and self._chat_refresh_call is None:
            self._chat_refresh_call = wx.CallLater(120, self._flush_chat_refresh)

    def _flush_chat_refresh(self):
        self._chat_refresh_call = None
        if not self.IsBeingDeleted() and self.IsShownOnScreen():
            self._refresh_chats()

    def _cancel_chat_refresh(self):
        if self._chat_refresh_call is not None:
            self._chat_refresh_call.Stop()
            self._chat_refresh_call = None

    def _refresh_chats(self, *, restore_key=None):
        if self._service is None or self._service.authorization_state != "authorizationStateReady":
            return
        chats = chats_in_list(self._service, self._open_list,
                              show_channels=channels_listed(self.main_window.settings))
        chats = self._filtered_chat_types(chats)
        options = self.main_window.settings.get("user_interface", {})
        chats = filter_chats(chats, self.chat_search.GetValue(), options.get("search_normalization", "off"),
                             self._service.chat_identity)
        rows = [Row(chat.key, self._chat_label(chat)) for chat in chats]
        previous, self._chat_rows = self._chat_rows, rows
        self._chats = chats
        if previous != rows:
            index = focused_index(self.chats_list)
            fallback = min(max(0, index), len(rows) - 1)
            sync_rows(self.chats_list, previous, rows, fallback=fallback, text_limit=511)
        if self._status_key in EMPTY_LISTS.values() and (chats or self._status_key != EMPTY_LISTS.get(self._open_list)):
            self._set_status("telegram_connected", announce=False)
        if restore_key is not None:
            index = next((i for i, chat in enumerate(chats) if chat.key == restore_key), 0)
            focus_row(self.chats_list, index)
        if self._current_chat is not None:
            original = self._current_chat
            updated = self._service.chat(original.key)
            refresh_messages = False
            if updated is None and original.key.topic_id is not None:
                updated = replace(original, can_send=False, can_send_voice=False, can_send_documents=False,
                                  media_permissions=frozenset())
            if updated is not None and updated != original:
                self._current_chat = updated
                can_send = accepts(updated, "messageText")
                if self.composer.IsEnabled() != can_send:
                    self.composer.Enable(can_send)
                self._refresh_action_buttons()
                if (updated.title, updated.topic_name) != (original.title, original.topic_name):
                    self._refresh_chat_heading()
                refresh_messages = (updated.title, updated.last_read_outbox_id) != (
                    original.title, original.last_read_outbox_id)
            if self.messages_pane.IsShown() and (refresh_messages or (
                    self._service.membership_name_revision != self._membership_name_revision
                    and any(message.kind in MEMBERSHIP_MESSAGES for message in self._messages))):
                self._refresh_messages()

    def _on_open_chat(self, event):
        self._open_selected_chat(event.GetIndex())

    def _open_selected_chat(self, index=None):
        if index is None:
            index = focused_index(self.chats_list)
        if not 0 <= index < len(self._chats) or self._service is None:
            return
        self._open_chat_preview(self._chats[index])

    def _open_chat_preview(self, chat, *, choose_topic=True, after_open=None):
        if choose_topic and chat.is_forum and chat.key.topic_id is None:
            self._open_topic_list(chat, after_open=after_open, prefer_current=False)
            return
        if self._current_chat is not None:
            if chat.key == self._current_chat.key:
                if chat.key.topic_id is not None:
                    self._remember_opened_topic(chat.key)
                self._clear_search_after_open(chat)
                self._require_open_chat()
                if after_open is None:
                    self._focus_opened_chat()
                else:
                    after_open()
                return
            if self._voice_pending():
                self.main_window.output(self.i18n.t(self._voice_busy_status()))
                return
            self._close_current_chat()
        self._current_chat = chat
        if chat.key.topic_id is not None:
            self._remember_opened_topic(chat.key)
        self._clear_search_after_open(chat)
        self._unread_after = chat.last_read_inbox_id if chat.unread_count else None
        self._unread_hint = chat.unread_count
        draft, self._reply_to = self._drafts.get(chat.key, ("", None))
        self.composer.ChangeValue(draft)
        self.composer.SetInsertionPointEnd()
        self._refresh_mention_buttons()
        self.reply_status.SetLabel(self.i18n.t("telegram_replying") if self._reply_to else "")
        self._refresh_chat_heading()
        self.composer.Enable(accepts(chat, "messageText"))
        self._refresh_action_buttons()
        self._show_pane("messages", focus=False)
        if after_open is None:
            self._focus_opened_chat()
        else:
            self.messages_list.SetFocus()
        self._set_status("telegram_loading_messages", announce=False)
        self._service.open_chat(chat.key)
        if chat.shows_ads:
            self._open_bot_chat(chat)
        self._load_history()
        if after_open is not None:
            after_open()

    def _message_label(self, message):
        return message_label(self, self._current_chat, message)

    def _refresh_messages(self):
        self._membership_name_revision = getattr(self._service, "membership_name_revision", None)
        self._telegram_auto_language = self._telegram_auto_target(self._current_chat)
        if self._current_chat is None:
            rows, first_unread = [], None
        else:
            rows, first_unread = timeline_rows(self, self._current_chat, self._messages,
                                           self._unread_after, self._unread_hint)
            if typing_row_enabled(self.main_window.settings):
                activity = self._activity_text(self._current_chat)
                if activity:
                    rows.append(Row(("activity", self._current_chat.key), activity))
        self._unread_row = first_unread
        self._set_message_rows(rows)
        self._update_message_actions()
        self._view_focused_message(focused_index(self.messages_list))
        self._apply_telegram_auto_translation(self._current_chat)

    def _update_message_actions(self):
        self._refresh_action_buttons()
        self._prime_message_properties()

    def _view_focused_message(self, index):
        if (self._service is None or self._current_chat is None or self._changing_message_rows
                or not self.messages_list.HasFocus() or not self.messages_list.IsShownOnScreen()):
            return
        message = self._message_at(index)
        if message is None:
            return

        last_id = self._current_chat.last_read_inbox_id
        message_ids = [message.message_id] if not message.is_outgoing else []
        # Consume hidden service notices up to the focused message. At the
        # visible end, include any trailing notices from the current page.
        at_end = not any(row.message is not None for row in self._message_rows[index + 1:])
        hidden_ids = [item.message_id for item in self._messages
                      if item.kind == "messagePinMessage" and not item.is_outgoing
                      and last_id < item.message_id and (item.message_id <= message.message_id or at_end)]
        message_ids.extend(hidden_ids)
        if message_ids:
            target = message.key, tuple(sorted(message_ids))
            if target != self._last_viewed_message:
                self._last_viewed_message = target
                self._service.view_messages(target[0], list(target[1]))

    def _on_message_focused(self, event):
        if self._changing_message_rows:
            return
        self._play_unread_cue(event.GetIndex())
        self._view_focused_message(event.GetIndex())
        self._update_message_actions()
        if event.GetIndex() == 0 and self.messages_list.HasFocus():
            self._load_older_history()

    def _on_send_text(self, event=None):
        if (self._service is None or self._current_chat is None
                or not accepts(self._current_chat, "messageText") or self._sending):
            return
        text = self.composer.GetValue()
        if not text.strip():
            return
        self._sending = True
        self._stop_sending_activity()
        if self.send_button.HasFocus():
            # As in WhatsApp; a disabled Send would hand the focus to the next button.
            self.composer.SetFocus()
        self.send_button.Enable(False)
        self._set_status("status_pending", announce=False)
        key = self._current_chat.key
        previous, spans = self._mention_drafts.get(key, ("", ()))
        options = {"entities": mention_entities(text, spans)} if previous == text and spans else {}
        future = self._service.send_text(key, text, reply_to=self._reply_to, **options)
        future.add_done_callback(lambda f: wx.CallAfter(self._finish_send, key, f, text))

    def _refresh_send_button(self):
        """Send is there once the field has something to send, as in WhatsApp."""
        chat = self._current_chat
        # Another chat's draft is put in with ChangeValue, which sends no change event, so
        # the field's handler compares with the state the buttons were last built for.
        self._composer_had_text = typed = self._composer_has_text()
        shown = bool(chat and accepts(chat, "messageText") and not self._voice_pending() and typed)
        if self.send_button.IsShown() != shown:
            if self.send_button.HasFocus() and not shown:
                self._focus_after_hidden_button()
            self.send_button.Show(shown)
            self.messages_pane.Layout()
        enabled = shown and not self._sending
        if self.send_button.IsEnabled() != enabled:
            self.send_button.Enable(enabled)

    def _finish_send(self, key, future, sent_text):
        self._sending = False
        self._refresh_send_button()
        if future.exception() is not None:
            self._set_status("telegram_action_failed")
            return
        if self._current_chat is None or self._current_chat.key != key:
            draft = self._drafts.get(key)
            if draft is not None and draft[0] == sent_text:
                self._drafts.pop(key, None)
                self._mention_drafts.pop(key, None)
            return
        if self.composer.GetValue() == sent_text:
            self.composer.Clear()
        self._reply_to = None
        self.reply_status.SetLabel("")
        self._refresh_action_buttons()
        self._schedule_history_refresh()

    def _selected_message(self):
        return self._message_at(focused_index(self.messages_list))

    def _message_at(self, index):
        chat = self._current_chat
        if chat is None or not 0 <= index < len(self._message_rows):
            return None
        message = self._message_rows[index].message
        return message if message is not None and message.key == chat.key else None

    def _on_reply(self, event=None):
        message = self._selected_message()
        if (message is None or not message.can_reply or self._current_chat is None or not self._current_chat.can_send
                or not (self._properties_for(message) or {}).get("can_be_replied", True)):
            return
        self._reply_to = message.message_id
        label = self.i18n.t("telegram_replying")
        self.reply_status.SetLabel(label)
        self.composer.SetFocus()
        self.main_window.output(label)
        self._refresh_action_buttons()

    def _cancel_reply(self, event=None):
        self._reply_to = None
        self.reply_status.SetLabel("")
        self._refresh_action_buttons()
        self.composer.SetFocus()

    def _copy_message(self, event=None):
        message = self._selected_message()
        if copy_allowed(self._current_chat, message, self._properties_for(message)):
            self._copy_to_clipboard(message.text)

    def _on_react(self, event=None, quick_emoji=""):
        message = self._selected_message()
        if (self._reaction_pending or message is None or self._service is None
                or self._current_chat is None or message.message_id <= 0 or message.send_state):
            return
        self._reaction_pending = True
        self._refresh_action_buttons()
        service = self._service
        key, message_id = self._current_chat.key, message.message_id
        if quick_emoji and quick_emoji in message.chosen_reactions:
            future = service.message_action(key, message_id, "removeMessageReaction",
                                            reaction_type={"@type": "reactionTypeEmoji", "emoji": quick_emoji})
            self._watch_reaction(service, future, "telegram_reaction_removed")
            return
        future = service.available_reactions(key, message_id)
        future.add_done_callback(lambda f: wx.CallAfter(self._choose_reaction, service, key, message_id, f, quick_emoji))

    def _reaction_finished(self):
        if not self.IsBeingDeleted():
            self._reaction_pending = False
            self._refresh_action_buttons()

    def _choose_reaction(self, service, key, message_id, future, quick_emoji=""):
        if self.IsBeingDeleted() or self._service is not service:
            return
        self._reaction_pending = False
        self._refresh_action_buttons()
        selected = self._selected_message()
        if not self.IsShownOnScreen() or not selected or (selected.key, selected.message_id) != (key, message_id):
            return
        if future.exception() is not None:
            self._set_status("telegram_action_failed")
            return
        choices = emoji_choices(future.result())
        if quick_emoji:
            if quick_emoji not in choices:
                self._set_status("telegram_like_unavailable")
                return
            self._send_telegram_reaction(service, key, message_id, quick_emoji)
            return
        if not choices:
            self._set_status("telegram_no_reactions")
            return
        dialog = wx.SingleChoiceDialog(self, self.i18n.t("telegram_choose_reaction"),
                                       self.i18n.t("telegram_react"), choices)
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            emoji = dialog.GetStringSelection()
        finally:
            dialog.Destroy()
        if emoji and self._service is service:
            self._send_telegram_reaction(service, key, message_id, emoji)

    def _send_telegram_reaction(self, service, key, message_id, emoji):
        self._reaction_pending = True
        self._refresh_action_buttons()
        self._watch_reaction(service, service.add_reaction(key, message_id, emoji), "telegram_reaction_added")

    def _watch_reaction(self, service, future, status):
        def finish(result):
            if self._service is service and not self.IsBeingDeleted():
                self._reaction_finished()
                self._on_action_result(result, status)

        future.add_done_callback(lambda result: wx.CallAfter(finish, result))

    def _on_attach(self, event=None):
        service, chat = self._service, self._current_chat
        if service is None or chat is None or not accepts(chat, "messageDocument"):
            return
        if self._voice_pending():
            # As when switching chats: say why rather than open the file picker.
            self.main_window.output(self.i18n.t(self._voice_busy_status()))
            return

        def still_available():
            current = self._current_chat
            return bool(service is self._service and current and current.key == chat.key
                        and accepts(current, "messageDocument"))

        dialog = wx.FileDialog(self, self.i18n.t("telegram_choose_attachment"),
                               style=wx.FD_OPEN | wx.FD_FILE_MUST_EXIST)
        try:
            if dialog.ShowModal() != wx.ID_OK:
                return
            path = dialog.GetPath()
        finally:
            dialog.Destroy()
        if not still_available():
            return
        with wx.TextEntryDialog(self, self.i18n.t("telegram_attachment_caption"),
                                self.i18n.t("telegram_choose_attachment"), style=wx.OK | wx.CANCEL | wx.TE_MULTILINE) as prompt:
            if prompt.ShowModal() != wx.ID_OK or not still_available():
                return
            caption = prompt.GetValue().strip()
        try:
            future = service.send_document(chat.key, path, caption)
        except (OSError, ValueError):
            self._set_status("telegram_action_failed")
            return
        self._set_status("status_pending", announce=False)
        self._after_operation(future, valid=still_available)

    def _on_back(self, event=None):
        if self._voice_pending():
            return
        from main_window.combined_chats import return_to_combined_chats

        if return_to_combined_chats(self.main_window):
            self._close_current_chat()
            return
        self._close_current_chat()
        self._show_pane("chats")

    def _close_current_chat(self):
        getattr(self, "_telegram_temporary_bookmarks", {}).clear()
        self._dismiss_telegram_mentions()
        self._dismiss_inline_bot()
        self._bot_menu_followup = None
        self._stop_sending_activity()
        self._stop_playback()
        self._cancel_history_refresh()
        if self._service is not None and self._current_chat is not None:
            if self._current_chat.shows_ads:
                self._clear_chat_sponsor()
            key = self._current_chat.key
            draft = self.composer.GetValue()
            if draft or self._reply_to is not None:
                self._drafts[key] = (draft, self._reply_to)
            else:
                self._drafts.pop(key, None)
            self._service.close_chat(key)
        self._current_chat = None
        self._refresh_mention_buttons()
        self._reset_history()
        self._last_viewed_message = None
        self._unread_after = self._unread_row = None
        self._unread_hint = 0
        self._set_message_rows([])
        self._reply_to = None
        self.reply_status.SetLabel("")
