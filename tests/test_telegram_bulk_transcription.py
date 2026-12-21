"""Transcribing the selected Telegram messages at once, as WhatsApp's are.

The panel, its lists, the service and the store are the real ones (hidden),
and so is WhatsApp's bulk code; only the run itself is a stand-in that
finishes at once (with what the test makes happen while it "runs"), the
worker runs in place, and the windows and questions are recorded, never shown.
"""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, call

import pytest
import wx

from core.message_copy_format import format_copied_message
from core.transcription import errors, message_run, stored
from main_window.auto_transcription import AutoTranscriptionMixin
from telegram import panel_bulk_messages, panel_bulk_transcription, transcriptions
from telegram.block_list import BLOCK_LIST
from telegram.models import message_from_td
from telegram.service import TelegramEvent
from telegram.transcriptions import TelegramTranscriptions
from tests.test_telegram_local_transcription import KEY, raw, result
from tests.test_telegram_selection import BULK, SELECT_ALL, STRINGS, menu_of, names, raw_message, start  # noqa: F401
from ui.dialogs import transcription_result

ANNA, BASIA = 20, 30
ALT_SHIFT = wx.ACCEL_ALT | wx.ACCEL_SHIFT
TRANSCRIBE, INLINE, DELETE_TEXTS = (BULK, ord("T")), (BULK, ord("N")), (BULK, wx.WXK_DELETE)


def voice(message_id, kind="messageVoiceNote", chat_id=ANNA, **fields):
    return raw(kind, message_id, chat_id, date=1_700_000_000 + message_id, **fields)


def text(message_id, chat_id=ANNA):
    return raw("messageText", message_id, chat_id, date=1_700_000_000 + message_id)


def words(message_id):
    return f"Words of message {message_id}"


def kept_by(model, message_id, *, inline=False):
    """A text of *model*'s, kept as a run keeps it."""
    return stored.with_result(None, stored.record_from_result(
        replace(result(words(message_id)), model_id=model), 1.0, inline=inline))


class Runs:
    """message_run.MessageTranscription: every run finishes at once with
    "Words of message <id>", unless *outcomes* says otherwise; *during* is
    what happens while a message is being transcribed."""

    def __init__(self):
        self.made, self.outcomes, self.during = [], {}, {}
        runs = self

        class Run:
            def __init__(self, msg, *_args, on_finished, **_kwargs):
                self.msg, self._on_finished, self.cancelled, self.resolution = msg, on_finished, False, None
                runs.made.append(int(msg["key"]["id"]))

            def cancel(self):
                self.cancelled = True

            def start(self):
                message_id = int(self.msg["key"]["id"])
                runs.during.pop(message_id, lambda: None)()
                if self.cancelled:
                    self._on_finished(None, errors.TranscriptionError(errors.CANCELLED))
                    return
                self._on_finished(*runs.outcomes.get(message_id, (result(words(message_id)), None)))

            def join(self, _timeout=None):
                pass

        self.Run = Run


@pytest.fixture
def shown(monkeypatch):
    """The questions asked, and the windows opened; *answer* to the
    questions, *insert* in the result window."""
    shown = SimpleNamespace(questions=[], dialogs=[], results=[], read_only=[], answer=True, insert=False)

    def message_box(question, title, style, _parent):
        shown.questions.append((question, title, style))
        return wx.YES if shown.answer else wx.NO

    class Dialog:
        def __init__(self, _parent, question, title, style):
            shown.dialogs.append((question, title, style))

        def ShowModal(self):
            return wx.ID_YES if shown.answer else wx.ID_NO

        def Destroy(self):
            pass

    class Result:
        def __init__(self, _parent, _window, title, text, **kwargs):
            shown.results.append(SimpleNamespace(title=title, text=text, **kwargs))
            self.insert_requested = shown.insert

        def run(self):
            pass

        def Destroy(self):
            pass

    monkeypatch.setattr(wx, "MessageBox", message_box)
    monkeypatch.setattr(wx, "MessageDialog", Dialog)
    monkeypatch.setattr(transcription_result, "TranscriptionResultDialog", Result)
    monkeypatch.setattr(panel_bulk_transcription, "show_message_text",
                        lambda _window, text, **kwargs: shown.read_only.append((text, kwargs)))
    return shown


@pytest.fixture
def runs(monkeypatch):
    runs = Runs()
    monkeypatch.setattr(message_run, "MessageTranscription", runs.Run)
    # The worker in place: what it does is said and stored before the key returns.
    monkeypatch.setattr(panel_bulk_transcription, "start_worker",
                        lambda panel, run: panel._bulk_transcription_worker(run))
    return runs


def signed_in(start, folder, shown, runs, **anna):
    """Anna's and Basia's chats, WinZapp in front, the model "small" selected."""
    telegram = start()
    telegram.settings["transcription"] = {"model": "small"}
    telegram.window.key = KEY
    telegram.window._find_api_ffmpeg = lambda: ""
    telegram.window._telegram_transcriptions = telegram.store = TelegramTranscriptions(folder, KEY)
    telegram.add_chat(ANNA, "Anna", **anna)
    telegram.add_chat(BASIA, "Basia")
    telegram.shown, telegram.runs = shown, runs
    return telegram


@pytest.fixture
def anna(start, tmp_path, shown, runs):
    return signed_in(start, tmp_path, shown, runs)


def show(telegram, *messages, chat_id=ANNA):
    telegram.open(*messages, chat_id=chat_id)
    telegram.said()


def stored_text(telegram, message_id, chat_id=ANNA):
    value = telegram.store.get(message_from_td(voice(message_id, chat_id=chat_id), "account"))
    saved = stored.saved_transcription({stored.TRANSCRIPTION_KEY: value}, stored.selection_from_settings(
        telegram.settings)) if value is not None else None
    return (saved or {}).get("text")


def keep(telegram, message_id, value):
    telegram.store.put(message_from_td(voice(message_id), "account"), value)


def block(message_id):
    """One text of the window, headed as "Copy selected messages" heads it."""
    return format_copied_message(1_700_000_000 + message_id, "Anna", words(message_id), STRINGS["datetime_fmt"])


def progress(index, total):
    return STRINGS["bulk_transcription_progress"].format(index=index, total=total)


def tally(key, done, skipped=0, failed=0):
    return STRINGS[key].format(done=done, skipped=skipped, failed=failed)


# ── Ctrl+Alt+Shift+T and N ──────────────────────────────────────────────────


def test_ctrl_alt_shift_t_asks_whatsapps_question_runs_what_holds_speech_and_shows_it_all(anna):
    keep(anna, 5, kept_by("small", 5))
    keep(anna, 6, kept_by("tiny", 6))  # Another model's: run again, as in WhatsApp.
    show(anna, voice(1), text(2), voice(3, "messageDocument", mime="audio/ogg"), voice(4, "messageAnimation"),
         voice(5), voice(6, "messageVideoNote"))
    anna.press(SELECT_ALL)
    anna.said()
    anna.shown.insert = True

    assert anna.press(TRANSCRIBE)

    [(question, title, style)] = anna.shown.questions
    assert question == STRINGS["bulk_transcription_confirm"].format(count=3, already=1, skipped=2)
    assert title == STRINGS["bulk_transcription_title"] and not style & wx.NO_DEFAULT
    assert anna.runs.made == [1, 3, 6]
    assert anna.said() == [progress(1, 3), progress(2, 3), progress(3, 3)]
    assert anna.selected() == []
    assert [stored_text(anna, number) for number in (1, 3, 5, 6)] == [words(number) for number in (1, 3, 5, 6)]
    assert not any(words(1) in label for label in anna.labels())  # Kept with the message, not in its line.
    [window] = anna.shown.results
    combined = "\n\n".join(block(number) for number in (1, 3, 5, 6))
    assert (window.title, window.text) == (STRINGS["bulk_transcription_window_title"], combined)
    assert window.spoken == tally("bulk_transcription_done", 4, skipped=2)
    assert combined in anna.panel.composer.GetValue()  # "Insert into the message"


def test_ctrl_alt_shift_n_puts_every_text_in_its_line_and_says_the_tally(anna):
    keep(anna, 2, kept_by("small", 2))
    show(anna, voice(1), voice(2), text(3))
    anna.press(SELECT_ALL)
    anna.said()

    anna.press(INLINE)

    assert anna.runs.made == [1]
    assert anna.said() == [progress(1, 1), tally("bulk_transcription_done", 2, skipped=1)]
    assert anna.shown.results == []
    labels = anna.labels()
    assert f", transcription: {words(1)}" in labels[0] and f", transcription: {words(2)}" in labels[1]


def in_line(store, message_id):
    """Whether *store* has message *message_id*'s text marked to be read in its line."""
    value = store.get(message_from_td(voice(message_id), "account"))
    every_model = stored.selection_from_settings({})
    return stored.is_inline(stored.saved_transcription({stored.TRANSCRIPTION_KEY: value}, every_model))


def test_ctrl_alt_shift_n_on_texts_already_kept_marks_them_all_with_one_write(anna, monkeypatch):
    for number in (1, 2, 3):
        keep(anna, number, kept_by("small", number))
    show(anna, voice(1), voice(2), voice(3))
    anna.press(SELECT_ALL)
    anna.said()
    writes = []
    write = TelegramTranscriptions._write
    monkeypatch.setattr(TelegramTranscriptions, "_write",
                        lambda store, on_written: (writes.append(1), write(store, on_written)))

    anna.press(INLINE)

    assert anna.runs.made == [] and writes == [1]
    labels = anna.labels()
    assert all(f", transcription: {words(number)}" in labels[number - 1] for number in (1, 2, 3))
    on_disk = TelegramTranscriptions(anna.store.path.parent, KEY)
    assert all(in_line(on_disk, number) for number in (1, 2, 3))


def test_marks_that_could_not_be_written_are_taken_back_and_said_once(anna, monkeypatch):
    keep(anna, 1, kept_by("small", 1))
    keep(anna, 2, kept_by("small", 2))
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    anna.said()
    anna.window._say_transcription_not_stored = not_stored = Mock()
    monkeypatch.setattr(transcriptions, "encrypt_json", Mock(side_effect=OSError))

    anna.press(INLINE)

    not_stored.assert_called_once_with()
    assert not any(words(number) in label for label in anna.labels() for number in (1, 2))
    assert [in_line(anna.store, number) for number in (1, 2)] == [False, False]
    assert stored_text(anna, 1) == words(1) and stored_text(anna, 2) == words(2)


def test_nothing_to_transcribe_is_said_and_nothing_asked(anna):
    show(anna, text(1), voice(2, "messageAnimation"))
    anna.press(SELECT_ALL)
    anna.said()

    anna.press(TRANSCRIBE)

    assert anna.said() == [STRINGS["bulk_transcription_none"]]
    assert anna.shown.questions == [] and anna.runs.made == []
    assert anna.selected() == [1, 2]


def test_with_nothing_selected_the_keys_say_so(anna):
    show(anna, voice(1))
    for chord in (TRANSCRIBE, INLINE, DELETE_TEXTS):
        assert anna.press(chord)
    assert anna.said() == [STRINGS["bulk_no_message_selection"]] * 3
    assert anna.shown.questions == anna.shown.dialogs == []


def test_answering_no_runs_nothing_and_keeps_the_selection(anna):
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    anna.shown.answer = False

    anna.press(TRANSCRIBE)

    assert anna.runs.made == [] and anna.selected() == [1, 2]
    assert anna.panel._bulk_transcription is None


def test_a_failure_is_counted_and_the_rest_still_run(anna):
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    anna.said()
    anna.runs.outcomes[1] = (None, errors.TranscriptionError(errors.MEDIA_NOT_DOWNLOADED))

    anna.press(INLINE)

    assert anna.runs.made == [1, 2]
    assert anna.said()[-1] == tally("bulk_transcription_done", 1, failed=1)
    assert stored_text(anna, 1) is None and stored_text(anna, 2) == words(2)


# ── While it runs ───────────────────────────────────────────────────────────


def test_the_key_or_the_menu_during_the_run_offers_to_cancel_and_the_rest_is_not_run(anna, monkeypatch):
    show(anna, voice(1), voice(2), voice(3))
    anna.press(SELECT_ALL)
    anna.said()
    menus = []
    anna.runs.during[2] = lambda: menus.append(menu_of(
        anna, "messages", monkeypatch, choose=STRINGS["bulk_transcription_cancel_menu"]))

    anna.press(TRANSCRIBE)

    assert STRINGS["bulk_transcription_cancel_menu"] in names(menus[0])
    assert anna.shown.questions[-1][0] == STRINGS["bulk_transcription_cancel_confirm"].format(index=2, total=3)
    assert anna.runs.made == [1, 2]
    assert anna.said()[-1] == tally("bulk_transcription_cancelled", 1)
    assert anna.shown.results == []  # A cancelled run opens no window.
    assert stored_text(anna, 1) == words(1) and stored_text(anna, 2) is None


def test_the_same_key_asks_too_and_no_keeps_it_going(anna):
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)

    def press_again_and_answer_no():
        anna.shown.answer = False
        anna.press(INLINE)
    anna.runs.during[1] = press_again_and_answer_no

    anna.press(INLINE)

    assert anna.shown.questions[-1][0] == STRINGS["bulk_transcription_cancel_confirm"].format(index=1, total=2)
    assert anna.runs.made == [1, 2]
    assert anna.said()[-1] == tally("bulk_transcription_done", 2)


def test_a_message_deleted_for_good_meanwhile_is_skipped_and_none_of_it_is_kept_or_shown(anna):
    show(anna, voice(1), voice(2), voice(3))
    anna.press(SELECT_ALL)
    anna.said()
    deletion = TelegramEvent("message_changed", {"chat_id": ANNA, "message_ids": [1, 3], "is_permanent": True})
    anna.runs.during[1] = lambda: anna.panel._on_event_ui(anna.panel._connection_generation, deletion)

    anna.press(TRANSCRIBE)

    assert anna.runs.made == [1, 2]  # 3 had gone before its turn.
    assert stored_text(anna, 1) is None and stored_text(anna, 2) == words(2) and stored_text(anna, 3) is None
    [window] = anna.shown.results
    assert window.text == block(2)
    assert window.spoken == tally("bulk_transcription_done", 2, skipped=1)


def test_moving_to_another_chat_meanwhile_opens_no_window_there_and_the_menu_offers_it_back(anna, monkeypatch):
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    anna.said()
    anna.runs.during[1] = lambda: show(anna, raw_message(9, chat_id=BASIA), chat_id=BASIA)

    anna.press(TRANSCRIBE)

    assert anna.runs.made == [1, 2]
    assert anna.said() == [progress(2, 2), " ".join((tally("bulk_transcription_done", 2),
                                                     STRINGS["bulk_transcription_open_hint"]))]
    assert anna.shown.results == [] and anna.focus is anna.panel.messages_list
    assert STRINGS["bulk_transcription_show_menu"] not in names(menu_of(anna, "messages", monkeypatch))

    show(anna, voice(1), voice(2))
    menu_of(anna, "messages", monkeypatch, choose=STRINGS["bulk_transcription_show_menu"])

    [window] = anna.shown.results
    assert window.text == "\n\n".join((block(1), block(2))) and window.spoken == ""


def test_winzapp_in_the_background_at_the_end_opens_nothing_and_says_where_to_find_it(anna):
    show(anna, voice(1))
    anna.press(SELECT_ALL)
    anna.said()
    anna.window.IsActive = lambda: False

    anna.press(TRANSCRIBE)

    assert anna.shown.results == []
    assert anna.said()[-1].endswith(STRINGS["bulk_transcription_open_hint"])


def test_blocking_the_person_meanwhile_stops_it_with_telegrams_sentence_and_keeps_nothing(anna):
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    anna.said()
    anna.runs.during[1] = lambda: anna.service.store_block(ANNA, BLOCK_LIST)

    anna.press(TRANSCRIBE)

    assert anna.runs.made == [1]
    assert anna.said() == [progress(1, 2), STRINGS["telegram_bulk_transcription_stopped_blocked"]]
    assert anna.shown.results == [] and stored_text(anna, 1) is None
    assert anna.panel._bulk_transcription_menu_key() is None


@pytest.mark.parametrize("stop", ["signing out", "quitting"])
def test_signing_out_or_quitting_cancels_the_run(anna, stop):
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    if stop == "signing out":
        anna.runs.during[1] = lambda: anna.panel._authorization_state("authorizationStateLoggingOut")
    else:
        anna.runs.during[1] = lambda: AutoTranscriptionMixin.stop_transcription_runs(anna.window, timeout=1)

    anna.press(INLINE)

    assert anna.runs.made == [1]
    assert not anna.panel._bulk_transcription_running()
    assert anna.said()[-1] == tally("bulk_transcription_cancelled", 0)  # The message being run, too.
    assert stored_text(anna, 1) is None


def test_where_telegram_lets_nothing_be_copied_the_texts_open_read_only(start, tmp_path, shown, runs):
    telegram = signed_in(start, tmp_path, shown, runs, has_protected_content=True)
    show(telegram, voice(1))
    telegram.press(SELECT_ALL)
    telegram.said()

    telegram.press(TRANSCRIBE)

    assert shown.results == []
    [(text, kwargs)] = shown.read_only
    assert text == block(1)
    assert kwargs == {"title": STRINGS["bulk_transcription_window_title"], "allow_copy": False}
    assert telegram.said()[-1] == tally("bulk_transcription_done", 1)


# ── Ctrl+Alt+Shift+Delete ───────────────────────────────────────────────────


def test_deleting_asks_whatsapps_question_no_first_and_writes_once(anna, monkeypatch):
    keep(anna, 1, kept_by("small", 1, inline=True))
    keep(anna, 2, kept_by("tiny", 2))  # Any model's, as in WhatsApp.
    show(anna, voice(1), voice(2), voice(3), text(4))
    anna.press(SELECT_ALL)
    anna.said()
    writes = []
    write = TelegramTranscriptions._write
    monkeypatch.setattr(TelegramTranscriptions, "_write",
                        lambda store, on_written: (writes.append(1), write(store, on_written)))
    anna.shown.answer = False

    anna.press(DELETE_TEXTS)

    [(question, title, style)] = anna.shown.dialogs
    assert question == STRINGS["transcription_bulk_delete_question"].format(count=2)
    assert title == STRINGS["transcription_progress_title"] and style & wx.NO_DEFAULT
    assert writes == [] and stored_text(anna, 1) == words(1)

    anna.shown.answer = True
    anna.press(DELETE_TEXTS)

    assert writes == [1]
    assert anna.said() == [STRINGS["transcription_bulk_deleted"].format(count=2)]
    for number in (1, 2):
        assert not stored.results_of(anna.store.get(message_from_td(voice(number), "account")))
    assert not any(words(1) in label for label in anna.labels())
    assert anna.selected() == [1, 2, 3, 4]  # As in WhatsApp, the selection stays.


def test_deleting_with_nothing_kept_says_so_and_asks_nothing(anna):
    show(anna, voice(1), text(2))
    anna.press(SELECT_ALL)
    anna.said()

    anna.press(DELETE_TEXTS)

    assert anna.said() == [STRINGS["transcription_bulk_delete_none"]] and anna.shown.dialogs == []


def test_a_deletion_that_could_not_be_written_puts_the_texts_back_and_says_so(anna, monkeypatch):
    keep(anna, 1, kept_by("small", 1))
    keep(anna, 2, kept_by("small", 2))
    show(anna, voice(1), voice(2))
    anna.press(SELECT_ALL)
    anna.said()
    monkeypatch.setattr(transcriptions, "encrypt_json", Mock(side_effect=OSError))

    anna.press(DELETE_TEXTS)

    assert anna.said() == [STRINGS["transcription_bulk_delete_partial"].format(count=0, failed=2)]
    assert stored_text(anna, 1) == words(1) and stored_text(anna, 2) == words(2)


# ── Keys and menu ───────────────────────────────────────────────────────────


@pytest.mark.parametrize(("chord", "bulk", "single", "args"), [
    ((ALT_SHIFT, ord("T")), "_start_bulk_transcription", "_transcribe_telegram_message", (False,)),
    ((ALT_SHIFT, ord("N")), "_start_bulk_transcription", "_telegram_inline_toggle", (True,)),
    ((ALT_SHIFT, wx.WXK_DELETE), "_delete_selected_transcriptions", "_delete_telegram_transcription", ()),
])
@pytest.mark.parametrize("enter_transcribes", [False, True])
def test_replace_shortcuts_with_bulk_actions_gives_alt_shift_t_n_and_delete_the_selection(
        anna, chord, bulk, single, args, enter_transcribes):
    anna.settings["user_interface"]["enter_transcribes_voice_messages"] = enter_transcribes
    show(anna, voice(1), voice(2))
    setattr(anna.panel, bulk, Mock())
    setattr(anna.panel, single, Mock())
    anna.press((wx.ACCEL_CTRL, wx.WXK_SPACE))
    # Alt+Shift+N plays or opens while Enter transcribes: then it stays single, as in WhatsApp.
    stays_single = enter_transcribes and chord[1] == ord("N")

    anna.press(chord)

    assert getattr(anna.panel, bulk).call_args_list == ([] if stays_single else [call(*args)])
    assert getattr(anna.panel, single).called is stays_single
    anna.settings["user_interface"]["bulk_action_shortcuts"] = False
    anna.press(chord)
    assert getattr(anna.panel, single).called


def test_the_bulk_submenu_has_whatsapps_transcription_items_in_its_order(anna, monkeypatch):
    show(anna, voice(1))
    anna.press((wx.ACCEL_CTRL, wx.WXK_SPACE))

    [label, entries] = menu_of(anna, "messages", monkeypatch)[0]

    assert label == STRINGS["mass_actions"]
    labels = names(entries)
    save = labels.index("Save selected")
    assert labels[save + 1:save + 5] == [STRINGS[key].replace("&", "") for key in (
        "transcribe_selected", "transcribe_selected_inline", "translate_selected", "transcription_bulk_delete_menu")]


def test_only_summarizing_the_selection_is_left_unavailable():
    assert panel_bulk_messages._UNAVAILABLE.keys == ("messages.ID_SUMMARIZE_SELECTED",)
