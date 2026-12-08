"""Native controls for private bot chats, and the sponsored action bar of bot chats and channels."""

from __future__ import annotations

from urllib.parse import urlsplit

import wx

from .bot_chat import bot_advertisements, bot_commands
from .panel_content import openable_url
from .panel_dialogs import Choice, choose, show_profile_text


_TELEGRAM_HOSTS = ("telegram.org", "telegram.me", "telegram.dog", "t.me", "telegra.ph", "telegraph.ph",
                   "graph.org", "fragment.com", "telesco.pe")


class TelegramBotChatMixin:
    def _build_bot_sponsor(self, layout):
        self._sponsor = None
        self._sponsor_seen = set()
        self._sponsor_panel = bar = wx.Panel(self.messages_pane)
        column = wx.BoxSizer(wx.VERTICAL)
        self._sponsor_title = wx.StaticText(bar)
        self._sponsor_title.SetForegroundColour(wx.SystemSettings.GetColour(wx.SYS_COLOUR_HOTLIGHT))
        self._sponsor_body = wx.StaticText(bar)
        self._sponsor_open = wx.Button(bar, label=self.i18n.t("open_link"))
        self._sponsor_open.Bind(wx.EVT_BUTTON, lambda event: self._run_action("messages", "sponsor_open"))
        self._sponsor_open.Bind(wx.EVT_SET_FOCUS, self._focus_sponsor)
        column.Add(self._sponsor_title, 0, wx.EXPAND | wx.BOTTOM, 3)
        column.Add(self._sponsor_body, 0, wx.EXPAND | wx.BOTTOM, 3)
        column.Add(self._sponsor_open, 0)
        row = wx.BoxSizer(wx.HORIZONTAL)
        row.Add(column, 1, wx.EXPAND)
        self._sponsor_photo = wx.StaticBitmap(bar)
        row.Add(self._sponsor_photo, 0, wx.ALIGN_CENTER_VERTICAL | wx.LEFT, 5)
        self._sponsor_photo.Hide()
        bar.SetSizer(row)
        bar.Bind(wx.EVT_SIZE, self._resize_sponsor)
        layout.Add(bar, 0, wx.EXPAND | wx.ALL, 5)
        bar.Hide()

    def _bot_chat_visible(self, service, key):
        chat = self._current_chat
        return bool(self._service is service and chat and chat.shows_ads and chat.key == key
                    and self.messages_pane.IsShownOnScreen())

    def _open_bot_chat(self, chat):
        service, key = self._service, chat.key

        def display(result):
            advertisements = bot_advertisements(result)
            if not advertisements:
                return
            advertisement = advertisements[0]
            self._sponsor = advertisement
            label = self.i18n.t("telegram_ad_recommended" if advertisement.recommended else "telegram_ad")
            title = f"{label}, {advertisement.title}"
            self._sponsor_title.SetLabelText(title)
            self._sponsor_open.SetName(f"{self.i18n.t('open_link')}, {title}, {advertisement.text}")
            self._sponsor_open.Enable(bool(openable_url(advertisement.url)))
            self._sponsor_panel.Show()
            self._wrap_sponsor()
            self.messages_pane.Layout()
            if advertisement.photo_id:
                self._load_sponsor_photo(service, key, advertisement)
            wx.CallAfter(self._mark_sponsor_seen)

        self._after_operation(service.sponsored_messages(key), display, failed=None,
                              valid=lambda: self._bot_chat_visible(service, key))

    def _resize_sponsor(self, event):
        event.Skip()
        if self._sponsor:
            self._wrap_sponsor()
            wx.CallAfter(self._mark_sponsor_seen)

    def _focus_sponsor(self, event):
        event.Skip()
        self._mark_sponsor_seen()

    def _wrap_sponsor(self):
        allotted = self.messages_pane.GetClientSize().width - 20
        if self._sponsor_photo.IsShown():
            allotted -= self._sponsor_photo.GetBestSize().width + 5
        self._sponsor_body.SetLabelText(self._sponsor.text)
        self._sponsor_body.Wrap(max(60, allotted))

    def _load_sponsor_photo(self, service, key, advertisement):
        def apply(result):
            path = (result.get("local") or {}).get("path")
            if not path:
                return
            photo = wx.Image(path, wx.BITMAP_TYPE_ANY)
            if not photo.IsOk():
                return
            factor = min(1, 48 / max(photo.GetWidth(), photo.GetHeight()))
            photo.Rescale(max(1, round(photo.GetWidth() * factor)), max(1, round(photo.GetHeight() * factor)),
                          wx.IMAGE_QUALITY_HIGH)
            self._sponsor_photo.SetBitmap(wx.Bitmap(photo))
            self._sponsor_photo.Show()
            self._wrap_sponsor()
            self.messages_pane.Layout()

        self._after_operation(service.download_file(advertisement.photo_id, wait=True), apply, failed=None,
                              valid=lambda: self._bot_chat_visible(service, key) and self._sponsor is advertisement)

    def _mark_sponsor_seen(self):
        if (self.IsBeingDeleted() or not self._sponsor_panel.IsShownOnScreen() or self._sponsor is None
                or not self._current_chat or self._service is None or not self.main_window.IsActive()):
            return
        body_rect = self._sponsor_body.GetScreenRect()
        if not self.messages_pane.GetScreenRect().Contains(body_rect):
            return
        key, message_id = self._current_chat.key, self._sponsor.message_id
        identity = key.chat_id, message_id
        if identity not in self._sponsor_seen:
            self._sponsor_seen.add(identity)
            self._service.view_messages(key, [message_id])

    def _clear_chat_sponsor(self):
        self._sponsor = None
        self._sponsor_panel.Hide()
        self._sponsor_photo.Hide()

    def _sponsor_details(self):
        ad = self._sponsor
        if ad:
            show_profile_text(self, self.i18n.t("telegram_ad_details"), [ad.title, ad.text, *ad.information])

    def _open_sponsor(self):
        ad = self._sponsor
        service = self._service
        if ad is None or service is None or not openable_url(ad.url):
            return
        key = self._current_chat.key
        host = urlsplit(openable_url(ad.url)).hostname.casefold()
        internal = any(host == domain or host.endswith(f".{domain}") for domain in _TELEGRAM_HOSTS)
        if not internal:
            message = self.i18n.t("telegram_ad_open_confirm").format(url=ad.url)
            if wx.MessageBox(message, self.i18n.t("open_link"), wx.YES_NO | wx.NO_DEFAULT, self) != wx.YES:
                return
        if self._sponsor is not ad or not self._bot_chat_visible(service, key):
            return
        service.message_action(key, ad.message_id, "clickChatSponsoredMessage", is_media_click=False, from_fullscreen=False)
        if internal:
            self._open_bot_telegram_link(ad.url)
        else:
            self._open_telegram_link(ad.url)

    def _open_bot_telegram_link(self, url):
        service, key = self._service, self._current_chat.key

        def open_link(link):
            kind = link.get("@type")
            if kind not in ("internalLinkTypePublicChat", "internalLinkTypeBotStart"):
                self._open_telegram_link(url)
                return
            username = link.get("chat_username") or link.get("bot_username")
            if not username:
                return

            def open_chat(raw):
                chat = service.remember_chat(raw)
                if chat is None:
                    self._open_telegram_link(url)
                    return
                if kind == "internalLinkTypeBotStart" and chat.is_bot:
                    title = self.i18n.t("telegram_bot_start")
                    prompt = self.i18n.t("telegram_bot_start_confirm").format(name=chat.title)
                    if wx.MessageBox(prompt, title, wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
                        if not self._bot_chat_visible(service, key) or self._voice_pending():
                            return
                        self._send_bot_start(service, chat, link.get("start_parameter") or "")
                self._open_chat_preview(chat)

            future = service.request({"@type": "searchPublicChat", "username": username})
            self._after_operation(future, open_chat, valid=lambda: self._bot_chat_visible(service, key))

        self._after_operation(service.request({"@type": "getInternalLinkType", "link": url}), open_link,
                              valid=lambda: self._bot_chat_visible(service, key),
                              fallback=lambda: self._open_telegram_link(url))

    def _report_sponsor(self):
        ad, service = self._sponsor, self._service
        if ad is None or not ad.can_report or service is None:
            return
        key = self._current_chat.key

        def valid():
            return self._sponsor is ad and self._bot_chat_visible(service, key)

        def report(identifier):
            future = service.message_action(key, ad.message_id, "reportChatSponsoredMessage", option_id=identifier)
            self._after_operation(future, result, valid=valid)

        def result(data):
            kind = data.get("@type")
            if kind in ("reportSponsoredResultOk", "reportSponsoredResultAdsHidden"):
                self._clear_chat_sponsor()
                self.messages_pane.Layout()
                self._set_status("telegram_ad_reported")
            elif kind == "reportSponsoredResultOptionRequired":
                title = data.get("title") or self.i18n.t("telegram_ad_report")
                picked = choose(self, title, title, [Choice(choice["id"], choice["text"]) for choice in data["options"]])
                if picked and valid():
                    report(picked[0])
            else:
                self._set_status("telegram_action_failed")

        report("")

    def _send_bot_start(self, service, chat, parameter):
        profile = service.chat_identity(chat.key)
        if not profile or not profile.user_id:
            return
        future = service.chat_action(chat.key, "sendBotStartMessage", bot_user_id=profile.user_id, parameter=parameter)
        self._after_operation(future, valid=lambda: self.IsShownOnScreen())

    def _start_private_bot(self):
        chat = self._current_chat
        service = self._service
        if service is not None and chat and chat.is_bot and not self._voice_pending():
            self._send_bot_start(service, chat, "")

    def _insert_bot_command(self):
        chat = self._current_chat
        service = self._service
        profile = service.chat_identity(chat.key) if service is not None and chat and chat.is_bot else None
        if not profile or not chat.can_send or self._voice_pending():
            return

        def display(result):
            options = bot_commands(result)
            if not options:
                self._set_status("no_results")
                return
            title = self.i18n.t("telegram_bot_commands")
            picked = choose(self, title, title, [Choice(command, label) for command, label in options])
            if picked and self._bot_chat_visible(service, chat.key):
                self.composer.SetFocus()
                self.composer.WriteText(picked[0])

        request = service.request({"@type": "getUserFullInfo", "user_id": profile.user_id})
        self._after_operation(request, display, valid=lambda: self._bot_chat_visible(service, chat.key))
