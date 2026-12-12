from concurrent.futures import Future
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import wx

from telegram.attachment_names import attachment_filename, attachment_wildcard
from telegram.models import message_from_td
from telegram.panel_downloads import TelegramDownloadsMixin, copy_attachment
from telegram.panel_operations import TelegramOperationsMixin


def make_document(name, mime="application/octet-stream", *, date=0):
    return message_from_td({"chat_id": 9, "id": 12, "date": date, "content": {
        "@type": "messageDocument", "document": {"file_name": name, "mime_type": mime, "document": {"id": 24}},
    }}, "ac")


@pytest.mark.parametrize("name,mime,path,result", [
    ("Read aloud.nvda-addon", "application/zip", "cache.zip", "Read aloud.nvda-addon"),
    ("Oryginał prezentacji.PDF", "application/pdf", "data.bin", "Oryginał prezentacji.PDF"),
    ("Playlista", "application/pdf", "data.bin", "Playlista.pdf"),
    ("", "application/octet-stream", "8.mp4", "Załącznik_24.mp4"),
    ("", "application/octet-stream", "unknown", "Załącznik_24"),
    ("..\\CON.pdf", "application/pdf", "8.pdf", "_CON.pdf"),
])
def test_full_sender_filename_first_then_real_download_extension(name, mime, path, result):
    message = make_document(name, mime)
    assert message.mime_type == mime
    assert attachment_filename(message, path, "Załącznik") == result


def test_unnamed_file_uses_message_time_and_id():
    timestamp = int(datetime(2026, 12, 9, 8, 41, 12).timestamp())
    message = make_document("", "application/pdf", date=timestamp)
    assert attachment_filename(message, "random.tmp", "plik") == "plik_2026-12-09_08-41-12_24.pdf"


@pytest.mark.parametrize("kind, field, media, suffix", [
    ("messageVideo", "video", {"video": {"id": 3}}, ".mp4"), ("messageVideoNote", "video_note", {"video": {"id": 3}}, ".mp4"),
    ("messageVoiceNote", "voice_note", {"voice": {"id": 3}}, ".oga"), ("messageAnimation", "animation", {"animation": {"id": 3}}, ".mp4"),
])
def test_a_file_not_here_yet_is_suggested_with_the_extension_of_its_kind(kind, field, media, suffix):
    message = message_from_td({"chat_id": 9, "id": 10, "content": {"@type": kind, field: media}}, "ac")
    assert attachment_filename(message, "", "plik") == f"plik_3{suffix}"


def test_photo_filename_uses_attachment_suffix_and_native_filter():
    photo = message_from_td({"chat_id": 9, "id": 10, "content": {"@type": "messagePhoto",
                            "photo": {"sizes": [{"photo": {"id": 20}}]}}}, "ac")
    assert attachment_filename(photo, "cache/TDLib-948", "Załącznik") == "Załącznik_20.jpg"
    assert attachment_filename(photo, "cache/TDLib-948.png", "Załącznik") == "Załącznik_20.png"
    assert attachment_wildcard("Załącznik.png", "Wszystkie pliki") == "PNG (*.png)|*.png|Wszystkie pliki (*.*)|*.*"
    assert attachment_wildcard("Załącznik", "Wszystkie pliki") == "Wszystkie pliki (*.*)|*.*"


def test_copy_preserves_file_bytes_and_leaves_existing_file_on_error(tmp_path, monkeypatch):
    source, target = tmp_path / "cache.zip", tmp_path / "Read aloud.nvda-addon"
    source.write_bytes(b"PK\x03\x04\x00\x98")
    copy_attachment(source, target)
    assert target.read_bytes() == source.read_bytes()

    def write_then_fail(source, pending):
        Path(pending).write_bytes(b"incomplete")
        raise OSError("temporary storage error")

    monkeypatch.setattr("telegram.panel_downloads.shutil.copyfile", write_then_fail)
    with pytest.raises(OSError):
        copy_attachment(source, target)
    assert target.read_bytes() == source.read_bytes()
    assert not list(tmp_path.glob(".winzapp-save-*"))


class InlineThread:
    def __init__(self, *, target, **kwargs):
        self.target = target

    def start(self):
        self.target()


class SavePanel(TelegramDownloadsMixin, TelegramOperationsMixin):
    """Save as, with the dialog answering *target* and the download answered by hand."""

    def __init__(self, message, target, monkeypatch):
        self.asked, self.downloads, self.said, self.saved = [], [], [], []
        self.chat = self._current_chat = SimpleNamespace(protected=False)
        self.message = message
        self.main_window = SimpleNamespace(settings={}, output=self.said.append,
                                           remember_save_folder=lambda path: None)
        self.i18n = SimpleNamespace(t=str)
        self._service = SimpleNamespace(chat=lambda key: self.chat, download_file=self.download)
        panel = self

        class Dialog:
            def __init__(self, _parent, caption, **options):
                panel.asked.append((caption, options["defaultFile"], options["wildcard"]))
                assert len(panel.downloads) < len(panel.asked)  # It asks first.

            __enter__ = lambda self: self
            __exit__ = lambda self, *exc: False
            ShowModal = lambda self: wx.ID_OK if target else wx.ID_CANCEL
            GetPath = lambda self: str(target)

        monkeypatch.setattr(wx, "FileDialog", Dialog)
        monkeypatch.setattr(wx, "CallAfter", lambda call, *args: call(*args))
        monkeypatch.setattr(wx, "CallLater", lambda delay, call, *args: self.later.append(call))
        self.later = []
        monkeypatch.setattr("telegram.panel_downloads.threading.Thread", InlineThread)
        monkeypatch.setattr("telegram.panel_downloads.schedule_deselect_extension", lambda stem: None)
        monkeypatch.setattr("telegram.panel_downloads.resolve_save_dialog_folder", lambda settings: "")

    def download(self, file_id, *, wait):
        assert wait
        self.downloads.append((file_id, Future()))
        return self.downloads[-1][1]

    _selected_message = lambda self: self.message
    _properties_for = lambda self, message: {}
    _set_status = lambda self, key, announce=True: None
    _remember_saved_attachment = lambda self, *saved: self.saved.append(saved)
    IsBeingDeleted = lambda self: False


def here(path):
    return {"local": {"path": str(path), "is_downloading_completed": True}}


def test_ctrl_shift_s_asks_where_and_then_saves_even_when_the_chat_is_left(tmp_path, monkeypatch):
    target, source = tmp_path / "Addon.nvda-addon", tmp_path / "telegram-storage.zip"
    source.write_bytes(b"PK\x03\x04 test add-on")
    message = make_document("Addon.nvda-addon", "application/zip")
    panel = SavePanel(message, target, monkeypatch)
    panel._on_download()
    (caption, name, wildcard), = panel.asked
    assert (caption, name) == ("save_as", "Addon.nvda-addon")
    assert wildcard.startswith("NVDA-ADDON (*.nvda-addon)|*.nvda-addon|")
    (file_id, future), = panel.downloads
    assert file_id == message.file_id and not panel.said
    panel.later.pop()()
    assert panel.said == ["downloading"]
    panel._current_chat = panel.message = None
    future.set_result(here(source))
    assert target.read_bytes() == source.read_bytes()
    assert panel.said == ["downloading", "telegram_download_complete"]
    assert panel.saved == [(message, str(target))]


def test_several_files_can_be_saved_at_once(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.write_bytes(b"x")
    panel = SavePanel(make_document("a.txt"), tmp_path / "a.txt", monkeypatch)
    panel._on_download()
    panel._on_download()
    for _, future in panel.downloads:
        future.set_result(here(source))
    assert panel.said == ["telegram_download_complete"] * 2


def test_backing_out_of_save_as_downloads_nothing(monkeypatch):
    panel = SavePanel(make_document("a.txt"), "", monkeypatch)
    panel._on_download()
    assert panel.asked and not panel.downloads and not panel.said


@pytest.mark.parametrize("outcome", ["refused", "not there", "protected meanwhile"])
def test_a_file_that_cannot_be_saved_is_reported(tmp_path, monkeypatch, outcome):
    target = tmp_path / "a.txt"
    panel = SavePanel(make_document("a.txt"), target, monkeypatch)
    panel._on_download()
    (_, future), = panel.downloads
    if outcome == "refused":
        future.set_exception(RuntimeError())
    else:
        panel.chat = SimpleNamespace(protected=outcome == "protected meanwhile")
        future.set_result(here(tmp_path / "missing"))
    assert panel.said == ["telegram_action_failed"] and not panel.saved and not target.exists()


def test_a_slow_download_is_waited_for_while_it_gets_on(monkeypatch):
    panel = SavePanel(None, "", monkeypatch)
    panel._init_downloads()
    clock = [100.0]
    monkeypatch.setattr("telegram.panel_downloads.monotonic", lambda: clock[0])

    class Slow:
        waits = 0
        done = lambda self: False

        def result(self, timeout):
            self.waits += 1
            clock[0] += timeout
            if self.waits < 4:
                panel._on_file_progress({"id": 7})
            raise TimeoutError

    slow = Slow()
    with pytest.raises(TimeoutError):
        panel._wait_for_file(slow, 7)
    assert slow.waits == 5  # Four minutes of progress, then none for over a minute.

    refused = Future()
    refused.set_exception(TimeoutError("from Telegram"))
    with pytest.raises(TimeoutError, match="from Telegram"):
        panel._wait_for_file(refused, 7)
