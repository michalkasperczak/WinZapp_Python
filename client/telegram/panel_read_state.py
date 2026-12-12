"""When WinZapp marks a Telegram chat read: when WhatsApp marks its open
conversation read (ui/conversation_panel/conversation_navigation.py,
main_window/message_events.py, main_window/away.py).

Opening a chat reads it, the messages past the first page as they load. A
message arriving in the open chat is read at once while the chat is on screen,
WinZapp has been in front for 5 seconds, the user is not away, TDLib is not
catching up after a start or a network drop and no unread message before it is
still to be loaded. Back from away, the open chat is read, also when the key
that brings the user back closes it. A message arriving while WinZapp is in
the background stays unread until the user reaches it in the list (the focused
row is viewed, panel_chats.py) or opens the chat again. In a forum topic only
that topic is read (requests.view_messages). Ctrl+Alt+Shift+M reads every chat.
"""

from __future__ import annotations

import time

from .panel_dialogs import confirm
from .reaction_notice import window_in_front
from .toasts import clear_all_toasts

#: Seconds WinZapp must have been in front before a message arriving in the
#: open chat counts as read: WhatsApp's guard against reading what came in
#: just before the user came back.
READ_ON_ARRIVAL_AFTER = 5.0


def user_away(window) -> bool:
    return bool(getattr(window, "is_user_away", lambda: False)())


class TelegramReadStateMixin:
    #: (chat key, message id) that arrived while the user was away, to read
    #: when they come back.
    _read_after_away = None
    #: Whether unread messages follow the newest one loaded (panel_history.py).
    _unread_ahead = ""
    #: A message that arrived before the unread ones above it were loaded, to
    #: be read once they are.
    _read_when_loaded = 0

    def _chat_on_screen_in_front(self):
        """The open chat is the one on screen, in the window in front."""
        return bool(self._service is not None and self._current_chat is not None
                    and self.IsShownOnScreen() and self.messages_pane.IsShown() and window_in_front(self.main_window))

    def _read_latest_messages(self):
        """Mark the open chat read up to its newest message, on the user's
        other devices too."""
        newest = next((message for message in reversed(self._messages)
                       if message.message_id > 0 and not message.send_state), None)
        if self._service is not None and self._current_chat is not None and newest is not None:
            self._service.view_messages(self._current_chat.key, [newest.message_id], force_read=True)

    def _read_chat_on_open(self):
        """Opening a chat reads it. The unread row keeps showing where the
        unread messages began."""
        chat = self._current_chat
        if self._service is None or chat is None:
            return
        if chat.unread_count:
            self._read_latest_messages()
        if chat.is_marked_as_unread:
            # TDLib reading a forum topic leaves the chat's mark, so it is cleared here too.
            self._service.chat_action(chat.key, "toggleChatIsMarkedAsUnread", is_marked_as_unread=False)

    def _read_arrived_message(self, message_id, date=None):
        """A message arriving in the open chat (its topic, in a forum)."""
        window = self.main_window
        if not (type(message_id) is int and message_id > 0 and self._chat_on_screen_in_front()
                and time.time() - getattr(window, "_last_activation_time", 0) >= READ_ON_ARRIVAL_AFTER):
            return
        live = getattr(self._service, "message_is_live", None)
        if live is not None and not live(date):
            return  # Missed while offline: unread, as WhatsApp leaves it.
        if user_away(window):
            self._read_after_away = self._current_chat.key, message_id
            return
        if self._unread_ahead or not self._history_ready:
            # Read now, it would take with it the unread ones not loaded yet.
            self._read_when_loaded = max(self._read_when_loaded, message_id)
            return
        self._service.view_messages(self._current_chat.key, [message_id], force_read=True)

    def _read_loaded_arrival(self):
        """Read what arrived while the history loaded, once it is all there."""
        if (self._read_when_loaded and self._history_at_latest
                and any(message.message_id >= self._read_when_loaded for message in self._messages)):
            self._read_when_loaded = 0
            self._read_latest_messages()

    def read_open_chat_after_away(self):
        """Back from away: what came into the open chat meanwhile is read."""
        self._read_after_away = None
        if not self._chat_on_screen_in_front() or user_away(self.main_window):
            return
        current = self._service.chat(self._current_chat.key)
        if current is not None and current.unread_count:
            self._read_latest_messages()

    def mark_all_chats_read(self):
        """WhatsApp's "Mark all chats as read", for Telegram's chats: the
        archive and the channels too, as WhatsApp's covers its archive."""
        service = self._service
        if getattr(service, "authorization_state", None) != "authorizationStateReady":
            self.main_window.output(self.i18n.t("telegram_command_unavailable_here"), interrupt=True)
            return
        count = service.unread_chat_count()
        if not count:
            self.main_window.output(self.i18n.t("telegram_mark_all_read_none"), interrupt=True)
            return
        if (not self._confirm_mark_all_read(count) or self._service is not service
                or service.authorization_state != "authorizationStateReady"):
            return

        def done(_):
            clear_all_toasts(self.main_window)
            self._refresh_unread_badge()
            self._set_status("telegram_mark_all_read_done", count=count)

        chats, archive = service.read_all_chats()
        self._after_operation(chats, lambda _: self._after_operation(archive, done))

    def _confirm_mark_all_read(self, count):
        """Always asked, unlike WhatsApp's: it cannot be undone."""
        t = self.i18n.t
        return confirm(self, t("telegram_mark_all_read_confirm").format(count=count), t("menu_mark_all_read"))

    def _read_before_closing(self):
        """The key that ends being away can be the one closing the chat
        (Escape), and the return from away is handled after it: read what
        came in while away now, while the chat is still open. So too what
        arrived a moment ago and has not been shown yet."""
        pending, self._read_after_away = self._read_after_away, None
        arrived, self._read_when_loaded = self._read_when_loaded, 0
        chat = self._current_chat
        if self._service is None or chat is None or self._unread_ahead or not self._history_ready:
            return
        if pending is not None and pending[0] == chat.key and not user_away(self.main_window):
            arrived = max(arrived, pending[1])
        if arrived:
            self._service.view_messages(chat.key, [arrived], force_read=True)
