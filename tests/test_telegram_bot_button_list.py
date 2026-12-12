from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.bot_buttons import BotButton
from telegram.models import ChatKey, ChatPreview, MessagePreview
from telegram.panel_bot_buttons import TelegramBotButtonsMixin, run_bot_button
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_content import TelegramContentMixin
from tests.conftest import hidden_frame

KEY = ChatKey("telegram", "test", 500)
CARD = (BotButton("TOP 30", "callback", "top"), BotButton("ALBUMS", "callback", "albums"),
        BotButton("❌", "callback", "close"))
ALBUMS = (BotButton("Prime", "callback", "a1"), BotButton("GET ALL", "callback", "all"),
          BotButton("BACK", "callback", "back"))


class ListPanel(TelegramBotButtonsMixin):
    def __init__(self, parent):
        self.i18n = SimpleNamespace(t=lambda key: key + " {count}" if key.endswith("changed") else key)
        self.main_window = SimpleNamespace(output=Mock())
        self.messages_pane = parent
        self.messages_list = wx.ListBox(parent)
        self._current_chat = ChatPreview(KEY, "Example", "", 0, 0, True, "chatTypePrivate", is_bot=True)
        self._service = Mock()
        self._after_operation = Mock()
        self._on_bot_button_answer = Mock()
        self.message = MessagePreview(KEY, 10, "Artist", 0, False, "messagePhoto", True, bot_buttons=CARD)
        self._init_bot_button_list(parent)

    def _selected_message(self):
        return self.message

    def _properties_for(self, message):
        return {}

    def _selection_is(self, *args):
        return True


@pytest.fixture
def list_panel(wx_app):
    frame = hidden_frame()
    try:
        yield ListPanel(wx.Panel(frame))
    finally:
        frame.Destroy()


def test_the_selected_messages_buttons_are_a_list_under_it(list_panel):
    panel = list_panel
    control = panel._bot_button_list
    assert panel._refresh_bot_button_list(True) is True
    assert control.IsShown() and control.GetStrings() == ["TOP 30", "ALBUMS", "❌"]
    assert control.GetSelection() == 0
    assert control.GetAccessible().GetName(0) == (wx.ACC_OK, "telegram_message_bot_actions")
    assert panel._refresh_bot_button_list(True) is False
    panel.message = replace(panel.message, message_id=11, bot_buttons=())
    assert panel._refresh_bot_button_list(True) is True and not control.IsShown()


def test_enter_runs_the_selected_button_without_reopening_a_menu(list_panel):
    panel = list_panel
    panel._refresh_bot_button_list(True)
    panel._bot_button_list.SetSelection(1)
    panel._pick_listed_bot_button()
    panel._service.message_action.assert_called_once_with(
        KEY, 10, "getCallbackQueryAnswer", payload={"@type": "callbackQueryPayloadData", "data": "albums"})
    assert getattr(panel, "_bot_menu_followup", None) is None


def test_a_menu_the_bot_replaces_is_listed_and_announced(list_panel):
    panel = list_panel
    control = panel._bot_button_list
    panel._refresh_bot_button_list(True)
    control.HasFocus = lambda: True
    panel.message = replace(panel.message, bot_buttons=ALBUMS)
    panel._refresh_bot_button_list(True)
    assert control.GetStrings() == ["Prime", "GET ALL", "BACK"] and control.GetSelection() == 0
    panel.main_window.output.assert_called_once_with("telegram_bot_buttons_changed 3", interrupt=False)
    # Another message's buttons are no news.
    panel.message = replace(panel.message, message_id=12, bot_buttons=CARD)
    panel._refresh_bot_button_list(True)
    assert panel.main_window.output.call_count == 1


@pytest.mark.parametrize("key,picked", [(wx.WXK_RETURN, True), (ord("P"), False), (wx.WXK_DOWN, False)])
def test_keys_in_the_list_stay_in_the_list(monkeypatch, key, picked):
    buttons = object()
    panel = SimpleNamespace(_bot_button_list=buttons, _pick_listed_bot_button=Mock(),
                            _command_view=lambda focus: "messages", _start_typing=Mock(return_value=True))
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: buttons))
    event = SimpleNamespace(GetKeyCode=lambda: key, GetModifiers=lambda: 0, Skip=Mock())
    TelegramCommandsMixin._telegram_key(panel, event)
    assert panel._pick_listed_bot_button.called is picked
    assert event.Skip.called is not picked
    panel._start_typing.assert_not_called()


@pytest.mark.parametrize("label,url,asks", [
    ("Log in to mBank", "https://evil.test/", True), ("https://evil.test", "https://mbank.test/", True),
    ("Log in", "evil.test", True), ("https://news.test", "https://news.test/", False),
    ("News", "https://t.me/news", False), ("News", "tg://resolve?domain=news", False)])
@pytest.mark.parametrize("agrees", [True, False])
def test_a_button_that_hides_its_address_asks_first(label, url, asks, agrees):
    button = BotButton(label, "open", url)
    message = MessagePreview(KEY, 10, "Bot", 0, False, "messageText", True, bot_buttons=(button,))
    panel = SimpleNamespace(
        i18n=SimpleNamespace(t=lambda key: key + " {url}"), _service=object(), _open_telegram_link=Mock(),
        _current_chat=ChatPreview(KEY, "Example", "", 0, 0, True, "chatTypePrivate", is_bot=True),
        _selected_message=lambda: message, _properties_for=lambda message: {}, _confirm_opening=Mock(return_value=agrees))
    panel._open_shown_link = lambda *args: TelegramContentMixin._open_shown_link(panel, *args)
    run_bot_button(panel, message, button, reopen_menu=False)
    assert panel._confirm_opening.called is asks
    if asks:
        assert "evil.test" in panel._confirm_opening.call_args.args[1] or "mbank.test" in panel._confirm_opening.call_args.args[1]
    assert panel._open_telegram_link.called is (agrees or not asks)
