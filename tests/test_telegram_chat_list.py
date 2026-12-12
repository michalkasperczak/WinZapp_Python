"""What the Telegram chat list says, as WhatsApp's does: pinned, marked unread, archived ones in a
search, and why it is empty. The panel, its native list and the service are the real ones."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core.combined_chats import ROW_TEXT_UNITS, utf16_units
from telegram.list_rows import focus_row
from telegram.models import ChatKey, ChatPreview
from telegram.panel_search import empty_list_key, filter_chats
from telegram.presentation import chat_label
from tests.test_telegram_selection import CTRL_SPACE, chats, start  # noqa: F401 (fixtures)
from ui.dialogs.shortcuts_tab import shortcuts_help_text


def add_chat(telegram, chat_id, title, *, list_name="chatListMain", pinned=False, **raw):
    telegram.add_chat(chat_id, title, positions=[
        {"order": str(1000 - chat_id), "is_pinned": pinned, "list": {"@type": list_name}}], **raw)


def search(telegram, text):
    telegram.panel.chat_search.ChangeValue(text)
    telegram.panel._refresh_chats()


def test_a_row_says_pinned_and_then_muted(chats):
    muted = {"@type": "chatNotificationSettings", "use_default_mute_for": False, "mute_for": 3600}
    add_chat(chats, 40, "Daria", pinned=True)
    add_chat(chats, 50, "Ewa", pinned=True, notification_settings=muted)
    chats.panel._refresh_chats()
    assert chats.labels("chats") == ["Daria (pinned)", "Ewa (pinned) (muted)", "Anna", "Basia", "Celina"]


def test_a_long_last_message_does_not_push_pinned_out_of_the_row(chats):
    chat = replace(chats.service.chat(chats.key()), last_message="a" * 900, is_pinned=True)
    label = chats.panel._chat_label(chat)
    assert label.endswith("aaa (pinned)") and utf16_units(label) == ROW_TEXT_UNITS


@pytest.mark.parametrize("position, count, marked, said", [
    ("after", 0, True, "Anna 1 unread_message"), ("before", 0, True, "1 unread_message Anna"),
    ("after", 3, True, "Anna 3 unread_messages"), ("after", 0, False, "Anna")])
def test_a_chat_marked_unread_by_hand_counts_as_one_message(position, count, marked, said):
    panel = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key), _open_list="chats", _service=None,
                            main_window=SimpleNamespace(settings={"user_interface": {"unread_count_position": position}}))
    chat = ChatPreview(ChatKey("telegram", "account", 9), "Anna", "", 0, count, True, "chatTypePrivate",
                       is_marked_as_unread=marked)
    assert chat_label(panel, chat) == said


def test_a_search_finds_archived_chats_after_the_others_and_says_which_they_are(chats):
    add_chat(chats, 5, "Anna archiwalna", list_name="chatListArchive", pinned=True)
    chats.panel._refresh_chats()
    assert chats.labels("chats") == ["Anna", "Basia", "Celina"]
    search(chats, "anna")
    assert chats.labels("chats") == ["Anna", "Anna archiwalna (archived) (pinned)"]
    chats.panel._open_selected_chat(1)
    assert chats.panel._current_chat.key.chat_id == 5
    assert chats.panel.chat_search.GetValue() == "" and chats.labels("chats") == ["Anna", "Basia", "Celina"]


def test_archived_chats_selected_in_a_search_can_be_taken_out_of_the_archive(chats):
    add_chat(chats, 5, "Anna archiwalna", list_name="chatListArchive")
    archive = lambda: next(a for a in chats.panel._bulk_chat_actions() if a.name == "archive_selected_chats")  # noqa: E731
    search(chats, "anna")
    focus_row(chats.panel.chats_list, 1)
    chats.press(CTRL_SPACE)
    assert archive().label == "unarchive_selected_chats"
    focus_row(chats.panel.chats_list, 0)
    chats.press(CTRL_SPACE)  # One that is not archived: both go there.
    assert archive().label == "archive_selected_chats"
    chats.press(CTRL_SPACE)
    chats.panel._archive_selected_chats()
    (request,) = chats.answer("addChatToList")
    assert (request["chat_id"], request["chat_list"]["@type"]) == (5, "chatListMain")
    assert "Chats unarchived." in chats.said()


def test_the_archive_itself_does_not_say_archived_and_keeps_its_search(chats):
    add_chat(chats, 5, "Anna archiwalna", list_name="chatListArchive")
    chats.panel._switch_chat_list("archive")
    search(chats, "anna")
    assert chats.labels("chats") == ["Anna archiwalna"]
    chats.panel._open_selected_chat(0)
    assert chats.panel.chat_search.GetValue() == "anna"


def test_the_unicode_setting_of_the_search_is_the_one_of_whatsapp(chats):
    add_chat(chats, 60, "José")
    search(chats, "jose")
    assert "José" not in chats.labels("chats")
    chats.settings["general"] = {"search_normalization": "nfd"}
    chats.panel._refresh_chats()
    assert chats.labels("chats") == ["José"]


def test_an_unknown_unicode_setting_is_off():
    chat = SimpleNamespace(title="Ewa", key=None)
    assert filter_chats([chat], "ewa", "nonsense", lambda key: None) == [chat]
    assert filter_chats([chat], "ewa", None, lambda key: None) == [chat]


@pytest.mark.parametrize("query, name, key", [
    ("x", "unread", "chat_list_no_search_results"), ("", "unread", "chat_list_no_unread"),
    ("", "groups", "chat_list_no_groups"), ("", "individual", "chat_list_no_individual"),
    ("", "contacts", "chat_list_empty_list"), ("", "bots", "chat_list_empty_list"), ("", "all", "")])
def test_what_an_empty_list_says(query, name, key):
    assert empty_list_key(query, name) == key


def test_an_empty_search_or_filter_shows_one_row_that_is_no_chat(chats, monkeypatch):
    search(chats, "nobody")
    assert chats.labels("chats") == ["No chat matches the search."]
    chats.panel._on_chat_search_enter(Mock())
    assert chats.focus is chats.panel.chats_list and chats.index("chats") == 0
    assert chats.panel._selected_chat() is None
    chats.press(CTRL_SPACE)
    assert chats.selected("chats") == []
    chats.panel._open_selected_chat()
    assert chats.panel._current_chat is None
    changed = Mock(wraps=chats.panel.chats_list.SetItemText)
    monkeypatch.setattr(chats.panel.chats_list, "SetItemText", changed)
    search(chats, "nobody at all")
    changed.assert_not_called()  # The same row is not read again.
    search(chats, "")
    assert chats.labels("chats") == ["Anna", "Basia", "Celina"]
    chats.panel._set_chat_filter("groups")
    assert chats.labels("chats") == ["No groups."]
    chats.panel._set_chat_filter("unread")
    assert chats.labels("chats") == ["No unread chats."]
    chats.panel._set_chat_filter("all")
    focus_row(chats.panel.chats_list, 2)
    assert chats.panel._selected_chat().title == "Celina"


def test_a_list_empty_with_no_search_or_filter_has_no_row(start):
    telegram = start()
    telegram.show_chats()
    assert telegram.labels("chats") == []


def help_lines(telegram_shown, shared_shown):
    translate = {"shortcut_alt_nav_label": "Alt+{letter}: Main navigation"}
    window = SimpleNamespace(
        settings={}, i18n=SimpleNamespace(t=lambda key: translate.get(key, key)),
        telegram_panel=SimpleNamespace(IsShownOnScreen=lambda: telegram_shown, telegram_help_lines=lambda: ["reply"],
                                       overridden_navigation_shortcuts=lambda: ()),
        combined_chats_panel=SimpleNamespace(IsShownOnScreen=lambda: shared_shown,
                                             chat_action_help_lines=lambda: ["shared command"]))
    return shortcuts_help_text(window, window.i18n).splitlines()


def test_f1_starts_with_the_commands_of_what_is_on_screen():
    whatsapp = help_lines(False, False)
    assert "telegram_help_entry" in whatsapp and whatsapp.index("conversations") < whatsapp.index("telegram_help_entry")
    telegram = help_lines(True, False)
    assert telegram.index("telegram_help_entry") == 1 and telegram[2] == "reply"
    assert telegram.index("reply") < telegram.index("conversations") < telegram.index("combined_chats_help")
    shared = help_lines(False, True)
    assert shared[0] == "combined_chats_help" and shared[2] == "shared command"
    assert shared.index("shared command") < shared.index("conversations")
