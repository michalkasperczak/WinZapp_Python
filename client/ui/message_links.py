"""Native link controls and shortcuts shared by both conversation services."""

import pyperclip
import wx
import wx.adv

from ui.accessible import AccessibleMessagesListControl
from ui.shortcut_bindings import command_key_event, popup_item_label


class _AccessibleLink(wx.Accessible):
    """The native shape of a SysLink, a client area with one link in it.

    Windows reports focus on the link, child 1. Only the names differ from
    the native ones, which double every "&" in the address.
    """

    def __init__(self, address):
        super().__init__()
        self.address = address

    def GetChildCount(self):
        return wx.ACC_OK, 1

    def GetChild(self, childId):
        return wx.ACC_OK, self if childId == 0 else None

    def GetName(self, childId):
        return wx.ACC_OK, self.address

    def GetRole(self, childId):
        return wx.ACC_OK, wx.ROLE_SYSTEM_LINK if childId else wx.ROLE_SYSTEM_CLIENT

    def GetState(self, childId):
        if childId == 0:
            return wx.ACC_NOT_IMPLEMENTED, 0
        focused = wx.ACC_STATE_SYSTEM_FOCUSED if self.GetWindow().HasFocus() else 0
        return wx.ACC_OK, wx.ACC_STATE_SYSTEM_FOCUSABLE | focused

    def GetLocation(self, elementId):
        return wx.ACC_OK, self.GetWindow().GetScreenRect()

    def DoDefaultAction(self, childId):
        if childId == 0:
            return wx.ACC_NOT_IMPLEMENTED
        window = self.GetWindow()
        wx.PostEvent(window, wx.adv.HyperlinkEvent(window, window.GetId(), self.address))
        return wx.ACC_OK


class _AccessibleLinkList(AccessibleMessagesListControl):
    def __init__(self, label, links):
        super().__init__(label)
        self.links = tuple(links)

    def GetName(self, childId):
        if 1 <= childId <= len(self.links):
            return wx.ACC_OK, self.links[childId - 1]
        return super().GetName(childId)


class MessageLinksMixin:
    def _create_message_links(self, parent, sizer):
        self._links_panel = wx.Panel(parent)
        self._links_label = wx.StaticText(self._links_panel, label=self.main_window.i18n.t("links_section_label"))
        self._links_sizer = wx.BoxSizer(wx.VERTICAL)
        self._links_sizer.Add(self._links_label, 0, wx.LEFT | wx.TOP, 3)
        self._links_panel.SetSizer(self._links_sizer)
        self._links_panel.Hide()
        self._links_list = None
        self._link_ctrl = None
        self._current_links = []
        sizer.Add(self._links_panel, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 5)

    def _update_links_panel(self, links: list):
        """Rebuild the link controls below the messages list.

        A single link keeps the existing HyperlinkCtrl tab-stop. Two or
        more are shown as one navigable list instead (issue #65) — users
        previously had to Tab/Shift+Tab through every link in a message as
        its own separate stop. Up/Down move between them (native ListCtrl
        behaviour also gives Home/End for free), and Ctrl+C copies just the
        focused link.
        """
        parent = self._links_panel.GetParent()
        # Destroy all child controls except the static label (first item)
        for child in list(self._links_panel.GetChildren()):
            if child is not self._links_label:
                child.Destroy()
        # Remove all items except the first (label) from the sizer
        while self._links_sizer.GetItemCount() > 1:
            self._links_sizer.Remove(1)
        self._links_list = None
        self._link_ctrl = None

        if not links:
            self._links_panel.Hide()
            self._current_links = []
            if parent.IsShown():
                parent.Layout()
            return

        self._current_links = links
        i18n = self.main_window.i18n

        if len(links) == 1:
            self._links_label.SetLabel(i18n.t("links_section_label"))
            url = links[0]
            ctrl = wx.adv.HyperlinkCtrl(
                self._links_panel,
                id=wx.ID_ANY,
                label=url,
                url=url,
                style=wx.adv.HL_DEFAULT_STYLE,
            )
            ctrl.SetAccessible(_AccessibleLink(url))
            ctrl.Bind(wx.adv.EVT_HYPERLINK, self._on_hyperlink_open)
            ctrl.Bind(wx.EVT_KEY_DOWN,  self._on_link_key_down)
            ctrl.Bind(wx.EVT_CONTEXT_MENU, self._on_link_context_menu)
            self._links_sizer.Add(ctrl, 0, wx.LEFT | wx.BOTTOM, 3)
            self._link_ctrl = ctrl
        else:
            self._links_label.SetLabel(i18n.t("links_list_label"))
            lst = wx.ListCtrl(
                self._links_panel,
                style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER,
            )
            label = i18n.t("links_list_label")
            lst.InsertColumn(0, label, width=400)
            lst.SetAccessible(_AccessibleLinkList(label, links))
            lst.Freeze()
            try:
                for url in links:
                    lst.Append((url,))
            finally:
                lst.Thaw()
            lst.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_links_list_activated)
            lst.Bind(wx.EVT_KEY_DOWN, self._on_links_list_key_down)
            lst.Bind(wx.EVT_CONTEXT_MENU, self._on_link_context_menu)
            lst.Focus(0)
            lst.Select(0)
            self._links_sizer.Add(lst, 0, wx.EXPAND | wx.LEFT | wx.BOTTOM, 3)
            self._links_list = lst

        self._links_panel.Show()
        self._links_panel.Layout()
        if parent.IsShown():
            parent.Layout()

    def _link_url_for(self, window) -> str:
        """The URL a link control is showing, or "" when it is not one.

        Two shapes to recognise, because _update_links_panel() builds two: the
        HyperlinkCtrl a single link gets, and the list two or more share —
        where the URL is whichever row is selected, not the control itself.

        Identity comparison rather than isinstance: only the controls THIS
        panel built for the focused message count, and both attributes are
        cleared on every rebuild, so a stale reference can never match a live
        window.
        """
        if window is None:
            return ""
        lst = getattr(self, "_links_list", None)
        if lst is not None and window is lst:
            links = getattr(self, "_current_links", None) or []
            try:
                index = lst.GetFirstSelected()
            except Exception:
                return ""
            return links[index] if 0 <= index < len(links) else ""
        ctrl = getattr(self, "_link_ctrl", None)
        if ctrl is not None and window is ctrl:
            try:
                return ctrl.GetURL()
            except Exception:
                return ""
        return ""

    def _focused_link_url(self) -> str:
        """The URL of the link control that currently has keyboard focus, or
        "" when focus is anywhere else.

        This is what lets Ctrl+C mean the link rather than the message. The
        shortcut is an accelerator (ID_CTRL_C -> _on_accel_copy_message), and
        wxMSW translates accelerators before the focused control ever sees a
        key event, so the links list's own Ctrl+C handler below could not
        win — it was written and then silently outranked. Asking who has
        focus is the only reading available to a handler that runs first.

        Never raises. This is now the first statement of the Ctrl+C handler,
        so anything escaping it would take copying with it — and answering ""
        degrades to exactly the behaviour this replaces (copy the message),
        which is the safe direction to fail in.
        """
        try:
            return self._link_url_for(wx.Window.FindFocus())
        except Exception:
            return ""

    def _copy_focused_link(self, url: str) -> None:
        """Copy one link and say so, naming it.

        The address is spoken because a bare "link copiado" is ambiguous
        exactly where this is used: on a message carrying several links, the
        confirmation is the only way a screen-reader user can tell which of
        them landed on the clipboard.
        """
        i18n = self.main_window.i18n
        try:
            pyperclip.copy(url)
        except Exception:
            self.main_window.output(i18n.t("msg_copy_error"))
            return
        self.main_window.output(i18n.t("link_copied").format(url=url))

    def _link_menu_actions(self, url):
        return [("open_link", self._activate_link), ("copy_link", self._copy_focused_link)]

    def _on_link_context_menu(self, event):
        url = self._link_url_for(event.GetEventObject())
        if not url:
            event.Skip()
            return
        window = self.main_window
        menu = wx.Menu()
        try:
            for key, action in self._link_menu_actions(url):
                label = window.i18n.t(key)
                if key == "copy_link":
                    label = popup_item_label(window, label, "links.copy")
                item = menu.Append(wx.ID_ANY, label)
                self.Bind(wx.EVT_MENU, lambda event, handler=action: handler(url), item)
            self.PopupMenu(menu)
        finally:
            menu.Destroy()

    def _on_hyperlink_open(self, event):
        self._activate_link(event.GetURL())

    def _on_link_key_down(self, event):
        """Ensure Space and Enter activate a focused HyperlinkCtrl, and that
        Ctrl+C copies the link rather than the message.

        The Ctrl+C branch is a fallback, not the mechanism: the accelerator
        normally consumes the key before this handler runs (see
        _focused_link_url()). It is here so the behaviour does not depend on
        that ordering, and so removing the accelerator would not silently take
        the feature with it."""
        event = command_key_event(self, 'links', event)
        kc = event.GetKeyCode()
        if kc in (wx.WXK_RETURN, wx.WXK_SPACE, wx.WXK_NUMPAD_ENTER):
            self._activate_link(event.GetEventObject().GetURL())
            return
        if event.ControlDown() and kc == ord("C"):
            url = self._link_url_for(event.GetEventObject())
            if url:
                self._copy_focused_link(url)
                return
        event.Skip()

    def _on_links_list_activated(self, event):
        """Enter (or a double-click) on a link row opens it."""
        idx = event.GetIndex()
        if 0 <= idx < len(self._current_links):
            self._activate_link(self._current_links[idx])

    def _on_links_list_key_down(self, event):
        """Space also opens the focused link; Ctrl+C copies just its URL."""
        event = command_key_event(self, 'links', event)
        kc = event.GetKeyCode()
        if kc in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_SPACE):
            idx = self._links_list.GetFirstSelected()
            if 0 <= idx < len(self._current_links):
                self._activate_link(self._current_links[idx])
            return
        if event.ControlDown() and kc == ord("C"):
            # Same fallback status as _on_link_key_down()'s: the accelerator
            # gets the key first, so this rarely runs.
            url = self._link_url_for(self._links_list)
            if url:
                self._copy_focused_link(url)
            return
        event.Skip()
