"""Create and manage ordinary Telegram groups via TDLib."""

from __future__ import annotations

from dataclasses import dataclass
import re

import wx

from .modal_windows import any_open, show_modal
from .models import ChatKey
from .panel_dialogs import Choice, choose, restore_focus


def is_group_invite(link):
    return bool(re.fullmatch(r"https://(?:t\.me|telegram\.me)/(?:\+|joinchat/)[A-Za-z0-9_-]+/?", link,
                             flags=re.IGNORECASE))


def public_chat_name(link):
    """The name in @name or in a public t.me link, also one to a single post."""
    match = re.fullmatch(r"(?:@|https://(?:t\.me|telegram\.me)/(?:s/)?(?!joinchat/))"
                         r"([A-Za-z][A-Za-z0-9_]{2,31})(?:[/?#].*)?", link, flags=re.IGNORECASE)
    return match[1] if match else ""


def full_link(link):
    """*link* with https:// when it is a t.me link typed without it."""
    return re.sub(r"^(?:https?://)?(?:www\.)?(?=(?:t|telegram)\.me/)", "https://", link, flags=re.IGNORECASE)


def contact_choices(service, response):
    contacts = service.contact_identities(response.get("user_ids") or ())
    return sorted((Choice(profile.user_id, ", ".join(filter(None, (profile.title, profile.mention))))
                   for profile in contacts), key=lambda choice: choice.label.casefold())


@dataclass(frozen=True, slots=True)
class MembershipWords:
    join: str
    join_confirm: str
    joined: str
    pending: str
    leave: str
    leave_confirm: str
    left: str
    preview: str


GROUP_WORDS = MembershipWords(
    "group_join_action", "telegram_join_group_confirm", "telegram_group_joined", "telegram_group_join_pending",
    "leave_group", "telegram_leave_group_confirm", "telegram_group_left", "telegram_group_search_choice")
CHANNEL_WORDS = MembershipWords(
    "channels_follow", "telegram_channel_follow_confirm", "channels_followed", "telegram_channel_follow_pending",
    "channels_unfollow", "telegram_channel_unfollow_confirm", "channels_unfollowed", "telegram_channel_search_choice")


def membership_words(chat):
    return CHANNEL_WORDS if chat.is_channel else GROUP_WORDS


class TelegramGroupsMixin:
    def _text_answer(self, caption, prompt, default="", *, parent=None, limit=0):
        with wx.TextEntryDialog(parent or self, self.i18n.t(prompt).replace("&", ""),
                                self.i18n.t(caption).replace("&", ""), default) as dialog:
            if limit:
                dialog.SetMaxLength(limit)
            return dialog.GetValue() if show_modal(dialog) == wx.ID_OK else None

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

    def _on_new_chat_button(self, event):
        if self._voice_pending():
            self.main_window.output(self.i18n.t(self._voice_busy_status()))
        else:
            self._run_action("chats", "new_chat")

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
            commands = ((self._on_create_group, self.i18n.t("create_group")),
                        (self._on_join_group, self.i18n.t("telegram_join_by_link")),
                        (self._on_search_public_groups, self.i18n.t("telegram_search_groups")))
            picked = choose(self, title, title, choices, commands=commands)
            if not picked or not valid():
                return
            chosen, = picked
            if callable(chosen):
                # Where Escape in its prompt leads, however this window was opened.
                restore_focus(self.chats_list)
                chosen()
                return
            if chosen is None:
                query = self._text_answer("telegram_search_public", "telegram_public_search_query")
                self._search_telegram_directory(query, groups_only=False)
                return

            def open_chat(result):
                chat = service.remember_chat(result)
                if chat is None:
                    self._set_status("telegram_action_failed")
                else:
                    self._open_chat_preview(chat)

            future = service.request({"@type": "createPrivateChat", "user_id": chosen, "force": False})
            self._after_operation(future, open_chat, valid=valid)

        def contacts_failed():
            self._set_status("contact_retrieval_failed")
            select({})

        # A second press while Telegram answers must not stack a second window.
        self._after_operation(service.request({"@type": "getContacts"}), select,
                              valid=lambda: valid() and not any_open(), fallback=contacts_failed)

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
        if chat is None or not chat.has_membership or self._voice_pending() or chat.key in self._chat_update_pending:
            return
        if chat.member_chat:
            self._on_leave_group(chat)
        elif chat.can_join:
            words = membership_words(chat)
            prompt = self.i18n.t(words.join_confirm).format(name=chat.title)
            if wx.MessageBox(prompt, self.i18n.t(words.join).replace("&", ""), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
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
                    self._set_status(membership_words(chat).joined)
                case "chatJoinResultRequestSent":
                    self._set_status(membership_words(chat).pending)
                case _:
                    self._set_status("telegram_action_failed")

        self._chat_update(chat.key, request, joined)

    def _on_leave_group(self, chat):
        if not chat.can_leave:
            return
        words = membership_words(chat)
        message = self.i18n.t(words.leave_confirm).format(name=chat.title)
        if wx.MessageBox(message, self.i18n.t(words.leave).replace("&", ""), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
            service = self._service
            current = service.chat(chat.key) if service else None
            if current is None or not current.can_leave:
                return

            def left(_):
                if self._current_chat is not None and self._current_chat.key == chat.key:
                    self._on_back()
                self._set_status(words.left)

            self._chat_update(chat.key, service.chat_action(chat.key, "leaveChat"), left)

    def _on_join_group(self):
        value = self._text_answer("telegram_join_by_link", "telegram_group_invite_prompt")
        if value is None or not self._can_open_group_dialog():
            return
        link = full_link(value.strip())
        if name := public_chat_name(link):
            self._find_public_chat(name)
        else:
            self._preview_group_invite(link)

    def _preview_group_invite(self, link):
        if not is_group_invite(link):
            self._set_status("telegram_group_invite_invalid")
            return
        service = self._service
        if service is None:
            return
        future = service.request({"@type": "checkChatInviteLink", "invite_link": link})

        def preview(info):
            chat = service.chat(ChatKey("telegram", self.account_id, info["chat_id"])) if info.get("chat_id") else None
            if chat is not None and chat.member_chat:
                self._open_chat_preview(chat)
                return
            kind = (info.get("type") or {}).get("@type")
            words = {"inviteLinkChatTypeBasicGroup": GROUP_WORDS, "inviteLinkChatTypeSupergroup": GROUP_WORDS,
                     "inviteLinkChatTypeChannel": CHANNEL_WORDS}.get(kind)
            if words is None or info.get("subscription_info"):
                self._set_status("telegram_group_invite_unsupported")
                return
            message = self.i18n.t(words.join_confirm).format(name=info.get("title") or "")
            if wx.MessageBox(message, self.i18n.t(words.join).replace("&", ""), wx.YES_NO | wx.NO_DEFAULT, self) == wx.YES:
                request = service.request({"@type": "joinChatByInviteLink", "invite_link": link})
                self._after_operation(request, lambda result: self._set_status({
                    "chatJoinResultSuccess": words.joined,
                    "chatJoinResultRequestSent": words.pending,
                }.get(result.get("@type"), "telegram_group_invite_unsupported")))

        self._after_operation(future, preview, valid=self._can_open_group_dialog)
