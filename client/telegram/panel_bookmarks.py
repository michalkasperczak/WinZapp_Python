"""Numbered message bookmarks for Telegram chats and forum topics."""

from core.bookmark_settings import remove_after_use
from core.quick_chats import QUICK_CHAT_DIGITS

from .list_rows import focused_index
from .panel_action_catalog import Action


BOOKMARK_COMMANDS = (
    ("ID_BOOKMARK", "shortcut_ctrl_num_label", False, False),
    ("ID_TEMP_BOOKMARK", "shortcut_alt_shift_num_label", True, False),
    ("ID_BOOKMARK_REMOVE", "shortcut_ctrl_shift_num_label", False, True),
    ("ID_TEMP_BOOKMARK_REMOVE", "shortcut_ctrl_alt_shift_num_label", True, True),
)


class TelegramBookmarksMixin:
    def _telegram_bookmark_store(self, temporary):
        return getattr(self, "_telegram_temporary_bookmarks" if temporary else "_telegram_bookmarks", {})

    def _telegram_bookmark_actions(self, selected):
        chat_open = self._current_chat is not None
        return tuple(Action(
            f"{command}[{digit}]", label, "_telegram_bookmark_command",
            bool(chat_open and (selected or digit in slots)), (f"messages.{command}[{digit}]",),
            list_only=True, context=bool(not remove or digit in slots),
            args=(digit, temporary, remove), submenu="telegram_bookmarks_menu",
        ) for command, label, temporary, remove in BOOKMARK_COMMANDS
            for slots in (self._telegram_bookmark_store(temporary),) for digit in QUICK_CHAT_DIGITS)

    def _telegram_bookmark_ready(self, digit):
        return (digit in self._telegram_bookmark_store(False)
                and getattr(self._service, "authorization_state", None) == "authorizationStateReady")

    def _telegram_bookmark_command(self, digit, temporary=False, remove=False):
        slots = self._telegram_bookmark_store(temporary)
        entry = slots.get(digit)

        def speak(key, **values):
            self.main_window.output(self.i18n.t(key).format(digit=digit, **values), interrupt=True)

        if remove:
            if entry is None:
                speak("temp_bookmark_not_found" if temporary else "bookmark_not_found")
                return
            del slots[digit]
            key, message_id = entry
            index = self._message_row_for(message_id) if self._current_chat and self._current_chat.key == key else None
            if index is None:
                speak("temp_bookmark_removed_stale" if temporary else "bookmark_removed_other_conversation")
            else:
                speak("temp_bookmark_removed" if temporary else "bookmark_removed_no_position", position=index + 1)
            return

        if entry is None:
            message = self._selected_message() if self.messages_list.HasFocus() else None
            if message is None:
                return
            if temporary:
                self._telegram_temporary_bookmarks = slots
            else:
                self._telegram_bookmarks = slots
            index = focused_index(self.messages_list)
            slots[digit] = (message.key, message.message_id)
            speak("temp_bookmark_set" if temporary else "bookmark_set_no_position",
                  position=index + 1, text=self.messages_list.GetItemText(index))
            return

        key, message_id = entry
        token = self._telegram_bookmark_request = object()

        def valid():
            return (self._telegram_bookmark_request is token and slots.get(digit) == entry
                    and self.IsShownOnScreen() and self.messages_list.HasFocus())

        def found():
            index = self._message_row_for(message_id)
            if remove_after_use(self.main_window.settings, temporary) and slots.get(digit) == entry:
                del slots[digit]
            speak("temp_bookmark_jumped" if temporary else "bookmark_jumped", position=index + 1)

        def failed():
            speak("temp_bookmark_not_found" if temporary else "bookmark_not_found")

        def focus_message():
            self._focus_history_message(key, message_id, found, valid, failed)

        if self._current_chat is not None and self._current_chat.key == key:
            self.messages_list.SetFocus()
            focus_message()
        elif not temporary and self._telegram_bookmark_ready(digit) and (chat := self._service.chat(key)):
            self._open_chat_preview(chat, choose_topic=False, after_open=focus_message)
        else:
            failed()
