from types import SimpleNamespace
from unittest.mock import Mock

import wx

from core.shortcut_catalog import SHORTCUTS, UNREAD_CHAT_SHORTCUTS, UNREAD_MESSAGE_SHORTCUTS
from core.unread_types import show_unread_separator_row
from ui.unread_navigation import adjacent_unread, move_to_unread, play_unread_boundary


def test_unread_stops_at_each_end_and_ignores_nonmatching_rows():
    rows = (False, True, False, True, False)
    predicate = lambda unread, index: unread
    assert adjacent_unread(rows, 1, 1, predicate) == 3
    assert adjacent_unread(rows, 3, -1, predicate) == 1
    assert adjacent_unread(rows, 1, -1, predicate) == -1
    assert adjacent_unread(rows, 3, 1, predicate) == -1
    assert adjacent_unread(rows, -1, 1, predicate) == 1
    assert adjacent_unread(rows, -1, -1, predicate) == 3


def test_shortcuts_share_keys_by_list_and_like_uses_a_letter():
    commands = {entry.id: entry for entry in SHORTCUTS}
    for collection in UNREAD_CHAT_SHORTCUTS, UNREAD_MESSAGE_SHORTCUTS:
        for key, label, direction in collection:
            command = commands[key]
            assert command.label == label
            assert (command.mod, command.key) == (wx.ACCEL_CTRL, wx.WXK_LEFT if direction < 0 else wx.WXK_RIGHT)
    like = commands['message_list.like']
    assert (like.mod, like.key) == (wx.ACCEL_CTRL, ord('J'))


def test_unread_chat_list_navigation_moves_focus_without_activating_a_chat():
    window = Mock(i18n=SimpleNamespace(t=lambda key: key))
    control = Mock()
    control.GetItemCount.return_value = 4
    control.GetFocusedItem.return_value = 1
    control.HasFocus.return_value = True
    rows = (False, False, False, True)
    move_to_unread(window, control, rows, 1, lambda unread, index: unread)
    control.Focus.assert_called_once_with(3)
    control.EnsureVisible.assert_called_once_with(3)
    window.output.assert_not_called()
    move_to_unread(window, control, rows, -1, lambda unread, index: unread)
    window.output.assert_called_once_with('no_unread_in_direction')


def test_tone_plays_once_on_entry_with_focus_and_preserves_saved_row_preference():
    settings = {'speech_content': {'unread_boundary_tone': True},
                'user_interface': {'unread_count_separate_row': True}}
    sound = Mock()
    control = Mock()
    panel = SimpleNamespace(main_window=SimpleNamespace(settings=settings, unread_boundary_sound=sound),
                            messages_list=control)
    assert not show_unread_separator_row(settings)
    control.HasFocus.return_value = False
    play_unread_boundary(panel, 1, 1, 'message-1')
    sound.play.assert_not_called()
    control.HasFocus.return_value = True
    play_unread_boundary(panel, 1, 1, 'message-1')
    play_unread_boundary(panel, 1, 1, 'message-1')
    sound.play.assert_called_once()
    play_unread_boundary(panel, 0, 1, 'message-1')
    play_unread_boundary(panel, 1, 1, 'message-1')
    assert sound.play.call_count == 2
    settings['speech_content']['unread_boundary_tone'] = False
    assert show_unread_separator_row(settings)
