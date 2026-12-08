"""User-facing Telegram identity data supplied by TDLib."""

from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class Profile:
    title: str = ""
    user_id: int | None = None
    first_name: str = ""
    last_name: str = ""
    phone: str = ""
    username: str = ""
    is_group: bool = False
    is_contact: bool = False
    online_until: int = 0
    last_seen: int = 0
    is_channel: bool = False

    @property
    def display_name(self) -> str:
        return self.title or self.mention

    @property
    def mention(self) -> str:
        return f"@{self.username}" if self.username else ""

    @property
    def link(self) -> str:
        return f"https://t.me/{self.username}" if self.username else ""


def public_username(record: dict) -> str:
    for name in (record.get("usernames") or {}).get("active_usernames") or ():
        if isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9_]+", name):
            return name
    return ""


def user_profile(raw: dict) -> Profile:
    first, last = ((raw.get(key) or "").strip() for key in ("first_name", "last_name"))
    phone = (raw.get("phone_number") or "").strip()
    phone = f"+{phone.lstrip('+')}" if re.fullmatch(r"\+?[0-9]+", phone) else ""
    return Profile(" ".join(filter(None, (first, last))), raw.get("id"), first, last,
                   phone, public_username(raw), is_contact=bool(raw.get("is_contact")),
                   online_until=user_online_until(raw.get("status")), last_seen=user_last_seen(raw.get("status")))


def user_online_until(status):
    status = status or {}
    return int(status.get("expires") or 0) if status.get("@type") == "userStatusOnline" else 0


def user_last_seen(status):
    status = status or {}
    return int(status.get("was_online") or 0) if status.get("@type") == "userStatusOffline" else 0
