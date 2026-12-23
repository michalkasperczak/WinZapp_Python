"""WhatsApp's AI summaries of a Telegram chat's messages.

WhatsApp's items, keys and flow (ui/conversation_panel/summary_actions.py and
the voice step beside it) run here unchanged: "Summarize unread messages with
AI" (Ctrl+Shift+U), "... from here to the end" (Alt+Shift+I) and "...
selected messages" (Ctrl+Alt+Shift+I), the chat lists' "Summarize unread
messages with AI", the button beside the messages once ten or more are
unread, the question about voice messages (local Whisper, one online
provider, or none), the consent, the progress window, and the result window
with its follow-up questions. A photo is "[Image]" with its caption, as in
WhatsApp. What differs:

* **The messages** go to the summary in WhatsApp's shape (ai_messages.shaped()),
  with the local transcriptions kept for them; notes of what happened in the
  chat (someone joined, a message was pinned) are left out.
* **Unread** are the messages from Telegram's unread row on, until the
  focus steps past that row, as WhatsApp's until it steps past its
  separator. From a chat list they are asked of Telegram, newest first, up
  to the summary's limit; the chat stays unread.
* **Voice messages** are transcribed as a bulk run transcribes them
  (panel_bulk_transcription.py) and their texts kept the same way; online,
  their audio comes from TDLib.
* **Protected content**: where Telegram lets nothing be saved or copied out
  of the chat, nothing is sent: the items stay and say so. A message that
  alone cannot be saved is left out, and the window says how many were
  (UNSAVED_I18N_KEY).
* **Hidden** is a blocked person's chat, as a locked WhatsApp chat is while
  the vault is closed, and so is a chat whose account signed out: the summary
  stops without a word about it.

Nothing here logs a chat, a message id or a word of the text.
"""

from __future__ import annotations

from dataclasses import replace

import wx

from core.ai_media.summary import MAX_MESSAGES, button_offered, is_voice_message, message_text, voice_text
from ui.conversation_panel.summary_actions import SummaryActionsMixin
from ui.conversation_panel.summary_voice import SummaryVoiceMixin, _VoiceRun
from ui.conversation_panel.summary_voice_choice import SummaryVoiceChoiceMixin
from ui.conversation_panel.summary_voice_online import SummaryVoiceOnlineMixin
from ui.dialogs.ai_result_dialog import AIResultDialog

from . import transcriptions
from .ai_messages import ai_mime, media_loader, shaped, summarizable, summary_jid
from .models import message_from_td
from .panel_action_catalog import Action
from .panel_ai_media import PROTECTED_I18N_KEY, CountedWindow, chat_protected, live
from .panel_bulk_transcription import _flow
from .panel_message_actions import copy_allowed
from .presentation import sender_label

#: Said in the result window when messages Telegram lets nobody save were left out.
UNSAVED_I18N_KEY = "telegram_ai_summary_unsaved"


def end_ai_summary(panel):
    """Signing out: a summary's question or voice step under way ends, with
    no word said (its chat is hidden)."""
    SummaryActionsMixin.close_summary_consent(panel)
    SummaryVoiceMixin._cancel_summary_voice_now(panel)


class TelegramSummaryDialog(CountedWindow, AIResultDialog):
    """WhatsApp's result window for a Telegram summary: it says and sends
    nothing more once the chat is hidden or the account signed out."""

    def _valid(self):
        return super()._valid() and not self.panel._summary_hidden(self.session.identity[1])


class TelegramVoiceRun(_VoiceRun):
    """WhatsApp's voice step, with the Telegram messages its records stand for
    and the store their texts go to (what a bulk run's has)."""

    def __init__(self, panel, key, jid, to_run, outcome, on_done, follows_open_chat, choice, messages):
        super().__init__(jid, to_run, outcome, on_done, follows_open_chat, choice)
        self._panel = panel
        self.key = key
        #: {message id as shaped() writes it: the message}.
        self.messages = messages
        self.store = transcriptions.store_of(panel.main_window)
        self.generation = getattr(self.store, "generation", None)
        #: Nothing protected is summarized (TelegramAISummaryMixin._on_summarize_messages()).
        self.protected = frozenset()

    def message(self, msg):
        return self.messages.get((msg.get("key") or {}).get("id", ""))

    def same_account(self) -> bool:
        return self.store is not None and self.store.generation == self.generation

    def hidden(self, main_window) -> bool:
        return self._panel._summary_hidden(self.jid)

    def keep(self, panel, msg, result):
        panel._keep_run_transcription(self, msg, result)


class TelegramAISummaryMixin(SummaryActionsMixin, SummaryVoiceMixin, SummaryVoiceChoiceMixin,
                             SummaryVoiceOnlineMixin):
    _summary_dialog_type = TelegramSummaryDialog
    #: The summary under way: its connection, chat and messages, and how
    #: many of them Telegram let nobody save.
    _summary_service = None
    _summary_chat = None
    _summary_target = None
    _summary_previews = {}
    _summary_unsaved = 0
    #: The connection a chat list's unread messages are being asked of.
    _summary_fetching = None

    def _ai_summary_actions(self, selected):
        """WhatsApp's three items. The keys always answer, saying why when
        there is nothing to summarize; the items are there when there is.
        Alt+Shift+I works from the message field too, on the message focused
        in the list, as in WhatsApp."""
        opened = self._current_chat is not None
        unread = from_here = chosen = ()
        offered = opened and self._offers().summary_ready()
        if offered:  # The lists only while Online AI can take text.
            unread = self._summary_unread_messages()
            from_here = self._summary_messages_from(selected)
            chosen = self._summary_selected_messages()
        return (
            Action("summarize_unread", "ai_summary_unread_menu", "_on_summary_action", opened,
                   ("messages.ID_SUMMARIZE_UNREAD",), context=offered and bool(unread)),
            Action("summarize_from_here", "ai_summary_from_here_menu", "_on_summary_from_here_shortcut", opened,
                   ("messages.ID_SUMMARIZE_FROM_HERE",), context=offered and bool(from_here)),
            Action("summarize_selected", "ai_summary_selected_menu", "_on_summary_selected_shortcut", opened,
                   ("messages.ID_SUMMARIZE_SELECTED",), list_only=True, context=offered and bool(chosen)),
        )

    def _summary_button_action(self):
        """WhatsApp's button beside the messages: there once ten or more
        are unread and Online AI can take text."""
        unread = ()
        if self._current_chat is not None and self._offers().summary_ready():
            unread = self._summary_unread_messages()
        return Action("summary_button", "ai_summary_button", "_on_summary_action",
                      bool(unread) and button_offered(len(unread)), button=True, context=False)

    def _summary_chat_action(self, chat, view):
        """The chat lists' item, as WhatsApp's: a chat with unread messages,
        summarized without opening it."""
        offered = bool(chat and chat.unread_count and self._service and live(self, chat.key, self._service)
                       and self._offers().summary_ready())
        return Action("summarize_unread_chat", "ai_summary_unread_menu", "_summarize_unread_chat", offered,
                      args=(view,))

    # ── Which messages (Telegram's, oldest first) ────────────────────────────

    def _summary_rows_from(self, index):
        return [row.message for row in self._message_rows[index:]
                if row.message is not None and summarizable(row.message)]

    def _summary_unread_messages(self):
        index, chat = self._unread_row, self._current_chat
        if index is None or chat is None or getattr(self, "_unread_passed", None) == (chat.key, self._unread_after):
            return []  # Read once the focus stepped past the unread row (_note_unread_passed()).
        return self._summary_rows_from(index)

    def _summary_messages_from(self, message):
        if message is None:
            return []
        index = next((index for index, row in enumerate(self._message_rows)
                      if row.message is not None and row.message.message_id == message.message_id), None)
        return [] if index is None else self._summary_rows_from(index)

    def _summary_selected_messages(self):
        if not self._selected_items("messages"):
            return []
        return [message for message in self._selected_message_list() if summarizable(message)]

    def _summary_offered(self, config=None) -> bool:
        if not self._summary_open_jid() or not self._summary_unread_messages():
            return False
        if config is None:
            _app, config = self._ai_settings()
        return self._summary_ready(config)

    def _on_summary_from_here_shortcut(self, event=None):
        self._on_summarize_messages(self._summary_messages_from(self._selected_message()), follows_open_chat=True)

    # ── Whose messages ───────────────────────────────────────────────────────

    def _summary_open_jid(self):
        chat = self._current_chat
        if chat is None or self.IsBeingDeleted() or not self.IsShownOnScreen() or not self.messages_pane.IsShown():
            return ""
        return summary_jid(chat.key)

    def _summary_hidden(self, jid):
        key = self._summary_chat
        return key is None or summary_jid(key) != jid or not live(self, key, self._summary_service)

    def _summary_extra_notices(self):
        count = self._summary_unsaved
        return (self.i18n.t(UNSAVED_I18N_KEY).format(count=count),) if count else ()

    # ── From a chat list ─────────────────────────────────────────────────────

    def _summarize_unread_chat(self, view):
        """The chat's unread messages, asked of Telegram page by page, newest
        first, without opening the chat: it stays unread. They are summarized
        only while the chat is still the one chosen in its list and the focus
        is still there; one chat at a time. (WhatsApp reads its own database
        at once and says nothing before the summary's window.)"""
        chat, service = self._chat_in_view(view), self._service
        if chat is None or not chat.unread_count or not live(self, chat.key, service):
            return
        if self._summary_fetching is service:
            self.main_window.output(self.i18n.t("ai_error_busy"), interrupt=True)
            return
        combined = getattr(self.main_window, "combined_chats_panel", None)
        control = combined.list if view == "shared_chats" and combined is not None else self.chats_list
        key, after, found = replace(chat.key, topic_id=None), chat.last_read_inbox_id or 0, {}
        self._summary_fetching = service

        def ask(before):
            try:
                future = service.history(key, before_message_id=before, limit=100)
            except ValueError:
                self._summary_fetching = None
                return
            future.add_done_callback(lambda done: wx.CallAfter(answered, before, done))

        def answered(before, done):
            if self._summary_fetching is service:
                self._summary_fetching = None
            if not (self._service is service and live(self, key, service) and self._selection_is(view, key)
                    and control.HasFocus()):
                return  # Late: nothing opens for a chat no longer chosen, or with the focus elsewhere.
            try:
                page = [message_from_td(item, self.account_id) for item in done.result().get("messages") or ()
                        if item and item.get("chat_id") == key.chat_id and item.get("id")]
            except Exception:
                self._set_status("telegram_history_failed")
                return
            new = [message for message in page if message.message_id > after
                   and (not before or message.message_id < before) and message.message_id not in found]
            found.update((message.message_id, message) for message in new)
            oldest = min((message.message_id for message in page), default=0)
            if new and oldest > after and len(found) < MAX_MESSAGES:
                self._summary_fetching = service
                ask(oldest)
                return
            unread = sorted((message for message in found.values() if summarizable(message)),
                            key=lambda message: (message.date, message.message_id))
            self._on_summarize_messages(unread, chat=service.chat(key) or chat)
        ask(0)

    # ── Request ──────────────────────────────────────────────────────────────

    def _on_summarize_messages(self, messages, *, jid=None, chat=None, follows_open_chat=None):
        """*messages* (Telegram's) of the open chat, or of *chat* from a
        chat list, to WhatsApp's summary, in its shape."""
        target = chat or self._current_chat
        if self._summary_voice_running() or target is None:
            return
        _app, config = self._ai_settings()
        allowed = [message for message in messages if copy_allowed(target, message, self._properties_for(message))]
        if self._summary_ready(config) and (chat_protected(self, target, messages) or messages and not allowed):
            self.main_window.output(self.i18n.t(PROTECTED_I18N_KEY), interrupt=True)
            return
        self._summary_service, self._summary_chat, self._summary_target = self._service, target.key, target
        self._summary_unsaved = len(messages) - len(allowed)
        jid = self._summary_open_jid() if chat is None else summary_jid(target.key)
        if not jid or self._summary_hidden(jid):
            return
        self._summary_previews = {str(message.message_id): message for message in allowed}
        store = transcriptions.store_of(self.main_window)
        rows = [shaped(message, store.get(message) if store is not None and transcriptions.transcribable(message)
                       else None) for message in allowed]
        super()._on_summarize_messages(rows, jid=jid, chat=chat, follows_open_chat=chat is None)

    def _summary_voice_decide(self, app, config, jid, count):
        choice = super()._summary_voice_decide(app, config, jid, count)
        return None if self._summary_hidden(jid) else choice

    def _summary_voice_online_consent(self, app, config, jid, choice, count) -> bool:
        return super()._summary_voice_online_consent(app, config, jid, choice, count) and not self._summary_hidden(jid)

    def _summary_voice_new_run(self, jid, to_run, outcome, on_done, follows_open_chat, choice):
        _flow()  # Here, not first on the run's thread.
        return TelegramVoiceRun(self, self._summary_chat, jid, to_run, outcome, on_done, follows_open_chat, choice,
                                self._summary_previews)

    def _summary_voice_loader(self, msg, run):
        message = run.message(msg)
        return media_loader(self, message, "audio"), ai_mime(message)

    # ── The lines ────────────────────────────────────────────────────────────

    def _extract_timestamp(self, row):
        return row.get("messageTimestamp") or None

    def _summary_sender(self, row, chat):
        message = self._summary_previews.get((row.get("key") or {}).get("id", ""))
        target = self._summary_target
        if message is None or target is None:
            return ""
        return sender_label(self.main_window, self._service, target, message) or target.title

    def _summary_text_of(self, row, voice_texts):
        if is_voice_message(row):
            return voice_text(voice_texts.get((row.get("key") or {}).get("id", "")))
        return message_text(row)

    # ── Afterwards ───────────────────────────────────────────────────────────

    def _restore_focus_after_ai(self, identity, locked):
        if self._summary_open_jid() == identity[1]:
            self.messages_list.SetFocus()

    def close_ai_media(self, *, locked_only=False):
        """As WhatsApp's: a summary's question and voice step end with it."""
        if not locked_only:
            self.close_summary_consent()
            self.cancel_summary_voice()
        super().close_ai_media(locked_only=locked_only)
