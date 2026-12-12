"""Find public Telegram groups and let the user preview or join one."""

from __future__ import annotations

import re

import wx

from .models import ChatKey
from .panel_dialogs import Choice, choose
from .panel_groups import membership_words
from .panel_profiles import profile_title


def public_group_request(query):
    value = query.strip()
    if re.fullmatch(r"@[A-Za-z0-9_]{1,32}", value):
        return {"@type": "searchPublicChat", "username": value[1:]}
    return {"@type": "searchPublicChats", "query": value}


def public_chat_choices(service, ids, *, groups_only):
    choices = []
    for chat_id in dict.fromkeys(ids):
        if not isinstance(chat_id, int) or isinstance(chat_id, bool) or not chat_id:
            continue
        key = ChatKey("telegram", service.account_id, chat_id)
        chat = service.chat(key)
        if (chat is None or chat.kind not in ("chatTypeSupergroup", "chatTypePrivate") or not chat.title.strip()
                or chat.is_blocked or (groups_only and not chat.is_group)):
            continue
        profile = service.chat_identity(key)
        label = ", ".join(part for part in (chat.title, getattr(profile, "mention", "")) if part)
        choices.append(Choice(key, label))
    return choices


class TelegramGroupSearchMixin:
    def _on_search_public_groups(self):
        query = self._text_answer("telegram_search_groups", "telegram_group_search_query")
        self._search_telegram_directory(query, groups_only=True)

    def _on_search_public(self):
        query = self.chat_search.GetValue().strip()
        if not query:
            query = self._text_answer("telegram_search_public", "telegram_public_search_query")
        self._search_telegram_directory(query, groups_only=False)

    def _search_telegram_directory(self, query, *, groups_only):
        if not query or not query.strip() or not self._can_open_group_dialog():
            return
        service = self._service
        request = service.request(public_group_request(query))

        def display(result):
            if result.get("@type") == "chat":
                service.remember_chat(result)
                ids = [result.get("id")]
            else:
                ids = result.get("chat_ids") or ()
            choices = public_chat_choices(service, ids, groups_only=groups_only)
            if not choices:
                self._set_status("no_results")
                return
            title = self.i18n.t("telegram_search_groups" if groups_only else "telegram_search_public").replace("&", "")
            selection = choose(self, title, title, choices)
            if selection and self._service is service:
                selected = service.chat(selection[0])
                if selected is None or self._voice_pending():
                    return
                self._open_found_chat(service, selected)

        self._after_operation(request, display, valid=self._can_open_group_dialog)

    def _find_public_chat(self, name):
        """Open the chat of this public name, or offer to join it."""
        service = self._service
        request = service.request({"@type": "searchPublicChat", "username": name})

        def found(result):
            chat = service.remember_chat(result)
            if chat is None:
                self._set_status("telegram_action_failed")
            else:
                self._open_found_chat(service, chat)

        def failed():
            unknown = getattr(request.exception(), "code", None) == 400
            self._set_status("telegram_group_invite_invalid" if unknown else "telegram_action_failed")

        self._after_operation(request, found, valid=self._can_open_group_dialog, fallback=failed)

    def _open_found_chat(self, service, chat):
        if chat.has_membership:
            self._select_public_group(service, chat.key)
        else:
            self._open_chat_preview(chat)

    def _select_public_group(self, service, key):
        group = service.chat(key)
        if group is None or not group.has_membership or self._voice_pending():
            self._set_status("telegram_action_failed")
            return
        if group.member_chat:
            self._open_chat_preview(group)
            return
        if not group.can_join:
            self._open_chat_preview(group)
            return
        words = membership_words(group)
        message = self.i18n.t(words.preview).format(name=group.title)
        with wx.MessageDialog(self, message, self.i18n.t(profile_title(group)), wx.YES_NO | wx.CANCEL) as dialog:
            dialog.SetYesNoLabels(self.i18n.t("telegram_open_chat"), self.i18n.t(words.join))
            choice = dialog.ShowModal()
        if self._service is not service or not self._can_open_group_dialog():
            return
        if choice == wx.ID_YES:
            self._open_chat_preview(group)
        elif choice == wx.ID_NO:
            self._join_known_group(group)
