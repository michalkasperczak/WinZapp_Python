"""What Enter and Ctrl+Enter do on a Telegram message: what they do in a WhatsApp chat. No windows."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram import panel_content, panel_message_view
from telegram.attachment_names import plain_name, runnable_type
from telegram.message_links import shows_address
from telegram.models import ChatKey, ChatPreview, MessagePreview, message_from_td
from telegram.panel_commands import TelegramCommandsMixin
from telegram.panel_content import TelegramContentMixin
from telegram.panel_downloads import TelegramDownloadsMixin
from telegram.panel_message_view import TelegramMessageViewMixin
from telegram.panel_operations import TelegramOperationsMixin

KEY = ChatKey("telegram", "test", 42)
CHAT = ChatPreview(KEY, "Anna", "", 0, 0, True, "chatTypePrivate")


def message(kind, text="", **fields):
    return MessagePreview(KEY, 10, text, 0, False, kind, True, **fields)


def received(content):
    return message_from_td({"chat_id": 42, "id": 10, "content": content}, "test")


class RefusedError(Exception):
    def __init__(self, code):
        self.code = code


class Panel(TelegramContentMixin, TelegramDownloadsMixin, TelegramMessageViewMixin, TelegramOperationsMixin):
    """The parts of the panel a message is opened with; requests are answered by hand."""

    def __init__(self):
        self.said, self.requests, self.futures = [], [], []
        self.busy = False
        self.here = self.active = True
        self.i18n = SimpleNamespace(t=str)
        self.main_window = SimpleNamespace(output=lambda text, **options: self.said.append(text), settings={},
                                           IsActive=lambda: self.active)
        self._current_chat = CHAT
        self.selected = None
        self._service = SimpleNamespace(request=self.request, chat=lambda key: self._current_chat,
                                        remember_chat=lambda raw: raw.get("chat"),
                                        download_file=lambda file_id, wait=False: self.request((file_id, wait)))
        self._play_message = Mock()
        self._view_media = Mock()
        self._open_chat_preview = Mock()

    def request(self, request):
        self.requests.append(request)
        self.futures.append(Future())
        return self.futures[-1]

    def answer(self, result):
        self.futures[-1].set_result(result)

    def refuse(self, code):
        self.futures[-1].set_exception(RefusedError(code))

    def enter(self, message, monkeypatch, *, ctrl=False):
        self.selected = message
        monkeypatch.setattr(wx, "GetApp", lambda: object())
        monkeypatch.setattr(wx, "GetKeyState", lambda key: ctrl)
        TelegramCommandsMixin._on_activate_message(self, SimpleNamespace(GetIndex=lambda: 0))

    def _message_at(self, index):
        return self.selected

    _selected_message = lambda self: self.selected
    _properties_for = lambda self, message: {}
    _can_play_message = lambda self, message: True
    _voice_pending = lambda self: self.busy
    _voice_busy_status = lambda self: "recording_in_progress"
    def _set_status(self, key, *, announce=True, **fields):
        if announce:
            self.said.append(key)

    _group_selection_is = lambda self, view, key: self.here and key == KEY
    _selection_is = lambda self, view, key, message_id=None: self.here
    IsBeingDeleted = lambda self: False


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda target, *args: target(*args))
    later = []
    monkeypatch.setattr(wx, "CallLater", lambda delay, call: later.append(call))
    opened, shown = [], []
    monkeypatch.setattr(panel_content.os, "startfile", opened.append)
    monkeypatch.setattr(wx.Window, "FindFocus", lambda: None)
    monkeypatch.setattr(panel_message_view, "show_message_text",
                        lambda window, text, **options: shown.append((text, options["allow_copy"])))
    panel = Panel()
    panel.opened, panel.shown, panel.later = opened, shown, later
    return panel


@pytest.mark.parametrize("content, location", [
    ({"@type": "messageLocation", "location": {"latitude": 52.25, "longitude": 21}}, (52.25, 21)),
    ({"@type": "messageLiveLocation", "location": {"location": {"latitude": -1.5, "longitude": 0}}}, (-1.5, 0)),
    ({"@type": "messageVenue", "venue": {"title": "Cafe", "location": {"latitude": 1.0, "longitude": 2.0}}}, (1.0, 2.0)),
    ({"@type": "messageLocation", "location": {"latitude": 1.0}}, None),
    ({"@type": "messageText", "text": {"text": "Hello"}}, None),
])
def test_a_place_keeps_its_coordinates(content, location):
    assert received(content).location == location


def test_a_contact_card_keeps_who_it_is():
    card = received({"@type": "messageContact", "contact": {
        "phone_number": "48123", "first_name": "Anna", "last_name": "Nowak", "user_id": 7}})
    assert (card.text, card.contact_user_id, card.contact_phone) == ("Anna Nowak, 48123", 7, "48123")
    stranger = received({"@type": "messageContact", "contact": {"phone_number": "48123", "user_id": 0}})
    assert (stranger.contact_user_id, stranger.contact_phone) == (None, "48123")


def test_enter_opens_the_first_link_of_a_text_or_else_the_whole_text(panel, monkeypatch):
    panel.enter(message("messageText", "See a.test, https://b.test/", links=("a.test", "https://b.test/")), monkeypatch)
    assert panel.opened == ["https://a.test"] and not panel.shown
    panel.enter(message("messageText", "Hello"), monkeypatch)
    panel.enter(message("messageAnimatedEmoji", content_detail="🙂"), monkeypatch)
    panel._current_chat = replace(CHAT, protected=True)
    panel.enter(message("messageText", "Secret"), monkeypatch)
    assert panel.shown == [("Hello", True), ("🙂", True), ("Secret", False)]
    assert len(panel.opened) == 1 and not panel.said


@pytest.mark.parametrize("text, shown", [
    ("See https://bank.test/a.", True), ("bank.test/a", True), ("(link:https://bank.test/a/)", True),
    ("Your bank", False), ("https://bank.test", False), ("https://bank.test/a/b", False),
    ("https://evil.test/bank.test/a", False), ("https://evil.test/?u=https://bank.test/a", False)])
def test_a_link_whose_address_the_message_hides_asks_first(panel, monkeypatch, text, shown):
    assert shows_address(text, "https://bank.test/a") is shown
    asked = Mock(side_effect=(wx.NO, wx.YES))
    monkeypatch.setattr(wx, "MessageBox", asked)
    panel.i18n = SimpleNamespace(t=lambda key: "Open? {url}" if key == "telegram_link_confirm" else key)
    link = message("messageText", text, links=("https://bank.test/a",))
    panel.enter(link, monkeypatch)
    assert panel.opened == ["https://bank.test/a"] * shown
    if shown:
        return
    prompt, _, style = asked.call_args.args[:3]
    assert prompt == "Open? https://bank.test/a" and style & wx.NO_DEFAULT
    panel._open_content_for(CHAT, link, valid=lambda: True)  # The context menu's command.
    assert panel.opened == ["https://bank.test/a"]
    asked.side_effect = lambda *args: setattr(panel, "_service", None) or wx.YES
    panel.enter(link, monkeypatch)
    assert len(panel.opened) == 1  # The account was closed under the question.


def test_a_link_picked_by_its_address_does_not_ask(panel, monkeypatch):
    monkeypatch.setattr(wx, "MessageBox", Mock(side_effect=AssertionError))
    monkeypatch.setattr(panel_content, "choose", lambda panel, title, label, choices: [choices[1].value])
    links = message("messageText", "Here and there", links=("https://a.test/", "https://b.test/"))
    panel._open_content_for(CHAT, links, valid=lambda: True)
    assert panel.opened == ["https://b.test/"]


def test_enter_plays_audio_and_views_a_photo(panel, monkeypatch):
    voice = message("messageVoiceNote", file_id=3)
    panel.enter(voice, monkeypatch)
    panel._play_message.assert_called_once_with(voice)
    panel.busy = True
    panel.enter(voice, monkeypatch)
    panel._play_message.assert_called_once_with(voice)
    assert panel.said == ["recording_in_progress"]
    photo = message("messagePhoto", "https://in.caption/", file_id=3, links=("https://in.caption/",))
    panel.enter(photo, monkeypatch)
    panel._view_media.assert_called_once_with(photo)
    assert not panel.opened


@pytest.mark.parametrize("silent", [
    message("messageSticker", content_detail="🙂"), message("messageUnsupported"), message("messageChatChangePhoto"), None])
def test_enter_says_nothing_where_whatsapp_says_nothing(panel, monkeypatch, silent):
    panel.enter(silent, monkeypatch)
    assert not (panel.said or panel.opened or panel.shown or panel.requests)


def test_enter_opens_a_document_with_its_program(panel, monkeypatch, tmp_path):
    attachment = tmp_path / "report.pdf"
    attachment.write_bytes(b"x")
    panel.enter(message("messageDocument", "https://in.caption/", file_id=5, links=("https://in.caption/",)), monkeypatch)
    assert panel.requests == [(5, True)] and not panel.said
    panel.later.pop()()
    assert panel.said == ["downloading"]  # Only when it takes a moment.
    panel.selected = message("messageText", "Another")  # The cursor has moved on in the same chat.
    panel.answer({"local": {"path": str(attachment), "is_downloading_completed": True}})
    assert panel.opened == [str(attachment.resolve())] and len(panel.said) == 1
    panel.enter(message("messageDocument", file_id=5), monkeypatch)
    panel.answer({"local": {}})
    panel.later.pop()()
    assert panel.said[1:] == ["telegram_attachment_open_failed"]


@pytest.mark.parametrize("name, extension, plain", [
    ("setup.exe", "exe", "setup.exe"), ("report.pdf.SCR", "scr", "report.pdf.SCR"), ("script.ps1 . ", "ps1", "script.ps1"),
    ("photo.jpg" + " " * 80 + ".lnk", "lnk", "photo.jpg .lnk"), ("annexe\u202efdp.exe", "exe", "annexefdp.exe"),
    ("C:\\x\\y.MSI", "msi", "y.MSI"), ("report.pdf", "", "report.pdf"), ("exe", "", "exe"), ("", "", "")])
def test_a_file_that_can_run_a_program_is_told_by_its_real_name(name, extension, plain):
    assert (runnable_type(name), plain_name(name)) == (extension, plain)


def test_a_file_that_can_run_a_program_asks_before_it_is_downloaded(panel, monkeypatch, tmp_path):
    program = tmp_path / "setup.exe"
    program.write_bytes(b"x")
    asked = Mock(side_effect=(wx.NO, wx.YES))
    monkeypatch.setattr(wx, "MessageBox", asked)
    panel.i18n = SimpleNamespace(t=lambda key: "{name} is {type}" if key == "telegram_runnable_confirm" else key)
    document = message("messageDocument", file_id=5, media_name="setup.exe")
    panel.enter(document, monkeypatch)
    prompt, _, style = asked.call_args.args[:3]
    assert prompt == "setup.exe is EXE" and style & wx.NO_DEFAULT and not panel.requests
    panel.enter(document, monkeypatch)
    panel.answer({"local": {"path": str(program), "is_downloading_completed": True}})
    assert panel.opened == [str(program.resolve())] and asked.call_count == 2


@pytest.mark.parametrize("answer, opens", [(wx.NO, 0), (wx.YES, 1)])
def test_a_file_that_turns_out_to_run_a_program_asks_once_it_is_here(panel, monkeypatch, tmp_path, answer, opens):
    program = tmp_path / "setup.exe"
    program.write_bytes(b"x")
    monkeypatch.setattr(wx, "MessageBox", lambda *args: answer)
    panel.enter(message("messageDocument", file_id=5, media_name="setup"), monkeypatch)
    panel.answer({"local": {"path": str(program), "is_downloading_completed": True}})
    assert len(panel.opened) == opens and len(panel.requests) == 1


@pytest.mark.parametrize("meanwhile", ["writing", "recording"])
def test_a_document_does_not_open_over_what_the_user_writes_or_records(panel, monkeypatch, tmp_path, meanwhile):
    attachment = tmp_path / "report.pdf"
    attachment.write_bytes(b"x")
    document = message("messageDocument", file_id=5, media_name="report.pdf")
    panel.enter(document, monkeypatch)
    if meanwhile == "writing":
        monkeypatch.setattr(panel_content.wx, "TextCtrl", SimpleNamespace)
        monkeypatch.setattr(panel_content.wx.Window, "FindFocus", lambda: SimpleNamespace())
    else:
        panel.busy = True
    panel.answer({"local": {"path": str(attachment), "is_downloading_completed": True}})
    assert not panel.opened and panel.said == ["telegram_file_ready"]
    if meanwhile == "recording":
        panel.enter(document, monkeypatch)
        assert panel.said[1:] == ["recording_in_progress"] and len(panel.requests) == 1


@pytest.mark.parametrize("gone", ["here", "active"])
def test_a_document_does_not_open_over_what_the_user_went_to(panel, monkeypatch, tmp_path, gone):
    attachment = tmp_path / "report.pdf"
    attachment.write_bytes(b"x")
    panel.i18n = SimpleNamespace(t=lambda key: key + " {name}" if key == "telegram_file_ready" else key)
    panel.enter(message("messageDocument", file_id=5, media_name="report.pdf"), monkeypatch)
    setattr(panel, gone, False)
    panel.answer({"local": {"path": str(attachment), "is_downloading_completed": True}})
    assert not panel.opened and panel.said == ["telegram_file_ready report.pdf"]
    panel.enter(message("messageDocument", file_id=5), monkeypatch)
    panel.refuse(400)
    assert panel.said[1:] == ["telegram_attachment_open_failed"]


def test_a_file_of_an_account_closed_meanwhile_is_left_alone(panel, monkeypatch):
    panel.enter(message("messageDocument", file_id=5), monkeypatch)
    panel._service = None
    panel.later.pop()()
    panel.answer({"local": {}})
    assert not panel.said and not panel.opened


def test_enter_says_why_a_document_of_a_protected_chat_stays_closed(panel, monkeypatch):
    panel._current_chat = replace(CHAT, protected=True)
    panel.enter(message("messageDocument", file_id=5), monkeypatch)
    assert panel.said == ["telegram_bulk_protected"] and not panel.requests


def test_enter_opens_a_place_on_the_map(panel, monkeypatch):
    place = message("messageVenue", content_detail="Cafe", location=(52.25, -21.5))
    panel.enter(place, monkeypatch)
    assert panel.opened == ["https://www.google.com/maps/search/?api=1&query=52.25,-21.5"]
    browser = Mock(side_effect=(True, False))
    monkeypatch.setattr(panel_content.os, "startfile", Mock(side_effect=OSError))
    monkeypatch.setattr(wx, "LaunchDefaultBrowser", browser)
    panel._open_location()
    assert browser.call_count == 1 and not panel.said
    panel._open_location()
    assert panel.said == ["telegram_action_failed"]


def test_enter_on_a_contact_card_opens_the_chat_with_them(panel, monkeypatch):
    panel.enter(message("messageContact", "Anna, 48123", contact_user_id=7, contact_phone="48123"), monkeypatch)
    assert panel.requests == [{"@type": "createPrivateChat", "user_id": 7, "force": False}]
    panel.answer({"chat": CHAT})
    panel._open_chat_preview.assert_called_once_with(CHAT)


def test_a_contact_known_by_number_alone_is_looked_up(panel, monkeypatch):
    card = message("messageContact", "Anna, 48123", contact_phone="48123")
    panel.enter(card, monkeypatch)
    assert panel.requests == [{"@type": "searchUserByPhoneNumber", "phone_number": "48123", "only_local": False}]
    panel.refuse(404)
    panel.enter(card, monkeypatch)
    panel.refuse(500)
    assert panel.said == ["telegram_contact_not_found", "telegram_action_failed"]
    panel.enter(card, monkeypatch)
    panel.answer({"id": 7})
    assert panel.requests[-1] == {"@type": "createPrivateChat", "user_id": 7, "force": False}
    panel.here = False  # The user has left the chat meanwhile.
    panel.answer({"chat": CHAT})
    panel._open_chat_preview.assert_not_called()


def test_a_contact_card_that_cannot_be_opened_says_why(panel, monkeypatch):
    panel.enter(message("messageContact", "Anna"), monkeypatch)
    panel.busy = True
    panel.enter(message("messageContact", "Anna", contact_user_id=7), monkeypatch)
    assert panel.said == ["contact_no_number", "recording_in_progress"] and not panel.requests


def test_ctrl_enter_shows_the_saved_copy_in_its_folder(panel, monkeypatch):
    document = message("messageDocument", file_id=5)
    panel.enter(document, monkeypatch, ctrl=True)  # The list's own activation; the key itself is handled apart.
    assert not panel.requests and not panel.said
    reveal = Mock(side_effect=(True, False, OSError))
    monkeypatch.setattr(panel_content, "reveal_file_in_folder", reveal)
    panel._show_saved_attachment()
    assert panel.said == ["show_in_folder_save_first"]
    reveal.assert_not_called()
    panel._remember_saved_attachment(document, "C:/Saved/report.pdf")
    for _ in range(3):
        panel._show_saved_attachment()
    reveal.assert_called_with("C:/Saved/report.pdf")
    assert panel.said[1:] == ["show_in_folder_missing", "show_in_folder_failed"]
    assert Panel()._saved_attachments == {}
