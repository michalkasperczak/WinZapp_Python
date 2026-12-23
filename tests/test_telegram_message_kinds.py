"""Telegram's less common messages: each says what it is, and none loses its text. No windows."""

from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import polib
import pytest

from telegram import panel_message_view, panel_operations
from telegram.message_kinds import _KINDS
from telegram.models import ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_message_view import TelegramMessageViewMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.presentation import message_body, message_label
from telegram.rich_text import rich_text
from telegram.service import TelegramService
from tests.test_telegram_feature_actions import Panel as ActionsPanel

KEY = ChatKey("telegram", "test", 42)
CHAT = ChatPreview(KEY, "Family", "", 0, 0, True, "chatTypeSupergroup")
PO = Path(__file__).parent.parent / "translations/en-US/LC_MESSAGES/winzapp.po"
ENGLISH = {entry.msgctxt: entry.msgstr for entry in polib.pofile(str(PO))}


def received(kind, **content):
    return message_from_td({"chat_id": 42, "id": 10, "content": {"@type": kind, **content}}, "test")


def body(message):
    panel = SimpleNamespace(i18n=SimpleNamespace(t=ENGLISH.__getitem__, language="en-US"), _service=None)
    panel.main_window = SimpleNamespace(settings={}, i18n=panel.i18n)
    return message_body(panel, message, chat=CHAT)


def text(value):
    return {"@type": "formattedText", "text": value}


@pytest.mark.parametrize("kind, content, spoken", [
    ("messageChatChangeTitle", {"title": "Family and friends"}, "Name changed, Family and friends"),
    ("messageChatChangePhoto", {}, "Photo changed"),
    ("messageVideoChatStarted", {}, "Video chat started"),
    ("messageVideoChatEnded", {"duration": 75}, "Video chat ended, 1 minute and 15 seconds"),
    ("messageLiveLocation", {"location": {}, "expires_in": 60}, "Live location"),
    ("messageLiveLocation", {"location": {}, "expires_in": 0}, "Live location, no longer shared"),
    ("messageVenue", {"venue": {"title": "Cafe", "address": "Long Street 1"}}, "Location, Cafe, Long Street 1"),
    ("messageStory", {"story_id": 1}, "Story"),
    ("messageGift", {"text": text("For you")}, "Gift, For you"),
    ("messageUpgradedGift", {"gift": {"title": "Cake", "number": 7}}, "Gift, Cake 7"),
    ("messageGiftedPremium", {"month_count": 3}, "Gift, Telegram Premium"),
    ("messageDice", {"emoji": "🎲", "value": 5}, "Dice, 🎲 5"),
    ("messageDice", {"emoji": "🎰", "value": 43}, "Dice, 🎰"),
    ("messageGame", {"game": {"title": "Chess"}}, "Game, Chess"),
    ("messageInvoice", {"product_info": {"title": "Book"}, "currency": "PLN", "total_amount": 1999},
     "Invoice, Book, 19.99 PLN"),
    ("messagePaymentSuccessful", {"currency": "XTR", "total_amount": 50, "invoice_name": "Book"},
     "Payment, 50 Telegram Stars, Book"),
    ("messagePaymentRefunded", {"currency": "JPY", "total_amount": 500}, "Payment refunded, 500 JPY"),
    ("messagePaidMedia", {"star_count": 5, "caption": text("Look")}, "Paid photos or videos, 5 Telegram Stars, Look"),
    ("messageGiveaway", {"prize": {"star_count": 100}, "parameters": {}}, "Giveaway, 100 Telegram Stars"),
    ("messageChatSetMessageAutoDeleteTime", {"message_auto_delete_time": 604800},
     "Automatic deletion of messages turned on, days: 7"),
    ("messageChatSetMessageAutoDeleteTime", {"message_auto_delete_time": 0},
     "Automatic deletion of messages turned off"),
    ("messageSuggestBirthdate", {"birthdate": {"day": 4, "month": 5, "year": 0}}, "Suggested date of birth, 4.5"),
    ("messageUsersShared", {"users": [{"first_name": "Anna", "last_name": "Nowak"}]}, "Shared with the bot, Anna Nowak"),
    ("messageExpiredPhoto", {}, "photo, no longer available"),
    ("messageExpiredVoiceNote", {}, "voice message, no longer available"),
    ("messageVideoNote", {"video_note": {"duration": 12}}, "video message, duration: 12 seconds"),
    ("messageVideo", {"video": {"duration": 12}, "caption": text("Look")}, "video, duration: 12 seconds, Look"),
    ("messageChatAddedToCommunity", {"community_id": 5}, "Chat added to a community"),
    ("messageUnsupported", {}, "Unsupported message type"),
])
def test_a_message_says_what_it_is(kind, content, spoken):
    assert body(received(kind, **content)) == spoken


def test_a_scheduled_video_chat_says_when():
    assert body(received("messageVideoChatScheduled", start_date=86400)).startswith("Video chat scheduled, ")


@pytest.mark.parametrize("kind", _KINDS)
def test_a_message_that_lacks_its_details_still_has_a_name(kind):
    """The content is the server's: nothing in it may be counted on."""
    message = received(kind)
    assert body(message) not in ("", ENGLISH["telegram_other_message"])
    assert ENGLISH[message.content_label]


def test_a_checklist_reads_its_tasks_and_which_are_done():
    message = received("messageChecklist", list={"title": text("Shopping"), "tasks": [
        {"id": 1, "text": text("Milk"), "completed_by": {"@type": "messageSenderUser", "user_id": 5}},
        {"id": 2, "text": text("Bread https://example.org/bread")}]})
    assert message.text == "Shopping\n✅ Milk\nBread https://example.org/bread"
    assert body(message) == f"Checklist, {message.text}"
    assert message.links == ("https://example.org/bread",)


def plain(value):
    return {"@type": "richTextPlain", "text": value}


RICH = {"@type": "richMessage", "is_full": True, "blocks": [
    {"@type": "pageBlockTitle", "title": plain("News")},
    {"@type": "pageBlockParagraph", "text": {"@type": "richTexts", "texts": [
        plain("Read "), {"@type": "richTextBold", "text": {
            "@type": "richTextUrl", "text": plain("this"), "url": "https://example.org/a"}},
        {"@type": "richTextCustomEmoji", "alternative_text": "🙂"}, {"@type": "richTextAnchor", "name": "x"}]}},
    {"@type": "pageBlockDivider"},
    {"@type": "pageBlockList", "items": [
        {"label": "1.", "blocks": [{"@type": "pageBlockParagraph", "text": plain("First")},
                                    {"@type": "pageBlockParagraph", "text": plain("more of it")}]},
        {"label": "", "has_checkbox": True, "is_checked": True,
         "blocks": [{"@type": "pageBlockParagraph", "text": plain("Done")}]},
        {"label": "", "blocks": []}]},
    {"@type": "pageBlockDetails", "header": plain("Details"), "blocks": [
        {"@type": "pageBlockBlockQuote", "blocks": [{"@type": "pageBlockParagraph", "text": plain("Quoted")}],
         "credit": plain("Anna")}]},
    {"@type": "pageBlockPhoto", "caption": {"@type": "pageBlockCaption", "text": plain("A cat"), "credit": plain("me")}},
    {"@type": "pageBlockTable", "caption": plain("Prices"), "cells": [
        [{"text": plain("Milk")}, {"text": plain("3")}], [{"text": plain("Bread")}, {"text": None}]]},
    {"@type": "pageBlockButtonRow", "buttons": [
        {"text": plain("Open"), "type": {"@type": "inlineKeyboardButtonTypeUrl", "url": "https://example.org/b"}}]},
    {"@type": "pageBlockRelatedArticles", "header": plain("See also"),
     "articles": [{"title": "Other", "url": "https://example.org/c"}]},
    {"@type": "pageBlockUnsupported"},
]}


def test_a_formatted_message_keeps_its_text_and_links():
    message = received("messageRichMessage", message=RICH)
    assert message.text.split("\n") == [
        "News", "Read this🙂", "1. First", "more of it", "✅ Done", "Details", "Quoted", "Anna", "A cat", "me",
        "Milk, 3", "Bread", "Prices", "Open", "See also", "Other"]
    assert message.links == ("https://example.org/a", "https://example.org/b", "https://example.org/c")
    assert body(message) == message.text and not message.content_detail
    panel = SimpleNamespace(i18n=SimpleNamespace(t=ENGLISH.__getitem__), _service=None,
                            main_window=SimpleNamespace(settings={}))
    assert message.text in message_label(panel, CHAT, replace(message, sender_id=None))


def test_a_formatted_message_of_pictures_alone_says_that_it_has_no_text():
    message = received("messageRichMessage", message={"blocks": [{"@type": "pageBlockPhoto"}, None], "is_full": True})
    assert body(message) == "Message without text"
    assert rich_text({}) == ("", ())


class ViewPanel(TelegramMessageViewMixin, TelegramOperationsMixin):
    """The selected message's text window, and TDLib's requests for it."""

    def __init__(self):
        self.key = ChatKey("telegram", "local", 20)
        self._current_chat = ChatPreview(self.key, "Person", "", 0, 0, True, "chatTypePrivate")
        self.selected = MessagePreview(self.key, 77, "Bonjour", 0, False, "messageText", True)
        self.transport = Mock()
        self._service = TelegramService(self.transport, "local", {}, lambda event: None)
        self._service.chat = lambda key: self._current_chat if key == self._current_chat.key else None
        self.focused = True
        self.auth_pane = SimpleNamespace(IsShown=lambda: False)
        self.messages_pane = SimpleNamespace(IsShown=lambda: True)
        self.messages_list = SimpleNamespace(HasFocus=lambda: self.focused)
        self._history_generation = 1
        self._status_key = "telegram_connected"
        self.i18n = SimpleNamespace(t=lambda key: key, language="en-US")
        self.main_window = SimpleNamespace(_app_settings={})
        self.announced = []

    def _set_status(self, key, *, announce=True):
        self._status_key = key
        if announce:
            self.announced.append(key)

    def _selected_message(self):
        return self.selected

    def _properties_for(self, message):
        return {}

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True

    def complete(self, **payload):
        request = self.transport.send.call_args.args[0]
        self._service.process({"@extra": request["@extra"], **payload})

    def sent(self):
        return [{field: value for field, value in call.args[0].items() if field != "@extra"}
                for call in self.transport.send.call_args_list]


@pytest.fixture
def view(monkeypatch):
    shown = []
    monkeypatch.setattr(panel_message_view, "show_message_text", lambda window, text, **options: shown.append(text))
    monkeypatch.setattr(panel_operations.wx, "CallAfter", lambda target, *args: target(*args))
    panel = ViewPanel()
    panel.shown = shown
    panel.selected = replace(received("messageRichMessage", message={**RICH, "is_full": False}),
                             key=panel.key, message_id=77)
    return panel


def test_the_text_window_shows_all_of_a_long_formatted_message(view):
    view._show_telegram_text()
    assert view.sent() == [{"@type": "getFullRichMessage", "chat_id": 20, "message_id": 77}]
    assert view.shown == []
    view.complete(**{"@type": "richMessage", "blocks": [{"@type": "pageBlockParagraph", "text": plain("All of it")}]})
    assert view.shown == ["All of it"]


def test_what_there_is_of_a_formatted_message_shows_when_the_rest_cannot_be_had(view):
    view._show_telegram_text()
    view.complete(**{"@type": "error", "code": 400, "message": "MESSAGE_ID_INVALID"})
    assert view.shown == [view.selected.text]


@pytest.mark.parametrize("gone", ["row", "window", "account"])
def test_a_late_text_does_not_open_over_what_the_user_went_to(view, gone):
    view._show_telegram_text()
    if gone == "row":
        view.selected = replace(view.selected, message_id=78)
    elif gone == "window":
        view.focused = False
    else:
        service, view._service = view._service, None
        service.process({"@extra": view.transport.send.call_args.args[0]["@extra"], **RICH})
    if gone != "account":
        view.complete(**RICH)
    assert view.shown == []


def test_ctrl_c_on_a_contact_card_copies_its_number(monkeypatch):
    panel = ActionsPanel()
    panel.message = replace(panel.message, kind="messageContact", text="Anna, 12025550100", contact_phone="12025550100")

    def key():
        return panel._find_action_for_key("messages", (2, ord("C")), in_message_list=True)

    assert key() == "copy_contact_number"
    copied = Mock()
    monkeypatch.setattr(panel_operations.pyperclip, "copy", copied)
    panel._copy_to_clipboard = partial(TelegramOperationsMixin._copy_to_clipboard, panel)
    TelegramChatsMixin._copy_contact_number(panel)
    copied.assert_called_once_with("12025550100")
    panel._set_status.assert_called_once_with("contact_number_copied")
    panel.message = replace(panel.message, contact_phone="")
    assert key() == "copy"
    panel.message = replace(panel.message, contact_phone="12025550100", can_save=False)
    assert key() is None
