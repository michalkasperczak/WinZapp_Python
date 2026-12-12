"""The plain text, and the links, of a Telegram message made of rich blocks
(TDLib's richMessage). What has no text of its own, such as a photo, is left out."""

from __future__ import annotations

from .message_links import message_links

#: Before a ticked item; screen readers have a word for it.
DONE = "\N{WHITE HEAVY CHECK MARK}"

# The fields that hold text, in the order in which any block has them.
_TEXTS = ("kicker", "header", "title", "subtitle", "subheader", "author", "text", "expression", "footer")


def _text(value, links) -> str:
    """The text of TDLib's RichText, or of what wraps one."""
    if not isinstance(value, dict):
        return value if isinstance(value, str) else ""
    kind = value.get("@type")
    if kind == "richTexts":
        return "".join(_text(part, links) for part in value.get("texts") or ())
    if kind == "richTextButton":
        return _button(value.get("button") or {}, links)
    if kind == "richTextUrl" and value.get("url"):
        links.append(value["url"])
    return _text(value.get("text") or value.get("alternative_text") or value.get("expression"), links)


def _button(button, links) -> str:
    target = button.get("type") or {}
    if target.get("url"):
        links.append(target["url"])
    return _text(button.get("text"), links)


def _lines(block, links):
    if not isinstance(block, dict):
        return
    for field in _TEXTS:
        yield _text(block.get(field), links)
    yield from _lines(block.get("cover"), links)
    for inner in block.get("blocks") or ():
        yield from _lines(inner, links)
    for item in block.get("items") or ():
        mark = DONE if item.get("is_checked") else "" if item.get("has_checkbox") else item.get("label") or ""
        first, *more = [line for inner in item.get("blocks") or () for line in _lines(inner, links) if line] or [""]
        yield f"{mark} {first}".strip()
        yield from more
    for row in block.get("cells") or ():
        yield ", ".join(filter(None, (_text(cell, links) for cell in row)))
    yield ", ".join(filter(None, (_button(button, links) for button in block.get("buttons") or ())))
    for article in block.get("articles") or ():
        yield from _lines({"title": article.get("title")}, links)
        if article.get("url"):
            links.append(article["url"])
    caption = block.get("caption")
    yield _text(caption, links)
    if isinstance(caption, dict):
        yield _text(caption.get("credit"), links)
    yield _text(block.get("credit"), links)


def rich_text(message) -> tuple[str, tuple[str, ...]]:
    """The text of a richMessage, a line to a block, and its links."""
    links = []
    text = "\n".join(filter(None, (line for block in message.get("blocks") or () for line in _lines(block, links))))
    return text, tuple(dict.fromkeys((*links, *message_links({"text": text}))))
