from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

from cryptography.fernet import Fernet
import pytest
import wx

from core.keyboard_shortcuts import binding_for
from core.shortcut_catalog import SHORTCUTS
from telegram import panel_translation
from telegram.models import ChatKey, ChatPreview, MessagePreview
from telegram.panel_message_view import TelegramMessageViewMixin
from telegram.panel_auto_translation import SETTING, TelegramAutoTranslationMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_translation import TelegramTranslationMixin, telegram_translation_available
from telegram.service import TelegramError, TelegramService
from telegram.transcriptions import TelegramTranscriptions


class TranslationPanel(TelegramTranslationMixin, TelegramMessageViewMixin, TelegramOperationsMixin,
                       TelegramAutoTranslationMixin):
    def __init__(self):
        self.key = ChatKey("telegram", "local", 20)
        self._current_chat = ChatPreview(self.key, "Person", "", 0, 0, True, "chatTypePrivate")
        self.selected = MessagePreview(self.key, 77, "Bonjour", 0, False, "messageText", True)
        self.transport = Mock()
        self._service = TelegramService(self.transport, "local", {}, lambda event: None)
        self._service.chat = lambda key: self._current_chat if key == self._current_chat.key else None
        self.focused = True
        self.auth_pane = SimpleNamespace(IsShown=lambda: False)
        self.messages_pane = SimpleNamespace(IsShown=lambda: True)
        self.messages_list = SimpleNamespace(HasFocus=lambda: self.focused)
        self._history_generation = 1
        self._telegram_translation_pending = None
        self._status_key = "telegram_connected"
        self.i18n = SimpleNamespace(t=lambda key: "Translation: {text}" if key == "translation_result" else key,
                                    language="en-US")
        self.main_window = SimpleNamespace(_app_settings={"message_translation": {"language": "pl"}})
        self.announced = []

    def _set_status(self, key, *, announce=True):
        self._status_key = key
        if announce:
            self.announced.append(key)

    def _selected_message(self):
        return self.selected

    def _properties_for(self, message):
        return {}

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return True

    def complete(self, **payload):
        request = self.transport.send.call_args.args[0]
        self._service.process({"@extra": request["@extra"], **payload})

    def sent(self):
        return [{field: value for field, value in call.args[0].items() if field != "@extra"}
                for call in self.transport.send.call_args_list]


@pytest.fixture
def translation(monkeypatch):
    timers = []

    def timer(milliseconds, callback):
        pending = Mock(fire=callback)
        timers.append(pending)
        return pending

    monkeypatch.setattr(wx, "CallAfter", lambda handler, *args: handler(*args))
    monkeypatch.setattr(wx, "CallLater", timer)
    viewer = Mock()
    monkeypatch.setattr(panel_translation, "show_message_text", viewer)
    return TranslationPanel(), viewer, timers


def test_native_translation_uses_the_same_shortcut_and_respects_protected_content(translation):
    panel, viewer, timers = translation
    binding = next(item for item in SHORTCUTS if item.id == "message_list.translate")
    assert binding_for(binding, {}, panel.i18n.t) == (wx.ACCEL_SHIFT, wx.WXK_RETURN)
    panel._current_chat = replace(panel._current_chat, protected=True)
    panel._translate_telegram_message()
    panel._translate_telegram_message()
    assert panel.announced == ["translation_waiting"]
    assert panel.sent() == [{"@type": "translateMessageText", "chat_id": 20, "message_id": 77,
                             "to_language_code": "pl", "tone": ""}]
    panel.complete(**{"@type": "formattedText", "text": "Cześć", "entities": []})
    viewer.assert_called_once_with(panel.main_window, "Cześć", title="translation_message", allow_copy=False)
    timers[0].Stop.assert_called_once()


@pytest.mark.parametrize(("code", "reason", "status"), [
    (406, "private server details", "telegram_translation_unavailable"),
    (400, "TRANSLATE_REQ_QUOTA_EXCEEDED", "telegram_translation_unavailable"),
    (400, "TO_LANG_INVALID", "telegram_translation_language_invalid"),
    (500, "TRANSLATION_TIMEOUT", "telegram_translation_timeout"),
    (400, "unexpected server details", "telegram_translation_failed"),
])
def test_translator_announces_known_failures_without_raw_tdlib_errors(translation, code, reason, status):
    panel, viewer, _ = translation
    panel._translate_telegram_message()
    panel.complete(**{"@type": "error", "code": code, "message": reason})
    assert panel.announced == ["translation_waiting", status]
    viewer.assert_not_called()


def test_tdlib_error_406_does_not_read_server_error_text():
    class ErrorResponse(dict):
        def get(self, name, *args):
            assert name != "message"
            return super().get(name, *args)

    error = TelegramError.from_response(ErrorResponse(code=406))
    assert error.code == 406 and error.reason is None


def test_unrecognized_language_and_ineligible_messages_do_not_request_translation(translation):
    panel, viewer, _ = translation
    original = panel.selected
    for selected in (replace(original, kind="messageContact"), replace(original, text=" "),
                     replace(original, send_state="messageSendingStatePending"),
                     replace(original, key=replace(original.key, topic_id=21))):
        panel.selected = selected
        assert not telegram_translation_available(panel._current_chat, selected)
        panel._translate_telegram_message()
    panel.selected = original
    panel._current_chat = replace(panel._current_chat, kind="chatTypeSecret")
    panel._translate_telegram_message()
    panel._current_chat = replace(panel._current_chat, kind="chatTypePrivate")
    panel.main_window._app_settings["message_translation"]["language"] = "Invalid setting"
    panel._translate_telegram_message()
    assert panel.announced == ["telegram_translation_language_invalid"]
    panel.transport.send.assert_not_called()
    viewer.assert_not_called()


def saved_transcription(panel, folder, text="Bonjour"):
    """A local transcription kept for message 77, as a run would keep it."""
    panel.main_window.settings = {}
    panel.main_window._telegram_transcriptions = store = TelegramTranscriptions(folder, Fernet.generate_key())
    store.put(panel.selected, {"text": text, "at": 1.0, "model_id": "small", "backend": "faster-whisper"})


def test_transcribe_and_translate_reads_the_local_transcription_instead_of_caption(translation, tmp_path):
    panel, viewer, _ = translation
    saved_transcription(panel, tmp_path)
    panel.selected = replace(panel.selected, kind="messageVoiceNote", text="Caption", file_id=7)
    panel._transcribe_and_translate_telegram()
    # Translated by Telegram, never transcribed by it.
    assert panel.sent() == [{"@type": "translateText", "to_language_code": "pl", "tone": "",
                             "text": {"@type": "formattedText", "entities": [], "text": "Bonjour"}}]
    panel.complete(**{"@type": "formattedText", "text": "Cześć", "entities": []})
    viewer.assert_called_once_with(panel.main_window, "Translation: Cześć\n\ntelegram_original_transcript\nBonjour",
                                  title="translation_message", allow_copy=True)


def test_translated_transcription_is_not_shown_after_focus_moves(translation, tmp_path):
    panel, viewer, _ = translation
    saved_transcription(panel, tmp_path)
    panel.selected = replace(panel.selected, kind="messageVideoNote", text="", file_id=7)
    panel._transcribe_and_translate_telegram()
    panel.focused = False
    panel.complete(**{"@type": "formattedText", "text": "Cześć", "entities": []})
    panel.transport.send.assert_called_once()
    viewer.assert_not_called()


def test_shift_enter_on_a_voice_message_translates_its_local_transcription(translation, tmp_path):
    panel, viewer, _ = translation
    panel.selected = replace(panel.selected, kind="messageVoiceNote", text="", file_id=7)
    assert not telegram_translation_available(panel._current_chat, panel.selected)
    saved_transcription(panel, tmp_path, "Salut")
    panel._translate_telegram_message()
    assert panel.sent()[-1]["text"]["text"] == "Salut"


@pytest.mark.parametrize("change", ["focus", "history", "edit", "timeout"])
def test_translation_result_keeps_focus_after_selection_or_request_changes(translation, change):
    panel, viewer, timers = translation
    panel._translate_telegram_message()
    if change == "focus":
        panel.focused = False
    elif change == "history":
        panel._history_generation += 1
    elif change == "edit":
        panel.selected = replace(panel.selected, text="Changed")
    else:
        timers[0].fire()
        assert panel.announced[-1] == "telegram_translation_timeout"
    panel.complete(**{"@type": "formattedText", "text": "Cześć", "entities": []})
    viewer.assert_not_called()
    assert panel._telegram_translation_pending is None


def test_auto_translation_adds_result_to_current_chat_without_opening_a_dialog(translation):
    panel, viewer, timers = translation
    panel.main_window._app_settings[SETTING] = {"local:20": True}
    panel._telegram_auto_language = panel._telegram_auto_target(panel._current_chat)
    panel._messages = [panel.selected]
    panel._refresh_messages = Mock()
    panel._apply_telegram_auto_translation(panel._current_chat)
    assert panel.sent()[0]["@type"] == "translateMessageText"
    assert panel.sent()[0]["to_language_code"] == "pl"
    panel.complete(**{"@type": "formattedText", "text": "Dzień dobry"})
    assert panel._telegram_translated_body(panel._current_chat, panel.selected, "Bonjour") == (
        "Bonjour | Translation: Dzień dobry")
    panel._refresh_messages.assert_called_once()
    viewer.assert_not_called()
    timers[0].Stop.assert_called_once()
    panel._apply_telegram_auto_translation(panel._current_chat)
    assert len(panel.sent()) == 1
