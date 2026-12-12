"""Telegram's New conversation window: its buttons and what leads to it."""

from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram import panel_groups
from telegram.modal_windows import native_window
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_group_search import TelegramGroupSearchMixin
from telegram.panel_groups import TelegramGroupsMixin, full_link, public_chat_name
from telegram.service import TelegramError
from tests.locales import registered_locale_codes
from tests.mnemonics import load_strings, mnemonic
from tests.test_telegram_panel_commands import Panel as CommandsPanel

COMMANDS = ("_on_create_group", "_on_join_group", "_on_search_public_groups")


class Panel(TelegramGroupsMixin):
    contacts = {"user_ids": [10, 20]}

    def __init__(self):
        self.i18n = SimpleNamespace(t=str)
        self.ready = True
        self._service = SimpleNamespace(
            own_user_id=10, request=lambda payload: payload["@type"],
            contact_identities=lambda users: [SimpleNamespace(user_id=user, title=f"Person {user}", mention="")
                                              for user in users])
        self.log = []
        self.chats_list = Mock(SetFocus=lambda: self.log.append("chat list"), HasFocus=lambda: False,
                               IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: True)
        for name in COMMANDS:
            setattr(self, name, lambda name=name: self.log.append(name))
        self._set_status = lambda key: self.log.append(key)
        self._voice_pending = lambda: False
        self._can_open_group_dialog = lambda: self.ready

    def _after_operation(self, future, success, *, valid, fallback):
        if not valid():
            return
        if self.contacts is None:
            fallback()
        else:
            success(self.contacts)


@pytest.fixture
def opened(monkeypatch):
    """What the window was opened with, and which of its buttons is pressed."""
    window = SimpleNamespace(press=None, calls=[])

    def choose(parent, title, label, choices, *, commands):
        window.calls.append(([choice.label for choice in choices], [text for _, text in commands]))
        return [] if window.press is None else [commands[window.press][0]]

    monkeypatch.setattr(panel_groups, "choose", choose)
    return window


@pytest.mark.parametrize("index", range(3))
def test_a_button_runs_its_command_from_the_chat_list(opened, index):
    panel, opened.press = Panel(), index
    panel._on_new_telegram_chat()
    assert opened.calls == [(["Person 20", "telegram_search_public"],
                             ["create_group", "telegram_join_by_link", "telegram_search_groups"])]
    # Where Escape in the command's own prompt leads.
    assert panel.log == ["chat list", COMMANDS[index]]


@pytest.mark.parametrize("contacts, said", [({"user_ids": []}, []), (None, ["contact_retrieval_failed"])])
def test_the_buttons_need_no_contacts(opened, contacts, said):
    panel, opened.press = Panel(), 1
    panel.contacts = contacts
    panel._on_new_telegram_chat()
    (rows, buttons), = opened.calls
    assert rows == ["telegram_search_public"] and len(buttons) == 3
    assert panel.log == [*said, "chat list", "_on_join_group"]


@pytest.mark.parametrize("contacts", [Panel.contacts, None])
def test_a_second_press_while_telegram_answers_opens_no_second_window(opened, contacts):
    panel = Panel()
    panel.contacts = contacts
    with native_window():  # the first press's window
        panel._on_new_telegram_chat()
    assert opened.calls == [] and panel.log == []


def test_cancelling_or_a_session_that_ended_meanwhile_runs_nothing(opened, monkeypatch):
    panel = Panel()
    panel._on_new_telegram_chat()
    assert len(opened.calls) == 1 and panel.log == []

    def ended(*args, commands):
        panel.ready = False
        return [commands[0][0]]

    monkeypatch.setattr(panel_groups, "choose", ended)
    panel._on_new_telegram_chat()
    assert panel.log == []


def test_the_button_by_the_chat_list_does_what_the_shortcut_does():
    panel = Mock(_voice_pending=lambda: False)
    TelegramGroupsMixin._on_new_chat_button(panel, None)
    panel._run_action.assert_called_once_with("chats", "new_chat")
    panel = Mock(_voice_pending=lambda: True, _voice_busy_status=lambda: "busy")
    panel.i18n.t = str
    TelegramGroupsMixin._on_new_chat_button(panel, None)
    panel._run_action.assert_not_called()
    panel.main_window.output.assert_called_once_with("busy")


def test_from_the_buttons_the_keys_of_the_chat_list_work():
    panel = Mock()
    panel.auth_pane.IsShown.return_value = panel.calls_pane.IsShown.return_value = False
    for control in (panel.chats_list, panel.chat_search, panel.public_search_button, panel.new_chat_button,
                    panel.chat_filter_button):
        assert CommandsPanel._command_view(panel, control) == "chats"
    assert CommandsPanel._command_view(panel, panel.messages_list) == "messages"


def test_the_joining_prompt_names_groups_and_channels():
    panel = Mock()
    panel._text_answer.return_value = None
    TelegramGroupsMixin._on_join_group(panel)
    panel._text_answer.assert_called_once_with("telegram_join_by_link", "telegram_group_invite_prompt")


@pytest.mark.parametrize("typed, name", [
    ("@news_pl", "news_pl"), ("t.me/news_pl", "news_pl"), ("https://t.me/news_pl", "news_pl"),
    ("http://www.t.me/news_pl/", "news_pl"), ("HTTPS://T.ME/News_PL", "News_PL"),
    ("telegram.me/news_pl?boost", "news_pl"), ("https://t.me/news_pl/123?single", "news_pl"),
    ("https://t.me/s/news_pl", "news_pl"),
    # Invite and private links, other addresses, and a bare word.
    ("https://t.me/+AbC_1", ""), ("t.me/+AbC_1", ""), ("t.me/joinchat/AbC_1", ""), ("https://t.me/c/123/4", ""),
    ("https://t.me.evil.test/news_pl", ""), ("https://evil.test/t.me/news_pl", ""), ("ola@t.me", ""),
    ("news_pl", ""), ("", "")])
def test_a_public_name_or_link_is_told_from_an_invite(typed, name):
    assert public_chat_name(full_link(typed)) == name


class JoinPanel(TelegramGroupsMixin, TelegramGroupSearchMixin):
    def __init__(self, typed, chat=None, error=None):
        self._text_answer = lambda caption, prompt: typed
        self.request = Future()
        if error is not None:
            self.request.set_exception(error)
        else:
            self.request.set_result({"@type": "chat"})
        self._service = Mock(request=Mock(return_value=self.request), remember_chat=lambda raw: chat)
        self._can_open_group_dialog = lambda: True
        self._select_public_group, self._open_chat_preview = Mock(), Mock()
        self._preview_group_invite, self._set_status = Mock(), Mock()

    def _after_operation(self, future, success, *, valid, fallback):
        if future.exception():
            fallback()
        else:
            success(future.result())


def test_a_channels_public_link_leads_to_opening_or_joining_it():
    channel = SimpleNamespace(key="news", has_membership=True)
    panel = JoinPanel(" t.me/news_pl ", channel)
    panel._on_join_group()
    panel._service.request.assert_called_once_with({"@type": "searchPublicChat", "username": "news_pl"})
    panel._select_public_group.assert_called_once_with(panel._service, "news")
    panel._open_chat_preview.assert_not_called()


def test_a_persons_public_name_opens_the_chat_with_them():
    anna = SimpleNamespace(key="anna", has_membership=False)
    panel = JoinPanel("@anna", anna)
    panel._on_join_group()
    panel._open_chat_preview.assert_called_once_with(anna)
    panel._select_public_group.assert_not_called()


@pytest.mark.parametrize("error, said", [
    (TelegramError("", code=400), "telegram_group_invite_invalid"),
    (TelegramError("", code=429), "telegram_action_failed"), (RuntimeError(), "telegram_action_failed")])
def test_an_unknown_public_name_is_told_from_a_failure(error, said):
    panel = JoinPanel("@nobody_here", error=error)
    panel._on_join_group()
    panel._set_status.assert_called_once_with(said)


def test_an_invite_link_is_read_as_before_also_without_https():
    panel = JoinPanel("t.me/+AbC_1")
    panel._on_join_group()
    panel._preview_group_invite.assert_called_once_with("https://t.me/+AbC_1")
    panel._service.request.assert_not_called()


@pytest.mark.parametrize("chord, name", [
    ((wx.ACCEL_CTRL, ord("N")), "new_chat"), ((wx.ACCEL_CTRL, ord("F")), "search_chats"),
    ((wx.ACCEL_ALT | wx.ACCEL_SHIFT, ord("F")), "chat_filters")])
def test_what_is_about_the_whole_list_keeps_its_shortcut_outside_a_chats_menu(chord, name):
    panel = CommandsPanel()
    assert panel._find_action_for_key("chats", chord, in_chat_list=True) == name


LIST_WIDE = {"new_chat", "search_chats", "search_public", "chat_filters"}


def test_a_chats_menu_is_only_about_the_chat():
    panel = CommandsPanel()
    panel.chats_list, panel._popup_actions = Mock(), Mock(return_value=[])
    TelegramCommandsMixin._show_action_menu(panel, "chats")
    names = {action.name for action in panel._popup_actions.call_args.args[1]}
    assert {"open", "chat_pin"} <= names and not LIST_WIDE & names
    panel._chat_in_view = lambda view: panel._current_chat
    shared = {action.name for action in panel._chat_actions("shared_chats") if action.enabled}
    assert "chat_pin" in shared and not LIST_WIDE & shared


def test_neither_a_chats_menu_nor_its_help_has_the_windows_commands():
    panel = CommandsPanel()
    assert not {action.handler for action in panel._actions("chats")} & set(COMMANDS)
    help_lines = " ".join(panel.telegram_help_lines("chats"))
    assert "new_conversation" in help_lines
    for label in ("create_group", "group_join_title", "telegram_search_groups"):
        assert label not in help_lines


WINDOW_KEYS = ("forward_search_label", "create_group", "telegram_join_by_link", "telegram_search_groups",
               "ok", "cancel")


@pytest.mark.parametrize("locale", registered_locale_codes())
def test_every_button_of_the_window_has_its_own_alt_letter(locale):
    strings = load_strings(locale)
    letters = [mnemonic(strings[key]) for key in WINDOW_KEYS]
    assert None not in letters and len(set(letters)) == len(letters), dict(zip(WINDOW_KEYS, letters))
