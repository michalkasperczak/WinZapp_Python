"""Capabilities and execution for selected Telegram messages."""

from __future__ import annotations

from collections import OrderedDict
import ctypes
from pathlib import Path
from urllib.parse import urlsplit

import wx

from .edited_text import kept_entities
from .long_text import CAPTION_LIMIT, TEXT_LIMIT
from .models import is_failed
from .panel_long_text import MANUAL_ENTITIES
from .requests import send_text
from .panel_operations import accepts
from .panel_dialogs import Choice, choose


def _clipboard_version():
    """A number that grows each time something is copied, by any program."""
    return ctypes.windll.user32.GetClipboardSequenceNumber()


def copy_allowed(chat, message, properties=None):
    properties = properties or {}
    return bool(chat and message and message.can_save and not chat.protected
                and properties.get("can_be_saved", True)
                and not (properties.get("has_protected_content_by_other_user")
                         or properties.get("has_protected_content_by_current_user")))


def message_delete_scopes(chat, properties, message=None):
    if chat is None:
        return ()
    if is_failed(message):
        # It never reached anyone: TDLib keeps it on this device only.
        return ((False, "can_be_deleted_only_for_self", "delete_for_me"),) if properties.get(
            "can_be_deleted_only_for_self") else ()
    return tuple((revoke, permission, label) for revoke, permission, label in (
        (False, "can_be_deleted_only_for_self", "delete_for_me"),
        (True, "can_be_deleted_for_all_users", "delete_for_everyone"),
    ) if properties.get(permission) and (revoke or chat.kind != "chatTypeSupergroup"))


# The messages with a text to edit: a message's own, or the caption of media.
EDITABLE = frozenset({"messageText", "messageAnimation", "messageAudio", "messageDocument", "messagePhoto",
                      "messageVideo", "messageVoiceNote"})


def edit_request(key, raw, value):
    """TDLib's request and fields that make *value* the text, or the caption,
    of the message *raw*; what the user did not touch keeps its formatting."""
    content = raw.get("content") or {}
    is_text = content.get("@type") == "messageText"
    previous = content.get("text" if is_text else "caption") or {}
    old = previous.get("text") or ""
    entities = kept_entities(old, value, [entity for entity in previous.get("entities") or ()
                                          if (entity.get("type") or {}).get("@type") in MANUAL_ENTITIES])
    if not is_text:
        caption = {"@type": "formattedText", "text": value, "entities": entities} if value.strip() else None
        return "editMessageCaption", {"caption": caption, "show_caption_above_media": bool(
            content.get("show_caption_above_media"))}
    edited = send_text(key, value, entities=entities)["input_message_content"]
    edited["clear_draft"] = False
    if options := content.get("link_preview_options"):
        url = options.get("url")
        edited["link_preview_options"] = {**options, "url": ""} if url and url in old and url not in value else options
    return "editMessageText", {"input_message_content": edited}


def message_identity(message):
    return (message.key, message.message_id) if message is not None else None


class TelegramMessageActionsMixin:
    def _init_message_actions(self):
        self._message_capability_cache = OrderedDict()
        self._message_capability_pending = {}
        self._shared_sends = set()
        self._early_share_events = OrderedDict()

    def _properties_for(self, message):
        return self._message_capability_cache.get(message_identity(message))

    def _request_message_properties(self, message):
        key = message_identity(message)
        if (self._service is None or message is None or message.message_id <= 0
                or message.send_state and not is_failed(message)):
            return None
        if key in self._message_capability_pending:
            return self._message_capability_pending[key]
        if len(self._message_capability_pending) >= 16:
            return None
        service = self._service
        future = service.message_action(*key, "getMessageProperties")
        self._message_capability_pending[key] = future

        def finish():
            if self.IsBeingDeleted() or self._service is not service:
                return
            if self._message_capability_pending.get(key) is not future:
                return
            self._message_capability_pending.pop(key)
            try:
                self._message_capability_cache[key] = future.result()
            except Exception:
                self._message_capability_cache[key] = {}
            self._message_capability_cache.move_to_end(key)
            if len(self._message_capability_cache) > 64:
                self._message_capability_cache.popitem(last=False)
            if key == message_identity(self._selected_message()):
                self._refresh_action_buttons()

        future.add_done_callback(lambda _: wx.CallAfter(finish))
        return future

    def _prime_message_properties(self):
        selected = self._selected_message()
        if selected is not None and self._properties_for(selected) is None:
            self._request_message_properties(selected)

    def _invalidate_message_properties(self, chat_id, ids):
        for cache in (self._message_capability_cache, self._message_capability_pending):
            for key in list(cache):
                if key[0].chat_id == chat_id and (not ids or key[1] in ids):
                    cache.pop(key)

    def _with_message_right(self, message, right, action):
        service = self._service
        if service is None or message_identity(message) != message_identity(self._selected_message()):
            return
        future = service.message_action(message.key, message.message_id, "getMessageProperties")

        def ready(properties):
            if properties.get(right):
                action(properties)
            else:
                self._set_status("telegram_action_failed")

        self._after_operation(future, ready,
                              valid=lambda: self._selection_is("messages", *message_identity(message)))

    def _forward_selected(self, copy):
        message = self._selected_message()
        if message is None:
            return
        title = self.i18n.t("telegram_share_copy" if copy else "forward_message")
        service = self._service
        destination = self._select_destination(title, kind=message.kind)
        if destination is None:
            return

        def forward(properties):
            target = service.chat(destination)
            if target is None or not accepts(target, message.kind):
                self._set_status("telegram_no_destinations")
                return
            if not copy_allowed(service.chat(message.key), message, properties):
                self._set_status("telegram_action_failed")
                return
            future = service.forward(destination, message.key, message.message_id, copy=copy)

            def queued(response):
                results = response.get("messages") or ()
                self._observe_share_result(results[0] if results else None)

            self._after_operation(future, queued)

        self._with_message_right(message, "can_be_copied" if copy else "can_be_forwarded", forward)

    def _observe_share_result(self, message):
        if not message:
            self._set_status("telegram_action_failed")
            return
        state = (message.get("sending_state") or {}).get("@type")
        key = message.get("chat_id"), message.get("id")
        if state == "messageSendingStateFailed":
            self._set_status("status_failed")
        elif state != "messageSendingStatePending":
            self._set_status("status_sent")
        elif key in self._early_share_events:
            outcome, already_handled = self._early_share_events.pop(key)
            if not already_handled:
                self._set_status("status_sent" if outcome else "status_failed")
        else:
            self._shared_sends.add(key)
            self._set_status("status_pending", announce=False)

    def _observe_remote_send(self, event, current):
        data = event.data or {}
        key = data.get("chat_id"), data.get("old_message_id") or data.get("message_id")
        delivered = event.kind == "sent"
        if key in self._shared_sends:
            self._shared_sends.discard(key)
            self._set_status("status_sent" if delivered else "status_failed")
            if delivered:
                self._play_effect("message_sent_sound")
            return True
        self._early_share_events[key] = delivered, current
        self._early_share_events.move_to_end(key)
        if len(self._early_share_events) > 64:
            self._early_share_events.popitem(last=False)
        return False

    def _copy_message_link(self):
        message = self._selected_message()

        def fetch(_):
            future = self._service.message_action(message.key, message.message_id, "getMessageLink",
                                                  media_timestamp=0, for_album=False, in_message_thread=bool(message.key.topic_id))

            def copy(response):
                link = response.get("link") or ""
                parsed = urlsplit(link)
                if parsed.scheme == "https" and parsed.netloc == "t.me":
                    self._copy_to_clipboard(link)
                else:
                    self._set_status("telegram_action_failed")

            self._after_operation(future, copy, valid=lambda: self._selection_is("messages", *message_identity(message)))

        if message is not None:
            self._with_message_right(message, "can_get_link", fetch)

    def _copy_content_link(self):
        message = self._selected_message()
        if not copy_allowed(self._current_chat, message, self._properties_for(message)) or not message.links:
            return
        links = message.links
        if len(links) > 1:
            title = self.i18n.t("links_section_label")
            links = choose(self, title, self.i18n.t("links_list_label"), [Choice(url, url) for url in links])
        if links and message_identity(message) == message_identity(self._selected_message()):
            self._copy_to_clipboard(links[0])

    def _copy_attachment(self):
        message = self._selected_message()
        if not copy_allowed(self._current_chat, message, self._properties_for(message)) or not message.file_id:
            return
        clipboard = _clipboard_version()

        def copy(response):
            if _clipboard_version() != clipboard:
                self._report_late("telegram_copy_superseded")
                return
            current = self._service.chat(message.key)
            if not copy_allowed(current, message, self._properties_for(message)):
                self._set_status("telegram_action_failed")
                return
            local = response.get("local") or {}
            path = local.get("path") or ""
            copied = False
            if path and local.get("is_downloading_completed") and Path(path).is_file() and wx.TheClipboard.Open():
                try:
                    data = wx.FileDataObject()
                    data.AddFile(path)
                    copied = wx.TheClipboard.SetData(data)
                finally:
                    wx.TheClipboard.Close()
            self._set_status("telegram_copied" if copied else "telegram_action_failed")

        self._after_operation(self._fetch_file(message.file_id), copy)

    def _toggle_message_pin(self):
        message = self._selected_message()
        if message is None:
            return

        def update(_):
            fields = {} if message.is_pinned else {"disable_notification": True, "only_for_self": False}
            future = self._service.message_action(message.key, message.message_id,
                                                  "unpinChatMessage" if message.is_pinned else "pinChatMessage", **fields)
            self._after_operation(future, "telegram_message_unpinned" if message.is_pinned else "telegram_message_pinned")

        self._with_message_right(message, "can_be_pinned", update)

    def _edit_selected_message(self):
        message, service = self._selected_message(), self._service
        if message is None or service is None or message.kind not in EDITABLE:
            return
        is_text = message.kind == "messageText"
        value = self._ask_edited_text(message.text, TEXT_LIMIT if is_text else CAPTION_LIMIT)
        if (value is None or value == message.text or is_text and not value.strip()
                or service is not self._service):
            return

        def edit(raw):
            # Also when the user has moved on: what was typed must not be lost.
            if (raw.get("content") or {}).get("@type") != message.kind:
                self._set_status("edit_message_failed")
                return
            operation, fields = edit_request(message.key, raw, value)
            self._after_operation(service.message_action(message.key, message.message_id, operation, **fields),
                                  "status_edited", failed="edit_message_failed")

        self._after_operation(service.message_action(message.key, message.message_id, "getMessage"), edit,
                              failed="edit_message_failed")

    def _delete_selected_message(self):
        message = self._selected_message()
        if message is None:
            return
        properties = self._properties_for(message) or {}
        choices = message_delete_scopes(self._current_chat, properties, message)
        if not choices:
            return
        if len(choices) > 1:
            with wx.SingleChoiceDialog(self, self.i18n.t("telegram_delete_prompt"), self.i18n.t("delete_message"),
                                       [self.i18n.t(label) for _, _, label in choices]) as dialog:
                index = dialog.GetSelection() if dialog.ShowModal() == wx.ID_OK else -1
                if index < 0:
                    return
        else:
            index = 0
            title = self.i18n.t(choices[0][2])
            if wx.MessageBox(self.i18n.t("telegram_delete_confirm"), title, wx.YES_NO | wx.NO_DEFAULT, self) != wx.YES:
                return

        revoke, permission, _ = choices[index]

        def delete(_):
            future = self._service.chat_action(message.key, "deleteMessages", message_ids=[message.message_id], revoke=revoke)
            self._after_operation(future, "telegram_message_deleted")

        self._with_message_right(message, permission, delete)
