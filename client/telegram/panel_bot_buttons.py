"""Offer Telegram inline buttons as native choices in supported conversations."""

from __future__ import annotations

from time import monotonic

import wx

from .bot_buttons import bot_draft_prompts
from .panel_content import openable_url
from .panel_dialogs import Choice, choose, show_profile_text
from .panel_message_actions import copy_allowed, message_identity


def available_bot_buttons(message, can_copy, *, chat=None):
    if message is None or message.send_state:
        return ()
    can_draft = bool(chat and chat.can_send and (not chat.is_forum or chat.key.topic_id is not None))
    buttons = message.bot_buttons
    if (can_draft and chat.is_bot and not message.is_outgoing and not message.forwarded
            and all(button.action == "unsupported" for button in buttons)):
        buttons = (*bot_draft_prompts(message.text), *buttons)
    return tuple(button for button in buttons if (button.action != "copy" or can_copy)
                 and (button.action != "open" or openable_url(button.value))
                 and (button.action not in ("draft", "inline") or can_draft))


class TelegramBotButtonsMixin:
    def _on_bot_buttons(self):
        service = self._service
        message = self._selected_message()
        if service is None or message is None:
            return
        chat = self._current_chat
        buttons = available_bot_buttons(message, copy_allowed(chat, message, self._properties_for(message)), chat=chat)
        if not buttons:
            return
        title = self.i18n.t("telegram_message_bot_actions")
        picked = choose(self, title, title, [Choice(button, button.label) for button in buttons], results_first=True)
        if not picked or service is not self._service or message_identity(message) != message_identity(self._selected_message()):
            return
        selected = self._selected_message()
        button = picked[0]
        if button not in available_bot_buttons(selected, copy_allowed(
                self._current_chat, selected, self._properties_for(selected)), chat=self._current_chat):
            return
        if button.action == "open":
            self._open_telegram_link(button.value)
        elif button.action == "copy":
            self._copy_to_clipboard(button.value)
        elif button.action == "draft":
            self._paste_open_chat_text(message.key, button.value)
        elif button.action == "inline":
            self._start_inline_query(message, button.value)
        elif button.action == "unsupported":
            self.main_window.output(self.i18n.t("telegram_bot_button_unsupported"))
        else:
            self._bot_menu_followup = message_identity(message), message.bot_buttons, monotonic() + 10
            request = service.message_action(message.key, message.message_id, "getCallbackQueryAnswer",
                                             payload={"@type": "callbackQueryPayloadData", "data": button.value})
            self._after_operation(request, self._on_bot_button_answer,
                                  valid=lambda: self._selection_is("messages", *message_identity(message)))

    def _follow_updated_bot_menu(self):
        pending = self._bot_menu_followup
        if pending is None:
            return
        key, previous, expires = pending
        message = self._selected_message()
        focus = wx.Window.FindFocus()
        if (monotonic() > expires or message_identity(message) != key
                or focus not in (self.messages_list, self._action_buttons["bot_buttons"])):
            self._bot_menu_followup = None
        elif message.bot_buttons and message.bot_buttons != previous:
            self._bot_menu_followup = None

            def open_updated():
                if wx.Window.FindFocus() is focus and self._selection_is("messages", *key):
                    self._on_bot_buttons()

            wx.CallAfter(open_updated)

    def _on_bot_button_answer(self, result):
        text = result.get("text") or ""
        url = openable_url(result.get("url"))
        title = self.i18n.t("telegram_bot_buttons")
        if text:
            if result.get("show_alert"):
                show_profile_text(self, title, [text])
            else:
                self.main_window.output(text)
        if url:
            prompt = self.i18n.t("telegram_bot_open_link_confirm").format(url=url)
            if wx.MessageBox(prompt, self.i18n.t("open_link"), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
                self._open_telegram_link(url)
