from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import wx

from telegram.bot_buttons import bot_draft_prompts, inline_buttons, message_bot_buttons
from telegram.bot_chat import bot_advertisements, bot_commands
from telegram.forum_topics import forum_list_fields, forum_next_cursor, forum_topic_preview
from telegram.models import ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_bot_buttons import TelegramBotButtonsMixin, available_bot_buttons
from telegram.panel_chat_filters import filter_chat_type
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_contacts import add_contact_request
from telegram.panel_content import TelegramContentMixin, message_content_choices, openable_url
from telegram.panel_group_members import member_choices
from telegram.panel_media_browser import media_search_fields, media_sender
from telegram.profiles import Profile, user_profile
from telegram.requests import chat_request, get_history, send_document, send_text, send_voice_note


KEY = ChatKey("telegram", "test", -100005)


def preview(key=KEY, **fields):
    return ChatPreview(key, "Example", "", 0, 0, True, "chatTypeSupergroup", **fields)


def test_individual_includes_people_and_saved_messages_but_excludes_bots_and_groups():
    person = replace(preview(ChatKey("telegram", "test", 8)), kind="chatTypePrivate")
    saved = replace(person, key=ChatKey("telegram", "test", 9), is_self=True)
    bot = replace(person, key=ChatKey("telegram", "test", 10), is_bot=True, is_forum=True)
    group = preview()
    chats = [person, bot, group, saved]
    assert filter_chat_type(chats, "individual", lambda key: None) == ([person, saved], None)
    assert filter_chat_type(chats, "bots", lambda key: None) == ([bot], None)


def test_link_targets_exclude_non_web_schemes_and_protocol_relative_addresses():
    assert openable_url("https://example.test/a?b=c") == "https://example.test/a?b=c"
    assert openable_url("t.me/example") == "https://t.me/example"
    for data in ("file:///C:/x", "javascript:alert(1)", "data:text/html,hi", "//host.test", "https://a@b.test/",
                 "https://example.test:999999/", "https://host.test\\wrong", "https://host.test/a\ny"):
        assert openable_url(data) == ""


def test_open_message_choices_leave_format_handling_to_windows_and_honor_protection():
    message = MessagePreview(KEY, 10, "Example", 0, False, "messageDocument", True,
                             file_id=2, media_name="file.pdf", links=("https://example.test/",))
    assert message_content_choices(preview(), message) == (("https://example.test/",), True)
    assert message_content_choices(preview(), replace(message, media_name="extension.nvda-addon"))[1] is True
    assert message_content_choices(preview(), replace(message, media_name="no-extension"))[1] is True
    assert message_content_choices(preview(protected=True), message) == (("https://example.test/",), False)


def test_native_photo_activation_uses_the_shared_viewer_and_respects_protection(tmp_path, monkeypatch):
    from ui import media_viewer

    path = tmp_path / "photo.jpg"
    path.write_bytes(b"fixture")
    future = Future()
    future.set_result({"local": {"path": str(path), "is_downloading_completed": True}})
    photo = MessagePreview(KEY, 10, "Caption", 0, False, "messagePhoto", True, file_id=2)
    control = Mock(IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: True, HasFocus=lambda: False)

    class Panel(TelegramContentMixin):
        i18n = SimpleNamespace(t=str)
        main_window = object()
        messages_list = control
        _current_chat = preview()
        _service = SimpleNamespace(download_file=Mock(return_value=future))
        _properties_for = staticmethod(lambda message: {})
        _message_at = staticmethod(lambda index: photo)
        _can_play_message = staticmethod(lambda message: False)
        _voice_pending = staticmethod(lambda: False)
        _selection_is = Mock(return_value=True)
        _stop_playback = Mock()

    panel = Panel()
    dialog = Mock()
    dialog.__enter__ = Mock(return_value=dialog)
    dialog.__exit__ = Mock()
    viewer = Mock(return_value=dialog)
    monkeypatch.setattr(wx, "GetApp", lambda: None)
    monkeypatch.setattr(media_viewer, "MediaViewerDialog", viewer)
    TelegramCommandsMixin._on_activate_message(panel, Mock(GetIndex=lambda: 0))
    panel._service.download_file.assert_called_once_with(2, wait=True)
    item, = viewer.call_args.args[2]
    assert (item["kind"], item["caption"], item["loader"]()) == ("image", "Caption", str(path.resolve()))
    dialog.ShowModal.assert_called_once_with()
    control.SetFocus.assert_called_once_with()
    panel._current_chat = preview(protected=True)
    TelegramCommandsMixin._on_activate_message(panel, Mock(GetIndex=lambda: 0))
    viewer.assert_called_once()


def test_open_invitation_uses_win_zapp_group_preview(monkeypatch):
    from telegram import panel_content

    panel = SimpleNamespace(_preview_group_invite=Mock(), _set_status=Mock())
    open_file = Mock()
    monkeypatch.setattr(panel_content.os, "startfile", open_file)
    TelegramContentMixin._open_telegram_link(panel, "https://t.me/+join_this")
    panel._preview_group_invite.assert_called_once_with("https://t.me/+join_this")
    open_file.assert_not_called()


def test_attachment_download_uses_windows_association_after_resolving_a_local_file(tmp_path, monkeypatch):
    from telegram import panel_content

    attachment = tmp_path / "remote.nvda-addon"
    attachment.write_text("example", encoding="utf-8")
    unexpected = tmp_path / "directory"
    unexpected.mkdir()
    message = MessagePreview(KEY, 10, "", 0, False, "messageDocument", True, file_id=2,
                             media_name="attachment.nvda-addon")
    chat = preview()
    open_file = Mock()
    monkeypatch.setattr(panel_content.os, "startfile", open_file)
    pending = {}
    service = SimpleNamespace(chat=Mock(return_value=chat), download_file=Mock())
    panel = SimpleNamespace(_service=service, _set_status=Mock(), _properties_for=lambda m: {},
                            _after_operation=lambda future, success, **kwargs: pending.update(success=success))
    TelegramContentMixin._open_telegram_attachment(panel, message, valid=lambda: True)
    service.download_file.assert_called_once_with(2, wait=True)
    pending["success"]({"local": {"is_downloading_completed": True, "path": str(unexpected)}})
    panel._set_status.assert_called_once_with("telegram_attachment_open_failed")
    open_file.assert_not_called()
    pending["success"]({"local": {"is_downloading_completed": True, "path": str(attachment)}})
    open_file.assert_called_once_with(str(attachment.resolve()))
    open_file.reset_mock()
    open_file.side_effect = [OSError(1155, "No association"), None]
    pending["success"]({"local": {"is_downloading_completed": True, "path": str(attachment)}})
    assert [call.args for call in open_file.call_args_list] == [(str(attachment.resolve()),),
                                                               (str(attachment.resolve()), "openas")]


def test_member_labels_hide_ids_and_mark_roles():
    t = lambda key: {"telegram_group_owner": "Owner", "group_admin": "Admin"}.get(key, key)
    raw = [{"member_id": {"@type": "messageSenderUser", "user_id": number}, "status": {"@type": kind}}
           for number, kind in ((1, "chatMemberStatusCreator"), (2, "chatMemberStatusAdministrator"),
                                (3, "chatMemberStatusMember"))]
    profiles = {1: Profile("Anna", 1, username="anna"), 2: Profile("Ola", 2)}
    result = member_choices(raw, lambda sender: profiles.get(sender.get("user_id")), t)
    assert [row.label for row in result] == ["Anna, @anna, Owner", "Ola, Admin"]


def test_inline_bot_buttons_only_send_a_callback_after_selection(monkeypatch):
    from telegram import panel_bot_buttons

    rows = [[{"text": "Run", "type": {"@type": "inlineKeyboardButtonTypeCallback", "data": "AQI="}},
             {"text": "Link", "type": {"@type": "inlineKeyboardButtonTypeUrl", "url": "https://example.test/"}},
             {"text": "Copy", "type": {"@type": "inlineKeyboardButtonTypeCopyText", "text": "example"}},
             {"text": "Web app", "type": {"@type": "inlineKeyboardButtonTypeWebApp", "url": "https://example.test/"}}]]
    buttons = inline_buttons({"@type": "replyMarkupInlineKeyboard", "rows": rows})
    message = MessagePreview(KEY, 10, "", 0, False, "messageText", True, bot_buttons=buttons)
    assert [choice.label for choice in available_bot_buttons(message, can_copy=False)] == ["Run", "Link", "Web app"]
    service = SimpleNamespace(message_action=Mock())
    panel = SimpleNamespace(_service=service, _selected_message=lambda: message, _properties_for=lambda m: {},
                            _current_chat=preview(), i18n=SimpleNamespace(t=str), _after_operation=Mock(),
                            _on_bot_button_answer=Mock())
    monkeypatch.setattr(panel_bot_buttons, "choose", lambda *args, **kwargs: [])
    TelegramBotButtonsMixin._on_bot_buttons(panel)
    service.message_action.assert_not_called()
    monkeypatch.setattr(panel_bot_buttons, "choose", lambda *args, **kwargs: [buttons[0]])
    TelegramBotButtonsMixin._on_bot_buttons(panel)
    service.message_action.assert_called_once_with(KEY, 10, "getCallbackQueryAnswer",
                                                   payload={"@type": "callbackQueryPayloadData", "data": "AQI="})


def test_bot_message_actions_read_native_commands_and_text_buttons_as_drafts(monkeypatch):
    from telegram import panel_bot_buttons

    formatted = {"text": "🙂 use /discord", "entities": [
        {"@type": "textEntity", "offset": 7, "length": 8, "type": {"@type": "textEntityTypeBotCommand"}},
    ]}
    markup = {"@type": "replyMarkupShowKeyboard", "rows": [[
        {"text": "Copilot", "type": {"@type": "keyboardButtonTypeText"}},
        {"text": "Phone", "type": {"@type": "keyboardButtonTypeRequestPhoneNumber"}},
    ]]}
    buttons = message_bot_buttons(markup, formatted)
    assert [(button.label, button.action) for button in buttons] == [("Copilot", "draft"), ("/discord", "draft")]
    assert [button.value for button in bot_draft_prompts("Aby połączyć, napisz Discord.")] == ["Discord"]
    assert not bot_draft_prompts("Napisz do administratora w sprawie rejestracji.")
    message = MessagePreview(KEY, 10, "", 0, False, "messageText", True, bot_buttons=buttons)
    panel = SimpleNamespace(_current_chat=preview(), _selected_message=lambda: message,
                            _service=Mock(), _properties_for=lambda item: {}, _paste_open_chat_text=Mock(),
                            i18n=SimpleNamespace(t=str))
    chooser = Mock(return_value=[buttons[1]])
    monkeypatch.setattr(panel_bot_buttons, "choose", chooser)
    TelegramBotButtonsMixin._on_bot_buttons(panel)
    panel._paste_open_chat_text.assert_called_once_with(KEY, "/discord")
    panel._service.message_action.assert_not_called()
    assert chooser.call_args.kwargs["results_first"] is True


def test_private_bot_commands_and_advertisements_have_intentional_labels():
    buttons = bot_commands({"bot_info": {"commands": [
        {"command": "help", "description": "Get help"}, {"command": "http://unsafe"}]}})
    ads = bot_advertisements({"messages": [
        {"message_id": 12, "title": "Example", "content": {"text": {"text": "Details"}},
         "sponsor": {"url": "https://example.test/", "info": "Who paid", "photo": {"sizes": [{"photo": {"id": 2}}]}},
         "additional_info": "Why it appears", "is_recommended": True}, {"message_id": 13}]})
    assert buttons == (("/help", "/help, Get help"),)
    ad, = ads
    assert (ad.title, ad.text, ad.information, ad.photo_id, ad.recommended) == (
        "Example", "Details", ("Who paid", "Why it appears"), 2, True)
    bot = replace(preview(), is_bot=True)
    assert filter_chat_type([preview(), bot], "bots", lambda key: None)[0] == [bot]


def test_contacts_use_telegram_user_id_without_a_phone_or_privacy_change():
    profile = Profile("Anna Nowak", 21, "Anna", "Nowak")
    base = add_contact_request(profile, "Anna Nowak")
    assert base == {"@type": "addContact", "user_id": 21, "share_phone_number": False,
                    "contact": {"@type": "importedContact", "phone_number": "", "first_name": "Anna", "last_name": "Nowak"}}
    assert add_contact_request(profile, "Anna z grupy")["contact"]["first_name"] == "Anna z grupy"


def test_online_and_contact_filters_distinguish_public_presence_from_hidden_presence():
    def private(user):
        return ChatPreview(ChatKey("telegram", "test", user), str(user), "", 0, 0, True, "chatTypePrivate")

    chats = [private(1), private(2), private(3), preview()]
    profiles = {
        1: user_profile({"id": 1, "is_contact": True, "status": {"@type": "userStatusOnline", "expires": 111}}),
        2: user_profile({"id": 2, "is_contact": True, "status": {"@type": "userStatusRecently"}}),
        3: user_profile({"id": 3, "status": {"@type": "userStatusOnline", "expires": 200}}),
    }
    identity = lambda key: profiles.get(key.chat_id)
    assert filter_chat_type(chats, "contacts", identity) == (chats[:2], None)
    assert filter_chat_type(chats, "online", identity, self_id=3, now=100) == ([chats[0]], 111)
    assert filter_chat_type(chats, "online", identity, self_id=3, now=112) == ([], None)


def test_media_search_can_target_one_sender_and_one_topic():
    key = replace(KEY, topic_id=21)
    message = MessagePreview(key, 44, "Example", 0, False, "messageText", True, sender_id=55)
    fields = media_search_fields("searchMessagesFilterUrl", media_sender(message), 23)
    wire = chat_request(key, "searchChatMessages", **fields)
    assert wire["sender_id"] == {"@type": "messageSenderUser", "user_id": 55}
    assert wire["topic_id"] == {"@type": "messageTopicForum", "forum_topic_id": 21}
    assert wire["filter"] == {"@type": "searchMessagesFilterUrl"}
    assert wire["from_message_id"] == 23


def test_forum_history_and_all_outgoing_message_types_use_the_selected_topic(tmp_path):
    key = replace(KEY, topic_id=17)
    source = tmp_path / "voice.ogg"
    source.write_bytes(b"data")
    topic = {"@type": "messageTopicForum", "forum_topic_id": 17}
    history = get_history(key, before_message_id=50)
    assert history["@type"] == "getForumTopicHistory" and history["forum_topic_id"] == 17
    assert "only_local" not in history
    for payload in (send_text(key, "Example"), send_document(key, str(source)), send_voice_note(key, str(source), 2)):
        assert payload["topic_id"] == topic
    msg = message_from_td({"chat_id": KEY.chat_id, "id": 1, "topic_id": topic}, KEY.account_id)
    assert msg.key == key
    assert forum_list_fields(forum_next_cursor({"next_offset_forum_topic_id": 17}))["offset_forum_topic_id"] == 17


def test_closed_topics_are_readable_but_have_no_send_controls_and_hidden_topics_stay_out():
    parent = preview(is_forum=True, can_send_voice=True)
    info = {"chat_id": KEY.chat_id, "forum_topic_id": 17, "name": "Session 1", "is_closed": True}
    topic = forum_topic_preview(parent, {"info": info})
    assert topic.key.topic_id == 17 and topic.topic_name == "Session 1"
    assert not topic.can_send and not topic.can_send_voice
    assert forum_topic_preview(parent, {"info": {**info, "is_hidden": True}}) is None
