from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.models import ChatKey, ChatPreview, MessagePreview
from telegram.panel_audio_speed import TelegramAudioSpeedMixin, open_speed_stream
from telegram.panel_chat_actions import TelegramChatActionsMixin
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_content import TelegramContentMixin
from telegram.panel_dialogs import Choice, filter_choices
from telegram.panel_groups import is_group_invite
from telegram import panel_message_actions
from telegram.panel_message_actions import TelegramMessageActionsMixin
from telegram.panel_profiles import profile_lines
from telegram.panel_playback import Playback, TelegramPlaybackMixin
from telegram.panel_private_actions import TelegramPrivateActionsMixin
from telegram.panel_timeline_navigation import TelegramTimelineNavigationMixin, matching_neighbor
from telegram.presentation import Row
from telegram.profiles import Profile
from tests.test_audio_seek_shortcuts import _FakeChannelRejectsExactEnd


class Panel(TelegramCommandsMixin, TelegramAudioSpeedMixin, TelegramMessageActionsMixin,
            TelegramPrivateActionsMixin, TelegramTimelineNavigationMixin, TelegramChatsMixin,
            TelegramChatActionsMixin, TelegramContentMixin):
    def __init__(self):
        self.key = ChatKey("telegram", "account", 10)
        self.message = MessagePreview(self.key, 20, "Example", 0, False, "messageText", True)
        self._current_chat = ChatPreview(self.key, "Anna", "", 0, 0, True, "chatTypePrivate")
        self._service = SimpleNamespace(authorization_state="authorizationStateReady", can_view_group_members=lambda key: True)
        self._voice_state = "idle"
        self._playback = None
        self._reply_to = None
        self._open_list = "chats"
        self._reaction_pending = False
        self._saving_to_telegram = False
        self._quote_path = []
        self._chat_update_pending = set()
        self._init_message_actions()
        self._message_capability_cache[(self.key, 20)] = {
            "can_be_forwarded": True, "can_be_replied": True, "can_be_copied": True,
            "can_get_link": True, "can_be_saved": True, "can_be_edited": True,
            "can_be_deleted_for_all_users": True,
        }
        self.profile = Profile("Anna", 10, "Anna", "", "+48123456789", "example")
        # Online AI off: install-wide settings with nothing saved.
        self.main_window = SimpleNamespace(settings={}, output=Mock(), save_settings=Mock(),
                                           _app_settings=SimpleNamespace(get=lambda key, default=None: default,
                                                                         get_snapshot=lambda key: None))
        self.i18n = SimpleNamespace(t=lambda key: key)
        self._forward_selected = Mock()
        self._copy_profile_field = Mock()
        self._refresh_action_buttons = Mock()
        self._set_status = Mock()

    def _selected_chat(self):
        return self._current_chat

    def _selected_message(self):
        return self.message

    def _profile_for(self, view):
        return self.profile if view in ("chats", "current") or self.message is not None else None

    def _voice_pending(self):
        return False

    def _voice_available(self):
        return True

    def _can_play_selected(self):
        return False

    def _can_add_contact(self, profile):
        return False

    def _can_step_topic(self, direction):
        return False


def test_native_menu_help_and_shortcut_route_share_labels_and_handler(monkeypatch):
    panel = Panel()
    labels = []
    callbacks = {}

    class FakeMenu:
        def Append(self, id_, label):
            labels.append(label)
            return label

        def AppendSubMenu(self, menu, label):
            labels.append(label)

        def Bind(self, event, callback, item):
            callbacks[item] = callback

        def Destroy(self):
            pass

    def activate_menu(menu):
        callbacks[copy_label](None)

    monkeypatch.setattr(wx, "Menu", FakeMenu)
    panel.chats_list = SimpleNamespace(PopupMenu=activate_menu)
    copy = next(action for action in panel._actions("chats") if action.name == "copy_phone")
    copy_label = panel._action_label_with_shortcut(copy)
    assert copy_label in panel.telegram_help_lines("chats")
    assert panel._find_action_for_key("chats", (5, ord("C"))) == "copy_phone"
    panel._show_action_menu("chats")
    assert "telegram_copy" in labels and copy_label in labels
    assert labels.count("telegram_share_menu") == 1
    assert "telegram_share_profile" in labels and "telegram_share_phone" in labels
    panel._copy_profile_field.assert_called_once_with("chats", "phone")

    panel.main_window.settings["keyboard_shortcuts"] = {"messages.ID_CTRL_SHIFT_E": [2, ord("J")]}
    assert panel._find_action_for_key("messages", (6, ord("E"))) is None
    assert panel._find_action_for_key("messages", (2, ord("J"))) == "forward"
    panel._run_action("messages", "forward")
    panel._forward_selected.assert_called_once_with(False)


@pytest.mark.parametrize(("key", "action", "position"), [
    (wx.WXK_LEFT, "seek_back", 2500),
    (wx.WXK_RIGHT, "seek_forward", 3500),
    (wx.WXK_PAGEUP, "seek_back_minute", 0),
    (wx.WXK_PAGEDOWN, "seek_forward_minute", 9000),
    (wx.WXK_HOME, "seek_start", 0),
    (wx.WXK_END, "seek_end", 11999),
])
def test_telegram_audio_seek_keys_match_whatsapp_and_help(key, action, position):
    panel = Panel()
    panel._seek = lambda *args: TelegramPlaybackMixin._seek(panel, *args)
    chord = (wx.ACCEL_SHIFT, key)
    # With nothing playing, Shift+Home and Shift+End select, as in WhatsApp.
    silent = {wx.WXK_HOME: "select_to_start", wx.WXK_END: "select_to_end"}.get(key)
    assert panel._find_action_for_key("messages", chord, in_message_list=True) == silent
    stream = _FakeChannelRejectsExactEnd(position_seconds=30, length_seconds=120)
    panel._playback = Playback((panel.key, panel.message.message_id), stream=stream)
    assert panel._find_action_for_key("messages", chord, in_composer=True) is None
    assert panel._find_action_for_key("messages", chord, in_message_list=True) == action
    command = next(item for item in panel._actions("messages") if item.name == action)
    assert panel._action_label_with_shortcut(command) in panel.telegram_help_lines("messages")
    panel._run_action("messages", action)
    assert stream.get_position() == position


def test_protected_messages_and_missing_identity_data_do_not_offer_copy_or_forward():
    panel = Panel()
    panel._current_chat = replace(panel._current_chat, protected=True)
    panel.profile = Profile("Anna", 10)
    actions = {action.name for action in panel._actions("messages") if action.enabled}
    assert {"copy", "copy_file", "download", "forward", "share_copy", "copy_phone", "copy_mention"}.isdisjoint(actions)
    assert "reply" in actions and "copy_link" in actions
    panel._run_action("messages", "forward")
    panel._forward_selected.assert_not_called()
    assert panel._find_action_for_key("messages", (6, ord("E"))) is None
    panel.message = None
    assert "reply" not in {action.name for action in panel._actions("messages") if action.enabled}


def test_winzapp_speed_steps_update_tempo_label_settings_and_shortcuts():
    panel = Panel()
    panel._playback = SimpleNamespace(source=object(), stream=SimpleNamespace(tempo=0), speed_index=0)
    assert "telegram_speed_normal" in panel.telegram_help_lines("messages")
    assert panel._find_action_for_key("messages", (1, ord("."))) == "speed_up"
    assert panel._find_action_for_key("messages", (1, ord(","))) == "speed_down"
    assert not any(action.context for action in panel._actions("messages") if action.name.startswith("speed"))
    panel._run_action("messages", "speed_up")
    assert panel._playback.stream.tempo == 50
    assert panel.main_window.settings["audio_playback"]["audio_default_speed"] == 1.5
    assert "telegram_speed_one_half" in panel.telegram_help_lines("messages")
    panel._run_action("messages", "speed_up")
    assert panel._playback.stream.tempo == 100
    panel._run_action("messages", "speed")
    assert panel._playback.stream.tempo == 0
    panel.main_window.output.assert_called_with("telegram_speed_normal")


def test_failed_fx_creation_releases_decoded_stream_and_preserves_playback():
    decoded, fallback = Mock(), object()
    file_stream = Mock(side_effect=(decoded, fallback))
    assert open_speed_stream("voice.ogg", 1.5, file_stream, Mock(side_effect=RuntimeError)) == (fallback, None)
    decoded.free.assert_called_once_with()


def test_picker_and_profile_use_display_text_and_never_serialize_ids():
    choices = [Choice(ChatKey("telegram", "me", 301), "Anna, @anya"), Choice(22, "Bartek")]
    assert filter_choices(choices, "ANN @ANY") == choices[:1]
    assert filter_choices(choices, "301") == []
    i18n = SimpleNamespace(t=lambda key: "{shown} z {total}" if key == "telegram_members_shown" else key)
    lines = profile_lines(i18n, Profile("Family", is_group=True), {"description": "Our group"}, members=("Anna",), total=6)
    assert lines[-2:] == ["1 z 6", "Anna"]
    assert is_group_invite("https://t.me/+AbCD_123")
    assert not is_group_invite("https://t.me.evil.test/+AbCD_123")
    assert not is_group_invite("https://t.me/some_public_profile")


@pytest.mark.parametrize("meanwhile", [False, True])
def test_a_file_that_comes_late_does_not_replace_what_was_copied_meanwhile(monkeypatch, tmp_path, meanwhile):
    panel, waiting, version = Panel(), [], [7]
    path = tmp_path / "report.pdf"
    path.write_bytes(b"x")
    panel.message = replace(panel.message, kind="messageDocument", file_id=5)
    panel._service.chat = lambda key: panel._current_chat
    panel._fetch_file, panel._report_late = Mock(), Mock()
    panel._after_operation = lambda future, success: waiting.append(success)
    clipboard = Mock()
    monkeypatch.setattr(wx, "TheClipboard", clipboard)
    monkeypatch.setattr(panel_message_actions, "_clipboard_version", lambda: version[0])
    panel._copy_attachment()
    version[0] += meanwhile
    waiting[0]({"local": {"path": str(path), "is_downloading_completed": True}})
    assert clipboard.SetData.called is not meanwhile
    if meanwhile:
        panel._report_late.assert_called_once_with("telegram_copy_superseded")
    else:
        panel._set_status.assert_called_once_with("telegram_copied")


def test_text_links_and_profile_do_not_change_plain_ctrl_c_or_duplicate_delete():
    panel = Panel()
    panel.message = replace(panel.message, text="Whole message https://example.test/", links=("https://example.test/",))
    actions = [action for action in panel._actions("messages") if action.enabled and action.context]
    assert not any(action.submenu == "telegram_copy" for action in actions)
    assert not any(action.name in ("copy_phone", "copy_mention", "copy_title") for action in actions)
    assert len([action for action in actions if "delete" in action.name]) == 1
    assert panel._find_action_for_key("messages", (2, ord("C")), in_message_list=True) == "copy"
    assert panel._find_action_for_key("messages", (6, ord("C")), in_message_list=True) == "copy_content_link"
    assert panel._find_action_for_key("messages", (2, ord("C")), in_composer=True) is None
    open_action = next(action for action in actions if action.name == "open_content")
    assert panel._action_label(open_action) == "open_link" and not open_action.button
    assert panel._action_label_with_shortcut(open_action) == "open_link (shortcut_key_enter)"
    # Ctrl+Enter shows a saved file in its folder, as in a WhatsApp chat.
    assert panel._find_action_for_key("messages", (2, wx.WXK_RETURN), in_message_list=True) is None
    panel.message = replace(panel.message, kind="messageDocument", file_id=5)
    assert panel._find_action_for_key("messages", (2, wx.WXK_RETURN), in_message_list=True) == "show_folder"
    # The menu has it only once the file has been saved.
    show = lambda: next(action for action in panel._actions("messages") if action.name == "show_folder")
    assert not show().context
    panel._remember_saved_attachment(panel.message, "C:/Saved/report.pdf")
    assert show().context


def test_adding_a_contact_in_an_empty_private_chat_targets_the_other_user():
    panel = Panel()
    panel.message = None
    panel._can_add_contact = lambda profile: profile == panel.profile
    panel._on_add_contact = Mock()
    assert "add_contact" in panel.telegram_help_lines("messages")
    panel._run_action("messages", "add_contact")
    panel._on_add_contact.assert_called_once_with("current")


def test_timeline_keys_agree_with_help_and_only_apply_to_message_list():
    panel = Panel()
    panel._current_chat = replace(panel._current_chat, kind="chatTypeBasicGroup")
    panel.message = replace(panel.message, sender_id=10, reply_to_message_id=19)
    panel._service.is_regular_user = lambda user_id: True
    for chord, name in (((0, wx.WXK_LEFT), "quote"), ((1, wx.WXK_UP), "previous_media"),
                        ((2, wx.WXK_DOWN), "next_sender"), ((1, wx.WXK_RIGHT), "next_forward")):
        assert panel._find_action_for_key("messages", chord, in_message_list=True) == name
        assert panel._find_action_for_key("messages", chord, in_composer=True) is None
        action = next(action for action in panel._actions("messages") if action.name == name)
        assert panel._action_label_with_shortcut(action) in panel.telegram_help_lines("messages")
    assert panel._find_action_for_key("messages", (5, ord("R")), in_message_list=True) == "reply_private"
    panel._quote_path.append((21, 20))
    assert panel._find_action_for_key("messages", (0, wx.WXK_RIGHT), in_message_list=True) == "reply_return"


def test_private_sender_navigation_follows_my_messages_or_the_other_person():
    panel = Panel()
    theirs = replace(panel.message, message_id=1, sender_id=None)
    mine = replace(theirs, message_id=2, is_outgoing=True)
    next_theirs = replace(theirs, message_id=3)
    next_mine = replace(mine, message_id=4)
    rows = [Row(message.message_id, message.text, message) for message in (theirs, mine, next_theirs, next_mine)]
    panel.message = theirs
    assert panel._current_chat.kind == "chatTypePrivate"
    for direction, key in (("previous", wx.WXK_UP), ("next", wx.WXK_DOWN)):
        name = f"{direction}_sender"
        assert panel._find_action_for_key("messages", (2, key), in_message_list=True) == name
        assert panel._find_action_for_key("messages", (2, key), in_composer=True) is None
        action = next(action for action in panel._actions("messages") if action.name == name)
        assert panel._action_label_with_shortcut(action) in panel.telegram_help_lines("messages")
    assert matching_neighbor(rows, theirs, "sender", 1, private=True) == 2
    assert matching_neighbor(rows, mine, "sender", 1, private=True) == 3
    assert matching_neighbor(rows, next_mine, "sender", -1, private=True) == 1
    assert matching_neighbor(rows, next_theirs, "sender", -1, private=True) == 0

    panel._message_rows = rows
    panel._selection_is = lambda view, key, message_id: message_id == panel.message.message_id
    panel.messages_list = SimpleNamespace(HasFocus=lambda: True)
    panel._focus_message_row = Mock()
    panel._run_action("messages", "next_sender")
    panel._focus_message_row.assert_called_once_with(2)


def test_numbered_navigation_stays_in_keyboard_help_and_out_of_context_actions():
    panel = Panel()
    ids = {"main.ID_ALT_1", "main.ID_ALT_4", "main.ID_ALT_6", "main.ID_STARRED"}
    for view in ("chats", "messages"):
        actions = panel._actions(view)
        navigation = [action for action in actions if ids.intersection(action.keys)]
        assert set(key for action in navigation for key in action.keys) == ids
        assert all(action.enabled and not action.context for action in navigation)
        assert all(panel._action_label_with_shortcut(action) in panel.telegram_help_lines(view) for action in navigation)
    panel._focus_archive = Mock()
    assert panel.run_navigation_shortcut("main.ID_ALT_4")
    panel._focus_archive.assert_called_once_with()
    assert any(action.name == "chat_archive" and action.context for action in panel._actions("chats"))


def test_punctuation_and_native_speed_table_match_stock_winzapp(monkeypatch):
    from telegram import panel_commands

    panel = Panel()
    panel.messages_pane = Mock()
    table = Mock(return_value="accelerator-table")
    monkeypatch.setattr(panel_commands, "make_shortcut_table", table)
    ids = iter([17, 13, 14, 15, 16])
    monkeypatch.setattr(wx, "NewIdRef", lambda: next(ids))
    panel._bind_message_accelerators()
    table.assert_called_once_with(panel, "messages", [(2, ord("."), 17), (5, ord("S"), 13), (6, ord("A"), 14),
                                                      (1, ord(","), 15), (1, ord("."), 16)], panel.messages_pane)
    for raw, char in ((0xBC, ","), (0xBE, ".")):
        event = SimpleNamespace(AltDown=lambda: True, GetKeyCode=lambda: raw)
        assert panel_commands.telegram_chord(event) == (1, ord(char))


@pytest.mark.parametrize("can_attach", [True, False])
def test_ctrl_shift_a_stays_with_the_chat_where_one_cannot_attach(monkeypatch, can_attach):
    from telegram import panel_commands

    panel = Panel()
    panel.messages_pane = Mock()
    panel._on_attach = Mock()
    monkeypatch.setattr(panel_commands, "make_shortcut_table", Mock())
    panel._bind_message_accelerators()
    handlers = {kwargs["id"]: handler for (_, handler), kwargs in panel.messages_pane.Bind.call_args_list}
    panel._current_chat = replace(panel._current_chat, can_send_documents=can_attach)
    # The pane's own table takes the key, so the window's Switch account (also Ctrl+Shift+A) never sees it.
    handlers[int(panel.ID_CTRL_SHIFT_A)](None)
    assert panel._on_attach.called == can_attach


def test_translate_message_is_offered_on_any_voice_message_in_menu_and_help():
    """It transcribes on this computer first: no capability from Telegram is needed."""
    panel = Panel()
    panel._on_telegram_translate = Mock()
    panel.message = replace(panel.message, kind="messageVoiceNote", text="", file_id=7)
    actions = panel._actions("messages")
    action = next(item for item in actions if item.name == "translate")
    assert action.enabled and action.context
    assert panel._action_label_with_shortcut(action) in panel.telegram_help_lines("messages")
    panel._run_action("messages", action.name)
    panel._on_telegram_translate.assert_called_once_with()
    # Telegram's own "Transcribe and translate" and "Translate with configured provider" are gone.
    assert not {"transcribe_translate", "translate_with_provider"} & {item.name for item in actions}
