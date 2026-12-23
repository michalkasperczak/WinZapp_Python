"""One set of actions for Telegram controls, shortcuts, menus and help."""

from __future__ import annotations

import wx

from core.keyboard_shortcuts import SECTION, binding_for
from core.reaction_shortcuts import THUMBS_UP
from core.shortcut_catalog import SHORTCUTS, UNREAD_MESSAGE_SHORTCUTS
from ui.dialogs.emoji_picker import choose_and_insert_emoji
from ui.shortcut_bindings import event_chord, make_shortcut_table
from ui.shortcut_names import shortcut_name

from .list_rows import focus_row, focused_index
from .panel_action_catalog import Action, TelegramActionCatalogMixin
from .panel_ai_media import TelegramAIMediaMixin
from .panel_ai_summary import TelegramAISummaryMixin
from .panel_translation import TelegramTranslationMixin
from .panel_attachments import attachable_kinds
from .panel_block import TelegramBlockMixin
from .panel_bulk_chats import TelegramBulkChatsMixin
from .panel_bulk_messages import TelegramBulkMessagesMixin
from .panel_find import TelegramFindMixin
from .panel_message_actions import copy_allowed, message_identity
from .panel_mute import TelegramMuteMixin
from .panel_operations import accepts
from .panel_quick_chats import TelegramQuickChatsMixin
from .panel_bookmarks import TelegramBookmarksMixin
from .panel_reactions import TelegramReactionsMixin
from .panel_selection import SELECTION_VIEWS
from .panel_unavailable_keys import TelegramUnavailableKeysMixin


# In Tab order after the message list and its links; Reactions first, as it
# belongs to the message rather than to what it contains.
MESSAGE_ROW_BUTTONS = ("reactions", "bot_buttons", "open_attachment", "ai_button", "summary_button", "speed")
#: Buttons whose item and key are other actions' (the key list names those).
_BUTTONS_ONLY = frozenset(("ai_button", "summary_button"))
_LIST_KEYS = (wx.WXK_UP, wx.WXK_DOWN, wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_HOME, wx.WXK_END,
              wx.WXK_PAGEUP, wx.WXK_PAGEDOWN)

_WINZAPP_BINDINGS = {}
for _shortcut in SHORTCUTS:
    _WINZAPP_BINDINGS.setdefault(_shortcut.id, _shortcut)

_UNAVAILABLE_NAV = frozenset(("main.ID_ALT_5", "main.ID_ALT_7", "main.ID_COMMUNITIES"))
_AUDIO_EDGES = frozenset(("message_list.start", "message_list.end"))


def telegram_chord(event):
    mod, key = event_chord(event)
    if mod == wx.ACCEL_ALT:
        # A Windows char hook can report an OEM virtual key for Alt+punctuation.
        key = {0xBC: ord(","), 0xBE: ord(".")}.get(key, key)
    return mod, key


def _keeps_to_list(chord):
    """No command: the key moves in a list, or finds a row by its letter."""
    return chord[0] in (0, wx.ACCEL_SHIFT) and not wx.WXK_F1 <= chord[1] <= wx.WXK_F12


class TelegramCommandsMixin(TelegramQuickChatsMixin, TelegramBookmarksMixin, TelegramReactionsMixin,
                            TelegramMuteMixin, TelegramBlockMixin, TelegramBulkMessagesMixin,
                            TelegramBulkChatsMixin, TelegramUnavailableKeysMixin, TelegramFindMixin,
                            TelegramActionCatalogMixin, TelegramAISummaryMixin, TelegramAIMediaMixin,
                            TelegramTranslationMixin):
    def _bind_message_accelerators(self):
        entries = []
        for action in self._actions("messages"):
            if not action.native:
                continue
            shortcut, = (_WINZAPP_BINDINGS[key] for key in action.keys)
            command = wx.NewIdRef()
            setattr(self, shortcut.command, command)
            self.messages_pane.Bind(wx.EVT_MENU, lambda event, name=action.name: self._run_action("messages", name),
                                    id=int(command))
            entries.append((shortcut.mod, shortcut.key, command))
        self.messages_pane.SetAcceleratorTable(make_shortcut_table(self, "messages", entries, self.messages_pane))

    def _navigation_actions(self, view=None):
        opened = self._current_chat is not None
        ready = getattr(self._service, "authorization_state", None) == "authorizationStateReady"
        selected = self._selected_chat() if view == "chats" else None
        jumpable = bool(selected) if view == "chats" else opened
        forum = bool(selected and selected.is_forum and not self._voice_pending())
        compose = (selected.can_send if forum else opened and accepts(self._current_chat, "messageText"))
        return (
            Action("chats", "conversations" if ready else "telegram_nav", "_focus_chats",
                   keys=("main.ID_ALT_1",), context=False, navigation_row=True),
            Action("latest", "telegram_latest_topic_message" if forum else "telegram_latest_message",
                   "_jump_chat_history", jumpable, ("main.ID_ALT_2",), context=forum,
                   args=("_focus_latest_message",)),
            Action("unread", "unread_messages", "_jump_chat_history", jumpable,
                   ("main.ID_ALT_3",), context=False, args=("_focus_unread_messages",)),
            Action("archive", "archived_chats", "_focus_archive", ready,
                   ("main.ID_ALT_4",), context=False, navigation_row=True),
            Action("calls", "telegram_call_history", "_open_telegram_call_history", ready,
                   ("main.ID_ALT_6",), context=False, navigation_row=True),
            Action("channels", "channels_title", "_focus_channels", ready,
                   ("main.ID_CHANNELS",), context=False, navigation_row=True),
            Action("presence", "shortcut_alt_t_label", "_speak_telegram_presence", bool(self._service),
                   ("main.ID_ALT_T",), context=False),
            Action("saved_messages", "telegram_saved_messages", "_open_saved_messages", ready,
                   ("main.ID_STARRED",), context=False, navigation_row=True),
            Action("blocked_people", "telegram_blocked_people", "_browse_blocked_people", ready, context=False,
                   navigation_row=True),
            Action("messages", "messages", "_focus_messages", opened, ("navigation.messages",), context=False),
            Action("compose", "telegram_resume_topic" if forum else "type_message",
                   "_focus_chat_composer" if forum else "_focus_composer", compose,
                   ("messages.ID_ALT_FOCUS_FIELD",), context=forum),
            *self._telegram_quick_chat_actions(view),
        )

    def _actions(self, view: str) -> tuple[Action, ...]:
        if view == "shared_chats":
            return self._chat_actions(view)
        navigation = self._navigation_actions(view)
        if view == "chats":
            return (*self._selection_actions(view), *self._bulk_chat_actions(), *self._chat_actions(),
                    *(action for action in navigation if action.label != "quick_chat_assign_shortcut"))
        if view == "calls":
            return (*self._call_actions(), *navigation)
        selected = self._selected_message()
        can_send = bool(self._service and self._current_chat and accepts(self._current_chat, "messageText"))
        can_voice = bool(self._service and self._current_chat and accepts(self._current_chat, "messageVoiceNote"))
        can_attach = bool(self._service and attachable_kinds(self._current_chat))
        voice_state = self._voice_state
        recording = voice_state in ("recording", "paused")
        playback = self._playback
        seeking = playback is not None and getattr(playback, "stream", None) is not None
        properties = self._properties_for(selected) or {}
        can_copy = copy_allowed(self._current_chat, selected, properties)
        can_reply = bool(can_send and selected and selected.can_reply and properties.get("can_be_replied", True))
        can_react = bool(selected and self._service and selected.message_id > 0
                         and not selected.send_state and not self._reaction_pending)
        space_transcribes = self._enter_action(selected) == "transcribe_inline"
        return (
            *self._selection_actions(view), *self._bulk_message_actions(),
            Action("find_next", "search_next_result", "_find_next", self._current_chat is not None,
                   ("messages.ID_F3",), context=False),
            Action("find_previous", "search_prev_result", "_find_previous", self._current_chat is not None,
                   ("messages.ID_SHIFT_F3",), context=False),
            # Before Back, whose Escape they take.
            Action("close_find", "search_close", "_escape_find", self._escape_closes_find(),
                   ("messages.ID_ESC",), context=False),
            Action("cancel_attachments", "telegram_cancel_attachments", "_cancel_attachments", bool(self._staged_files),
                   ("messages.ID_ESC",), context=False),
            Action("send_text", "send_message", "_on_send_text", can_send, ("composer.send",), composer_only=True),
            Action("newline", "shortcut_newline", "_insert_composer_newline", can_send,
                   ("composer.newline",), composer_only=True),
            Action("paste_message_text", "shortcut_paste", "_paste_message_list_text",
                   (can_send or can_attach) and not self._voice_pending(), ("message_list.paste",), list_only=True),
            Action("emoji", "emoji_button", "_insert_emoji", can_send or bool(self._staged_files),
                   ("messages.ID_CTRL_PERIOD",), button=True, context=False, native=True),
            Action("reply", "telegram_reply", "_on_reply", can_reply,
                   ("messages.ID_ALT_R",), button=True),
            Action("cancel_reply", "telegram_cancel_reply", "_cancel_reply", self._reply_to is not None),
            Action("react", "telegram_react", "_on_react", can_react,
                   ("messages.ID_CTRL_SHIFT_R",), button=True),
            Action("like", "reaction_thumbs_up", "_on_react", can_react,
                   ("message_list.like",), list_only=True, args=(None, THUMBS_UP)),
            *(Action(key, label, "_jump_unread_message", self._current_chat is not None,
                     (key,), list_only=True, args=(direction,))
              for key, label, direction in UNREAD_MESSAGE_SHORTCUTS),
            *self._reaction_actions(selected),
            *self._selected_message_actions(selected, properties),
            *self._telegram_bookmark_actions(selected),
            # Native, so that where one cannot attach the shortcut does not reach Switch account.
            Action("attach", "add_attachment", "_on_attach", can_attach,
                   ("messages.ID_CTRL_SHIFT_A",), button=True, context=False, native=True),
            Action("download", "save_as", "_on_download", bool(self._service and can_copy and selected.file_id),
                   ("messages.ID_CTRL_SHIFT_S",), button=True),
            # Space transcribes where Enter does (Settings > User interface), as in
            # WhatsApp; Play is then in the menu as Alt+Shift+N's item.
            Action("play", "play_voice_message_menu", "_play_selected",
                   self._can_play_selected() and not self._voice_pending(),
                   () if space_transcribes else ("message_list.play",),
                   button=True, list_only=True, context=not space_transcribes),
            Action("transcribe_space", "transcribe_inline_menu", "_transcribe_telegram_inline", space_transcribes,
                   ("message_list.play",), list_only=True, context=False),
            Action("toggle_audio", "telegram_toggle_audio", "toggle_telegram_playback", playback is not None,
                   ("main.ID_CTRL_ALT_SHIFT_P",)),
            Action("speed", self._speed_label(), "_cycle_speed", self._speed_available(), button=True, context=False),
            Action("speed_down", "shortcut_alt_comma_label", "_decrease_speed", self._speed_available(),
                   ("messages.ID_ALT_COMMA",), context=False, native=True),
            Action("speed_up", "shortcut_alt_period_label", "_increase_speed", self._speed_available(),
                   ("messages.ID_ALT_PERIOD",), context=False, native=True),
            Action("seek_back", "shortcut_shift_left_label", "_seek", seeking,
                   ("message_list.seek_back",), list_only=True, args=(-5,)),
            Action("seek_forward", "shortcut_shift_right_label", "_seek", seeking,
                   ("message_list.seek_forward",), list_only=True, args=(5,)),
            Action("seek_back_minute", "shortcut_shift_pageup_label", "_seek", seeking,
                   ("message_list.seek_back_minute",), list_only=True, args=(-60,)),
            Action("seek_forward_minute", "shortcut_shift_pagedown_label", "_seek", seeking,
                   ("message_list.seek_forward_minute",), list_only=True, args=(60,)),
            Action("seek_start", "telegram_audio_seek_start", "_seek", seeking,
                   ("message_list.start",), list_only=True, args=(0, "start")),
            Action("seek_end", "telegram_audio_seek_end", "_seek", seeking,
                   ("message_list.end",), list_only=True, args=(0, "end")),
            Action("record", "telegram_stop_recording" if recording else "record_voice_message",
                   "_voice_record_or_stop", bool(can_voice and self._voice_available() and not self._staged_files
                                                 and (voice_state == "idle" or recording)),
                   ("messages.ID_CTRL_R",) if voice_state == "idle" else (), button=True, context=False),
            Action("pause_voice", "resume_recording" if voice_state == "paused" else "pause_recording",
                   "_toggle_voice_pause", recording, ("messages.ID_CTRL_SHIFT_P",), button=True,
                   context=False),
            Action("send_voice", "send_voice_message", "_voice_send_command",
                   bool(can_voice and (voice_state == "ready" or recording)), ("messages.ID_CTRL_R",), button=True,
                   context=False),
            Action("discard_voice", "discard_voice_message", "_discard_voice",
                   recording or voice_state in ("opening", "processing", "ready"),
                   ("messages.ID_CTRL_SHIFT_D",), button=True, context=False),
            Action("back", "telegram_back", "_on_back", self._current_chat is not None and not self._voice_pending(),
                   ("messages.ID_ESC", "messages.CTRL_W"), button=True, context=False),
            *navigation,
        )

    def navigation_entries(self):
        return tuple(action for action in self._navigation_actions() if action.navigation_row and action.enabled)

    def navigation_row_labels(self):
        return {action.name: self._action_label_with_shortcut(action) for action in self.navigation_entries()}

    def run_navigation_row(self, name):
        for action in self.navigation_entries():
            if action.name == name:
                getattr(self, action.handler)(*action.args)
                return

    def run_navigation_shortcut(self, shortcut_id):
        if shortcut_id in _UNAVAILABLE_NAV:
            self.main_window.output(self.i18n.t("telegram_navigation_unavailable"), interrupt=True)
            return True
        for action in self._navigation_actions():
            if shortcut_id in action.keys:
                getattr(self, action.handler)(*action.args)
                return True
        return False

    def overridden_navigation_shortcuts(self):
        return _UNAVAILABLE_NAV.union(_AUDIO_EDGES, ("messages.ID_CTRL_SHIFT_O",), *(action.keys for action in self._navigation_actions()))

    def _run_action(self, view: str, name: str, *, menu=False):
        """*menu*: chosen in a menu, where an item may do what its key does not."""
        for action in self._actions(view):
            # A button still on screen a moment after Settings turned it off
            # says why, as WhatsApp's (ai_disabled, ai_summary_not_available).
            if action.name == name and (action.enabled or name in _BUTTONS_ONLY):
                getattr(self, action.menu_handler if menu and action.menu_handler else action.handler)(*action.args)
                return

    def _action_label(self, action: Action) -> str:
        if action.submenu == "quick_chats_menu":
            digit, chat = action.args
            if chat is not None:
                return self._telegram_quick_chat_assignment_label(digit, chat.key.account_id)
            return self.i18n.t(action.label).format(digit=digit)
        label = self.i18n.t(action.label).replace("&", "")
        if action.label.startswith("shortcut_") and ": " in label:
            return label.split(": ", 1)[1]
        if action.label == "recent_reactions":
            # "Recent reactions:" heads WhatsApp's spoken list; here it names a command.
            return label.rstrip(": ")
        return label

    def _action_bindings(self, action):
        overrides = self.main_window.settings.get(SECTION, {})
        return tuple(chord for key in action.keys if (chord := binding_for(
            _WINZAPP_BINDINGS[key], overrides, self.i18n.t)) is not None)

    def _action_label_with_shortcut(self, action):
        label = self._action_label(action)
        names = self._action_shortcut_names(action)
        if (action.enter or action.name in ("play", "open", "view_media", "open_location", "open_contact", "open_poll")
                and not (action.name in ("play", "view_media")
                         and self._enter_action(self._selected_message()) == "transcribe_inline")):
            names.append(self.i18n.t("shortcut_key_enter"))
        return f"{label} ({', '.join(names)})" if names else label

    def _action_shortcut_names(self, action):
        return [shortcut_name(chord, self.i18n) for chord in self._action_bindings(action)]

    def _find_action_for_key(self, view, chord, *, in_composer=False, in_message_list=False,
                             in_chat_list=False, in_call_list=False):
        for action in self._actions(view):
            if not action.enabled or (action.list_only and not (in_message_list or in_call_list)):
                continue
            if action.chat_list_only and not in_chat_list:
                continue
            if action.composer_only and not in_composer:
                continue
            if chord in self._action_bindings(action):
                if action.name == "back" and chord == (0, wx.WXK_ESCAPE) and in_composer and self._reply_to is not None:
                    return "cancel_reply"
                return action.name
        return None

    def _command_view(self, focus):
        if self.auth_pane.IsShown():
            return "auth"
        if self.calls_pane.IsShown():
            return "calls"
        if self.messages_pane.IsShown() and focus not in (self.chats_list, self.chat_search, self.public_search_button,
                                                          self.new_chat_button, self.chat_filter_button):
            return "messages"
        return "chats"

    def _telegram_key(self, event):
        focus = wx.Window.FindFocus()
        chord = telegram_chord(event)
        view = self._command_view(focus)
        if focus is getattr(self, "_telegram_mentions", None):
            # Enter and Escape never reach the list's own key handler: the
            # window uses them before a list box gets them.
            if chord == (0, wx.WXK_RETURN):
                self._pick_telegram_mention()
                return
            if chord == (0, wx.WXK_ESCAPE):
                self._dismiss_telegram_mentions(focus=True)
                return
            if _keeps_to_list(chord):
                event.Skip()
                return
        if focus is getattr(self, "_bot_button_list", None):
            if chord == (0, wx.WXK_RETURN):
                self._pick_listed_bot_button()
                return
            if chord[0] in (0, 4) and (32 <= chord[1] < 256 or chord[1] in _LIST_KEYS):
                # Letters and arrows move in the list rather than to the message field.
                event.Skip()
                return
        if focus is getattr(self, "_inline_bot_list", None):
            if chord == (0, wx.WXK_RETURN):
                self._pick_inline_result()
                return
            if chord == (0, wx.WXK_ESCAPE):
                self._dismiss_inline_bot(focus=True)
                return
            if _keeps_to_list(chord):
                event.Skip()
                return
        if focus is self.composer and chord == (0, wx.WXK_ESCAPE) and self._telegram_mentions.IsShown():
            self._dismiss_telegram_mentions()
            return
        if focus is self.composer and chord == (0, wx.WXK_ESCAPE) and self._inline_bot_list.IsShown():
            self._dismiss_inline_bot()
            return
        if chord == (2, wx.WXK_F1) or (chord == (0, wx.WXK_F1) and not hasattr(self.main_window, "on_f1")):
            self.show_telegram_help(view)
            return
        if self._selection_key(view, chord, focus):
            return
        if view != "auth":
            if view == "calls" and chord == (0, wx.WXK_ESCAPE):
                return
            if (view == "chats" and chord == (0, wx.WXK_ESCAPE)
                    and self.main_window.settings.get("user_interface", {}).get("escape_clears_filters", True)
                    and self._clear_chat_filters()):
                return
            for action in self._navigation_actions(view):
                if chord in self._action_bindings(action):
                    getattr(self, action.handler)(*action.args)
                    return
            if (name := self._find_action_for_key(view, chord, in_composer=focus is self.composer,
                                                 in_message_list=focus is self.messages_list,
                                                 in_chat_list=focus is self.chats_list,
                                                 in_call_list=view == "calls" and focus is self.calls_pane.current_list())):
                if name not in ("send_text", "newline"):
                    self._run_action(view, name)
                    return
            if view != "calls" and self._start_typing(focus, event, chord[0]):
                return
            if self._report_unavailable_key(view, chord, focus):
                return
        event.Skip()

    def _insert_emoji(self):
        choose_and_insert_emoji(self, self._writing_field(), self.i18n)

    def _insert_composer_newline(self):
        self.composer.WriteText("\n")

    def _composer_key(self, event):
        chord = event_chord(event)
        if (chord == (0, wx.WXK_DOWN) and self._telegram_mentions.IsShown()
                and self._mention_context() == self._mention_marker[0]):
            self._telegram_mentions.SetSelection(0)
            self._telegram_mentions.SetFocus()
            return
        if chord == (0, wx.WXK_DOWN) and self._show_inline_results():
            return
        name = self._find_action_for_key("messages", chord, in_composer=True)
        if name in ("send_text", "newline"):
            self._run_action("messages", name)
        elif (chord[1] == wx.WXK_RETURN
              and "composer.send" in self.main_window.settings.get(SECTION, {})):
            self._insert_composer_newline()
        else:
            event.Skip()

    def _refresh_action_buttons(self):
        layout_changed = False
        for action in self._actions("messages"):
            button = self._action_buttons.get(action.name)
            if action.name == "bot_buttons" and button is not None:
                # A list of the message's buttons stands in for a button here.
                layout_changed = self._refresh_bot_button_list(action.enabled) or layout_changed
                continue
            if button is not None:
                label = self._reactions_button_label() if action.name == "reactions" else self._action_label(action)
                if button.GetLabel() != label:
                    button.SetLabel(label)
                    # Who reacted changes its length, so it is laid out again, as in WhatsApp.
                    layout_changed = layout_changed or action.name == "reactions"
                shown = self._action_button_shown(action)
                if action.name == "speed":
                    shown = self._speed_button_visible()
                elif action.name == "open_attachment":
                    shown = action.enabled
                if button.IsShown() != shown:
                    if button.HasFocus() and not shown:
                        self._focus_after_hidden_button(action.name in MESSAGE_ROW_BUTTONS)
                    button.Show(shown)
                    layout_changed = True
                if button.IsEnabled() != action.enabled:
                    button.Enable(action.enabled)
        if layout_changed:
            self.messages_pane.Layout()

    def _action_button_shown(self, action):
        """As in WhatsApp, a button is there only while it can do something."""
        if not action.enabled:
            return False
        if action.name == "record" and not self._voice_pending():
            return not self._composer_has_text()  # Send takes its place.
        if action.name == "attach":
            return not self._voice_pending() and not self._staged_files
        if action.name == "emoji":
            return not self._staged_files
        return True

    def _composer_has_text(self):
        # IsEnabled would also be False while a dialog disables the window.
        return self.composer.IsThisEnabled() and bool(self.composer.GetValue().strip())

    def _focus_after_hidden_button(self, in_message_row=False):
        """Hand the focus on from a button that is being hidden."""
        if not in_message_row and (field := self._writing_field()).IsEnabled():
            field.SetFocus()
        else:
            self.messages_list.SetFocus()

    def _on_composer_text(self, event):
        event.Skip()
        # Typing the first character, or clearing the field, swaps Record and Send.
        if self._composer_has_text() != self._composer_had_text:
            self._refresh_action_buttons()

    def _list_key(self, view, event):
        key = event.GetKeyCode()
        if key == wx.WXK_WINDOWS_MENU or (key == wx.WXK_F10 and event.ShiftDown()):
            self._show_action_menu(view)
            return
        if view == "messages":
            chord = event_chord(event)
            if self._selection_key(view, chord, self.messages_list):
                return
            if (chord[0] == 0 and chord[1] in (wx.WXK_UP, wx.WXK_PAGEUP)
                    and focused_index(self.messages_list) <= 0 and self._load_older_history(step_back=True)):
                return
            if (chord[0] == 0 and chord[1] in (wx.WXK_DOWN, wx.WXK_PAGEDOWN)
                    and focused_index(self.messages_list) >= self.messages_list.GetItemCount() - 1
                    and self._load_newer_history(step_forward=True)):
                return
            for action in self._actions(view):
                if action.list_only and action.enabled and chord in self._action_bindings(action):
                    self._run_action(view, action.name)
                    return
        if view == "calls" and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            # The char hook handles the effective binding. Suppress the list's
            # implicit activation if Enter was reassigned in Settings.
            name = self._find_action_for_key(view, event_chord(event), in_call_list=True)
            if name is not None:
                self._run_action(view, name)
            return
        event.Skip()

    def _on_activate_message(self, event):
        if wx.GetApp() is not None and wx.GetKeyState(wx.WXK_CONTROL):
            return
        self._activate_message(self._message_at(event.GetIndex()))

    def _on_context_menu(self, view, event):
        control = self._list_for_view(view)
        position = event.GetPosition()
        if position != wx.DefaultPosition and hasattr(control, "HitTest"):
            hit = control.HitTest(control.ScreenToClient(position))
            index = hit[0] if isinstance(hit, tuple) else hit
            if index < 0:
                return
            focus_row(control, index)
        self._show_action_menu(view)

    def _context_target(self, view):
        if view == "chats":
            chat = self._selected_chat()
            return chat.key if chat else None
        if view == "calls":
            return message_identity(self._selected_call())
        return message_identity(self._selected_message())

    def _list_for_view(self, view):
        if view == "chats":
            return self.chats_list
        if view == "calls":
            return self.calls_pane.current_list()
        return self.messages_list

    def _show_action_menu(self, view, *, resolve=True):
        self._forget_offers()  # Settings read again for a menu, as WhatsApp's.
        control = self._list_for_view(view)
        target = self._context_target(view)
        if view == "messages" and resolve:
            selected = self._selected_message()
            if selected and self._properties_for(selected) is None:
                future = self._request_message_properties(selected)
                if future is not None:
                    token = self._context_waiter = object()

                    def open_if_selected():
                        if self.IsBeingDeleted() or self._context_waiter is not token:
                            return
                        self._context_waiter = None
                        if self._selection_is("messages", *target) and control.HasFocus():
                            self._show_action_menu(view, resolve=False)

                    wx.CallLater(700, open_if_selected)
                    future.add_done_callback(lambda _: wx.CallAfter(open_if_selected))
                    return
        actions = tuple(action for action in self._actions(view)
                        if action.enabled and action.context and not action.composer_only)
        if not actions:
            return
        selection = self._popup_actions(control, actions)
        if selection and target == self._context_target(view):
            self._run_action(view, selection[0], menu=True)
        elif control.IsShownOnScreen() and not control.HasFocus():
            control.SetFocus()

    def _popup_actions(self, control, actions):
        selection = []
        menu = wx.Menu()

        def fill(menu, actions):
            submenus = {}
            for action in actions:
                container = menu
                if action.submenu:
                    if action.submenu not in submenus:
                        submenu = wx.Menu()
                        menu.AppendSubMenu(submenu, self.i18n.t(action.submenu))
                        submenus[action.submenu] = submenu
                    container = submenus[action.submenu]
                label = self._action_label_with_shortcut(action)
                if action.submenu == "quick_chats_menu":
                    label = label.replace("&", "&&")
                item = container.Append(wx.ID_ANY, label)
                container.Bind(wx.EVT_MENU, lambda event, name=action.name: selection.append(name), item)

        bulk = [action for action in actions if action.bulk]
        single = [action for action in actions if not action.bulk]
        try:
            fill(menu, bulk)
            if bulk and single:
                menu.AppendSeparator()
            fill(menu, single)
            control.PopupMenu(menu)
        finally:
            menu.Destroy()
        return selection

    def telegram_help_lines(self, view=None):
        if view is None:
            if self.auth_pane.IsShown():
                return self.telegram_help_lines("auth")
            views = ("chats", "calls", "messages") if self._current_chat is not None else ("chats", "calls")
            return list(dict.fromkeys(line for item in views for line in self.telegram_help_lines(item)))
        if view == "auth":
            label = self.auth_label.GetLabel()
            return [label or self.status.GetLabel()]
        lines = [self.i18n.t("telegram_panel_keyboard")] if view == "chats" else []
        if view == "chats":
            lines.append(self.i18n.t("telegram_chat_search_routes"))
            lines.append(self.i18n.t("telegram_individual_help"))
        if view in SELECTION_VIEWS:
            lines.append(self.i18n.t("telegram_selection_help"))
        if view == "calls":
            lines.append(self.i18n.t("telegram_call_history"))
        self._forget_offers()
        actions = tuple(action for action in self._actions(view) if action.enabled and action.name not in _BUTTONS_ONLY)
        lines.extend(self._action_label_with_shortcut(action) for action in actions)
        if view == "messages" and (links := getattr(self, "_current_links", ())):
            label = self.i18n.t("links_list_label" if len(links) > 1 else "links_section_label")
            lines.append(f"{label} ({shortcut_name((0, wx.WXK_TAB), self.i18n)})")
        if any(action.name == "bot_buttons" for action in actions):
            lines.append(self.i18n.t("telegram_message_bot_tab_help"))
        return lines

    def show_telegram_help(self, view=None):
        lines = self.telegram_help_lines(view)
        window = self.main_window
        if getattr(window, "_account_hotkey_slots", None) is not None:
            from main_window.content_panels import COMBINED_CHATS_COMMAND, TELEGRAM_COMMAND
            from ui.shortcut_bindings import popup_item_label

            lines.append(TELEGRAM_COMMAND.help_label(window))
            if COMBINED_CHATS_COMMAND.available(window):
                lines.append(COMBINED_CHATS_COMMAND.help_label(window))
            active_slot = next((slot for slot, account in window._account_hotkey_slots.items()
                                if account == window.account_id), None)
            if active_slot is not None:
                label = popup_item_label(window, "WhatsApp", f"main.account[{active_slot}]")
                lines.append(label.replace("\t", "  "))
        wx.MessageBox("\n".join(lines), self.i18n.t("telegram_nav"), wx.OK, self)
