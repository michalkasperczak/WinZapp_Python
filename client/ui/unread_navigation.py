"""Keyboard and focus feedback shared by the two conversation providers."""

import wx

from core.unread_types import unread_boundary_tone
from telegram.list_rows import focus_row, focused_index
from ui.shortcut_bindings import event_chord, matches, popup_item_label


def unread_direction(owner, event, commands):
    return next((direction for key, _, direction in commands if matches(owner, event, key)), 0)


def adjacent_unread(rows, current, direction, is_unread):
    if current < 0:
        current = len(rows) if direction < 0 else -1
    else:
        current = min(current, len(rows))
    stop = -1 if direction < 0 else len(rows)
    return next((i for i in range(current + direction, stop, direction) if is_unread(rows[i], i)), -1)


def move_to_unread(window, control, rows, direction, is_unread, *, from_start=False):
    current = -1 if from_start else focused_index(control)
    target = adjacent_unread(rows, current, direction, is_unread)
    if target >= 0:
        focus_row(control, target, take_focus=True)
    else:
        window.output(window.i18n.t("no_unread_in_direction"))


def unread_help_lines(window, commands):
    return [popup_item_label(window, window.i18n.t(label), key).replace("\t", "  ")
            for key, label, _ in commands]


def show_unread_help(window, event, commands, *, messages=False):
    if event_chord(event) != (wx.ACCEL_CTRL, wx.WXK_F1):
        return False
    lines = unread_help_lines(window, commands)
    if messages:
        lines += unread_help_lines(window, (("message_list.like", "reaction_thumbs_up", 0),))
    label = window.i18n.t("messages") if messages else window.i18n.t("conversations")
    wx.MessageBox("\n".join(lines), label.replace("&", ""), wx.OK, window)
    return True


def append_unread_actions(menu, window, commands, handler):
    for key, label, direction in commands:
        item = menu.Append(-1, popup_item_label(window, window.i18n.t(label), key))
        menu.Bind(wx.EVT_MENU, lambda event, step=direction: handler(step), item)


def play_unread_boundary(panel, index, boundary, identity):
    window = panel.main_window
    if not unread_boundary_tone(getattr(window, "settings", None)):
        panel._last_unread_cue = None
        return
    if boundary is None or index != boundary:
        panel._last_unread_cue = None
        return
    if (identity is not None and panel.messages_list.HasFocus()
            and getattr(panel, "_last_unread_cue", None) != identity):
        panel._last_unread_cue = identity
        sound = getattr(window, "unread_boundary_sound", None)
        if sound is not None:
            sound.play()
