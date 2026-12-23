"""WhatsApp's AI summaries of a Telegram chat (telegram/panel_ai_summary.py).

The panel, its lists, the service and the store of transcriptions are the real
ones (hidden), and so is WhatsApp's summary code with its voice step; the
provider, a local run, the questions and the windows are stand-ins that
record what they were given and answer at once.
"""

from types import SimpleNamespace

import pytest
import wx

from core.ai_media.summary_voice_choice import MODE_LOCAL, MODE_NONE, MODE_ONLINE, VoiceChoice
from core.message_copy_format import format_copied_message
from main_window.auto_transcription import AutoTranscriptionMixin
from telegram import panel_ai_summary
from telegram.block_list import BLOCK_LIST
from telegram.list_rows import focus_row
from telegram.service import TelegramEvent
from tests.test_telegram_ai_media import DESCRIPTION, Settings, ai, window  # noqa: F401
from tests.test_telegram_bulk_transcription import (  # noqa: F401
    ANNA, kept_by, keep, runs, shown, signed_in, stored_text, voice, words,
)
from tests.test_telegram_local_transcription import raw
from tests.test_telegram_selection import BULK, CTRL_SPACE, STRINGS, menu_of, names, start  # noqa: F401
from ui.conversation_panel import summary_actions, summary_voice, summary_voice_choice, summary_voice_online

CTRL_SHIFT_U = (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("U"))
ALT_SHIFT_I = (wx.ACCEL_ALT | wx.ACCEL_SHIFT, ord("I"))
SELECTED = (BULK, ord("I"))
ONLINE_WORDS = "Words heard online"


class AppSettings(Settings):
    def get_strict(self, key):
        return self.values.get(key)


def ready(telegram, ai, monkeypatch):
    """Online AI on with a key; the voice question answers *choice*, the
    progress window runs its job in place (*cancel*: Cancel pressed first)."""
    telegram.window._app_settings = telegram.app = AppSettings()
    # WhatsApp's vault, which holds no Telegram chat.
    telegram.window.is_chat_hidden_by_vault = telegram.window.is_chat_locked = lambda jid: False
    telegram.window.speak_output = SimpleNamespace(output=telegram.window.output)
    keys = SimpleNamespace(saved=lambda: {"gemini"}, get=lambda provider: "key")
    for module in (summary_actions, summary_voice_choice, summary_voice_online):
        monkeypatch.setattr(module, "CredentialStore", lambda _folder: keys)
    ai.consent = True
    telegram.ai, telegram.choice, telegram.asked, telegram.progress = ai, VoiceChoice(MODE_LOCAL), [], []
    telegram.cancel = False

    def ask(count, providers, initial, jid):
        telegram.asked.append(count)
        return telegram.choice

    monkeypatch.setattr(telegram.panel, "_summary_voice_ask", ask)

    class Progress:
        def __init__(self, panel, i18n, speak, make_job, status, title=None):
            self.title, self.statuses, self.result, self.error = title, [status], None, None
            self.job = make_job(lambda tick: None, self._finished)
            telegram.progress.append(self)

        def _finished(self, result, error):
            self.result, self.error = result, error

        def set_status(self, status):
            self.statuses.append(status)

        def run(self):
            if telegram.cancel:
                self.job.cancel()
            self.job.start()

        def Destroy(self):
            pass

    monkeypatch.setattr(summary_voice, "TranscriptionProgressDialog", Progress)
    monkeypatch.setattr(summary_voice._SummaryVoiceJob, "start", lambda job: job._thread())
    heard = telegram.heard = []

    def run_chain(operation, providers, models, key_for, media, history, question, instructions, profile):
        heard.append(media)
        return ONLINE_WORDS, providers[0]

    monkeypatch.setattr(summary_voice_online, "run_chain", run_chain)
    monkeypatch.setattr(summary_voice_online, "prepare_media", lambda kind, data, mime, profile: (kind, data, mime))
    monkeypatch.setattr(panel_ai_summary, "media_loader",
                        lambda panel, message, kind: lambda operation: f"audio {message.message_id}".encode())
    return telegram


@pytest.fixture
def anna(start, tmp_path, shown, runs, ai, monkeypatch):
    return ready(signed_in(start, tmp_path, shown, runs), ai, monkeypatch)


@pytest.fixture
def protected(start, tmp_path, shown, runs, ai, monkeypatch):
    return ready(signed_in(start, tmp_path, shown, runs, has_protected_content=True), ai, monkeypatch)


def text(number, **fields):
    return raw("messageText", number, ANNA, date=1_700_000_000 + number, **fields)


def show(telegram, *messages, unread_after=None, focus=None):
    """The chat open on *focus*, or as a chat with unread messages opens:
    on its unread row."""
    telegram.open(*messages, chat_id=ANNA)
    if unread_after is not None:
        telegram.panel._unread_after = unread_after
        telegram.panel._refresh_messages()
        focus = telegram.panel._unread_row if focus is None else focus
    if focus is not None:
        focus_row(telegram.panel.messages_list, focus)
    telegram.said()
    telegram.answer_rights()


def line(number, words_of="Hello", sender="Anna"):
    return format_copied_message(1_700_000_000 + number, sender, words_of, STRINGS["datetime_fmt"])


def summarized(telegram):
    """The transcript the provider was sent."""
    [data] = [media[1] for media in telegram.ai.sent if media[0] == "text"]
    return data.decode("utf-8")


def items(telegram, monkeypatch):
    return [entry for entry in menu_of(telegram, "messages", monkeypatch) if isinstance(entry, str)]


# ── The items ───────────────────────────────────────────────────────────────


def test_the_menu_has_whatsapps_three_items_with_their_keys(anna, monkeypatch):
    show(anna, text(1), text(2), text(3), unread_after=1)
    anna.press(CTRL_SPACE)

    entries = items(anna, monkeypatch)

    assert f"{STRINGS['ai_summary_unread_menu']} (Ctrl+Shift+U)" in entries
    assert f"{STRINGS['ai_summary_from_here_menu']} (Alt+Shift+I)" in entries
    assert f"{STRINGS['ai_summary_selected_menu']} (Ctrl+Alt+Shift+I)" in entries


def test_only_what_there_is_to_summarize_is_offered(anna, monkeypatch):
    show(anna, text(1), text(2))

    labels = names(items(anna, monkeypatch))

    assert STRINGS["ai_summary_from_here_menu"] in labels
    assert STRINGS["ai_summary_unread_menu"] not in labels and STRINGS["ai_summary_selected_menu"] not in labels


def test_with_online_ai_off_there_are_no_items_and_the_keys_say_why_as_in_whatsapp(anna, monkeypatch):
    anna.app.values["ai_media"]["enabled"] = False
    show(anna, text(1), text(2), unread_after=1)

    labels = names(items(anna, monkeypatch))

    assert not any(STRINGS[key] in labels for key in (
        "ai_summary_unread_menu", "ai_summary_from_here_menu", "ai_summary_selected_menu"))
    for key in (CTRL_SHIFT_U, ALT_SHIFT_I, SELECTED):
        assert anna.press(key)
    assert anna.said() == [STRINGS["ai_summary_not_available"]] * 3 and anna.ai.sent == []


# ── What is summarized ──────────────────────────────────────────────────────


def test_alt_shift_i_summarizes_from_the_message_to_the_end_in_whatsapps_window(anna):
    show(anna, text(1), text(2), voice(3, is_outgoing=True), text(4), focus=1)
    keep(anna, 3, kept_by("small", 3))

    assert anna.press(ALT_SHIFT_I)

    assert anna.ai.windows[0] == "consent"
    opened = window(anna)
    assert opened.title == STRINGS["ai_result_summary_title"] and DESCRIPTION in opened.result
    assert summarized(anna) == "\n".join((
        line(2), line(3, f"[Voice message] {words(3)}", sender="Me"), line(4)))
    assert anna.asked == [] and anna.runs.made == []  # Its text was kept already.
    assert anna.panel._ai_dialog is None and anna.focus is anna.panel.messages_list


def test_ctrl_shift_u_summarizes_the_unread_messages(anna):
    show(anna, text(1), text(2), text(3), unread_after=1, focus=0)

    assert anna.press(CTRL_SHIFT_U)

    assert summarized(anna) == "\n".join((line(2), line(3)))


def test_ctrl_shift_u_works_while_writing_too_as_in_whatsapp(anna):
    show(anna, text(1), text(2), unread_after=1)
    anna.focus = anna.panel.composer

    assert anna.press(CTRL_SHIFT_U)

    assert summarized(anna) == line(2)


def test_ctrl_shift_u_without_unread_messages_says_so_as_in_whatsapp(anna):
    show(anna, text(1), text(2))

    anna.press(CTRL_SHIFT_U)

    assert anna.said() == [STRINGS["ai_summary_not_available"]] and anna.ai.windows == []


def test_ctrl_alt_shift_i_summarizes_the_selected_messages(anna):
    show(anna, text(1), text(2), text(3), focus=0)
    anna.press(CTRL_SPACE)
    focus_row(anna.panel.messages_list, 2)
    anna.press(CTRL_SPACE)
    anna.said()

    assert anna.press(SELECTED)

    assert summarized(anna) == "\n".join((line(1), line(3)))


def test_ctrl_alt_shift_i_with_nothing_selected_says_so_as_in_whatsapp(anna):
    show(anna, text(1))

    anna.press(SELECTED)

    assert anna.said() == [STRINGS["ai_summary_nothing"]] and anna.ai.windows == []


def test_a_message_telegram_will_not_let_be_saved_is_left_out(anna):
    show(anna, text(1), text(2, can_be_saved=False), text(3), focus=0)

    anna.press(ALT_SHIFT_I)

    assert summarized(anna) == "\n".join((line(1), line(3)))


# ── Refused, failed, protected ──────────────────────────────────────────────


def test_refusing_consent_sends_nothing_and_says_so(anna):
    anna.ai.consent = False
    show(anna, text(1), focus=0)

    anna.press(ALT_SHIFT_I)

    assert anna.ai.windows == ["consent"] and anna.ai.sent == []
    assert anna.said() == [STRINGS["ai_summary_cancelled"]]


def test_a_provider_failure_is_said_in_the_window(anna):
    anna.ai.error = "quota"
    show(anna, text(1), focus=0)

    anna.press(ALT_SHIFT_I)

    assert window(anna).status == STRINGS["ai_error_quota"]
    assert STRINGS["ai_error_quota"] in anna.said()


def test_a_protected_chat_keeps_the_items_and_they_say_why_they_send_nothing(protected, monkeypatch):
    show(protected, text(1), text(2), unread_after=1, focus=0)

    assert STRINGS["ai_summary_from_here_menu"] in names(items(protected, monkeypatch))
    for key in (CTRL_SHIFT_U, ALT_SHIFT_I):
        protected.press(key)

    assert protected.said() == [STRINGS["telegram_ai_protected"]] * 2
    assert protected.ai.windows == [] and protected.ai.sent == []


def test_only_messages_telegram_will_not_let_be_saved_say_why_too(anna):
    show(anna, text(1, can_be_saved=False), focus=0)

    anna.press(ALT_SHIFT_I)

    assert anna.said() == [STRINGS["telegram_ai_protected"]] and anna.ai.windows == []


# ── Voice messages ──────────────────────────────────────────────────────────


def test_a_voice_message_is_transcribed_on_this_computer_and_its_text_kept(anna):
    show(anna, text(1), voice(2), focus=0)

    anna.press(ALT_SHIFT_I)

    assert anna.asked == [1] and anna.runs.made == [2]
    [progress] = anna.progress
    assert progress.title == STRINGS["ai_result_summary_title"]
    assert summarized(anna) == "\n".join((line(1), line(2, f"[Voice message] {words(2)}")))
    assert stored_text(anna, 2) == words(2)


def test_choosing_none_leaves_the_voice_message_a_marker(anna):
    anna.choice = VoiceChoice(MODE_NONE)
    show(anna, text(1), voice(2), focus=0)

    anna.press(ALT_SHIFT_I)

    assert anna.runs.made == [] and anna.progress == []
    assert summarized(anna) == "\n".join((line(1), line(2, "[Voice message]")))


def test_online_the_audio_comes_from_telegram_and_the_text_is_kept_as_an_online_one(anna):
    anna.choice = VoiceChoice(MODE_ONLINE, "gemini")
    show(anna, voice(1), focus=0)

    anna.press(ALT_SHIFT_I)

    assert anna.ai.windows[:2] == ["consent", "consent"]  # The summary's, then the voice messages'.
    assert anna.heard == [("audio", b"audio 1", "audio/ogg")] and anna.runs.made == []
    assert summarized(anna) == line(1, f"[Voice message] {ONLINE_WORDS}")
    assert ONLINE_WORDS in str(anna.store.get(anna.panel._summary_previews["1"]))


# ── Cancelled, and late ─────────────────────────────────────────────────────


def test_cancel_in_the_progress_window_drops_the_summary(anna):
    anna.cancel = True
    show(anna, text(1), voice(2), focus=0)

    anna.press(ALT_SHIFT_I)

    assert anna.said() == [STRINGS["ai_summary_cancelled"]]
    assert anna.ai.sent == [] and window_count(anna) == 0


def test_blocking_the_person_during_the_voice_step_opens_and_says_nothing(anna):
    show(anna, text(1), voice(2), voice(3), focus=0)
    anna.runs.during[2] = lambda: anna.service.store_block(ANNA, BLOCK_LIST)

    anna.press(ALT_SHIFT_I)

    assert anna.runs.made == [2] and anna.said() == []
    assert anna.ai.sent == [] and window_count(anna) == 0 and stored_text(anna, 2) is None


def test_signing_out_during_the_voice_step_ends_it_without_a_word(anna):
    show(anna, text(1), voice(2), voice(3), focus=0)

    def sign_out():
        anna.service.authorization_state = "authorizationStateLoggingOut"
        anna.panel._authorization_state("authorizationStateLoggingOut")
    anna.runs.during[2] = sign_out

    anna.press(ALT_SHIFT_I)

    assert anna.runs.made == [2] and anna.said() == []
    assert anna.ai.sent == [] and window_count(anna) == 0


def test_quitting_cancels_the_voice_step(anna):
    show(anna, text(1), voice(2), voice(3), focus=0)
    anna.runs.during[2] = lambda: AutoTranscriptionMixin.stop_transcription_runs(anna.window, timeout=1)

    anna.press(ALT_SHIFT_I)

    assert anna.runs.made == [2] and anna.ai.sent == [] and window_count(anna) == 0


def test_an_answer_after_signing_out_is_neither_shown_nor_said(anna):
    show(anna, text(1), focus=0)

    def sign_out():
        anna.service.authorization_state = "authorizationStateLoggingOut"
    anna.ai.during = sign_out

    anna.press(ALT_SHIFT_I)

    assert window(anna).result == "" and DESCRIPTION not in " ".join(anna.said())


def test_hiding_winzapp_closes_the_question_and_stops_the_voice_step(anna):
    closed = []
    anna.panel._summary_consent_dialog = SimpleNamespace(IsModal=lambda: True, EndModal=closed.append)
    show(anna, text(1), voice(2), voice(3), focus=0)
    anna.runs.during[2] = anna.panel.close_ai_media

    anna.press(ALT_SHIFT_I)

    assert closed == [wx.ID_CANCEL] and anna.runs.made == [2]
    assert anna.said() == [STRINGS["ai_summary_cancelled"]] and window_count(anna) == 0


def window_count(telegram):
    return sum(not isinstance(item, str) for item in telegram.ai.windows)


# ── As WhatsApp's, also there ───────────────────────────────────────────────


def test_once_the_focus_steps_past_the_unread_row_they_are_read_as_in_whatsapp(anna, monkeypatch):
    show(anna, text(1), text(2), text(3), unread_after=1)
    assert STRINGS["ai_summary_unread_menu"] in names(items(anna, monkeypatch))

    focus_row(anna.panel.messages_list, len(anna.panel._message_rows) - 1)

    assert STRINGS["ai_summary_unread_menu"] not in names(items(anna, monkeypatch))
    anna.press(CTRL_SHIFT_U)
    assert anna.said() == [STRINGS["ai_summary_not_available"]] and anna.ai.windows == []


def test_a_message_arriving_after_the_focus_passed_the_unread_row_is_unread_as_in_whatsapp(anna):
    show(anna, text(1), text(2), text(3), unread_after=1)
    focus_row(anna.panel.messages_list, len(anna.panel._message_rows) - 1)

    anna.panel._on_event_ui(anna.panel._connection_generation, TelegramEvent("message", text(4)))
    anna.show_messages(text(1), text(2), text(3), text(4))  # The history as it comes back.
    anna.said()

    # The unread row moved to it and counts from one, as WhatsApp's separator.
    assert [message.message_id for message in anna.panel._summary_unread_messages()] == [4]
    assert anna.press(CTRL_SHIFT_U)
    assert summarized(anna) == line(4)


def test_the_window_says_how_many_messages_telegram_would_not_let_be_saved(anna):
    show(anna, text(1), text(2, can_be_saved=False), text(3, can_be_saved=False), focus=0)
    notices = []
    anna.ai.on_show = lambda dialog: notices.append(dialog.notice)

    anna.press(ALT_SHIFT_I)

    assert summarized(anna) == line(1)
    assert STRINGS["telegram_ai_summary_unsaved"].format(count=2) in notices[0]


def test_alt_shift_i_works_from_the_message_field_too_as_in_whatsapp(anna):
    show(anna, text(1), text(2), text(3), focus=1)
    anna.focus = anna.panel.composer

    assert anna.press(ALT_SHIFT_I)

    assert summarized(anna) == "\n".join((line(2), line(3)))


def test_the_button_beside_the_messages_is_there_once_ten_are_unread_as_in_whatsapp(anna):
    show(anna, *(text(number) for number in range(1, 11)), unread_after=1)
    button = anna.panel._action_buttons["summary_button"]
    assert not button.IsShown()

    anna.show_messages(*(text(number) for number in range(1, 12)))

    assert button.IsShown() and button.GetLabel() == STRINGS["ai_summary_button"]
    anna.panel._run_action("messages", "summary_button")  # What pressing it runs.
    assert summarized(anna) == "\n".join(line(number) for number in range(2, 12))


def history_of(*messages):
    """TDLib's answer to getChatHistory: the messages before from_message_id, newest first."""
    def response(request):
        before = request["from_message_id"]
        page = [message for message in reversed(messages) if not before or message["id"] < before]
        return {"@type": "messages", "total_count": len(page), "messages": page}
    return response


def unread_chat(telegram):
    telegram.add_chat(ANNA, "Anna", unread_count=2, last_read_inbox_message_id=1)
    telegram.show_chats()
    telegram.said()


def test_the_chat_lists_item_summarizes_the_unread_messages_without_opening_the_chat(anna, monkeypatch):
    unread_chat(anna)

    menu_of(anna, "chats", monkeypatch, choose=STRINGS["ai_summary_unread_menu"])
    anna.answer("getChatHistory", history_of(text(1), text(2), text(3)))

    assert summarized(anna) == "\n".join((line(2), line(3)))
    assert anna.panel._current_chat is None
    assert not [request for request in anna.transport.sent if request["@type"] in ("openChat", "viewMessages")]
    assert "summarize_unread_chat" in [action.name for action in anna.panel._chat_actions("shared_chats")]


def test_the_chat_lists_item_is_there_only_for_a_chat_with_unread_messages(anna, monkeypatch):
    anna.show_chats()

    assert STRINGS["ai_summary_unread_menu"] not in names(menu_of(anna, "chats", monkeypatch))


def test_an_answer_for_a_chat_no_longer_chosen_opens_and_says_nothing(anna, monkeypatch):
    unread_chat(anna)
    menu_of(anna, "chats", monkeypatch, choose=STRINGS["ai_summary_unread_menu"])
    focus_row(anna.panel.chats_list, 1)
    anna.said()

    anna.answer("getChatHistory", history_of(text(1), text(2), text(3)))

    assert anna.ai.windows == [] and anna.said() == []


def test_an_answer_after_the_focus_left_the_list_opens_and_says_nothing(anna, monkeypatch):
    unread_chat(anna)
    menu_of(anna, "chats", monkeypatch, choose=STRINGS["ai_summary_unread_menu"])
    anna.focus = anna.panel.chat_search
    anna.said()

    anna.answer("getChatHistory", history_of(text(1), text(2), text(3)))

    assert anna.ai.windows == [] and anna.said() == []


def test_a_second_request_while_telegram_is_asked_says_one_is_running(anna, monkeypatch):
    unread_chat(anna)
    menu_of(anna, "chats", monkeypatch, choose=STRINGS["ai_summary_unread_menu"])
    anna.said()

    menu_of(anna, "chats", monkeypatch, choose=STRINGS["ai_summary_unread_menu"])

    assert anna.said() == [STRINGS["ai_error_busy"]]
    assert [request["@type"] for request in anna.transport.sent].count("getChatHistory") == 1
    anna.answer("getChatHistory", history_of(text(1), text(2), text(3)))
    assert summarized(anna) == "\n".join((line(2), line(3)))
