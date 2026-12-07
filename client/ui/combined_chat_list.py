"""A native list that asks for conversation text on demand."""

import wx

from telegram.list_rows import focus_row, focused_index
from ui.accessible import AccessibleMessagesListControl


class AccessibleCombinedChatList(AccessibleMessagesListControl):
    def __init__(self, label, control):
        super().__init__(label)
        self.control = control

    def GetChildCount(self):
        return wx.ACC_OK, self.control.GetItemCount()

    def GetChild(self, childId):
        if 1 <= childId <= self.control.GetItemCount():
            return wx.ACC_OK, None
        return wx.ACC_NOT_IMPLEMENTED, None

    def GetName(self, childId):
        if 1 <= childId <= self.control.GetItemCount():
            return wx.ACC_OK, self.control.OnGetItemText(childId - 1, 0)
        return super().GetName(childId)

    def GetRole(self, childId):
        if 1 <= childId <= self.control.GetItemCount():
            return wx.ACC_OK, wx.ROLE_SYSTEM_LISTITEM
        return super().GetRole(childId)


class CombinedChatList(wx.ListCtrl):
    def __init__(self, parent, label_for):
        super().__init__(parent, style=wx.LC_REPORT | wx.LC_SINGLE_SEL | wx.LC_NO_HEADER | wx.LC_VIRTUAL)
        self._label_for = label_for
        self._chats = ()
        self._painted = {}
        self.InsertColumn(0, "")

    def set_accessible_label(self, label):
        self.SetName(label)
        self.SetAccessible(AccessibleCombinedChatList(label, self))

    def OnGetItemText(self, item, column):
        if column == 0 and 0 <= item < len(self._chats):
            return self._label_for(self._chats[item])[:511]
        return ""

    def replace_rows(self, rows, selected_key):
        current = focused_index(self)
        target = next((index for index, row in enumerate(rows) if row.key == selected_key), 0)
        count_changed = self.GetItemCount() != len(rows)
        change_selection = rows and (current != target or self.GetFirstSelected() != target)
        self._chats = rows
        if count_changed or change_selection:
            self.Freeze()
            try:
                if count_changed:
                    self.SetItemCount(len(rows))
                focus_row(self, target)
                if rows and current != target and self.HasFocus():
                    self.EnsureVisible(target)
            finally:
                self.Thaw()
        if count_changed:
            self._painted.clear()
            self.Refresh(eraseBackground=False)
        else:
            # An unread counter or a move further down must not invalidate
            # every row in the viewport.
            self.refresh_visible()

    def refresh_visible(self):
        count = self.GetItemCount()
        first = max(0, self.GetTopItem()) if count else 0
        last = min(count, first + max(1, self.GetCountPerPage()) + 1)
        visible = dict.fromkeys(range(first, last))
        focused = focused_index(self)
        if 0 <= focused < count:
            visible[focused] = None
        current = {index: (self._chats[index].key, self.OnGetItemText(index, 0)) for index in visible}
        for index, new in current.items():
            if self._painted.get(index) != new:
                self.RefreshItem(index)
        self._painted = current
