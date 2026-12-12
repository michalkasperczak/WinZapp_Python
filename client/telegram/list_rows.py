"""Update native rows by identity so an incoming event does not replace focus."""

import wx

from core.list_row_diff import plan_row_diff

#: After the result of the command that took the row away.
SAY_ROW_MS = 600


def focused_index(control):
    if not control.GetItemCount():
        return -1
    focused = control.GetFocusedItem()
    return focused if focused >= 0 else control.GetFirstSelected()


def focus_row(control, index, *, take_focus=False):
    if 0 <= index < control.GetItemCount():
        if control.GetFocusedItem() != index:
            control.Focus(index)
        if control.GetFirstSelected() != index:
            control.Select(index)
        if take_focus:
            control.EnsureVisible(index)
    if take_focus and not control.HasFocus():
        control.SetFocus()


def say_new_row(control, row_at_cursor, say):
    """The row under the cursor has gone and another has come under it, often
    at the same place, which a screen reader does not notice: the next key,
    such as Delete, would be about a row nobody has heard of. *row_at_cursor*
    gives its key and text. Not where the user is elsewhere by then."""
    if not control.HasFocus():
        return
    key, _ = row_at_cursor()

    def later():
        if control and control.HasFocus():
            current, text = row_at_cursor()
            if current == key and text:
                say(text)

    wx.CallLater(SAY_ROW_MS, later)


def nearest_kept(previous, current, index):
    """Where the cursor goes when its row (at *index* in *previous*) is gone:
    to the nearest row above it that stayed, else below it, as in a WhatsApp
    chat; -1 when none stayed."""
    if not 0 <= index < len(previous):
        return -1
    indices = {row.key: position for position, row in enumerate(current)}
    near = (*reversed(previous[:index]), *previous[index:])
    return next((indices[row.key] for row in near if row.key in indices), -1)


def sync_rows(control, previous, current, *, fallback=-1, text_limit=None):
    old_index = focused_index(control)
    old_key = previous[old_index].key if 0 <= old_index < len(previous) else None
    new_indices = {row.key: index for index, row in enumerate(current)}
    target = new_indices.get(old_key, fallback)
    if previous == current:
        return target

    def text(row):
        return row.label if text_limit is None else row.label[:text_limit]

    before = {row.key: text(row) for row in previous}
    deletes, inserts = plan_row_diff([row.key for row in previous], [row.key for row in current])
    inserted = set(inserts)
    control.Freeze()
    try:
        for index in deletes:
            control.DeleteItem(index)
        for index in inserts:
            control.InsertItem(index, text(current[index]))
        for index, row in enumerate(current):
            if index not in inserted and before[row.key] != (value := text(row)):
                control.SetItemText(index, value)
        if target != old_index or deletes or inserts:
            focus_row(control, target)
    finally:
        control.Thaw()
    return target
