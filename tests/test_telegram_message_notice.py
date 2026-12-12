"""A new Telegram message is announced as a WhatsApp one is
(main_window/message_events.py): in the open chat, in another chat and in the
background, under the same settings. No windows."""

import time
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.notification_burst import NotificationBurstLimiter, notification_allowed
from telegram import message_notice
from telegram.message_notice import MessageNotices
from telegram.models import ChatKey, ChatPreview
from telegram.service import CATCH_UP_SECONDS, TelegramEvent
from telegram.toasts import ToastTarget
from tests.test_telegram_service import make_service
from ui.telegram_panel import TelegramPanel

EN = {
    "notif_hidden_message": "New message",
    "fg_new_msg": "New message from {name}", "notif_in_group": "{participant} in {group}",
    "notif_in_group_group_first": "{group}, {participant}", "notif_replied_to_you": "Replied to you",
    "notif_mentioned_you": "Mentioned you", "telegram_topic_label": "Topic {name}", "photo": "photo",
    "document": "document", "telegram_not_sent": "Not sent: {message}. Chat: {chat}.",
    "notif_voice_message": "Voice message", "notif_audio": "Audio", "video": "video", "video_message": "video message",
    "photo_no_caption": "photo (no caption)", "notif_poll": "Poll: {name}", "decimal_separator": ".",
    "unnamed_participant": "Unnamed", "telegram_unnamed_chat": "Unnamed chat", "telegram_message_pinned": "pinned",
}
ANNA, GROUP, CHANNEL, FORUM, SAVED = 7, -20, -1003, -1004, 1
NAMES = {ANNA: "Anna", 1: "Marek"}
SCOPES = ("current", "foreground", "background")


def preview(chat_id, title, kind="chatTypeSupergroup", **fields):
    return ChatPreview(ChatKey("telegram", "account", chat_id), title, "", 0, 0, True, kind, **fields)


CHATS = {chat.key.chat_id: chat for chat in (
    preview(ANNA, "Anna", "chatTypePrivate"), preview(GROUP, "Family", "chatTypeBasicGroup"),
    preview(CHANNEL, "News", is_channel=True), preview(FORUM, "Club", is_forum=True),
    preview(SAVED, "Saved Messages", "chatTypePrivate", is_self=True))}


class Service:
    own_user_id = 1

    def __init__(self):
        self.chats = dict(CHATS)
        self.topics = {(FORUM, 4): "Books"}
        self.muted_topics = set()
        self.is_new = True

    def chat(self, key):
        chat = self.chats.get(key.chat_id)
        if key.topic_id is None or chat is None:
            return chat
        name = self.topics.get((key.chat_id, key.topic_id))
        return replace(chat, key=key, topic_name=name) if name else None

    def topic_is_loaded(self, key):
        return (key.chat_id, key.topic_id) in self.topics

    def chat_is_muted(self, chat):
        return chat.is_muted or (chat.key.chat_id, chat.key.topic_id) in self.muted_topics

    def message_is_new(self, date):
        return self.is_new

    def user_identity(self, user_id):
        return SimpleNamespace(username="marek", display_name=NAMES.get(user_id, ""))

    def sender_name(self, message):
        return NAMES.get(message.sender_id, "")


def make_panel(open_chat=None, *, active=True, pane=True, pane_shown="messages", open_list="chats",
               general=None, speech=None, **window):
    toasts = Mock()
    window = SimpleNamespace(
        telegram_toasts=toasts, error_sound=Mock(),
        settings={"general": general or {}, "speech_content": speech or {}}, output=Mock(), account_name="WinZapp",
        _window_hidden=False, IsShown=lambda: True, IsIconized=lambda: False, IsActive=lambda: active,
        **{f"telegram_message_{scope}_sound": Mock() for scope in SCOPES}, **window)
    service = Service()
    i18n = SimpleNamespace(t=lambda key: EN.get(key, key))
    window.i18n = i18n
    panel = SimpleNamespace(
        main_window=window, i18n=i18n, account_id="account", _service=service, _connection_generation=1,
        IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: pane, _open_list=open_list,
        _current_chat=service.chat(open_chat) if isinstance(open_chat, ChatKey) else CHATS.get(open_chat),
        messages_pane=SimpleNamespace(IsShownOnScreen=lambda: pane and pane_shown == "messages",
                                      IsShown=lambda: pane_shown == "messages"),
        chats_pane=SimpleNamespace(IsShown=lambda: pane_shown == "chats"),
        _load_one_topic=lambda _key, _valid, _received, fallback: fallback())
    panel.notices = MessageNotices(panel)
    return panel


def message(chat_id=ANNA, message_id=10, *, sender=ANNA, kind="messageText", topic=None, **fields):
    raw = {"@type": "message", "id": message_id, "chat_id": chat_id, "date": 1000, "is_outgoing": False,
           "sender_id": ({"@type": "messageSenderUser", "user_id": sender} if sender > 0
                         else {"@type": "messageSenderChat", "chat_id": sender}),
           "content": {"@type": kind, **({"text": {"text": "Hello"}} if kind == "messageText" else {})}, **fields}
    if topic is not None:
        raw["topic_id"] = {"@type": "messageTopicForum", "forum_topic_id": topic}
    return raw


def notify(panel, raw, *, silent=False, show_preview=True):
    panel.notices.notified({"message": raw, "silent": silent, "show_preview": show_preview, "notification_id": 3})


def arrive(panel, raw):
    panel.notices.arrived(raw)


def played(panel):
    return [scope for scope in SCOPES if getattr(panel.main_window, f"telegram_message_{scope}_sound").play.called]


def toasts(panel):
    return [call.args for call in panel.main_window.telegram_toasts.send.call_args_list]


def spoken(panel):
    return [call.args[0] for call in panel.main_window.output.call_args_list]


@pytest.fixture(autouse=True)
def now(monkeypatch):
    """CallAfter runs at once; Windows Do Not Disturb is off."""
    monkeypatch.setattr("core.notification_manager.wx.CallAfter", lambda call, *args: call(*args))
    monkeypatch.setattr(message_notice, "is_quiet_hours_active", lambda: False)
    monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda: False)


def content(kind, **fields):
    raw = message(kind=kind)
    raw["content"].update(fields)
    return raw


@pytest.mark.parametrize("raw, words", [
    (content("messageStory"), "telegram_story"),
    (content("messageDice", emoji="🎲", value=5), "telegram_dice, 🎲 5"),
    (content("messageGift", text={"text": "For you"}), "telegram_gift, For you"),
    (content("messageExpiredPhoto"), "photo, telegram_expired_media"),
    (content("messageChecklist", list={"title": {"text": "Shopping"}, "tasks": [
        {"text": {"text": "Milk"}, "completed_by": {"@type": "messageSenderUser", "user_id": 7}}]}),
     "telegram_checklist, Shopping\n✅ Milk"),
])
def test_the_less_common_messages_are_announced_by_name(raw, words):
    for open_chat, options, start in ((ANNA, {}, "Anna: "), (None, {}, "New message from Anna: ")):
        panel = make_panel(open_chat, **options)
        (arrive if open_chat else notify)(panel, raw)
        assert spoken(panel) == [start + words]


@pytest.mark.parametrize("kind", sorted(message_notice.MESSAGE_KINDS - {"messageUnsupported", "messageText", "messageAnimatedEmoji"}))
def test_no_kind_of_message_is_announced_as_unsupported(kind):
    panel = make_panel(ANNA)
    arrive(panel, message(kind=kind))
    said, = spoken(panel)
    assert said != "Anna: " and "telegram_other_message" not in said


@pytest.mark.parametrize("background", [False, True])
def test_an_article_is_announced_by_its_beginning(background):
    panel = make_panel(active=not background)
    raw = content("messageRichMessage", message={"is_full": True, "blocks": [
        {"@type": "pageBlockParagraph", "text": {"@type": "richTextPlain", "text": "word " * 500}}]})
    notify(panel, raw)
    said = toasts(panel)[0][1] if background else spoken(panel)[0]
    assert "word word" in said and said.endswith(" word…") and len(said) < 350


@pytest.mark.parametrize("open_chat, options, sounds, words", [
    (ANNA, {}, ["current"], ["Anna: Hello"]),
    (GROUP, {}, ["foreground"], ["New message from Anna: Hello"]),
    (None, {}, ["foreground"], ["New message from Anna: Hello"]),
    (ANNA, {"pane": False}, ["foreground"], ["New message from Anna: Hello"]),  # Open behind another view.
    (ANNA, {"speech": {"speak_active_conv_messages": False}}, ["current"], []),
    (GROUP, {"speech": {"speak_other_conv_messages": False}}, ["foreground"], []),
    (ANNA, {"general": {"notifications_enabled": False}}, ["current"], ["Anna: Hello"]),  # Only the background.
])
def test_a_message_is_announced_as_whatsapp_announces_one(open_chat, options, sounds, words):
    panel = make_panel(open_chat, **options)
    raw = message()
    arrive(panel, raw)
    notify(panel, raw)
    notify(panel, raw)  # Telegram notifying again says nothing twice.
    assert (played(panel), spoken(panel)) == (sounds, words)


@pytest.mark.parametrize("general, shown", [
    ({}, ("Anna", "Hello")), ({"notification_content": "name"}, ("Anna", "New message")),
    ({"notification_content": "sound"}, None), ({"notifications_enabled": False}, None),
])
def test_in_the_background_a_message_is_a_windows_toast_that_plays_its_own_sound(general, shown):
    panel = make_panel(ANNA, active=False, general=general)
    raw = message()
    arrive(panel, raw)
    notify(panel, raw)
    notify(panel, raw)
    target = ToastTarget(CHATS[ANNA].key, 3)
    assert toasts(panel) == ([(*shown, target)] if shown else [])
    assert [call.args for call in panel.main_window.telegram_toasts.send_sound_only.call_args_list] == (
        [(target,)] if general.get("notification_content") == "sound" else [])
    assert not played(panel) and not spoken(panel)


@pytest.mark.parametrize("options, sounds, words", [
    ({}, ["background"], ["New message from Anna: Hello"]),
    ({"speech": {"speak_other_conv_messages": False}}, ["background"], []),
    ({"general": {"notification_content": "name"}}, ["background"], ["New message from Anna"]),
    ({"general": {"notification_content": "sound"}}, ["background"], []),
    ({"general": {"notifications_enabled": False}}, [], []),
])
def test_without_the_tray_icon_the_background_is_spoken(options, sounds, words):
    general = {"show_tray_icon": False, **options.pop("general", {})}
    panel = make_panel(ANNA, active=False, general=general, **options)
    notify(panel, message())
    assert (played(panel), spoken(panel), toasts(panel)) == (sounds, words, [])


@pytest.mark.parametrize("window", [{"_window_hidden": True}, {"IsIconized": lambda: True}])
def test_in_the_tray_or_minimised_is_the_background(window):
    panel = make_panel(ANNA)
    vars(panel.main_window).update(window)
    notify(panel, message())
    assert len(toasts(panel)) == 1


def test_a_group_toast_leads_with_the_name_chosen_in_settings():
    panel = make_panel(active=False, general={"group_toast_order": "group"})
    notify(panel, message(GROUP))
    assert toasts(panel)[0][:2] == ("Family, Anna", "Hello")


@pytest.mark.parametrize("raw, topic", [(message(FORUM, topic=5), 5), (message(FORUM), 1), (message(), None)])
def test_a_toast_opens_the_message_s_own_topic(raw, topic):
    panel = make_panel(active=False)
    notify(panel, raw)
    assert toasts(panel)[0][2].key == ChatKey("telegram", "account", raw["chat_id"], topic)


def test_quiet_hours_silence_only_the_background(monkeypatch):
    monkeypatch.setattr(message_notice, "is_quiet_hours_active", lambda: True)
    monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda: True)
    background, front = make_panel(active=False, general={"show_tray_icon": False}), make_panel()
    notify(background, message())
    notify(front, message())
    assert (played(background), spoken(background)) == ([], [])
    assert (played(front), spoken(front)) == (["foreground"], ["New message from Anna: Hello"])


@pytest.mark.parametrize("raw, words", [
    (message(GROUP), "New message from Anna in Family: Hello"),
    (message(GROUP, sender=99), "New message from Unnamed in Family: Hello"),
    (message(GROUP, sender=GROUP), "New message from Family: Hello"),  # An anonymous admin.
    (message(FORUM, topic=4), "New message from Anna in Club, Topic Books: Hello"),
    (message(FORUM, topic=5), "New message from Anna in Club: Hello"),  # A topic not loaded yet.
    (message(kind="messagePhoto", content={"@type": "messagePhoto", "caption": {"text": "Look"}}),
     "New message from Anna: photo: Look"),
    (message(GROUP, contains_unread_mention=True, reply_to={"@type": "messageReplyToMessage"}),
     "New message from Replied to you Anna in Family: Hello"),
    (message(GROUP, contains_unread_mention=True, reply_to={"@type": "messageReplyToMessage"},
             content={"@type": "messageText", "text": {"text": "Yes, @Marek"}}),
     "New message from Mentioned you Anna in Family: Yes, @Marek"),
    (message(GROUP, contains_unread_mention=True, content={"@type": "messageText", "text": {
        "text": "Yes, Marek", "entities": [{"type": {"@type": "textEntityTypeMentionName", "user_id": 1}}]}}),
     "New message from Mentioned you Anna in Family: Yes, Marek"),
])
def test_the_words_name_the_sender_and_the_chat(raw, words):
    panel = make_panel()
    notify(panel, raw)
    assert spoken(panel) == [words]


@pytest.mark.parametrize("content, words", [
    ({"@type": "messageVoiceNote", "voice_note": {"duration": 65}}, "Voice message (1:05)"),
    ({"@type": "messageAudio", "audio": {"duration": 200, "file_name": "a.mp3"}, "caption": {"text": "Listen"}},
     "Audio (3:20), Listen"),
    ({"@type": "messageVideo", "video": {"duration": 9}}, "video (0:09)"),
    ({"@type": "messageVideoNote", "video_note": {"duration": 12}}, "video message (0:12)"),
    ({"@type": "messagePhoto", "photo": {}}, "photo (no caption)"),
    ({"@type": "messageDocument", "document": {"file_name": "plan.pdf", "document": {"size": 1536}},
      "caption": {"text": "For tomorrow"}}, "document: plan.pdf, 1.5 KB, For tomorrow"),
    ({"@type": "messageDocument", "document": {"document": {"size": 0, "expected_size": 20}}}, "document: document, 20 B"),
    ({"@type": "messagePoll", "poll": {"question": {"text": "Who's in?"}}}, "Poll: Who's in?"),
])
def test_files_and_polls_are_worded_as_in_whatsapp_s_notifications(content, words):
    raw = message(kind=content["@type"], content=content)
    front, back, opened = make_panel(), make_panel(active=False), make_panel(ANNA)
    notify(front, raw)
    notify(back, raw)
    arrive(opened, raw)
    assert (spoken(front), toasts(back)[0][1], spoken(opened)) == (
        [f"New message from Anna: {words}"], words, [f"Anna: {words}"])


@pytest.mark.parametrize("listed", [None, False, True])
@pytest.mark.parametrize("general", [{}, {"show_tray_icon": False}])
@pytest.mark.parametrize("active, sounds", [(True, ["foreground"]), (False, ["background"])])
def test_a_post_of_a_channel_that_is_not_open_only_plays_its_sound(listed, general, active, sounds):
    """Whether or not Settings lists channels, as WhatsApp announces none."""
    panel = make_panel(active=active, general=general)
    if listed is not None:
        panel.main_window.settings["user_interface"] = {"show_channels_in_chat_list": listed}
    notify(panel, message(CHANNEL, sender=CHANNEL))
    if sounds == ["background"] and not general:  # The toasts' own queue plays it.
        panel.main_window.telegram_toasts.send_sound_only.assert_called_once_with(ToastTarget(CHATS[CHANNEL].key, 3))
    else:
        assert played(panel) == sounds
    assert not spoken(panel) and not toasts(panel)


def test_another_account_of_several_is_named():
    panel = make_panel(_is_multi_account=lambda: True)
    panel.main_window.account_name = "Work"
    notify(panel, message())
    assert spoken(panel) == ["New message from [Work] Anna: Hello"]


def test_a_channel_post_in_its_open_channel_is_read_without_a_sender():
    panel = make_panel(CHANNEL)
    arrive(panel, message(CHANNEL, sender=CHANNEL))
    assert spoken(panel) == ["Hello"]


@pytest.mark.parametrize("open_topic, raw, sounds", [
    (4, message(FORUM, topic=4), ["current"]),
    (4, message(FORUM, topic=5), ["foreground"]),  # Another topic of the same forum.
    (4, message(FORUM), ["foreground"]),  # General carries no topic of its own.
])
def test_in_a_forum_only_the_open_topic_is_the_current_chat(open_topic, raw, sounds):
    panel = make_panel(ChatKey("telegram", "account", FORUM, open_topic))
    arrive(panel, raw)
    notify(panel, raw)
    assert played(panel) == sounds


def test_a_message_sent_without_sound_is_only_announced_in_the_open_chat():
    panel = make_panel(ANNA)
    for raw in (message(), message(GROUP, 11)):
        arrive(panel, raw)
        notify(panel, raw, silent=True)
    assert spoken(panel) == ["Anna: Hello"]


@pytest.mark.parametrize("change", [
    lambda panel: None,
    lambda panel: setattr(panel, "_current_chat", CHATS[GROUP]),
    lambda panel: setattr(panel, "_current_chat", None),
    lambda panel: setattr(panel.main_window, "IsActive", lambda: False),
])
@pytest.mark.parametrize("notified", [True, False])
def test_a_message_in_the_open_chat_is_announced_once_whatever_happens_next(change, notified):
    panel = make_panel(ANNA)
    arrive(panel, message())
    change(panel)
    if notified:  # Not when it was read at once.
        notify(panel, message())
    assert (played(panel), spoken(panel), toasts(panel)) == (["current"], ["Anna: Hello"], [])


@pytest.mark.parametrize("raw", [
    message(is_outgoing=True, sender=1),  # Sent from the phone.
    message(GROUP, kind="messageChatJoinByLink"), message(kind="messageContactRegistered"),
    message(kind="messageCall"), message(GROUP, kind="messageVideoChatStarted"), message(GROUP, kind="messageGroupCall"),
    message(404),  # A chat WinZapp does not list.
])
def test_nothing_is_said_of_one_s_own_messages_events_and_calls(raw):
    for options in ({"open_chat": raw["chat_id"]}, {}, {"active": False}):
        panel = make_panel(**options)
        arrive(panel, raw)
        notify(panel, raw)
        assert not played(panel) and not spoken(panel) and not toasts(panel)


@pytest.mark.parametrize("active", [True, False])
def test_nothing_is_said_of_a_blocked_person_s_chat_only_of_them_in_groups(active):
    panel = make_panel(active=active)
    panel._service.chats[ANNA] = replace(CHATS[ANNA], is_blocked=True)
    notify(panel, message())
    arrive(panel, message(message_id=11))
    assert played(panel) == [] and toasts(panel) == [] and spoken(panel) == []
    notify(panel, message(GROUP))
    assert played(panel) or toasts(panel)


def test_a_reminder_in_saved_messages_and_a_pinned_message_are_announced():
    panel = make_panel()
    notify(panel, message(SAVED, 10, sender=1, is_outgoing=True))
    notify(panel, message(GROUP, 11, kind="messagePinMessage"))
    assert spoken(panel) == ["New message from Saved Messages: Hello", "New message from Anna in Family: pinned"]


def test_a_message_telegram_is_catching_up_on_is_not_announced():
    panel = make_panel(ANNA)
    panel._service.is_new = False
    arrive(panel, message())
    notify(panel, message())
    assert not played(panel) and not spoken(panel)


def mute(panel, chat_id=ANNA, **fields):
    panel._service.chats[chat_id] = replace(CHATS[chat_id], **fields)


@pytest.mark.parametrize("general, fields, words", [
    ({}, {}, []),
    ({"keep_muted_chats_silent_when_open": False}, {}, ["Anna: Hello"]),
    ({}, {"contains_unread_mention": True}, ["Anna: Hello"]),
])
def test_an_open_muted_chat_follows_whatsapp_s_setting(general, fields, words):
    panel = make_panel(ANNA, general=general)
    mute(panel, is_muted=True)
    arrive(panel, message(**fields))
    assert spoken(panel) == words


@pytest.mark.parametrize("active", [True, False])
@pytest.mark.parametrize("raw, heard", [
    (message(FORUM, topic=4), False),
    (message(FORUM, topic=5), True),  # Another topic.
    (message(FORUM, topic=4, contains_unread_mention=True), True),
    (message(FORUM, topic=4, kind="messagePinMessage"), True),
])
def test_telegram_also_notifies_of_a_muted_topic_which_stays_silent(active, raw, heard):
    panel = make_panel(active=active)
    panel._service.muted_topics.add((FORUM, 4))
    notify(panel, raw)
    assert bool(spoken(panel) or toasts(panel)) == bool(played(panel) or toasts(panel)) == heard


@pytest.mark.parametrize("general, words", [
    ({}, []), ({"keep_muted_chats_silent_when_open": False}, ["Anna: Hello"])])
def test_an_open_muted_topic_follows_whatsapp_s_setting(general, words):
    panel = make_panel(ChatKey("telegram", "account", FORUM, 4), general=general)
    panel._service.muted_topics.add((FORUM, 4))
    notify(panel, message(FORUM, topic=4))  # May also come first.
    arrive(panel, message(FORUM, topic=4))
    assert spoken(panel) == words


@pytest.mark.parametrize("muted, loaded, heard", [(True, True, 0), (False, True, 1), (False, False, 1)])
def test_a_topic_not_loaded_yet_is_asked_for_before_it_is_announced(muted, loaded, heard):
    panel = make_panel(active=False)
    panel._load_one_topic = Mock()
    raw = message(FORUM, topic=5)
    notify(panel, raw)
    notify(panel, raw)
    assert not toasts(panel) and panel._load_one_topic.call_count == 2
    if loaded:
        panel._service.topics[FORUM, 5] = "Films"
    if muted:
        panel._service.muted_topics.add((FORUM, 5))
    for call in panel._load_one_topic.call_args_list:
        key, valid, received, failed = call.args
        assert key == ChatKey("telegram", "account", FORUM, 5) and valid is None
        received(object()) if loaded else failed()
    assert len(toasts(panel)) == heard


def test_the_service_knows_which_topics_are_loaded():
    service, _, _ = make_service()
    key = ChatKey("telegram", "account", FORUM, 4)
    assert not service.topic_is_loaded(key)
    service.remember_forum_topics(replace(key, topic_id=None), [{"info": {"chat_id": FORUM, "forum_topic_id": 4}}])
    assert service.topic_is_loaded(key)


def test_a_mention_telegram_notifies_of_breaks_through_a_mute():
    panel = make_panel(active=False)
    mute(panel, GROUP, is_muted=True)
    notify(panel, message(GROUP, contains_unread_mention=True))
    assert toasts(panel)[0][0] == "Mentioned you Anna in Family"


@pytest.mark.parametrize("options, words", [
    (dict(open_chat=GROUP), []),
    (dict(active=False), []),
    (dict(open_chat=ANNA), ["Anna: Hello"]),
    (dict(pane_shown="chats", open_list="archive"), ["New message from Anna: Hello"]),
])
def test_an_archived_chat_is_announced_only_where_it_is_in_view(options, words):
    panel = make_panel(**options)
    mute(panel, archived=True)
    arrive(panel, message())
    notify(panel, message())
    assert spoken(panel) == words and not toasts(panel)


def test_the_background_hides_the_text_of_a_chat_without_previews():
    panel = make_panel(active=False)
    notify(panel, message(), show_preview=False)
    assert toasts(panel)[0][:2] == ("Anna", "New message")


def test_a_burst_is_announced_for_its_first_messages_only():
    panel = make_panel(ANNA)
    panel.main_window._telegram_notification_burst_limiter = NotificationBurstLimiter(3, clock=lambda: 1.0)
    for message_id in range(10, 20):
        arrive(panel, message(message_id=message_id))
    assert len(spoken(panel)) == 3
    assert notification_allowed(panel.main_window)  # WhatsApp's limit is not used up.


def test_a_failing_announcement_does_not_stop_the_panel():
    panel = make_panel()
    panel._service.chat = Mock(side_effect=RuntimeError)
    notify(panel, message())
    assert not spoken(panel)


def test_the_panel_hands_both_events_over_also_when_hidden():
    panel = SimpleNamespace(IsBeingDeleted=lambda: False, _connection_generation=1, _message_notices=Mock(),
                            _observe_call_history_change=Mock(), _current_chat=None, main_window=SimpleNamespace())
    raw = message()
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message", raw))
    panel._message_notices.arrived.assert_called_once_with(raw)
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("message_notification", {"message": raw}))
    panel._message_notices.notified.assert_called_once_with({"message": raw})
    TelegramPanel._on_event_ui(panel, 0, TelegramEvent("message_notification", {"message": raw}))
    panel._message_notices.notified.assert_called_once()


def test_only_messages_newer_than_the_connection_are_announced():
    service, _, _ = make_service()
    stamp = int(time.time())
    assert not service.message_is_new(stamp)  # Not signed in.
    service.process({"@type": "updateAuthorizationState", "authorization_state": {
        "@type": "authorizationStateReady"}})
    assert service.message_is_new(stamp) and not service.message_is_new(stamp - CATCH_UP_SECONDS - 5)
    service.process({"@type": "updateConnectionState", "state": {"@type": "connectionStateUpdating"}})
    assert service.message_is_new(stamp) and not service.message_is_new(stamp - CATCH_UP_SECONDS - 5)


def test_a_forum_topic_has_a_mute_of_its_own():
    service, _, _ = make_service()
    chat = replace(CHATS[FORUM], key=ChatKey("telegram", "account", FORUM, 4))
    assert not service.chat_is_muted(chat)
    service._forum_topics[FORUM, 4] = {}
    service.process({"@type": "updateForumTopic", "chat_id": FORUM, "forum_topic_id": 4,
                     "notification_settings": {"use_default_mute_for": False, "mute_for": 60}})
    assert service.chat_is_muted(chat)
    service.process({"@type": "updateForumTopic", "chat_id": FORUM, "forum_topic_id": 4,
                     "notification_settings": {"use_default_mute_for": True}})
    assert not service.chat_is_muted(chat) and service.chat_is_muted(replace(chat, is_muted=True))


# ── A file that was not sent ──────────────────────────────────────────────

def failed_file(chat_id=GROUP, kind="messageDocument"):
    return message(chat_id, kind=kind, is_outgoing=True, content={
        "@type": kind, "document": {"file_name": "plan.pdf"}, "caption": {"text": "For tomorrow"}})


@pytest.mark.parametrize("options, words, shown", [
    ({}, True, False),
    ({"active": False}, False, True),
    # No toast to read: left to speech, which the user may have let out in the background.
    ({"active": False, "general": {"notifications_enabled": False}}, True, False),
    ({"active": False, "general": {"show_tray_icon": False}}, True, False),
    ({"active": False, "general": {"notification_content": "name"}}, True, False),
])
def test_a_file_that_fails_out_of_sight_is_announced_with_its_chat(options, words, shown):
    panel = make_panel(**options)
    panel.notices.send_failed(failed_file())
    text = "Not sent: document plan.pdf. Chat: Family."
    panel.main_window.error_sound.play.assert_called_once_with()
    assert spoken(panel) == ([text] if words else [])
    assert [call.args[:2] for call in panel.main_window.telegram_toasts.send.call_args_list] == (
        [("Telegram", text)] if shown else [])


def test_a_failed_text_is_left_to_its_row_as_in_whatsapp():
    panel = make_panel()
    panel.notices.send_failed(message(GROUP, is_outgoing=True))
    panel.notices.send_failed({})
    assert spoken(panel) == []
    panel.main_window.error_sound.play.assert_not_called()


def test_a_file_failing_in_a_chat_that_is_gone_is_still_announced():
    panel = make_panel()
    panel._service = None
    panel.notices.not_sent(CHATS[GROUP].key, "plan.pdf")
    assert spoken(panel) == ["Not sent: plan.pdf. Chat: Unnamed chat."]


@pytest.mark.parametrize("current, shared, on_screen, active, announced", [
    (True, False, True, True, False),  # "Failed to send" is said, as before.
    (False, True, True, True, False),
    (False, False, True, True, True),  # The user left the chat.
    (True, False, False, True, True),  # Telegram is not on screen.
    (True, False, True, False, True),  # WinZapp is in the background.
])
def test_the_panel_announces_a_failed_file_the_user_cannot_see(current, shared, on_screen, active, announced):
    panel = Mock(_connection_generation=1, account_id="account")
    panel.IsBeingDeleted.return_value = False
    panel.IsShownOnScreen.return_value = on_screen
    panel._current_chat = CHATS[ANNA if current else GROUP]
    panel._observe_bulk_send.return_value = False
    panel._observe_remote_send.return_value = shared
    panel._observe_voice_send.return_value = False
    panel.main_window = SimpleNamespace(_window_hidden=False, IsShown=lambda: True, IsIconized=lambda: False,
                                        IsActive=lambda: active)
    raw = failed_file(ANNA)
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent("send_failed", {
        "chat_id": ANNA, "old_message_id": 10, "new_message_id": 11, "message": raw}))
    assert panel._message_notices.send_failed.call_args_list == ([((raw,),)] if announced else [])
