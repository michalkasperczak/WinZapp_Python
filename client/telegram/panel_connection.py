"""Losing the connection to Telegram and getting it back, and a Telegram
session that ends by itself: said whichever messenger is on screen, as for
WhatsApp (main_window/connection.py). And whether the user is online."""

from __future__ import annotations

import time

import wx

from .panel_read_state import user_away
from .reaction_notice import window_in_front
from .toasts import ToastTarget, announce

#: TDLib reconnects by itself, mostly within seconds. A connection is
#: reported lost when it is still down after this many looks, this far apart:
#: a single timer set before the computer slept would go off as it wakes up.
LOST_CHECK_MS = 5000
LOST_CHECKS = 3
#: A session whose receiver stopped is started again once, after this long...
RESTART_AFTER_MS = 5000
#: ... and again only when it then worked for this many seconds.
RESTART_AGAIN_AFTER = 600
#: Seconds since the user was last here before Telegram shows them offline, so
#: that Alt+Tab there and back changes nothing.
OFFLINE_AFTER = 5


def user_is_here(window) -> bool:
    """WhatsApp's rule for "online" (main_window/window_lifecycle.py): the
    window is in front and the user is not away."""
    return window_in_front(window) and not user_away(window)


class TelegramConnectionMixin:
    _connection_check = None
    _connection_checks = 0
    _connection_lost = False  # and reported
    _signed_out = False
    _restarted_at = None
    _here_at = float("-inf")

    def _on_connection_state(self, state):
        if state in ("connectionStateReady", "connectionStateUpdating"):
            self._stop_connection_checks()
            if self._connection_lost and state == "connectionStateReady":
                self._connection_lost = False
                self._set_status("telegram_connection_restored", everywhere=True)
        elif self._connection_check is None and not self._connection_lost:
            self._connection_check = wx.CallLater(LOST_CHECK_MS, self._check_connection)

    def _stop_connection_checks(self):
        call, self._connection_check = self._connection_check, None
        self._connection_checks = 0
        if call is not None:
            call.Stop()

    def _check_connection(self):
        self._connection_check = None
        window = self.main_window
        if (not self or self.IsBeingDeleted() or getattr(self._service, "authorization_state", None)
                != "authorizationStateReady" or getattr(window, "_user_offline", False)):
            self._connection_checks = 0
            return
        self._connection_checks += 1
        if self._connection_checks < LOST_CHECKS:
            self._connection_check = wx.CallLater(LOST_CHECK_MS, self._check_connection)
            return
        self._connection_checks = 0
        self._connection_lost = True
        announce = not getattr(window, "background_mode", False) and window._announce_sync_events_enabled()
        if announce:
            window.offline_mode_sound.play()
        self._set_status("telegram_connection_lost", announce=announce, everywhere=True)

    def apply_offline_mode(self):
        """Follow the offline mode the user turned on or off (not the one
        WhatsApp's lost connection turns on)."""
        self.sync_online()
        service = self._service
        offline = bool(getattr(self.main_window, "_user_offline", False))
        if service is None or service.offline == offline:
            return
        if offline and service.authorization_state != "authorizationStateReady":
            return  # Nobody could sign in. It goes offline once signed in.

        def refused():
            service.offline = not offline
            if offline:
                self.main_window.output(self.i18n.t("telegram_offline_failed"))

        self._after_operation(service.set_offline(offline), failed=None, fallback=refused)
        if offline:
            self._leave_voice_to_telegram()

    def sync_online(self):
        """Have Telegram show the user online while they are here. Called also
        every few seconds (main_window/away.py)."""
        service, window = self._service, self.main_window
        if getattr(service, "authorization_state", None) != "authorizationStateReady":
            return
        online = not (getattr(window, "_user_offline", False) or getattr(window, "_shutting_down", False))
        if online:
            now = time.monotonic()
            if user_is_here(window):
                self._here_at = now
            online = now - self._here_at < OFFLINE_AFTER
        service.set_online(online)

    def _session_over(self, key, *, keep_pane=False):
        """In the background with a sound and a Windows notification, as it
        is what nobody would otherwise know of until they look."""
        window = self.main_window
        in_front = window_in_front(window)
        show = self._set_status if keep_pane else self._connection_problem
        show(key, announce=in_front, everywhere=True)
        if not in_front:
            window.error_sound.play()
            announce(window, self.i18n.t(key), ToastTarget(), names_chat=False)

    def _session_failed(self):
        """Nothing is received any more. Start the session again, once."""
        now = time.monotonic()
        restart = self._restarted_at is None or now - self._restarted_at > RESTART_AGAIN_AFTER
        self._leave_voice_to_telegram()
        # A voice message not sent yet goes on, in its chat, into the next session.
        voice = restart and self._voice_pending()
        if not voice:
            self.close()
        self._connection_lost = True  # so that its return is said everywhere
        self._session_over("telegram_connection_error", keep_pane=voice)
        if restart:
            self._restarted_at = now
            wx.CallLater(RESTART_AFTER_MS, self._restart_session, self._connection_generation, self._service)

    def _restart_session(self, generation, failed):
        if (self and not self.IsBeingDeleted() and generation == self._connection_generation
                and self._service is failed and not getattr(self.main_window, "_shutting_down", False)):
            if failed is not None:
                self.close(keep_voice=True)
                self._connection_lost = True
            self._connect()

    def _voice_keeps_chat(self):
        """A session that starts again leaves the chat of a voice message on screen."""
        return self._voice_pending() and self.messages_pane.IsShown()
