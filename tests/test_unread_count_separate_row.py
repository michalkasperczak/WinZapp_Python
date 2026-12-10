"""Settings > Interface > Chats: "Show the unread count as a separate row".

On (the default, WinZapp's original layout) the unread count is a row of its
own just above the first unread message, in WhatsApp and Telegram alike, and
Alt+3 focuses that row and reads it. Off, the count starts the first unread
message's own row instead (tests/test_unread_separator_durability.py and
tests/test_telegram_accessibility.py cover both layouts in depth).

Panels and the settings dialog are wx windows, so their methods run against
stubs here: no window is ever created.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.unread_types import unread_count_separate_row
from core.utils import DEFAULT_SETTINGS
from ui.conversations import ConversationsPanel
from ui.dialogs.reading_position_options import ReadingPositionOptionsMixin

CLIENT = Path(__file__).resolve().parent.parent / "client"


def _settings(separate):
    return {"user_interface": {"unread_count_separate_row": separate}}


class TestDefault:
    def test_the_first_unread_message_keeps_the_count_by_default(self):
        assert DEFAULT_SETTINGS["user_interface"]["unread_count_separate_row"] is False
        shipped = json.loads((CLIENT / "data" / "settings_default.json").read_text(encoding="utf-8"))
        assert shipped["user_interface"]["unread_count_separate_row"] is False

    @pytest.mark.parametrize("settings", [None, {}, {"user_interface": None}, {"user_interface": {}}, "broken"])
    def test_missing_or_malformed_settings_keep_the_attached_count(self, settings):
        assert unread_count_separate_row(settings) is False

    def test_off_attaches_the_count(self):
        assert unread_count_separate_row(_settings(False)) is False
        assert unread_count_separate_row(_settings(True)) is True


class _Control:
    def __init__(self, value=None):
        self.value = value

    def SetValue(self, value):
        self.value = value

    def GetValue(self):
        return self.value

    SetSelection = SetValue
    GetSelection = GetValue


class _Page:
    _load_open_position_options = ReadingPositionOptionsMixin._load_open_position_options
    _save_open_position_options = ReadingPositionOptionsMixin._save_open_position_options

    def __init__(self, settings):
        self.main_window = SimpleNamespace(settings=settings)
        self._open_position_radio = _Control(0)
        self._unread_count_separate_row_cb = _Control()


class TestSettingsCheckbox:
    def test_an_install_without_the_key_shows_it_checked(self):
        page = _Page({"user_interface": {}})
        page._load_open_position_options()
        assert page._unread_count_separate_row_cb.GetValue() is False

    @pytest.mark.parametrize("value", [True, False])
    def test_the_checkbox_shows_and_saves_the_key(self, value):
        page = _Page(_settings(value))
        page._load_open_position_options()
        assert page._unread_count_separate_row_cb.GetValue() is value
        page._unread_count_separate_row_cb.SetValue(not value)
        page._save_open_position_options()
        assert page.main_window.settings["user_interface"]["unread_count_separate_row"] is (not value)


class _MessagesList:
    def __init__(self, rows, focused=-1, has_focus=False):
        self.rows = rows
        self.focused = focused
        self.selected = -1
        self.has_focus = has_focus

    def GetItemCount(self):
        return len(self.rows)

    def GetItemText(self, index):
        return self.rows[index]

    def GetFocusedItem(self):
        return self.focused

    def GetFirstSelected(self):
        return self.selected

    def HasFocus(self):
        return self.has_focus

    def SetFocus(self):
        self.has_focus = True

    def Focus(self, index):
        self.focused = index

    def Select(self, index, on=True):
        self.selected = index

    def EnsureVisible(self, index):
        pass


class _Panel:
    _on_accel_jump_unread = ConversationsPanel._on_accel_jump_unread
    _is_separator = ConversationsPanel._is_separator
    _no_conversation_open_announced = ConversationsPanel._no_conversation_open_announced

    def __init__(self, sorted_messages, rows, separate, **list_state):
        self.conversation = {"remoteJid": "1@s.whatsapp.net"}
        self._sorted_messages = sorted_messages
        self._unread_sep_idx = 1
        self.messages_list = _MessagesList(rows, **list_state)
        self.spoken = []
        self.main_window = SimpleNamespace(
            settings=_settings(separate), i18n=SimpleNamespace(t=lambda key: key),
            output=lambda text, interrupt=False: self.spoken.append(text))


def _msg(mid):
    return {"key": {"id": mid, "fromMe": False}, "messageType": "conversation"}


class TestWhatsAppAltThree:
    def test_alt_three_focuses_the_separator_row_and_always_reads_it(self):
        panel = _Panel([_msg("a"), {"_type": "unread_separator", "count": 2}, _msg("b"), _msg("c")],
                       ["a", "2 unread messages", "b", "c"], separate=True)
        panel._on_accel_jump_unread(None)
        assert panel.messages_list.focused == panel.messages_list.selected == 1
        assert panel.messages_list.has_focus
        assert panel.spoken == ["2 unread messages"]
        # Pressed again on the row, it reads the row again.
        panel._on_accel_jump_unread(None)
        assert panel.spoken == ["2 unread messages"] * 2

    def test_alt_three_with_the_count_attached_reads_only_when_already_there(self):
        panel = _Panel([_msg("a"), _msg("b"), _msg("c")],
                       ["a", "2 unread messages, b", "c"], separate=False)
        panel._on_accel_jump_unread(None)
        assert panel.messages_list.focused == 1
        # Moving focus already makes the screen reader read the row.
        assert panel.spoken == []
        panel._on_accel_jump_unread(None)
        assert panel.spoken == ["2 unread messages, b"]
