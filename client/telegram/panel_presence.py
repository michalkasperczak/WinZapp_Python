"""Telegram typing and voice recording indicators for a chat or topic."""

from __future__ import annotations

from time import monotonic, time

import wx

from core.group_activity import group_activity_text
from core.locale_format import preview_time_text
from main_window.group_activity import multiple_enabled
from ui.conversation_panel.typing_row import typing_row_enabled, typing_row_text

from .models import ChatKey, forum_topic_id


_ACTIONS = {"chatActionTyping": "composing", "chatActionRecordingVoiceNote": "recording"}
_SPOKEN = {"composing": "announce_typing", "recording": "announce_recording"}
_EXPIRES = 10


class TelegramPresenceMixin:
    def _init_presence(self):
        self._presence_by_chat = {}
        self._expire_presence_call = None
        self._sent_presence = None
        self._sent_presence_call = None

    def _handle_chat_action(self, data):
        service = self._service
        sender = data.get("sender_id") or {}
        sender_id = sender.get("user_id") or sender.get("chat_id")
        chat_id = data.get("chat_id")
        if service is None or not chat_id or not sender_id or sender.get("user_id") == service.own_user_id:
            return
        key = ChatKey("telegram", self.account_id, chat_id, forum_topic_id(data))
        action = _ACTIONS.get((data.get("action") or {}).get("@type"))
        state = self._presence_by_chat.setdefault(key, {})
        identity = sender.get("@type"), sender_id
        before = state.get(identity)
        now = monotonic()
        if before and before[2] <= now:
            before = None
        if action:
            profile = service.member_identity(sender)
            chat = service.chat(key)
            name = profile.title if profile and profile.title else chat.title if chat and not chat.is_group else ""
            state[identity] = (name, action, now + _EXPIRES)
        else:
            state.pop(identity, None)
        if not state:
            self._presence_by_chat.pop(key, None)
        if not before or before[1] != action:
            current = self._current_chat
            if current and current.key == key and self.messages_pane.IsShownOnScreen():
                settings = self.main_window.settings.get("speech_content", {})
                if action and settings.get(_SPOKEN[action], True) and self.main_window.IsActive():
                    if chat and chat.is_group and multiple_enabled(self.main_window):
                        entries = [entry[:2] for entry in state.values() if settings.get(_SPOKEN[entry[1]], True)]
                        text = group_activity_text(entries, self.i18n.t)
                    else:
                        text = typing_row_text([state[identity][:2]], self.i18n.t)
                    if text:
                        self.main_window.output(text)
                if typing_row_enabled(self.main_window.settings):
                    self._refresh_messages()
            self._schedule_chat_refresh()
        if self._expire_presence_call is None and self._presence_by_chat:
            self._expire_presence_call = wx.CallLater(1000, self._remove_expired_presence)

    def _remove_expired_presence(self):
        self._expire_presence_call = None
        if self.IsBeingDeleted():
            return
        now = monotonic()
        updated = {}
        for key, entries in self._presence_by_chat.items():
            fresh = {sender: entry for sender, entry in entries.items() if entry[2] > now}
            if fresh:
                updated[key] = fresh
        if updated != self._presence_by_chat:
            self._presence_by_chat = updated
            self._schedule_chat_refresh()
            if self.messages_pane.IsShownOnScreen() and typing_row_enabled(self.main_window.settings):
                self._refresh_messages()
        if updated:
            self._expire_presence_call = wx.CallLater(1000, self._remove_expired_presence)

    def _activity_text(self, chat, *, include_topics=False):
        entries = []
        for key, participants in self._presence_by_chat.items():
            if key == chat.key or (include_topics and key.chat_id == chat.key.chat_id):
                entries.extend(entry[:2] for entry in participants.values() if entry[2] > monotonic())
        return typing_row_text(entries, self.i18n.t)

    def _speak_telegram_presence(self, view=None):
        if view == "shared_chats":
            chat = self._chat_in_view(view)
        else:
            chat = (self._selected_chat() if wx.Window.FindFocus() is self.chats_list
                    else self._current_chat or self._selected_chat())
        text = self._activity_text(chat, include_topics=chat.key.topic_id is None) if chat else ""
        if not text and chat and self._service is not None:
            identity = self._service.chat_identity(chat.key)
            if identity and identity.online_until > time():
                text = self.i18n.t("presence_online")
            elif identity and identity.last_seen:
                stamp = preview_time_text(identity.last_seen, self.i18n)
                text = self.i18n.t("presence_last_seen").format(time=stamp)
        self.main_window.output(text or self.i18n.t("presence_unavailable"), interrupt=True)

    def _on_telegram_composer_changed(self, event):
        event.Skip()
        self._update_telegram_mentions()
        self._update_inline_bot()
        if self._current_chat and self.IsShownOnScreen() and not self._voice_pending():
            # As in Telegram, searching with a bot is not typing a message.
            if self.composer.GetValue().strip() and not self._composing_inline_query():
                self._send_activity("chatActionTyping")
            else:
                self._stop_sending_activity()

    def _send_activity(self, action):
        if self._service is None or not self._current_chat or not self._current_chat.can_send:
            return
        key = self._current_chat.key
        now = monotonic()
        previous = self._sent_presence
        if previous is None or previous[:2] != (key, action) or now - previous[2] >= 4:
            self._service.chat_action(key, "sendChatAction", action={"@type": action}, business_connection_id="")
            self._sent_presence = key, action, now
        if self._sent_presence_call is not None:
            self._sent_presence_call.Stop()
        self._sent_presence_call = wx.CallLater(4200, self._finish_sent_activity)

    def _finish_sent_activity(self):
        self._sent_presence_call = None
        if self._voice_state == "recording" and self.IsShownOnScreen():
            self._send_activity("chatActionRecordingVoiceNote")
        else:
            self._stop_sending_activity()

    def _stop_sending_activity(self):
        if self._sent_presence_call is not None:
            self._sent_presence_call.Stop()
            self._sent_presence_call = None
        previous, self._sent_presence = self._sent_presence, None
        if self._service is not None and previous is not None:
            self._service.chat_action(previous[0], "sendChatAction", action={"@type": "chatActionCancel"},
                                      business_connection_id="")

    def _reset_presence(self):
        self._stop_sending_activity()
        if self._expire_presence_call is not None:
            self._expire_presence_call.Stop()
            self._expire_presence_call = None
        self._presence_by_chat.clear()
