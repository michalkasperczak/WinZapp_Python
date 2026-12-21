"""Read full Telegram content using WinZapp's text viewer, and transcribe it on this computer."""

from __future__ import annotations

from ui.message_viewer import show_message_text

from . import transcriptions
from .panel_message_actions import copy_allowed, message_identity
from .panel_translation import telegram_translation_allowed, translation_target
from .rich_text import rich_text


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

    # -- Local transcription, as in WhatsApp (telegram/transcription_flow.py) --
    # Imported when used, as WhatsApp's own keys do: the flow pulls in the
    # model store, and nobody should pay for that before transcribing anything.

    def _telegram_inline_transcription(self, message):
        return transcriptions.row_text(self.main_window, message)

    def _transcribe_telegram_message(self):
        """Alt+Shift+T: the saved transcription in a window, or a run."""
        from .transcription_flow import open_or_transcribe

        if (message := self._selected_message()) is not None:
            open_or_transcribe(self, message)

    def _telegram_inline_toggle(self):
        """Alt+Shift+N: whatever Enter and Space do not do on the message."""
        message = self._selected_message()
        if message is None:
            return
        if transcriptions.enter_transcribes(self, message):
            self._activate_message(message, transcribes=False)
        else:
            self._transcribe_telegram_inline(message)

    def _transcribe_telegram_inline(self, message=None):
        from .transcription_flow import transcribe_inline

        if (message := message or self._selected_message()) is not None:
            transcribe_inline(self, message)

    def _transcribe_telegram_again(self):
        from .transcription_flow import transcribe_again

        if (message := self._selected_message()) is not None:
            transcribe_again(self, message)

    def _delete_telegram_transcription(self):
        from .transcription_flow import delete_transcription

        if (message := self._selected_message()) is None:
            return
        if not transcriptions.holds_transcription(self.main_window, message):
            # Never a silent no-op, as in WhatsApp (transcription_delete.py).
            self.main_window.output(self.i18n.t("transcription_none_to_delete"), interrupt=True)
            return
        delete_transcription(self, message)

    def _transcribe_and_translate_telegram(self):
        from .transcription_flow import transcribe_and_translate

        message = self._selected_message()
        if message is None or not telegram_translation_allowed(self._current_chat, message):
            return
        language = translation_target(self.main_window, self.i18n.language)
        if not language:
            self._set_status("telegram_translation_language_invalid")
            return
        text = transcriptions.transcript_text(self.main_window, message)
        if text:
            self._request_telegram_translation(message, transcript=text, language=language)
        else:
            transcribe_and_translate(self, message, language)
