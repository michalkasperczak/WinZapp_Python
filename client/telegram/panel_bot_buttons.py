"""Offer Telegram inline buttons as native choices in supported conversations."""

from __future__ import annotations

from time import monotonic

import wx

from ui.accessible import AccessibleName

from .bot_buttons import bot_draft_prompts
from .panel_content import openable_url
from .panel_dialogs import Choice, choose, show_profile_text
from .panel_links import is_telegram_link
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


def bot_buttons_for(panel, message):
    chat = panel._current_chat
    if message is None:
        return ()
    return available_bot_buttons(message, copy_allowed(chat, message, panel._properties_for(message)), chat=chat)


def run_bot_button(panel, message, button, *, reopen_menu):
    """Do what *button* of *message* asks, if the message is still selected."""
    service = panel._service
    selected = panel._selected_message()
    if (service is None or selected is None or message_identity(message) != message_identity(selected)
            or button not in bot_buttons_for(panel, selected)):
        return
    if button.action == "open":
        if is_telegram_link(button.value):  # Opens in WinZapp, which asks before joining.
            panel._open_telegram_link(button.value)
        else:
            panel._open_shown_link(button.label, openable_url(button.value))
    elif button.action == "copy":
        panel._copy_to_clipboard(button.value)
    elif button.action == "draft":
        panel._paste_open_chat_text(message.key, button.value)
    elif button.action == "inline":
        panel._start_inline_query(message, button.value)
    elif button.action == "unsupported":
        panel.main_window.output(panel.i18n.t("telegram_bot_button_unsupported"))
    else:
        # A button pressed in the list must not reopen a dialog used a moment ago.
        panel._bot_menu_followup = ((message_identity(message), message.bot_buttons, monotonic() + 10)
                                    if reopen_menu else None)
        request = service.message_action(message.key, message.message_id, "getCallbackQueryAnswer",
                                         payload={"@type": "callbackQueryPayloadData", "data": button.value})
        panel._after_operation(request, panel._on_bot_button_answer,
                               valid=lambda: panel._selection_is("messages", *message_identity(message)))


class TelegramBotButtonsMixin:
    def _on_bot_buttons(self):
        service = self._service
        message = self._selected_message()
        if service is None or message is None:
            return
        buttons = bot_buttons_for(self, message)
        if not buttons:
            return
        title = self.i18n.t("telegram_message_bot_actions")
        picked = choose(self, title, title, [Choice(button, button.label) for button in buttons], results_first=True)
        if picked and service is self._service:
            run_bot_button(self, message, picked[0], reopen_menu=True)

    def _init_bot_button_list(self, parent):
        """The selected message's buttons, listed under it as in other Telegram apps."""
        label = self.i18n.t("telegram_message_bot_actions").replace("&", "")
        control = wx.ListBox(parent, name=label)
        control.SetMinSize((-1, 100))
        self._bot_button_list_name = AccessibleName(label)
        control.SetAccessible(self._bot_button_list_name)
        control.Bind(wx.EVT_LISTBOX_DCLICK, lambda event: self._pick_listed_bot_button())
        control.Bind(wx.EVT_SET_FOCUS, self._focus_bot_button_list)
        control.Hide()
        self._bot_button_list = control
        self._listed_bot_buttons = (None, ())
        return control

    def _refresh_bot_button_list(self, enabled):
        """Follow the selected message; return whether the layout changed."""
        control = self._bot_button_list
        message = self._selected_message() if enabled else None
        buttons = bot_buttons_for(self, message)
        listed = (message_identity(message) if message is not None else None, buttons)
        previous = self._listed_bot_buttons
        if listed == previous:
            return False
        self._listed_bot_buttons = listed
        focused = control.HasFocus()
        if buttons:
            control.Set([button.label for button in buttons])
            control.SetSelection(0)
            if focused and listed[0] == previous[0]:
                # The bot replaced the menu of this message, e.g. after "Albums".
                self.main_window.output(self.i18n.t("telegram_bot_buttons_changed").format(count=len(buttons)),
                                        interrupt=False)
        if control.IsShown() == bool(buttons):
            return False
        if focused and not buttons:
            self.messages_list.SetFocus()
        control.Show(bool(buttons))
        return True

    def _focus_bot_button_list(self, event):
        event.Skip()
        if self._bot_button_list.GetSelection() == wx.NOT_FOUND and self._bot_button_list.GetCount():
            self._bot_button_list.SetSelection(0)

    def _pick_listed_bot_button(self):
        identity, buttons = self._listed_bot_buttons
        index = self._bot_button_list.GetSelection()
        message = self._selected_message()
        if 0 <= index < len(buttons) and message is not None and message_identity(message) == identity:
            run_bot_button(self, message, buttons[index], reopen_menu=False)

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
