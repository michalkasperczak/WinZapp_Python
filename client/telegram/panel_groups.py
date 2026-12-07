"""Create and manage ordinary Telegram groups via TDLib."""

from __future__ import annotations

import re

import wx

from .panel_dialogs import Choice, choose


def is_group_invite(link):
    return bool(re.fullmatch(r"https://(?:t\.me|telegram\.me)/(?:\+|joinchat/)[A-Za-z0-9_-]+/?", link,
                             flags=re.IGNORECASE))


def contact_choices(service, response):
    contacts = service.contact_identities(response.get("user_ids") or ())
    return sorted((Choice(profile.user_id, ", ".join(filter(None, (profile.title, profile.mention))))
                   for profile in contacts), key=lambda choice: choice.label.casefold())


class TelegramGroupsMixin:
    def _text_answer(self, caption, prompt, default=""):
        with wx.TextEntryDialog(self, self.i18n.t(prompt).replace("&", ""),
                                self.i18n.t(caption).replace("&", ""), default) as dialog:
            return dialog.GetValue() if dialog.ShowModal() == wx.ID_OK else None

    def _pick_group_contacts(self, caption, after_pick, *, multiple, valid):
        service = self._service
        future = service.request({"@type": "getContacts"})

        def select(response):
            choices = contact_choices(service, response)
            if not choices:
                self._set_status("no_contacts")
                return
            values = choose(self, self.i18n.t(caption).replace("&", ""),
                            self.i18n.t("group_contacts_label").replace("&", ""), choices, multiple=multiple)
            if values and service is self._service and valid():
                after_pick(values)

        self._after_operation(future, select, valid=valid)

    def _can_open_group_dialog(self):
        return bool(self._service and self.IsShownOnScreen() and not self.auth_pane.IsShown())

    def _on_new_telegram_chat(self):
        service = self._service

        def valid():
            return self._service is service and self._can_open_group_dialog() and not self._voice_pending()

        if not valid():
            return

        def select(response):
            choices = [choice for choice in contact_choices(service, response) if choice.value != service.own_user_id]
            choices.append(Choice(None, self.i18n.t("telegram_search_public")))
            title = self.i18n.t("new_conversation").replace("&", "")
            picked = choose(self, title, title, choices)
            if not picked or not valid():
                return
            user_id = picked[0]
            if user_id is None:
                query = self._text_answer("telegram_search_public", "telegram_public_search_query")
                self._search_telegram_directory(query, groups_only=False)
                return

            def open_chat(result):
                chat = service.remember_chat(result)
                if chat is None:
                    self._set_status("telegram_action_failed")
                else:
                    self._open_chat_preview(chat)

            future = service.request({"@type": "createPrivateChat", "user_id": user_id, "force": False})
            self._after_operation(future, open_chat, valid=valid)

        self._after_operation(service.request({"@type": "getContacts"}), select, valid=valid)

    def _on_create_group(self):
        title = self._text_answer("create_group", "group_name_label")
        if not title or not title.strip() or not self._can_open_group_dialog():
            return

        def create(user_ids):
            future = self._service.request({"@type": "createNewBasicGroupChat", "title": title.strip(),
                                           "user_ids": user_ids, "message_auto_delete_time": 0})

            def created(result):
                if not result.get("chat_id"):
                    self._set_status("telegram_action_failed")
                elif (result.get("failed_to_add_members") or {}).get("failed_to_add_members"):
                    self._set_status("telegram_group_created_some_failed")
                else:
                    self._set_status("telegram_group_created")
                self._schedule_chat_refresh()

            self._after_operation(future, created)

        self._pick_group_contacts("new_group", create, multiple=True, valid=self._can_open_group_dialog)

    def _on_add_group_member(self, view="chats"):
        chat = self._chat_in_view(view) if view == "shared_chats" else self._selected_chat()
        if chat is None or not chat.can_invite:
            return
        service = self._service

        def still_available():
            current = service.chat(chat.key)
            return bool(current and current.can_invite and self._selection_is(view, chat.key))

        def add_contact(user_ids):
            future = service.chat_action(chat.key, "addChatMember", user_id=user_ids[0], forward_limit=0)
            self._after_operation(future, lambda result: self._set_status(
                "telegram_member_add_failed" if result.get("failed_to_add_members") else "telegram_member_added"))

        self._pick_group_contacts("group_data_add_member_btn", add_contact, multiple=False, valid=still_available)

    def _on_group_membership(self, view):
        chat = self._chat_in_view(view) if view == "shared_chats" else (
            self._selected_chat() if view == "chats" else self._current_chat)
        if chat is None or not chat.is_group or self._voice_pending() or chat.key in self._chat_update_pending:
            return
        if chat.member_chat:
            self._on_leave_group(chat)
        elif chat.can_join:
            prompt = self.i18n.t("telegram_join_group_confirm").format(name=chat.title)
            if wx.MessageBox(prompt, self.i18n.t("group_join_action"), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
                self._join_known_group(chat)

    def _join_known_group(self, chat):
        service = self._service
        current = service.chat(chat.key) if service else None
        if current is None or not current.can_join or self._voice_pending() or chat.key in self._chat_update_pending:
            return
        request = service.chat_action(chat.key, "joinChat")

        def joined(result):
            match result.get("@type"):
                case "chatJoinResultSuccess":
                    latest = service.chat(chat.key)
                    if latest is not None and self._can_open_group_dialog() and not self._voice_pending():
                        self._open_chat_preview(latest)
                    self._set_status("telegram_group_joined")
                case "chatJoinResultRequestSent":
                    self._set_status("telegram_group_join_pending")
                case _:
                    self._set_status("telegram_action_failed")

        self._chat_update(chat.key, request, joined)

    def _on_leave_group(self, chat):
        message = self.i18n.t("telegram_leave_group_confirm").format(name=chat.title)
        if wx.MessageBox(message, self.i18n.t("leave_group"), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
            service = self._service
            current = service.chat(chat.key) if service else None
            if current is None or not current.member_chat:
                return

            def left(_):
                if self._current_chat is not None and self._current_chat.key == chat.key:
                    self._on_back()
                self._set_status("telegram_group_left")

            self._chat_update(chat.key, service.chat_action(chat.key, "leaveChat"), left)

    def _on_join_group(self):
        value = self._text_answer("group_join_title", "telegram_group_invite_prompt")
        if value is None or not self._can_open_group_dialog():
            return
        self._preview_group_invite(value.strip())

    def _preview_group_invite(self, link):
        if not is_group_invite(link):
            self._set_status("telegram_group_invite_invalid")
            return
        service = self._service
        if service is None:
            return
        future = service.request({"@type": "checkChatInviteLink", "invite_link": link})

        def preview(info):
            kind = (info.get("type") or {}).get("@type")
            if kind not in ("inviteLinkChatTypeBasicGroup", "inviteLinkChatTypeSupergroup") or info.get("subscription_info"):
                self._set_status("telegram_group_invite_unsupported")
                return
            message = self.i18n.t("telegram_join_group_confirm").format(name=info.get("title") or "")
            if wx.MessageBox(message, self.i18n.t("group_join_title"), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
                request = service.request({"@type": "joinChatByInviteLink", "invite_link": link})
                self._after_operation(request, lambda result: self._set_status({
                    "chatJoinResultSuccess": "telegram_group_joined",
                    "chatJoinResultRequestSent": "telegram_group_join_pending",
                }.get(result.get("@type"), "telegram_group_invite_unsupported")))

        self._after_operation(future, preview, valid=self._can_open_group_dialog)
