"""Telegram channels have a list of their own and are read-only for followers."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

import telegram.panel_groups as panel_groups
import telegram.panel_operations as panel_operations
import main_window.combined_chats as combined_navigation
from core.combined_chats import CombinedChat
from telegram.models import ChatKey, ChatPreview
from telegram.panel_chat_actions import TelegramChatActionsMixin, chats_in_list
from telegram.panel_chat_filters import CHAT_FILTERS, available_filters
from telegram.panel_group_search import public_chat_choices
from telegram.panel_groups import TelegramGroupsMixin
from telegram.panel_operations import TelegramOperationsMixin, accepts
from telegram.panel_profiles import profile_lines, profile_title
from telegram.presentation import chat_label, chat_preview_label, message_label
from telegram.profiles import Profile
from telegram.service import TelegramEvent
from tests.test_telegram_panel_commands import Panel
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel


CHANNEL, GROUP = -1001, -1002
MEMBER = {"@type": "chatMemberStatusMember"}


def add_supergroup(service, chat_id, status=MEMBER, *, channel=True, archived=False, **group):
    group_id = -chat_id
    service.process({"@type": "updateSupergroup", "supergroup": {
        "id": group_id, "is_channel": channel, "status": status, **group}})
    service.process({"@type": "updateNewChat", "chat": {
        "@type": "chat", "id": chat_id, "title": f"Chat {chat_id}",
        "type": {"@type": "chatTypeSupergroup", "supergroup_id": group_id, "is_channel": channel},
        "permissions": {"can_send_basic_messages": True, "can_send_documents": True, "can_send_photos": True},
        "positions": [{"list": {"@type": "chatListArchive" if archived else "chatListMain"}, "order": "5"}],
        "last_message": {"id": 7, "chat_id": chat_id, "date": 10,
                         "sender_id": {"@type": "messageSenderChat", "chat_id": chat_id},
                         "content": {"@type": "messageText", "text": {"text": "News"}}}}})
    return service.chat(ChatKey("telegram", "account", chat_id))


@pytest.fixture
def service():
    service, _, _ = make_service()
    add_supergroup(service, CHANNEL)
    add_supergroup(service, GROUP, channel=False)
    return service


def test_channels_are_separate_and_can_appear_on_both_chat_lists(service):
    ids = lambda chats: [chat.key.chat_id for chat in chats]
    assert ids(chats_in_list(service, "chats")) == [GROUP]
    assert ids(chats_in_list(service, "channels")) == [CHANNEL]
    assert set(ids(chats_in_list(service, "chats", show_channels=True))) == {CHANNEL, GROUP}
    assert [entry[0] for entry in service.combined_chat_entries()] == [GROUP]
    key = ChatKey("telegram", "account", CHANNEL)
    assert service.combined_chat_preview(key, None) == (None, None)
    assert {entry[0] for entry in service.combined_chat_entries(show_channels=True)} == {GROUP, CHANNEL}
    revision, preview = service.combined_chat_preview(key, None, show_channels=True)
    assert preview.key == key and preview.last_preview.text == "News"
    assert service.combined_chat_preview(key, revision, show_channels=True) == (revision, None)
    assert service.combined_chat_preview(key, revision) == (None, None)
    archived = add_supergroup(service, -1003, archived=True)
    assert chats_in_list(service, "archive") == [archived]
    assert {entry[0] for entry in service.combined_chat_entries(show_channels=True)} == {GROUP, CHANNEL}


def test_a_channel_is_not_a_group(service):
    channel = service.chat(ChatKey("telegram", "account", CHANNEL))
    assert channel.is_channel and channel.has_membership and channel.shows_ads and not channel.is_group
    identity = service.chat_identity(channel.key)
    assert identity.is_channel and not identity.is_group
    assert profile_title(identity) == profile_title(channel) == "telegram_channel_info"


def test_enter_from_the_shared_list_opens_a_channel_in_telegram(service, monkeypatch):
    service.authorization_state = "authorizationStateReady"
    key = ChatKey("telegram", "account", CHANNEL)
    row = CombinedChat(key, "News")
    telegram = Mock(_service=service)
    window = SimpleNamespace(account_id="account", telegram_panel=telegram)
    sources = combined_navigation.CombinedChatSources.__new__(combined_navigation.CombinedChatSources)
    sources.window = window
    side_panel = Mock()
    monkeypatch.setattr(combined_navigation, "show_side_panel", side_panel)
    combined = SimpleNamespace(opened_row=None)

    assert sources.open(row, combined)
    assert combined.opened_row == row
    side_panel.assert_called_once_with(window, "telegram_panel")
    selected = telegram._open_chat_preview.call_args.args[0]
    assert selected.key == key and selected.is_channel
    telegram._open_chat_preview.call_args.kwargs["after_open"]()
    telegram._focus_opened_chat.assert_called_once_with()


def test_direct_messages_of_a_channel_stay_hidden(service):
    assert add_supergroup(service, -1004, channel=False, is_direct_messages_group=True) is None


@pytest.mark.parametrize("status, can_post", [
    (MEMBER, False),
    ({"@type": "chatMemberStatusLeft"}, False),
    ({"@type": "chatMemberStatusCreator", "is_member": True}, True),
    ({"@type": "chatMemberStatusCreator", "is_member": False}, False),
    ({"@type": "chatMemberStatusAdministrator", "rights": {"can_post_messages": True}}, True),
    ({"@type": "chatMemberStatusAdministrator", "rights": {"can_invite_users": True}}, False),
])
def test_only_the_owner_and_posting_admins_can_write(service, status, can_post):
    channel = add_supergroup(service, CHANNEL, status)
    for kind in ("messageText", "messageVoiceNote", "messageDocument", "messagePhoto", "messagePoll"):
        assert bool(accepts(channel, kind)) is can_post
    assert not channel.can_invite


def test_rows_do_not_repeat_the_channel_name(service):
    i18n = SimpleNamespace(t=lambda key: key, language="en-US")
    window = SimpleNamespace(i18n=i18n, settings={}, self_reference_label=lambda: "You")
    panel = SimpleNamespace(i18n=i18n, main_window=window, _service=service, _open_list="channels")
    channel = service.chat(ChatKey("telegram", "account", CHANNEL))
    group = service.chat(ChatKey("telegram", "account", GROUP))
    assert message_label(panel, channel, channel.last_preview).startswith("News")
    liked = replace(channel.last_preview, reactions=(("👍", 5),))
    assert "reactions_label" not in message_label(panel, channel, liked)
    assert "reactions_label" in message_label(panel, group, liked)
    assert message_label(panel, group, group.last_preview).startswith(f"Chat {GROUP}")
    assert chat_preview_label(panel, channel).startswith("News")


def test_lists_shared_with_other_chats_say_which_one_is_a_channel(service, monkeypatch):
    i18n = SimpleNamespace(t=lambda key: key, language="en-US")
    owner = {"@type": "chatMemberStatusCreator", "is_member": True}
    channel = add_supergroup(service, CHANNEL, owner)
    panel = SimpleNamespace(i18n=i18n, main_window=SimpleNamespace(i18n=i18n, settings={}), _service=service)
    for name, spoken in (("channels", False), ("archive", True), ("chats", True)):
        panel._open_list = name
        assert ("telegram_channel_label" in chat_label(panel, channel)) is spoken
    choose = Mock(return_value=None)
    monkeypatch.setattr(panel_operations, "choose", choose)
    TelegramOperationsMixin._select_destination(panel, "forward")
    labels = {choice.value.chat_id: choice.label for choice in choose.call_args.args[3]}
    assert "telegram_channel_label" in labels[CHANNEL]
    assert "telegram_channel_label" not in labels[GROUP]


def test_public_group_search_leaves_channels_to_the_general_search(service):
    found = lambda groups_only: [choice.value.chat_id for choice in public_chat_choices(
        service, [CHANNEL, GROUP], groups_only=groups_only)]
    assert found(True) == [GROUP]
    assert found(False) == [CHANNEL, GROUP]


def test_channel_profile_gives_its_description_and_followers():
    lines = profile_lines(SimpleNamespace(t=lambda key: f"{key} {{count}}" if key == "channels_followers" else key),
                          Profile(title="News", is_channel=True), {"description": "About"}, total=300)
    assert lines == ["contact_name: News", "about_label: About", "channels_followers 300"]


def test_loading_continues_until_telegram_has_no_more_chats():
    service, transport, _ = make_service()
    finished = service.load_all_chats()
    assert service.load_all_chats() is finished
    assert len(transport.sent) == 1
    for answer in ({"@type": "ok"}, {"@type": "ok"}, {"@type": "error", "code": 404, "message": "Not Found"}):
        assert not finished.done()
        assert transport.sent[-1]["@type"] == "loadChats"
        service.process({**answer, "@extra": transport.sent[-1]["@extra"]})
    assert finished.result() is None and len(transport.sent) == 3
    failed = service.load_all_chats()
    service.process({"@type": "error", "code": 500, "@extra": transport.sent[-1]["@extra"]})
    assert failed.exception().code == 500


class ListPanel(TelegramChatActionsMixin):
    def __init__(self, chats=()):
        self._init_chat_actions()
        self._service = Mock()
        self._chats = list(chats)
        self._chat_search_values = {}
        self.auth_pane = Mock(IsShown=lambda: False)
        self.chat_search = Mock(GetValue=lambda: "")
        self.i18n = SimpleNamespace(t=str)
        self.chats_accessible = SimpleNamespace(label="")
        self.main_window = Mock()
        self.chats_pane = Mock(IsShown=lambda: True)
        self.chats_list = Mock(GetItemCount=lambda: 0, HasFocus=lambda: False, GetFocusedItem=lambda: -1, GetFirstSelected=lambda: -1)
        self._list_column = str
        self._refresh_chats = Mock()
        self._show_pane = Mock()
        self._set_status = Mock()
        self._voice_pending = lambda: False
        self._active_chat_filter = lambda: "all"
        self.IsShownOnScreen = lambda: True
        self.after = []

    def _after_operation(self, future, success, *, failed="telegram_action_failed", valid):
        assert failed == "telegram_action_failed"
        self.after.append((future, success, valid))


def test_opening_channels_names_the_list_and_reports_none_only_after_loading():
    panel = ListPanel()
    panel._service.chats.return_value = []
    panel._focus_channels()
    assert panel._open_list == "channels" and panel.chats_accessible.label == "channels_title"
    panel._set_status.assert_not_called()
    panel._focus_channels()
    (future, loaded, valid), = panel.after
    assert future is panel._service.load_all_chats.return_value and valid()
    loaded(None)
    panel._set_status.assert_called_once_with("channels_none")
    panel._service.chats.return_value = [object()]
    loaded(None)
    panel._set_status.assert_called_with("no_results")
    panel.main_window.output.assert_not_called()
    panel.chats_list.HasFocus = lambda: True
    panel._switch_chat_list("chats")
    panel.main_window.output.assert_called_once_with("conversations")
    assert panel.chats_accessible.label == "conversations" and not valid()


def test_a_list_opened_for_the_first_time_starts_at_its_first_row():
    panel = ListPanel()
    panel.chats_list = Mock(GetItemCount=lambda: 40, HasFocus=lambda: False, GetFocusedItem=lambda: 30,
                            GetFirstSelected=lambda: 30)
    panel._switch_chat_list("channels")
    panel.chats_list.Focus.assert_called_once_with(0)
    panel.chats_list.Select.assert_called_once_with(0)


def test_counts_of_the_open_channel_do_not_reload_its_posts():
    panel = Mock()
    panel.IsBeingDeleted.return_value = False
    panel._connection_generation = 1
    panel._current_chat = SimpleNamespace(is_channel=True, key=ChatKey("telegram", "account", CHANNEL))
    data = {"chat_id": CHANNEL, "message_id": 7, "interaction": True}
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message_changed", data))
    panel._refresh_history_message.assert_not_called()
    panel._current_chat.is_channel = False
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message_changed", data))
    panel._refresh_history_message.assert_called_once_with(7)


def test_channels_have_their_navigation_row_shortcut_and_useful_filters():
    panel = Panel()
    panel._focus_channels = Mock()
    assert list(panel.navigation_row_labels()) == ["chats", "archive", "calls", "channels", "saved_messages"]
    assert panel.run_navigation_shortcut("main.ID_CHANNELS")
    panel._focus_channels.assert_called_once_with()
    assert [name for name, _, _ in available_filters("channels")] == ["all", "unread"]
    assert available_filters("chats") == available_filters("archive") == CHAT_FILTERS


@pytest.mark.parametrize("member, label", [(True, "channels_unfollow"), (False, "channels_follow")])
def test_the_membership_command_speaks_of_following(member, label):
    panel = Panel()
    channel = replace(panel._current_chat, kind="chatTypeSupergroup", is_channel=True,
                      member_chat=member, can_join=not member)
    action = panel._group_membership_action(channel, "chats")
    assert action.enabled and action.label == label
    assert panel._group_membership_action(replace(channel, is_owner=True), "chats").enabled is not member


def test_unfollowing_asks_first_and_confirms_with_channel_words(monkeypatch):
    box = Mock(return_value=wx.NO)
    monkeypatch.setattr(panel_groups.wx, "MessageBox", box)
    key = ChatKey("telegram", "account", CHANNEL)
    channel = ChatPreview(key, "News", "", 0, 0, False, "chatTypeSupergroup", member_chat=True, is_channel=True)
    panel = SimpleNamespace(i18n=SimpleNamespace(t=str), _current_chat=None, _chat_update=Mock(), _set_status=Mock(),
                            _service=Mock(chat=lambda _: channel))
    TelegramGroupsMixin._on_leave_group(panel, channel)
    assert box.call_args.args[:2] == ("telegram_channel_unfollow_confirm", "channels_unfollow")
    panel._chat_update.assert_not_called()
    box.return_value = wx.YES
    TelegramGroupsMixin._on_leave_group(panel, channel)
    panel._service.chat_action.assert_called_once_with(key, "leaveChat")
    panel._chat_update.call_args.args[2](None)
    panel._set_status.assert_called_once_with("channels_unfollowed")


def test_channel_ownership_blocks_unfollowing_even_if_it_changes_during_confirmation(monkeypatch):
    box = Mock(return_value=wx.YES)
    monkeypatch.setattr(panel_groups.wx, "MessageBox", box)
    key = ChatKey("telegram", "account", CHANNEL)
    channel = ChatPreview(key, "News", "", 0, 0, False, "chatTypeSupergroup", member_chat=True, is_channel=True)
    owned = replace(channel, is_owner=True)
    panel = SimpleNamespace(i18n=SimpleNamespace(t=str), _service=Mock(chat=lambda _: owned))
    TelegramGroupsMixin._on_leave_group(panel, owned)
    box.assert_not_called()
    TelegramGroupsMixin._on_leave_group(panel, channel)
    box.assert_called_once()
    panel._service.chat_action.assert_not_called()


@pytest.mark.parametrize("can_send, sending, text, voice, shown, enabled", [
    (True, False, "Hi", False, True, True),
    (True, True, "Hi", False, True, False),
    (False, False, "Hi", False, False, False),
    (True, False, " ", False, False, False),  # Nothing to send: Record is offered instead.
    (True, False, "Hi", True, False, False),  # A recording has its own Send.
])
def test_the_send_button_is_there_only_with_something_to_send(can_send, sending, text, voice, shown, enabled):
    key = ChatKey("telegram", "account", CHANNEL)
    panel = SimpleNamespace(
        _current_chat=ChatPreview(key, "News", "", 0, 0, can_send, "chatTypeSupergroup", is_channel=True),
        _sending=sending, _voice_pending=lambda: voice, _composer_has_text=lambda: bool(text.strip()),
        _focus_after_hidden_button=Mock(), messages_pane=Mock(),
        send_button=Mock(IsShown=lambda: not shown, IsEnabled=lambda: not enabled, HasFocus=lambda: True))
    TelegramPanel._refresh_send_button(panel)
    assert panel._composer_had_text == bool(text.strip())
    panel.send_button.Show.assert_called_once_with(shown)
    panel.send_button.Enable.assert_called_once_with(enabled)
    # A focused Send that goes away hands the focus on.
    assert panel._focus_after_hidden_button.called == (not shown)
