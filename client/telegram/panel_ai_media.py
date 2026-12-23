"""Ctrl+Shift+I on a Telegram message: WhatsApp's AI window.

WhatsApp's item and key (ui/conversation_panel/ai_actions.py): "Describe" a
photo, a still sticker or a video (a GIF and a video message too), "Transcribe
with online AI" a voice message or an audio file, "Convert to accessible text"
a PDF, offered while Online AI is on and a provider with a key takes the kind.
The window is WhatsApp's (ui/dialogs/ai_result_dialog.py), with its consent,
follow-up questions, Copy and "Put in the message line"; what differs:

* **The media** comes from TDLib (ai_messages.media_loader()), never more
  than the kind's limit.
* **Protected content**: where Telegram lets nothing be saved or copied out
  of the chat, nothing of it goes to an AI provider either; the item stays,
  and says so.
* **"Put in the message line"** keeps the text in Telegram's store of local
  transcriptions (transcriptions.py), as Alt+Shift+N's text is kept.
* **The window lives** while the account it was opened on is signed in and
  the person is not blocked (blocked is hidden, as a locked WhatsApp chat is
  while the vault is closed): after that it neither speaks nor sends.
* **The item's settings** (Online AI's, the providers with a key, the
  translation's) are read once per focused message, as WhatsApp reads them
  once per focused row: the items are asked for on every key press
  (Offers, TelegramAIMediaMixin._offers()).

Nothing here logs a chat, a message id or a word of the answer.
"""

from __future__ import annotations

from dataclasses import dataclass

from app_paths import active_account_id, global_dir
from core.ai_credentials import CredentialStore
from core.ai_media import config as ai_config
from core.ai_media.config import MENU_KEY
from core.transcription import stored as stored_transcription
from ui.conversation_panel.ai_actions import AIActionsMixin
from ui.dialogs.ai_result_dialog import AIResultDialog

from . import transcriptions
from .ai_messages import ai_kind, ai_mime, chat_jid, media_loader, shaped
from .modal_windows import show_modal
from .panel_message_actions import copy_allowed

#: Said where Telegram protects the chat's content, by every AI and
#: translation item that would send it to a provider.
PROTECTED_I18N_KEY = "telegram_ai_protected"
_READY = "authorizationStateReady"
_PROTECTED_PROPERTIES = ("has_protected_content_by_other_user", "has_protected_content_by_current_user")


def chat_protected(panel, chat, messages=()) -> bool:
    """Telegram lets nothing of *chat* be saved: by its own setting, or a
    person's in a private chat, which the rights of any of its messages
    already known show (the focused one's, *messages*')."""
    if chat.protected:
        return True
    return any((panel._properties_for(message) or {}).get(name)
               for message in (panel._selected_message(), *messages)
               if message is not None and message.key.chat_id == chat.key.chat_id
               for name in _PROTECTED_PROPERTIES)


def live(panel, key, service) -> bool:
    """Whether what was started in the chat *key* through *service* may still
    go on: the same connection, signed in, and its person not blocked."""
    try:
        current = panel._service
    except RuntimeError:
        return False  # The panel is gone.
    return bool(service is not None and current is service
                and getattr(service, "authorization_state", None) == _READY
                and not getattr(service, "is_blocked", lambda _: False)(key.chat_id))


def usable(panel, message, service) -> bool:
    return live(panel, message.key, service)


@dataclass(frozen=True)
class Offers:
    """What the AI and translation items are offered by: Online AI's
    settings, the providers with a saved key, the translation's settings."""
    ai: dict
    saved: frozenset
    translation: object

    def summary_ready(self) -> bool:
        """WhatsApp's _summary_ready(), from the keys already read."""
        return bool(self.ai.get("enabled") and ai_config.chain(self.ai, "text", lambda p: p in self.saved))


def read_offers(panel) -> Offers:
    _app, ai = panel._ai_settings()
    # No key store read while Online AI is off.
    saved = frozenset(CredentialStore(global_dir()).saved()) if ai.get("enabled") else frozenset()
    return Offers(ai, saved, panel._translation_settings())


def close_ai_of_deleted(panel, data):
    """TDLib's updateDeleteMessages: a message deleted for good takes its AI
    window with it, as in WhatsApp."""
    dialog = getattr(panel, "_ai_dialog", None)
    message = getattr(dialog, "_message", None)  # A summary's window has none.
    if (message is not None and data.get("is_permanent") and not data.get("from_cache")
            and message.key.chat_id == data.get("chat_id") and message.message_id in (data.get("message_ids") or ())):
        dialog._close()


class CountedWindow:
    """A window counted among Telegram's modal ones (modal_windows.py): it
    ends with the account, and a chat it covers is not closed under it."""

    def ShowModal(self):
        return show_modal(self, super().ShowModal)


class TelegramAIResultDialog(CountedWindow, AIResultDialog):
    """WhatsApp's window for one Telegram message, over the panel or over
    the media viewer (*parent*)."""

    def __init__(self, panel, message, identity, kind, config, app_settings, loader, *, parent=None):
        self._message = message
        self._telegram = panel
        self._service = panel._service
        self._store = transcriptions.store_of(panel.main_window)
        self._generation = getattr(self._store, "generation", 0)
        super().__init__(parent or panel, identity, kind, False, config, app_settings, loader, ai_mime(message))

    def _valid(self):
        return super()._valid() and usable(self._telegram, self._message, self._service)

    def _kept_value(self, jid, msg_id):
        store = self._store
        if store is None or store.generation != self._generation:
            return None
        return store.get(self._message)

    def _keep_value(self, jid, msg_id, value):
        from .transcription_flow import keep

        try:
            return keep(self.main_window.settings, self._store, self._generation, self._message, value)
        except transcriptions.StoreUnreadable:
            return stored_transcription.SAVE_MISSING

    def _redraw_line(self, jid, msg_id):
        chat = self._telegram._current_chat
        if chat is not None and chat_jid(chat.key) == jid:
            self._telegram._refresh_messages()


class TelegramAIMediaMixin:
    _ai_dialog = None
    _ai_settings = AIActionsMixin._ai_settings

    def _offers(self) -> Offers:
        """The settings the items are offered by, read again when the focus
        moves to another message or chat, once Settings are applied, and when
        a menu or the key list opens (_forget_offers())."""
        token = (self._current_chat, self._selected_message(), self._selected_chat())
        cached = self.__dict__.get("_offers_cache")
        if cached is None or any(old is not new for old, new in zip(cached[0], token)):
            cached = self._offers_cache = (token, read_offers(self))
        return cached[1]

    def _forget_offers(self):
        self.__dict__.pop("_offers_cache", None)

    def _ai_action_label(self, message, offers=None):
        """The item's name for *message*, or "" where it is not offered."""
        if ai_kind(message) is None:
            return ""
        offers = offers or self._offers()
        if not offers.ai["enabled"]:
            return ""
        kind = ai_config.offered_kind(shaped(message), offers.ai, offers.saved)
        return MENU_KEY[kind] if kind else ""

    def _ai_action_name(self, message, label):
        """The item's name in the key list: its kind's, also while Online AI is off."""
        kind = ai_kind(message)
        return label or (MENU_KEY[kind] if kind in MENU_KEY else "ai_describe_image_menu")

    def _ai_button_shown(self, label, offers=None) -> bool:
        """WhatsApp's Describe/Transcribe button: where the item is, unless
        Settings leave the button out."""
        return bool(label) and (offers or self._offers()).ai.get("hide_action_button") is not True

    def _ai_viewer_label(self, message) -> str:
        """The media viewer's Describe button: read when it shows an item."""
        label = self._ai_action_label(message, read_offers(self))
        return self.i18n.t(label) if label else ""

    def _on_telegram_ai_action(self, message=None, parent=None):
        """Ctrl+Shift+I, the item and the button: the selected message in
        WhatsApp's AI window; from the media viewer (*parent*), its message,
        and the focus stays in the viewer."""
        message = message or self._selected_message()
        kind = ai_kind(message)
        if kind is None:
            return
        mw, t = self.main_window, self.i18n.t
        app, config = self._ai_settings()
        if ai_config.offered_kind(shaped(message), config, CredentialStore(global_dir()).saved()) is None:
            mw.output(t("ai_disabled"))
            return
        service = self._service
        if not usable(self, message, service):
            return
        chat = service.chat(message.key) or self._current_chat
        if not copy_allowed(chat, message, self._properties_for(message)):
            mw.output(t(PROTECTED_I18N_KEY), interrupt=True)
            return
        if self._ai_dialog is not None:
            self._ai_dialog.Raise()
            return  # No second window or duplicate billed request.
        identity = (active_account_id(), chat_jid(message.key), str(message.message_id))
        dialog = TelegramAIResultDialog(self, message, identity, kind, config, app,
                                        media_loader(self, message, kind), parent=parent)
        self._ai_dialog = dialog
        try:
            dialog.ShowModal()
        finally:
            dialog._dispose()
            self._ai_dialog = None
            dialog.Destroy()
            if parent is None:
                self._focus_after_ai(message)

    def _focus_after_ai(self, message):
        """Back on the message, where the chat is still the one on screen."""
        chat = self._current_chat
        if (chat is None or chat.key != message.key or self.IsBeingDeleted() or not self.IsShownOnScreen()
                or not self.messages_pane.IsShown()):
            return
        index = self._message_row_for(message.message_id)
        if index is not None:
            self._focus_message_row(index)

    def close_ai_media(self, *, locked_only=False):
        """Close the open AI window, as WhatsApp's closes on hiding or closing
        WinZapp. The vault (*locked_only*) holds no Telegram chat."""
        if locked_only:
            return
        if self._ai_dialog is not None:
            self._ai_dialog._close()
