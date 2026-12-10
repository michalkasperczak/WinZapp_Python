"""Which entries of the server's chat list WinZapp keeps and shows.

Statuses are separate from chats. Channels (@newsletter) appear by default
and can be hidden under Settings > Interface > Chats.
"""
import json
import os
from types import SimpleNamespace

import pytest

from core.listed_chats import channels_listed, is_listed_chat
from main import MainWindow
from tests.test_chat_row_move_to_top import _Win, _win

PERSON, GROUP, CHANNEL = "5511999990000@s.whatsapp.net", "1203-44@g.us", "120363@newsletter"


def test_people_and_groups_are_listed():
    for jid in (PERSON, "77@lid", GROUP):
        assert is_listed_chat(jid)
        assert is_listed_chat(jid, show_channels=True)


def test_channels_are_listed_by_default():
    assert is_listed_chat(CHANNEL)
    assert not is_listed_chat(CHANNEL, show_channels=False)


def test_statuses_and_junk_are_never_listed():
    for jid in ("status@broadcast", "123@broadcast", "", None, 42):
        assert not is_listed_chat(jid)
        assert not is_listed_chat(jid, show_channels=True)


@pytest.mark.parametrize("settings,expected", [
    ({}, True), (None, True), ({"user_interface": {}}, True),
    ({"user_interface": {"show_channels_in_chat_list": False}}, False),
    ({"user_interface": {"show_channels_in_chat_list": True}}, True),
    ({"user_interface": {"show_channels_in_chat_list": "yes"}}, False),
    ({"user_interface": "broken"}, False),
])
def test_the_setting_uses_the_default_when_missing(settings, expected):
    assert channels_listed(settings) is expected


def test_the_shipped_defaults_show_channels_and_keep_a_saved_choice():
    from core.utils import DEFAULT_SETTINGS, backfill_missing_defaults
    root = os.path.join(os.path.dirname(__file__), "..", "client", "data", "settings_default.json")
    with open(root, encoding="utf-8") as default_settings:
        shipped = json.load(default_settings)

    assert channels_listed(DEFAULT_SETTINGS)
    assert shipped["user_interface"]["show_channels_in_chat_list"] is True
    existing = {"user_interface": {"show_channels_in_chat_list": False}}
    backfill_missing_defaults(existing, DEFAULT_SETTINGS)
    assert not channels_listed(existing)


class _Window(_Win):
    _compute_chat_lists = MainWindow._compute_chat_lists
    _normalize_jid = staticmethod(MainWindow._normalize_jid)

    def _resolve_contact_name(self, chat):
        return chat["pushName"]

    def _group_name_from_chat_dict(self, chat):
        return "Grupo"

    def _is_bad_contact_name(self, name):
        return not name

    def is_chat_locked(self, jid):
        return False

    def _chat_archive_flag(self, chat):
        return False


def listed(show_channels):
    panel = _win([(PERSON, 300), (CHANNEL, 200), (GROUP, 100)]).conversations_panel
    win = _Window(panel)
    win.settings = {"user_interface": {"show_channels_in_chat_list": show_channels}}
    win._lid_to_phone, win._phone_to_lid = {}, {}
    win._deleted_chats, win._archived_chats, win.locked = set(), set(), set()
    win.i18n = SimpleNamespace(t=lambda key: key)
    win.background_mode = True
    for jid, chat in win.chats.items():
        chat["pushName"] = f"Name {jid.split('@')[0]}"
        chat["remoteJid"] = jid
    main, _names, *_rest = win._compute_chat_lists()
    return [chat["remoteJid"] for chat in main]


def test_a_channel_already_stored_is_hidden_if_the_option_is_off():
    assert CHANNEL not in listed(False) and PERSON in listed(False)


def test_the_enabled_option_shows_stored_channels():
    assert CHANNEL in listed(True)
