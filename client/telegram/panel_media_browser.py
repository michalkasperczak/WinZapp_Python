"""Browse a chat's links and media through Telegram's history search."""

from __future__ import annotations

from ui.message_viewer import show_message_text

from .models import message_from_td
from .panel_content import message_content_choices
from .panel_dialogs import Choice, choose
from .panel_message_actions import copy_allowed
from .presentation import message_label


_FILTERS = (
    ("group_media_type_links", "searchMessagesFilterUrl"),
    ("group_media_type_photos", "searchMessagesFilterPhoto"),
    ("group_media_type_videos", "searchMessagesFilterVideo"),
    ("group_media_type_documents", "searchMessagesFilterDocument"),
    ("group_media_type_audios", "searchMessagesFilterAudio"),
    ("group_media_type_voice_messages", "searchMessagesFilterVoiceNote"),
)


def media_sender(message):
    if message is None or not message.sender_id:
        return None
    if message.sender_is_chat:
        return {"@type": "messageSenderChat", "chat_id": message.sender_id}
    return {"@type": "messageSenderUser", "user_id": message.sender_id}


def media_search_fields(filter_type, sender, cursor=0):
    if filter_type not in {value for _, value in _FILTERS}:
        raise ValueError("unsupported media filter")
    return {"query": "", "from_message_id": cursor, "offset": 0, "limit": 50,
            "sender_id": sender, "filter": {"@type": filter_type}}


class TelegramMediaBrowserMixin:
    def _search_in_telegram_chat(self):
        service, chat = self._service, self._current_chat
        if service is None or chat is None:
            return
        entered = self._text_answer("search_in_conv", "forward_search_label")
        if not entered or not entered.strip():
            return
        query = entered.strip()
        valid = lambda: self._group_selection_is("current", chat.key)

        def jump(message):
            if self._selected_message() is None:
                self._switch_history_window([message])
            self._focus_messages()
            origin = self._selected_message()
            if origin is not None:
                self._go_to_message_id(origin, message.message_id, lambda: None)

        self._browse_history_pages(service, chat, self.i18n.t("search_in_conv"), valid,
                                   lambda cursor: {"query": query, "from_message_id": cursor, "limit": 50, "offset": 0},
                                   jump)

    def _browse_sender_media(self):
        self._browse_chat_media("current", by_sender=True)

    def _browse_chat_media(self, view, *, by_sender=False):
        service = self._service
        chat = self._chat_in_view(view) if view == "shared_chats" else (
            self._selected_chat() if view == "chats" else self._current_chat)
        if service is None or chat is None:
            return
        selected = self._selected_message() if by_sender else None
        sender = media_sender(selected)
        if by_sender and sender is None:
            return
        if view in ("chats", "shared_chats"):
            valid = lambda: self._selection_is(view, chat.key)
        elif by_sender:
            valid = lambda: self._selection_is("messages", chat.key, selected.message_id)
        else:
            valid = lambda: self._group_selection_is("current", chat.key)
        caption = self.i18n.t("telegram_sender_media" if by_sender else "telegram_chat_media")
        choices = [Choice(value, self.i18n.t(label).replace("&", "")) for label, value in _FILTERS]
        picked = choose(self, caption, self.i18n.t("group_media_types_label").replace("&", ""), choices)
        if picked and self._service is service and valid():
            category = picked[0]

            def open_result(message):
                latest_chat = service.chat(chat.key)
                properties = self._properties_for(message)
                links, file_open = message_content_choices(latest_chat, message, properties)
                if links or file_open:
                    self._open_content_for(latest_chat, message, valid=valid)
                else:
                    show_message_text(self.main_window, message_label(self, chat, message), title=caption,
                                      allow_copy=copy_allowed(latest_chat, message, properties))

            self._browse_history_pages(service, chat, caption, valid,
                                       lambda cursor: media_search_fields(category, sender, cursor), open_result)

    def _browse_history_pages(self, service, chat, caption, valid, fields, activate):
        results = {}
        cursors = set()

        def page(cursor):
            cursors.add(cursor)
            request = service.chat_action(chat.key, "searchChatMessages", **fields(cursor))
            self._after_operation(request, display_results, valid=valid)

        def display_results(response):
            for raw in response.get("messages") or ():
                if raw and raw.get("chat_id") == chat.key.chat_id and raw.get("id"):
                    message = message_from_td(raw, self.account_id, fallback_topic=chat.key.topic_id)
                    if chat.key.topic_id is None or message.key == chat.key:
                        results[message.message_id] = message
            choices = [Choice(message, message_label(self, chat, message)) for message in results.values()]
            if not choices:
                self._set_status("no_results")
                return
            next_cursor = response.get("next_from_message_id") or 0
            if next_cursor and next_cursor not in cursors:
                choices.append(Choice(None, self.i18n.t("telegram_more_media")))
            picked = choose(self, caption, caption, choices)
            if not picked or self._service is not service or not valid():
                return
            message = picked[0]
            if message is None:
                page(next_cursor)
                return
            activate(message)

        page(0)
