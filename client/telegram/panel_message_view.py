"""Read full Telegram content using WinZapp's text viewer."""

from __future__ import annotations

from dataclasses import dataclass

import wx
from ui.message_viewer import show_message_text

from .panel_message_actions import copy_allowed, message_identity
from .panel_translation import telegram_translation_allowed, translation_target
from .rich_text import rich_text


@dataclass(frozen=True, slots=True)
class SpeechRequest:
    inline: bool
    language: str | None
    history_generation: int


def telegram_transcription_available(message, properties):
    return bool(message and message.kind in ("messageVoiceNote", "messageVideoNote")
                and (message.transcript or properties.get("can_recognize_speech")))


class TelegramMessageViewMixin:
    def _show_telegram_text(self, message=None):
        message = self._selected_message() if message is None else message
        text = message and (message.text or message.kind == "messageAnimatedEmoji" and message.content_detail)
        if not text:
            return

        def show(full=None):
            show_message_text(self.main_window, full and rich_text(full)[0] or text,
                              allow_copy=copy_allowed(self._current_chat, message, self._properties_for(message)))

        if message.kind == "messageRichMessage" and message.content_detail and self._service is not None:
            key = message_identity(message)
            # Only while the user waits for it: it must not open over something else.
            self._after_operation(self._service.message_action(*key, "getFullRichMessage"), show, fallback=show,
                                  valid=lambda: self._selection_is("messages", *key) and self.messages_list.HasFocus())
        else:
            show()

    def _show_telegram_transcript(self, message):
        show_message_text(self.main_window, message.transcript, title=self.i18n.t("transcription_view"),
                          allow_copy=copy_allowed(self._current_chat, message, self._properties_for(message)))

    def _transcribe_telegram_voice(self, inline=False, translate=False):
        message = self._selected_message()
        key = message_identity(message)
        if self._service is None or key is None or key in self._voice_recognition:
            return
        if not telegram_transcription_available(message, self._properties_for(message) or {}):
            return
        language = None
        if translate:
            if not telegram_translation_allowed(self._current_chat, message):
                return
            language = translation_target(self.main_window, self.i18n.language)
            if not language:
                self._set_status("telegram_translation_language_invalid")
                return
        if message.transcript:
            if language:
                self._request_telegram_translation(message, transcript=True, language=language)
            else:
                self._present_telegram_transcript(message, inline)
            return
        request = SpeechRequest(inline, language, self._history_generation)
        self._voice_recognition[key] = request

        def failed():
            if self.IsBeingDeleted() or self._voice_recognition.get(key) is not request:
                return
            self._voice_recognition.pop(key)
            if request.history_generation == self._history_generation and self._selection_is("messages", *key):
                self._set_status("telegram_action_failed")

        future = self._service.message_action(*key, "recognizeSpeech")
        self._set_status("telegram_transcribing")
        self._after_operation(future, fallback=failed)
        wx.CallLater(60000, failed)

    def _observe_telegram_transcript(self, updated):
        key = message_identity(updated)
        if key not in self._voice_recognition or updated.transcription_state not in (
                "speechRecognitionResultText", "speechRecognitionResultError"):
            return
        request = self._voice_recognition.pop(key)
        if request.history_generation != self._history_generation:
            return
        focused = self._selection_is("messages", *key) and self.messages_list.HasFocus()
        if not updated.transcript:
            if focused:
                self._set_status("telegram_action_failed")
        elif request.language and focused:
            self._request_telegram_translation(updated, transcript=True, language=request.language)
        elif request.inline or (focused and not request.language):
            self._present_telegram_transcript(updated, request.inline)
        else:
            self._set_status("telegram_transcription_ready")

    def _present_telegram_transcript(self, message, inline):
        if not inline:
            self._show_telegram_transcript(message)
            return
        self._inline_transcripts.add(message_identity(message))
        if self._current_chat is not None and self._current_chat.key == message.key:
            self._refresh_messages()
        self._set_status("telegram_transcription_ready")
