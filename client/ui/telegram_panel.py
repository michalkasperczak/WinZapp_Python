"""Telegram's first, separate WinZapp panel; no WhatsApp JID enters this view."""

from __future__ import annotations

from dataclasses import replace
import logging

import wx

from app_paths import data_path
from core.combined_chats import ROW_TEXT_UNITS
from main_window.content_panels import refresh_navigation_labels
from telegram.list_rows import focus_row, focused_index, nearest_kept, sync_rows
from telegram.modal_windows import end_windows
from telegram.models import SENDING_FAILED, ChatKey, ChatPreview, ExternalReply, MessagePreview, forum_topic_id
from telegram.panel_ai_media import close_ai_of_deleted
from telegram.panel_ai_summary import end_ai_summary
from telegram.panel_audio_speed import TelegramAudioSpeedMixin
from telegram.panel_blocked_people import TelegramBlockedPeopleMixin
from telegram.panel_bot_buttons import TelegramBotButtonsMixin
from telegram.panel_bot_chat import TelegramBotChatMixin
from telegram.panel_call_history import TelegramCallHistoryMixin
from telegram.panel_channels import TelegramChannelsMixin
from telegram.panel_chat_actions import CHAT_LISTS, TelegramChatActionsMixin
from telegram.panel_chat_filters import TelegramChatFiltersMixin
from telegram.panel_chats import TelegramChatsMixin
from telegram.panel_commands import MESSAGE_ROW_BUTTONS, TelegramCommandsMixin
from telegram.panel_connection import TelegramConnectionMixin
from telegram.panel_contacts import TelegramContactActionsMixin
from telegram.panel_content import TelegramContentMixin
from telegram.panel_downloads import TelegramDownloadsMixin
from telegram.panel_events import queue_panel_events
from telegram.panel_forum import TelegramForumMixin
from telegram.panel_group_members import TelegramGroupMembersMixin
from telegram.panel_group_search import TelegramGroupSearchMixin
from telegram.panel_groups import TelegramGroupsMixin
from telegram.panel_history import TelegramHistoryMixin
from telegram.panel_media_browser import TelegramMediaBrowserMixin
from telegram.panel_message_actions import TelegramMessageActionsMixin
from telegram.panel_message_view import TelegramMessageViewMixin
from telegram.panel_operations import TelegramOperationsMixin
from telegram.panel_playback import TelegramPlaybackMixin
from telegram.panel_polls import TelegramPollsMixin
from telegram.panel_presence import TelegramPresenceMixin
from telegram.panel_profiles import TelegramProfilesMixin
from telegram.panel_receipts import TelegramReceiptsMixin
from telegram.panel_report import TelegramReportMixin
from telegram.panel_private_actions import TelegramPrivateActionsMixin
from telegram.panel_search import TelegramSearchMixin
from telegram.panel_timeline_navigation import TelegramTimelineNavigationMixin
from telegram.panel_translation import end_translations, translate_arrival
from telegram.panel_inline_bots import TelegramInlineBotsMixin
from telegram.panel_mentions import TelegramMentionsMixin
from telegram.panel_voice import TelegramVoiceMixin
from telegram.message_notice import MessageNotices
from telegram.pasted_pictures import discard_old
from telegram.reaction_notice import window_in_front
from telegram.service import TelegramEvent, TelegramService
from telegram.session import TelegramSession, tdlib_parameters
from telegram.tdjson import TdJsonTransport
from telegram.toasts import clear_all_toasts
from telegram.transcriptions import (arrived as transcribe_arrival, deleted as transcriptions_deleted,
                                     forget as forget_transcriptions)
from telegram.unread_badge import TelegramUnreadBadgeMixin
from ui.accessible import (AccessibleConversationFilter, AccessibleDescribeButton, AccessibleEmojiButton,
                           AccessibleName as _AccessibleName, AccessibleNewConversationButton,
                           AccessibleSummarizeUnread, CompatListBoxMessagesCtrl)
from ui.telegram_calls_pane import TelegramCallsPane
from version import __version__


class _AccessibleRows(_AccessibleName):
    def __init__(self, label: str, rows, formatter):
        super().__init__(label)
        self.rows = rows
        self.formatter = formatter

    def GetName(self, childId):
        if childId == 0:
            return super().GetName(childId)
        rows = self.rows()
        if 1 <= childId <= len(rows):
            return wx.ACC_OK, self.formatter(rows[childId - 1])
        return wx.ACC_NOT_IMPLEMENTED, ""

    def GetRole(self, childId):
        if childId == 0:
            return wx.ACC_OK, wx.ROLE_SYSTEM_LIST
        return wx.ACC_NOT_IMPLEMENTED, 0


class TelegramPanel(TelegramChatsMixin, TelegramChatActionsMixin, TelegramChatFiltersMixin, TelegramCallHistoryMixin,
                    TelegramCommandsMixin, TelegramConnectionMixin, TelegramGroupsMixin, TelegramChannelsMixin,
                    TelegramBlockedPeopleMixin, TelegramBotButtonsMixin, TelegramBotChatMixin,
                    TelegramContactActionsMixin, TelegramReportMixin,
                    TelegramContentMixin, TelegramForumMixin, TelegramGroupMembersMixin, TelegramGroupSearchMixin,
                    TelegramHistoryMixin, TelegramDownloadsMixin,
                    TelegramMediaBrowserMixin, TelegramMessageActionsMixin,
                    TelegramOperationsMixin, TelegramPresenceMixin, TelegramProfilesMixin, TelegramReceiptsMixin,
                    TelegramMessageViewMixin, TelegramPrivateActionsMixin, TelegramSearchMixin,
                    TelegramTimelineNavigationMixin, TelegramMentionsMixin,
                    TelegramInlineBotsMixin, TelegramPollsMixin,
                    TelegramUnreadBadgeMixin,
                    TelegramVoiceMixin, TelegramPlaybackMixin, TelegramAudioSpeedMixin,
                    wx.Panel):
    def __init__(self, main_window, parent, credentials: tuple[int, str]):
        super().__init__(parent)
        self.main_window = main_window
        self.i18n = main_window.i18n
        self.account_id = main_window.account_id
        self._credentials = credentials
        self._service = None
        self._connection_generation = 0
        self._auth_mode = ""
        self._chats: list[ChatPreview] = []
        self._messages: list[MessagePreview] = []
        self._current_chat: ChatPreview | None = None
        self._reply_to: int | ExternalReply | None = None
        self._history_generation = 0
        self._history_refresh_call = None
        self._last_viewed_message = None
        self._sending = False
        self._composer_had_text = False
        self._reaction_pending = False
        self._bot_menu_followup = None
        self._adding_contact = set()
        self._saving_to_telegram = False
        self._context_waiter = None
        self._message_notices = MessageNotices(self)
        self._init_chat_view()
        self._init_chat_actions()
        self._init_chat_filters()
        self._init_call_history()
        self._init_forum_view()
        self._init_presence()
        self._init_chat_search()
        self._init_message_actions()
        self._init_downloads()
        self._init_reactions()
        self._init_voice()
        self._init_playback()
        self._build_ui()
        self._bind_message_accelerators()
        self.Bind(wx.EVT_CHAR_HOOK, self._telegram_key)
        self._show_pane("auth")

    def _build_ui(self) -> None:
        i18n = self.i18n
        root = wx.BoxSizer(wx.VERTICAL)
        self.status = wx.StaticText(self, label="")
        root.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)

        self.auth_pane = wx.Panel(self)
        auth = wx.BoxSizer(wx.VERTICAL)
        self.auth_label = wx.StaticText(self.auth_pane, label="")
        self.auth_field = wx.TextCtrl(self.auth_pane, style=wx.TE_PROCESS_ENTER)
        self.auth_accessible = _AccessibleName("")
        self.auth_field.SetAccessible(self.auth_accessible)
        self.auth_field.Bind(wx.EVT_TEXT_ENTER, self._on_auth_submit)
        self.auth_secret_field = wx.TextCtrl(self.auth_pane, style=wx.TE_PASSWORD | wx.TE_PROCESS_ENTER)
        self.auth_secret_accessible = _AccessibleName("")
        self.auth_secret_field.SetAccessible(self.auth_secret_accessible)
        self.auth_secret_field.Bind(wx.EVT_TEXT_ENTER, self._on_auth_submit)
        self.auth_button = wx.Button(self.auth_pane, label=i18n.t("telegram_continue"))
        self.auth_button.Bind(wx.EVT_BUTTON, self._on_auth_submit)
        self.connect_button = wx.Button(self.auth_pane, label=i18n.t("telegram_connect"))
        self.connect_button.Bind(wx.EVT_BUTTON, self._on_retry)
        for control in (self.auth_label, self.auth_field, self.auth_secret_field,
                        self.auth_button, self.connect_button):
            auth.Add(control, 0, wx.EXPAND | wx.ALL, 5)
            control.Hide()
        self.auth_pane.SetSizer(auth)
        root.Add(self.auth_pane, 1, wx.EXPAND)

        self.chats_pane = wx.Panel(self)
        chat_sizer = wx.BoxSizer(wx.VERTICAL)
        self.chat_search_label = wx.StaticText(self.chats_pane, label=i18n.t("search_conversations"))
        self.chat_search = wx.TextCtrl(self.chats_pane, style=wx.TE_PROCESS_ENTER)
        self.chat_search_accessible = _AccessibleName(i18n.t("search_conversations"))
        self.chat_search.SetAccessible(self.chat_search_accessible)
        self.chat_search.Bind(wx.EVT_TEXT, self._on_chat_search)
        self.chat_search.Bind(wx.EVT_KEY_DOWN, self._on_search_field_key)
        self.chat_search.Bind(wx.EVT_TEXT_ENTER, self._on_chat_search_enter)
        chat_sizer.Add(self.chat_search_label, 0, wx.LEFT | wx.TOP, 5)
        chat_sizer.Add(self.chat_search, 0, wx.EXPAND | wx.ALL, 5)
        self.public_search_button = wx.Button(self.chats_pane, label=i18n.t("telegram_search_public"))
        self.public_search_button.Bind(wx.EVT_BUTTON, lambda event: self._run_action("chats", "search_public"))
        chat_sizer.Add(self.public_search_button, 0, wx.LEFT | wx.BOTTOM, 5)
        self.new_chat_button = wx.Button(self.chats_pane, label=i18n.t("new_conversation"))
        self.new_chat_button.SetAccessible(AccessibleNewConversationButton())
        self.new_chat_button.Bind(wx.EVT_BUTTON, self._on_new_chat_button)
        chat_sizer.Add(self.new_chat_button, 0, wx.LEFT | wx.BOTTOM, 5)
        self.chat_filter_button = wx.Button(self.chats_pane, label=i18n.t("conv_filter_label"))
        self.chat_filter_button.SetAccessible(AccessibleConversationFilter())
        self.chat_filter_button.Bind(wx.EVT_BUTTON, lambda event: self._run_action("chats", "chat_filters"))
        chat_sizer.Add(self.chat_filter_button, 0, wx.LEFT | wx.BOTTOM, 5)
        self.chats_list = wx.ListCtrl(self.chats_pane, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        self.chats_list.InsertColumn(0, i18n.t("conversations").replace("&", ""), width=600)
        self.chats_accessible = _AccessibleRows(
            i18n.t("conversations"), lambda: self._chat_rows, lambda row: row.label)
        self.chats_list.SetAccessible(self.chats_accessible)
        self.chats_list.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_open_chat)
        self.chats_list.Bind(wx.EVT_LIST_ITEM_FOCUSED, self._on_chat_focused)
        self.chats_list.Bind(wx.EVT_CONTEXT_MENU, lambda event: self._on_context_menu("chats", event))
        self.chats_list.Bind(wx.EVT_KEY_DOWN, lambda event: self._list_key("chats", event))
        self.chats_list.Bind(wx.EVT_CHAR, self._on_chat_list_char)
        chat_sizer.Add(self.chats_list, 1, wx.EXPAND | wx.ALL, 5)
        self.chats_pane.SetSizer(chat_sizer)
        root.Add(self.chats_pane, 1, wx.EXPAND)

        self.messages_pane = wx.Panel(self)
        message_sizer = wx.BoxSizer(wx.VERTICAL)
        self._build_bot_sponsor(message_sizer)
        self.chat_heading = wx.StaticText(self.messages_pane, label="")
        message_sizer.Add(self.chat_heading, 0, wx.EXPAND | wx.ALL, 5)
        self._init_find(self.messages_pane, message_sizer)
        self._message_list_mode = self._configured_list_mode()
        self.messages_list = self._new_messages_list(self._message_list_mode)
        self._message_sizer = message_sizer
        message_sizer.Add(self.messages_list, 1, wx.EXPAND | wx.ALL, 5)
        self._create_message_links(self.messages_pane, message_sizer)
        row_actions_index = message_sizer.GetItemCount()
        self.reply_status = wx.StaticText(self.messages_pane, label="")
        message_sizer.Add(self.reply_status, 0, wx.EXPAND | wx.ALL, 5)
        self.composer_label = wx.StaticText(self.messages_pane, label=i18n.t("type_message"))
        message_sizer.Add(self.composer_label, 0, wx.LEFT | wx.TOP, 5)
        self.composer = wx.TextCtrl(self.messages_pane,
                                   style=wx.TE_MULTILINE | wx.TE_PROCESS_ENTER | wx.TE_DONTWRAP)
        self.composer_accessible = _AccessibleName(i18n.t("type_message"))
        self.composer.SetAccessible(self.composer_accessible)
        self.composer.Bind(wx.EVT_TEXT_ENTER, self._on_send_text)
        self.composer.Bind(wx.EVT_TEXT, self._on_telegram_composer_changed)
        self.composer.Bind(wx.EVT_TEXT, self._on_composer_text)
        self.composer.Bind(wx.EVT_TEXT_PASTE, self._on_paste)
        self.composer.Bind(wx.EVT_KEY_DOWN, self._composer_key)
        message_sizer.Add(self.composer, 0, wx.EXPAND | wx.ALL, 5)
        self._init_telegram_mentions(self.messages_pane, message_sizer)
        self._init_inline_bots(self.messages_pane, message_sizer)
        self._init_attachments(self.messages_pane, message_sizer)
        actions = wx.WrapSizer(wx.HORIZONTAL)
        self.send_button = wx.Button(self.messages_pane, label=i18n.t("send_message"))
        self.send_button.Bind(wx.EVT_BUTTON, self._on_send_text)
        actions.Add(self.send_button, 0, wx.ALL, 4)
        self._action_buttons = {}
        for action in self._actions("messages"):
            if not action.button:
                continue
            if action.name == "bot_buttons":
                button = self._init_bot_button_list(self.messages_pane)
            else:
                button = wx.Button(self.messages_pane, label=self._action_label(action))
                button.Bind(wx.EVT_BUTTON, lambda event, name=action.name: self._run_action("messages", name))
            self._action_buttons[action.name] = button
            if action.name in MESSAGE_ROW_BUTTONS:
                index = MESSAGE_ROW_BUTTONS.index(action.name)
                after = self._links_panel if index == 0 else self._action_buttons[MESSAGE_ROW_BUTTONS[index - 1]]
                button.MoveAfterInTabOrder(after)
                flags = wx.LEFT | wx.BOTTOM | (wx.EXPAND | wx.RIGHT if action.name == "bot_buttons" else 0)
                message_sizer.Insert(row_actions_index + index, button, 0, flags, 5)
            else:
                actions.Add(button, 0, wx.ALL, 4)
        # They name their keys as WhatsApp's do.
        self._action_buttons["ai_button"].SetAccessible(AccessibleDescribeButton())
        self._action_buttons["summary_button"].SetAccessible(AccessibleSummarizeUnread())
        # As in WhatsApp, Emoji comes first after the field.
        emoji = self._action_buttons["emoji"]
        emoji.SetAccessible(AccessibleEmojiButton())
        emoji.MoveBeforeInTabOrder(self.send_button)
        actions.Detach(emoji)
        actions.Insert(0, emoji, 0, wx.ALL, 4)
        # Right after Send, in this order: Record takes the place of Send while the
        # field is empty, and a recording keeps its controls next to the field.
        previous, position = self.send_button, 2
        for name in ("record", "pause_voice", "send_voice", "discard_voice", "attach"):
            if (button := self._action_buttons.get(name)) is not None:
                actions.Detach(button)
                actions.Insert(position, button, 0, wx.ALL, 4)
                button.MoveAfterInTabOrder(previous)
                previous, position = button, position + 1
        self._refresh_action_buttons()
        message_sizer.Add(actions, 0, wx.EXPAND)
        self.messages_pane.SetSizer(message_sizer)
        root.Add(self.messages_pane, 1, wx.EXPAND)
        self.calls_pane = TelegramCallsPane(self, _AccessibleRows)
        root.Add(self.calls_pane, 1, wx.EXPAND)
        self.SetSizer(root)

    @staticmethod
    def _list_column(label):
        item = wx.ListItem()
        item.SetText(label.replace("&", ""))
        return item

    def _configured_list_mode(self):
        mode = self.main_window.settings.get("user_interface", {}).get("message_list_mode", "classic")
        return "listbox" if mode in ("listbox", "dataview") else "classic"

    def _new_messages_list(self, mode):
        if mode == "listbox":
            control = CompatListBoxMessagesCtrl(self.messages_pane)
            control.set_key_down_handler(lambda event: self._list_key("messages", event))
        else:
            control = wx.ListCtrl(self.messages_pane, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
            control.Bind(wx.EVT_KEY_DOWN, lambda event: self._list_key("messages", event))
        label = self.i18n.t("messages").replace("&", "")
        control.InsertColumn(0, label, width=650)
        self.messages_accessible = _AccessibleRows(label, lambda: self._message_rows, lambda row: row.label)
        control.SetAccessible(self.messages_accessible)
        control.Bind(wx.EVT_LIST_ITEM_ACTIVATED, self._on_activate_message)
        control.Bind(wx.EVT_LIST_ITEM_FOCUSED, self._on_message_focused)
        control.Bind(wx.EVT_SET_FOCUS, self._on_messages_focus)
        control.Bind(wx.EVT_CONTEXT_MENU, lambda event: self._on_context_menu("messages", event))
        return control

    def _refresh_action_buttons(self):
        super()._refresh_action_buttons()
        self._refresh_send_button()
        self._refresh_message_links()

    def _on_messages_focus(self, event):
        event.Skip()
        self._release_held_reply()
        index = focused_index(self.messages_list)
        self._play_unread_cue(index)
        self._view_focused_message(index)

    def _set_message_rows(self, rows):
        self._plain_message_rows = rows
        listbox = self._message_list_mode == "listbox"
        if listbox and self.main_window.settings.get("user_interface", {}).get("show_listbox_item_count", False):
            count = len(rows)
            of = self.i18n.t("of")
            rows = [replace(row, label=f"{row.label}, {index} {of} {count}")
                    for index, row in enumerate(rows, start=1)]
        rows = self._marked_rows(rows, "messages", None if listbox else ROW_TEXT_UNITS)
        previous, self._message_rows = self._message_rows, rows
        if previous != rows:
            fallback = nearest_kept(previous, rows, focused_index(self.messages_list))
            if fallback < 0:
                fallback = self._unread_row if self._unread_row is not None else len(rows) - 1
            self._changing_message_rows = True
            try:
                index = sync_rows(self.messages_list, previous, rows, fallback=fallback,
                                  text_limit=None if listbox else ROW_TEXT_UNITS)
                if 0 <= index < len(rows):
                    self.messages_list.EnsureVisible(index)
            finally:
                self._changing_message_rows = False

    def apply_message_list_mode(self, mode=None):
        mode = self._configured_list_mode() if mode is None else (
            "listbox" if mode in ("listbox", "dataview") else "classic")
        if mode == self._message_list_mode:
            self._refresh_messages()
            return
        previous = self.messages_list
        slot = focused_index(previous)
        had_focus = previous.HasFocus()
        self._message_list_mode = mode
        self.messages_list = self._new_messages_list(mode)
        self._message_sizer.Replace(previous, self.messages_list)
        self._links_panel.MoveAfterInTabOrder(self.messages_list)
        after = self._links_panel
        for name in MESSAGE_ROW_BUTTONS:
            button = self._action_buttons[name]
            button.MoveAfterInTabOrder(after)
            after = button
        previous.Hide()
        previous.Destroy()
        self._message_rows = []
        self._refresh_chat_heading()
        self._refresh_messages()
        self.messages_pane.Layout()
        if slot >= 0 or had_focus:
            focus_row(self.messages_list, slot, take_focus=had_focus)
            self._refresh_message_links()

    def _show_pane(self, pane: str, *, focus=True) -> None:
        self.auth_pane.Show(pane == "auth")
        self.chats_pane.Show(pane in ("chats", "messages"))
        self.messages_pane.Show(pane == "messages")
        self.calls_pane.Show(pane == "calls")
        self.auth_pane.Layout()
        self.Layout()
        if not focus:
            return
        if pane == "calls":
            self.calls_pane.focus_list()
            return
        target = {"auth": self._active_auth_field(), "chats": self.chats_list,
                  "messages": self.messages_list}[pane]
        if pane == "auth" and not target.IsShown():
            target = self.connect_button
        if target.IsShown() and self.IsShownOnScreen() and not target.HasFocus():
            target.SetFocus()

    def _set_status(self, key: str, *, announce: bool = True, everywhere: bool = False, **fields) -> None:
        """*fields* fill the text's {placeholders}. *everywhere*: say it also
        while Telegram is not on screen."""
        self._status_key = key
        value = self.i18n.t(key).format(**fields) if fields else self.i18n.t(key)
        if self.status.GetLabel() != value:
            self.status.SetLabel(value)
        if announce and ((everywhere and not getattr(self.main_window, "background_mode", False))
                         or self.IsShownOnScreen() or self._chat_in_view("shared_chats") is not None):
            self.main_window.output(value)

    def _active_auth_field(self):
        return self.auth_secret_field if self._auth_mode == "password" else self.auth_field

    def restore_focus(self) -> None:
        for pane in ("auth", "calls", "messages", "chats"):
            if getattr(self, f"{pane}_pane").IsShown():
                self._show_pane(pane)
                return

    def on_show(self) -> None:
        if self._service is not None:
            if self._service.authorization_state == "authorizationStateReady":
                if self._configured_list_mode() != self._message_list_mode:
                    self.apply_message_list_mode()
                if self._current_chat is not None and self._voice_pending():
                    self._show_pane("messages")
                else:
                    self._show_pane("chats")
                self._refresh_chats()
            else:
                self._show_pane("auth")
            return
        self._connect()

    def _clear_auth_controls(self) -> None:
        self._auth_mode = ""
        for control in (self.auth_label, self.auth_field, self.auth_secret_field,
                        self.auth_button, self.connect_button):
            control.Hide()

    def start_background_session(self) -> None:
        if (not self.IsBeingDeleted() and self._service is None
                and TelegramSession(data_path()).key_file.is_file()):
            self._connect()

    def _connect(self) -> None:
        self._signed_out = False
        self._clear_auth_controls()
        if not self._voice_keeps_chat():
            self._show_pane("auth")
        self._set_status("telegram_connecting")
        discard_old()
        try:
            api_id, api_hash = self._credentials
            session = TelegramSession(data_path())
            params = tdlib_parameters(
                api_id=api_id, api_hash=api_hash, language=self.i18n.language,
                app_version=__version__, session=session,
            )
            transport = TdJsonTransport()
            generation = self._connection_generation
            self._service = TelegramService(
                transport, self.account_id, params,
                queue_panel_events(wx.CallAfter, lambda event: self._on_event_ui(generation, event)),
            )
            self._service.start()
        except Exception:
            self.close()
            self._connection_problem("telegram_connect_failed")

    def _on_retry(self, event=None) -> None:
        self.close()
        self._connect()

    def _connection_problem(self, key: str, *, announce=True, everywhere=False) -> None:
        self._clear_auth_controls()
        self.connect_button.Show()
        self._show_pane("auth")
        self._set_status(key, announce=announce, everywhere=everywhere)

    def _on_event_ui(self, generation: int, event: TelegramEvent) -> None:
        if self.IsBeingDeleted() or generation != self._connection_generation:
            return
        if event.kind in ("authorization", "chats"):
            combined = getattr(self.main_window, "combined_chats_panel", None)
            if combined is not None:
                combined.directory_changed()
            self._schedule_unread_badge()
        if event.kind == "authorization":
            self._authorization_state(event.data)
            self.apply_offline_mode()
        elif event.kind == "chats":
            self._schedule_chat_refresh()
        elif event.kind == "forum_topics_changed":
            self._invalidate_forum_topics(event.data)
        elif event.kind == "chat_action":
            self._handle_chat_action(event.data or {})
        elif event.kind == "message_notification":
            self._message_notices.notified(event.data)
        elif event.kind == "notifications_removed":
            toasts = getattr(self.main_window, "telegram_toasts", None)
            if toasts is not None:
                toasts.clear_notifications(event.data)
        elif event.kind == "block_changed":
            toasts = getattr(self.main_window, "telegram_toasts", None)
            if toasts is not None:  # One of a chat that no list shows now, if they were blocked.
                toasts.clear_for_chat(ChatKey("telegram", self.account_id, event.data))
            self._render_telegram_calls()
        elif event.kind == "unread_reactions":
            self._on_unread_reactions(event.data or {})
        elif event.kind == "presence" and self._active_chat_filter() == "online":
            self._schedule_chat_refresh()
        elif event.kind in ("message", "message_changed"):
            data = event.data or {}
            if (data.get("interaction") and self._current_chat is not None and self._current_chat.is_channel
                    and data.get("chat_id") == self._current_chat.key.chat_id):
                return  # Views and reactions, which a channel's rows do not show.
            self._observe_call_history_change(event.kind, data)
            if event.kind == "message":
                self._message_notices.arrived(data)
                transcribe_arrival(self, data)
                translate_arrival(self, data)
            if event.kind == "message_changed":
                ids = data.get("message_ids") or ([data["message_id"]] if data.get("message_id") else ())
                self._invalidate_message_properties(data.get("chat_id"), ids)
                if data.get("message_ids"):
                    transcriptions_deleted(self, data)
                    close_ai_of_deleted(self, data)
            if self._current_chat is not None and data.get("chat_id") == self._current_chat.key.chat_id:
                if event.kind == "message_changed":
                    if data.get("message_ids"):
                        if not data.get("from_cache"):
                            self._drop_history_messages(data["message_ids"])
                    else:
                        self._refresh_history_message(data.get("message_id"))
                    return
                topic = forum_topic_id(data)
                if self._current_chat.key.topic_id != (topic or (1 if self._current_chat.is_forum else None)):
                    return
                if (event.kind == "message" and not data.get("is_outgoing")
                        and data.get("id", 0) > self._current_chat.last_read_inbox_id):
                    if self._unread_after is None:
                        self._unread_after = self._current_chat.last_read_inbox_id
                    self._unread_hint = max(1, self._unread_hint)
                    self._note_unread_arrived(data.get("id"))
                    self._read_arrived_message(data.get("id"), data.get("date"))
                self._history_dirty = True
                if self.IsShownOnScreen() and self.messages_pane.IsShown():
                    if data.get("is_outgoing") and data.get("sending_state") and not self._history_at_latest:
                        # Sent from here: as in Telegram, to the end, where it and the answers are.
                        self._return_to_recent_history()
                    else:
                        self._schedule_history_refresh()
        elif event.kind in ("sent", "send_failed"):
            data = event.data or {}
            if event.kind == "sent":
                self._pasted_picture_sent(data)
                self._delete_sent_voice(data.get("chat_id"), data.get("old_message_id"))
            if (event.kind == "sent" and data.get("content_type") == "messageText"
                    and data.get("topic_id") and data.get("chat_id")):
                self._remember_written_topic(ChatKey("telegram", self.account_id, data["chat_id"], data["topic_id"]))
            chat = self._current_chat
            current = bool(chat and data.get("chat_id") == chat.key.chat_id
                           and chat.key.topic_id == (data.get("topic_id") or (1 if chat.is_forum else None)))
            shared = self._observe_bulk_send(event) or self._observe_remote_send(event, current)
            if (event.kind == "send_failed" and not (
                    (current or shared) and self.IsShownOnScreen() and window_in_front(self.main_window))):
                self._message_notices.send_failed(data.get("message") or {})
            if current:
                old_id = data.get("old_message_id")
                new_id = data.get("new_message_id")
                if old_id and new_id != old_id:
                    self._message_id_changed(old_id, new_id)
                    self._replace_sent_message(old_id, new_id, "" if event.kind == "sent" else SENDING_FAILED)
                self._schedule_history_refresh()
                voice = self._observe_voice_send(data, event.kind == "sent")
                if event.kind == "sent" and not shared:
                    self._confirm_sent()
                elif event.kind == "send_failed" and not voice and not shared:
                    self._set_status("status_failed")
        elif event.kind == "connection":
            self._on_connection_state(event.data)
        elif event.kind == "error":
            self._session_failed()
        elif event.kind == "file":
            data = event.data or {}
            self._audio_file_update(data)
            self._on_file_progress(data)

    def _play_effect(self, effect):
        sound = getattr(self.main_window, effect, None)
        if sound is not None and self.IsShownOnScreen():
            try:
                sound.play()
                return True
            except Exception:
                logging.debug("Telegram could not play a WinZapp sound", exc_info=True)
        return False

    def _confirm_sent(self):
        self._set_status("status_sent", announce=False)
        self._play_effect("message_sent_sound")

    def _refresh_chat_heading(self):
        chat = self._current_chat
        if chat is None:
            return
        name = chat.title.strip() or self.i18n.t("telegram_unnamed_chat")
        if chat.topic_name:
            topic = self.i18n.t("telegram_topic_label").format(name=chat.topic_name)
            name = f"{name}, {topic}"
        from main_window.combined_chats import combined_chat_context

        if (row := combined_chat_context(self.main_window, "telegram")) is not None:
            name = f"{name}, {row.account_service}"
        heading = "type_message_group" if chat.is_group else "type_message"
        label = f"{self.i18n.t(heading).replace('&', '')} {name}"
        if self.chat_heading.GetLabelText() != name:
            self.chat_heading.SetLabelText(name)
        if self.composer_label.GetLabelText() != label:
            self.composer_label.SetLabelText(label)
            self.composer_accessible.label = label
            self.composer.SetName(label)
        list_label = f"{self.i18n.t('messages').replace('&', '')}, {name}"
        if self.messages_accessible.label != list_label:
            self.messages_accessible.label = list_label
            self.messages_list.SetName(list_label)

    def _authorization_state(self, state: str) -> None:
        fields = {
            "authorizationStateWaitPhoneNumber": ("phone", "telegram_phone"),
            "authorizationStateWaitCode": ("code", "telegram_code"),
            "authorizationStateWaitPassword": ("password", "telegram_password"),
            "authorizationStateWaitEmailAddress": ("email", "telegram_email"),
            "authorizationStateWaitEmailCode": ("email_code", "telegram_email_code"),
        }
        if state == "authorizationStateReady":
            self._set_status("telegram_connected", everywhere=self._connection_lost)
            self._connection_lost = False
            clear_all_toasts(self.main_window)  # One that said the session had ended.
            if self._voice_keeps_chat():
                self._history_loading = False  # What the last session was asked for never comes.
                self._schedule_history_refresh()
            else:
                self._show_pane("chats")
            if self.IsShownOnScreen():
                self._refresh_chats()
            self._service.load_chats(archived=True)
        elif state in fields:
            self._auth_mode, key = fields[state]
            self.connect_button.Hide()
            self.auth_label.SetLabel(self.i18n.t(key))
            self.auth_accessible.label = self.i18n.t(key)
            self.auth_secret_accessible.label = self.i18n.t(key)
            self.auth_field.Clear()
            self.auth_secret_field.Clear()
            self.auth_label.Show()
            self.auth_field.Show(self._auth_mode != "password")
            self.auth_secret_field.Show(self._auth_mode == "password")
            self.auth_button.Show()
            self._show_pane("auth")
            self._set_status(key, announce=False)
        elif state == "authorizationStateLoggingOut":
            self._signed_out = True
            self._cancel_bulk_transcription_now()
            end_ai_summary(self)
            end_translations(self)
            forget_transcriptions(self.main_window)
        elif state == "authorizationStateClosed":
            self._stop_connection_checks()
            self._cancel_history_refresh()
            self._drop_selections()
            self._service = None
            self._connection_generation += 1
            clear_all_toasts(self.main_window)
            self._refresh_unread_badge()
            end_windows()
            self._session_over("telegram_signed_out" if self._signed_out else "telegram_disconnected")
        elif state != "authorizationStateClosing":
            self._connection_problem("telegram_auth_unsupported")
        if self.IsShownOnScreen():
            refresh_navigation_labels(self.main_window)

    def _on_auth_submit(self, event=None) -> None:
        if self._service is None:
            return
        field = self._active_auth_field()
        value = field.GetValue().strip()
        if not value:
            return
        submit = {
            "phone": self._service.submit_phone,
            "code": self._service.submit_code,
            "password": self._service.submit_password,
            "email": self._service.submit_email_address,
            "email_code": self._service.submit_email_code,
        }.get(self._auth_mode)
        if submit is None:
            return
        future = submit(value)
        field.Clear()
        future.add_done_callback(lambda f: wx.CallAfter(self._on_action_result, f))

    def _on_action_result(self, future, success_key: str | None = None) -> None:
        if future.exception() is not None:
            self._set_status("telegram_action_failed")
        elif success_key:
            self._set_status(success_key)

    def close(self, *, keep_voice=False) -> None:
        self._connection_generation += 1
        self._history_generation += 1
        if self._service is not None:
            self._finish_viewing(at_once=True)
        service, self._service = self._service, None
        if wx.IsMainThread():
            self._release_ui_resources(keep_voice)
        else:
            wx.CallAfter(self._release_ui_resources, keep_voice)
        if service is not None:
            service.close()

    def _release_ui_resources(self, keep_voice=False):
        if self.IsBeingDeleted():
            return
        clear_all_toasts(self.main_window)
        self._refresh_unread_badge()
        self._stop_connection_checks()
        self._connection_lost = False
        self._cancel_history_refresh()
        self._cancel_chat_refresh()
        self._cancel_online_filter_refresh()
        self._drop_selections()
        self._drop_staged_files()
        self._bulk_sends = {}
        self._init_call_history()
        self.calls_pane.reset()
        self._reset_presence()
        self._init_forum_view()
        self._reaction_pending = False
        self._unread_reaction_tracker.clear()
        self._adding_contact.clear()
        self._saving_to_telegram = False
        end_translations(self)
        end_windows()
        self._dismiss_telegram_mentions()
        self._dismiss_inline_bot()
        self._inline_bot_ids.clear()
        self._inline_bot_lookups.clear()
        self._mention_drafts.clear()
        self._refresh_mention_buttons()
        self._context_waiter = None
        self._chat_update_pending.clear()
        self._message_capability_cache.clear()
        self._message_capability_pending.clear()
        self._shared_sends.clear()
        self._early_share_events.clear()
        self._init_downloads()
        self._stop_playback()
        if not keep_voice:
            self._discard_voice()

    def on_hide(self) -> None:
        self._stop_sending_activity()
        self._cancel_chat_refresh()
        self._cancel_online_filter_refresh()
        self._cancel_history_refresh()
        self._pending_message_jump = None
        self._context_waiter = None
        self._drop_selections()
        self._stop_playback()
        if self._voice_state in ("recording", "paused"):
            self._stop_voice()
        elif self._voice_state == "opening":
            self._discard_voice()

    def refresh_labels(self) -> None:
        i18n = self.i18n
        for label, key in ((self.connect_button, "telegram_connect"),
                           (self.auth_button, "telegram_continue"),
                           (self.send_button, "send_message")):
            label.SetLabel(i18n.t(key))
        self.composer_accessible.label = i18n.t("type_message")
        self.chat_search_label.SetLabel(i18n.t("search_conversations"))
        self.chat_search_accessible.label = i18n.t("search_conversations")
        self.public_search_button.SetLabel(i18n.t("telegram_search_public"))
        self.new_chat_button.SetLabel(i18n.t("new_conversation"))
        self.chat_filter_button.SetLabel(i18n.t("conv_filter_label"))
        self._refresh_attachment_labels()
        self._refresh_find_labels()
        chat_list_key = CHAT_LISTS[self._open_list]
        self.chats_accessible.label = i18n.t(chat_list_key)
        self.messages_accessible.label = i18n.t("messages")
        for control, key in ((self.chats_list, chat_list_key), (self.messages_list, "messages")):
            control.SetColumn(0, self._list_column(i18n.t(key)))
        if getattr(self, "_status_key", None):
            self.status.SetLabel(i18n.t(self._status_key))
        self._refresh_chat_heading()
        if self._reply_to is not None:
            self.reply_status.SetLabel(i18n.t("telegram_replying"))
        if self._auth_mode:
            auth_key = {
                "phone": "telegram_phone", "code": "telegram_code",
                "password": "telegram_password", "email": "telegram_email",
                "email_code": "telegram_email_code",
            }.get(self._auth_mode)
            if auth_key:
                self.auth_label.SetLabel(i18n.t(auth_key))
                self.auth_accessible.label = i18n.t(auth_key)
                self.auth_secret_accessible.label = i18n.t(auth_key)
        self._refresh_chats()
        self._refresh_messages()
        self._refresh_message_links(relabel=True)
        self.calls_pane.refresh_labels()
        self._render_telegram_calls()
