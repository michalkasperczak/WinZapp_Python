"""The stack of Telegram's modal windows and how it ends, without windows."""

from unittest.mock import MagicMock, Mock

import pytest
import wx

from telegram import modal_windows
from telegram.modal_windows import any_open, end_windows, is_on_top, is_open, native_window, show_modal
from telegram.panel_chat_filters import TelegramChatFiltersMixin


class Window:
    def __init__(self, name, log, play=lambda window: None):
        self.name, self.log, self.play = name, log, play
        self.modal, self.enabled = False, True

    def ShowModal(self):
        self.modal = True
        self.log.append(f"{self.name} opens")
        try:
            self.play(self)
        finally:
            self.modal = False
        self.log.append(f"{self.name} is gone")

    def IsModal(self):
        return self.modal

    def IsEnabled(self):
        return self.enabled

    def EndModal(self, code):
        assert code == wx.ID_CANCEL
        self.log.append(f"end {self.name}")


@pytest.fixture(autouse=True)
def nothing_left_open():
    yield
    assert not any_open() and not modal_windows._ending


def test_windows_end_from_the_top_down_each_after_the_one_over_it_is_gone():
    log = []
    people = Window("people", log, lambda window: end_windows())
    info = Window("info", log, lambda window: show_modal(people))
    show_modal(info)
    assert log == ["info opens", "people opens", "end people", "people is gone", "end info", "info is gone"]


def test_nothing_new_opens_while_they_end():
    log = []

    def play(window):
        end_windows()
        assert show_modal(Window("late", log)) == wx.ID_CANCEL

    show_modal(Window("info", log, play))
    assert log == ["info opens", "end info", "info is gone"]
    show_modal(Window("later", log))
    assert log[3:] == ["later opens", "later is gone"]


def test_a_menu_or_a_message_box_on_top_is_left_to_the_user():
    log = []

    def play(window):
        with native_window():
            end_windows()
            assert log == ["people opens"] and not is_open(window)
            log.append("the user answers")

    show_modal(Window("people", log, play))
    assert log == ["people opens", "the user answers", "end people", "people is gone"]


def test_a_foreign_modal_window_on_top_is_waited_for(monkeypatch):
    log, later = [], []
    monkeypatch.setattr(wx, "CallLater", lambda delay, action: later.append(action))

    def play(window):
        window.enabled = False  # what wx does to every window under a modal one
        end_windows()
        later.pop()()
        assert "end people" not in log
        window.enabled = True
        later.pop()()

    show_modal(Window("people", log, play))
    assert log == ["people opens", "end people", "people is gone"] and not later


def test_the_filter_window_ends_with_the_others(monkeypatch):
    window = Window("filters", [], lambda window: end_windows())
    dialog = MagicMock()
    dialog.return_value.__enter__.return_value = Mock(wraps=window)
    monkeypatch.setattr(wx, "SingleChoiceDialog", dialog)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    panel = Mock(_open_list="chats", _filter_actions=lambda ready: (), _active_chat_filter=lambda: "all")
    window.SetSelection = Mock()
    TelegramChatFiltersMixin._choose_chat_filter(panel)
    assert window.log == ["filters opens", "end filters", "filters is gone"]
    panel._set_chat_filter.assert_not_called()


def test_which_window_is_open_and_which_is_on_top():
    log = []

    def over(window):
        assert is_on_top(window) and is_open(info) and not is_on_top(info)

    def under(window):
        assert is_on_top(window)
        show_modal(Window("people", log, over))
        with native_window():
            assert any_open() and is_open(window) and not is_on_top(window)

    info = Window("info", log, under)
    end_windows()  # nothing to end: the next window opens as usual
    assert not any_open() and not is_open(info)
    show_modal(info)
    assert log[0] == "info opens"


def test_a_window_that_failed_is_not_left_on_the_stack():
    def fail(window):
        raise RuntimeError

    with pytest.raises(RuntimeError):
        show_modal(Window("info", [], fail))
