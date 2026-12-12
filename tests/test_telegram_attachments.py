"""Files attached to a Telegram message: chosen or pasted, gathered, then sent as what they are."""

from concurrent.futures import Future
from dataclasses import replace
import os
import struct
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock
import wave

import pytest
import wx

from core.i18n import I18n
from telegram import panel_attachments, pasted_pictures
from telegram.media_files import DOCUMENT, OutgoingFile, max_megabytes, outgoing_file
from telegram.models import SENDING_FAILED, ChatKey
from telegram.panel_attachments import attachable_kinds
from telegram.panel_mentions import Mention
from telegram.panel_operations import TelegramOperationsMixin
from telegram.requests import send_file
from tests.conftest import destroy_now, hidden_frame
from tests.test_telegram_long_text import KEY, PRIVATE, FakeService, SendPanel, now  # noqa: F401
from tests.test_telegram_panel_commands import Panel as CommandsPanel

EVERYTHING = replace(PRIVATE, can_send_documents=True, media_permissions=frozenset(
    ("messagePhoto", "messageVideo", "messageAnimation", "messageAudio")))


# --- What a file goes out as -------------------------------------------------

def picture(path, size=(40, 30), **options):
    from PIL import Image

    Image.new("RGB", size).save(path, **options)
    return str(path)


def film(path):
    import av

    with av.open(str(path), "w") as container:
        stream = container.add_stream("mpeg4", rate=10)
        stream.width, stream.height, stream.pix_fmt = 64, 48, "yuv420p"
        for _ in range(20):
            container.mux(stream.encode(av.VideoFrame(64, 48, "yuv420p")))
        container.mux(stream.encode(None))
    return str(path)


def recording(path, seconds=3):
    with wave.open(str(path), "wb") as sound:
        sound.setnchannels(1)
        sound.setsampwidth(2)
        sound.setframerate(8000)
        sound.writeframes(b"\0\0" * 8000 * seconds)
    return str(path)


def test_a_picture_goes_as_a_photo_and_a_gif_as_an_animation(tmp_path):
    assert outgoing_file(picture(tmp_path / "a.png"), "image") == (
        str(tmp_path / "a.png"), "messagePhoto", {"width": 40, "height": 30})
    assert outgoing_file(picture(tmp_path / "a.gif"), "image").kind == "messageAnimation"


@pytest.mark.parametrize("name, size", [("a.bmp", (40, 30)), ("long.png", (2100, 100)), ("big.png", (9990, 600))])
def test_a_picture_telegram_takes_no_photo_of_goes_as_a_file(tmp_path, name, size):
    assert outgoing_file(picture(tmp_path / name, size), "image") == (str(tmp_path / name), DOCUMENT, {})


def test_what_cannot_be_read_still_goes_as_a_file(tmp_path):
    for name, media_type in (("a.jpg", "image"), ("a.mp4", "video"), ("a.mp3", "audio")):
        path = tmp_path / name
        path.write_bytes(b"not what it says")
        assert outgoing_file(str(path), media_type) == (str(path), DOCUMENT, {})


def test_music_and_a_film_carry_what_the_file_says_of_them(tmp_path):
    assert outgoing_file(recording(tmp_path / "a.wav"), "audio")[1:] == (
        "messageAudio", {"duration": 3, "title": "", "performer": ""})
    path = film(tmp_path / "a.mp4")
    assert outgoing_file(path, "video")[1:] == (
        "messageVideo", {"duration": 2, "width": 64, "height": 48, "supports_streaming": True})
    # Chosen as a document: sent as it is.
    assert outgoing_file(path, "document").kind == DOCUMENT
    assert outgoing_file(film(tmp_path / "a.mkv"), "video").kind == DOCUMENT


@pytest.mark.parametrize("kind, details", [
    (DOCUMENT, {"disable_content_type_detection": True}), ("messagePhoto", {"width": 4, "height": 3}),
    ("messageVideo", {"duration": 5}), ("messageAudio", {"title": "Song"}), ("messageAnimation", {}),
])
def test_the_request_names_the_kind_of_the_file(tmp_path, kind, details):
    path = tmp_path / "a.bin"
    path.write_text("x")
    content = send_file(KEY, OutgoingFile(str(path), kind, details), "Podpis")["input_message_content"]
    name = kind.removeprefix("message")
    assert content["@type"] == f"inputMessage{name}" and content["caption"]["text"] == "Podpis"
    assert content[name.lower()] == {"@type": f"input{name}", **details, name.lower(): {
        "@type": "inputFileLocal", "path": str(path)}}


@pytest.mark.parametrize("turn, size", [
    (None, (64, 48)), ((0, 1, -1, 0), (48, 64)), ((0, -1, 1, 0), (48, 64)), ((-1, 0, 0, -1), (64, 48))])
def test_a_film_made_with_the_phone_upright_is_taller_than_wide(tmp_path, turn, size):
    path = film(tmp_path / "a.mp4")
    if turn:
        data = bytearray((tmp_path / "a.mp4").read_bytes())
        matrix = data.index(b"tkhd") + 44  # The track's, in its header.
        a, b, c, d = (value << 16 for value in turn)
        data[matrix:matrix + 36] = struct.pack(">9i", a, b, 0, c, d, 0, 0, 0, 1 << 30)
        (tmp_path / "a.mp4").write_bytes(data)
    details = outgoing_file(path, "video").details
    assert (details["width"], details["height"]) == size


def test_a_jpeg_of_several_pictures_is_a_photo(tmp_path):
    from PIL import Image

    Image.new("RGB", (40, 30)).save(tmp_path / "a.jpg", format="MPO", save_all=True,
                                    append_images=[Image.new("RGB", (40, 30), "red")])
    assert Image.open(tmp_path / "a.jpg").format == "MPO"
    assert outgoing_file(str(tmp_path / "a.jpg"), "image").kind == "messagePhoto"


def test_telegram_premium_takes_files_twice_as_big():
    assert max_megabytes(SimpleNamespace(options={})) == max_megabytes(None) == 2000
    assert max_megabytes(SimpleNamespace(options={"is_premium": True})) == 4000


# --- The attach menu and the panel -------------------------------------------

class AttachPanel(TelegramOperationsMixin, SendPanel):
    def __init__(self, service):
        SendPanel.__init__(self, "", service)
        self._current_chat = EVERYTHING
        self.main_window.settings = {}
        self._staged_files, self._sending, self._pasted_on_the_way = [], False, {}
        self.caption = ""
        self._caption_field = Mock(GetValue=lambda: self.caption)
        self.messages_list = Mock()
        self._voice_pending = Mock(return_value=False)
        self._voice_busy_status = lambda: "busy"
        self._show_staged_files = Mock()
        self._message_notices = Mock()
        self.IsShownOnScreen = Mock(return_value=True)
        self.i18n.t = lambda key: {"telegram_files_not_allowed": "not allowed: {names}",
                                   "telegram_files_not_sent": "not sent: {names}",
                                   "telegram_cannot_be_sent": "impossible: {names}"}.get(key, key)

    def IsBeingDeleted(self):
        return False

    def send(self, *files, caption=""):
        self.caption, self._staged_files = caption, list(files)
        self._send_staged_files()


@pytest.fixture
def panel(now, monkeypatch):  # noqa: F811
    monkeypatch.setattr(wx, "MessageBox", Mock())
    monkeypatch.setattr(panel_attachments, "window_in_front", Mock(return_value=True))
    return AttachPanel(FakeService())


PHOTO, SONG, TEXT = (OutgoingFile("a.png", "messagePhoto"), OutgoingFile("b.mp3", "messageAudio"),
                     OutgoingFile("c.txt"))


def test_the_menu_offers_what_the_chat_takes():
    assert attachable_kinds(EVERYTHING) == ["attachment_photos_videos", "attachment_document", "attachment_audio_file"]
    assert attachable_kinds(replace(PRIVATE, media_permissions=frozenset({"messageVideo"}))) == [
        "attachment_photos_videos"]
    assert attachable_kinds(replace(PRIVATE, can_send_documents=True)) == ["attachment_document"]
    assert attachable_kinds(PRIVATE) == attachable_kinds(None) == []


def test_attaching_is_offered_where_the_chat_takes_any_kind_of_file():
    panel = CommandsPanel()
    action = lambda: next(a for a in panel._actions("messages") if a.name == "attach")  # noqa: E731
    panel._current_chat = replace(PRIVATE, media_permissions=frozenset({"messageAudio"}))
    assert action().enabled
    panel._current_chat = PRIVATE
    assert not action().enabled


def chosen(monkeypatch, panel, label, paths, *, meanwhile=lambda: None):
    dialog = Mock(GetPaths=lambda: paths, ShowModal=lambda: meanwhile() or wx.ID_OK)
    made = Mock(return_value=Mock(__enter__=Mock(return_value=dialog), __exit__=Mock(return_value=False)))
    monkeypatch.setattr(wx, "FileDialog", made)
    panel._popup_actions = Mock(return_value=[label] if label else [])
    panel._stage_files = Mock()
    panel._on_attach()
    return made


@pytest.mark.parametrize("label, staged", [
    ("attachment_photos_videos", [("a.png", "image"), ("b.mp4", "video")]),
    ("attachment_document", [("a.png", "document"), ("b.mp4", "document")]),
    ("attachment_audio_file", [("a.png", "audio"), ("b.mp4", "audio")]),
])
def test_several_files_can_be_chosen_and_go_as_the_menu_says(panel, monkeypatch, label, staged):
    made = chosen(monkeypatch, panel, label, ["a.png", "b.mp4"])
    assert made.call_args.kwargs["style"] & wx.FD_MULTIPLE
    panel._stage_files.assert_called_once_with(staged)


def test_nothing_is_attached_when_the_menu_is_closed_or_the_chat_changed_meanwhile(panel, monkeypatch):
    made = chosen(monkeypatch, panel, None, ["a.png"])
    made.assert_not_called()
    chosen(monkeypatch, panel, "attachment_document", ["a.png"], meanwhile=lambda: setattr(
        panel, "_current_chat", replace(EVERYTHING, key=ChatKey("telegram", "test", 11))))
    panel._stage_files.assert_not_called()


def test_files_are_gathered_and_the_text_already_typed_becomes_their_caption(panel, tmp_path):
    panel.composer.GetValue.return_value = " Zobacz to "
    panel._stop_sending_activity = Mock()
    panel._stage_files([(picture(tmp_path / "a.png"), "image")])
    assert [file.kind for file in panel._staged_files] == ["messagePhoto"]
    panel._caption_field.ChangeValue.assert_called_once_with("Zobacz to")
    panel.composer.ChangeValue.assert_called_once_with("")
    panel._show_staged_files.assert_called_once_with(panel._caption_field)
    # More files: the caption stays as it is.
    panel._stage_files([(recording(tmp_path / "b.wav"), "audio")])
    assert [file.kind for file in panel._staged_files] == ["messagePhoto", "messageAudio"]
    panel._caption_field.ChangeValue.assert_called_once_with("Zobacz to")


def test_a_text_on_its_way_is_no_caption_too(panel, tmp_path):
    panel.composer.GetValue.return_value = "Zobacz to"
    panel._sending = True
    panel._stage_files([(recording(tmp_path / "b.wav"), "document")])
    assert len(panel._staged_files) == 1
    panel._caption_field.ChangeValue.assert_not_called()
    panel.composer.ChangeValue.assert_not_called()


@pytest.mark.parametrize("setting, mention", [(False, False), (True, True)])
def test_the_text_stays_where_it_is_if_the_user_wants_that_or_it_has_a_mention(panel, tmp_path, setting, mention):
    panel.main_window.settings = {"user_interface": {"preserve_typed_text_as_attachment_caption": setting}}
    if mention:
        panel._mention_drafts[KEY] = ("Zobacz, Ala", (Mock(),))
    panel.composer.GetValue.return_value = "Zobacz, Ala"
    panel._stage_files([(recording(tmp_path / "b.wav"), "document")])
    panel.composer.ChangeValue.assert_not_called()


def test_a_kind_the_chat_does_not_take_is_named_and_left_out(panel, tmp_path):
    panel._current_chat = replace(PRIVATE, can_send_documents=True)
    files = [(picture(tmp_path / "zdjęcie.png"), "image"), (recording(tmp_path / "b.wav"), "document")]
    panel._stage_files(files[:1])
    panel.main_window.output.assert_called_once_with("not allowed: zdjęcie.png")
    assert panel._staged_files == []
    panel._show_staged_files.assert_not_called()
    panel._stage_files(files)
    assert [file.name for file in panel._staged_files] == ["b.wav"]


def test_a_file_too_big_for_telegram_is_refused(panel, tmp_path, monkeypatch):
    monkeypatch.setattr(panel_attachments, "file_size", lambda path: 2001 * 1024 * 1024)
    panel._stage_files([(str(tmp_path / "film.mkv"), "document")])
    wx.MessageBox.assert_called_once()
    assert panel._staged_files == []


def test_a_folder_and_a_file_that_is_gone_are_named(panel, tmp_path, monkeypatch):
    (tmp_path / "Zdjęcia").mkdir()
    paths = [(str(tmp_path / name), "document") for name in ("Zdjęcia", "gone.txt")]
    monkeypatch.setattr(panel_attachments, "clipboard_files", lambda mode: (paths, None))
    event = Mock()
    panel._on_paste(event)
    event.Skip.assert_not_called()
    panel.main_window.output.assert_called_once_with("impossible: Zdjęcia, gone.txt")
    assert panel._staged_files == []
    wx.MessageBox.assert_not_called()


def test_a_paste_of_files_attaches_them_and_a_paste_of_text_stays_the_field_s(panel, monkeypatch):
    clipboard = Mock(return_value=([("a.png", "image")], None))
    monkeypatch.setattr(panel_attachments, "clipboard_files", clipboard)
    panel._stage_files = Mock()
    panel.main_window.settings = {"general": {"pasted_audio_as": "document"}}
    event = Mock()
    panel._on_paste(event)
    clipboard.assert_called_once_with("document")
    panel._stage_files.assert_called_once_with([("a.png", "image")])
    event.Skip.assert_not_called()
    clipboard.return_value = [], None
    panel._on_paste(event)
    event.Skip.assert_called_once_with()
    panel._stage_files.assert_called_once()


def test_files_pasted_on_the_message_list_are_attached_too(panel, monkeypatch):
    monkeypatch.setattr(panel_attachments, "clipboard_files", lambda mode: ([("a.png", "image")], None))
    panel._stage_files = Mock()
    panel._paste_message_list_text()
    panel._stage_files.assert_called_once_with([("a.png", "image")])


def test_a_paste_waits_until_the_recording_is_over_and_says_why(panel, monkeypatch):
    monkeypatch.setattr(panel_attachments, "clipboard_files", lambda mode: ([("a.png", "image")], None))
    panel._voice_pending.return_value = True
    panel._stage_files = Mock()
    event = Mock()
    panel._on_paste(event)
    panel.main_window.output.assert_called_once_with("busy")
    panel._stage_files.assert_not_called()
    event.Skip.assert_not_called()


class Clipboard:
    """The clipboard, which a test must not take from the user."""

    def __init__(self, files=(), bitmap=None, text=False):
        self.files, self.bitmap = list(files), bitmap
        self.formats = [kind for kind, there in ((wx.DF_FILENAME, files), (wx.DF_BITMAP, bitmap),
                                                  (wx.DF_UNICODETEXT, text)) if there]
        self.Open, self.Close = Mock(return_value=True), Mock()

    def IsSupported(self, data_format):
        return data_format.GetType() in self.formats

    def GetData(self, data):
        for path in self.files:
            data.AddFile(path)
        if self.bitmap is not None:
            data.SetBitmap(self.bitmap)
        return True


@pytest.mark.wxgui
def test_the_clipboard_gives_files_or_a_picture_but_leaves_text_alone(wx_app, monkeypatch, tmp_path):
    song, notes = recording(tmp_path / "b.wav"), tmp_path / "c.txt"
    notes.write_text("x")
    board = Clipboard([song, str(notes), str(tmp_path), str(tmp_path / "missing.txt")], text=True)
    monkeypatch.setattr(wx, "TheClipboard", board)
    files, bitmap = panel_attachments.clipboard_files()
    assert files[:2] == [(song, "audio"), (str(notes), "document")] and len(files) == 4 and bitmap is None
    assert panel_attachments.clipboard_files("document")[0][0] == (song, "document")
    assert board.Close.call_count == 2
    monkeypatch.setattr(wx, "TheClipboard", Clipboard(bitmap=wx.Bitmap(4, 4)))
    files, bitmap = panel_attachments.clipboard_files()
    assert files == [] and bitmap.IsOk()
    # Cells copied from a spreadsheet are text and a picture of it.
    monkeypatch.setattr(wx, "TheClipboard", Clipboard(bitmap=wx.Bitmap(4, 4), text=True))
    assert panel_attachments.clipboard_files() == ([], None)
    monkeypatch.setattr(wx, "TheClipboard", Mock(Open=Mock(return_value=False)))
    assert panel_attachments.clipboard_files() == ([], None)


# --- Pasted pictures ----------------------------------------------------------

@pytest.fixture
def temp(tmp_path, monkeypatch):
    """The temporary folder of these tests, what is in it, and a picture to paste."""
    folder = tmp_path / "temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))

    class Bitmap:
        def SaveFile(self, path, kind):
            picture(path)
            return True

    monkeypatch.setattr(panel_attachments, "clipboard_files", lambda mode: ([], Bitmap()))
    return SimpleNamespace(files=lambda: os.listdir(folder), folder=folder, Bitmap=Bitmap)


def test_a_pasted_picture_is_ours_until_telegram_has_it(panel, temp):
    panel._paste_files()
    (file,), = [panel._staged_files]
    assert temp.files() == [file.name] and file.kind == "messagePhoto"
    assert file.name.startswith("winzapp-paste-") and file.name.endswith(".png")
    panel._send_staged_files()
    panel._service.sent[-1].future.set_result({"id": 41})
    panel._pasted_picture_sent({"chat_id": KEY.chat_id, "old_message_id": 40})
    panel._pasted_picture_sent({"chat_id": 6, "old_message_id": 41})
    assert temp.files() == [file.name]
    panel._pasted_picture_sent({"chat_id": KEY.chat_id, "old_message_id": 41})
    assert temp.files() == [] and panel._pasted_on_the_way == {}


def test_a_picture_that_did_not_go_stays_for_another_try(panel, temp):
    panel._paste_files()
    panel._send_staged_files()
    panel._service.sent[-1].future.set_exception(RuntimeError("x"))
    assert len(temp.files()) == 1 and panel._pasted_on_the_way == {}


@pytest.mark.parametrize("why", ["recording", "not allowed"])
def test_a_picture_that_cannot_be_sent_leaves_no_file(panel, temp, why):
    if why == "recording":
        panel._voice_pending.return_value = True
    else:
        panel._current_chat = replace(PRIVATE, can_send_documents=True)
    assert panel._paste_files()
    assert temp.files() == [] and panel._staged_files == []
    panel.main_window.output.assert_called_once()


def test_a_picture_that_cannot_be_saved_says_so(panel, temp, monkeypatch):
    temp.Bitmap.SaveFile = lambda self, path, kind: False
    assert panel._paste_files()
    assert temp.files() == [] and panel._staged_files == []
    panel._set_status.assert_called_once_with("telegram_action_failed")


def test_only_old_pictures_of_ours_are_cleared(temp):
    for name in ("winzapp-paste-old.png", "winzapp-paste-new.png", "winzapp-other.png", "mine.png"):
        (temp.folder / name).write_bytes(b"x")
        if "new" not in name:
            os.utime(temp.folder / name, (1, 1))
    pasted_pictures.discard_old()
    assert sorted(temp.files()) == ["mine.png", "winzapp-other.png", "winzapp-paste-new.png"]
    pasted_pictures.discard(str(temp.folder / "mine.png"))
    pasted_pictures.discard(str(temp.folder.parent / "winzapp-paste-elsewhere.png"))
    assert "mine.png" in temp.files()


# --- Sending -----------------------------------------------------------------

def sent(panel):
    return [(getattr(item, "text", None) or item.file, getattr(item, "caption", ""), item.reply_to)
            for item in panel._service.sent]


def test_files_go_one_by_one_in_order_with_the_caption_and_the_reply_on_the_first(panel):
    panel.send(PHOTO, SONG, TEXT, caption="Z wczoraj")
    assert sent(panel) == [("a.png", "Z wczoraj", 77)]  # The next waits until Telegram took this one.
    assert panel._staged_files == []
    panel._caption_field.ChangeValue.assert_called_once_with("")
    panel._show_staged_files.assert_called_once_with(panel.composer)
    panel._service.accept_all()
    assert sent(panel) == [("a.png", "Z wczoraj", 77), ("b.mp3", "", None), ("c.txt", "", None)]
    assert [item.kind for item in panel._service.sent] == ["messagePhoto", "messageAudio", DOCUMENT]
    assert panel._reply_to is None
    panel.main_window.output.assert_not_called()


def test_the_reply_is_taken_once_telegram_accepted_the_file(panel):
    panel.send(TEXT)
    assert panel._reply_to == 77
    panel._service.accept_all()
    assert panel._reply_to is None
    panel.reply_status.SetLabel.assert_called_once_with("")


def test_a_file_accepted_after_leaving_the_chat_takes_the_reply_out_of_its_draft(panel):
    panel.send(TEXT)
    other = ChatKey("telegram", "test", 11)
    panel._current_chat, panel._reply_to = replace(PRIVATE, key=other), 5
    panel._drafts = {KEY: ("Zaczęte", 77), other: ("Inne", 77)}
    panel._service.accept_all()
    assert panel._drafts == {KEY: ("Zaczęte", None), other: ("Inne", 77)}
    assert panel._reply_to == 5  # The reply begun in the other chat.
    panel._drafts = {KEY: ("", 77)}
    panel._clear_sent_reply(KEY, 77)
    assert panel._drafts == {}


def test_another_reply_begun_before_the_file_was_accepted_stays(panel):
    panel.send(TEXT)
    panel._reply_to = 78
    panel._service.accept_all()
    assert panel._reply_to == 78


@pytest.mark.parametrize("failure", ["refused", "failed", "missing"])
def test_a_file_that_did_not_go_is_named_and_its_reply_and_caption_kept(panel, failure):
    if failure == "missing":
        panel._service.send_file = Mock(side_effect=ValueError)
    panel.composer.GetValue.return_value = "Zaczęte"
    panel.send(TEXT, SONG, caption="Podpis")
    if failure == "refused":
        panel._service.sent[-1].future.set_exception(RuntimeError("x"))
    elif failure == "failed":
        panel._service.sent[-1].future.set_result({"id": 1, "sending_state": {"@type": SENDING_FAILED}})
    panel.main_window.output.assert_called_once_with("not sent: c.txt, b.mp3")
    assert panel._reply_to == 77
    panel.reply_status.SetLabel.assert_not_called()
    panel.composer.ChangeValue.assert_called_once_with("Zaczęte\nPodpis")


def test_only_the_files_that_did_not_go_are_named(panel):
    panel.send(PHOTO, SONG, TEXT, caption="Podpis")
    panel._service.sent[0].future.set_result({"id": 1})
    panel._service.sent[1].future.set_exception(RuntimeError("x"))
    assert len(panel._service.sent) == 2
    panel.main_window.output.assert_called_once_with("not sent: b.mp3, c.txt")
    assert panel._reply_to is None
    panel.composer.ChangeValue.assert_not_called()  # The caption went with the first.


def test_after_leaving_the_chat_the_caption_not_sent_waits_in_its_draft(panel):
    panel.send(TEXT, caption="Podpis")
    panel._current_chat = replace(PRIVATE, key=ChatKey("telegram", "test", 11))
    panel._service.sent[-1].future.set_exception(RuntimeError("x"))
    assert panel._drafts == {KEY: ("Podpis", 77)}
    panel.composer.ChangeValue.assert_not_called()


@pytest.mark.parametrize("where", ["another chat", "another messenger", "another program"])
def test_a_file_that_did_not_go_out_of_sight_is_announced_with_its_chat(panel, where):
    panel.send(TEXT, SONG)
    if where == "another chat":
        panel._current_chat = replace(PRIVATE, key=ChatKey("telegram", "test", 11))
    elif where == "another messenger":
        panel.IsShownOnScreen.return_value = False
    else:
        panel_attachments.window_in_front.return_value = False
    panel._set_status.reset_mock()
    panel._service.sent[-1].future.set_exception(RuntimeError("x"))
    panel._message_notices.not_sent.assert_called_once_with(KEY, "c.txt, b.mp3")
    panel.main_window.output.assert_not_called()
    assert panel._set_status.called == (where != "another chat")


@pytest.mark.parametrize("left", [True, False])
def test_a_caption_not_sent_is_added_to_what_was_begun_meanwhile(panel, left):
    panel.send(TEXT, caption="Podpis")
    if left:
        panel._current_chat = replace(PRIVATE, key=ChatKey("telegram", "test", 11))
        panel._drafts = {KEY: ("@Ala tak", 5)}
        panel._mention_drafts = {KEY: ("@Ala tak", ("span",))}
    else:
        panel.caption, panel._staged_files = "Drugi", [SONG]
        panel._caption_field.ChangeValue.reset_mock()
    panel._service.sent[-1].future.set_exception(RuntimeError("x"))
    if left:
        assert panel._drafts == {KEY: ("@Ala tak\nPodpis", 5)}
        assert panel._mention_drafts == {KEY: ("@Ala tak\nPodpis", ("span",))}
    else:
        panel._caption_field.ChangeValue.assert_called_once_with("Drugi\nPodpis")
        assert panel._staged_files == [SONG]


def test_a_caption_too_long_goes_as_text_before_the_files(panel):
    panel.send(PHOTO, TEXT, caption="Podpis dłuższy niż limit")
    panel.main_window.output.assert_called_once_with("telegram_caption_sent_separately")
    panel._service.accept_all()
    assert sent(panel) == [("Podpis dłuższy niż", "", 77), ("limit", "", None), ("a.png", "", 77), ("c.txt", "", None)]
    assert panel._reply_to is None


def test_the_part_of_a_long_caption_that_did_not_go_stays(panel):
    panel.send(TEXT, caption="Podpis dłuższy niż limit")
    panel._service.sent[0].future.set_result({"id": 1})
    panel._service.sent[1].future.set_exception(RuntimeError("x"))
    panel.main_window.output.assert_called_with("not sent: c.txt")
    panel.composer.ChangeValue.assert_called_once()
    assert panel.composer.ChangeValue.call_args.args[0].endswith("limit")


def test_slow_mode_lets_one_file_go_and_keeps_the_rest_from_failing(panel):
    panel._service.slow_mode_delay.return_value = 30
    panel.send(PHOTO, TEXT, caption="Podpis")
    assert panel._service.sent == [] and panel._staged_files == [PHOTO, TEXT]
    panel.send(TEXT, caption="Podpis dłuższy niż limit")  # It would need a message of its own.
    assert panel._service.sent == [] and panel._staged_files == [TEXT]
    assert wx.MessageBox.call_count == 2
    panel.send(TEXT, caption="Podpis")
    assert sent(panel) == [("c.txt", "Podpis", 77)]


def test_rights_lost_while_the_files_waited_are_said_and_nothing_goes(panel):
    panel._current_chat = replace(PRIVATE, can_send_documents=True)
    panel.send(TEXT, PHOTO)
    assert panel._service.sent == [] and panel._staged_files == [TEXT, PHOTO]
    panel.main_window.output.assert_called_once_with("not allowed: a.png")


def test_the_answer_of_a_session_that_ended_changes_nothing_but_is_said(panel):
    panel.send(TEXT, caption="Podpis")
    service, panel._service = panel._service, FakeService()
    service.sent[-1].future.set_exception(RuntimeError("x"))
    panel.main_window.output.assert_called_once_with("not sent: c.txt")
    panel.composer.ChangeValue.assert_not_called()


# --- The real panel ----------------------------------------------------------

@pytest.fixture
def telegram(wx_app):
    from ui.telegram_panel import TelegramPanel

    frame = hidden_frame()
    frame.settings = {"general": {"language": "en-US"}}
    frame.i18n = I18n(frame)
    frame.account_id, frame.output = "account", Mock()
    panel = TelegramPanel(frame, frame, (1, "hash"))
    service = panel._service = Mock(authorization_state="authorizationStateReady", options={})
    service.send_file.return_value = Future()
    service.slow_mode_delay.return_value = 0
    panel._current_chat = replace(EVERYTHING, can_send_voice=True)
    panel._show_pane("messages", focus=False)
    yield panel
    panel._service = None
    destroy_now(frame)


def press(button):
    event = wx.CommandEvent(wx.wxEVT_BUTTON, button.GetId())
    event.SetEventObject(button)
    button.GetEventHandler().ProcessEvent(event)


@pytest.mark.wxgui
def test_the_panel_stands_in_for_the_message_field_until_the_files_are_sent(telegram, tmp_path, monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = telegram
    panel.composer.ChangeValue("Opis")
    files = [(picture(tmp_path / "a.png"), "image"), (recording(tmp_path / "R&B.wav"), "audio")]
    panel._stage_files(files)
    assert panel._attachment_panel.IsShown() and not panel.composer.IsShown()
    for name in ("attach", "record"):
        assert not panel._action_buttons[name].IsShown(), name
    assert not panel.send_button.IsShown()
    assert panel._caption_field.GetValue() == "Opis" and panel.composer.GetValue() == ""
    removing = panel._staged_list.GetChildren()
    assert [button.GetLabelText() for button in removing] == ["Remove attachment a.png", "Remove attachment R&B.wav"]
    assert panel._writing_field() is panel._caption_field
    assert panel._find_action_for_key("messages", (0, wx.WXK_ESCAPE)) == "cancel_attachments"
    assert panel._find_action_for_key("messages", (2, ord("W"))) == "back"
    assert panel._find_action_for_key("messages", (2, ord("R"))) is None
    press(removing[0])
    assert [file.name for file in panel._staged_files] == ["R&B.wav"]
    panel._send_staged_files()
    (key, file, caption), _ = panel._service.send_file.call_args
    assert (key, file.name, file.kind, caption) == (KEY, "R&B.wav", "messageAudio", "Opis")
    assert not panel._attachment_panel.IsShown() and panel.composer.IsShown()
    assert panel._action_buttons["attach"].IsShown()
    assert panel._find_action_for_key("messages", (0, wx.WXK_ESCAPE)) == "back"


@pytest.mark.wxgui
@pytest.mark.parametrize("leave", ["_cancel_attachments", "remove", "_close_current_chat", "_release_ui_resources"])
def test_backing_out_sends_nothing_and_keeps_what_was_typed(telegram, tmp_path, monkeypatch, leave):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    panel = telegram
    panel._stage_files([(recording(tmp_path / "b.wav"), "audio")])
    panel._caption_field.ChangeValue("Opis")
    if leave == "remove":
        press(panel._staged_list.GetChildren()[0])
    else:
        getattr(panel, leave)()
    assert panel._staged_files == [] and not panel._attachment_panel.IsShown() and panel.composer.IsShown()
    panel._service.send_file.assert_not_called()
    if leave == "_close_current_chat":
        assert panel._drafts[KEY][0] == "Opis"
        # Only a text waits there now, so it must be known that the file does not.
        panel.main_window.output.assert_called_once_with(panel.i18n.t("telegram_files_not_sent").format(names="b.wav"))
    else:
        panel.main_window.output.assert_not_called()
        assert panel.composer.GetValue() == "Opis" and panel._caption_field.GetValue() == ""


@pytest.mark.wxgui
@pytest.mark.parametrize("how", ["_cancel_attachments", "remove", "_close_current_chat"])
def test_backing_out_removes_a_pasted_picture(telegram, temp, monkeypatch, how):
    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    telegram._paste_files()
    telegram._paste_files()
    assert len(temp.files()) == 2
    if how == "remove":
        press(telegram._staged_list.GetChildren()[0])
        assert temp.files() == [telegram._staged_files[0].name]
        press(telegram._staged_list.GetChildren()[0])
    else:
        getattr(telegram, how)()
    assert temp.files() == []


@pytest.mark.wxgui
def test_commands_that_write_use_the_caption_or_say_why_not(telegram, tmp_path, monkeypatch):
    panel = telegram
    focused = Mock()
    for field in (panel.composer, panel._caption_field):
        monkeypatch.setattr(field, "SetFocus", lambda field=field: focused(field))
    panel.composer.ChangeValue("@Ann hej")
    panel._set_mention_draft(KEY, "@Ann hej", (Mention(0, 4, 1),))
    panel._stage_files([(recording(tmp_path / "b.wav"), "audio")])
    focused.reset_mock()
    panel._remove_telegram_mention(0)
    focused.assert_called_once_with(panel._caption_field)
    panel._caption_field.ChangeValue("Opis")
    panel._start_inline_query(Mock(), "kot")
    assert panel._caption_field.GetValue() == "Opis"
    panel.main_window.output.assert_called_once_with(panel.i18n.t("telegram_files_waiting"), interrupt=True)


@pytest.mark.wxgui
def test_emoji_is_the_first_button_after_the_field(telegram):
    telegram.composer.ChangeValue("Hi")
    telegram._refresh_action_buttons()
    stops = [child for child in telegram.messages_pane.GetChildren()
             if child.IsShown() and child.IsThisEnabled() and child.AcceptsFocusFromKeyboard()]
    emoji, start = telegram._action_buttons["emoji"], stops.index(telegram.composer)
    assert stops[start:start + 4] == [telegram.composer, emoji, telegram.send_button,
                                      telegram._action_buttons["attach"]]
    assert emoji.GetAccessible().GetKeyboardShortcut(0) == (wx.ACC_OK, "Ctrl+.")


@pytest.mark.wxgui
def test_the_panel_s_labels_follow_the_language(telegram, tmp_path):
    telegram._stage_files([(recording(tmp_path / "b.wav"), "audio")])
    telegram.main_window.settings["general"]["language"] = "pl"
    telegram.i18n.get_language()
    telegram._refresh_attachment_labels()
    t = telegram.i18n.t
    assert telegram._caption_label.GetLabel() == t("attachment_caption_hint")
    assert telegram._send_files_button.GetLabel() == t("send_attachment")
    assert [button.GetLabelText() for button in telegram._staged_list.GetChildren()] == [
        f"{t('remove_attachment')} b.wav"]
