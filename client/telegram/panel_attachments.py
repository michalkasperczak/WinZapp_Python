"""Attaching files to a Telegram message: chosen from the attach menu or
pasted, gathered before sending in the same panel as in a WhatsApp chat
(ui/conversation_panel/attachments.py)."""

from __future__ import annotations

from functools import partial

import wx

from core.attachment_types import (DEFAULT_PASTED_AUDIO_AS, classify_attachment_media_type,
                                   pasted_attachment_media_type)
from core.utils import normalize_line_separators

from .long_text import send_in_order
from .media_files import DOCUMENT, file_size, max_megabytes, outgoing_file
from .panel_action_catalog import Action
from .panel_long_text import slow_mode_delay
from .panel_operations import accepts
from .pasted_pictures import discard, is_pasted, save_picture
from .reaction_notice import window_in_front

_PICTURES = "*.jpg;*.jpeg;*.png;*.gif;*.webp;*.mp4;*.avi;*.mov;*.mkv"
_MUSIC = "*.mp3;*.ogg;*.wav;*.m4a;*.aac;*.flac"
# The attach menu, WhatsApp's: what goes out, the files listed and the media type of each.
_MENU = {
    "attachment_photos_videos": (("messagePhoto", "messageVideo", "messageAnimation"), _PICTURES,
                                 classify_attachment_media_type),
    "attachment_document": ((DOCUMENT,), "", lambda path: "document"),
    "attachment_audio_file": (("messageAudio",), _MUSIC, lambda path: "audio"),
}


def attachable_kinds(chat) -> list[str]:
    """The entries of the attach menu that this chat takes."""
    return [label for label, (kinds, _, _) in _MENU.items()
            if chat is not None and any(accepts(chat, kind) for kind in kinds)]


def clipboard_files(pasted_audio_as=DEFAULT_PASTED_AUDIO_AS):
    """The files on the clipboard, each with its media type, and its picture.
    Neither while there is text: that is pasted as text."""
    clipboard = wx.TheClipboard
    if not clipboard.Open():
        return [], None
    try:
        if clipboard.IsSupported(wx.DataFormat(wx.DF_FILENAME)):
            data = wx.FileDataObject()
            if clipboard.GetData(data):
                return [(path, pasted_attachment_media_type(path, pasted_audio_as))
                        for path in data.GetFilenames()], None
        elif (clipboard.IsSupported(wx.DataFormat(wx.DF_BITMAP))
                and not clipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT))):
            data = wx.BitmapDataObject()
            if clipboard.GetData(data) and (bitmap := data.GetBitmap()).IsOk():
                return [], bitmap
    finally:
        clipboard.Close()
    return [], None


class TelegramAttachmentsMixin:
    _staged_files = ()

    def _init_attachments(self, parent, sizer):
        self._pasted_on_the_way = {}  # (chat id, message id) -> the pasted picture being sent.
        panel = self._attachment_panel = wx.Panel(parent)
        inside = wx.BoxSizer(wx.VERTICAL)
        self._staged_list = wx.Panel(panel)
        self._staged_list.SetSizer(wx.BoxSizer(wx.VERTICAL))
        inside.Add(self._staged_list, 0, wx.EXPAND | wx.LEFT | wx.TOP, 5)
        self._add_files_button = wx.Button(panel)
        self._add_files_button.Bind(wx.EVT_BUTTON, self._on_attach)
        inside.Add(self._add_files_button, 0, wx.LEFT | wx.TOP | wx.BOTTOM, 5)
        self._caption_label = wx.StaticText(panel)
        inside.Add(self._caption_label, 0, wx.LEFT | wx.TOP, 5)
        self._caption_field = wx.TextCtrl(panel, style=wx.TE_MULTILINE | wx.TE_DONTWRAP | wx.TE_PROCESS_ENTER)
        self._caption_field.Bind(wx.EVT_TEXT_PASTE, self._on_paste)
        self._caption_field.Bind(wx.EVT_TEXT_ENTER, self._send_staged_files)
        self._caption_field.Bind(wx.EVT_KEY_DOWN, self._on_caption_key)
        inside.Add(self._caption_field, 0, wx.EXPAND | wx.ALL, 5)
        self._send_files_button = wx.Button(panel)
        self._send_files_button.Bind(wx.EVT_BUTTON, self._send_staged_files)
        inside.Add(self._send_files_button, 0, wx.LEFT | wx.BOTTOM, 5)
        panel.SetSizer(inside)
        panel.Hide()
        sizer.Add(panel, 0, wx.EXPAND | wx.ALL, 5)
        self._refresh_attachment_labels()

    def _refresh_attachment_labels(self):
        i18n = self.i18n
        self._add_files_button.SetLabel(i18n.t("add_more_files"))
        self._caption_label.SetLabel(i18n.t("attachment_caption_hint"))
        self._caption_field.SetHint(i18n.t("attachment_caption_hint"))
        self._send_files_button.SetLabel(i18n.t("send_attachment"))
        self._list_staged_files()

    def _writing_field(self):
        """Where one writes: the caption while files wait to be sent, otherwise the message field."""
        return self._caption_field if self._staged_files else self.composer

    # -- Choosing --------------------------------------------------------------

    def _attaching_blocked(self):
        if not self._voice_pending():
            return False
        # As when switching chats: say why rather than open the file picker.
        self.main_window.output(self.i18n.t(self._voice_busy_status()))
        return True

    def _on_attach(self, event=None):
        service, chat = self._service, self._current_chat
        kinds = attachable_kinds(chat)
        if service is None or not kinds or self._attaching_blocked():
            return
        picked = self._popup_actions(self, [Action(kind, kind, "") for kind in kinds])
        if not picked:
            return
        _, wildcard, media_type = _MENU[picked[0]]
        title = self.i18n.t(picked[0]).replace("&", "")
        with wx.FileDialog(self, title, wildcard=f"{title} ({wildcard})|{wildcard}" if wildcard else "*.*",
                           style=wx.FD_OPEN | wx.FD_MULTIPLE | wx.FD_FILE_MUST_EXIST) as dialog:
            paths = dialog.GetPaths() if dialog.ShowModal() == wx.ID_OK else []
        current = self._current_chat
        if paths and service is self._service and current is not None and current.key == chat.key:
            self._stage_files([(path, media_type(path)) for path in paths])

    def _on_paste(self, event):
        if not self._paste_files():
            event.Skip()  # Text is pasted by the field itself.

    def _paste_files(self):
        """True when the clipboard held files or a picture, which are then not pasted as text."""
        general = self.main_window.settings.get("general", {})
        files, picture = clipboard_files(general.get("pasted_audio_as", DEFAULT_PASTED_AUDIO_AS))
        if not files and picture is None:
            return False
        if self._attaching_blocked():
            return True
        if picture is not None:
            path = save_picture(picture)
            if not path:
                self._set_status("telegram_action_failed")
                return True
            files = [(path, "image")]
        self._stage_files(files)
        return True

    def _stage_files(self, chosen):
        files = self._fitting_files([outgoing_file(path, media_type) for path, media_type in chosen])
        files = self._accepted_files(files)
        for path in {path for path, _ in chosen}.difference(file.path for file in files):
            discard(path)
        if not files:
            return
        if not self._staged_files:
            self._text_to_caption()
        self._staged_files = [*self._staged_files, *files]
        self._show_staged_files(self._caption_field)

    def _fitting_files(self, files):
        """Those of *files* that Telegram takes, after saying which it does not."""
        sizes = [(file, file_size(file.path)) for file in files]
        if missing := [file.name for file, size in sizes if size is None]:  # Folders too.
            self.main_window.output(self.i18n.t("telegram_cannot_be_sent").format(names=", ".join(missing)))
        limit = max_megabytes(self._service)
        fitting = [file for file, size in sizes if size is not None and size <= limit * 1024 * 1024]
        if len(fitting) + len(missing) < len(files):
            wx.MessageBox(self.i18n.t("media_too_large").format(max_mb=limit), self.i18n.t("app_name"),
                          wx.OK | wx.ICON_ERROR, self)
        return fitting

    def _accepted_files(self, files):
        """Those of *files* this chat takes, after naming the others."""
        chat = self._current_chat
        refused = [file for file in files if not accepts(chat, file.kind)]
        if refused:
            self.main_window.output(self.i18n.t("telegram_files_not_allowed").format(
                names=", ".join(file.name for file in refused)))
        return [file for file in files if file not in refused]

    def _text_to_caption(self):
        """The text already typed becomes the caption, as in WhatsApp. One
        with a mention stays in the field: a caption would lose the mention.
        So does one being sent: it would go twice."""
        options = self.main_window.settings.get("user_interface", {})
        text = normalize_line_separators(self.composer.GetValue()).strip()
        if (text and not self._sending and options.get("preserve_typed_text_as_attachment_caption", True)
                and self._current_chat.key not in self._mention_drafts):
            self._stop_sending_activity()
            self._caption_field.ChangeValue(text)
            self._caption_field.SetInsertionPointEnd()
            self.composer.ChangeValue("")

    # -- The panel -------------------------------------------------------------

    def _show_staged_files(self, focus=None):
        """The attachment panel in place of the message field, or the field again."""
        self._list_staged_files()
        self._dismiss_telegram_mentions()
        self._dismiss_inline_bot()
        field, staging = (self.composer_label, self.composer), (self._attachment_panel,)
        shown, hidden = (staging, field) if self._staged_files else (field, staging)
        for control in shown:
            control.Show()
        if focus is not None:
            focus.SetFocus()  # Before the focused control is hidden, so that the focus goes nowhere else.
        for control in hidden:
            control.Hide()
        self._refresh_action_buttons()
        self._attachment_panel.Layout()
        self.messages_pane.Layout()

    def _list_staged_files(self):
        panel = self._staged_list
        panel.DestroyChildren()
        for file in self._staged_files:
            # A name such as "R&D.txt" must not turn into a mnemonic.
            button = wx.Button(panel, label=f"{self.i18n.t('remove_attachment')} {file.name}".replace("&", "&&"))
            # The removal destroys this button, so it must not happen inside its own click.
            button.Bind(wx.EVT_BUTTON, lambda event: wx.CallAfter(self._remove_staged_file, event.GetEventObject()))
            panel.GetSizer().Add(button, 0, wx.BOTTOM, 3)
        panel.Layout()

    def _remove_staged_file(self, button):
        buttons = list(self._staged_list.GetChildren())
        if button not in buttons:
            return
        if len(buttons) == 1:
            self._cancel_attachments()
            return
        index = buttons.index(button)
        discard(self._staged_files[index].path)
        self._staged_files = [file for i, file in enumerate(self._staged_files) if i != index]
        buttons[index + 1 if index + 1 < len(buttons) else index - 1].SetFocus()
        button.Destroy()
        self._attachment_panel.Layout()
        self.messages_pane.Layout()

    def _cancel_attachments(self):
        """Send no files; the caption goes back to the message field."""
        self._drop_staged_files(focus=True)

    def _drop_staged_files(self, *, focus=False):
        if self._staged_files:
            caption = self._caption()
            for file in self._staged_files:
                discard(file.path)
            self._close_staging(focus=focus)
            self._return_text(caption)

    def _leave_staged_files(self):
        """Before another chat: the caption becomes the draft of this one, so
        say that it is left without its files."""
        names = ", ".join(file.name for file in self._staged_files)
        self._drop_staged_files()
        if names:
            self.main_window.output(self.i18n.t("telegram_files_not_sent").format(names=names))

    def _refuse_while_files_wait(self):
        if self._staged_files:
            self.main_window.output(self.i18n.t("telegram_files_waiting"), interrupt=True)
        return bool(self._staged_files)

    def _caption(self):
        return normalize_line_separators(self._caption_field.GetValue()).strip()

    def _close_staging(self, *, focus=False):
        self._staged_files = []
        self._caption_field.ChangeValue("")
        field = self.composer if self.composer.IsEnabled() else self.messages_list
        self._show_staged_files(field if focus else None)

    def _return_text(self, text):
        """Put a text that was not sent back where one writes, after what is there."""
        if text:
            field = self._writing_field()
            before = field.GetValue()
            if field is self.composer and self._current_chat is not None:
                text = self._after_draft(self._current_chat.key, before, text)
            else:
                text = "\n".join(filter(None, (before, text)))
            field.ChangeValue(text)
            field.SetInsertionPointEnd()
            self._refresh_action_buttons()

    def _after_draft(self, key, draft, text):
        """*text* after the *draft* of the chat, which keeps its mentions."""
        joined = "\n".join(filter(None, (draft, text)))
        mentioning, spans = self._mention_drafts.get(key, ("", ()))
        if spans and mentioning == draft:
            self._mention_drafts[key] = (joined, spans)
        return joined

    def _on_caption_key(self, event):
        # As in WhatsApp: Enter sends, Shift+Enter and Ctrl+Enter start a line.
        if (event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER)
                and (event.ShiftDown() or event.ControlDown())):
            self._caption_field.WriteText("\n")
            return
        event.Skip()

    # -- Sending ---------------------------------------------------------------

    def _send_staged_files(self, event=None):
        """The files one after another, in their order; the caption and the
        reply go with the first one."""
        service, chat, files = self._service, self._current_chat, list(self._staged_files)
        if service is None or chat is None or not files or len(self._accepted_files(files)) < len(files):
            return
        if len(files) > 1 and slow_mode_delay(service, chat.key):
            wx.MessageBox(self.i18n.t("telegram_slow_mode_files"), self.i18n.t("send_message"),
                          wx.OK | wx.ICON_WARNING, self)
            return
        caption = self._caption()
        parts = self._caption_parts(service, chat.key, caption)
        if parts is None:
            return  # The caption stays in the field, to be shortened.
        reply_to = self._reply_to
        if parts:
            self.main_window.output(self.i18n.t("telegram_caption_sent_separately"))
        steps = [*(partial(service.send_text, chat.key, part.text, entities=part.entities,
                           reply_to=reply_to if index == 0 else None) for index, part in enumerate(parts)),
                 *(partial(self._send_file, service, chat.key, file, caption if index == 0 and not parts else "",
                           reply_to=reply_to if index == 0 else None) for index, file in enumerate(files))]
        self._close_staging(focus=True)
        self._set_status("status_pending", announce=False)
        send_in_order(steps, lambda count, error: wx.CallAfter(
            self._files_accepted, service, chat.key, files, caption, parts, reply_to, count, error))

    def _send_file(self, service, key, file, caption, reply_to):
        future = service.send_file(key, file, caption, reply_to=reply_to)
        if is_pasted(file.path):
            # In the service's thread, so before it hears of the message again.
            future.add_done_callback(partial(self._pasted_picture_accepted, key.chat_id, file.path))
        return future

    def _pasted_picture_accepted(self, chat_id, path, future):
        if not future.cancelled() and future.exception() is None:
            self._pasted_on_the_way[chat_id, future.result().get("id")] = path

    def _pasted_picture_sent(self, data):
        path = self._pasted_on_the_way.pop((data.get("chat_id"), data.get("old_message_id")), None)
        if path is not None:
            discard(path)

    def _files_accepted(self, service, key, files, caption, parts, reply_to, count, error):
        if self.IsBeingDeleted():
            return
        sent_files = count - len(parts)
        if sent_files > 0:
            self._clear_sent_reply(key, reply_to)
        if error is None:
            return
        names = ", ".join(file.name for file in files[max(0, sent_files):])
        here = self._current_chat is not None and self._current_chat.key == key
        if here:
            self._set_status("telegram_action_failed", announce=False)
        if here and self.IsShownOnScreen() and window_in_front(self.main_window):
            self.main_window.output(self.i18n.t("telegram_files_not_sent").format(names=names))
        else:
            self._message_notices.not_sent(key, names)
        if sent_files > 0 or not caption or self._service is not service:
            return
        rest = caption[parts[count].start:] if count < len(parts) else "" if parts else caption
        if here:
            self._return_text(rest)
        elif rest:
            draft, reply = self._drafts.get(key, ("", reply_to))
            self._drafts[key] = (self._after_draft(key, draft, rest), reply)
