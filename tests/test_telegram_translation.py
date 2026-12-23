"""WhatsApp's text translation of Telegram messages (telegram/panel_translation.py).

The panel, its lists, the service and the store of transcriptions are the real
ones (hidden), and so is WhatsApp's translation code with its run and queue.
The engine is a stand-in: a request is sent (and recorded) at once, its answer
comes when the test says so. Questions and windows are recorded, never shown.
"""

import time
from types import SimpleNamespace

import pytest
import wx

from core.ai_media.errors import DescriptionError
from core.message_translation import LOCAL, default_model
from core.text_translation import local_store
from telegram import panel_translation, transcription_flow
from telegram.block_list import BLOCK_LIST
from telegram.list_rows import focus_row
from telegram.panel_ai_media import PROTECTED_I18N_KEY
from telegram.service import TelegramEvent
from tests.test_telegram_ai_media import Settings
from tests.test_telegram_channels import add_supergroup
from tests.test_telegram_bulk_transcription import (  # noqa: F401
    ANNA, BASIA, keep, kept_by, runs, shown, signed_in, voice, words,
)
from tests.test_telegram_local_transcription import raw
from tests.test_telegram_selection import CTRL_SPACE, BULK, STRINGS, menu_of, names, start  # noqa: F401
from ui.conversation_panel import translation_actions
from ui.dialogs.translation_settings import provider_label

SHIFT_ENTER = (wx.ACCEL_SHIFT, wx.WXK_RETURN)
ALT_SHIFT_Y = (wx.ACCEL_ALT | wx.ACCEL_SHIFT, ord("Y"))
SELECTED = (BULK, ord("Y"))
GEMINI = provider_label(STRINGS.__getitem__, "gemini")
SENDING = STRINGS["translation_sending"].format(provider=GEMINI)
ANNA_JID = f"telegram:account:{ANNA}"


@pytest.fixture
def engine(monkeypatch):
    """What the engine was sent (*texts*), its answers waiting (answer()), and
    *error*: the DescriptionError category it fails with."""
    engine = SimpleNamespace(texts=[], waiting=[], error=None)

    def translate(config, key, text, token):
        engine.texts.append(text)
        if engine.error:
            raise DescriptionError(engine.error)
        return f"PL {text}"

    def submit(work, done):
        try:
            answer, error = work(), None
        except DescriptionError as exc:
            answer, error = None, exc.key
        engine.waiting.append(lambda: done(answer, error))

    def answer():
        while engine.waiting:
            engine.waiting.pop(0)()

    engine.answer = answer
    monkeypatch.setattr(translation_actions, "translate", translate)
    monkeypatch.setattr(translation_actions, "submit", submit)
    monkeypatch.setattr(translation_actions, "CredentialStore", lambda _folder: None)
    monkeypatch.setattr(translation_actions, "store_for_translation",
                        lambda _store, _provider: SimpleNamespace(get=lambda _provider: "key"))
    return engine


def ready(telegram, engine, monkeypatch, **translation):
    """Translation set up in Settings: Gemini into Polish, in the row."""
    telegram.window._app_settings = telegram.app = Settings()
    telegram.app.values["message_translation"] = {"provider": "gemini", "language": "Polish", **translation}
    telegram.window.is_chat_locked = lambda jid: False  # WhatsApp's vault, which holds no Telegram chat.
    telegram.engine, telegram.windows, telegram.read_only, telegram.runs_started = engine, [], [], []
    monkeypatch.setattr(translation_actions.TranslationActionsMixin, "_show_translation",
                        lambda panel, answer, **kwargs: telegram.windows.append((answer, kwargs)))
    monkeypatch.setattr(panel_translation, "show_message_text",
                        lambda _window, text, **kwargs: telegram.read_only.append((text, kwargs)))
    monkeypatch.setattr(transcription_flow, "transcribe_and_translate",
                        lambda panel, message, translate: telegram.runs_started.append((message, translate)))
    return telegram


@pytest.fixture
def anna(start, tmp_path, shown, runs, engine, monkeypatch):
    return ready(signed_in(start, tmp_path, shown, runs), engine, monkeypatch)


@pytest.fixture
def protected(start, tmp_path, shown, runs, engine, monkeypatch):
    return ready(signed_in(start, tmp_path, shown, runs, has_protected_content=True), engine, monkeypatch)


def text(number, words_of=None, *, outgoing=False, chat_id=ANNA, date=None):
    return raw("messageText", number, chat_id, date=date or 1_700_000_000 + number, is_outgoing=outgoing,
               content={"@type": "messageText", "text": {"text": words_of or f"Hello {number}"}})


def show(telegram, *messages, focus=None):
    telegram.open(*messages, chat_id=ANNA)
    if focus is not None:
        focus_row(telegram.panel.messages_list, focus)
    telegram.said()
    telegram.answer_rights()


def translated(words_of):
    return STRINGS["translation_result"].format(text=f"PL {words_of}")


def settings(telegram, **changes):
    telegram.app.values["message_translation"].update(changes)


# ── The items ───────────────────────────────────────────────────────────────


def test_the_menu_has_whatsapps_items_with_their_keys_and_none_of_telegrams_own(anna, monkeypatch):
    settings(anna, automatic=True)
    show(anna, text(1), voice(2), focus=0)

    entries = menu_of(anna, "messages", monkeypatch)

    assert f"{STRINGS['translation_message']} (Shift+Enter)" in entries
    assert f"{STRINGS['translate_from_here']} (Alt+Shift+Y)" in entries
    assert STRINGS["translation_auto_on"] in names(entries)
    assert not {"Translate with configured provider", "Transcribe and translate"} & set(names(entries))
    focus_row(anna.panel.messages_list, 1)
    entries = names(menu_of(anna, "messages", monkeypatch))
    # A voice message is translated by its transcription; no run starts from it.
    assert STRINGS["translation_message"] in entries and STRINGS["translate_from_here"] not in entries


def test_without_automatic_translation_in_settings_the_chat_item_is_not_offered(anna, monkeypatch):
    show(anna, text(1))
    assert STRINGS["translation_auto_on"] not in names(menu_of(anna, "messages", monkeypatch))


# ── Translate message (Shift+Enter) ─────────────────────────────────────────


def test_shift_enter_translates_the_message_into_its_row_as_whatsapp_does(anna):
    show(anna, text(1, "Bonjour"))

    assert anna.press(SHIFT_ENTER)
    assert anna.said() == [SENDING] and anna.engine.texts == ["Bonjour"]
    anna.engine.answer()

    assert anna.said() == [translated("Bonjour")]
    assert f"Bonjour | {translated('Bonjour')}" in anna.labels()[0]
    assert anna.windows == [] and anna.focus is anna.panel.messages_list


def test_the_display_mode_of_settings_decides_where_the_translation_goes(anna):
    settings(anna, display="separate")
    show(anna, text(1, "Bonjour"))
    anna.press(SHIFT_ENTER)
    anna.engine.answer()
    assert anna.windows == [("PL Bonjour", {"original": "Bonjour", "same": False, "jid": ANNA_JID})]
    assert "PL Bonjour" not in anna.labels()[0]

    settings(anna, display="replace")
    anna.press(SHIFT_ENTER)
    anna.engine.answer()
    assert "PL Bonjour" in anna.labels()[0] and "Bonjour |" not in anna.labels()[0]


def test_a_translation_already_made_is_shown_again_without_a_request(anna):
    show(anna, text(1, "Bonjour"))
    anna.press(SHIFT_ENTER)
    anna.engine.answer()
    anna.said()
    anna.press(SHIFT_ENTER)
    assert anna.engine.texts == ["Bonjour"] and anna.said() == [translated("Bonjour")]


def test_without_settings_shift_enter_says_what_is_missing_and_sends_nothing(anna):
    anna.app.values["message_translation"] = {}
    show(anna, text(1))
    anna.press(SHIFT_ENTER)
    assert anna.said() == [STRINGS["translation_not_configured"]] and anna.engine.texts == []


def test_a_failed_request_is_said_and_the_row_stays_as_it_was(anna):
    anna.engine.error = "quota"
    show(anna, text(1, "Bonjour"))
    anna.press(SHIFT_ENTER)
    anna.engine.answer()
    assert anna.said() == [SENDING, STRINGS["ai_error_quota"]]
    assert "PL" not in anna.labels()[0]


def leave(telegram, where):
    if where == "chat":
        telegram.open(text(1, chat_id=BASIA), chat_id=BASIA)
    elif where == "blocked":
        telegram.service.store_block(ANNA, BLOCK_LIST)
    elif where == "signed out":
        telegram.service.authorization_state = "authorizationStateLoggingOut"
    else:
        telegram.panel.IsShownOnScreen = lambda: False


@pytest.mark.parametrize("display", ["append", "separate"])
@pytest.mark.parametrize("where", ["chat", "blocked", "signed out", "hidden"])
def test_a_late_answer_opens_nothing_moves_no_focus_and_says_nothing(anna, where, display):
    settings(anna, display=display)
    show(anna, text(1, "Bonjour"))
    anna.press(SHIFT_ENTER)
    anna.said()
    leave(anna, where)
    focus = anna.focus

    anna.engine.answer()

    assert anna.said() == [] and anna.windows == [] and anna.focus is focus


def test_a_voice_message_is_translated_by_its_saved_transcription(anna):
    show(anna, voice(1))
    keep(anna, 1, kept_by("small", 1))
    anna.press(SHIFT_ENTER)
    anna.engine.answer()
    assert anna.engine.texts == [words(1)] and anna.runs_started == []
    # It stays a voice message in its row, with the translation after it.
    assert anna.labels()[0].count(translated(words(1))) == 1


def test_a_voice_message_without_one_is_transcribed_here_first_then_translated(anna):
    show(anna, voice(1))
    anna.press(SHIFT_ENTER)
    [(message, translate)] = anna.runs_started
    assert message.message_id == 1 and anna.engine.texts == []

    translate("Bonjour")  # The run's text, not saved.
    anna.engine.answer()

    assert anna.engine.texts == ["Bonjour"] and translated("Bonjour") in anna.said()
    assert translated("Bonjour") in anna.labels()[0]


def test_a_voice_message_is_not_transcribed_when_translation_could_not_follow(anna):
    anna.app.values["message_translation"] = {}
    show(anna, voice(1))
    anna.press(SHIFT_ENTER)
    assert anna.runs_started == [] and anna.said() == [STRINGS["translation_not_configured"]]


# ── Protected content ───────────────────────────────────────────────────────


@pytest.mark.parametrize("keys", [[SHIFT_ENTER], [ALT_SHIFT_Y], [CTRL_SPACE, SELECTED]])
def test_what_telegram_protects_is_never_sent_and_the_keys_say_why(protected, keys):
    show(protected, text(1), text(2))
    protected.press(*keys)
    assert protected.said()[-1] == STRINGS[PROTECTED_I18N_KEY]
    assert protected.engine.texts == [] and protected.shown.questions == []


def test_a_protected_voice_message_is_not_even_transcribed_for_an_online_engine(protected):
    show(protected, voice(1))
    protected.press(SHIFT_ENTER)
    assert protected.said() == [STRINGS[PROTECTED_I18N_KEY]] and protected.runs_started == []


def test_automatic_translation_is_not_turned_on_in_a_protected_chat(protected, monkeypatch):
    settings(protected, automatic=True)
    show(protected, text(1))
    menu_of(protected, "messages", monkeypatch, choose=STRINGS["translation_auto_on"])
    assert protected.said() == [STRINGS[PROTECTED_I18N_KEY]] and protected.shown.questions == []
    assert panel_translation.SETTING not in protected.app.values


def test_the_offline_model_translates_protected_content_into_a_window_that_copies_nothing(protected, monkeypatch):
    monkeypatch.setattr(local_store, "is_installed", lambda model: True)
    settings(protected, provider=LOCAL, model=default_model(LOCAL), display="separate")
    show(protected, text(1, "Bonjour"))
    protected.press(SHIFT_ENTER)
    protected.engine.answer()
    assert protected.windows == []
    assert protected.read_only == [("PL Bonjour", {"title": STRINGS["translation_message"], "allow_copy": False})]


# ── From here to the end (Alt+Shift+Y), and the selected messages ───────────


def test_from_here_translates_the_received_messages_after_a_question_and_counts_them(anna):
    show(anna, text(1, "Un"), text(2, "Deux", outgoing=True), text(3, "Trois"), focus=0)

    anna.press(ALT_SHIFT_Y)

    assert anna.shown.questions[0][0] == STRINGS["translation_bulk_confirm"].format(count=2, provider=GEMINI)
    anna.engine.answer()
    assert anna.engine.texts == ["Un", "Trois"]
    assert anna.said() == [SENDING, STRINGS["translation_bulk_done"].format(count=2)]
    labels = anna.labels()
    assert translated("Un") in labels[0] and "PL" not in labels[1] and translated("Trois") in labels[2]


def test_a_run_is_cancelled_by_its_menu_item_or_key_and_its_answer_dropped(anna, monkeypatch):
    show(anna, text(1, "Un"), text(2, "Deux"), text(3, "Trois"), focus=0)
    anna.press(ALT_SHIFT_Y)
    anna.engine.waiting.pop(0)()  # "Un" answered, "Deux" sent.

    assert f"{STRINGS['translation_bulk_cancel_menu']} (Alt+Shift+Y)" in menu_of(anna, "messages", monkeypatch)
    anna.press(ALT_SHIFT_Y)
    anna.engine.answer()

    assert anna.engine.texts == ["Un", "Deux"]
    assert anna.said()[-1] == STRINGS["translation_bulk_cancelled"]
    assert "PL" not in anna.labels()[1]


def test_the_question_answered_no_sends_nothing(anna):
    anna.shown.answer = False
    show(anna, text(1), text(2), focus=0)
    anna.press(ALT_SHIFT_Y)
    assert anna.engine.texts == [] and anna.said() == []


def test_the_selected_messages_are_translated_after_a_question(anna):
    show(anna, text(1, "Un"), text(2, "Deux"), text(3, "Trois", outgoing=True))
    anna.press(CTRL_SPACE)
    focus_row(anna.panel.messages_list, 0)
    anna.press(CTRL_SPACE, SELECTED)
    assert anna.shown.questions[0][0] == STRINGS["translation_bulk_confirm"].format(count=2, provider=GEMINI)
    anna.engine.answer()
    assert anna.engine.texts == ["Un", "Trois"]
    assert anna.said()[-1] == STRINGS["translation_bulk_done"].format(count=2)


def test_with_nothing_selected_the_key_says_there_is_nothing_to_translate(anna):
    show(anna, text(1))
    anna.press(SELECTED)
    assert anna.said() == [STRINGS["translation_bulk_none"]] and anna.engine.texts == []


def test_signing_out_ends_a_run_without_a_word(anna):
    show(anna, text(1), text(2), focus=0)
    anna.press(ALT_SHIFT_Y)
    anna.said()
    anna.service.authorization_state = "authorizationStateLoggingOut"
    anna.panel._authorization_state("authorizationStateLoggingOut")
    anna.engine.answer()
    assert anna.engine.texts == ["Hello 1"] and anna.said() == []


# ── Automatic translation ───────────────────────────────────────────────────


def test_turning_it_on_for_a_chat_asks_keeps_the_choice_and_translates_the_latest(anna, monkeypatch):
    settings(anna, automatic=True)
    show(anna, text(1, "Un"), text(2, "Deux", outgoing=True))

    menu_of(anna, "messages", monkeypatch, choose=STRINGS["translation_auto_on"])

    assert anna.shown.questions[0][0] == STRINGS["translation_auto_confirm"].format(provider=GEMINI)
    assert anna.app.values[panel_translation.SETTING] == {ANNA_JID: {"provider": "gemini", "enabled": True}}
    anna.engine.answer()
    assert anna.engine.texts == ["Un"] and anna.said() == [STRINGS["translation_auto_chat_enabled"]]
    assert translated("Un") in anna.labels()[0]
    assert STRINGS["translation_auto_off"] in names(menu_of(anna, "messages", monkeypatch))


def arrive(telegram, message):
    telegram.panel._on_event_ui(telegram.panel._connection_generation, TelegramEvent("message", message))


def test_a_message_arriving_in_a_chosen_chat_is_translated_into_its_row(anna):
    settings(anna, automatic=True)
    # Chosen for Telegram's own translation before: not carried over.
    anna.app.values[panel_translation.SETTING] = {ANNA_JID: {"provider": "gemini", "enabled": True},
                                                 f"account:{BASIA}": True}
    show(anna, text(1, "Un"))
    new = text(2, "Salut", date=int(time.time()))

    arrive(anna, new)
    arrive(anna, text(3, "Ciao", chat_id=BASIA, date=int(time.time())))
    anna.engine.answer()

    assert anna.engine.texts == ["Salut"]
    assert not any(STRINGS["translation_result"].split("{")[0] in said for said in anna.said())
    anna.show_messages(text(1, "Un"), new)
    assert translated("Salut") in anna.labels()[-1]


def test_nothing_arriving_is_translated_while_automatic_translation_is_off(anna):
    anna.app.values[panel_translation.SETTING] = {ANNA_JID: {"provider": "gemini", "enabled": True}}
    show(anna, text(1))
    arrive(anna, text(2, "Salut", date=int(time.time())))
    assert anna.engine.texts == []


def test_a_protected_chat_s_messages_are_not_translated_on_arrival(protected):
    settings(protected, automatic=True, scope="all", all_accounts_confirmed=True)
    show(protected, text(1))
    arrive(protected, text(2, "Salut", date=int(time.time())))
    assert protected.engine.texts == []


# ── What other account processes chose, and what may not be read ────────────

OTHER_JID = "telegram:other:5"
NEWS = -1001


def chosen(enabled=True):
    return {"provider": "gemini", "enabled": enabled}


def now_text(number, words_of, **fields):
    return text(number, words_of, date=int(time.time()), **fields)


def test_a_choice_keeps_what_another_account_process_chose_meanwhile(anna, monkeypatch):
    settings(anna, automatic=True)
    anna.app.values[panel_translation.SETTING] = {OTHER_JID: chosen()}
    show(anna, text(1, "Un"))
    assert STRINGS["translation_auto_on"] in names(menu_of(anna, "messages", monkeypatch))
    # Meanwhile another account's process turns its chat off.
    anna.app.values[panel_translation.SETTING] = {OTHER_JID: chosen(False)}

    menu_of(anna, "messages", monkeypatch, choose=STRINGS["translation_auto_on"])

    expected = {OTHER_JID: chosen(False), ANNA_JID: chosen()}
    assert anna.app.values[panel_translation.SETTING] == expected
    assert anna.panel._translation_chats() == expected


def test_choices_that_cannot_be_read_choose_nothing_and_are_read_again(anna, monkeypatch):
    settings(anna, automatic=True)
    anna.app.values[panel_translation.SETTING] = {ANNA_JID: chosen()}
    unreadable = [True]

    def get_strict(key):
        if unreadable[0]:
            raise OSError("in use")
        return anna.app.values.get(key)

    anna.app.get_strict = get_strict
    show(anna, text(1))

    arrive(anna, now_text(2, "Salut"))
    menu_of(anna, "messages", monkeypatch, choose=STRINGS["translation_auto_on"])

    assert anna.engine.texts == [] and anna.shown.questions == []
    assert anna.said() == [STRINGS["telegram_action_failed"]]
    assert anna.app.values[panel_translation.SETTING] == {ANNA_JID: chosen()}
    unreadable[0] = False
    arrive(anna, now_text(3, "Ciao"))
    assert anna.engine.texts == ["Ciao"]


# ── Chats automatic translation never reads ─────────────────────────────────


def test_a_channels_posts_are_never_translated_automatically(anna):
    settings(anna, automatic=True, scope="all", all_accounts_confirmed=True)
    channel = add_supergroup(anna.service, NEWS)
    assert channel is not None and channel.is_channel
    show(anna, text(1))

    arrive(anna, now_text(2, "Salut", chat_id=NEWS))
    arrive(anna, now_text(3, "Ciao"))
    anna.engine.answer()

    assert anna.engine.texts == ["Ciao"]


def test_what_was_queued_is_not_sent_once_the_person_is_blocked(anna):
    settings(anna, automatic=True)
    anna.app.values[panel_translation.SETTING] = {ANNA_JID: chosen()}
    show(anna, text(1))
    arrive(anna, now_text(2, "Un"))
    arrive(anna, now_text(3, "Deux"))  # Waits behind the first.

    anna.service.store_block(ANNA, BLOCK_LIST)
    anna.engine.answer()

    assert anna.engine.texts == ["Un"]
    assert not any("PL" in label for label in anna.labels())


def test_a_request_whose_person_was_blocked_before_it_left_sends_nothing(anna, monkeypatch):
    held = []
    monkeypatch.setattr(translation_actions, "submit", lambda work, done: held.append(work))
    settings(anna, automatic=True)
    anna.app.values[panel_translation.SETTING] = {ANNA_JID: chosen()}
    show(anna, text(1))
    arrive(anna, now_text(2, "Un"))

    anna.service.store_block(ANNA, BLOCK_LIST)

    with pytest.raises(DescriptionError):
        held[0]()  # The request's thread asks again before the text leaves.
    assert anna.engine.texts == []


def test_settings_changed_count_at_once_also_from_another_process_or_off_screen(anna):
    anna.app.values[panel_translation.SETTING] = {ANNA_JID: chosen()}
    show(anna, text(1))
    arrive(anna, now_text(2, "Un"))
    assert anna.engine.texts == []

    settings(anna, automatic=True)  # In Settings, here or in another account's process.
    arrive(anna, now_text(3, "Deux"))

    assert anna.engine.texts == ["Deux"]
    config = anna.panel._translation_settings()
    anna.panel._translation_last_settings = None
    anna.panel._set_translation_view(config)  # What Settings' Apply does, also while Telegram is hidden.
    assert anna.panel._translation_last_settings == config


# ── The menus and keys, as WhatsApp's ───────────────────────────────────────


def test_the_bulk_menus_item_says_a_run_is_under_way_and_its_key_cancels_it(anna, monkeypatch):
    show(anna, text(1, "Un"), text(2, "Deux"), text(3, "Trois"))
    anna.press(CTRL_SPACE)
    focus_row(anna.panel.messages_list, 0)
    anna.press(CTRL_SPACE, SELECTED)
    anna.said()

    menu_of(anna, "messages", monkeypatch, choose=STRINGS["translate_selected"])

    assert anna.said() == [STRINGS["ai_error_busy"]] and anna.panel._bulk_translation is not None
    anna.press(SELECTED)
    assert anna.panel._bulk_translation is None and anna.said() == [STRINGS["translation_bulk_cancelled"]]


def test_alt_shift_y_works_from_the_message_field_too_as_in_whatsapp(anna):
    show(anna, text(1, "Un"), text(2, "Deux"), focus=0)
    anna.focus = anna.panel.composer

    assert anna.press(ALT_SHIFT_Y)

    assert anna.shown.questions[0][0] == STRINGS["translation_bulk_confirm"].format(count=2, provider=GEMINI)
