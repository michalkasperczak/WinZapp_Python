"""Browse member lists and profiles supported by the selected Telegram group."""

from __future__ import annotations

from dataclasses import dataclass

from .panel_dialogs import Choice, choose, show_profile_text
from .panel_profiles import profile_lines


_PAGE_SIZE = 100


@dataclass(frozen=True, slots=True)
class Member:
    sender_type: str
    sender_id: int
    role: str

    def sender(self):
        key = "user_id" if self.sender_type == "messageSenderUser" else "chat_id"
        return {"@type": self.sender_type, key: self.sender_id}


def member_choices(members, identity_for, translate):
    choices = {}
    for raw in members:
        sender = raw.get("member_id") or {}
        kind = sender.get("@type")
        if kind not in ("messageSenderUser", "messageSenderChat"):
            continue
        code = sender.get("user_id" if kind == "messageSenderUser" else "chat_id")
        identity = identity_for(sender)
        if not isinstance(code, int) or not code or identity is None or not identity.title:
            continue
        role = {"chatMemberStatusCreator": "telegram_group_owner",
                "chatMemberStatusAdministrator": "group_admin"}.get((raw.get("status") or {}).get("@type"), "")
        label = ", ".join(filter(None, (identity.title, identity.mention, translate(role) if role else "")))
        choices[(kind, code)] = Choice(Member(kind, code, role), label)
    return list(choices.values())


class TelegramGroupMembersMixin:
    def _group_selection_is(self, view, key):
        if view in ("chats", "shared_chats"):
            return self._selection_is(view, key)
        chat = self._current_chat
        return bool(self.IsShownOnScreen() and self.messages_pane.IsShown() and chat and chat.key == key)

    def _on_group_members(self, view):
        service = self._service
        chat = self._chat_in_view(view) if view == "shared_chats" else (
            self._selected_chat() if view == "chats" else self._current_chat)
        if service is None or chat is None or not chat.is_group:
            return
        kind, group_id = service.group_reference(chat.key)
        if not group_id:
            return
        key = chat.key
        valid = lambda: self._group_selection_is(view, key)
        title = self.i18n.t("telegram_group_members")
        known = {}

        def display(items, next_page):
            for entry in member_choices(items, service.member_identity, self.i18n.t):
                value = entry.value
                known[(value.sender_type, value.sender_id)] = entry
            choices = list(known.values())
            if next_page:
                choices.append(Choice(None, self.i18n.t("telegram_more_members")))
            if not choices:
                self._set_status("telegram_group_members_unavailable")
                return
            picked = choose(self, title, title, choices, results_first=True)
            if not picked or self._service is not service or not valid():
                return
            member = picked[0]
            if member is None:
                next_page()
            else:
                self._show_member_profile(service, member, valid)

        def page(offset=0):
            request = service.request({"@type": "getSupergroupMembers", "supergroup_id": group_id,
                                       "filter": {"@type": "supergroupMembersFilterRecent"},
                                       "offset": offset, "limit": _PAGE_SIZE})

            def received(result):
                members = result.get("members") or ()
                following = offset + len(members)
                more = bool(members and (result.get("total_count") or 0) > following)
                display(members, (lambda: page(following)) if more else None)

            self._after_operation(request, received, failed="telegram_group_members_unavailable", valid=valid)

        def group_info(info):
            if kind == "basic_group":
                display(info.get("members") or (), None)
                return
            allowed = info.get("can_get_members", False)
            service.remember_group_member_access(group_id, allowed)
            if allowed:
                page()
            else:
                self._set_status("telegram_group_members_unavailable")

        operation = "getBasicGroupFullInfo" if kind == "basic_group" else "getSupergroupFullInfo"
        request = service.request({"@type": operation, f"{kind}_id": group_id})
        self._after_operation(request, group_info, failed="telegram_group_members_unavailable", valid=valid)

    def _show_member_profile(self, service, member, valid):
        profile = service.member_identity(member.sender())
        if profile is None:
            return

        def show(info):
            lines = profile_lines(self.i18n, profile, info)
            if member.role:
                lines.append(self.i18n.t(member.role))
            show_profile_text(self, self.i18n.t("telegram_profile"), lines)

        if profile.user_id is None:
            show({})
            return
        request = service.request({"@type": "getUserFullInfo", "user_id": profile.user_id})
        self._after_operation(request, show, valid=valid, fallback=lambda: show({}))
