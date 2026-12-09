"""Keyboard suggestions for Telegram group mentions."""

from dataclasses import dataclass
import re

import wx

from .requests import topic_fields


@dataclass(frozen=True)
class Mention:
    start: int
    end: int
    user_id: int


def mention_query(text):
    return re.search(r"(?<![\w@./])@([\w]{0,64})\Z", text)


def utf16_length(text):
    return len(text.encode("utf-16-le")) // 2


def move_mentions(before, after, mentions):
    if before == after or not mentions:
        return mentions
    start, old_end, new_end = 0, len(before), len(after)
    while start < min(old_end, new_end) and before[start] == after[start]:
        start += 1
    while old_end > start and new_end > start and before[old_end - 1] == after[new_end - 1]:
        old_end -= 1
        new_end -= 1
    shift = new_end - old_end
    return tuple(span if span.end <= start else Mention(span.start + shift, span.end + shift, span.user_id)
                 for span in mentions if span.end <= start or span.start >= old_end)


def native_position(text, index):
    """Where *index* of the field's value is in the field. Positions count
    UTF-16 units and, in a Windows multiline field, a line break as two."""
    prefix = text[:index]
    newline = 2 if wx.Platform == "__WXMSW__" else 1
    return utf16_length(prefix) + prefix.count("\n") * (newline - 1)


def mention_entities(text, mentions):
    return [{"@type": "textEntity", "offset": utf16_length(text[:span.start]),
             "length": utf16_length(text[span.start:span.end]),
             "type": {"@type": "textEntityTypeMentionName", "user_id": span.user_id}}
            for span in mentions]


class TelegramMentionsMixin:
    def _init_telegram_mentions(self, parent, sizer):
        self._mention_drafts = {}
        self._mention_timer = None
        self._mention_marker = None
        self._mention_choices = ()
        label = self.i18n.t("mention_suggestions_label")
        self._telegram_mentions = wx.ListBox(parent, name=label)
        self._telegram_mentions.SetMinSize((-1, 84))
        self._telegram_mentions.Bind(wx.EVT_KEY_DOWN, self._telegram_mention_key)
        self._telegram_mentions.Bind(wx.EVT_LISTBOX_DCLICK, self._pick_telegram_mention)
        sizer.Add(self._telegram_mentions, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 5)
        self._telegram_mentions.Hide()
        # One "Remove mention" button per mention in the draft, as in WhatsApp.
        self._mention_buttons = wx.Panel(parent)
        self._mention_buttons.SetSizer(wx.BoxSizer(wx.VERTICAL))
        self._mention_buttons_shown = ()
        sizer.Add(self._mention_buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 5)
        self._mention_buttons.Hide()

    def _dismiss_telegram_mentions(self, *, focus=False):
        if self._mention_timer is not None:
            self._mention_timer.Stop()
            self._mention_timer = None
        self._mention_marker = None
        self._mention_choices = ()
        if self._telegram_mentions.IsShown():
            if focus:
                self.composer.SetFocus()
            self._telegram_mentions.Hide()
            self._telegram_mentions.Clear()
            self.messages_pane.Layout()

    def _mention_context(self):
        chat = self._current_chat
        if not (chat and chat.is_group and self._service and self.composer.IsEnabled()
                and self.composer.HasFocus() and self.IsShownOnScreen()):
            return None
        end = self.composer.GetInsertionPoint()
        prefix = self.composer.GetRange(0, end)
        match = mention_query(prefix)
        return (chat.key, end, len(prefix), match[0], match[1]) if match else None

    def _update_telegram_mentions(self):
        chat = self._current_chat
        if chat is None:
            return
        text = self.composer.GetValue()
        previous, spans = self._mention_drafts.get(chat.key, ("", ()))
        self._set_mention_draft(chat.key, text, move_mentions(previous, text, spans))
        context = self._mention_context()
        if self._mention_marker and context == self._mention_marker[0]:
            return
        visible = self._telegram_mentions.IsShown()
        self._dismiss_telegram_mentions()
        if context:
            marker = (context, visible)
            self._mention_marker = marker
            self._mention_timer = wx.CallLater(200, self._search_telegram_mentions, marker)

    def _search_telegram_mentions(self, marker):
        self._mention_timer = None
        if self._mention_marker is not marker or self._mention_context() != marker[0]:
            return
        context, already_visible = marker
        key, _, _, _, query = context
        service = self._service
        filter_ = {"@type": "chatMembersFilterMention", **topic_fields(key)}
        request = service.chat_action(key, "searchChatMembers", query=query, limit=20, filter=filter_)

        def display(result):
            choices = []
            for entry in result.get("members") or ():
                sender = entry.get("member_id") or {}
                if sender.get("@type") != "messageSenderUser":
                    continue
                profile = service.user_identity(sender.get("user_id"))
                if profile and profile.display_name and profile.user_id != service.own_user_id:
                    choices.append(profile)
            if not choices:
                return
            self._mention_choices = choices
            self._telegram_mentions.Set([", ".join(filter(None, (p.title, p.mention))) for p in choices])
            self._telegram_mentions.Show()
            self.messages_pane.Layout()
            if not already_visible:
                self.main_window.output(self.i18n.t("mention_suggestions_available"), interrupt=False)

        self._after_operation(request, display, failed=None, valid=lambda: (
            self._mention_marker is marker and self._mention_context() == context))

    def _telegram_mention_key(self, event):
        code = event.GetKeyCode()
        if code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            self._pick_telegram_mention()
        elif code == wx.WXK_ESCAPE:
            self._dismiss_telegram_mentions(focus=True)
        else:
            event.Skip()

    def _pick_telegram_mention(self, event=None):
        index = self._telegram_mentions.GetSelection()
        if not 0 <= index < len(self._mention_choices) or self._mention_marker is None:
            return
        profile = self._mention_choices[index]
        (key, end, prefix_length, token, _), _ = self._mention_marker
        if self._current_chat is None or self._current_chat.key != key or self.composer.GetRange(0, end)[-len(token):] != token:
            self._dismiss_telegram_mentions(focus=True)
            return
        display = profile.mention or "@" + " ".join(profile.title.split())
        start = prefix_length - len(token)
        self._dismiss_telegram_mentions(focus=True)
        self.composer.Replace(end - utf16_length(token), end, display + " ")
        text, spans = self._mention_drafts.get(key, (self.composer.GetValue(), ()))
        spans = (*spans, Mention(start, start + len(display), profile.user_id))
        self._set_mention_draft(key, text, tuple(sorted(spans, key=lambda span: span.start)))
        self.composer.SetInsertionPoint(end - utf16_length(token) + utf16_length(display) + 1)
        # The field only shows the name, so say that it is a mention.
        self.main_window.output(self.i18n.t("telegram_mention_added").format(name=profile.title), interrupt=False)

    def _set_mention_draft(self, key, text, spans):
        if spans:
            self._mention_drafts[key] = (text, spans)
        else:
            self._mention_drafts.pop(key, None)
        self._refresh_mention_buttons()

    def _refresh_mention_buttons(self):
        chat = self._current_chat
        text, spans = self._mention_drafts.get(chat.key, ("", ())) if chat else ("", ())
        names = tuple(text[span.start:span.end].removeprefix("@") for span in spans)
        if names == self._mention_buttons_shown:
            return
        self._mention_buttons_shown = names
        panel = self._mention_buttons
        panel.DestroyChildren()
        for index, name in enumerate(names):
            button = wx.Button(panel, label=self.i18n.t("remove_mention").format(name=name))
            button.Bind(wx.EVT_BUTTON, lambda event, index=index: self._remove_telegram_mention(index))
            panel.GetSizer().Add(button, 0, wx.BOTTOM, 3)
        panel.Show(bool(names))
        panel.Layout()
        self.messages_pane.Layout()

    def _remove_telegram_mention(self, index):
        """Take the mention and the space after it out of the draft."""
        chat = self._current_chat
        text, spans = self._mention_drafts.get(chat.key, ("", ())) if chat else ("", ())
        if not 0 <= index < len(spans) or self.composer.GetValue() != text:
            return
        span = spans[index]
        end = span.end + 1 if text[span.end:span.end + 1] == " " else span.end
        self.composer.SetFocus()
        # The field's change event drops the span and the button.
        self.composer.Remove(native_position(text, span.start), native_position(text, end))
