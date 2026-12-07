"""Telegram history behavior displayed by the native Calls lists."""

from __future__ import annotations

from core.locale_format import preview_time_text

from .call_history import CallHistoryPage, call_history_request, call_record, missed_call_query
from .list_rows import focus_row
from .models import message_from_td
from .panel_action_catalog import Action, profile_copy_actions
from .presentation import Row, message_body


def call_messages(service, raw_messages):
    for raw in raw_messages:
        if not raw or not raw.get("id") or not raw.get("chat_id"):
            continue
        message = message_from_td(raw, service.account_id)
        if message.call is not None:
            yield message


def call_history_row(service, message, panel):
    profile = service.chat_identity(message.key)
    name = (profile.title if profile else "") or panel.i18n.t("telegram_unnamed_chat")
    timestamp = preview_time_text(message.date, panel.i18n)
    text = ", ".join(filter(None, (name, message_body(panel, message), timestamp)))
    return Row((message.key, message.message_id), text, message)


class TelegramCallHistoryMixin:
    def _init_call_history(self):
        self._call_pages = {key: CallHistoryPage() for key in (False, True)}

    def _selected_call(self):
        return self.calls_pane.selected_call() if self.calls_pane.IsShown() else None

    def _open_telegram_call_history(self):
        if getattr(self._service, "authorization_state", None) != "authorizationStateReady":
            return
        if self._voice_pending():
            key = "telegram_voice_ready" if self._voice_state == "ready" else "recording_in_progress"
            self.main_window.output(self.i18n.t(key), interrupt=True)
            return
        self._pending_message_jump = None
        self._context_waiter = None
        self._stop_sending_activity()
        self._show_pane("calls", focus=False)
        self._show_current_call_tab()

    def _show_current_call_tab(self):
        tab = self.calls_pane.current_tab()
        page = self._call_pages[missed_call_query(tab)]
        if not page.loading and (page.dirty or not (page.loaded or page.failed)):
            self._load_telegram_calls(refresh=page.dirty)
        else:
            self._render_telegram_calls()
        self.calls_pane.focus_list()

    def _on_call_filter_changed(self, event):
        event.Skip()
        if self.calls_pane.IsShownOnScreen():
            self._show_current_call_tab()

    def _focus_call_list(self):
        self.calls_pane.focus_list()

    def _step_call_filter(self, direction):
        self.calls_pane.step_filter(direction)

    def _load_telegram_calls(self, refresh=False):
        service = self._service
        if service is None or service.authorization_state != "authorizationStateReady":
            return
        missed = missed_call_query(self.calls_pane.current_tab())
        page = self._call_pages[missed]
        offset = "" if refresh else page.next_offset
        if page.loading or offset is None:
            return
        page.loading, page.failed = True, False
        if not offset:
            page.dirty = False
        self._render_telegram_calls()

        def finish(result):
            page.accept(call_messages(service, result.get("messages") or ()), offset, result.get("next_offset"))
            self._render_telegram_calls()
            if page.dirty and self.calls_pane.IsShownOnScreen() and missed == missed_call_query(self.calls_pane.current_tab()):
                self._load_telegram_calls(refresh=True)

        def failed():
            page.loading, page.failed = False, True
            self._render_telegram_calls()
            if self.calls_pane.IsShownOnScreen() and missed == missed_call_query(self.calls_pane.current_tab()):
                self.main_window.output(self.i18n.t("telegram_action_failed"), interrupt=True)

        self._after_operation(service.request(call_history_request(offset, missed=missed)), finish,
                              valid=lambda: self._call_pages[missed] is page, fallback=failed)

    def _observe_call_history_change(self, event_kind, data):
        if event_kind == "message":
            if call_record(data.get("content") or {}, bool(data.get("is_outgoing"))) is None:
                return
        else:
            ids = data.get("message_ids") or (data.get("message_id"),)
            chat_id = data.get("chat_id")
            if not any((chat_id, message_id) in page.messages for page in self._call_pages.values()
                       for message_id in ids):
                return
        for page in self._call_pages.values():
            page.dirty = page.loaded or page.loading
        if self.calls_pane.IsShownOnScreen():
            self._load_telegram_calls(refresh=True)

    def _render_telegram_calls(self):
        if self._service is None or not self.calls_pane.IsShown():
            return
        tab = self.calls_pane.current_tab()
        page = self._call_pages[missed_call_query(tab)]
        rows = [call_history_row(self._service, message, self) for message in page.entries(tab)]
        more = page.loaded and page.next_offset is not None and not page.loading
        if not rows:
            status = ("loading" if page.loading else "telegram_action_failed" if page.failed else
                      "telegram_no_matching_calls_yet" if more else "calls_empty")
            rows = [Row(("calls_status", tab), self.i18n.t(status))]
        self.calls_pane.display_rows(tab, rows, more=more)

    def _call_actions(self):
        ready = getattr(self._service, "authorization_state", None) == "authorizationStateReady"
        tab = self.calls_pane.current_tab()
        page = self._call_pages[missed_call_query(tab)]
        selected = self._selected_call()
        profile = self._profile_for("calls") if selected is not None else None
        return (
            Action("open_call_chat", "calls_open_conversation", "_open_call_chat", selected is not None,
                   ("calls.open_chat",), list_only=True),
            Action("call_profile", "group_data" if profile and profile.is_group else "telegram_profile",
                   "_on_profile", selected is not None, args=("calls",)),
            Action("call_contact", "add_contact", "_on_add_contact", self._can_add_contact(profile), args=("calls",)),
            *profile_copy_actions(profile, view="calls"),
            Action("refresh_calls", "shortcut_calls_f5_label", "_load_telegram_calls", ready and not page.loading,
                   ("calls.ID_F5",), args=(True,)),
            Action("more_calls", "telegram_call_history_more", "_load_telegram_calls",
                   ready and page.loaded and page.next_offset is not None and not page.loading, context=False),
            Action("call_focus", "shortcut_calls_alt_l_label", "_focus_call_list", ready,
                   ("calls.ID_ALT_L",), context=False),
            Action("next_call_filter", "telegram_next_call_filter", "_step_call_filter", ready,
                   ("calls.next_filter",), context=False, args=(1,)),
            Action("previous_call_filter", "shortcut_previous_filter", "_step_call_filter", ready,
                   ("calls.previous_filter",), context=False, args=(-1,)),
        )

    def _on_call_activated(self, event):
        focus_row(self.calls_pane.current_list(), event.GetIndex())
        self._run_action("calls", "open_call_chat")

    def _open_call_chat(self):
        service, message = self._service, self._selected_call()
        if service is None or message is None:
            return

        def focus_call():
            if not self._history_ready or self._history_loading:
                self._pending_message_jump = focus_call
                return
            self._focus_messages()
            current = self._selected_message()
            if current is None:
                self._switch_history_window([message])
            else:
                self._go_to_message_id(current, message.message_id, lambda: None)

        def open_chat(chat):
            if chat is not None and chat.key == message.key:
                self._open_chat_preview(chat, choose_topic=False, after_open=focus_call)
            else:
                self._set_status("telegram_action_failed")

        chat = service.chat(message.key)
        if chat is not None:
            open_chat(chat)
        else:
            self._after_operation(service.chat_action(message.key, "getChat"),
                                  lambda result: open_chat(service.remember_chat(result)),
                                  valid=lambda: self._selection_is("calls", message.key, message.message_id))
