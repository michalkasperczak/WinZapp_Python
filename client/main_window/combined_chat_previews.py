"""Read the native preview for the shared row that is being displayed."""

from datetime import date

from core.listed_chats import channels_listed
from telegram.presentation import chat_preview_label


def _last_message_stamp(message):
    if not isinstance(message, dict):
        return None
    key = message.get("key")
    payload = message.get("message")
    extension = payload.get("extendedTextMessage") if isinstance(payload, dict) else None
    return (id(message), key.get("id") if isinstance(key, dict) else None,
            message.get("messageType"), message.get("messageTimestamp"),
            message.get("timestamp"), message.get("status"), message.get("ack"), id(message.get("message")),
            payload.get("conversation") if isinstance(payload, dict) else None,
            extension.get("text") if isinstance(extension, dict) else None)


def whatsapp_preview_stamp(chat):
    wrapper = chat.get("messages")
    messages = wrapper.get("messages") if isinstance(wrapper, dict) else None
    stored_records = messages.get("records") if isinstance(messages, dict) else None
    records = stored_records if isinstance(stored_records, (list, tuple)) else ()
    tail = records[-1] if records else None
    reaction = chat.get("_last_reaction") or {}
    return (id(chat), chat.get("t"), len(records), _last_message_stamp(tail),
            _last_message_stamp(chat.get("lastMessage")), id(chat.get("chatlistPreview")),
            reaction.get("timestamp"), reaction.get("target_id"), reaction.get("emoji"))


class CombinedChatPreviews:
    def __init__(self, window):
        self.window = window
        self._scope = None
        self._whatsapp = {}
        self._telegram = {}

    def _sync_settings(self):
        options = self.window.settings.get("user_interface", {})
        scope = (self.window.i18n.language, date.today(), self.window.self_reference_label(),
                 options.get("voice_message_mode"), options.get("show_delivery_status_in_chat_list", True))
        if self._scope != scope:
            self._scope = scope
            self._whatsapp.clear()
            self._telegram.clear()

    @staticmethod
    def _text(preview):
        # ListView displays a single line. CombinedChat.label() shortens this
        # further to make room for the other parts of the row.
        return " ".join(preview[:511].split())

    def remember_whatsapp(self, chat, preview):
        jid = chat.get("remoteJid")
        if jid and not self.window.is_chat_locked(jid):
            self._sync_settings()
            self._whatsapp[jid] = (whatsapp_preview_stamp(chat), self._text(preview))

    def forget_whatsapp(self, jid):
        self._whatsapp.pop(jid, None)

    def _whatsapp_text(self, key):
        chat = self.window.get_chat(key.chat_id)
        if chat is None or self.window.is_chat_locked(key.chat_id) or self.window.is_chat_archived(key.chat_id):
            return ""
        stamp = whatsapp_preview_stamp(chat)
        known, text = self._whatsapp.get(key.chat_id, (None, ""))
        if known != stamp:
            text = self._text(self.window._last_msg_preview(chat))
            self._whatsapp[key.chat_id] = (stamp, text)
        return text

    def _telegram_text(self, key):
        panel = getattr(self.window, "telegram_panel", None)
        service = getattr(panel, "_service", None)
        if (service is None or service.account_id != key.account_id
                or service.authorization_state != "authorizationStateReady"):
            return ""
        last_service, known, text = self._telegram.get(key.chat_id, (None, None, ""))
        revision, chat = service.combined_chat_preview(
            key, known if last_service is service else None,
            show_channels=channels_listed(self.window.settings))
        if revision is None:
            self._telegram.pop(key.chat_id, None)
            return ""
        if chat is not None:
            text = self._text(chat_preview_label(panel, chat))
            self._telegram[key.chat_id] = (service, revision, text)
        return text

    def text_for(self, row):
        key = row.key
        if key.account_id != (self.window.account_id or "local"):
            return ""
        self._sync_settings()
        if key.provider == "whatsapp":
            return self._whatsapp_text(key)
        return self._telegram_text(key)
