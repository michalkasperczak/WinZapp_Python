"""Open links and ordinary file attachments from the selected Telegram message."""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import wx

from ui.conversation_panel.media_paths import reveal_file_in_folder
from ui.dialogs.profile_picture_dialog import open_in_default_app
from ui.message_links import MessageLinksMixin

from .attachment_names import attachment_filename, plain_name, runnable_type
from .message_links import shows_address
from .modal_windows import is_open, native_window, show_modal
from .panel_dialogs import Choice, choose, restore_focus
from .panel_groups import is_group_invite
from .panel_links import TelegramLinksMixin, is_telegram_link
from .panel_message_actions import copy_allowed, message_identity
from .transcriptions import enter_transcribes


#: What opens in WinZapp's own viewer, with its name there.
VIEWED_MEDIA = {"messagePhoto": ("image", "photo"), "messageVideo": ("video", "video"),
                "messageVideoNote": ("video", "video_message"), "messageAnimation": ("video", "telegram_animation")}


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
        if (parts.scheme in ("http", "https", "tg") and parts.hostname and parts.username is None and parts.password is None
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


def location_url(message):
    latitude, longitude = message.location
    return f"https://www.google.com/maps/search/?api=1&query={latitude},{longitude}"


class TelegramContentMixin(TelegramLinksMixin, MessageLinksMixin):
    # {message_identity: path} of the copies Save as made; replaced on every change.
    _saved_attachments = {}
    # finish(at_once) of the viewer that is open, or None.
    _viewing = None
    # The file the open viewer shows (a transcription leaves it alone).
    _viewing_file = None

    def _enter_action(self, message, transcribes=True):
        """The command Enter gives on *message*: what it does in a WhatsApp
        chat. "" where there is nothing to open, as with a sticker.
        *transcribes*: False for what Enter does when it does not transcribe."""
        if message is None:
            return ""
        if transcribes and enter_transcribes(self, message):
            return "transcribe_inline"
        if message.kind in ("messageVoiceNote", "messageAudio"):
            return "play"
        if message.kind in VIEWED_MEDIA:
            return "view_media"
        if message.location is not None:
            return "open_location"
        if message.kind == "messageContact":
            return "open_contact"
        if message.poll is not None:
            return "open_poll"
        if message.file_id or message_content_choices(None, message)[0]:
            return "open_content"
        return "show_text" if message.text or message.kind == "messageAnimatedEmoji" else ""

    def _activate_message(self, message, transcribes=True):
        match self._enter_action(message, transcribes):
            case "transcribe_inline":
                self._transcribe_telegram_inline(message)
            case "play":
                if self._voice_pending():
                    self.main_window.output(self.i18n.t(self._voice_busy_status()), interrupt=True)
                elif self._can_play_message(message):
                    self._play_message(message)
            case "view_media":
                self._view_media(message)
            case "open_content" if message.file_id:
                self._open_selected_attachment(message)
            case "open_content":
                self._open_message_link(message, message_content_choices(None, message)[0][0])
            case "open_location":
                self._open_location(message)
            case "open_contact":
                self._open_contact(message)
            case "open_poll":
                self._open_poll(message)
            case "show_text":
                self._show_telegram_text(message)

    def _open_location(self, message=None):
        message = self._selected_message() if message is None else message
        if message is not None and message.location is not None:
            self._open_in_browser(location_url(message))

    def _open_contact(self, message=None):
        """Open the chat with the person on a contact card."""
        service = self._service
        message = self._selected_message() if message is None else message
        if service is None or message is None or message.kind != "messageContact":
            return
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()), interrupt=True)
            return
        if not (message.contact_user_id or message.contact_phone):
            self._set_status("contact_no_number")
            return

        self._open_person(message.contact_user_id, message.contact_phone, lambda: (
            self._group_selection_is("current", message.key) and not self._voice_pending()))

    def _open_person(self, user_id, phone, valid):
        """Open the chat with somebody known by their id or else phone number."""
        service = self._service

        def opened(raw):
            chat = service.remember_chat(raw)
            if chat is None:
                self._set_status("telegram_action_failed")
            else:
                self._open_chat_preview(chat)

        def open_chat(user_id):
            request = service.request({"@type": "createPrivateChat", "user_id": user_id, "force": False})
            self._after_operation(request, opened, valid=valid)

        def not_found():
            unknown = getattr(request.exception(), "code", None) == 404
            self._set_status("telegram_contact_not_found" if unknown else "telegram_action_failed")

        if user_id:
            open_chat(user_id)
        else:
            request = service.request({"@type": "searchUserByPhoneNumber", "phone_number": phone,
                                       "only_local": False})
            self._after_operation(request, lambda user: open_chat(user.get("id")), valid=valid, fallback=not_found)

    def _remember_saved_attachment(self, message, path):
        self._saved_attachments = {**self._saved_attachments, message_identity(message): str(path)}

    def _show_saved_attachment(self):
        """Show in its folder the copy Save as made, as in a WhatsApp chat."""
        message = self._selected_message()
        path = self._saved_attachments.get(message_identity(message))
        if path is None:
            status = "show_in_folder_save_first"
        else:
            try:
                status = "" if reveal_file_in_folder(path) else "show_in_folder_missing"
            except OSError:
                status = "show_in_folder_failed"
        if status:
            self.main_window.output(self.i18n.t(status), interrupt=True)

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

    def _open_selected_attachment(self, message=None):
        message = self._selected_message() if message is None else message
        if message is not None:
            self._open_telegram_attachment(message, valid=lambda: self._group_selection_is("current", message.key))

    def _can_view_media(self, message):
        return bool(self._service and attachment_can_open(message) and message.kind in VIEWED_MEDIA)

    def _view_media(self, message=None):
        """A photo, video, video message or animation in WinZapp's own viewer.
        Telegram forbids saving and copying those of a protected chat, not
        seeing them: there the viewer does not save, and no file is kept."""
        from ui.media_viewer import MediaViewerDialog

        message = self._selected_message() if message is None else message
        if not self._can_view_media(message):
            return
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()), interrupt=True)
            return
        service = self._service
        allowed = copy_allowed(service.chat(message.key), message, self._properties_for(message))
        self._stop_playback()
        future = self._fetch_file(message.file_id)
        control = self.messages_list
        kind, label = VIEWED_MEDIA[message.kind]
        seen = []

        def load():
            try:
                return str(downloaded_attachment_path(self._wait_for_file(future, message.file_id)))
            except Exception:
                wx.CallAfter(failed)
                raise

        def failed():
            if is_open(dialog):
                self.main_window.output(self.i18n.t("media_viewer_error"))

        def finish(at_once):
            if seen:
                service.open_message_content(message.key, message.message_id)
            if not allowed and not message.is_outgoing:
                if at_once and wx.IsMainThread():
                    dialog._stop_current_media()  # Which holds the file.
                self._drop_file(message.file_id, future, at_once)

        self._viewing, self._viewing_file = finish, message.file_id
        with MediaViewerDialog(self, self.main_window, [{
            "kind": kind,
            "loader": load,
            # There it could be copied; the message's own text window knows better.
            "caption": message.text if allowed else "",
            "filename": attachment_filename(message, "", self.i18n.t("default_filename_generic")),
            "label": self.i18n.t(label),
            "save_refused": "" if allowed else self.i18n.t("telegram_bulk_protected"),
        }], on_item_opened=lambda item, index: seen.append(item),
                # WhatsApp's Describe button and Ctrl+Shift+I (panel_ai_media.py),
                # whose window opens over the viewer.
                describe_label=lambda item: self._ai_viewer_label(message),
                on_describe=lambda item, parent: self._on_telegram_ai_action(message=message, parent=parent)) as dialog:
            show_modal(dialog)
        if self._service is service:
            self._finish_viewing()
        self._viewing = self._viewing_file = None
        if self._selection_is("messages", *message_identity(message)):
            restore_focus(control)

    def _finish_viewing(self, *, at_once=False):
        """What is left to do about what the viewer showed, once it has closed
        or, *at_once*, while Telegram still takes requests."""
        finish, self._viewing = self._viewing, None
        if finish is not None:
            finish(at_once)

    def _open_message_content(self):
        message = self._selected_message()
        if message is not None:
            self._open_content_for(self._current_chat, message,
                                   valid=lambda: self._group_selection_is("current", message.key))

    def _open_content_for(self, chat, message, *, valid):
        service = self._service
        links, can_open_file = message_content_choices(chat, message, self._properties_for(message))
        choices = [Choice(("link", link), link) for link in links]
        if can_open_file:
            display_name = plain_name(message.media_name)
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
        if kind != "link":
            self._open_telegram_attachment(message, valid=valid)
        elif len(choices) > 1:  # Each of which is its address.
            self._open_telegram_link(value)
        else:
            self._open_message_link(message, value)

    def _confirm_opening(self, title, prompt):
        with native_window():
            return wx.MessageBox(prompt, self.i18n.t(title).replace("&", ""),
                                 wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING, self) == wx.YES

    def _open_message_link(self, message, url):
        """Open a link of the message, after asking if the message does not show where it leads."""
        self._open_shown_link(message.text, url)

    def _open_shown_link(self, shown, url):
        service = self._service
        if (shows_address(shown, url)
                or self._confirm_opening("open_link", self.i18n.t("telegram_link_confirm").format(url=url))
                and self._service is service):
            self._open_telegram_link(url)

    def _may_open_file(self, name):
        """Ask before opening a file that can run a program."""
        extension = runnable_type(name)
        return not extension or self._confirm_opening("telegram_open_attachment", self.i18n.t(
            "telegram_runnable_confirm").format(name=plain_name(name), type=extension.upper()))

    def _open_telegram_link(self, value):
        url = openable_url(value)
        if not url:
            self._set_status("telegram_action_failed")
            return
        if is_group_invite(url) and not urlsplit(url).path.strip("/+").isdigit():  # Else a phone number.
            self._preview_group_invite(url)
        elif is_telegram_link(url) and self._service is not None:
            self._open_own_link(url)
        else:
            self._open_in_browser(url)

    def _open_in_browser(self, url):
        try:
            os.startfile(url)
        except OSError:
            if not wx.LaunchDefaultBrowser(url):
                self._set_status("telegram_action_failed")

    def _open_telegram_attachment(self, message, *, valid):
        """Open the file once it is here or, when the user is no longer where it
        was asked for (*valid*), only say that it is: no window opens over them."""
        service = self._service
        if service is None or not attachment_can_open(message):
            return
        if not copy_allowed(service.chat(message.key), message, self._properties_for(message)):
            self._set_status("telegram_bulk_protected")
            return
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()), interrupt=True)
            return
        if not self._may_open_file(message.media_name) or self._service is not service:
            return

        def received(response):
            if not copy_allowed(service.chat(message.key), message, self._properties_for(message)):
                failed()
                return
            try:
                path = downloaded_attachment_path(response)
                # Not over what the user writes or records, either.
                if (not valid() or not self.main_window.IsActive() or self._voice_pending()
                        or isinstance(wx.Window.FindFocus(), wx.TextCtrl)):
                    name = plain_name(message.media_name) or self.i18n.t("document")
                    self._report_late("telegram_file_ready", name=name)
                # It may have come under another name.
                elif runnable_type(path.name) == runnable_type(message.media_name) or self._may_open_file(path.name):
                    open_in_default_app(str(path))
            except (OSError, ValueError):
                failed()

        def failed():
            self._report_late("telegram_attachment_open_failed")

        self._after_operation(self._fetch_file(message.file_id), received, fallback=failed)
