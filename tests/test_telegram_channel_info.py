"""Telegram channel info, channel edit and post statistics (no window opens)."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import wx

import telegram.panel_channels as panel_channels
import telegram.panel_receipts as panel_receipts
from telegram.channel_info import (ChannelSettings, available_reactions, can_change_channel_info,
                                   channel_edit_requests, channel_info_lines, channel_settings, edit_result,
                                   post_statistics_lines, reaction_setting, same_reactions, settled)
from telegram.modal_windows import end_windows, native_window
from telegram.models import ChatKey, ChatPreview, MessagePreview, chat_from_td
from telegram.panel_channels import TelegramChannelsMixin, emoji_choices, reaction_options
from telegram.panel_dialogs import Choice, TelegramChoiceDialog
from telegram.panel_group_members import TelegramGroupMembersMixin
from telegram.panel_receipts import TelegramReceiptsMixin
from telegram.panel_report import TelegramReportMixin
from tests.mnemonics import load_strings, mnemonic
from tests.locales import registered_locale_codes
from tests.test_telegram_channels import CHANNEL, add_supergroup
from tests.test_telegram_panel_commands import Panel
from tests.test_telegram_service import make_service

OWNER = {"@type": "chatMemberStatusCreator", "is_member": True}
MEMBER = {"@type": "chatMemberStatusMember"}
LEFT = {"@type": "chatMemberStatusLeft"}


def admin(**rights):
    return {"@type": "chatMemberStatusAdministrator", "rights": rights}


class Words:
    """Every key spoken as itself, with its fields, so a line shows both."""

    def t(self, key):
        fields = {"channels_followers": "{count}", "channels_reactions_line": "{setting}",
                  "telegram_channel_discussion": "{name}", "telegram_channel_reactions_only": "{emojis}",
                  "telegram_channel_reactions_custom": "{count}", "telegram_channel_edit_partial": "{changes}",
                  "telegram_post_views": "{count}", "telegram_post_forwards": "{count}",
                  "telegram_post_comments": "{count}", "community_comments_count": "{count}"}
        return f"&{key} {fields[key]}" if key in fields else f"&{key}"


I18N = Words()
SOME = {"@type": "chatAvailableReactionsSome", "max_reaction_count": 3, "reactions": [
    {"@type": "reactionTypeEmoji", "emoji": "👍"}, {"@type": "reactionTypeEmoji", "emoji": "🔥"},
    {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": 5}]}
#: Paid Star reactions on, with one emoji and one custom emoji.
PAID = {"@type": "chatAvailableReactionsSome", "max_reaction_count": 2, "reactions": [
    {"@type": "reactionTypePaid"}, {"@type": "reactionTypeEmoji", "emoji": "👍"},
    {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": 7}]}
ONLY_PAID = {"@type": "chatAvailableReactionsSome", "reactions": [{"@type": "reactionTypePaid"}]}


# The info window

def test_channel_info_says_the_followers_right_after_the_name_and_then_the_rest():
    chat = {"title": "News", "available_reactions": {"@type": "chatAvailableReactionsAll"}}
    group = {"status": MEMBER, "member_count": 10, "verification_status": {"is_verified": True},
             "sign_messages": True, "show_message_sender": True}
    full = {"member_count": 1200, "description": "Daily news"}
    assert channel_info_lines(I18N, chat, group, full, username="news", discussion="News chat") == [
        "channels_name: News, &channels_verified",
        "&channels_followers 1200",
        "&channels_you_follow",
        "telegram_username: @news",
        "telegram_public_link: https://t.me/news",
        "channels_description: Daily news",
        "&telegram_channel_discussion News chat",
        "&channels_reactions_line &channels_reactions_all",
        "&telegram_channel_signed",
        "&telegram_channel_signed_profiles",
    ]


@pytest.mark.parametrize("full, cached, said", [
    ({"member_count": 0}, 77, "&channels_followers 77"),  # TDLib's "0 if unknown"
    ({"member_count": 5}, 77, "&channels_followers 5"),
    ({"member_count": 0}, 0, None),
    (None, 9, "&channels_followers 9"),
])
def test_the_follower_count_falls_back_to_the_cached_supergroup(full, cached, said):
    lines = channel_info_lines(I18N, {"title": "News"}, {"status": MEMBER, "member_count": cached}, full)
    followers = [line for line in lines if "channels_followers" in line]
    assert followers == ([said] if said else [])


def test_a_failed_full_info_says_so_instead_of_a_silently_short_window():
    lines = channel_info_lines(I18N, {"title": "News"}, {"status": LEFT}, None)
    assert lines == ["channels_name: News", "&telegram_channel_details_failed", "&channels_you_do_not_follow"]
    assert "&telegram_channel_details_failed" not in channel_info_lines(I18N, {"title": "News"}, {}, {})


@pytest.mark.parametrize("status, role", [
    (OWNER, "&channels_you_are_owner"),
    ({"@type": "chatMemberStatusCreator", "is_member": False}, "&channels_you_are_owner"),
    (admin(can_post_messages=True), "&channels_you_are_admin"),
    (MEMBER, "&channels_you_follow"),
    (LEFT, "&channels_you_do_not_follow"),
    ({"@type": "chatMemberStatusBanned"}, "&channels_you_do_not_follow"),
    (None, "&channels_you_do_not_follow"),
])
def test_the_role_is_one_sentence(status, role):
    assert role in channel_info_lines(I18N, {"title": "News"}, {"status": status}, {})


def test_scam_and_fake_marks_follow_the_name():
    group = {"verification_status": {"is_scam": True, "is_fake": True}}
    assert channel_info_lines(I18N, {"title": "Win"}, group, {})[0] == (
        "channels_name: Win, &telegram_channel_scam, &telegram_channel_fake")


@pytest.mark.parametrize("available, said", [
    ({"@type": "chatAvailableReactionsAll", "max_reaction_count": 11}, "&channels_reactions_all"),
    ({"@type": "chatAvailableReactionsSome", "reactions": []}, "&channels_reactions_none"),
    (SOME, "&telegram_channel_reactions_only 👍 🔥, &telegram_channel_reactions_custom 1"),
    (PAID, "&telegram_channel_reactions_only 👍, &telegram_channel_reactions_custom 1, "
           "&telegram_channel_reactions_paid"),
    (ONLY_PAID, "&telegram_channel_reactions_only &telegram_channel_reactions_paid"),
    (None, None),
])
def test_allowed_reactions_are_all_none_or_the_list(available, said):
    lines = channel_info_lines(I18N, {"title": "News", "available_reactions": available}, {}, {})
    reactions = [line for line in lines if "channels_reactions_line" in line]
    assert reactions == ([f"&channels_reactions_line {said}"] if said else [])


def test_reaction_setting_reads_tdlib_kinds():
    assert reaction_setting(SOME) == ("some", ("👍", "🔥"), 1, False)
    assert reaction_setting({"@type": "chatAvailableReactionsSome", "reactions": [
        {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": 1}]}) == ("some", (), 1, False)
    assert reaction_setting(PAID) == ("some", ("👍",), 1, True)
    # Only the Star reaction is still a list, not "No reactions".
    assert reaction_setting(ONLY_PAID) == ("some", (), 0, True)
    assert reaction_setting({"@type": "chatAvailableReactionsSome", "reactions": []}) == ("none", (), 0, False)
    assert reaction_setting({"@type": "chatAvailableReactionsAll"}) == ("all", (), 0, False)
    assert reaction_setting({}) == ("", (), 0, False)


# Who may edit

@pytest.mark.parametrize("status, allowed", [
    (OWNER, True),
    ({"@type": "chatMemberStatusCreator", "is_member": False}, True),
    (admin(can_change_info=True), True),
    (admin(can_post_messages=True, can_change_info=False), False),
    (MEMBER, False),
    (LEFT, False),
    (None, False),
])
def test_only_the_owner_and_admins_who_change_info_edit_a_channel(status, allowed):
    assert can_change_channel_info(status) is allowed
    channel = chat_from_td({"id": CHANNEL, "type": {"@type": "chatTypeSupergroup", "is_channel": True}},
                           "account", group={"status": status, "is_channel": True})
    assert channel.can_edit_channel is allowed
    group = chat_from_td({"id": CHANNEL, "type": {"@type": "chatTypeSupergroup"}}, "account",
                         group={"status": status})
    assert not group.can_edit_channel


def channel(**fields):
    key = ChatKey("telegram", "test", CHANNEL)
    return ChatPreview(key, "News", "", 0, 0, False, "chatTypeSupergroup", is_channel=True,
                       member_chat=True, **fields)


def test_a_channels_menus_and_help_leave_its_commands_to_the_info_window():
    panel = Panel()
    panel._sponsor = None
    panel._service.can_view_group_members = lambda key: True
    panel._current_chat = channel(can_edit_channel=True)
    for view in ("chats", "messages"):
        enabled = {action.name for action in panel._actions(view) if action.enabled}
        assert not {"channel_edit", "group_members"} & enabled
        help_lines = " ".join(panel.telegram_help_lines(view))
        for label in ("channels_edit", "channels_people", "telegram_group_members"):
            assert label not in help_lines


def test_ctrl_shift_d_in_an_open_channel_shows_its_info_unless_it_discards_a_recording():
    panel = Panel()
    panel._sponsor = None
    panel._service.can_view_group_members = lambda key: False
    panel._current_chat = channel()
    chord = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("D"))
    assert panel._find_action_for_key("messages", chord, in_message_list=True) == "group_info"
    assert panel._find_action_for_key("messages", chord, in_composer=True) == "group_info"
    info = next(action for action in panel._actions("messages") if action.name == "group_info")
    assert info.label == "telegram_channel_info" and info.args == ("current",)
    panel._voice_state = "recording"
    assert panel._find_action_for_key("messages", chord, in_composer=True) == "discard_voice"


def test_ctrl_shift_d_in_a_private_chat_shows_the_contacts_info():
    panel = Panel()
    panel._sponsor = None
    panel._service.can_view_group_members = lambda key: False
    chat = panel._current_chat = replace(channel(), kind="chatTypePrivate", is_channel=False)
    assert chat.kind == "chatTypePrivate" and not chat.is_group
    chord = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("D"))
    assert panel._find_action_for_key("messages", chord, in_composer=True) is None
    panel._profile_for = lambda view: chat if view == "current" else None
    for place in ({"in_message_list": True}, {"in_composer": True}):
        assert panel._find_action_for_key("messages", chord, **place) == "group_info"
    info = next(action for action in panel._actions("messages") if action.name == "group_info")
    assert info.label == "telegram_profile" and info.args == ("current",) and info.context
    panel._voice_state = "recording"
    assert panel._find_action_for_key("messages", chord, in_composer=True) == "discard_voice"


@pytest.mark.parametrize("key, name, handler", [("N", "new_chat", "_on_new_telegram_chat"),
                                                ("F", "search_chats", "_focus_chat_search")])
def test_new_chat_and_chat_search_work_in_an_open_chat(key, name, handler):
    panel = Panel()
    panel._sponsor = None
    panel._service.can_view_group_members = lambda key: False
    panel._current_chat = channel()
    for place in ({"in_message_list": True}, {"in_composer": True}):
        assert panel._find_action_for_key("messages", (wx.ACCEL_CTRL, ord(key)), **place) == name
    setattr(panel, handler, Mock())
    panel._run_action("messages", name)
    getattr(panel, handler).assert_called_once_with()
    assert next(action for action in panel._actions("messages") if action.name == name).context is False


# The edit requests

#: What the edit dialog starts from for a channel whose reactions are SOME.
BEFORE = ChannelSettings("News", "Daily", "some", ("👍", "🔥"), True, False, 1)


def test_only_what_changed_is_sent():
    assert channel_edit_requests(CHANNEL, 1001, BEFORE, BEFORE, SOME) == []
    after = replace(BEFORE, title="World", description="Hourly")
    assert channel_edit_requests(CHANNEL, 1001, BEFORE, after, SOME) == [
        ("channels_name", {"@type": "setChatTitle", "chat_id": CHANNEL, "title": "World"}),
        ("channels_description", {"@type": "setChatDescription", "chat_id": CHANNEL, "description": "Hourly"}),
    ]


def test_reactions_keep_the_count_order_and_custom_emoji_already_allowed():
    (label, request), = channel_edit_requests(CHANNEL, 1001, BEFORE, replace(BEFORE, emojis=("❤️", "👍")), SOME)
    assert label == "channels_reactions"
    # 👍 stays where it was, the new ❤️ follows it, 🔥 is gone, the custom emoji stays.
    assert request == {"@type": "setChatAvailableReactions", "chat_id": CHANNEL, "available_reactions": {
        "@type": "chatAvailableReactionsSome", "max_reaction_count": 3, "reactions": [
            {"@type": "reactionTypeEmoji", "emoji": "👍"}, {"@type": "reactionTypeEmoji", "emoji": "❤️"},
            {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": 5}]}}
    assert available_reactions("all", (), SOME) == {"@type": "chatAvailableReactionsAll", "max_reaction_count": 3}
    assert available_reactions("none", (), None) == {
        "@type": "chatAvailableReactionsSome", "reactions": [], "max_reaction_count": 11}
    # Unknown before and not chosen: nothing is sent.
    unknown = replace(BEFORE, reactions="", emojis=())
    assert channel_edit_requests(CHANNEL, 1001, unknown, unknown, None) == []


def test_the_same_emoji_in_another_order_is_no_change():
    assert channel_edit_requests(CHANNEL, 1001, BEFORE, replace(BEFORE, emojis=("🔥", "👍")), SOME) == []
    shuffled = {**SOME, "reactions": SOME["reactions"][::-1]}
    assert same_reactions(SOME, shuffled) and same_reactions(shuffled, SOME)
    assert not same_reactions(SOME, {**SOME, "reactions": SOME["reactions"][:2]})
    assert not same_reactions({"@type": "chatAvailableReactionsAll"}, {"@type": "chatAvailableReactionsSome"})
    assert same_reactions(None, {})


def test_paid_star_reactions_stay_unless_any_emoji_is_chosen():
    star = {"@type": "reactionTypePaid"}
    assert available_reactions("some", ("❤️", "👍"), PAID)["reactions"] == [
        star, {"@type": "reactionTypeEmoji", "emoji": "👍"}, {"@type": "reactionTypeEmoji", "emoji": "❤️"},
        {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": 7}]
    assert available_reactions("none", (), PAID) == {
        "@type": "chatAvailableReactionsSome", "reactions": [star], "max_reaction_count": 2}
    # TDLib's "all" excludes the Star reaction: choosing it turns Star reactions off.
    assert available_reactions("all", (), PAID) == {"@type": "chatAvailableReactionsAll", "max_reaction_count": 2}
    settings = channel_settings({"title": "News", "available_reactions": ONLY_PAID}, {}, {})
    assert (settings.reactions, settings.emojis, settings.paid) == ("some", (), True)
    assert channel_edit_requests(CHANNEL, 1001, settings, settings, ONLY_PAID) == []
    (_, request), = channel_edit_requests(CHANNEL, 1001, settings, replace(settings, emojis=("👍",)), ONLY_PAID)
    assert request["available_reactions"]["reactions"] == [star, {"@type": "reactionTypeEmoji", "emoji": "👍"}]


def test_signatures_are_one_request_and_a_profile_link_needs_a_signature():
    after = replace(BEFORE, sign_messages=False, show_sender=True)
    assert channel_edit_requests(CHANNEL, 1001, BEFORE, after, SOME) == [
        ("telegram_channel_sign_messages", {"@type": "toggleSupergroupSignMessages", "supergroup_id": 1001,
                                            "sign_messages": False, "show_message_sender": False})]
    after = replace(BEFORE, show_sender=True)
    assert channel_edit_requests(CHANNEL, 1001, BEFORE, after, SOME)[0][1]["show_message_sender"] is True


def test_settings_start_from_what_telegram_said_stripped():
    group = {"sign_messages": False, "show_message_sender": True}
    settings = channel_settings({"title": " News ", "available_reactions": SOME}, group, {"description": "Daily\n"})
    assert settings == ChannelSettings("News", "Daily", "some", ("👍", "🔥"), False, False, 1)
    assert channel_settings({"available_reactions": PAID}, {}, None).paid


def test_each_change_is_reported_by_name_when_some_fail():
    labels = ["channels_name", "channels_reactions"]
    assert edit_result(I18N, labels, [True, True]) == ("channels_edited", {})
    assert edit_result(I18N, labels, [False, False]) == ("channel_edit_failed", {})
    assert edit_result(I18N, labels, [True, False]) == ("telegram_channel_edit_partial",
                                                        {"changes": "channels_reactions"})


def test_settled_waits_for_every_answer():
    first, second = Future(), Future()
    combined = settled([first, second])
    second.set_exception(RuntimeError())
    assert not combined.done()
    first.set_result({})
    assert combined.result() == [True, False]
    assert settled([]).result() == []


def test_reaction_choices_offer_the_current_list_only_when_there_is_one():
    assert [setting for setting, _ in reaction_options(I18N, BEFORE)] == ["all", "keep", "choose", "none"]
    assert [setting for setting, _ in reaction_options(I18N, replace(BEFORE, reactions="all"))] == [
        "all", "choose", "none"]
    assert [choice.value for choice in emoji_choices(("👍", "❤️"), ("🔥", "👍"))] == ["👍", "❤️", "🔥"]


def test_with_paid_star_reactions_any_emoji_says_it_turns_them_off():
    paid = replace(BEFORE, emojis=("👍",), paid=True)
    assert reaction_options(I18N, paid) == (
        ("all", "&telegram_channel_reactions_all_unpaid"),
        ("keep", "&telegram_channel_reactions_only 👍, &telegram_channel_reactions_custom 1, "
                 "&telegram_channel_reactions_paid"),
        ("choose", "&telegram_channel_reactions_choose"), ("none", "&channels_reactions_none"))
    assert reaction_options(I18N, BEFORE)[0] == ("all", "&channels_reactions_all")


def test_the_emoji_checklist_checks_the_emoji_allowed_now():
    results = Mock(GetSelection=lambda: -1)
    dialog = SimpleNamespace(choices=[Choice("👍", "👍"), Choice("❤️", "❤️"), Choice("🔥", "🔥")], _visible=[],
                             command=None,
                             multiple=True, checked={"👍", "🔥"}, results=results,
                             search=Mock(GetValue=lambda: ""), _refresh_ok=Mock())
    TelegramChoiceDialog._refill(dialog)
    assert results.Check.call_args_list == [call(0, True), call(1, False), call(2, True)]
    assert TelegramChoiceDialog.selected_values(dialog) == ["👍", "🔥"]


# The edit flow, with the dialog replaced

class FakeDialog:
    answer = wx.ID_OK
    values_given = ("World", "Daily", "keep", None)
    checks = (True, False)
    created = []

    def __init__(self, parent, i18n, title, name, description, reactions, admin_profiles, *, limits,
                 reaction_options, options):
        FakeDialog.created.append(dict(parent=parent, title=title, name=name, description=description,
                                       reactions=reactions, limits=limits, options=[label for label, _ in options],
                                       reaction_options=reaction_options))
        self.options = [Mock(GetValue=lambda: self.checks[0]), Mock()]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ShowModal(self):
        return self.answer

    def values(self):
        return self.values_given

    def option_values(self):
        return list(self.checks)


#: The info window the edit is opened over.
WINDOW = object()
KEY = ChatKey("telegram", "account", CHANNEL)


class EditPanel(TelegramChannelsMixin):
    def __init__(self, service):
        self._service = service
        self.i18n = I18N
        self.status = Mock()
        self.main_window = Mock()
        self._set_status = Mock()
        self.failures = []

    def edit(self):
        self.done = Mock()
        self._edit_channel(KEY, WINDOW, self.done)

    def _after_operation(self, future, success, *, valid=None, fallback=None, failed=None):
        if valid is not None and not valid():
            return
        try:
            result = future.result(timeout=0)
        except Exception:
            self.failures.append(future)
            if fallback:
                fallback()
        else:
            success(result)


@pytest.fixture
def edit_setup(monkeypatch):
    service, transport, _ = make_service()
    add_supergroup(service, CHANNEL, OWNER, sign_messages=True)
    service.process({"@type": "updateChatAvailableReactions", "chat_id": CHANNEL, "available_reactions": SOME})
    service.process({"@type": "updateActiveEmojiReactions", "emojis": ["👍", "❤️", "🔥", "👍"]})
    answers = []
    original = service.request

    def request(payload):
        future = original(payload)
        extra = transport.sent[-1]["@extra"]
        if payload["@type"] == "getSupergroupFullInfo":
            service.process({"@type": "supergroupFullInfo", "description": "Daily", "@extra": extra})
        else:
            answers.append(payload)
            answer = {"@type": "error", "code": 400} if payload["@type"] == "setChatAvailableReactions" else {
                "@type": "ok"}
            service.process({**answer, "@extra": extra})
        return future

    service.request = request
    FakeDialog.created = []
    monkeypatch.setattr(panel_channels, "ChannelEditDialog", FakeDialog)
    monkeypatch.setattr(panel_channels, "is_on_top", lambda window: window is WINDOW)
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    return EditPanel(service), answers


def test_editing_sends_the_changed_name_and_reports_success(edit_setup):
    panel, sent = edit_setup
    panel.edit()
    created, = FakeDialog.created
    assert created["parent"] is WINDOW
    assert (created["name"], created["description"], created["reactions"]) == ("Chat -1001", "Daily", "keep")
    assert created["limits"] == (128, 255)
    assert created["options"] == ["&telegram_channel_sign_messages", "&telegram_channel_show_authors"]
    assert [request["@type"] for request in sent] == ["setChatTitle"]
    panel._set_status.assert_called_once_with("channels_edited")
    panel.done.assert_called_once_with()


def test_a_refused_reaction_change_is_named_while_the_rest_is_saved(edit_setup, monkeypatch):
    panel, sent = edit_setup
    choose = Mock(return_value=["❤️"])
    monkeypatch.setattr(panel_channels, "choose", choose)
    FakeDialog.values_given = ("World", "Daily", "choose", None)
    try:
        panel.edit()
    finally:
        FakeDialog.values_given = ("World", "Daily", "keep", None)
    assert choose.call_args.args[0] is WINDOW
    assert [choice.value for choice in choose.call_args.args[3]] == ["👍", "❤️", "🔥"]
    assert choose.call_args.kwargs == {"multiple": True, "checked": ("👍", "🔥")}
    assert [request["@type"] for request in sent] == ["setChatTitle", "setChatAvailableReactions"]
    panel._set_status.assert_called_once_with("telegram_channel_edit_partial", changes="channels_reactions")


def test_cancel_sends_nothing_and_says_nothing(edit_setup):
    panel, sent = edit_setup
    FakeDialog.answer = wx.ID_CANCEL
    try:
        panel.edit()
    finally:
        FakeDialog.answer = wx.ID_OK
    assert len(FakeDialog.created) == 1 and sent == []
    panel._set_status.assert_not_called()
    panel.done.assert_not_called()


def test_the_edit_window_opens_only_over_the_info_window_it_came_from(edit_setup, monkeypatch):
    panel, sent = edit_setup
    # It was closed, or another window opened over it, while Telegram answered.
    monkeypatch.setattr(panel_channels, "is_on_top", lambda window: False)
    panel.edit()
    assert FakeDialog.created == [] and sent == []
    panel._set_status.assert_not_called()


def test_an_empty_name_is_said_before_any_emoji_list(edit_setup, monkeypatch):
    panel, sent = edit_setup
    choose = Mock(return_value=["❤️"])
    monkeypatch.setattr(panel_channels, "choose", choose)
    FakeDialog.values_given = ("", "Daily", "choose", None)
    try:
        panel.edit()
    finally:
        FakeDialog.values_given = ("World", "Daily", "keep", None)
    choose.assert_not_called()
    panel._set_status.assert_called_once_with("channels_name_required")
    assert sent == []


@pytest.mark.parametrize("given, picked", [
    (("Chat -1001", "Daily", "keep", None), None),
    # The emoji list cancelled, nothing else changed.
    (("Chat -1001", "Daily", "choose", None), []),
])
def test_ok_without_a_change_says_there_was_nothing_to_save(edit_setup, monkeypatch, given, picked):
    panel, sent = edit_setup
    monkeypatch.setattr(panel_channels, "choose", Mock(return_value=picked))
    FakeDialog.values_given = given
    try:
        panel.edit()
    finally:
        FakeDialog.values_given = ("World", "Daily", "keep", None)
    assert sent == []
    panel._set_status.assert_called_once_with("telegram_channel_unchanged")


def test_rights_lost_while_telegram_answered_say_the_edit_failed(edit_setup):
    panel, sent = edit_setup
    chat = panel._service.chat(KEY)
    panel._service.chat = lambda key: replace(chat, can_edit_channel=False)
    panel.edit()
    assert FakeDialog.created == [] and sent == []
    panel._set_status.assert_called_once_with("channel_edit_failed")
    panel.done.assert_called_once_with()  # the window takes its button away


def test_a_channel_without_a_supergroup_id_says_the_edit_failed(edit_setup):
    panel, sent = edit_setup
    panel._service.request = Mock()
    panel._service.group_reference = lambda key: ("", None)
    panel.edit()
    panel._service.request.assert_not_called()
    assert FakeDialog.created == []
    panel._set_status.assert_called_once_with("channel_edit_failed")


def test_a_failed_details_request_says_editing_is_unavailable(edit_setup):
    panel, sent = edit_setup
    future = Future()
    future.set_exception(RuntimeError())
    panel._service.request = Mock(return_value=future)
    panel.edit()
    panel._set_status.assert_called_once_with("telegram_channel_edit_unavailable")
    assert FakeDialog.created == []


# The info flow

class InfoWindow:
    """ChannelInfoDialog without a window; *play* is what its user does."""

    opened = []
    play = staticmethod(lambda window: None)

    def __init__(self, parent, title, lines):
        self.title, self.lines, self.rights, self.ended = title, [lines], [], None
        self.pressed = {}
        self.edit_button, self.people_button = (
            SimpleNamespace(Bind=lambda event, handler, name=name: self.pressed.update({name: handler}))
            for name in ("edit", "people"))
        InfoWindow.opened.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def ShowModal(self):
        InfoWindow.play(self)

    def IsModal(self):
        return self.ended is None

    def IsEnabled(self):
        return True

    def EndModal(self, code):
        self.ended = code

    def show_lines(self, lines):
        self.lines.append(lines)

    def offer(self, **rights):
        self.rights.append(rights)

    def press(self, name):
        self.pressed[name](None)


class InfoPanel(TelegramGroupMembersMixin, EditPanel):
    def __init__(self, service):
        super().__init__(service)
        self.restore_focus = Mock()
        self._write_to_person = Mock()
        self._browse_people = Mock(return_value=None)

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True

    def show(self, play=lambda window: None, selected=lambda: True):
        InfoWindow.play = staticmethod(play)
        self._show_channel_info(KEY, "chats", selected)


@pytest.fixture
def info(monkeypatch):
    InfoWindow.opened, FakeDialog.created = [], []
    monkeypatch.setattr(panel_channels, "ChannelInfoDialog", InfoWindow)
    monkeypatch.setattr(panel_channels, "ChannelEditDialog", FakeDialog)
    monkeypatch.setattr(panel_channels, "restore_focus", Mock())
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: None))
    return InfoWindow.opened


def own_channel(status=OWNER):
    """A panel whose service answers at once, as Telegram does for *status*."""
    service, _, _ = make_service()
    add_supergroup(service, CHANNEL, status)

    def request(payload):
        if payload["@type"] == "setChatTitle":
            service.process({"@type": "updateChatTitle", "chat_id": CHANNEL, "title": payload["title"]})
        return answered({"@type": "ok", "description": "Daily"})

    service.request = request
    return InfoPanel(service)


def answered(value):
    future = Future()
    future.set_result(value)
    return future


def test_channel_info_fetches_the_full_info_and_the_discussion_group_name(info):
    service, _, _ = make_service()
    add_supergroup(service, CHANNEL, MEMBER, usernames={"active_usernames": ["news"]}, member_count=40)
    full = {"@type": "supergroupFullInfo", "member_count": 0, "description": "Daily", "linked_chat_id": -2002,
            "can_get_members": False}
    found = {"@type": "chat", "id": -2002, "title": "News chat",
             "type": {"@type": "chatTypeSupergroup", "supergroup_id": 2002}}
    service.request = Mock(side_effect=[answered(full), answered(found)])
    InfoPanel(service).show()
    assert [request.args[0] for request in service.request.call_args_list] == [
        {"@type": "getSupergroupFullInfo", "supergroup_id": 1001}, {"@type": "getChat", "chat_id": -2002}]
    lines, = info[0].lines
    assert lines[:3] == ["channels_name: Chat -1001", "&channels_followers 40", "&channels_you_follow"]
    assert "telegram_username: @news" in lines and "&telegram_channel_discussion News chat" in lines
    assert "channels_description: Daily" in lines
    # Known now: the second time needs no getChat.
    service.request = Mock(side_effect=[answered(full)])
    InfoPanel(service).show()
    assert info[1].lines == [lines]


def test_channel_info_still_opens_and_says_the_failure(info):
    service, _, _ = make_service()
    add_supergroup(service, CHANNEL, LEFT)
    failed = Future()
    failed.set_exception(RuntimeError())
    service.request = Mock(return_value=failed)
    InfoPanel(service).show()
    window, = info
    assert window.title == "telegram_channel_info"
    assert window.lines == [["channels_name: Chat -1001", "&telegram_channel_details_failed",
                             "&channels_you_do_not_follow"]]


@pytest.mark.parametrize("status, edit, people", [
    (OWNER, True, True), (admin(can_change_info=True), True, True), (admin(can_post_messages=True), False, True),
    (MEMBER, False, False), (LEFT, False, False)])
def test_the_info_window_has_a_button_for_what_the_user_may_do(info, status, edit, people):
    own_channel(status).show()
    assert info[0].rights == [{"edit": edit, "people": people}]


def test_channel_info_opens_only_while_the_channel_is_selected_and_no_other_window_is_open(info):
    panel = own_channel()
    panel.show(selected=lambda: False)
    with native_window():
        panel.show()
    assert info == []


def test_after_an_edit_the_info_window_shows_the_channel_as_it_is_now(info):
    panel = own_channel()
    selected = [True]

    def rename(window):
        # The list has no focus now, nor perhaps this channel selected.
        selected[0] = False
        window.press("edit")
        assert FakeDialog.created[0]["parent"] is window

    panel.show(rename, lambda: selected[0])
    window, = info
    assert [lines[0] for lines in window.lines] == ["channels_name: Chat -1001", "channels_name: World"]
    assert window.ended is None and len(window.rights) == 2
    panel._set_status.assert_called_once_with("channels_edited")


def test_info_that_cannot_be_read_again_stays_as_it_is(info):
    panel = own_channel()

    def offline(window):
        failed = Future()
        failed.set_exception(RuntimeError())
        panel._service.request = lambda payload: failed
        add_supergroup(panel._service, CHANNEL, admin(can_post_messages=True))
        window.press("people")

    panel.show(offline)
    assert len(info[0].lines) == 1 and info[0].rights[-1] == {"edit": False, "people": True}


def test_an_edit_saved_once_the_info_window_is_closed_is_only_spoken(info):
    panel = own_channel()
    waiting, request = Future(), panel._service.request
    panel._service.request = lambda payload: waiting if payload["@type"] == "setChatTitle" else request(payload)
    reports = []
    after = panel._after_operation
    panel._after_operation = lambda future, success, **kwargs: (
        after(future, success, **kwargs) if future.done() else reports.append((future, success)))
    panel.show(lambda window: window.press("edit"))
    waiting.set_result({"@type": "ok"})
    (future, report), = reports
    report(future.result(timeout=0))
    panel._set_status.assert_called_once_with("channels_edited")
    assert len(info) == 1 and len(info[0].lines) == 1


def test_back_from_the_people_the_info_window_stays_with_the_button_focused(info):
    panel = own_channel()
    panel.show(lambda window: window.press("people"))
    window, = info
    panel._browse_people.assert_called_once_with(panel._service.chat(KEY), "chats", window)
    panel_channels.restore_focus.assert_called_once_with(window.people_button)
    assert window.ended is None and len(window.lines) == 2
    panel._write_to_person.assert_not_called()


def test_writing_to_a_person_closes_the_info_window_first(info):
    panel, anna = own_channel(), object()
    panel._browse_people.return_value = anna
    panel._write_to_person.side_effect = lambda chat: info[0].press("edit")  # closed: nothing opens over it
    panel.show(lambda window: window.press("people"))
    assert info[0].ended == wx.ID_OK and len(info[0].lines) == 1
    panel._write_to_person.assert_called_once_with(anna)
    assert FakeDialog.created == []
    panel.restore_focus.assert_not_called()


def test_an_account_ended_under_the_people_closes_the_info_window_too(info):
    panel = own_channel()

    def ended(chat, view, window):
        panel._service = None
        end_windows()
        return object()

    panel._browse_people.side_effect = ended
    panel.show(lambda window: window.press("people"))
    assert info[0].ended == wx.ID_CANCEL and len(info[0].lines) == 1
    panel._write_to_person.assert_not_called()
    panel.restore_focus.assert_called_once_with()


def test_rights_lost_while_the_info_window_was_open_take_its_buttons_away(info):
    panel = own_channel()

    def demoted(window):
        add_supergroup(panel._service, CHANNEL, MEMBER)
        window.press("people")

    panel.show(demoted)
    panel._browse_people.assert_not_called()
    panel._set_status.assert_called_once_with("channel_people_unavailable")
    assert info[0].rights[-1] == {"edit": False, "people": False}


def test_the_service_keeps_allowed_reactions_and_telegram_s_emoji_list():
    service, _, events = make_service()
    add_supergroup(service, CHANNEL, MEMBER, sign_messages=True)
    key = ChatKey("telegram", "account", CHANNEL)
    service.process({"@type": "updateChatAvailableReactions", "chat_id": CHANNEL, "available_reactions": SOME})
    raw, group = service.channel_records(key)
    assert raw["available_reactions"] == SOME and group["sign_messages"] is True
    raw["title"] = "changed"
    assert service.channel_records(key)[0]["title"] == "Chat -1001"
    service.process({"@type": "updateActiveEmojiReactions", "emojis": ["👍", "", 3, "👍", "🔥"]})
    assert service.active_emoji_reactions == ("👍", "🔥")


# Post statistics in Message info

def test_post_statistics_come_from_interaction_info():
    post = {"interaction_info": {"view_count": 1500, "forward_count": 0,
                                 "reply_info": {"reply_count": 4}}}
    assert post_statistics_lines(I18N, post, channel=True) == [
        "&telegram_post_views 1500", "&telegram_post_forwards 0", "&telegram_post_comments 4"]
    assert post_statistics_lines(I18N, post) == ["&telegram_post_views 1500", "&community_comments_count 4"]
    assert post_statistics_lines(I18N, {"interaction_info": {"view_count": 3, "forward_count": 2}}, channel=True) == [
        "&telegram_post_views 3", "&telegram_post_forwards 2"]
    assert post_statistics_lines(I18N, {}, channel=True) == []
    assert post_statistics_lines(I18N, {"interaction_info": {"view_count": 0, "forward_count": 0}}) == []


class ReceiptsPanel(TelegramReceiptsMixin, TelegramReportMixin):
    def __init__(self, service, chat, message):
        self._service, self._current_chat, self._message = service, chat, message
        self.failures = []
        self.i18n = SimpleNamespace(t=I18N.t, language="en-US")
        self.main_window = SimpleNamespace(i18n=self.i18n, settings={}, self_reference_label=lambda: "You")

    def _selected_message(self):
        return self._message

    def _selection_is(self, view, key, message_id=None):
        return True

    def _properties_for(self, message):
        return {}

    _after_operation = EditPanel._after_operation


@pytest.mark.parametrize("answer, said", [
    ({"@type": "message", "interaction_info": {"view_count": 42, "forward_count": 1}},
     ["&telegram_post_views 42", "&telegram_post_forwards 1"]),
    (RuntimeError(), []),
])
def test_message_info_adds_the_counts_telegram_has_now(monkeypatch, answer, said):
    shown = []
    monkeypatch.setattr(panel_receipts, "show_profile_text", lambda parent, title, lines: shown.append(lines))
    chat = channel()
    future = Future()
    future.set_exception(answer) if isinstance(answer, Exception) else future.set_result(answer)
    service = Mock(chat=lambda key: chat, message_action=Mock(return_value=future))
    post = MessagePreview(chat.key, 9, "Hello", 0, False, "messageText", True, sender_id=CHANNEL,
                          sender_is_chat=True)
    ReceiptsPanel(service, chat, post)._show_telegram_message_data()
    service.message_action.assert_called_once_with(chat.key, 9, "getMessage")
    lines, = shown
    assert [line for line in lines if "telegram_post" in line] == said


# Every label of these windows has its own Alt letter

EDIT_KEYS = ("channels_name", "channels_description", "channels_reactions", "telegram_channel_sign_messages",
             "telegram_channel_show_authors", "channels_admin_profiles")


INFO_KEYS = ("channels_edit", "channels_people", "close")


@pytest.mark.parametrize("keys", [EDIT_KEYS, INFO_KEYS], ids=["edit", "info"])
@pytest.mark.parametrize("locale", registered_locale_codes())
def test_the_letters_of_a_channels_windows_do_not_collide(locale, keys):
    strings = load_strings(locale)
    letters = [mnemonic(strings[key]) for key in keys]
    assert None not in letters and len(set(letters)) == len(letters), dict(zip(keys, letters))
