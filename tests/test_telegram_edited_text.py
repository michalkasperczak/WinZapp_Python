"""Editing a Telegram message: the formatting of what was not touched stays, and
the caption of a file can be edited as well."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.edited_text import kept_entities
from telegram.long_text import CAPTION_LIMIT, TEXT_LIMIT, utf16_units
from telegram.models import ChatKey, MessagePreview
from telegram.panel_message_actions import TelegramMessageActionsMixin, edit_request
from telegram.panel_operations import TelegramOperationsMixin
from tests.test_telegram_panel_commands import Panel as CommandsPanel

KEY = ChatKey("telegram", "test", 10)


def entity(text, part, kind="Bold", **fields):
    """The entity over *part*, in UTF-16 units as TDLib counts."""
    return {"@type": "textEntity", "offset": utf16_units(text[:text.index(part)]), "length": utf16_units(part),
            "type": {"@type": f"textEntityType{kind}", **fields}}


def after_edit(old, new, *parts):
    """What each kept entity covers in *new*, as (kind, text)."""
    entities = [entity(old, part, kind) for part, kind in parts]
    units = new.encode("utf-16-le")
    return [(kept["type"]["@type"].removeprefix("textEntityType"),
             units[2 * kept["offset"]:2 * (kept["offset"] + kept["length"])].decode("utf-16-le"))
            for kept in kept_entities(old, new, entities)]


@pytest.mark.parametrize("old, new, parts, kept", [
    # Text before it, after it, and an emoji of two units that moves it.
    ("Ala ma kota", "Dziś 😀 Ala ma kota i psa", [("Ala", "Bold"), ("kota", "Italic")], [("Bold", "Ala"), ("Italic", "kota")]),
    ("😀 Ala ma kota", "Ala ma kota", [("Ala", "Bold")], [("Bold", "Ala")]),
    # Several places at once.
    ("zobacz tutaj i tam, dobrze", "Zobaczcie tutaj oraz tam dobrze", [("tutaj", "TextUrl"), ("tam", "Bold")],
     [("TextUrl", "tutaj"), ("Bold", "tam")]),
    # Inside it, with a typing error put right and a word replaced.
    ("Uwga: spotkanie", "Uwaga: spotkanie", [("Uwga", "Bold")], [("Bold", "Uwaga")]),
    ("pierwszy drugi trzeci", "pierwszy zmieniony trzeci", [("pierwszy drugi trzeci", "Bold"), ("drugi", "Italic")],
     [("Bold", "pierwszy zmieniony trzeci")]),
    # What is typed next to it stays outside.
    ("bold", "bolder", [("bold", "Bold")], [("Bold", "bold")]),
    # Nested: the inner one was deleted.
    ("aaa bbb ccc", "aaa ccc", [("bbb", "Bold"), ("aaa bbb ccc", "BlockQuote")], [("BlockQuote", "aaa ccc")]),
    # A name stands for its person only while it is whole.
    ("Jan Kowalski pisze", "Jan Nowak pisze", [("Jan Kowalski", "MentionName")], []),
    ("Cześć Jan Kowalski", "Witaj, Jan Kowalski!", [("Jan Kowalski", "MentionName")], [("MentionName", "Jan Kowalski")]),
    # Another text altogether.
    ("jeden dwa trzy", "cztery pięć sześć", [("jeden", "Bold"), ("dwa", "TextUrl")], []),
    ("jeden", "", [("jeden", "Bold")], []),
])
def test_an_edited_text_keeps_the_formatting_of_what_was_not_touched(old, new, parts, kept):
    assert after_edit(old, new, *parts) == kept


def test_an_unchanged_text_keeps_all_and_a_repetitive_long_one_is_not_slow():
    old = "😀 a b. " * 500
    entities = [entity(old, "a b"), {**entity(old, "😀"), "offset": utf16_units(old) - 8, "length": 2}]
    assert kept_entities(old, old, entities) == entities
    assert kept_entities(old, "x " + old, entities)[1]["offset"] == entities[1]["offset"] + 2
    kept_entities("a " * 2048, "b a " * 1024, entities[:1])


def text_message(text, *entities, **fields):
    return {"@type": "message", "id": 30, "content": {
        "@type": "messageText", "text": {"@type": "formattedText", "text": text, "entities": list(entities)}, **fields}}


def media_message(caption, *entities, kind="messageDocument", **fields):
    return {"@type": "message", "id": 30, "content": {
        "@type": kind, "caption": {"@type": "formattedText", "text": caption, "entities": list(entities)}, **fields}}


def test_an_edit_sends_the_kept_formatting_and_leaves_to_telegram_what_it_finds_itself():
    old = "Ala ma kota http://a.pl"
    link, bold = entity(old, "http://a.pl", "Url"), entity(old, "kota")
    operation, fields = edit_request(KEY, text_message(old, bold, link), "Ala ma tu kota http://a.pl")
    content = fields["input_message_content"]
    assert operation == "editMessageText" and content["clear_draft"] is False
    assert content["text"]["text"] == "Ala ma tu kota http://a.pl"
    assert content["text"]["entities"] == [{**bold, "offset": bold["offset"] + 3}]
    assert "link_preview_options" not in content


def test_an_edit_keeps_the_link_preview_unless_its_link_went():
    options = {"@type": "linkPreviewOptions", "is_disabled": False, "url": "http://b.pl", "show_above_text": True}
    raw = text_message("http://a.pl http://b.pl", link_preview_options=options)
    content = edit_request(KEY, raw, "Patrz: http://a.pl http://b.pl")[1]["input_message_content"]
    assert content["link_preview_options"] == options
    content = edit_request(KEY, raw, "Patrz: http://a.pl")[1]["input_message_content"]
    assert content["link_preview_options"] == {**options, "url": ""}


def test_the_caption_of_media_is_edited_in_place_added_and_removed():
    bold = entity("Ala ma kota", "kota")
    raw = media_message("Ala ma kota", bold, kind="messagePhoto", show_caption_above_media=True)
    operation, fields = edit_request(KEY, raw, "Ala miała kota")
    assert operation == "editMessageCaption" and fields["show_caption_above_media"] is True
    assert fields["caption"]["text"] == "Ala miała kota"
    assert fields["caption"]["entities"] == [{**bold, "offset": bold["offset"] + 3}]
    assert edit_request(KEY, raw, " ")[1]["caption"] is None
    _, fields = edit_request(KEY, media_message(""), "Nowy podpis")
    assert fields == {"caption": {"@type": "formattedText", "text": "Nowy podpis", "entities": []},
                      "show_caption_above_media": False}


class EditPanel(TelegramMessageActionsMixin, TelegramOperationsMixin):
    def __init__(self, kind="messageText", text="Ala ma kota"):
        self.message = MessagePreview(KEY, 30, text, 0, True, kind, False)
        self.requests = []
        self._service = SimpleNamespace(message_action=self._request)
        self._set_status = Mock()
        self._ask_edited_text = Mock()

    def _request(self, key, message_id, operation, **fields):
        self.requests.append(SimpleNamespace(key=key, message_id=message_id, operation=operation, fields=fields,
                                             future=Future()))
        return self.requests[-1].future

    def _selected_message(self):
        return self.message

    def IsBeingDeleted(self):
        return False


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))


def test_editing_reads_the_formatting_first_and_survives_moving_on_meanwhile(now):
    panel = EditPanel()
    panel._ask_edited_text.return_value = "Ala ma tu kota"
    panel._edit_selected_message()
    panel._ask_edited_text.assert_called_once_with("Ala ma kota", TEXT_LIMIT)
    assert [request.operation for request in panel.requests] == ["getMessage"]
    panel.message = None  # The cursor is elsewhere by the time Telegram answers.
    panel.requests[0].future.set_result(text_message("Ala ma kota", entity("Ala ma kota", "Ala")))
    edit = panel.requests[1]
    assert (edit.key, edit.message_id, edit.operation) == (KEY, 30, "editMessageText")
    assert edit.fields["input_message_content"]["text"]["entities"] == [entity("Ala", "Ala")]
    panel._set_status.assert_not_called()
    edit.future.set_result({})
    panel._set_status.assert_called_once_with("status_edited")


def test_a_caption_is_edited_in_the_same_dialog(now):
    panel = EditPanel("messageVideo", "Stary")
    panel._ask_edited_text.return_value = "Nowy"
    panel._edit_selected_message()
    panel._ask_edited_text.assert_called_once_with("Stary", CAPTION_LIMIT)
    panel.requests[0].future.set_result(media_message("Stary", kind="messageVideo"))
    assert panel.requests[1].operation == "editMessageCaption"
    assert panel.requests[1].fields["caption"]["text"] == "Nowy"


@pytest.mark.parametrize("kind, answer, sent", [
    ("messageText", None, False), ("messageText", "Ala ma kota", False), ("messageText", " ", False),
    ("messagePhoto", None, False), ("messagePhoto", "Ala ma kota", False), ("messagePhoto", "", True),
    ("messageSticker", "x", False), ("messageContact", "x", False),
])
def test_a_cancelled_or_unchanged_edit_sends_nothing(now, kind, answer, sent):
    panel = EditPanel(kind)
    panel._ask_edited_text.return_value = answer
    panel._edit_selected_message()
    assert bool(panel.requests) is sent


@pytest.mark.parametrize("step", [0, 1])
def test_a_refused_edit_says_so(now, step):
    panel = EditPanel()
    panel._ask_edited_text.return_value = "Nowy"
    panel._edit_selected_message()
    if step:
        panel.requests[0].future.set_result(text_message("Ala ma kota"))
    panel.requests[step].future.set_exception(RuntimeError("x"))
    panel._set_status.assert_called_once_with("edit_message_failed")


def test_media_that_expired_meanwhile_is_not_edited(now):
    panel = EditPanel("messagePhoto")
    panel._ask_edited_text.return_value = "Nowy"
    panel._edit_selected_message()
    panel.requests[0].future.set_result({"content": {"@type": "messageExpiredPhoto"}})
    assert len(panel.requests) == 1
    panel._set_status.assert_called_once_with("edit_message_failed")


def test_an_edit_for_an_account_signed_out_during_the_dialog_is_dropped(now):
    panel = EditPanel()
    old = panel._service

    def answer(*args):
        panel._service = SimpleNamespace(message_action=Mock())
        return "Nowy"

    panel._ask_edited_text.side_effect = answer
    panel._edit_selected_message()
    assert panel.requests == [] and panel._service is not old
    panel._service.message_action.assert_not_called()


@pytest.mark.parametrize("kind, allowed, offered", [
    ("messageText", True, True), ("messagePhoto", True, True), ("messageDocument", True, True),
    ("messageDocument", False, False), ("messageSticker", True, False), ("messageVideoNote", True, False),
])
def test_editing_is_offered_where_telegram_allows_it(kind, allowed, offered):
    panel = CommandsPanel()
    message = replace(EditPanel(kind).message, key=KEY)
    panel._selected_message = lambda: message
    panel._properties_for = lambda selected: {"can_be_edited": allowed}
    action = next(action for action in panel._actions("messages") if action.name == "edit_message")
    assert action.enabled is offered and action.keys == ("messages.ID_ALT_E",)
