"""Update native rows by identity so an incoming event does not replace focus."""

from core.list_row_diff import plan_row_diff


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
