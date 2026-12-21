"""A key that does nothing in Telegram says so.

A chord WhatsApp's chat views use, and Telegram lacks or cannot offer right
now, would otherwise go on to the window, where it can open a menu
(Alt+Shift+C opens Help in some languages) without a word.
"""

from __future__ import annotations

import wx

from core.keyboard_shortcuts import SECTION, binding_for
from core.shortcut_catalog import SHORTCUTS

from .panel_action_catalog import Action
from .panel_block import block_refusal
from .panel_message_actions import copy_allowed

#: The chat views: those of WhatsApp, and Telegram's own.
CHAT_SCOPES = frozenset(("chats", "archived", "messages", "message_list", "calls", "telegram_list", "telegram_chats"))
#: Alt with one key opens a menu of the window, unless the view itself uses it.
ALT_SCOPES = {"chats": "chats", "shared_chats": "chats", "messages": "messages", "calls": "calls"}

_ARROWS = frozenset((wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT))
_MOVING = _ARROWS | {wx.WXK_HOME, wx.WXK_END, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN, wx.WXK_TAB, wx.WXK_SPACE,
                     wx.WXK_ESCAPE, wx.WXK_BACK}
_EDITING = frozenset(map(ord, "ACVXYZ"))  # With Ctrl, in a text field and in a list of links.
_NEEDS_RIGHTS = frozenset(("delete_message", "edit_message", "forward", "message_pin", "save_telegram"))
# Refused where Telegram lets nothing be taken out of a chat.
_TAKES_OUT = frozenset(("copy", "copy_file", "copy_content_link", "download", "forward", "save_telegram", "show_folder"))
_WAITS_FOR_VOICE = frozenset(("back", "new_chat", "send_voice"))
# Not among the actions at all while there is no phone number to copy.
_COPY_PHONE = Action("copy_phone", "copy_number", "", keys=("chats.ID_ALT_SHIFT_C_LIST", "messages.ID_ALT_SHIFT_C"))


def is_command_key(chord, focus) -> bool:
    """The chord asks for a command, rather than types, edits or moves about.
    *focus*: "messages" (the message list), "list", "text" or ""."""
    mod, key = chord
    if mod > 7 or key in _MOVING:
        return False
    if key == wx.WXK_RETURN:
        return bool(mod) and focus == "messages"
    if key == wx.WXK_DELETE:
        return focus in ("messages", "list")
    if wx.WXK_F1 <= key <= wx.WXK_F12:
        return chord != (wx.ACCEL_ALT, wx.WXK_F4)
    if not mod & (wx.ACCEL_ALT | wx.ACCEL_CTRL):
        return False
    if focus == "text" and mod & wx.ACCEL_ALT and mod & wx.ACCEL_CTRL:
        return False  # AltGr: a letter such as the Polish "Ć".
    return mod != wx.ACCEL_CTRL or key not in _EDITING or focus in ("messages", "list")


def is_chat_command(window, chord, view) -> bool:
    """Some chat view has a command under the chord and the window has none:
    the window's own work whatever is on screen."""
    mod, key = chord
    if mod & wx.ACCEL_ALT and mod & wx.ACCEL_CTRL and ord("A") <= key <= ord("Z"):
        return False  # With AltGr, a letter such as the Polish "Ś", which finds a row of a list.
    overrides = window.settings.get(SECTION, {})
    owners = [shortcut for shortcut in SHORTCUTS if binding_for(shortcut, overrides, window.i18n.t) == chord]
    if any(shortcut.scope == "main" or shortcut.id.startswith(("main.", "navigation.")) for shortcut in owners):
        return False
    scopes = (ALT_SCOPES[view],) if mod == wx.ACCEL_ALT else CHAT_SCOPES
    return any(shortcut.scope in scopes for shortcut in owners)


def refuse_chat_command(window, chord, focus, view) -> bool:
    """Say that a chat command does nothing here, and keep it from the window."""
    if not (is_command_key(chord, focus) and is_chat_command(window, chord, view)):
        return False
    window.output(window.i18n.t("telegram_command_unavailable_here"), interrupt=True)
    return True


class TelegramUnavailableKeysMixin:
    def _report_unavailable_key(self, view, chord, focus) -> bool:
        """Say why the chord does nothing here, and keep it from the window."""
        status = self._unavailable_key_status(view, chord, self._key_focus(view, focus))
        if status is None:
            return False
        self.main_window.output(self.i18n.t(status), interrupt=True)
        return True

    def _key_focus(self, view, focus):
        if focus is None:
            return ""
        if focus is self.messages_list:
            return "messages"
        if focus is self.chats_list or view == "calls" and focus is self.calls_pane.current_list():
            return "list"
        return "text" if focus in (self.composer, self.chat_search) or isinstance(focus, wx.TextCtrl) else ""

    def _moves_with_command(self, chord, focus):
        """Telegram's commands on the keys that move about: from one message
        to another of a kind, and through a group's topics."""
        mod, key = chord
        if key in _ARROWS:
            return focus == "messages" and mod in (wx.ACCEL_ALT, wx.ACCEL_CTRL)
        topic = self._current_chat is not None and self._current_chat.key.topic_id is not None
        return key in (wx.WXK_PAGEUP, wx.WXK_PAGEDOWN) and (
            mod == wx.ACCEL_ALT | wx.ACCEL_CTRL or (mod == wx.ACCEL_CTRL and topic))

    def _unavailable_key_status(self, view, chord, focus):
        command = is_command_key(chord, focus)
        if command or self._moves_with_command(chord, focus):
            for action in self._actions(view):
                if not action.enabled and self._action_fits(action, focus) and chord in self._action_bindings(action):
                    return self._why_unavailable(action)
        if not (command and is_chat_command(self.main_window, chord, view)):
            return None
        return ("telegram_command_unavailable_here" if self._has_command_elsewhere(chord)
                else "telegram_command_unavailable")

    @staticmethod
    def _action_fits(action, focus):
        return not (action.composer_only or (action.list_only and focus not in ("messages", "list"))
                    or (action.chat_list_only and focus != "list")
                    # The window answers these itself where Telegram cannot.
                    or any(key.startswith("main.") for key in action.keys))

    def _why_unavailable(self, action):
        if action.name == "chat_block":
            return block_refusal(self._chat_in_view(*action.args))
        message = self._selected_message()
        if action.name in _WAITS_FOR_VOICE and self._voice_pending():
            return self._voice_busy_status()
        if action.name == "refresh_calls" and self._service is not None:
            return "loading"
        if (message is not None and action.name in _TAKES_OUT
                and not copy_allowed(self._current_chat, message, self._properties_for(message))):
            return "telegram_bulk_protected"
        if action.name == "download" and not (message is not None and message.file_id):
            return "save_as_nothing_to_save"
        # WhatsApp's sentences for the transcription keys (ui/transcription_flow.py).
        if message is not None and action.name in ("transcribe", "transcribe_inline"):
            return "transcription_no_audio"
        if message is not None and action.name == "transcription_delete":
            return "transcription_none_to_delete"
        if message is not None and message.message_id > 0 and not message.send_state:
            if action.name in _NEEDS_RIGHTS and self._properties_for(message) is None:
                # Not asked yet when too many other messages are being checked.
                self._request_message_properties(message)
                return "telegram_checking_message"
            if action.name == "edit_message" and not message.is_outgoing and not self._current_chat.is_self:
                return "telegram_edit_own_only"
        return "telegram_command_unavailable_here"

    def _has_command_elsewhere(self, chord):
        return any(chord in self._action_bindings(action) for action in (
            _COPY_PHONE, *self._actions("chats"), *self._actions("messages"), *self._actions("calls")))
