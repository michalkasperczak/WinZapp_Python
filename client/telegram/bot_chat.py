"""Bot commands and advertisements returned by TDLib for private chats."""

from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class BotAdvertisement:
    message_id: int
    title: str
    text: str
    url: str
    photo_id: int | None
    recommended: bool
    can_report: bool
    information: tuple[str, ...]
    accent: int | None


def bot_advertisements(result):
    ads = []
    for row in result.get("messages") or ():
        sponsor = row.get("sponsor") or {}
        content = row.get("content") or {}
        text = (content.get("text") or content.get("caption") or {}).get("text", "")
        title, url = row.get("title", ""), sponsor.get("url", "")
        identifier = row.get("message_id")
        if type(identifier) is not int or identifier <= 0 or not title.strip() or not url.strip():
            continue
        sizes = (sponsor.get("photo") or {}).get("sizes") or ()
        photo = next((size.get("photo") for size in sizes if size.get("photo")), None) or {}
        information = tuple(filter(None, (sponsor.get("info"), row.get("additional_info"))))
        ads.append(BotAdvertisement(identifier, title, text, url, photo.get("id"), bool(row.get("is_recommended")),
                                    bool(row.get("can_be_reported")), information, row.get("accent_color_id")))
    return tuple(ads)


def bot_commands(result):
    choices = []
    for item in (result.get("bot_info") or {}).get("commands") or ():
        command = item.get("command", "").removeprefix("/")
        if re.fullmatch(r"[a-z0-9_]{1,32}", command):
            command = f"/{command}"
            description = item.get("description", "").strip()
            choices.append((command, f"{command}, {description}" if description else command))
    return tuple(choices)
