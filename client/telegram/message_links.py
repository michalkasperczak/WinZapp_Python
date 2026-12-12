"""Read links from the selected Telegram message or caption."""

import re


_PLAIN_URL = re.compile(r'https?://[^\s<>"\']+', re.IGNORECASE)


def shows_address(text, url):
    """The text has the whole address in it, rather than other words over it."""
    address = re.escape(url.removeprefix("https://").rstrip("/"))
    # Not as a part of another address, such as https://evil.test/bank.test.
    return re.search(rf"""(?<![\w.@/%=&?#-])({re.escape("https://")}|(?<!:)){address}/?(?=[.,;:!?)\]}}>'"…»”]*(\s|$))""",
                     text) is not None


def message_links(formatted):
    text = formatted.get("text") or ""
    utf16 = text.encode("utf-16-le", errors="surrogatepass")
    entries = [(len(text[:match.start()].encode("utf-16-le", errors="surrogatepass")) // 2,
                match[0].rstrip('.,;:!?)\'"\\>]')) for match in _PLAIN_URL.finditer(text)]
    for entity in formatted.get("entities") or ():
        kind = entity.get("type") or {}
        offset, length = entity.get("offset"), entity.get("length")
        if not isinstance(offset, int) or not isinstance(length, int) or offset < 0 or length <= 0:
            continue
        if kind.get("@type") == "textEntityTypeTextUrl":
            link = kind.get("url") or ""
        elif kind.get("@type") == "textEntityTypeUrl":
            link = utf16[offset * 2:(offset + length) * 2].decode("utf-16-le", errors="replace")
        else:
            continue
        if link:
            entries.append((offset, link))
    entries.sort(key=lambda item: item[0])
    return tuple(dict.fromkeys(link for _, link in entries if link))
