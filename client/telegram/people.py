"""The people of a Telegram group or channel: who they are, what may be done
with each, and the pages of the list. Pure logic over TDLib's chatMember
objects; the requests are panel_group_members.py's and the window is
people_dialog.py's.
"""

from __future__ import annotations

from dataclasses import dataclass

from .panel_dialogs import Choice, filter_choices
from .service import RIGHTS_ERRORS

USER, DELETED, CHAT = "user", "deleted", "chat"

#: userTypeUnknown "must be handled like a deleted user" (td_api.tl).
_NO_ACCOUNT = ("userTypeDeleted", "userTypeUnknown")
_ROLES = {"chatMemberStatusCreator": "owner", "chatMemberStatusAdministrator": "admin"}


@dataclass(frozen=True, slots=True)
class Person:
    kind: str
    sender_id: int
    name: str
    mention: str = ""
    status: str = ""          # TDLib's chatMemberStatus... type
    can_be_edited: bool = False  # an admin this account may change

    @property
    def key(self):
        return self.kind == CHAT, self.sender_id

    @property
    def role(self):
        return _ROLES.get(self.status, "")

    def sender(self):
        if self.kind == CHAT:
            return {"@type": "messageSenderChat", "chat_id": self.sender_id}
        return {"@type": "messageSenderUser", "user_id": self.sender_id}


def person_from_td(raw, identity_for, user_type, i18n) -> Person | None:
    """A chatMember as a Person; None for one Telegram told nothing about."""
    sender = raw.get("member_id") or {}
    is_chat = sender.get("@type") == "messageSenderChat"
    if not is_chat and sender.get("@type") != "messageSenderUser":
        return None
    sender_id = sender.get("chat_id" if is_chat else "user_id")
    if type(sender_id) is not int or not sender_id:
        return None
    status = raw.get("status") or {}
    fields = {"status": status.get("@type") or "", "can_be_edited": bool(status.get("can_be_edited"))}
    if not is_chat and user_type(sender_id) in _NO_ACCOUNT:
        return Person(DELETED, sender_id, i18n.t("telegram_deleted_account"), **fields)
    identity = identity_for(sender)
    if identity is None:
        return None
    return Person(CHAT if is_chat else USER, sender_id, identity.display_name or i18n.t("unknown_contact"),
                  identity.mention, **fields)


def role_label(person, i18n, *, channel) -> str:
    """The word for an owner or admin, "" for everyone else."""
    if person.role == "owner":
        return i18n.t("channel_role_owner") if channel else i18n.t("telegram_group_owner")
    if person.role == "admin":
        return i18n.t("channel_role_admin") if channel else i18n.t("group_admin")
    return ""


def person_label(person, i18n, *, channel) -> str:
    parts = person.name, person.mention, role_label(person, i18n, channel=channel)
    return ", ".join(dict.fromkeys(filter(None, parts)))


def can_remove(person, my_status, own_user_id) -> bool:
    """Whether this account may remove *person*: never the owner, itself, an
    admin it may not edit, or somebody already out."""
    my_status = my_status or {}
    kind = my_status.get("@type")
    allowed = kind == "chatMemberStatusCreator" or (
        kind == "chatMemberStatusAdministrator"
        and bool((my_status.get("rights") or {}).get("can_restrict_members")))
    if not allowed or not own_user_id or person.kind == CHAT or person.sender_id == own_user_id:
        return False
    if person.status == "chatMemberStatusAdministrator":
        return person.can_be_edited
    return person.status in ("chatMemberStatusMember", "chatMemberStatusRestricted")


def person_commands(person, *, own_user_id, can_add=False, removable=False, can_block=False) -> tuple[str, ...]:
    """The commands of the person's menu, in order."""
    commands = []
    if person.kind == USER and person.sender_id != own_user_id:
        commands.append("write")
    if person.kind != DELETED:
        commands += ["profile", "copy_name"]
        if person.mention:
            commands.append("copy_username")
    if can_add:
        commands.append("add_contact")
    if removable:
        commands.append("remove")
        if can_block and person.kind != DELETED:
            commands.append("block")
    return tuple(commands)


def main_command(commands) -> str:
    """What Enter does: never anything that cannot be taken back."""
    return commands[0] if commands and commands[0] in ("write", "profile") else ""


def removal_request(person, *, block):
    """(TDLib function, its fields). chatMemberStatusLeft takes the person out
    and leaves the way back open; banChatMember closes it. Basic groups keep no
    list of banned people, so there only the first is offered."""
    if block:
        return "banChatMember", {"member_id": person.sender(), "banned_until_date": 0, "revoke_messages": False}
    return "setChatMemberStatus", {"member_id": person.sender(), "status": {"@type": "chatMemberStatusLeft"}}


def removal_failure(error, person, i18n) -> str:
    if getattr(error, "reason", None) in RIGHTS_ERRORS:
        return no_rights(person, i18n)
    return i18n.t("telegram_people_remove_failed").format(name=person.name)


def no_rights(person, i18n) -> str:
    return i18n.t("telegram_people_no_rights").format(name=person.name)


class PeopleList:
    """The people read so far, for everyone or for one search."""

    def __init__(self, query=""):
        self.query = query
        self.people = []
        self.total = 0
        self.offset = 0
        self.pages = 0
        self.more = True
        self.loading = False
        self.failed = False

    def add(self, people, *, received, total) -> list[Person]:
        """Take in one page of *received* members, *people* of whom can be
        shown; the new ones are returned. The list ends at a page that brings
        nobody new, as Telegram gives only part of a large channel's people."""
        known = {person.key for person in self.people}
        new = []
        for person in people:
            if person.key not in known:
                known.add(person.key)
                new.append(person)
        self.people += new
        self.pages += 1
        self.offset += received
        self.total = max(total, len(self.people))
        self.more = bool(new) and self.offset < total
        self.failed = False
        return new

    @property
    def complete(self) -> bool:
        """Nobody is missing, so a search need not ask Telegram."""
        return bool(self.pages) and not self.more and len(self.people) >= self.total

    def index(self, key) -> int:
        return next((index for index, person in enumerate(self.people) if person.key == key), -1)

    def remove(self, key) -> int:
        """Forget a removed person; the row they had, or -1."""
        index = self.index(key)
        if index >= 0:
            del self.people[index]
            # Telegram's own list moves up by one as well.
            self.total = max(self.total - 1, len(self.people))
            self.offset = max(0, self.offset - 1)
        return index

    def matching(self, query, label_for) -> PeopleList:
        """The people whose row, role included, holds every word of *query*."""
        found = PeopleList(query)
        rows = [Choice(person, label_for(person)) for person in self.people]
        people = [choice.value for choice in filter_choices(rows, query)]
        found.add(people, received=len(people), total=len(people))
        return found


def summary(people: PeopleList, i18n) -> str:
    """How many people are shown, and that Telegram keeps some to itself."""
    text = i18n.t("telegram_people_shown").format(shown=len(people.people), total=people.total)
    if not people.more and not people.query and len(people.people) < people.total:
        text = f"{text}. {i18n.t('telegram_people_partial')}"
    return text
