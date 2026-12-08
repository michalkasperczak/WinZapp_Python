"""Profile and group information, with contact data supplied by Telegram."""

from __future__ import annotations

from .models import ChatKey
from .panel_dialogs import show_profile_text


def profile_title(target):
    """The window title for a chat or a profile."""
    if target is not None and target.is_channel:
        return "telegram_channel_info"
    return "group_data" if target is not None and target.is_group else "telegram_profile"


def profile_lines(i18n, profile, info, *, members=(), total=0):
    fields = (("contact_name", profile.title), ("telegram_username", profile.mention),
              ("phone_label", profile.phone), ("telegram_public_link", profile.link),
              ("group_description_label" if profile.is_group else "about_label",
               info.get("description") if profile.is_group or profile.is_channel else (info.get("bio") or {}).get("text")))
    lines = [f"{i18n.t(label).replace('&', '')}: {value}" for label, value in fields if value]
    if profile.is_channel and total:
        lines.append(i18n.t("channels_followers").format(count=total))
    if profile.is_group and total:
        lines.append(i18n.t("telegram_members_shown").format(shown=len(members), total=total))
    return [*lines, *members]


class TelegramProfilesMixin:
    def _profile_for(self, view):
        if self._service is None:
            return None
        if view in ("chats", "shared_chats", "current"):
            chat = self._chat_in_view(view) if view == "shared_chats" else (
                self._selected_chat() if view == "chats" else self._current_chat)
            return self._service.chat_identity(chat.key) if chat else None
        if view == "calls":
            call = self._selected_call()
            return self._service.chat_identity(call.key) if call else None
        message = self._selected_message()
        return self._service.sender_identity(message) if message and message.sender_id is not None else None

    def _copy_profile_field(self, view, field):
        if view in ("chats", "shared_chats") and field == "title":
            chat = self._chat_in_view(view) if view == "shared_chats" else self._selected_chat()
            if chat is not None:
                self._copy_to_clipboard(chat.title)
            return
        profile = self._profile_for(view)
        if profile is not None:
            self._copy_to_clipboard(getattr(profile, field))

    def _on_profile(self, view):
        service = self._service
        chat = self._chat_in_view(view) if view == "shared_chats" else (
            self._selected_chat() if view == "chats" else self._current_chat if view == "current" else None)
        message = self._selected_message() if view == "messages" else self._selected_call() if view == "calls" else None
        if service is None or (not chat and not message):
            return
        key = chat.key if chat else message.key
        message_id = message.message_id if message else None

        def still_selected():
            if view == "current":
                return self._group_selection_is(view, key)
            return self._selection_is(view, key, message_id)

        group_key = key
        if view == "messages" and message.sender_is_chat and message.sender_id is not None:
            group_key = ChatKey("telegram", key.account_id, message.sender_id)
        profile = self._profile_for(view)
        if profile is not None:
            self._show_profile_info(view, profile, group_key, still_selected)
        elif view == "calls":
            def found(result):
                service.remember_chat(result)
                current = self._profile_for(view)
                if current is None:
                    self._set_status("telegram_profile_empty")
                else:
                    self._show_profile_info(view, current, group_key, still_selected)

            self._after_operation(service.chat_action(key, "getChat"), found, valid=still_selected)

    def _show_profile_info(self, view, profile, group_key, still_selected):
        service = self._service

        def display(info, member_data=None):
            current = self._profile_for(view) or profile
            data = info if member_data is None else member_data
            members = [service.member_name(item.get("member_id") or {}) for item in data.get("members") or ()]
            total = max(info.get("member_count") or 0, data.get("total_count") or 0, len(members))
            lines = profile_lines(self.i18n, current, info, members=tuple(filter(None, members)), total=total)
            title = self.i18n.t(profile_title(current))
            show_profile_text(self, title.replace("&", ""), lines or [self.i18n.t("telegram_profile_empty")])

        if profile.user_id:
            future = service.request({"@type": "getUserFullInfo", "user_id": profile.user_id})
            self._after_operation(future, display, valid=still_selected, fallback=lambda: display({}))
        elif profile.is_group or profile.is_channel:
            kind, group_id = service.group_reference(group_key)
            if not group_id:
                display({})
                return
            request = "getBasicGroupFullInfo" if kind == "basic_group" else "getSupergroupFullInfo"

            def group_details(info):
                if kind == "supergroup":
                    service.remember_group_member_access(group_id, info.get("can_get_members"))
                if kind != "supergroup" or profile.is_channel or not info.get("can_get_members"):
                    display(info)
                    return
                future = service.request({"@type": "getSupergroupMembers", "supergroup_id": group_id,
                                          "filter": {"@type": "supergroupMembersFilterRecent"},
                                          "offset": 0, "limit": 200})
                self._after_operation(future, lambda members: display(info, members), valid=still_selected,
                                      fallback=lambda: display(info))

            future = service.request({"@type": request, f"{kind}_id": group_id})
            self._after_operation(future, group_details, valid=still_selected, fallback=lambda: display({}))
        else:
            display({})

    def _share_profile(self, field, view="chats"):
        profile = self._profile_for(view)
        service = self._service
        if not profile or not getattr(profile, field):
            return
        title = self.i18n.t("telegram_share_profile" if field == "link" else "telegram_share_phone")
        destination = self._select_destination(title)
        if destination is None or self._profile_for(view) != profile:
            return
        if field == "link":
            future = service.send_text(destination, profile.link)
        else:
            content = {"@type": "inputMessageContact", "contact": {
                "@type": "contact", "phone_number": profile.phone, "first_name": profile.first_name or profile.title,
                "last_name": profile.last_name, "vcard": "", "user_id": profile.user_id or 0,
            }}
            future = service.chat_action(destination, "sendMessage", input_message_content=content)
        self._after_operation(future, self._observe_share_result)
