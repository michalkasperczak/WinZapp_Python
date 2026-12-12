"""Telegram's part of the unread count in the window title and on the tray icon."""

from __future__ import annotations

import time

import wx

from core.listed_chats import channels_listed
from core.unread_badge import counts_toward_badge

#: Telegram updates arrive in bursts; the title and the tray icon follow soon
#: after the first, but at this pace: an icon that changes may be read aloud.
REFRESH_MS = 1000
REDRAW_MS = 6000


def telegram_unread(window) -> list[tuple[str, int]]:
    """The name and the unread messages of each Telegram chat that counts,
    under the settings WhatsApp's count follows. As with WhatsApp, channels
    count only when Settings puts them in the chat list."""
    service = getattr(getattr(window, "telegram_panel", None), "_service", None)
    if service is None or service.authorization_state != "authorizationStateReady":
        return []
    return [(title or window.i18n.t("telegram_unnamed_chat"), unread)
            for title, unread, archived, muted in service.unread_chats(channels=channels_listed(window.settings))
            if counts_toward_badge(window.settings, archived=archived, muted=muted)]


class TelegramUnreadBadgeMixin:
    _badge_call = None
    _badge_shown = []
    _badge_drawn_at = float("-inf")

    def _schedule_unread_badge(self):
        if self._badge_call is None:
            since = (time.monotonic() - self._badge_drawn_at) * 1000
            self._badge_call = wx.CallLater(int(max(REFRESH_MS, REDRAW_MS - since)), self._refresh_unread_badge)

    def _refresh_unread_badge(self):
        self._badge_call = None
        window = self.main_window
        if not self or self.IsBeingDeleted() or getattr(window, "_shutting_down", False):
            return
        unread = telegram_unread(window)
        if unread != self._badge_shown:
            self._badge_shown = unread
            self._badge_drawn_at = time.monotonic()
            window._update_title()
