"""WhatsApp's text translation of Telegram messages.

WhatsApp's items, keys and flow (ui/conversation_panel/translation_actions.py,
translation_backlog.py, translation_to_end.py) run here unchanged, with the
provider and display mode chosen in Settings: "Translate message"
(Shift+Enter), "Translate from here to the end" (Alt+Shift+Y; while a run is
going, "Cancel translating the messages"), "Translate the selected messages"
(Ctrl+Alt+Shift+Y) and automatic translation, of the chats chosen or of all,
with its consent, queue and daily limit. What differs:

* **The messages** are Telegram's text messages, in WhatsApp's record shape
  (record()). A voice message or a video reads as its local transcription:
  the saved one; "Translate message" on one that has none transcribes it on
  this computer first (transcription_flow.transcribe_and_translate()).
* **Protected content**: what Telegram lets nobody save or copy is never sent
  out; the items say so (PROTECTED_I18N_KEY). The offline model, which sends
  nothing, still translates it, into a window that copies nothing.
* **Hidden** is a blocked person's chat, a signed-out account, or a chat the
  user left: an answer for it is dropped without a word, as a locked WhatsApp
  chat's is once the vault closes.
* **Automatic translation** never reads a channel's posts (WhatsApp's leaves
  its channels out), a blocked person's chat or protected content
  (automatic_chat()); asked when a message is queued, when the queue takes
  it, and on the request's thread before the text leaves, as WhatsApp asks
  again there whether the chat is locked. (There are no secret chats:
  session.py turns them off.)
* **The chats chosen** for automatic translation are kept in the app
  settings (SETTING), by chat_jid(): Telegram has no WhatsApp database. Each
  choice is written into what is stored then, so that other account
  processes' choices stay. Those chosen for Telegram's own translation before
  are not carried over.

Nothing here logs a chat, a message id or a word of the text.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import replace
import logging

import wx

from core.message_translation import (
    MAX_TEXT_CHARS, chat_allows_automatic, not_ready_key, sends_text_out, translated_body, translation_model_ready,
)
from ui.conversation_panel.translation_actions import TranslationActionsMixin
from ui.conversation_panel.translation_backlog import _MAX_SELECTED, TranslationBacklogMixin
from ui.conversation_panel.translation_to_end import TranslationToEndMixin
from ui.dialogs.translation_settings import ORDER
from ui.message_viewer import show_message_text

from . import transcriptions
from .ai_messages import chat_jid
from .models import ChatKey, message_from_td
from .panel_action_catalog import Action
from .panel_ai_media import PROTECTED_I18N_KEY, chat_protected, live
from .panel_message_actions import copy_allowed

#: {chat_jid(): {"provider": ..., "enabled": ...}}, as WhatsApp keeps its
#: chats' choices. Entries of Telegram's own translation (True) are dropped.
SETTING = "telegram_automatic_translation_chats"
#: The Telegram message a record() stands for.
PREVIEW = "telegramMessage"
#: Voice messages transcribed to be translated, while their text is needed.
_TRANSCRIPTS = 64


def identity(message):
    """WhatsApp's message_identity() of record(*message*)."""
    return chat_jid(message.key), str(message.message_id)


def record(message, text) -> dict:
    """*message* as WhatsApp's translation reads one: *text* is its text."""
    jid, message_id = identity(message)
    return {
        "key": {"remoteJid": jid, "id": message_id, "fromMe": bool(message.is_outgoing)},
        "messageType": "conversation",
        "message": {"conversation": text},
        "messageTimestamp": message.date,
        PREVIEW: message,
    }


def choices(stored) -> dict:
    """The chats' choices as WhatsApp's code reads them; Telegram's own
    translation's (True) are left out."""
    return {jid: entry for jid, entry in (stored.items() if isinstance(stored, dict) else ())
            if isinstance(entry, dict)}


def jid_key(jid):
    """The chat chat_jid() made *jid* of, or None."""
    prefix, _, rest = str(jid).partition(":")
    account, _, chat_id = rest.rpartition(":")
    try:
        return ChatKey("telegram", account, int(chat_id)) if prefix == "telegram" and account else None
    except ValueError:
        return None


def automatic_chat(panel, key):
    """The chat *key* while automatic translation may read it, or None: not
    a channel, a blocked person's, nor one of a connection that is not the
    panel's now. On any thread: the service's lists are behind its lock."""
    try:
        service = panel._service
    except RuntimeError:
        return None  # The panel is gone.
    if key is None or not live(panel, key, service):
        return None
    try:
        chat = service.chat(replace(key, topic_id=None))
    except ValueError:
        return None  # Another account's.
    return None if chat is None or chat.is_channel else chat


def translate_arrival(panel, raw) -> None:
    """A message that just arrived (TDLib's updateNewMessage), for automatic
    translation, as WhatsApp's main window hands it each received text. The
    settings are read for each, as WhatsApp's are: what Settings changed in
    another account's process counts at once."""
    try:
        if raw.get("is_outgoing") or (raw.get("content") or {}).get("@type") != "messageText":
            return
        if not panel._translation_settings().automatic:
            return
        panel._auto_translate(message_from_td(raw, panel.account_id))
    except Exception as exc:
        # Whatever this does must never cost the arrival of a message.
        logging.warning("[translation] could not queue an automatic Telegram translation: %s",
                        type(exc).__name__)


def end_translations(panel) -> None:
    """Signing out, or the connection closed: what was translated is
    forgotten, a run or request under way ends without a word (its answer
    finds no chat), and the translation window closes."""
    state = panel.__dict__
    for name in ("_translation_results", "_translation_transcripts", "_translation_backlog_keys"):
        state.pop(name, None)
    if state.get("_translation_queue"):
        state["_translation_queue"].clear()
    state["_bulk_translation"] = None
    dialog = state.get("_translation_dialog")
    if dialog is not None:
        dialog[0].EndModal(wx.ID_CANCEL)


class TelegramTranslationMixin(TranslationActionsMixin, TranslationBacklogMixin, TranslationToEndMixin):
    _bulk_translation = None

    # ── The items ────────────────────────────────────────────────────────────

    def _translation_actions(self, selected):
        """"Translate message" and "Translate from here to the end", or the
        run's cancellation, as WhatsApp's menu has them."""
        running = self._bulk_translation is not None
        connected = bool(self._service and self._current_chat)
        text = connected and bool(self._translation_text(selected))
        return (
            Action("translate", "translation_message", "_on_telegram_translate",
                   text or connected and transcriptions.transcribable(selected), ("message_list.translate",),
                   list_only=True),
            # From the message field too, on the message focused in the list, as in WhatsApp.
            Action("translate_from_here", "translation_bulk_cancel_menu" if running else "translate_from_here",
                   "_on_translate_from_here_shortcut", running or connected,
                   ("messages.ID_TRANSLATE_FROM_HERE",), context=running or text),
        )

    def _auto_translation_action(self, chat, view):
        """WhatsApp's chat item: there while Settings turn automatic
        translation on with an engine, in a chat it may read."""
        config = self._offers().translation
        offered = bool(chat and self._service and config.automatic and config.provider in ORDER
                       and automatic_chat(self, chat.key) is not None)
        on = offered and self._automatic_translation_enabled(chat_jid(chat.key), config)
        return Action("auto_translation", "translation_auto_off" if on else "translation_auto_on",
                      "_toggle_telegram_auto_translation", offered, args=(view,))

    def _toggle_telegram_auto_translation(self, view):
        chat = self._chat_in_view(view)
        if chat is None or automatic_chat(self, chat.key) is None:
            return
        jid, config = chat_jid(chat.key), self._translation_settings()
        try:
            if (self._sends_out(config) and chat_protected(self, chat)
                    and not self._automatic_translation_enabled(jid, config)):
                self._say_protected()
                return
            self._toggle_translation_chat(jid, config)
        except (OSError, RuntimeError, ValueError):
            # The choices could not be read or written: nothing was changed.
            self._set_status("telegram_action_failed")
        finally:
            self._forget_offers()

    def _say_protected(self):
        self.main_window.output(self.i18n.t(PROTECTED_I18N_KEY), interrupt=True)

    # ── Which messages ───────────────────────────────────────────────────────

    def _translation_text(self, message) -> str:
        """What translating *message* reads: a text message's text, or a
        voice message's or a video's local transcription; "" for the rest."""
        if message is None:
            return ""
        if message.kind == "messageText":
            return message.text.strip()
        if not transcriptions.transcribable(message):
            return ""
        made = self.__dict__.get("_translation_transcripts") or {}
        return made.get(identity(message)) or transcriptions.transcript_text(
            self.main_window, message)

    @staticmethod
    def _sends_out(config) -> bool:
        return bool(config.provider) and sends_text_out(config.provider)

    def _translation_refused(self, chat, message, config) -> bool:
        """Protected content, which no engine sending text out may read."""
        return self._sends_out(config) and (
            chat_protected(self, chat, (message,)) or not copy_allowed(chat, message, self._properties_for(message)))

    def _translation_records(self, messages, *, received=False):
        """WhatsApp's records of *messages* that hold text it translates, and
        whether Telegram's protection kept any out."""
        chat, config = self._current_chat, self._translation_settings()
        rows, kept_out = [], False
        if chat is None:
            return rows, kept_out
        online = self._sends_out(config)
        refused = online and chat_protected(self, chat, messages)
        for message in messages:
            text = self._translation_text(message)
            if not text or len(text) > MAX_TEXT_CHARS or (received and message.is_outgoing):
                continue
            if refused or online and not copy_allowed(chat, message, self._properties_for(message)):
                kept_out = True
                continue
            rows.append(record(message, text))
        return rows, kept_out

    def _translation_messages(self):
        return self._translation_records(self._messages)[0]

    def _translation_message(self, key):
        # Any length: an answer to a text too long is the engine's refusal, said.
        message = next((message for message in self._messages if identity(message) == key), None)
        text = self._translation_text(message)
        return record(message, text) if text else None

    def _translation_open_jid(self):
        chat = self._current_chat
        if (chat is None or self.IsBeingDeleted() or not self.IsShownOnScreen() or not self.messages_pane.IsShown()
                or not live(self, chat.key, self._service)):
            return ""
        return chat_jid(chat.key)

    def _translation_chat_hidden(self, jid):
        return jid != self._translation_open_jid()

    def _translation_chat_key(self, jid):
        return jid

    @staticmethod
    def _is_separator(_record):
        return False  # Telegram's unread row is no message.

    # ── Translate message (Shift+Enter) ──────────────────────────────────────

    def _on_telegram_translate(self):
        message, chat = self._selected_message(), self._current_chat
        if message is None or chat is None:
            return
        config = self._translation_settings()
        if self._translation_refused(chat, message, config):
            self._say_protected()
            return
        text = self._translation_text(message)
        if text:
            self._on_translate_message(record(message, text))
        elif transcriptions.transcribable(message):
            self._transcribe_to_translate(message, config)

    def _transcribe_to_translate(self, message, config):
        """A voice message without a transcription: transcribed on this
        computer first, once translating it can be started at all."""
        from .transcription_flow import transcribe_and_translate

        t, say = self.i18n.t, self.main_window.output
        if not config.provider:
            say(t("translation_not_configured"))
        elif not translation_model_ready(config):
            say(t(not_ready_key(config)))
        elif getattr(self, "_manual_translation", None) is not None:
            say(t("ai_error_busy"))
        else:
            transcribe_and_translate(self, message, lambda text: self._translate_transcript(message, text))

    def _translate_transcript(self, message, text):
        """The local transcription just made of *message*, translated: kept
        while the answer is awaited, also when it is not saved."""
        text = text.strip()
        if not text:
            return
        made = self.__dict__.setdefault("_translation_transcripts", OrderedDict())
        made[identity(message)] = text
        while len(made) > _TRANSCRIPTS:
            made.popitem(last=False)
        self._on_translate_message(record(message, text))

    # ── Several messages ─────────────────────────────────────────────────────

    def _start_telegram_translation(self, messages, *, received=False):
        rows, kept_out = self._translation_records(messages, received=received)
        if kept_out and not rows:
            self._say_protected()
            return
        self._start_bulk_translation(rows[:_MAX_SELECTED])

    def _on_mass_translate_messages(self, event=None):
        self._start_telegram_translation(self._selected_message_list())

    def _message_at_selection(self):
        return self._selected_message()

    def _on_translate_from_here(self, msg):
        """Received messages from *msg* to the newest, as WhatsApp's run."""
        messages = self._messages
        index = next((index for index, message in enumerate(messages)
                      if msg is not None and message.message_id == msg.message_id), None)
        self._start_telegram_translation(() if index is None else messages[index:], received=True)

    # ── Automatic translation ────────────────────────────────────────────────

    def _translation_chats(self):
        """The chats' choices, read once: this account's are changed only
        here (_save_translation_chats()). A read that fails raises, and is
        not kept: it is never "no chat chosen"."""
        cached = self.__dict__.get("_translation_opt_in")
        if cached is None:
            app = self._translation_app()
            stored = getattr(app, "get_strict", app.get)(SETTING)
            cached = self.__dict__.setdefault("_translation_opt_in", choices(stored))
        return cached

    def _save_translation_chats(self, saved):
        """Only what changed is written, into the choices as stored then:
        what another account's process chose meanwhile stays. What was
        written is what counts from then on."""
        before = self._translation_chats()
        changed = {jid: entry for jid, entry in saved.items() if before.get(jid) != entry}
        dropped = [jid for jid in before if jid not in saved]

        def merge(stored):
            merged = choices(stored)
            for jid in dropped:
                merged.pop(jid, None)
            merged.update(changed)
            return merged
        return choices(self._translation_app().update(SETTING, merge))

    def _automatic_translation_enabled(self, jid, config):
        # No vault: a chat automatic translation never reads is asked about
        # here (automatic_chat()), also on the request's thread.
        if not config.automatic or not config.provider or automatic_chat(self, jid_key(jid)) is None:
            return False
        try:
            return chat_allows_automatic(config, self._translation_chats(), (jid,))
        except (OSError, RuntimeError, ValueError):
            return False  # Choices that cannot be read choose nothing.

    def _automatic_translation_may_be_enabled(self, jid, config):
        return self._automatic_translation_enabled(jid, config)

    def _translation_candidate(self, message, config):
        """WhatsApp's rule, and Telegram's: the chat is one automatic
        translation reads, and nothing Telegram lets nobody save is sent out.
        Also asked on the request's thread, just before the text leaves."""
        preview = message.get(PREVIEW)
        if preview is None or not super()._translation_candidate(message, config):
            return False
        chat = automatic_chat(self, preview.key)
        return chat is not None and not (
            self._sends_out(config) and not copy_allowed(chat, preview, self._properties_for(preview)))

    def _next_translation_entry(self):
        """WhatsApp's, with Telegram's protection asked again, from all the
        open chat shows of it, when the queue takes the message."""
        while (entry := super()._next_translation_entry()) is not None:
            preview = entry[4][PREVIEW]
            chat = automatic_chat(self, preview.key)
            if chat is not None and not self._translation_refused(chat, preview, entry[3]):
                return entry
        return None

    def _auto_translate(self, message):
        """*message* to WhatsApp's automatic queue, where its chat is one
        automatic translation reads and Telegram does not protect it."""
        chat = automatic_chat(self, message.key)
        text = self._translation_text(message)
        if chat is None or not text or self._translation_refused(chat, message, self._translation_settings()):
            return
        self._maybe_auto_translate(chat_jid(message.key), record(message, text))

    def _set_translation_view(self, config):
        """Settings applied (also while Telegram is not on screen), or an
        answer shown: these are the settings last read from then on, and
        the items are offered by them."""
        super()._set_translation_view(config)
        self._translation_last_settings = config
        self._forget_offers()

    def resume_automatic_translation(self):
        super().resume_automatic_translation()
        self._forget_offers()  # Any Settings applied: Online AI's too,
        self._refresh_action_buttons()  # and the Describe and Summarize buttons follow at once.

    def _translate_focused_recent(self, jid=None):
        """Settings turned automatic translation on: the focused message too."""
        message = self._selected_message()
        if message is not None and self._translation_open_jid() and not message.is_outgoing:
            self._auto_translate(message)

    def _rerender_messages_list_rows(self):
        if self._current_chat is not None and self.messages_pane.IsShown():
            self._refresh_messages()

    # ── How the answer is shown ──────────────────────────────────────────────

    def _translation_for_reading(self, message, answer):
        return answer

    def _refresh_message_rows_by_ids(self, ids):
        self._refresh_messages()

    def _update_read_more_button(self, index):
        pass

    def _telegram_translated_body(self, chat, message, original):
        """The row with its translation, by the display mode of Settings. A
        voice message keeps what it is, with the translation after it."""
        results = getattr(self, "_translation_results", None)
        text = self._translation_text(message) if results else ""
        if not text:
            return original
        framed = None
        if message.kind != "messageText":
            def framed(answer):
                return f'{original} | {self.i18n.t("translation_result").format(text=answer)}'
        return translated_body(original, results, record(message, text), self.i18n.t,
                               getattr(self, "_translation_display", None), framed=framed)

    def _show_translation(self, answer, *, original, same, jid):
        """WhatsApp's window, or, for protected content the offline model
        translated, the read-only one: Telegram lets nothing of it be copied."""
        chat = self._current_chat
        if chat is not None and not chat_protected(self, chat) and all(
                copy_allowed(chat, message, self._properties_for(message)) for message in self._messages
                if identity(message) in getattr(self, "_translation_results", {})):
            super()._show_translation(answer, original=original, same=same, jid=jid)
            return
        t = self.i18n.t
        show_message_text(self.main_window, f'{t("translation_same_language")}\n\n{answer}' if same else answer,
                          title=t("translation_message"), allow_copy=False)
