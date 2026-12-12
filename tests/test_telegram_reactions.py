"""Who reacted on Telegram: row names, the Reactions button and list,
Alt+Shift+E, the news of a reaction to your message and reading it."""

import inspect
from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.shortcut_catalog import SHORTCUTS
from telegram import panel_reactions, reaction_notice
from telegram.models import ChatKey, ChatPreview, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import MESSAGE_ROW_BUTTONS
from telegram.panel_reactions import TelegramReactionsMixin, TelegramReactors, read_chat_reactions
from telegram.presentation import message_label
from telegram.reactions import (OWN, UnreadReactionTracker, added_pairs, dialog_contents, recent_pairs,
                                recent_reactions_text, unlisted_counts)
from telegram.service import TelegramService
from tests.test_telegram_panel_commands import Panel as CommandPanel
from ui.dialogs.reactions_dialog import ReactionsDialog

PL = {
    "reactions_label": "Reakcje", "total_label": "łącznie", "ui_self_reference_eu": "Ja",
    "group_activity_and": "{first} i {second}", "group_activity_comma": "{first}, {second}",
    "status_read": "Przeczytana", "status_sent": "Wysłana", "unnamed_participant": "Członek bez nazwy",
    "telegram_reactions_others": "Pozostałe osoby z reakcją {emoji}: {count}.",
    "recent_reactions": "Ostatnie reakcje:", "no_reactions_found": "Nie znaleziono reakcji.",
    "notif_reaction_to_own": "reakcja {emoji} na: {text}", "notif_reaction": "Reakcja {emoji}",
    "notif_in_group": "{participant} w {group}", "telegram_unnamed_chat": "Czat bez nazwy",
}
ME, ANNA, BARTEK, CELINA = 1, 2, 3, 4
NAMES = {ANNA: "Anna", BARTEK: "Bartek", CELINA: "Celina"}
PRIVATE = ChatPreview(ChatKey("telegram", "account", ANNA), "Anna", "", 0, 0, True, "chatTypePrivate",
                      last_read_outbox_id=100)
GROUP = ChatPreview(ChatKey("telegram", "account", -500), "Rodzina", "", 0, 0, True, "chatTypeBasicGroup")
CHANNEL = ChatPreview(ChatKey("telegram", "account", -100700), "Wiadomości", "", 0, 0, False, "chatTypeSupergroup",
                      is_channel=True)


def user(user_id):
    return {"@type": "messageSenderUser", "user_id": user_id}


def emoji(value):
    return {"@type": "reactionTypeEmoji", "emoji": value}


def reaction(value, total, *senders, chosen=False, used=None):
    return {"type": emoji(value), "total_count": total, "is_chosen": chosen,
            "used_sender_id": used, "recent_sender_ids": [user(sender) for sender in senders]}


def td_message(chat, reactions=(), *, message_id=10, outgoing=True, text="Kto jutro?", sender=ME,
               listable=False, tags=False, unread=()):
    return message_from_td({
        "id": message_id, "chat_id": chat.key.chat_id, "is_outgoing": outgoing, "sender_id": user(sender),
        "content": {"@type": "messageText", "text": {"text": text}},
        "interaction_info": {"reactions": {"reactions": list(reactions), "are_tags": tags,
                                           "can_get_added_reactions": listable}},
        "unread_reactions": [{"type": emoji(value), "sender_id": user(who), "is_big": False}
                             for value, who in unread],
    }, "account")


def service_stub(**extra):
    def member_name(sender):
        return NAMES.get(sender.get("user_id"), "")

    return SimpleNamespace(own_user_id=ME, member_name=member_name,
                           sender_name=lambda message: NAMES.get(message.sender_id, ""), **extra)


def panel_for(chat, service=None):
    i18n = SimpleNamespace(t=lambda key: PL.get(key, key))
    window = SimpleNamespace(i18n=i18n, settings={}, output=Mock())
    return SimpleNamespace(i18n=i18n, main_window=window, _service=service or service_stub(), _current_chat=chat)


def reactions_clause(chat, *reactions, **options):
    label = message_label(panel_for(chat), chat, td_message(chat, reactions, **options))
    return label[label.index("Reakcje"):] if "Reakcje" in label else ""


def test_a_message_keeps_who_reacted_and_what_is_unread():
    message = td_message(GROUP, [reaction("👍", 2, ANNA, ME, chosen=True, used=user(ME)),
                                 {"type": {"@type": "reactionTypeCustomEmoji", "custom_emoji_id": 5}, "total_count": 1},
                                 reaction("😂", 7, BARTEK)],
                         listable=True, unread=[("👍", ANNA)])
    assert message.reactions == (("👍", 2), ("😂", 7))
    assert message.chosen_reactions == ("👍",)
    first, second = message.reaction_details
    assert (first.emoji, first.total, first.chosen, first.recent, first.used_sender) == (
        "👍", 2, True, (("user", ANNA), ("user", ME)), ("user", ME))
    assert second.recent == (("user", BARTEK),)
    assert message.can_list_reactions and not message.reaction_tags
    assert message.unread_reactions == (("👍", ("user", ANNA)),)


@pytest.mark.parametrize("chat, reactions, clause", [
    (PRIVATE, [reaction("👍", 1, ANNA)], "Reakcje 👍, Anna."),
    (PRIVATE, [reaction("👍", 2, ME, ANNA, chosen=True)], "Reakcje 👍, Anna i Ja."),
    (PRIVATE, [reaction("❤️", 1, ANNA), reaction("👍", 1, ME, chosen=True)], "Reakcje ❤️, Anna, 👍, Ja."),
    # Your own reaction, even when TDLib does not list you among the recent ones.
    (PRIVATE, [reaction("👍", 2, ANNA, chosen=True)], "Reakcje 👍, Anna i Ja."),
    (GROUP, [reaction("👍", 2, ANNA, CELINA), reaction("😂", 7, ANNA, BARTEK, CELINA)],
     "Reakcje 👍, Anna i Celina, 😂, 7 łącznie."),
    (GROUP, [reaction("👍", 3, ANNA, BARTEK, CELINA)], "Reakcje 👍, Anna, Bartek i Celina."),
    # Somebody without a name: the count, as WhatsApp says it.
    (GROUP, [reaction("👍", 2, ANNA, 99)], "Reakcje 👍, 2 łącznie."),
])
def test_the_row_names_everyone_who_reacted_when_telegram_named_them_all(chat, reactions, clause):
    assert reactions_clause(chat, *reactions) == clause


def test_a_reaction_given_as_a_channel_you_post_as_is_yours():
    used = {"@type": "messageSenderChat", "chat_id": -100900}
    item = reaction("👍", 1, chosen=True, used=used)
    item["recent_sender_ids"] = [used]
    assert reactions_clause(GROUP, item) == "Reakcje 👍, Ja."


def test_channels_keep_no_reactions_in_rows_and_tags_keep_their_count():
    assert reactions_clause(CHANNEL, reaction("👍", 1, ANNA)) == ""
    assert reactions_clause(PRIVATE, reaction("🔥", 1, ME, chosen=True), tags=True) == "Reakcje 🔥, 1 łącznie."


def test_without_names_a_row_reads_exactly_as_before():
    message = replace(td_message(PRIVATE), reactions=(("👍", 2),), reaction_details=())
    assert message_label(panel_for(PRIVATE), PRIVATE, message).endswith(". Reakcje 👍, 2 łącznie.")


def test_the_row_text_does_not_change_while_the_same_people_reacted():
    first = reactions_clause(GROUP, reaction("👍", 2, ANNA, CELINA), reaction("😂", 1, BARTEK))
    assert reactions_clause(GROUP, reaction("👍", 2, ANNA, CELINA), reaction("😂", 1, BARTEK)) == first


class ReactionsPanel(TelegramReactionsMixin):
    def __init__(self, chat, message, service=None):
        stub = panel_for(chat, service)
        self.i18n, self.main_window, self._service = stub.i18n, stub.main_window, stub._service
        self._current_chat = chat
        self._message = message
        self._messages = [message] if message is not None else []
        self.account_id = "account"
        self._open_telegram_reactions = Mock()
        self._refresh_messages = Mock()
        self._init_reactions()

    def _selected_message(self):
        return self._message

    def _selection_is(self, view, key, message_id=None):
        return self._message is not None and (self._message.key, self._message.message_id) == (key, message_id)

    def _after_operation(self, future, success=None, *, failed="x", valid=None, fallback=None):
        def finish(_):
            if valid is not None and not valid():
                return
            try:
                result = future.result()
            except Exception:
                if fallback is not None:
                    fallback()
            else:
                success(result)

        future.add_done_callback(finish)


def done(value=None, error=None):
    future = Future()
    if error is not None:
        future.set_exception(error)
    else:
        future.set_result(value)
    return future


def test_the_button_says_who_reacted_like_the_row_and_whatsapp_s_button():
    message = td_message(GROUP, [reaction("👍", 1, ANNA), reaction("😂", 7, BARTEK)])
    panel = ReactionsPanel(GROUP, message)
    assert panel._reactions_button_label() == "Reakcje 👍, Anna. 😂, 7 łącznie."
    NAMES[CELINA] = "Celina & Co"
    try:
        panel._message = td_message(GROUP, [reaction("👍", 1, CELINA)])
        assert panel._reactions_button_label() == "Reakcje 👍, Celina && Co."
    finally:
        NAMES[CELINA] = "Celina"


@pytest.mark.parametrize("chat, options, enabled", [
    (PRIVATE, {}, True),
    (GROUP, {}, True),
    (CHANNEL, {}, False),  # Anonymous; the rows say nothing about reactions either.
    (PRIVATE, {"tags": True}, False),
])
def test_the_button_and_menu_entry_are_there_while_there_is_someone_to_list(chat, options, enabled):
    message = td_message(chat, [reaction("👍", 1, ANNA)], **options)
    actions = {action.name: action for action in ReactionsPanel(chat, message)._reaction_actions(message)}
    assert actions["reactions"].enabled is enabled
    assert actions["reactions"].button and actions["reactions"].context
    assert not ReactionsPanel(chat, td_message(chat))._reaction_actions(td_message(chat))[0].enabled


def test_the_reactions_button_comes_first_among_the_row_controls():
    assert MESSAGE_ROW_BUTTONS[0] == "reactions"
    panel = CommandPanel()
    names = [action.name for action in panel._actions("messages") if action.name in MESSAGE_ROW_BUTTONS]
    # The panel creates the row controls in this order and chains their Tab order.
    assert names == list(MESSAGE_ROW_BUTTONS)


def test_alt_shift_e_reads_recent_reactions_in_telegram_as_in_whatsapp():
    panel = CommandPanel()
    actions = panel._actions("messages")
    recent = next(action for action in actions if action.name == "recent_reactions")
    assert recent.keys == ("messages.ID_ALT_SHIFT_E",) and recent.enabled and not recent.context
    chord = panel._action_bindings(recent)
    assert [action.name for action in actions if chord[0] in panel._action_bindings(action)] == ["recent_reactions"]
    assert [shortcut.id for shortcut in SHORTCUTS if (shortcut.mod, shortcut.key) == (5, 69)] == [
        "messages.ID_ALT_SHIFT_E"]


def test_a_list_telegram_cannot_give_comes_from_the_message_itself():
    message = td_message(GROUP, [reaction("👍", 5, ANNA, ME, chosen=True), reaction("😂", 1, BARTEK)])
    service = service_stub(message_action=Mock())
    panel = ReactionsPanel(GROUP, message, service)
    panel._show_telegram_reactions()
    service.message_action.assert_not_called()
    panel._open_telegram_reactions.assert_called_once_with(
        message, [(("user", ANNA), "👍"), (OWN, "👍"), (("user", BARTEK), "😂")])


def test_the_full_list_is_read_a_page_at_a_time_only_when_opened():
    message = td_message(GROUP, [reaction("👍", 150, ANNA)], listable=True)
    pages = {
        "": {"reactions": [{"type": emoji("👍"), "sender_id": user(ANNA), "is_outgoing": False}],
             "next_offset": "p2"},
        "p2": {"reactions": [{"type": emoji("👍"), "sender_id": user(ME), "is_outgoing": True}],
               "next_offset": ""},
    }
    service = service_stub(message_action=Mock(side_effect=lambda *args, offset, **fields: done(pages[offset])))
    panel = ReactionsPanel(GROUP, message, service)
    panel._show_telegram_reactions()
    first = service.message_action.call_args_list[0]
    assert first.args == (message.key, message.message_id, "getMessageAddedReactions")
    assert first.kwargs == {"reaction_type": None, "offset": "", "limit": 100}
    assert service.message_action.call_count == 2
    panel._open_telegram_reactions.assert_called_once_with(message, [(("user", ANNA), "👍"), (OWN, "👍")])


def test_a_failed_full_list_falls_back_to_the_named_reactors():
    message = td_message(GROUP, [reaction("👍", 9, ANNA)], listable=True)
    service = service_stub(message_action=Mock(return_value=done(error=RuntimeError())))
    panel = ReactionsPanel(GROUP, message, service)
    panel._show_telegram_reactions()
    panel._open_telegram_reactions.assert_called_once_with(message, [(("user", ANNA), "👍")])


def test_the_list_is_whatsapp_s_dialog_with_a_line_for_people_not_named():
    message = td_message(GROUP, [reaction("👍", 5, ANNA, BARTEK), reaction("❤️", 1, ANNA)])
    pairs = recent_pairs(message, ME) + [(OWN, "👍")]
    names, reactions, more = dialog_contents(pairs, unlisted_counts(message, pairs),
                                             lambda key: NAMES.get(key[1], ""), "Ja", PL.get)
    # One person may add several reactions on Telegram: one line each.
    assert list(reactions.values()) == ["👍", "👍", "❤️", "👍"]
    reactors = TelegramReactors(names)
    assert [reactors._get_participant_name(key) for key in reactions] == ["Anna", "Bartek", "Anna", "Ja"]
    assert all(key != reactors._SELF_REACTOR_KEY for key in reactions)
    assert more == ["Pozostałe osoby z reakcją 👍: 2."]


def test_whatsapp_opens_the_dialog_exactly_as_before():
    parameters = inspect.signature(ReactionsDialog.__init__).parameters
    assert list(parameters)[:4] == ["self", "main_window", "conversation_panel", "reactions"]
    assert parameters["more_lines"].default == ()


def test_added_reactions_mark_yours_and_skip_paid_ones():
    reactions = [{"type": emoji("👍"), "sender_id": user(ANNA), "is_outgoing": False},
                 {"type": {"@type": "reactionTypePaid"}, "sender_id": user(BARTEK), "is_outgoing": False},
                 {"type": emoji("😂"), "sender_id": user(ME), "is_outgoing": True}]
    assert added_pairs(reactions, ME) == [(("user", ANNA), "👍"), (OWN, "😂")]


def recent_text(messages):
    return recent_reactions_text(messages, ME, lambda key: NAMES.get(key[1], ""), "Ja", PL.get)


def test_alt_shift_e_reads_who_and_with_what_newest_first_in_whatsapp_s_words():
    older = td_message(GROUP, [reaction("👍", 1, ANNA)], message_id=1, text="Dzień dobry")
    newer = td_message(GROUP, [reaction("❤️", 2, BARTEK, ME, chosen=True)], message_id=2, text="Kto jutro?")
    # WhatsApp: "Recent reactions: " + ", ".join(f"{name}: {emoji}"), no quote of the message.
    assert recent_text([older, newer]) == "Ostatnie reakcje: Bartek: ❤️, Ja: ❤️, Anna: 👍"
    assert recent_text([td_message(GROUP, [reaction("👍", 1, 99)])]) == "Ostatnie reakcje: Członek bez nazwy: 👍"
    assert recent_text([td_message(GROUP)]) == "Nie znaleziono reakcji."
    many = [td_message(GROUP, [reaction("😂", 1, ANNA)], message_id=index) for index in range(11)]
    many.append(td_message(GROUP, [reaction("👍", 1, BARTEK)], message_id=11))
    text = recent_text(many)
    assert text.count("Anna: 😂") == 9 and text.startswith("Ostatnie reakcje: Bartek: 👍, Anna: 😂")


def test_alt_shift_e_speaks_through_the_window():
    panel = ReactionsPanel(GROUP, td_message(GROUP, [reaction("👍", 1, ANNA)]))
    panel._speak_recent_telegram_reactions()
    panel.main_window.output.assert_called_once_with("Ostatnie reakcje: Anna: 👍", interrupt=True)


def test_the_f1_list_names_alt_shift_e_without_whatsapp_s_heading_colon():
    panel = CommandPanel()
    panel.i18n = SimpleNamespace(t=lambda key: "Recent reactions:" if key == "recent_reactions" else key)
    recent = next(action for action in panel._actions("messages") if action.name == "recent_reactions")
    assert panel._action_label(recent) == "Recent reactions"


def test_only_reactions_not_on_the_list_before_are_new():
    tracker = UnreadReactionTracker(limit=2)
    anna, bartek, celina = ("👍", ("user", ANNA)), ("❤️", ("user", BARTEK)), ("😂", ("user", CELINA))
    # The first reaction to a message with none raises the chat's count.
    assert tracker.update(5, 10, [anna], count_rose=True) == (anna,)
    assert tracker.update(5, 10, [anna, bartek]) == (bartek,)
    assert tracker.update(5, 10, [anna]) == ()  # Bartek took his back.
    assert tracker.update(5, 10, []) == ()  # Read on another device.
    assert tracker.update(5, 10, [anna, bartek], count_rose=True) == (anna, bartek)
    # A message first seen here: what the loaded copy already had is not new.
    assert tracker.update(5, 11, [anna, bartek], loaded=[anna]) == (bartek,)
    tracker.update(5, 12, [anna])
    # Forgotten past the limit: known nothing again.
    assert tracker.update(5, 10, [anna, bartek, celina]) == ()


def test_a_list_nothing_is_known_about_is_not_news_unless_the_chat_s_count_rose():
    tracker = UnreadReactionTracker()
    anna, bartek, celina = ("👍", ("user", ANNA)), ("❤️", ("user", BARTEK)), ("😂", ("user", CELINA))
    # Never seen, not loaded, count as it was: an old list, kept quietly.
    assert tracker.update(5, 10, [anna, bartek]) == ()
    assert tracker.update(5, 10, [anna, bartek, celina]) == (celina,)
    # Never seen, and the count rose: one at most, never an old list.
    assert tracker.update(5, 11, [bartek, anna], count_rose=True) == (bartek,)
    # A loaded copy without unread reactions while TDLib refreshes it: not news.
    assert tracker.update(5, 12, [anna], loaded=()) == ()
    assert tracker.update(5, 13, [anna, bartek], loaded=(), count_rose=True) == (anna, bartek)


def make_service():
    transport = SimpleNamespace(sent=[], send=lambda payload: transport.sent.append(payload))
    events = []
    service = TelegramService(transport, "account", {"@type": "setTdlibParameters"}, events.append)
    service.process({"@type": "updateNewChat", "chat": {"id": -500, "title": "Rodzina", "unread_reaction_count": 0,
                                                       "type": {"@type": "chatTypeBasicGroup", "basic_group_id": 5}}})
    return service, events


def unread_update(*entries, count=1):
    return {"@type": "updateMessageUnreadReactions", "chat_id": -500, "message_id": 10,
            "unread_reactions": [{"type": emoji(value), "sender_id": user(who), "is_big": False}
                                 for value, who in entries], "unread_reaction_count": count}


def test_the_service_reports_unread_reactions_and_catching_up_is_not_news(monkeypatch):
    from telegram import service as service_module

    clock = [100.0]
    monkeypatch.setattr(service_module, "monotonic", lambda: clock[0])
    service, events = make_service()
    key = ChatKey("telegram", "account", -500)
    service.process({"@type": "updateAuthorizationState",
                     "authorization_state": {"@type": "authorizationStateReady"}})
    service.process({"@type": "updateConnectionState", "state": {"@type": "connectionStateUpdating"}})
    service.process(unread_update(("👍", ANNA)))
    service.process({"@type": "updateConnectionState", "state": {"@type": "connectionStateReady"}})
    service.process(unread_update(("👍", ANNA), ("❤️", BARTEK)))
    clock[0] += service_module.REACTIONS_SETTLE_SECONDS
    service.process(unread_update(("👍", ANNA), ("❤️", BARTEK), ("😂", CELINA), count=2))
    reported = [event.data for event in events if event.kind == "unread_reactions"]
    assert [data["live"] for data in reported] == [False, False, True]
    assert [(data["previous_count"], data["count"]) for data in reported] == [(0, 1), (1, 1), (1, 2)]
    assert reported[-1] == {"chat_id": -500, "message_id": 10, "live": True, "count": 2, "previous_count": 1,
                            "reactions": (("👍", ("user", ANNA)), ("❤️", ("user", BARTEK)), ("😂", ("user", CELINA)))}
    assert service.unread_reaction_count(key) == 2
    service.process({"@type": "updateChatUnreadReactionCount", "chat_id": -500, "unread_reaction_count": 0})
    assert service.unread_reaction_count(key) == 0


def test_marking_a_chat_read_also_reads_its_reactions():
    key = ChatKey("telegram", "account", -500)
    service = SimpleNamespace(unread_reaction_count=lambda key: 1, chat_action=Mock())
    read_chat_reactions(service, key)
    service.chat_action.assert_called_once_with(key, "readAllChatReactions")
    topic = ChatKey("telegram", "account", -500, 7)
    service.chat_action.reset_mock()
    read_chat_reactions(service, topic)
    service.chat_action.assert_called_once_with(topic, "readAllForumTopicReactions", forum_topic_id=7)
    service = SimpleNamespace(unread_reaction_count=lambda key: 0, chat_action=Mock())
    read_chat_reactions(service, key)
    service.chat_action.assert_not_called()


def viewing_panel(message):
    panel = SimpleNamespace(_service=Mock(), _current_chat=PRIVATE, _changing_message_rows=False,
                            messages_list=SimpleNamespace(HasFocus=lambda: True, IsShownOnScreen=lambda: True),
                            _last_viewed_message=None, _messages=[message],
                            _message_rows=[SimpleNamespace(message=message)])
    panel._message_at = lambda index: panel._message_rows[index].message
    return panel


def test_viewing_your_message_with_new_reactions_marks_them_read():
    plain = td_message(PRIVATE, [reaction("👍", 1, ANNA)])
    panel = viewing_panel(plain)
    TelegramChatsMixin._view_focused_message(panel, 0)
    panel._service.view_messages.assert_not_called()  # Nothing to read on it.
    unread = td_message(PRIVATE, [reaction("👍", 1, ANNA)], unread=[("👍", ANNA)])
    panel._messages = [unread]
    panel._message_rows = [SimpleNamespace(message=unread)]
    TelegramChatsMixin._view_focused_message(panel, 0)
    TelegramChatsMixin._view_focused_message(panel, 0)
    panel._service.view_messages.assert_called_once_with(PRIVATE.key, [10])
    # Anna adds another one after those were read: viewed again.
    again = td_message(PRIVATE, [reaction("👍", 1, ANNA), reaction("❤️", 1, ANNA)], unread=[("❤️", ANNA)])
    panel._message_rows = [SimpleNamespace(message=again)]
    TelegramChatsMixin._view_focused_message(panel, 0)
    assert panel._service.view_messages.call_count == 2


def notice_window(*, active=True, **general):
    return SimpleNamespace(settings={"general": general}, _window_hidden=False, IsShown=lambda: True,
                           IsIconized=lambda: False, IsActive=lambda: active, i18n=None,
                           reaction_received_sound=Mock(), output=Mock())


def notice_panel(chat, window, message=None):
    panel = ReactionsPanel(chat, message)
    window.i18n = panel.i18n
    panel.main_window = window
    return panel


@pytest.fixture(autouse=True)
def no_quiet_hours(monkeypatch):
    monkeypatch.setattr(reaction_notice, "is_quiet_hours_active", lambda: False)


ANNA_THUMB = ("👍", ("user", ANNA))


def test_in_front_a_reaction_to_your_message_sounds_and_is_spoken_as_in_whatsapp():
    message = td_message(PRIVATE)
    window = notice_window()
    assert reaction_notice.announce_reactions(notice_panel(PRIVATE, window), PRIVATE, 10, [ANNA_THUMB], message)
    window.reaction_received_sound.play.assert_called_once_with()
    window.output.assert_called_once_with("Anna: reakcja 👍 na: Kto jutro?")
    window = notice_window()
    reaction_notice.announce_reactions(notice_panel(GROUP, window), GROUP, 10, [ANNA_THUMB], message)
    window.output.assert_called_once_with("Anna w Rodzina: reakcja 👍 na: Kto jutro?")


def test_a_message_not_loaded_is_asked_from_telegram_for_the_quote():
    window = notice_window()
    raw = {"id": 10, "chat_id": GROUP.key.chat_id, "is_outgoing": True,
           "content": {"@type": "messageText", "text": {"text": "Pizza?"}}}
    service = service_stub(message_action=Mock(return_value=done(raw)))
    panel = ReactionsPanel(GROUP, None, service)
    window.i18n = panel.i18n
    panel.main_window = window
    reaction_notice.announce_reactions(panel, GROUP, 10, [ANNA_THUMB])
    service.message_action.assert_called_once_with(GROUP.key, 10, "getMessage")
    window.output.assert_called_once_with("Anna w Rodzina: reakcja 👍 na: Pizza?")
    window = notice_window()
    service.message_action.return_value = done(error=RuntimeError())
    panel.main_window = window
    reaction_notice.announce_reactions(panel, GROUP, 10, [ANNA_THUMB])
    window.output.assert_called_once_with("Anna w Rodzina: Reakcja 👍")


def test_in_the_background_it_is_the_reaction_sound_alone(monkeypatch):
    window = notice_window(active=False)
    reaction_notice.announce_reactions(notice_panel(PRIVATE, window), PRIVATE, 10, [ANNA_THUMB], td_message(PRIVATE))
    window.reaction_received_sound.play.assert_called_once_with()
    window.output.assert_not_called()
    monkeypatch.setattr(reaction_notice, "is_quiet_hours_active", lambda: True)
    window = notice_window(active=False)
    reaction_notice.announce_reactions(notice_panel(PRIVATE, window), PRIVATE, 10, [ANNA_THUMB], td_message(PRIVATE))
    window.reaction_received_sound.play.assert_not_called()


@pytest.mark.parametrize("active, plays", [(False, 0), (True, 1)])
def test_background_notifications_off_silence_a_reaction_in_the_background(active, plays):
    window = notice_window(active=active, notifications_enabled=False)
    reaction_notice.announce_reactions(notice_panel(PRIVATE, window), PRIVATE, 10, [ANNA_THUMB], td_message(PRIVATE))
    assert window.reaction_received_sound.play.call_count == plays


@pytest.mark.parametrize("chat, entries, general", [
    (PRIVATE, [ANNA_THUMB], {"notify_reactions": False}),  # WhatsApp's own setting.
    (SimpleNamespace(**{name: getattr(PRIVATE, name) for name in ("key", "title", "kind", "is_channel",
                                                                    "is_group")}, is_muted=True),
     [ANNA_THUMB], {}),
    (CHANNEL, [ANNA_THUMB], {}),
    (replace(PRIVATE, is_blocked=True), [ANNA_THUMB], {}),
    (PRIVATE, [("👍", ("user", ME))], {}),  # Your own reaction.
])
def test_no_news_when_whatsapp_would_stay_silent(chat, entries, general):
    window = notice_window(**general)
    assert not reaction_notice.announce_reactions(notice_panel(PRIVATE, window), chat, 10, entries,
                                                  td_message(PRIVATE))
    window.reaction_received_sound.play.assert_not_called()
    window.output.assert_not_called()


def test_a_burst_of_reactions_sounds_for_its_first_few_only():
    window = notice_window(notification_burst_limit=2)
    panel = notice_panel(PRIVATE, window)
    for _ in range(4):
        reaction_notice.announce_reactions(panel, PRIVATE, 10, [ANNA_THUMB], td_message(PRIVATE))
    assert window.reaction_received_sound.play.call_count == 2


def unread_event(message_id, *entries, count=1, previous=1, live=True):
    return {"chat_id": PRIVATE.key.chat_id, "message_id": message_id, "reactions": entries, "count": count,
            "previous_count": previous, "live": live}


HEART = ("❤️", ("user", ANNA))


def test_the_panel_announces_only_new_reactions_that_happen_while_running(monkeypatch):
    announce = Mock()
    monkeypatch.setattr(panel_reactions, "announce_reactions", announce)
    loaded = td_message(PRIVATE, [reaction("👍", 1, ANNA)], unread=[("👍", ANNA)])
    service = service_stub(chat=lambda key: PRIVATE, message_action=Mock())
    panel = ReactionsPanel(PRIVATE, loaded, service)
    panel._on_unread_reactions(unread_event(10, ANNA_THUMB, HEART))
    announce.assert_called_once_with(panel, PRIVATE, 10, (HEART,), loaded, speak=True)
    # The loaded copy is brought up to date without asking TDLib again.
    assert panel._messages[0].unread_reactions == (ANNA_THUMB, HEART)
    panel._refresh_messages.assert_called_once_with()
    service.message_action.assert_not_called()
    announce.reset_mock()
    panel._on_unread_reactions(unread_event(10, ANNA_THUMB, HEART))
    announce.assert_not_called()
    assert panel._refresh_messages.call_count == 1
    caught_up = unread_event(11, ANNA_THUMB, count=2, live=False)
    panel._on_unread_reactions(caught_up)
    announce.assert_not_called()
    panel._on_unread_reactions(dict(caught_up, live=True))
    announce.assert_not_called()  # Already seen while catching up.


def test_old_reactions_to_a_message_not_loaded_are_not_read_out(monkeypatch):
    announce = Mock()
    monkeypatch.setattr(panel_reactions, "announce_reactions", announce)
    panel = ReactionsPanel(PRIVATE, None, service_stub(chat=lambda key: PRIVATE))
    old = (ANNA_THUMB, ("😂", ("user", BARTEK)))
    # Right after the start, long after the settling: a list never seen, the count as it was.
    panel._on_unread_reactions(unread_event(20, *old, count=3, previous=3))
    announce.assert_not_called()
    celina = ("👍", ("user", CELINA))
    panel._on_unread_reactions(unread_event(20, *old, celina, count=3, previous=3))
    announce.assert_called_once_with(panel, PRIVATE, 20, (celina,), None, speak=True)
    announce.reset_mock()
    # Another message never seen, and the count rose: one reaction, not the list.
    panel._on_unread_reactions(unread_event(21, celina, *old, count=4, previous=3))
    announce.assert_called_once_with(panel, PRIVATE, 21, (celina,), None, speak=True)


def test_opening_a_chat_refreshes_cached_reactions_without_news(monkeypatch):
    announce = Mock()
    monkeypatch.setattr(panel_reactions, "announce_reactions", announce)
    stale = td_message(PRIVATE, [reaction("👍", 1, ANNA)])  # TDLib's cached copy, no unread list yet.
    panel = ReactionsPanel(PRIVATE, stale, service_stub(chat=lambda key: PRIVATE))
    panel._on_unread_reactions(unread_event(10, ANNA_THUMB, count=2, previous=2))
    announce.assert_not_called()
    refreshed = panel._messages[0]
    assert refreshed.unread_reactions == (ANNA_THUMB,)  # Viewing it reads it.
    panel._on_unread_reactions(unread_event(10, ANNA_THUMB, HEART, count=2, previous=2))
    announce.assert_called_once_with(panel, PRIVATE, 10, (HEART,), refreshed, speak=True)


def test_on_the_focused_message_only_the_sound_plays(monkeypatch):
    announce = Mock()
    monkeypatch.setattr(panel_reactions, "announce_reactions", announce)
    loaded = td_message(PRIVATE, [reaction("👍", 1, ANNA)])
    panel = ReactionsPanel(PRIVATE, loaded, service_stub(chat=lambda key: PRIVATE))
    panel.messages_list = SimpleNamespace(HasFocus=lambda: True)
    panel._on_unread_reactions(unread_event(10, ANNA_THUMB, count=1, previous=0))
    assert announce.call_args.kwargs == {"speak": False}
    window = notice_window()
    assert reaction_notice.announce_reactions(notice_panel(PRIVATE, window), PRIVATE, 10, [ANNA_THUMB], loaded,
                                              speak=False)
    window.reaction_received_sound.play.assert_called_once_with()
    window.output.assert_not_called()


def in_view_panel(chat, window, *, open_chat=None, open_list="chats"):
    panel = notice_panel(open_chat or GROUP, window)
    panel.IsShownOnScreen = lambda: True
    panel.messages_pane = SimpleNamespace(IsShown=lambda: open_chat is not None)
    panel.chats_pane = SimpleNamespace(IsShown=lambda: open_chat is None)
    panel._open_list = open_list
    return panel


ARCHIVED = replace(PRIVATE, archived=True)


@pytest.mark.parametrize("options, active, heard", [
    ({}, True, False),  # Another list on screen.
    ({"open_chat": ARCHIVED}, True, True),
    ({"open_list": "archive"}, True, True),
    ({"open_chat": ARCHIVED}, False, False),  # Never in the background.
])
def test_an_archived_chat_is_heard_as_whatsapp_s_archived_chats_are(options, active, heard):
    window = notice_window(active=active)
    panel = in_view_panel(ARCHIVED, window, **options)
    assert reaction_notice.announce_reactions(panel, ARCHIVED, 10, [ANNA_THUMB], td_message(PRIVATE)) is heard
    assert window.reaction_received_sound.play.called is heard


def test_a_muted_chat_speaks_only_while_open_when_the_setting_lets_it():
    muted = SimpleNamespace(**{name: getattr(PRIVATE, name) for name in ("key", "title", "kind", "is_channel",
                                                                        "is_group", "archived")}, is_muted=True)
    window = notice_window(keep_muted_chats_silent_when_open=False)
    assert reaction_notice.announce_reactions(in_view_panel(muted, window, open_chat=PRIVATE), muted, 10,
                                              [ANNA_THUMB], td_message(PRIVATE))
    window = notice_window(keep_muted_chats_silent_when_open=False)
    assert not reaction_notice.announce_reactions(in_view_panel(muted, window), muted, 10, [ANNA_THUMB],
                                                  td_message(PRIVATE))


def test_enter_again_while_the_list_is_loading_does_not_open_it_twice():
    message = td_message(GROUP, [reaction("👍", 150, ANNA)], listable=True)
    pending = Future()
    service = service_stub(message_action=Mock(return_value=pending))
    panel = ReactionsPanel(GROUP, message, service)
    panel._show_telegram_reactions()
    panel._show_telegram_reactions()
    assert service.message_action.call_count == 1
    pending.set_result({"reactions": [{"type": emoji("👍"), "sender_id": user(ANNA)}], "next_offset": ""})
    panel._open_telegram_reactions.assert_called_once_with(message, [(("user", ANNA), "👍")])
    service.message_action.return_value = done({"reactions": [], "next_offset": ""})
    panel._show_telegram_reactions()  # Once it is there, Enter opens it again.
    assert service.message_action.call_count == 2


def test_a_chat_with_only_new_reactions_can_be_marked_read():
    panel = CommandPanel()
    panel._service = SimpleNamespace(authorization_state="authorizationStateReady", chat_action=Mock(),
                                     unread_reaction_count=lambda key: 1)
    panel._set_status = Mock()
    labels = {action.name: action.label for action in panel._actions("chats")}
    assert labels["chat_read"] == "mark_as_read"
    panel._toggle_chat_read()
    panel._service.chat_action.assert_called_once_with(panel.key, "readAllChatReactions")
    panel._set_status.assert_called_once_with("telegram_marked_read")
    panel._service.unread_reaction_count = lambda key: 0
    assert {action.name: action.label for action in panel._actions("chats")}["chat_read"] == "mark_as_unread"


class Button:
    def __init__(self, label):
        self.label = label

    def GetLabel(self):
        return self.label

    def SetLabel(self, label):
        self.label = label

    def IsShown(self):
        return False

    def IsEnabled(self):
        return False

    def HasFocus(self):
        return False


def test_the_reactions_button_is_laid_out_again_when_its_label_changes():
    panel = CommandPanel()
    panel.messages_pane = Mock()
    panel._action_buttons = {"reactions": Button("Reakcje 👍, Anna.")}
    panel._refresh_action_buttons()
    assert panel._action_buttons["reactions"].label == "&reactions_label"
    panel.messages_pane.Layout.assert_called_once_with()
    panel._refresh_action_buttons()
    panel.messages_pane.Layout.assert_called_once_with()
