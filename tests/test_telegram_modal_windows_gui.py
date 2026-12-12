"""Two real modal windows, one over the other, ended by the program (CI, hidden
desktop): ended in the wrong order, the one underneath would run for ever."""

import pytest
import wx

from telegram.modal_windows import any_open, end_windows, is_on_top, show_modal
from tests.conftest import destroy_now, hidden_frame

pytestmark = pytest.mark.wxgui

OFF_SCREEN = (-32000, -32000)


def test_two_nested_windows_end_one_after_the_other(wx_app):
    frame = hidden_frame()
    under = wx.Dialog(frame, title="under", pos=OFF_SCREEN)
    over = wx.Dialog(under, title="over", pos=OFF_SCREEN)
    log, stuck = [], []

    def open_over():
        log.append(("over closed", show_modal(over), under.IsModal(), under.IsEnabled()))

    def end():
        log.append(("both open", is_on_top(over), under.IsModal(), under.IsEnabled()))
        end_windows()

    def unstick(event):
        # Rather than hang the whole run, make the loop left running return.
        stuck.append(True)
        wx.EventLoopBase.GetActive().ScheduleExit()

    watchdog = wx.Timer()
    watchdog.Bind(wx.EVT_TIMER, unstick)
    watchdog.Start(8000)
    calls = [wx.CallLater(50, open_over), wx.CallLater(400, end)]
    try:
        log.append(("under closed", show_modal(under), under.IsModal(), under.IsEnabled()))
    finally:
        watchdog.Stop()
        for call in calls:
            call.Stop()
        destroy_now(over)
    assert not stuck
    assert log == [("both open", True, True, False),
                   ("over closed", wx.ID_CANCEL, True, True),
                   ("under closed", wx.ID_CANCEL, False, True)]
    assert not any_open()
