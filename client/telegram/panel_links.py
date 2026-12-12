"""Open Telegram's own links (t.me, tg://) in WinZapp."""

from __future__ import annotations

from dataclasses import replace
import re
from urllib.parse import urlsplit

import wx

from .modal_windows import any_open, native_window
from .models import ChatKey, forum_topic_id, message_from_td

_HOSTS = ("t.me", "telegram.me", "telegram.dog")
#: A link that opens at once opens without a word.
_SAY_LOADING_AFTER_MS = 700


def is_telegram_link(url):
    parts = urlsplit(url)
    host = (parts.hostname or "").removeprefix("www.")
    return parts.scheme == "tg" or host in _HOSTS or host.endswith(".t.me")


class TelegramLinksMixin:
    def _open_own_link(self, url):
        """Open the chat, message or invitation a Telegram link leads to. What
        WinZapp has no window for goes to the browser."""
        service = self._service
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()), interrupt=True)
            return
        origin = self._current_chat.key if self._current_chat is not None else None

        def valid():
            here = self._current_chat.key if self._current_chat is not None else None
            return here == origin and self._can_open_group_dialog() and not any_open() and not self._voice_pending()

        def unsupported():
            if urlsplit(url).scheme == "tg":
                self._set_status("telegram_link_unsupported")
            else:
                self._open_in_browser(url)

        def ask(operation, success, **fields):
            future = service.request({"@type": operation, **fields})

            def announce():
                if not (future.done() or self.IsBeingDeleted()) and self._service is service and valid():
                    self.main_window.output(self.i18n.t("loading"))

            wx.CallLater(_SAY_LOADING_AFTER_MS, announce)
            self._after_operation(future, success, valid=valid, fallback=unsupported)

        def open_public(name, opened):
            def found(raw):
                chat = service.remember_chat(raw)
                if chat is None:
                    unsupported()
                else:
                    opened(chat)

            ask("searchPublicChat", found, username=name)

        def start_bot(chat, parameter):
            if chat.is_bot:
                prompt = self.i18n.t("telegram_bot_start_confirm").format(name=chat.title)
                with native_window():
                    answer = wx.MessageBox(prompt, self.i18n.t("telegram_bot_start"), wx.YES_NO | wx.NO_DEFAULT, self)
                if not valid():
                    return
                if answer == wx.YES:
                    self._send_bot_start(service, chat, parameter)
            self._open_chat_preview(chat)

        def dispatch(link):
            match link.get("@type"):
                case "internalLinkTypePublicChat":
                    open_public(link.get("chat_username"), self._open_chat_preview)
                case "internalLinkTypeBotStart":
                    open_public(link.get("bot_username"),
                                lambda chat: start_bot(chat, link.get("start_parameter") or ""))
                case "internalLinkTypeMessage":
                    ask("getMessageLinkInfo", lambda info: self._open_linked_message(info, valid), url=link.get("url"))
                case "internalLinkTypeChatInvite":
                    # TDLib's own form of the link is tg:join?invite=...
                    code = re.split(r"invite=|/\+|/joinchat/", link.get("invite_link") or "")[-1]
                    self._preview_group_invite(f"https://t.me/+{code}")
                case "internalLinkTypeUserPhoneNumber":
                    self._open_person(None, link.get("phone_number"), valid)
                case "internalLinkTypeUserToken":
                    ask("searchUserByToken", lambda user: self._open_person(user.get("id"), "", valid),
                        token=link.get("token"))
                case "internalLinkTypeSavedMessages":
                    self._open_saved_messages()
                case _:
                    unsupported()

        ask("getInternalLinkType", dispatch, link=url)

    def _open_linked_message(self, info, valid):
        """Open the chat of a messageLinkInfo, at the message if there is one."""
        service, raw = self._service, info.get("message") or {}
        topic = forum_topic_id(info) or forum_topic_id(raw)
        if not info.get("chat_id"):
            self._set_status("telegram_link_not_available")
            return

        def open_chat(chat):
            message = (message_from_td(raw, self.account_id, fallback_topic=chat.key.topic_id)
                       if raw.get("id") else None)
            if message is not None and message.key == chat.key:
                self._open_chat_at(chat, message)
                return
            self._open_chat_preview(chat)
            if message is None and topic is None:
                self._set_status("telegram_link_not_available")

        def found(chat):
            if chat is None:
                self._set_status("telegram_link_not_available")
            elif not chat.is_forum or topic is None:
                open_chat(chat)
            else:
                key = replace(chat.key, topic_id=topic)
                if (known := service.chat(key)) is not None:
                    open_chat(known)
                else:
                    self._load_one_topic(key, valid, open_chat, lambda: open_chat(chat))

        key = ChatKey("telegram", self.account_id, info["chat_id"])
        if (chat := service.chat(key)) is not None:
            found(chat)
        else:
            self._after_operation(service.chat_action(key, "getChat"), lambda raw: found(service.remember_chat(raw)),
                                  valid=valid, fallback=lambda: found(None))

    def _open_chat_at(self, chat, message):
        """Open *chat* with the cursor on *message*, loading what is around it."""
        def show():
            if not self._history_ready or self._history_loading:
                self._pending_message_jump = show
                return
            if (row := self._message_row_for(message.message_id)) is not None:
                self._focus_message_row(row)
                return
            generation = self._history_generation
            history = self._service.history(chat.key, before_message_id=message.message_id, offset=-15, limit=40)

            def around(nearby):
                self._switch_history_window([*nearby, message])
                if (row := self._message_row_for(message.message_id)) is not None:
                    self._focus_message_row(row)

            self._after_operation(
                history, lambda _: around(self._history_page(history, chat.key)), fallback=lambda: around(()),
                valid=lambda: self._history_is_current(chat.key, generation) and self.messages_list.HasFocus())

        def opened():
            # Followed from a link or a button under the list of the chat already open.
            self.messages_list.SetFocus()
            show()

        self._open_chat_preview(chat, choose_topic=False, after_open=opened)
