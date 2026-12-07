"""Add a Telegram user by ID, including users with a private phone number."""

from __future__ import annotations


def add_contact_request(profile, edited_name):
    first, last = (profile.first_name, profile.last_name) if edited_name == profile.title else (edited_name, "")
    return {"@type": "addContact", "user_id": profile.user_id, "share_phone_number": False,
            "contact": {"@type": "importedContact", "phone_number": profile.phone,
                        "first_name": (first or last)[:64], "last_name": last[:64] if first else ""}}


class TelegramContactActionsMixin:
    def _can_add_contact(self, profile):
        service = self._service
        return bool(service and profile and profile.user_id and not profile.is_contact
                    and profile.user_id != service.own_user_id and service.is_regular_user(profile.user_id)
                    and profile.user_id not in self._adding_contact)

    def _on_add_contact(self, view):
        service = self._service
        original = self._profile_for(view)
        if not self._can_add_contact(original):
            return
        value = self._text_answer("add_contact", "contact_name", original.title or original.mention)
        if value is None or not value.strip() or self._service is not service:
            return
        profile = self._profile_for(view)
        if not self._can_add_contact(profile) or profile.user_id != original.user_id:
            return
        self._adding_contact.add(profile.user_id)
        future = service.request(add_contact_request(profile, value.strip()))

        def finish(status):
            self._adding_contact.discard(profile.user_id)
            self._set_status(status)

        self._after_operation(future, lambda _: finish("telegram_contact_added"),
                              fallback=lambda: finish("telegram_action_failed"))
