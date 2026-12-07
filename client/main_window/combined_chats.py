"""Connect the all-conversations list to its existing account panels."""

import wx

from core.combined_chat_index import CombinedChatIndex
from core.conversation_view import MAIN
from main_window.combined_chat_directory import CombinedChatDirectory
from main_window.combined_chat_previews import CombinedChatPreviews
from main_window.content_panels import COMBINED_CHATS_COMMAND, show_side_panel
from telegram.models import ChatKey


class CombinedChatSources:
    def __init__(self, window):
        self.window = window
        self.whatsapp = window.conversations_panel
        self.index = CombinedChatIndex(window.registry, window.account_id)
        self.directory = CombinedChatDirectory(window, self.index)
        self.previews = CombinedChatPreviews(window)

    @property
    def telegram(self):
        return getattr(self.window, "telegram_panel", None)

    def prepare(self):
        telegram = self.telegram
        if telegram is not None and telegram._service is None:
            telegram._connect()

    def open_from_other_account(self, row, *, menu=False):
        if row.key.account_id not in {account["id"] for account in self.window.registry.list_paired()}:
            return False
        try:
            self.index.request_open(row.key, menu=menu)
        except OSError:
            return False
        return self.window._switch_to_account(row.key.account_id)

    def whatsapp_chat(self, key):
        window = self.window
        if key.account_id != (window.account_id or "local") or key.provider != "whatsapp":
            return None
        chat = window.get_chat(key.chat_id)
        if not chat or window.is_chat_locked(key.chat_id) or window.is_chat_archived(key.chat_id):
            return None
        return chat

    def editable_whatsapp_chat(self, row):
        if row.cached or not self.window._wa_connected:
            return None
        return self.whatsapp_chat(row.key)

    def telegram_chat(self, key):
        telegram = self.telegram
        service = getattr(telegram, "_service", None)
        if (service is None or service.authorization_state != "authorizationStateReady"
                or key.provider != "telegram" or service.account_id != key.account_id):
            return None
        chat = service.chat(key)
        return chat if chat is not None and not chat.archived else None

    def can_paste_text(self, row):
        if row.key.provider == "telegram":
            chat = self.telegram_chat(row.key)
            return bool(chat and self.telegram._can_paste_chat_text(chat) and not self.opening_blocked())
        chat = self.editable_whatsapp_chat(row)
        return bool(chat and self.whatsapp._can_paste_chat_text(chat) and not self.opening_blocked())

    def open(self, row, combined, *, navigation=None, paste_text=""):
        if paste_text and not self.can_paste_text(row):
            return False
        if row.key.account_id != self.window.account_id:
            return self.open_from_other_account(row)
        if row.key.provider == "telegram":
            chat = self.telegram_chat(row.key)
            if chat is None:
                return False
            telegram = self.telegram

            def show_chat():
                combined.opened_row = row
                show_side_panel(self.window, "telegram_panel")
                telegram._schedule_chat_refresh()

            def focus_chat():
                if paste_text:
                    telegram._paste_open_chat_text(chat.key, paste_text)
                else:
                    self._finish_telegram()
                if navigation is not None:
                    telegram.run_navigation_shortcut(navigation)

            if chat.is_forum:
                def target_valid():
                    return (combined.IsShownOnScreen() and telegram._selection_is("shared_chats", row.key)
                            and (not paste_text or combined.list.HasFocus()))

                if navigation in ("main.ID_ALT_2", "messages.ID_ALT_FOCUS_FIELD"):
                    telegram._jump_to_forum_topic(chat, focus_chat,
                                                 composing=navigation == "messages.ID_ALT_FOCUS_FIELD",
                                                 target_valid=target_valid, show_chat=show_chat)
                else:
                    telegram._open_topic_list(chat, after_open=focus_chat, show_chat=show_chat,
                                              target_valid=target_valid, prefer_current=False)
            else:
                show_chat()
                telegram._open_chat_preview(chat, after_open=focus_chat)
            return True
        chat = self.whatsapp_chat(row.key)
        if chat is None:
            return False
        combined.opened_row = row
        self.whatsapp.show_chat_panel(MAIN, focus=False)
        if paste_text:
            self.whatsapp._paste_chat_text(chat, paste_text)
            return True
        self.whatsapp.navigate_to_conversation(chat, origin=MAIN, take_focus=navigation is None)
        if navigation is not None:
            command = {"main.ID_ALT_2": self.whatsapp._on_accel_jump_last,
                       "main.ID_ALT_3": self.whatsapp._on_accel_jump_unread,
                       "navigation.messages": self.whatsapp._on_accel_focus_list}[navigation]
            wx.CallAfter(command, None)
        return True

    def _finish_telegram(self):
        telegram = self.telegram
        telegram._refresh_chat_heading()
        telegram._focus_opened_chat()

    def opening_blocked(self):
        panel = self.whatsapp
        telegram = self.telegram
        return (bool(getattr(panel, "_recording_starting", False) or getattr(panel, "_recording_stream", None)
                     or getattr(panel, "_recorded_audio_temp_path", None))
                or bool(telegram and telegram._voice_pending()))

    def current_chat_key(self):
        telegram = self.telegram
        if telegram is not None and telegram.IsShownOnScreen():
            chat = telegram._current_chat if telegram.messages_pane.IsShown() else None
            if chat is not None:
                return ChatKey("telegram", chat.key.account_id, chat.key.chat_id)
        elif self.whatsapp.IsShownOnScreen() and self.whatsapp.conversation_panel.IsShown():
            jid = (self.whatsapp.conversation or {}).get("remoteJid")
            if jid:
                return ChatKey("whatsapp", self.window.account_id or "local", jid)
        return None


def open_combined_chats(window):
    return COMBINED_CHATS_COMMAND.execute(window)


def return_to_combined_chats(window):
    panel = getattr(window, "combined_chats_panel", None)
    if panel is not None and (panel.IsShownOnScreen() or panel.owns_open_conversation()):
        open_combined_chats(window)
        return True
    return False


def receive_combined_open(window):
    panel = getattr(window, "combined_chats_panel", None)
    if panel is not None:
        try:
            request = panel.sources.index.take_request()
        except OSError:
            return
        if request is not None and open_combined_chats(window):
            panel.open_received_request(*request)


def combined_chat_context(window, provider):
    panel = getattr(window, "combined_chats_panel", None)
    row = panel.opened_row if panel is not None else None
    if row is not None and row.key.provider == provider and panel.owns_open_conversation():
        return row
    return None


def whatsapp_conversation_name(window):
    row = combined_chat_context(window, "whatsapp")
    return row.context if row is not None else ""


class AccessibleCombinedMessageField(wx.Accessible):
    def __init__(self, window):
        super().__init__()
        self.window = window

    def GetName(self, childId):
        if childId == 0 and (name := whatsapp_conversation_name(self.window)):
            label = self.window.i18n.t("type_message").replace("&", "")
            return wx.ACC_OK, f"{label}, {name}"
        return wx.ACC_NOT_IMPLEMENTED, ""
