"""Ctrl+Shift+I on a Telegram message: WhatsApp's AI item and window.

The panel, its lists, the service, WhatsApp's AI window and the store are the
real ones (hidden); the provider, the media and the request thread are
stand-ins, so nothing leaves the machine and the window's answer is there
before the key returns. The window is never shown: its modal loop is
recorded instead.
"""

from types import SimpleNamespace

import pytest
import wx

from core.ai_media.errors import DescriptionError
from core.transcription import stored
from telegram import ai_messages, panel_ai_media
from telegram.list_rows import focus_row
from telegram.models import message_from_td
from telegram.transcriptions import TelegramTranscriptions
from tests.test_telegram_local_transcription import KEY, Service
from tests.test_telegram_selection import STRINGS, menu_of, names, start  # noqa: F401
from ui.dialogs import ai_result_dialog

ANNA = 20
CTRL_SHIFT_I = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("I"))
DESCRIPTION = "A red bicycle against a white wall."


def raw(message_id, content, chat_id=ANNA, **fields):
    return {"id": message_id, "chat_id": chat_id, "date": 1_700_000_000 + message_id, "can_be_saved": True,
            "sender_id": {"@type": "messageSenderUser", "user_id": chat_id}, "content": content, **fields}


def photo(message_id, **fields):
    return raw(message_id, {"@type": "messagePhoto", "photo": {"sizes": [{"photo": {"id": 9}}]},
                            "caption": {"text": ""}}, **fields)


def sticker(message_id, kind="stickerFormatWebp"):
    return raw(message_id, {"@type": "messageSticker", "sticker": {
        "emoji": "\U0001F642", "format": {"@type": kind}, "sticker": {"id": 11}}})


def voice(message_id):
    return raw(message_id, {"@type": "messageVoiceNote", "voice_note": {
        "duration": 4, "mime_type": "audio/ogg", "voice": {"id": 7}}})


def document(message_id, mime):
    return raw(message_id, {"@type": "messageDocument", "document": {
        "mime_type": mime, "file_name": "file", "document": {"id": 8}}})


def text(message_id):
    return raw(message_id, {"@type": "messageText", "text": {"text": "Hello"}})


class Settings:
    """WinZapp's install-wide settings as the AI code reads them."""

    def __init__(self, **ai_media):
        self.values = {"ai_media": {"enabled": True, "order": ["gemini"], "consented": ["gemini"], **ai_media}}

    def get(self, key, default=None):
        return self.values.get(key, default)

    get_snapshot = get

    def update(self, key, change):
        self.values[key] = change(self.values.get(key))
        return self.values[key]


@pytest.fixture
def ai(monkeypatch):
    """The provider: what it answers (*answer*, or *error*), what it was
    sent, whether consent is asked (*consent*), and the window's modal loop."""
    ai = SimpleNamespace(answer=DESCRIPTION, error=None, sent=[], loaded=[], windows=[], consent=None,
                         during=lambda: None)
    keys = SimpleNamespace(saved=lambda: {"gemini"}, get=lambda provider: "key")
    monkeypatch.setattr(panel_ai_media, "CredentialStore", lambda _folder: keys)
    monkeypatch.setattr(ai_result_dialog, "CredentialStore", lambda _folder: keys)

    def loader(panel, message, kind):
        def load(operation):
            ai.loaded.append((message.message_id, kind))
            return b"media"
        return load

    monkeypatch.setattr(panel_ai_media, "media_loader", loader)
    monkeypatch.setattr(ai_result_dialog, "prepare_media", lambda kind, data, mime, profile: (kind, data, mime))

    def run_chain(operation, providers, models, key_for, media, history, question, instructions, profile):
        ai.sent.append(media)
        ai.during()
        if ai.error:
            raise DescriptionError(ai.error)
        return ai.answer, providers[0]

    monkeypatch.setattr(ai_result_dialog, "run_chain", run_chain)

    def submit(work, complete):
        try:
            result, error = work(), None
        except DescriptionError as exc:
            result, error = None, exc.key
        complete(result, error)

    monkeypatch.setattr(ai_result_dialog, "submit", submit)

    def ask_consent(*args, **kwargs):
        ai.windows.append("consent")
        return bool(ai.consent)

    monkeypatch.setattr(ai_result_dialog, "ask_consent", ask_consent)

    def show_modal(dialog, show=None):
        ai.windows.append(SimpleNamespace(title=dialog.GetTitle(), result=dialog.result.GetValue(),
                                          status=dialog.status.GetValue(), dialog=dialog))
        ai.on_show(dialog)
        return wx.ID_CANCEL

    ai.on_show = lambda dialog: None
    monkeypatch.setattr(panel_ai_media, "show_modal", show_modal)
    return ai


@pytest.fixture
def anna(start, tmp_path, ai):
    telegram = start()
    telegram.window.key = KEY
    telegram.window._app_settings = telegram.app = Settings()
    telegram.window._telegram_transcriptions = telegram.store = TelegramTranscriptions(tmp_path, KEY)
    telegram.add_chat(ANNA, "Anna")
    telegram.ai = ai
    return telegram


def show(telegram, *messages):
    telegram.open(*messages, chat_id=ANNA)
    telegram.said()
    telegram.answer_rights()


def window(telegram):
    [opened] = [item for item in telegram.ai.windows if not isinstance(item, str)]
    return opened


# ── The item ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(("message", "label"), [
    (photo(1), "ai_describe_image_menu"),
    (voice(1), "ai_transcribe_audio_menu"),
    (raw(1, {"@type": "messageVideo", "video": {"duration": 4, "mime_type": "video/mp4", "video": {"id": 7}}}),
     "ai_describe_video_menu"),
    (raw(1, {"@type": "messageAnimation", "animation": {"duration": 3, "mime_type": "video/mp4",
                                                         "animation": {"id": 7}}}), "ai_describe_video_menu"),
    (document(1, "application/pdf"), "ai_pdf_accessible_menu"),
    (sticker(1), "ai_describe_sticker_menu"),
])
def test_the_menu_names_the_ai_action_of_the_kind_as_whatsapp_with_ctrl_shift_i(anna, monkeypatch, message, label):
    show(anna, message)

    entries = menu_of(anna, "messages", monkeypatch)

    assert f"{STRINGS[label]} (Ctrl+Shift+I)" in entries


@pytest.mark.parametrize("message", [text(1), sticker(1, "stickerFormatTgs"), document(1, "text/plain")])
def test_nothing_to_describe_has_no_item_and_the_key_says_so(anna, monkeypatch, message):
    show(anna, message)

    assert not any(STRINGS[key] in names(menu_of(anna, "messages", monkeypatch)) for key in (
        "ai_describe_image_menu", "ai_describe_sticker_menu", "ai_transcribe_audio_menu", "ai_pdf_accessible_menu"))
    assert anna.press(CTRL_SHIFT_I)
    assert anna.said() == [STRINGS["telegram_command_unavailable_here"]] and anna.ai.windows == []


def test_with_online_ai_off_there_is_no_item_and_the_key_says_why_as_in_whatsapp(anna, monkeypatch):
    anna.app.values["ai_media"]["enabled"] = False
    show(anna, photo(1))

    assert STRINGS["ai_describe_image_menu"] not in names(menu_of(anna, "messages", monkeypatch))
    anna.press(CTRL_SHIFT_I)
    assert anna.said() == [STRINGS["ai_disabled"]] and anna.ai.windows == []


# ── The window ──────────────────────────────────────────────────────────────


def test_ctrl_shift_i_describes_the_photo_in_whatsapps_window_and_comes_back_to_it(anna):
    show(anna, text(1), photo(2), text(3))
    focus_row(anna.panel.messages_list, 1)

    assert anna.press(CTRL_SHIFT_I)

    opened = window(anna)
    assert opened.title == STRINGS["ai_result_description_title"]
    assert DESCRIPTION in opened.result
    assert anna.ai.loaded == [(2, "image")] and anna.ai.sent == [("image", b"media", "image/jpeg")]
    assert anna.panel._ai_dialog is None and anna.index() == 1


def test_a_provider_failure_is_said_in_the_window(anna):
    anna.ai.error = "quota"
    show(anna, photo(1))

    anna.press(CTRL_SHIFT_I)

    assert window(anna).status == STRINGS["ai_error_quota"]
    assert STRINGS["ai_error_quota"] in anna.said()


def test_refusing_consent_sends_nothing_and_closes_the_window(anna):
    anna.app.values["ai_media"]["consented"] = []
    anna.ai.consent = False
    show(anna, photo(1))

    anna.press(CTRL_SHIFT_I)

    assert anna.ai.windows[0] == "consent"
    assert anna.ai.sent == [] and anna.ai.loaded == []
    assert window(anna).result == ""


def test_where_telegram_protects_the_chat_the_item_stays_and_says_why_and_nothing_is_sent(anna, monkeypatch):
    anna.add_chat(ANNA, "Anna", has_protected_content=True)
    show(anna, photo(1))

    assert STRINGS["ai_describe_image_menu"] in names(menu_of(anna, "messages", monkeypatch))
    anna.press(CTRL_SHIFT_I)

    assert anna.said() == [STRINGS["telegram_ai_protected"]]
    assert anna.ai.windows == [] and anna.ai.loaded == [] and anna.ai.sent == []


def test_a_message_telegram_will_not_let_be_saved_is_refused_too(anna):
    show(anna, photo(1, can_be_saved=False))

    anna.press(CTRL_SHIFT_I)

    assert anna.said() == [STRINGS["telegram_ai_protected"]] and anna.ai.windows == []


def test_an_answer_after_the_person_was_blocked_is_neither_shown_nor_said(anna):
    show(anna, photo(1))
    anna.ai.during = lambda: anna.service.process(
        {"@type": "updateChatBlockList", "chat_id": ANNA, "block_list": {"@type": "blockListMain"}})

    anna.press(CTRL_SHIFT_I)

    assert window(anna).result == "" and DESCRIPTION not in " ".join(anna.said())


def test_an_answer_after_signing_out_is_neither_shown_nor_said(anna):
    show(anna, photo(1))

    def sign_out():
        anna.service.authorization_state = "authorizationStateLoggingOut"
    anna.ai.during = sign_out

    anna.press(CTRL_SHIFT_I)

    assert window(anna).result == "" and DESCRIPTION not in " ".join(anna.said())


def test_put_in_the_line_keeps_the_description_in_telegrams_store_and_the_row_says_it(anna):
    show(anna, photo(1))
    anna.ai.on_show = lambda dialog: dialog._put_in_line()

    anna.press(CTRL_SHIFT_I)

    message = message_from_td(photo(1), "account")
    value = stored.saved_transcription({stored.TRANSCRIPTION_KEY: anna.store.get(message)}, ("auto", "auto"))
    assert value["text"] == DESCRIPTION and stored.is_inline(value) and value["kind"] == stored.DESCRIPTION_KIND
    assert f"{STRINGS['description_row_label']}: {DESCRIPTION}" in anna.labels()[0]
    assert STRINGS["description_inline_spoken"].format(text=DESCRIPTION) in anna.said()


def test_closing_winzapp_or_hiding_it_closes_the_window(anna):
    show(anna, photo(1))
    closed = []

    def close_from_outside(dialog):
        dialog._close = lambda event=None: closed.append(dialog)
        anna.panel.close_ai_media()
        anna.panel.close_ai_media(locked_only=True)  # the vault holds no Telegram chat

    anna.ai.on_show = close_from_outside

    anna.press(CTRL_SHIFT_I)

    assert len(closed) == 1


def test_the_message_deleted_for_good_takes_its_window(anna):
    show(anna, photo(1))
    closed = []

    def delete(dialog):
        dialog._close = lambda event=None: closed.append(dialog)
        panel_ai_media.close_ai_of_deleted(anna.panel, {"chat_id": ANNA, "message_ids": [2], "is_permanent": True})
        panel_ai_media.close_ai_of_deleted(anna.panel, {"chat_id": ANNA, "message_ids": [1], "is_permanent": True,
                                         "from_cache": True})
        panel_ai_media.close_ai_of_deleted(anna.panel, {"chat_id": ANNA, "message_ids": [1], "is_permanent": True})

    anna.ai.on_show = delete

    anna.press(CTRL_SHIFT_I)

    assert len(closed) == 1


# ── The media from TDLib ────────────────────────────────────────────────────


class Operation:
    def __init__(self):
        self.cancelled = SimpleNamespace(is_set=lambda: False)

    def check(self):
        pass


def downloaded(path, size):
    return {"@type": "file", "id": 9, "size": size, "expected_size": size,
            "local": {"path": str(path), "is_downloading_completed": True}}


def loader_panel(service):
    return SimpleNamespace(_service=service, _download_progress={}, _connection_lost=False,
                           _playback=None, _viewing_file=None)


def test_the_loader_reads_the_file_tdlib_has(tmp_path):
    path = tmp_path / "photo.jpg"
    path.write_bytes(b"jpeg bytes")
    service = Service()
    service.file = downloaded(path, 10)
    message = message_from_td(photo(1), "account")

    data = ai_messages.media_loader(loader_panel(service), message, "image")(Operation())

    assert data == b"jpeg bytes" and service.asked("getFile")


def test_a_file_over_the_kinds_limit_is_not_even_downloaded(tmp_path):
    service = Service()
    service.file = {"@type": "file", "id": 9, "size": 0, "expected_size": 25 * 1024 * 1024,
                    "local": {"path": "", "is_downloading_completed": False}}
    message = message_from_td(photo(1), "account")

    with pytest.raises(DescriptionError) as raised:
        ai_messages.media_loader(loader_panel(service), message, "image")(Operation())

    assert raised.value.key == "ai_error_media_size" and not service.download_file.called


def test_a_still_stickers_picture_is_loaded_from_its_own_file(tmp_path):
    path = tmp_path / "sticker.webp"
    path.write_bytes(b"webp")
    service = Service()
    service.file = downloaded(path, 4)
    message = message_from_td(sticker(1), "account")

    assert message.file_id is None and message.sticker_file_id == 11
    assert ai_messages.media_loader(loader_panel(service), message, "sticker")(Operation()) == b"webp"
    assert service.asked("getFile")[0]["file_id"] == 11


def test_signed_out_meanwhile_nothing_is_loaded():
    service = Service()
    panel = loader_panel(service)
    load = ai_messages.media_loader(panel, message_from_td(photo(1), "account"), "image")
    panel._service = None

    with pytest.raises(DescriptionError):
        load(Operation())
    assert service.requests == []


def test_whatsapps_shape_of_a_telegram_message():
    shaped = ai_messages.shaped(message_from_td(photo(5), "account"))
    assert shaped["messageType"] == "imageMessage"
    assert shaped["key"] == {"remoteJid": "telegram:account:20", "id": "5", "fromMe": False}
    assert shaped["message"]["imageMessage"]["mimetype"] == "image/jpeg"
    assert ai_messages.shaped(message_from_td(text(6), "account"))["message"] == {"conversation": "Hello"}


# ── Where WhatsApp has it, and what it reads ────────────────────────────────

ALT_SHIFT_DELETE = (wx.ACCEL_ALT | wx.ACCEL_SHIFT, wx.WXK_DELETE)


def test_the_item_comes_before_alt_shift_n_and_the_transcription_items_as_in_whatsapp(anna, monkeypatch):
    show(anna, voice(1))

    entries = [entry for entry in menu_of(anna, "messages", monkeypatch) if isinstance(entry, str)]

    ai_item = entries.index(f"{STRINGS['ai_transcribe_audio_menu']} (Ctrl+Shift+I)")
    assert ai_item < min(index for index, entry in enumerate(entries)
                         if entry.endswith(("(Alt+Shift+N)", "(Alt+Shift+T)")))


@pytest.mark.parametrize(("message", "label"), [(photo(1), "ai_describe_image_menu"),
                                                (voice(1), "ai_transcribe_audio_menu")])
def test_the_key_list_names_the_action_of_the_kind_also_while_online_ai_is_off(anna, message, label):
    anna.app.values["ai_media"]["enabled"] = False
    show(anna, message)

    assert f"{STRINGS[label]} (Ctrl+Shift+I)" in anna.panel.telegram_help_lines("messages")


def test_the_button_beside_the_messages_is_whatsapps_describe_button(anna):
    show(anna, text(1), photo(2))
    button = anna.panel._action_buttons["ai_button"]

    assert button.IsShown() and button.GetLabel() == STRINGS["ai_describe_image_menu"]
    anna.panel._run_action("messages", "ai_button")  # What pressing it runs.
    assert DESCRIPTION in window(anna).result
    focus_row(anna.panel.messages_list, 0)
    assert not button.IsShown()
    # Not a second line in the key list beside the item's.
    assert sum(line.startswith(STRINGS["ai_describe_image_menu"])
               for line in anna.panel.telegram_help_lines("messages")) <= 1


def test_settings_can_leave_the_button_out_and_the_item_stays(anna, monkeypatch):
    anna.app.values["ai_media"]["hide_action_button"] = True
    show(anna, photo(1))

    assert not anna.panel._action_buttons["ai_button"].IsShown()
    assert STRINGS["ai_describe_image_menu"] in names(menu_of(anna, "messages", monkeypatch))


def test_settings_turning_online_ai_off_take_the_button_away_at_once(anna):
    show(anna, text(1), photo(2))
    button = anna.panel._action_buttons["ai_button"]
    assert button.IsShown()

    anna.app.values["ai_media"]["enabled"] = False
    anna.panel.resume_automatic_translation()  # What applying Settings runs on this panel.

    assert not button.IsShown()
    anna.panel._run_action("messages", "ai_button")  # Pressed a moment before.
    assert anna.said() == [STRINGS["ai_disabled"]] and anna.ai.windows == []


def test_settings_leaving_the_button_out_take_it_away_at_once(anna):
    show(anna, photo(1))
    anna.app.values["ai_media"]["hide_action_button"] = True

    anna.panel.resume_automatic_translation()

    assert not anna.panel._action_buttons["ai_button"].IsShown()


def test_settings_and_keys_are_read_once_per_focused_message_not_on_every_key(anna, monkeypatch):
    show(anna, text(1), photo(2))
    reads = []
    values = anna.app.values

    def get(self, key, default=None):
        reads.append(key)
        return values.get(key, default)

    monkeypatch.setattr(Settings, "get", get)
    monkeypatch.setattr(Settings, "get_snapshot", get)
    monkeypatch.setattr(panel_ai_media, "CredentialStore",
                        lambda _folder: reads.append("keys") or SimpleNamespace(saved=lambda: {"gemini"}))

    for _ in range(3):
        anna.panel._actions("messages")  # What every key press asks for.
    assert reads == []
    focus_row(anna.panel.messages_list, 0)
    assert "keys" in reads and "ai_media" in reads
    reads.clear()
    menu_of(anna, "messages", monkeypatch)  # A menu reads them again, as WhatsApp's.
    assert "ai_media" in reads


def test_alt_shift_delete_deletes_a_photos_kept_description_as_in_whatsapp(anna, monkeypatch):
    show(anna, photo(1))
    anna.ai.on_show = lambda dialog: dialog._put_in_line()
    anna.press(CTRL_SHIFT_I)
    questions = []
    monkeypatch.setattr(wx, "MessageDialog", lambda _parent, question, title, style: questions.append(style) or
                        SimpleNamespace(ShowModal=lambda: wx.ID_YES, Destroy=lambda: None))
    anna.said()

    assert STRINGS["transcription_delete"] in names(menu_of(anna, "messages", monkeypatch))
    anna.press(ALT_SHIFT_DELETE)

    assert len(questions) == 1 and questions[0] & wx.NO_DEFAULT
    assert STRINGS["transcription_deleted"] in anna.said()
    assert DESCRIPTION not in anna.labels()[0]
    anna.press(ALT_SHIFT_DELETE)
    assert anna.said() == [STRINGS["transcription_none_to_delete"]] and len(questions) == 1


def with_file(content, unique):
    """*content* (photo() or sticker()'s) whose file Telegram knows as *unique*."""
    if content["@type"] == "messagePhoto":
        content["photo"]["sizes"][-1]["photo"]["remote"] = {"unique_id": unique}
    else:
        content["sticker"]["sticker"]["remote"] = {"unique_id": unique}
    return content


def test_a_photo_replaced_by_an_edit_does_not_carry_the_old_description(anna):
    first = photo(1)
    with_file(first["content"], "first")
    show(anna, first)
    anna.ai.on_show = lambda dialog: dialog._put_in_line()
    anna.press(CTRL_SHIFT_I)
    assert DESCRIPTION in anna.labels()[0]

    edited = photo(1)
    with_file(edited["content"], "second")
    anna.show_messages(edited)

    assert DESCRIPTION not in anna.labels()[0]
    still = sticker(2)
    with_file(still["content"], "sticker")
    assert message_from_td(still, "account").file_unique_id == "sticker"


def viewer_of(telegram):
    viewer = wx.Panel(telegram.panel)  # The viewer's stand-in, a window never shown.
    viewer.main_window = telegram.window
    return viewer


def test_from_the_media_viewer_the_window_opens_over_it_and_the_focus_stays_there(anna):
    show(anna, text(1), photo(2))
    message = message_from_td(photo(2), "account")
    viewer, parents = viewer_of(anna), []
    anna.ai.on_show = lambda dialog: parents.append(dialog.GetParent())
    focus_row(anna.panel.messages_list, 0)
    try:
        assert anna.panel._ai_viewer_label(message) == STRINGS["ai_describe_image_menu"]
        anna.panel._on_telegram_ai_action(message=message, parent=viewer)
        assert parents == [viewer] and DESCRIPTION in window(anna).result
        assert anna.index() == 0  # Not taken back to the photo under the viewer.
        anna.app.values["ai_media"]["enabled"] = False
        assert anna.panel._ai_viewer_label(message) == ""
    finally:
        viewer.Destroy()


def test_from_the_media_viewer_a_protected_chat_sends_nothing_and_says_why(anna):
    anna.add_chat(ANNA, "Anna", has_protected_content=True)
    show(anna, photo(1))
    viewer = viewer_of(anna)
    try:
        anna.panel._on_telegram_ai_action(message=message_from_td(photo(1), "account"), parent=viewer)
    finally:
        viewer.Destroy()

    assert anna.said() == [STRINGS["telegram_ai_protected"]] and anna.ai.windows == []
