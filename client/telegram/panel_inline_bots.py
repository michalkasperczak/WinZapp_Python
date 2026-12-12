"""Results of a Telegram inline bot, offered under the message field.

Typing "@bot query" at the start of a message, or choosing a bot button
that does it, asks the bot for results. They appear in a list below the
field; Down arrow reaches it, Enter sends the chosen result and Escape
closes it.
"""

from __future__ import annotations

import re

import wx

from ui.accessible import AccessibleName

# One line only, so that Down Arrow keeps moving through a longer message.
_INLINE_QUERY = re.compile(r"@([A-Za-z][A-Za-z0-9_]{2,31}) (.*)")
# Words for results that have no title of their own.
_KIND_WORDS = {"inlineQueryResultPhoto": "photo", "inlineQueryResultVideo": "video",
               "inlineQueryResultAnimation": "telegram_animation", "inlineQueryResultSticker": "sticker",
               "inlineQueryResultDocument": "document", "inlineQueryResultAudio": "message_type_audio",
               "inlineQueryResultVoiceNote": "message_type_voice_message",
               "inlineQueryResultLocation": "telegram_location", "inlineQueryResultVenue": "telegram_location",
               "inlineQueryResultContact": "telegram_shared_contact"}


def inline_query(text):
    """The bot's username and the query when *text* is "@bot query"."""
    match = _INLINE_QUERY.fullmatch(text)
    return (match[1], match[2]) if match else None


def _join(*parts):
    # Bots often put "Artist: …" and "Album: …" on separate lines.
    return ", ".join(line.strip() for part in parts if isinstance(part, str)
                     for line in part.splitlines() if line.strip())


def inline_result_label(result):
    kind = result.get("@type")
    if kind == "inlineQueryResultAudio":
        audio = result.get("audio") or {}
        return _join(audio.get("title"), audio.get("performer")) or _join(audio.get("file_name"))
    if kind == "inlineQueryResultDocument":
        return (_join(result.get("title"), result.get("description"))
                or _join((result.get("document") or {}).get("file_name")))
    if kind == "inlineQueryResultContact":
        contact = result.get("contact") or {}
        name = " ".join(filter(None, (contact.get("first_name"), contact.get("last_name"))))
        return _join(name, contact.get("phone_number"))
    if kind == "inlineQueryResultVenue":
        venue = result.get("venue") or {}
        return _join(venue.get("title"), venue.get("address"))
    if kind == "inlineQueryResultGame":
        game = result.get("game") or {}
        return _join(game.get("title"), game.get("description"))
    if kind == "inlineQueryResultSticker":
        return _join((result.get("sticker") or {}).get("emoji"))
    return _join(result.get("title"), result.get("description"))


class TelegramInlineBotsMixin:
    def _init_inline_bots(self, parent, sizer):
        self._inline_bot_ids = {}
        self._inline_bot_timer = None
        self._inline_bot_marker = None
        self._inline_bot_choices = None
        self._inline_bot_lookups = set()
        self._inline_bot_preset = None
        label = self.i18n.t("telegram_inline_results_label")
        self._inline_bot_list = wx.ListBox(parent, name=label)
        self._inline_bot_list.SetMinSize((-1, 84))
        self._inline_bot_accessible = AccessibleName(label)
        self._inline_bot_list.SetAccessible(self._inline_bot_accessible)
        self._inline_bot_list.Bind(wx.EVT_LISTBOX_DCLICK, self._pick_inline_result)
        self._inline_bot_list.Bind(wx.EVT_SET_FOCUS, self._focus_inline_results)
        sizer.Add(self._inline_bot_list, 0, wx.EXPAND | wx.LEFT | wx.RIGHT, 5)
        self._inline_bot_list.Hide()

    def _dismiss_inline_bot(self, *, focus=False):
        if self._inline_bot_timer is not None:
            self._inline_bot_timer.Stop()
            self._inline_bot_timer = None
        self._inline_bot_marker = None
        self._inline_bot_choices = None
        if self._inline_bot_list.IsShown():
            if focus:
                self.composer.SetFocus()
            self._inline_bot_list.Hide()
            self._inline_bot_list.Clear()
            self.messages_pane.Layout()

    def _inline_bot_context(self):
        chat = self._current_chat
        if not (chat and self._service and self.composer.IsEnabled() and self.IsShownOnScreen()):
            return None
        text = self.composer.GetValue()
        query = inline_query(text)
        return (chat.key, text, *query) if query else None

    def _focus_inline_results(self, event):
        # Reached with Tab, the list would have nothing for Enter to send.
        event.Skip()
        if self._inline_bot_list.GetSelection() == wx.NOT_FOUND and self._inline_bot_list.GetCount():
            self._inline_bot_list.SetSelection(0)

    def _composing_inline_query(self):
        """Whether the field holds a search for a bot known to answer."""
        query = inline_query(self.composer.GetValue())
        return bool(query and self._inline_bot_ids.get(query[0].lower()))

    def _update_inline_bot(self):
        context = self._inline_bot_context()
        if self._inline_bot_marker and context == self._inline_bot_marker[0]:
            return
        visible = self._inline_bot_list.IsShown()
        self._dismiss_inline_bot()
        if context:
            marker = (context, visible)
            self._inline_bot_marker = marker
            self._inline_bot_timer = wx.CallLater(400, self._search_inline_bot, marker)

    def _start_inline_query(self, message, query):
        """Put "@bot query" in the message field, as a bot button asks."""
        if self._refuse_while_files_wait():
            return  # A caption searches nothing.
        service = self._service
        profile = service.user_identity(message.via_bot_id or message.sender_id) if service else None
        if profile is None or not profile.username or profile.user_id is None:
            self.main_window.output(self.i18n.t("telegram_bot_button_unsupported"))
            return
        self._inline_bot_ids[profile.username.lower()] = profile.user_id
        text = f"{profile.mention} {query}"
        if self._paste_open_chat_text(message.key, text, overwrite=True):
            # Bots often answer nothing to the button's own text; that is no news.
            self._inline_bot_preset = text
            self.main_window.output(self.i18n.t("telegram_inline_query_ready").format(bot=profile.mention),
                                    interrupt=False)

    def _search_inline_bot(self, marker):
        self._inline_bot_timer = None
        if self._inline_bot_marker is not marker or self._inline_bot_context() != marker[0]:
            return
        name = marker[0][2].lower()
        if name in self._inline_bot_ids:
            if self._inline_bot_ids[name]:
                self._ask_inline_bot(marker, self._inline_bot_ids[name])
            return
        if name in self._inline_bot_lookups:
            return
        service = self._service
        self._inline_bot_lookups.add(name)

        def remember(user_id):
            # A person, a group or an unknown name is remembered as no bot,
            # so that pauses in typing do not look the name up again.
            self._inline_bot_lookups.discard(name)
            self._inline_bot_ids[name] = user_id
            current = self._inline_bot_marker
            if (user_id and current and current[0][2].lower() == name
                    and self._inline_bot_context() == current[0]):
                self._ask_inline_bot(current, user_id)

        def failed(request):
            self._inline_bot_lookups.discard(name)
            if getattr(request.exception(), "code", None) == 400:
                self._inline_bot_ids[name] = None

        def found(chat):
            kind = chat.get("type") or {}
            user_id = kind.get("user_id")
            if kind.get("@type") != "chatTypePrivate" or not isinstance(user_id, int):
                remember(None)
                return
            user = service.request({"@type": "getUser", "user_id": user_id})
            self._after_operation(user, lambda raw: checked(user_id, raw), failed=None,
                                  fallback=lambda: failed(user))

        def checked(user_id, user):
            kind = user.get("type") or {}
            remember(user_id if kind.get("@type") == "userTypeBot" and kind.get("is_inline") else None)

        search = service.request({"@type": "searchPublicChat", "username": marker[0][2]})
        self._after_operation(search, found, failed=None, fallback=lambda: failed(search))

    def _ask_inline_bot(self, marker, bot_id):
        context, already_visible = marker
        key, _, _, query = context
        request = self._service.chat_action(key, "getInlineQueryResults", bot_user_id=bot_id, query=query,
                                            offset="")

        def display(result):
            labels, ids = [], []
            for entry in result.get("results") or ():
                result_id = entry.get("id")
                word = self.i18n.t(_KIND_WORDS[kind]) if (kind := entry.get("@type")) in _KIND_WORDS else ""
                label = inline_result_label(entry) or (f"{word[:1].upper()}{word[1:]} {len(ids) + 1}" if word else "")
                if label and isinstance(result_id, str) and result_id:
                    labels.append(label)
                    ids.append(result_id)
            if not ids:
                if query.strip() and context[1] != self._inline_bot_preset:
                    self.main_window.output(self.i18n.t("telegram_inline_no_results"), interrupt=False)
                return
            self._inline_bot_choices = (result.get("inline_query_id"), tuple(ids))
            self._inline_bot_list.Set(labels)
            self._inline_bot_list.Show()
            self.messages_pane.Layout()
            # While typing, the count is said once; a bot button starts afresh.
            if not already_visible or context[1] == self._inline_bot_preset:
                self.main_window.output(self.i18n.t("telegram_inline_results_available").format(count=len(ids)),
                                        interrupt=False)

        def failed():
            # A bot often never answers a button's own text either; that is no news.
            if context[1] != self._inline_bot_preset:
                self.main_window.output(self.i18n.t("telegram_inline_bot_failed"), interrupt=False)

        self._after_operation(request, display, failed=None, fallback=failed, valid=lambda: (
            self._inline_bot_marker is marker and self._inline_bot_context() == context))

    def _show_inline_results(self):
        """Move from the message field to the bot's results."""
        if not (self._inline_bot_list.IsShown() and self._inline_bot_marker
                and self._inline_bot_context() == self._inline_bot_marker[0]):
            return False
        self._inline_bot_list.SetSelection(0)
        self._inline_bot_list.SetFocus()
        return True

    def _pick_inline_result(self, event=None):
        index = self._inline_bot_list.GetSelection()
        marker, choices = self._inline_bot_marker, self._inline_bot_choices
        if marker is None or choices is None or not 0 <= index < len(choices[1]):
            return
        (key, text, _, _), _ = marker
        query_id, ids = choices
        chat = self._current_chat
        if self._service is None or chat is None or chat.key != key or self.composer.GetValue() != text:
            self._dismiss_inline_bot(focus=True)
            return
        if self._sending:
            return  # The previous message is still on its way; the results stay for later.
        self._dismiss_inline_bot(focus=True)
        self._sending = True
        self._stop_sending_activity()
        self._refresh_send_button()
        self._set_status("status_pending", announce=False)
        future = self._service.send_inline_result(key, query_id, ids[index], reply_to=self._reply_to)
        # Sent like a typed message: the field and the reply are cleared.
        future.add_done_callback(lambda f: wx.CallAfter(self._finish_send, key, f, text))
