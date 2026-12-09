from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
import wx

from telegram.attachment_names import attachment_filename, attachment_wildcard
from telegram.models import message_from_td
from telegram.panel_downloads import TelegramDownloadsMixin, copy_attachment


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


def test_ctrl_shift_s_flow_suggests_filename_filetype_and_writes_selected_target(tmp_path, monkeypatch):
    target = tmp_path / "Addon.nvda-addon"
    source = tmp_path / "telegram-storage.zip"
    source.write_bytes(b"PK\x03\x04 test add-on")
    message = make_document("Addon.nvda-addon", "application/zip")
    spoken = []
    supplied = []

    class FakeDialog:
        def __init__(self, _parent, caption, **kwargs):
            supplied.append((caption, kwargs))

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def ShowModal(self):
            return wx.ID_OK

        def GetPath(self):
            return str(target)

    class InlineThread:
        def __init__(self, *, target, **kwargs):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr("telegram.panel_downloads.wx.FileDialog", FakeDialog)
    monkeypatch.setattr("telegram.panel_downloads.wx.CallAfter", lambda target, *args: target(*args))
    monkeypatch.setattr("telegram.panel_downloads.threading.Thread", InlineThread)
    monkeypatch.setattr("telegram.panel_downloads.schedule_deselect_extension", lambda stem: None)
    monkeypatch.setattr("telegram.panel_downloads.resolve_save_dialog_folder", lambda settings: str(tmp_path))
    panel = SimpleNamespace(_service=SimpleNamespace(chat=lambda key: SimpleNamespace(protected=False)),
                            _pending_download_message=message, _pending_file_id=message.file_id,
                            _group_selection_is=lambda view, key: key == message.key,
                            _properties_for=lambda message: {}, _update_message_actions=lambda: None,
                            IsBeingDeleted=lambda: False, _set_status=spoken.append, i18n=SimpleNamespace(t=str),
                            main_window=SimpleNamespace(settings={}, remember_save_folder=lambda pathname: None))
    panel._clear_pending_download = lambda: TelegramDownloadsMixin._clear_pending_download(panel)
    TelegramDownloadsMixin._finish_download(panel, str(source))
    assert len(supplied) == 1
    assert supplied[0][0] == "save_as"
    assert supplied[0][1]["defaultFile"] == "Addon.nvda-addon"
    assert supplied[0][1]["wildcard"].startswith("NVDA-ADDON (*.nvda-addon)|*.nvda-addon|")
    assert target.read_bytes() == source.read_bytes()
    assert spoken == ["telegram_download_complete"] and panel._pending_file_id is None
