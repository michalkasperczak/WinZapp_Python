from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.combined_chats import CombinedChat
from main_window.combined_chat_previews import CombinedChatPreviews
from telegram.models import ChatKey, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.presentation import chat_label, message_label, timeline_rows
from tests.locales import load_strings
from tests.test_telegram_service import make_service
from ui.telegram_panel import _AccessibleRows


GROUP = -10
CONTACT = 11
ADMIN = 22
MEMBER = 33
MEMBER_2 = 44


def user(user_id, name="", username=""):
    return {"@type": "updateUser", "user": {
        "id": user_id, "first_name": name, "type": {"@type": "userTypeRegular"},
        "usernames": {"active_usernames": [username] if username else []},
    }}


def message(chat_id, kind, sender, **fields):
    return {"id": 9, "chat_id": chat_id, "sender_id": {"@type": "messageSenderUser", "user_id": sender},
            "content": {"@type": kind, **fields}}


def chat_record(chat_id, title, last, kind):
    return {"@type": "updateNewChat", "chat": {
        "id": chat_id, "title": title, "type": kind, "last_message": last,
        "positions": [{"order": "5", "list": {"@type": "chatListMain"}}],
    }}


@pytest.fixture
def view():
    service, _, events = make_service()
    service.authorization_state = "authorizationStateReady"
    language = SimpleNamespace(t=load_strings("pl").__getitem__, language="pl")
    window = SimpleNamespace(i18n=language, account_id=service.account_id, settings={},
                             self_reference_label=lambda: "Ja")
    panel = SimpleNamespace(i18n=language, main_window=window, _service=service)
    window.telegram_panel = panel
    return panel, service, events


@pytest.mark.parametrize(("kind", "actor", "fields", "expected"), [
    ("messageChatAddMembers", MEMBER, {"member_user_ids": [MEMBER]}, "Użytkownik Anna dołączył do grupy."),
    ("messageChatAddMembers", ADMIN, {"member_user_ids": [MEMBER, MEMBER_2]}, "Anna, Bartek dołączyli do grupy."),
    ("messageChatJoinByLink", MEMBER, {}, "Użytkownik Anna dołączył do grupy."),
    ("messageChatJoinByRequest", MEMBER, {}, "Użytkownik Anna dołączył do grupy."),
    ("messageChatJoinFromCommunity", MEMBER, {"community_id": 1}, "Użytkownik Anna dołączył do grupy."),
    ("messageChatDeleteMember", MEMBER, {"user_id": MEMBER}, "Użytkownik Anna opuścił grupę."),
    ("messageChatOwnerLeft", MEMBER, {"new_owner_user_id": MEMBER_2}, "Użytkownik Anna opuścił grupę."),
    ("messageChatDeleteMember", ADMIN, {"user_id": MEMBER}, "Anna — usunięcie z grupy."),
])
def test_group_membership_reads_the_people_and_action_on_all_three_surfaces(wx_app, view, kind, actor, fields, expected):
    panel, service, _ = view
    for uid, name in ((ADMIN, "Administrator"), (MEMBER, "Anna"), (MEMBER_2, "Bartek")):
        service.process(user(uid, name))
    raw = message(GROUP, kind, actor, **fields)
    service.process(chat_record(GROUP, "Grupa rodzinna", raw,
                                {"@type": "chatTypeBasicGroup", "basic_group_id": 1}))
    key = ChatKey("telegram", service.account_id, GROUP)
    chat = service.chat(key)
    parsed = message_from_td(raw, service.account_id)
    rows, _ = timeline_rows(panel, chat, [parsed], None, 0)
    accessible = _AccessibleRows("Wiadomości", lambda: rows, lambda row: row.label)
    assert accessible.GetName(1)[1] == expected
    expected_preview = expected.removesuffix(".")
    assert chat_label(panel, chat) == f"Grupa rodzinna, {expected_preview}"
    combined = CombinedChat(key, chat.title)
    preview = CombinedChatPreviews(panel.main_window).text_for(combined)
    assert combined.label(panel.i18n.t, preview) == f"Grupa rodzinna, {expected_preview}, Telegram"


def test_registration_uses_the_contact_name_when_tdlib_has_no_chat_title(view):
    panel, service, events = view
    service.process(user(CONTACT, "Ewa"))
    assert not any(event.kind == "message" for event in events)
    raw = message(CONTACT, "messageContactRegistered", CONTACT)
    service.process(chat_record(CONTACT, " ", raw, {"@type": "chatTypePrivate", "user_id": CONTACT}))

    key = ChatKey("telegram", service.account_id, CONTACT)
    chat = service.chat(key)
    assert chat.title == "Ewa"
    assert chat_label(panel, chat) == "Ewa, Użytkownik dołączył do Telegramu"
    assert message_label(panel, chat, message_from_td(raw, service.account_id)) == "Użytkownik Ewa dołączył do Telegramu."
    (row,), previews = service.combined_chat_entries(), CombinedChatPreviews(panel.main_window)
    shared = CombinedChat(key, row[1])
    assert shared.label(panel.i18n.t, previews.text_for(shared)) == "Ewa, Użytkownik dołączył do Telegramu, Telegram"


def test_late_name_refreshes_the_shared_preview_without_changing_the_message(view):
    panel, service, events = view
    raw = message(GROUP, "messageChatAddMembers", ADMIN, member_user_ids=[MEMBER, True, 0])
    service.process(chat_record(GROUP, "Grupa", raw, {"@type": "chatTypeBasicGroup", "basic_group_id": 1}))
    key = ChatKey("telegram", service.account_id, GROUP)
    row = CombinedChat(key, "Grupa")
    previews = CombinedChatPreviews(panel.main_window)
    original_revision = service.membership_name_revision
    assert previews.text_for(row) == "Użytkownik dołączył do grupy"
    service.process(user(MEMBER, username="anna_w"))
    assert service.membership_name_revision > original_revision
    assert events[-1].kind == "chats"
    assert previews.text_for(row) == "Użytkownik @anna_w dołączył do grupy"
    service.process(user(MEMBER, "Anna W", "anna_w"))
    assert previews.text_for(row) == "Użytkownik Anna W dołączył do grupy"


@pytest.mark.parametrize(("chat_id", "kind", "fields", "expected"), [
    (GROUP, "messageChatDeleteMember", {"user_id": MEMBER}, "Użytkownik opuścił grupę."),
    (CONTACT, "messageContactRegistered", {}, "Użytkownik dołączył do Telegramu."),
])
def test_generic_polish_event_matches_requested_wording(view, chat_id, kind, fields, expected):
    panel, service, _ = view
    raw = message(chat_id, kind, MEMBER, **fields)
    assert message_label(panel, None, message_from_td(raw, service.account_id)) == expected


def test_open_history_refreshes_when_an_event_participant_name_arrives(view):
    panel, service, _ = view
    raw = message(GROUP, "messageChatJoinByRequest", MEMBER)
    service.process(chat_record(GROUP, "Grupa", raw, {"@type": "chatTypeBasicGroup", "basic_group_id": 1}))
    chat = service.chat(ChatKey("telegram", service.account_id, GROUP))
    panel._current_chat = chat
    panel._open_list = "chats"
    panel._status_key = ""
    panel.chat_search = SimpleNamespace(GetValue=lambda: "")
    panel._filtered_chat_types = lambda chats: chats
    panel._chat_label = lambda chat: chat_label(panel, chat)
    panel._prune_selected_chats = panel._show_chat_rows = lambda _, **__: None
    panel._shown_view, panel._active_chat_filter = None, lambda: "all"
    panel.messages_pane = SimpleNamespace(IsShown=lambda: True)
    panel._membership_name_revision = service.membership_name_revision
    panel._messages = [message_from_td(raw, service.account_id)]
    panel._refresh_messages = Mock()
    service.process(user(MEMBER, "Anna"))
    TelegramChatsMixin._refresh_chats(panel)
    panel._refresh_messages.assert_called_once_with()


def test_when_the_actor_is_unknown_the_group_departure_does_not_guess_why(view):
    panel, service, _ = view
    service.process(user(MEMBER, "Anna"))
    raw = message(GROUP, "messageChatDeleteMember", MEMBER, user_id=MEMBER)
    del raw["sender_id"]
    assert message_label(panel, None, message_from_td(raw, service.account_id)) == "Anna nie należy już do grupy."
