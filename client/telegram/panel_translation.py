"""Translate the selected Telegram text or transcript through TDLib."""

from __future__ import annotations

import wx

from app_paths import global_dir
from core.ai_credentials import CredentialError, CredentialStore, store_for_translation
from core.ai_media.errors import DescriptionError
from core.ai_media.service import RequestToken, submit
from core.message_translation import (
    credential_id, not_ready_key, settings_from, translate, translation_model_ready, uses_key,
)

from core.i18n import LANGUAGE_NAMES
from core.text_translation.languages import language_code
from ui.message_viewer import show_message_text

from .panel_message_actions import copy_allowed, message_identity
from .service import TelegramError
from .transcriptions import transcript_text


# WinZapp puts these together: they have no text translateMessageText would find.
ASSEMBLED = ("messageRichMessage", "messageChecklist")


def telegram_translation_allowed(chat, message):
    return bool(chat and message and chat.key == message.key and chat.kind != "chatTypeSecret"
                and message.message_id > 0 and not message.send_state)


def _message_text(message):
    # The display text of a shared contact is assembled from its name and number.
    return "" if message.kind == "messageContact" else message.text.strip()


def telegram_translation_available(chat, message, transcript=""):
    """*transcript*: the message's saved local transcription, translated where it has no text."""
    return telegram_translation_allowed(chat, message) and bool(_message_text(message) or transcript.strip())


def translation_target(window, locale):
    app = getattr(window, "_app_settings", None)
    preferences = app.get("message_translation") if app is not None else None
    target = preferences.get("language") if isinstance(preferences, dict) else ""
    if isinstance(target, str) and target.strip():
        return language_code(target, LANGUAGE_NAMES)
    return "pt-BR" if locale.casefold() == "pt-br" else locale.split("-", 1)[0].lower()


def configured_translation(window):
    app = getattr(window, "_app_settings", None)
    if app is None:
        return settings_from(None)
    try:
        read = getattr(app, "get_snapshot", app.get)
        return settings_from(read("message_translation"))
    except (OSError, RuntimeError, ValueError):
        return settings_from(None)


def _translation_error_status(error):
    if isinstance(error, TelegramError):
        if error.code in (406, 429) or error.reason == "TRANSLATE_REQ_QUOTA_EXCEEDED":
            return "telegram_translation_unavailable"
        if error.reason == "TO_LANG_INVALID":
            return "telegram_translation_language_invalid"
        if error.reason == "TRANSLATION_TIMEOUT":
            return "telegram_translation_timeout"
    return "telegram_translation_failed"


class TelegramTranslationMixin:
    def _translate_telegram_message(self):
        message = self._selected_message()
        if message is not None and telegram_translation_available(
                self._current_chat, message, transcript_text(self.main_window, message)):
            self._request_telegram_translation(message)

    def _translate_with_configured_provider(self):
        message = self._selected_message()
        chat = self._current_chat
        config = configured_translation(self.main_window)
        transcript = transcript_text(self.main_window, message) if message is not None else ""
        if (not self._service or not config.provider or not telegram_translation_available(chat, message, transcript)
                or not copy_allowed(chat, message, self._properties_for(message))):
            return
        if not translation_model_ready(config):
            self._set_status(not_ready_key(config))
            return
        if getattr(self, "_provider_translation_pending", False):
            self._set_status("ai_error_busy")
            return
        text = _message_text(message) or transcript
        service = self._service
        generation, key = self._history_generation, message_identity(message)
        token = RequestToken()

        def work():
            api_key = ""
            if uses_key(config.provider):
                try:
                    provider = credential_id(config)
                    api_key = store_for_translation(CredentialStore(global_dir()), provider).get(provider)
                except CredentialError:
                    raise DescriptionError("credentials") from None
            return translate(config, api_key, text, token)

        def finish(answer, error):
            self._provider_translation_pending = False
            if self.IsBeingDeleted() or self._service is not service:
                return
            if self._status_key == "translation_waiting":
                self._set_status("telegram_connected", announce=False)
            if (generation != self._history_generation or not self.messages_list.HasFocus()
                    or not self._selection_is("messages", *key)):
                return
            current = self._selected_message()
            if (not current or (_message_text(current) or transcript_text(self.main_window, current)) != text
                    or not copy_allowed(self._current_chat, current, self._properties_for(current))):
                return
            if error or not answer:
                self._set_status(error or "telegram_translation_failed")
                return
            show_message_text(self.main_window, answer, title=self.i18n.t("translation_message"), allow_copy=True)

        self._provider_translation_pending = True
        try:
            submit(work, lambda answer, error: wx.CallAfter(finish, answer, error))
        except DescriptionError as error:
            finish(None, error.key)
        else:
            self._set_status("translation_waiting")

    def _request_telegram_translation(self, message, *, transcript=None, language=None):
        """*transcript*: the text of the message's local transcription, to
        translate instead of its own; the saved one where it has no text."""
        service = self._service
        if service is None or not telegram_translation_allowed(self._current_chat, message):
            return
        language = language or translation_target(self.main_window, self.i18n.language)
        if not language:
            self._set_status("telegram_translation_language_invalid")
            return
        if transcript is None and not _message_text(message):
            transcript = transcript_text(self.main_window, message)
        original = transcript.strip() if transcript is not None else _message_text(message)
        if not original:
            return
        key = message_identity(message)
        generation = self._history_generation
        marker = generation, key, language, transcript, original
        if self._telegram_translation_pending == marker:
            return
        self._telegram_translation_pending = marker

        def finish_if_current():
            if self._telegram_translation_pending is not marker:
                return False
            self._telegram_translation_pending = None
            timer.Stop()
            if self._status_key == "translation_waiting":
                self._set_status("telegram_connected", announce=False)
            if (generation != self._history_generation or not self.messages_list.HasFocus()
                    or not self._selection_is("messages", *key)):
                return False
            selected = self._selected_message()
            # A transcription is the message's own, whatever text it carries.
            return bool(selected and (transcript is not None or original == _message_text(selected)))

        def timeout():
            if not self.IsBeingDeleted() and self._service is service and finish_if_current():
                self._set_status("telegram_translation_timeout")

        def display(result):
            translated = result.get("text")
            if not isinstance(translated, str) or not translated.strip():
                self._set_status("telegram_translation_failed")
                return
            if transcript is not None:
                t = self.i18n.t
                translated = f"{t('translation_result').format(text=translated)}\n\n{t('telegram_original_transcript')}\n{original}"
            selected = self._selected_message()
            show_message_text(self.main_window, translated, title=self.i18n.t("translation_message"),
                              allow_copy=copy_allowed(service.chat(message.key), selected,
                                                      self._properties_for(selected)))

        if transcript is not None or message.kind in ASSEMBLED:
            future = service.request({"@type": "translateText", "to_language_code": language, "tone": "",
                                      "text": {"@type": "formattedText", "text": original, "entities": []}})
        else:
            future = service.message_action(*key, "translateMessageText", to_language_code=language, tone="")
        self._set_status("translation_waiting")
        timer = wx.CallLater(45000, timeout)
        self._after_operation(future, display, valid=finish_if_current,
                              fallback=lambda: self._set_status(_translation_error_status(future.exception())))
