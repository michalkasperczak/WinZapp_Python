"""The inline Telegram buttons WinZapp can present in existing chats."""

from __future__ import annotations

from dataclasses import dataclass
import re


@dataclass(frozen=True, slots=True)
class BotButton:
    label: str
    action: str
    value: str


_ACTIONS = {"inlineKeyboardButtonTypeUrl": ("open", "url"),
            "inlineKeyboardButtonTypeCallback": ("callback", "data"),
            "inlineKeyboardButtonTypeCopyText": ("copy", "text")}
_SLASH_COMMAND = re.compile(r"/[A-Za-z0-9_]{1,32}(?:@[A-Za-z0-9_]{5,32})?")
# A short, explicitly requested answer can be offered as a draft. Match a
# quoted answer or a single capitalized word at the end of the instruction.
_DRAFT_PROMPT = re.compile(
    r"(?i:\b(?:napisz|wpisz|wyślij|odpisz|type|send|enter|reply with))\s*[:：]?\s+"
    r"(?:[\"„“`][\t ]*([^\n\r\"”`]{1,64})[\"”`]|([A-ZĄĆĘŁŃÓŚŹŻ][\w-]{0,40})(?=\s*(?:[.!?]|$)))",
    re.MULTILINE,
)


def inline_buttons(markup):
    if not markup or markup.get("@type") != "replyMarkupInlineKeyboard":
        return ()
    buttons = []
    for row in markup.get("rows") or ():
        for raw in row:
            kind = raw.get("type") or {}
            name = kind.get("@type")
            label = raw.get("text")
            if not isinstance(label, str) or not label.strip() or name == "inlineKeyboardButtonTypeDisabled":
                continue
            if (name == "inlineKeyboardButtonTypeSwitchInline"
                    and (kind.get("target_chat") or {}).get("@type") == "targetChatCurrent"):
                buttons.append(BotButton(label, "inline", kind.get("query") or ""))
                continue
            action = _ACTIONS.get(name)
            if action is None:
                # Listed all the same, so that the menu matches the message.
                buttons.append(BotButton(label, "unsupported", name or ""))
                continue
            command, key = action
            value = kind.get(key)
            if isinstance(value, str) and value:
                buttons.append(BotButton(label, command, value))
    return tuple(buttons)


def message_bot_buttons(markup, formatted):
    buttons = list(inline_buttons(markup))
    if markup and markup.get("@type") == "replyMarkupShowKeyboard":
        for row in markup.get("rows") or ():
            for entry in row:
                label = entry.get("text", "").strip()
                kind = (entry.get("type") or {}).get("@type")
                if label and kind == "keyboardButtonTypeText":
                    buttons.append(BotButton(label, "draft", label))
    entities = [entity for entity in formatted.get("entities") or ()
                if (entity.get("type") or {}).get("@type") == "textEntityTypeBotCommand"]
    if entities:
        text = formatted.get("text", "").encode("utf-16-le", errors="surrogatepass")
        for entity in entities:
            offset, length = entity.get("offset"), entity.get("length")
            if not isinstance(offset, int) or not isinstance(length, int) or offset < 0 or length <= 0:
                continue
            command = text[offset * 2:(offset + length) * 2].decode("utf-16-le", errors="replace")
            if _SLASH_COMMAND.fullmatch(command):
                buttons.append(BotButton(command, "draft", command))
    return tuple(dict.fromkeys(buttons))


def bot_draft_prompts(text):
    replies = (next(part for part in match.groups() if part is not None).strip() for match in _DRAFT_PROMPT.finditer(text))
    return tuple(BotButton(reply, "draft", reply) for reply in dict.fromkeys(replies) if reply)
