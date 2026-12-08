"""Open links and ordinary file attachments from the selected Telegram message."""

from __future__ import annotations

import os
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

import wx

from ui.dialogs.profile_picture_dialog import open_in_default_app
from ui.message_links import MessageLinksMixin

from .panel_dialogs import Choice, choose, restore_focus
from .panel_groups import is_group_invite
from .panel_message_actions import copy_allowed, message_identity


def openable_url(value):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if not value or any(char.isspace() or ord(char) < 32 for char in value) or "\\" in value:
        return ""
    try:
        parts = urlsplit(value)
        if not parts.scheme and not parts.netloc and not value.startswith(("/", "#")):
            value = "https://" + value
            parts = urlsplit(value)
            if not parts.hostname or "." not in parts.hostname:
                return ""
        if (parts.scheme in ("http", "https") and parts.hostname and parts.username is None and parts.password is None
                and parts.port != 0):
            return value
    except ValueError:
        pass
    return ""


def attachment_can_open(message):
    return bool(message and message.file_id)


def downloaded_attachment_path(response):
    local = response.get("local") or {}
    path = Path(local.get("path") or "")
    if not local.get("is_downloading_completed") or not path.is_absolute():
        raise FileNotFoundError(path)
    resolved = path.resolve(strict=True)
    if resolved.drive.startswith("\\\\") or not resolved.is_file():
        raise FileNotFoundError(path)
    return resolved


def message_content_choices(chat, message, properties=None):
    if message is None:
        return (), False
    links = tuple(dict.fromkeys(url for value in message.links if (url := openable_url(value))))
    file_open = copy_allowed(chat, message, properties) and attachment_can_open(message)
    return links, file_open


class TelegramContentMixin(MessageLinksMixin):
    def _refresh_message_links(self, *, relabel=False):
        selected = self._selected_message()
        links, _ = message_content_choices(self._current_chat, selected)
        links = list(links)
        if links == self._current_links and not (relabel and links):
            return
        if self._focused_link_url():
            self.messages_list.SetFocus()
        self._update_links_panel(links)

    def _activate_link(self, url):
        self._open_telegram_link(url)

    def _can_copy_message_link(self):
        message = self._selected_message()
        return copy_allowed(self._current_chat, message, self._properties_for(message))

    def _copy_focused_link(self, url):
        if self._can_copy_message_link():
            super()._copy_focused_link(url)

    def _link_menu_actions(self, url):
        actions = super()._link_menu_actions(url)
        return actions if self._can_copy_message_link() else actions[:1]

    def _open_selected_attachment(self):
        message = self._selected_message()
        if message is not None:
            self._open_telegram_attachment(
                message, valid=lambda: self._selection_is("messages", *message_identity(message)))

    def _can_preview_photo(self, message):
        return bool(self._service and attachment_can_open(message) and message.kind == "messagePhoto"
                    and not self._voice_pending()
                    and copy_allowed(self._current_chat, message, self._properties_for(message)))

    def _preview_photo(self, message=None):
        from ui.media_viewer import MediaViewerDialog

        message = self._selected_message() if message is None else message
        if not self._can_preview_photo(message):
            return
        self._stop_playback()
        future = self._service.download_file(message.file_id, wait=True)
        control = self.messages_list

        def load():
            return str(downloaded_attachment_path(future.result(timeout=90)))

        with MediaViewerDialog(self, self.main_window, [{
            "kind": "image",
            "loader": load,
            "caption": message.text,
            "filename": PureWindowsPath(message.media_name).name,
            "label": self.i18n.t("photo"),
        }]) as dialog:
            dialog.ShowModal()
        if self._selection_is("messages", *message_identity(message)):
            restore_focus(control)

    def _open_message_content(self):
        message = self._selected_message()
        if message is not None:
            self._open_content_for(self._current_chat, message,
                                   valid=lambda: self._selection_is("messages", *message_identity(message)))

    def _open_content_for(self, chat, message, *, valid):
        service = self._service
        links, can_open_file = message_content_choices(chat, message, self._properties_for(message))
        choices = [Choice(("link", link), link) for link in links]
        if can_open_file:
            display_name = PureWindowsPath(message.media_name).name
            label = self.i18n.t("telegram_open_attachment").replace("&", "")
            choices.insert(0, Choice(("file", ""), ", ".join(filter(None, (label, display_name)))))
        if not choices:
            return
        if len(choices) > 1:
            label = self.i18n.t("telegram_open_content")
            chosen = choose(self, label, label, choices)
        else:
            chosen = [choices[0].value]
        if not chosen or self._service is not service or not valid():
            return
        kind, value = chosen[0]
        if kind == "link":
            self._open_telegram_link(value)
        else:
            self._open_telegram_attachment(message, valid=valid)

    def _open_telegram_link(self, value):
        url = openable_url(value)
        if not url:
            self._set_status("telegram_action_failed")
            return
        if is_group_invite(url):
            self._preview_group_invite(url)
            return
        try:
            os.startfile(url)
        except OSError:
            if not wx.LaunchDefaultBrowser(url):
                self._set_status("telegram_action_failed")

    def _open_telegram_attachment(self, message, *, valid):
        service = self._service
        if (service is None or not attachment_can_open(message)
                or not copy_allowed(service.chat(message.key), message, self._properties_for(message))):
            return

        def received(response):
            if not copy_allowed(service.chat(message.key), message, self._properties_for(message)):
                self._set_status("telegram_attachment_open_failed")
                return
            try:
                open_in_default_app(str(downloaded_attachment_path(response)))
            except (OSError, ValueError):
                self._set_status("telegram_attachment_open_failed")

        future = service.download_file(message.file_id, wait=True)
        self._after_operation(future, received, failed="telegram_attachment_open_failed", valid=valid)
