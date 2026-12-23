"""Telegram photos, videos, video messages and animations in WinZapp's own viewer. No windows."""

from concurrent.futures import Future
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from telegram.models import ChatKey, ChatPreview, MessagePreview
from telegram.panel_content import TelegramContentMixin
from telegram.panel_downloads import TelegramDownloadsMixin
from telegram.panel_media_browser import TelegramMediaBrowserMixin
from ui import media_viewer
from ui.media_viewer import MediaViewerDialog
from ui.telegram_panel import TelegramPanel

KEY = ChatKey("telegram", "test", 42)
CHAT = ChatPreview(KEY, "Anna", "", 0, 0, True, "chatTypePrivate")


class Viewer:
    """The viewer's window: it opens its item, then is closed."""

    shown = True

    def __init__(self, parent, main_window, items, *, on_item_opened, describe_label, on_describe):
        (self.item,), self.opened = items, on_item_opened
        self.describe_label, self.on_describe = describe_label, on_describe
        Viewer.last = self

    __enter__ = lambda self: self
    __exit__ = lambda self, *exc: False

    def ShowModal(self):
        if Viewer.shown:
            self.path = self.item["loader"]()
            self.opened(self.item, 0)


class Panel(TelegramContentMixin, TelegramDownloadsMixin, TelegramMediaBrowserMixin):
    account_id = "test"

    def __init__(self):
        self.said, self.requests, self.seen, self.described = [], [], [], []
        self.busy = False
        self.chat = CHAT
        self.properties = {}
        self.download = Future()
        self.i18n = SimpleNamespace(t=str)
        self.main_window = SimpleNamespace(output=lambda text, **options: self.said.append(text))
        self.messages_list = SimpleNamespace(IsBeingDeleted=lambda: False, IsShownOnScreen=lambda: True,
                                             HasFocus=lambda: False, SetFocus=Mock())
        self._service = SimpleNamespace(chat=lambda key: self.chat, request=self.requests.append,
                                        download_file=lambda file_id, wait: self.download,
                                        open_message_content=lambda *message: self.seen.append(message))
        self._stop_playback = Mock()
        self._init_downloads()

    _properties_for = lambda self, message: self.properties
    _ai_viewer_label = lambda self, message: f"Describe {message.message_id}"
    _on_telegram_ai_action = lambda self, message=None, parent=None: self.described.append((message, parent))
    _voice_pending = lambda self: self.busy
    _voice_busy_status = lambda self: "recording_in_progress"
    _selection_is = lambda self, view, key, message_id=None: True
    IsBeingDeleted = lambda self: False


@pytest.fixture
def panel(monkeypatch, tmp_path):
    monkeypatch.setattr(media_viewer, "MediaViewerDialog", Viewer)
    monkeypatch.setattr(Viewer, "shown", True)
    monkeypatch.setattr(wx, "GetApp", lambda: None)
    monkeypatch.setattr(wx, "CallAfter", lambda call, *args: call(*args))
    panel = Panel()
    panel.later = []
    monkeypatch.setattr(wx, "CallLater", lambda delay, call: panel.later.append(call))
    path = tmp_path / "file"
    path.write_bytes(b"x")
    panel.path = str(path.resolve())
    return panel


def arrived(panel):
    panel.download.set_result({"local": {"path": panel.path, "is_downloading_completed": True}})


def media(kind="messagePhoto", **fields):
    return MessagePreview(KEY, 10, "Caption", 0, fields.pop("is_outgoing", False), kind, True, file_id=2, **fields)


@pytest.mark.parametrize("kind, shown_as, label, name", [
    ("messagePhoto", "image", "photo", ".jpg"), ("messageVideo", "video", "video", ".mp4"),
    ("messageVideoNote", "video", "video_message", ".mp4"), ("messageAnimation", "video", "telegram_animation", ".mp4")])
def test_it_opens_in_the_viewer(panel, kind, shown_as, label, name):
    arrived(panel)
    panel._view_media(media(kind))
    item = Viewer.last.item
    assert (item["kind"], item["label"], item["caption"], item["save_refused"]) == (shown_as, label, "Caption", "")
    assert item["filename"].endswith(name) and Viewer.last.path == panel.path
    panel._stop_playback.assert_called_once_with()
    panel.messages_list.SetFocus.assert_called_once_with()
    assert panel.seen == [(KEY, 10)] and not panel.requests and not panel.later and not panel.said


@pytest.mark.parametrize("protected", ["chat", "message"])
def test_in_a_protected_chat_it_is_seen_but_not_saved_and_no_file_is_kept(panel, protected):
    if protected == "chat":
        panel.chat = replace(CHAT, protected=True)
    else:
        panel.properties = {"can_be_saved": False}
    arrived(panel)
    panel._view_media(media())
    item = Viewer.last.item
    assert (item["caption"], item["save_refused"]) == ("", "telegram_bulk_protected")
    delete, = panel.later
    assert not panel.requests  # Not while the player may still hold it.
    delete()
    assert panel.requests == [{"@type": "deleteFile", "file_id": 2}]


def test_a_protected_file_closed_before_it_came_is_not_brought(panel, monkeypatch):
    monkeypatch.setattr(Viewer, "shown", False)
    panel.chat = replace(CHAT, protected=True)
    panel._view_media(media())
    panel.later[-1]()
    assert [request["@type"] for request in panel.requests] == ["cancelDownloadFile", "deleteFile"]
    assert not panel.seen


def test_ones_own_file_and_one_of_a_closed_account_are_left_alone(panel, monkeypatch):
    panel.chat = replace(CHAT, protected=True)
    arrived(panel)
    panel._view_media(media(is_outgoing=True))
    assert not panel.requests and not panel.later
    panel.seen.clear()
    monkeypatch.setattr(Viewer, "ShowModal", lambda self: setattr(panel, "_service", None))
    panel._view_media(media())
    assert not panel.requests and not panel.later and not panel.seen


@pytest.mark.parametrize("main_thread", [True, False])
def test_what_the_viewer_shows_when_the_account_closes_is_not_kept(panel, monkeypatch, main_thread):
    panel.chat = replace(CHAT, protected=True)
    arrived(panel)
    monkeypatch.setattr(wx, "IsMainThread", lambda: main_thread)
    stopped = Viewer._stop_current_media = Mock()
    service = panel._service

    def close(self):
        self.opened(self.item, 0)
        panel._finish_viewing(at_once=True)  # What the panel's close() does before Telegram goes.
        assert panel.seen == [(KEY, 10)] and panel.requests == [{"@type": "deleteFile", "file_id": 2}]
        panel._service = None

    monkeypatch.setattr(Viewer, "ShowModal", close)
    panel._view_media(media())
    assert len(panel.seen) == len(panel.requests) == 1 and not panel.later
    assert stopped.called is main_thread
    panel._service = service
    panel._finish_viewing(at_once=True)
    assert len(panel.requests) == 1


def test_the_account_closes_only_after_that(monkeypatch):
    done = []
    service = SimpleNamespace(close=lambda: done.append("closed"))
    panel = SimpleNamespace(_connection_generation=0, _history_generation=0, _service=service,
                            _release_ui_resources=lambda keep_voice: done.append("released"),
                            _finish_viewing=lambda at_once: done.append(panel._service is service and at_once))
    monkeypatch.setattr(wx, "IsMainThread", lambda: True)
    TelegramPanel.close(panel)
    TelegramPanel.close(panel)
    assert done == [True, "released", "closed", "released"]


def test_a_viewer_of_a_closed_account_leaves_nothing_for_the_next_one(panel, monkeypatch):
    panel.chat = replace(CHAT, protected=True)
    arrived(panel)
    monkeypatch.setattr(Viewer, "ShowModal", lambda self: setattr(panel, "_service", None))
    panel._view_media(media())
    panel._finish_viewing(at_once=True)
    assert not panel.requests


def test_the_viewer_has_whatsapps_describe_button_and_key_for_the_message(panel):
    arrived(panel)
    message = media()
    panel._view_media(message)
    viewer = Viewer.last
    assert viewer.describe_label(viewer.item) == "Describe 10"
    viewer.on_describe(viewer.item, viewer)
    # Its window opens over the viewer (panel_ai_media.py: the AI action's parent).
    assert panel.described == [(message, viewer)]


def test_a_file_that_does_not_come_is_said_while_the_viewer_is_open(panel):
    panel.download.set_exception(RuntimeError())
    with pytest.raises(RuntimeError):  # The viewer shows its own error on it.
        panel._view_media(media())
    assert panel.said == ["media_viewer_error"] and not panel.seen


def test_nothing_is_viewed_while_a_voice_message_is_recorded(panel, monkeypatch):
    monkeypatch.setattr(media_viewer, "MediaViewerDialog", Mock(side_effect=AssertionError))
    panel.busy = True
    panel._view_media(media())
    assert panel.said == ["recording_in_progress"]
    panel._view_media(media("messageDocument"))  # It has its own program.
    assert len(panel.said) == 1


def test_the_list_of_a_chat_s_media_opens_it_in_the_viewer_too(panel, monkeypatch):
    from telegram import panel_media_browser

    panel._view_media, panel._current_chat = Mock(), CHAT
    panel._group_selection_is = lambda view, key: True
    monkeypatch.setattr(panel_media_browser, "choose", lambda *args: ["searchMessagesFilterVideo"])
    panel._browse_history_pages = lambda service, chat, caption, valid, fields, activate: activate(media("messageVideo"))
    panel._browse_chat_media("current")
    panel._view_media.assert_called_once_with(media("messageVideo"))


def test_the_viewer_says_why_it_does_not_save(monkeypatch):
    monkeypatch.setattr(wx, "FileDialog", Mock(side_effect=AssertionError))
    viewer = SimpleNamespace(main_window=Mock(), _current_path=__file__,
                             _current_item=lambda: {"save_refused": "Not allowed"})
    MediaViewerDialog._on_save(viewer, None)
    viewer.main_window.output.assert_called_once_with("Not allowed", interrupt=True)
