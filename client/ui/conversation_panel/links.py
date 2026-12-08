"""WhatsApp message links and in-app invitation handling."""

import os

import wx

from core.call_links import parse_call_link
from core.group_invitation_link import invitation_code
from ui.conversation_panel.text_helpers import _URL_RE
from ui.message_links import MessageLinksMixin


class LinksMixin(MessageLinksMixin):
    @staticmethod
    def _extract_links(text: str) -> list:
        """Return deduplicated list of URLs found in *text*."""
        matches = _URL_RE.findall(text)
        seen = set()
        out  = []
        for m in matches:
            # Strip trailing punctuation that is not part of the URL
            m = m.rstrip('.,;:!?)\'"\\>]')
            if m and m not in seen:
                seen.add(m)
                out.append(m)
        return out

    def _message_own_links(self, msg) -> list:
        """Links *msg* itself carries, never the ones inside the quote it replies to.

        A reply's rendered row ends with the quoted message's preview, so a
        link in the message being answered used to become a Tab stop of the
        reply — and, with one link of its own, pushed the pair into the
        two-or-more links list. Both belong to the quoted message's own row.
        """
        return self._extract_links(
            self._render_message_line(msg, include_quoted_preview=False)
        )

    def _link_menu_actions(self, url):
        actions = []
        if invitation_code(url):
            actions.append(("group_join_title", self._join_group_from_link))
        if parse_call_link(url)[1]:
            actions.append(("call_link_join_menu", self._join_call_from_link))
        actions.extend((("open_link", self._open_link), ("copy_link", self._copy_focused_link)))
        return actions

    @staticmethod
    def _open_link(url: str):
        """Open a link URL in the system's default application."""
        try:
            os.startfile(url)
        except Exception:
            wx.LaunchDefaultBrowser(url)

    def _join_group_from_link(self, url: str):
        """Preview the group a WhatsApp invitation link leads to; the user
        decides there whether to join."""
        from ui.dialogs.group_join_dialog import join_group_by_link
        join_group_by_link(self.main_window, self.main_window, url)

    def _join_call_from_link(self, url: str):
        """Join the call of a WhatsApp call link, after asking (it starts the
        microphone, and someone else's call is joined at once)."""
        self.main_window.join_call_link(url, confirm_parent=self)

    def _activate_link(self, url: str):
        """Enter, Space or a click on a link.

        A WhatsApp group invitation and a WhatsApp call link are answered
        here, in WinZapp: the browser would only show a page whose one button
        asks for a WhatsApp app. Every other link goes to the system's default
        application."""
        if invitation_code(url):
            self._join_group_from_link(url)
        elif parse_call_link(url)[1]:
            self._join_call_from_link(url)
        else:
            self._open_link(url)
