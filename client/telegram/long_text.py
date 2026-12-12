"""Split a text too long for one Telegram message into several, as Unigram does.

Telegram takes a text of up to getOption("message_text_length_max") UTF-16
units (4096) and a caption of up to "message_caption_length_max" (1024).
TDLib does not check that when the message is sent: it shows the message,
and only the server's answer turns it into a failed one. So WinZapp splits a
longer text itself, at the place a reader expects a pause.
"""

from __future__ import annotations

from bisect import bisect_left, bisect_right
from concurrent.futures import Future
from dataclasses import dataclass
from threading import Lock
import unicodedata

from .models import SENDING_FAILED

TEXT_LIMIT = ("message_text_length_max", 4096)
CAPTION_LIMIT = ("message_caption_length_max", 1024)

_SENTENCE_END = ".!?…"
_CLOSING = "\"')]»”’"
# Spaces a text keeps together on purpose, such as the one after a Polish
# one-letter word: never a place to cut.
_NO_BREAK = "\u00a0\u2007\u202f"
# How far a cut inside a word moves back to keep a character whole. A longer
# run that is all one "character" (a chain of joined emoji, a letter with
# thousands of marks) is cut where it must be, or it would make one part per
# character.
_MAX_CLUSTER = 32
_PARAGRAPH, _LINE, _SENTENCE, _WORD = 4, 3, 2, 1


@dataclass(frozen=True, slots=True)
class TextPart:
    text: str
    entities: tuple[dict, ...]
    start: int  # Where the part begins in the whole text (a str index).


class SendRefused(RuntimeError):
    """TDLib accepted the request but answered with a message that already failed."""

    def __init__(self, message: dict):
        super().__init__("Telegram did not send the message")
        self.message = message


def utf16_units(text: str) -> int:
    """The length Telegram counts, which is also the unit of entity offsets."""
    return sum(2 if ord(char) > 0xFFFF else 1 for char in text)


def sent_length(text: str) -> int:
    """The length of *text* as Telegram counts it once it trimmed the ends."""
    return utf16_units(text.strip())


def length_limit(service, option=TEXT_LIMIT) -> int:
    """The limit TDLib announced in updateOption, or Telegram's default."""
    name, default = option
    options = getattr(service, "options", None)
    value = options.get(name) if isinstance(options, dict) else None
    return value if type(value) is int and value > 1 else default


def units_table(text):
    """The UTF-16 offset of each character of *text*, and of its end."""
    table = [0]
    for char in text:
        table.append(table[-1] + (2 if ord(char) > 0xFFFF else 1))
    return table


def _extends(char):
    """A mark, joiner or modifier that belongs to the character before it."""
    code = ord(char)
    return (unicodedata.category(char) in ("Mn", "Mc", "Me") or code == 0x200D
            or 0xFE00 <= code <= 0xFE0F or 0x1F3FB <= code <= 0x1F3FF
            or 0xE0020 <= code <= 0xE007F or 0xE0100 <= code <= 0xE01EF)


def _regional(char):
    return 0x1F1E6 <= ord(char) <= 0x1F1FF


def _inside_character(text, index):
    """Whether cutting before text[index] would break what is read as one
    character: a letter and its accents, an emoji sequence or a flag."""
    if _extends(text[index]) or text[index - 1] == "\u200d":
        return True
    if _regional(text[index]) and _regional(text[index - 1]):
        before = index
        while before > 0 and _regional(text[before - 1]):
            before -= 1
        return (index - before) % 2 == 1
    return False


def _pause(text, start, index):
    """How good a cut before the whitespace at *index* is, or 0."""
    if text[index] in _NO_BREAK or not text[index].isspace() or text[index - 1].isspace():
        return 0
    end = index
    while end < len(text) and text[end].isspace():
        end += 1
    breaks = text.count("\n", index, end)
    if breaks:
        return _PARAGRAPH if breaks > 1 else _LINE
    last = text[index - 1]
    if last in _CLOSING and index - 2 >= start:
        last = text[index - 2]
    return _SENTENCE if last in _SENTENCE_END else _WORD


def _cut(text, table, start, limit, spans):
    """Where the part beginning at *start* ends, at most *limit* units on."""
    end = bisect_right(table, table[start] + limit) - 1
    half = table[start] + limit // 2

    def in_entity(index):
        return any(begin < index < finish for begin, finish, _ in spans)

    best = {}
    for index in range(end, start, -1):
        level = _pause(text, start, index)
        if level and level not in best and not in_entity(index):
            best[level] = index
            if level == _PARAGRAPH:
                break
    # The best kind of pause in the second half of the part, so that no part
    # is much shorter than it needs to be; failing that, the last pause.
    late = [level for level, index in best.items() if table[index] >= half]
    if late:
        return best[max(late)]
    if best:
        return max(best.values())
    cut, lowest = end, max(start + 1, end - _MAX_CLUSTER)
    while cut > lowest and _inside_character(text, cut):
        cut -= 1
    if _inside_character(text, cut):
        cut = end
    entity = next((begin for begin, finish, _ in spans if begin < cut < finish), None)
    return entity if entity is not None and entity > start else cut


def _part(text, table, start, stop, spans):
    entities = []
    for begin, finish, entity in spans:
        first, last = max(begin, start), min(finish, stop)
        if first < last:
            entities.append(dict(entity, offset=table[first] - table[start], length=table[last] - table[first]))
    return TextPart(text[start:stop], tuple(entities), start)


def split_text(text: str, limit: int, entities=()) -> list[TextPart]:
    """*text* as parts of at most *limit* UTF-16 units, with the entities
    (TDLib's, offsets in UTF-16 units) that fall in each, re-based.

    A text that fits once its ends are trimmed, as Telegram trims them, is
    one part, unchanged. Otherwise the cut goes between paragraphs, then
    lines, then sentences, then words, never inside an entity or at a
    no-break space; only a word longer than a whole part is cut, and even
    then not inside a surrogate pair, a letter with its accents or an emoji
    sequence. The whitespace at a cut is dropped. There is always a part.
    """
    if limit < 2:
        raise ValueError("limit too small")
    if sent_length(text) <= limit:
        return [TextPart(text, tuple(entities), 0)]
    table = units_table(text)
    spans = []
    for entity in entities:
        begin = bisect_left(table, entity["offset"])
        finish = bisect_left(table, entity["offset"] + entity["length"])
        if begin < finish:
            spans.append((begin, finish, entity))
    last = len(text.rstrip())
    parts = []
    start = 0
    while True:
        while start < last and text[start].isspace():
            start += 1
        if start >= last:
            return parts
        end = last if table[last] - table[start] <= limit else _cut(text, table, start, limit, spans)
        stop = end
        while stop > start and text[stop - 1].isspace():
            stop -= 1
        parts.append(_part(text, table, start, stop, spans))
        start = end


def _refusal(future):
    error = future.exception()
    if error is not None:
        return error
    result = future.result()
    if isinstance(result, dict) and (result.get("sending_state") or {}).get("@type") == SENDING_FAILED:
        return SendRefused(result)
    return None


def send_in_order(steps, finished) -> None:
    """Start each step once TDLib accepted the one before it.

    *steps* are callables returning a Future of the sent message. TDLib sends
    the messages of one chat in the order it accepted them. *finished* gets
    how many steps TDLib accepted and the error that stopped the others (None
    when all were accepted; SendRefused when TDLib answered with a message
    that had already failed). A part the server refuses later, after TDLib
    accepted it, becomes a failed message and does not stop the parts after
    it. *finished* runs on the thread that completed the last future.

    A loop rather than a chain of callbacks: futures that are already done
    call back at once, and a long text must not nest one call per part.
    """
    lock = Lock()
    state = {"busy": True, "done": None, "next": 0}

    def accepted(future):
        with lock:
            if state["busy"]:
                state["done"] = future  # The loop below is running and goes on with it.
                return
            state["busy"] = True
        run(future)

    def run(previous):
        while True:
            index = state["next"]
            if previous is not None and (error := _refusal(previous)) is not None:
                finished(index - 1, error)
                return
            if index == len(steps):
                finished(index, None)
                return
            try:
                future = steps[index]()
            except Exception as error:  # noqa: BLE001 - stop where the request could not be built
                finished(index, error)
                return
            state["next"] = index + 1
            future.add_done_callback(accepted)
            with lock:
                previous, state["done"] = state["done"], None
                if previous is None:
                    state["busy"] = False
                    return

    run(None)


def queued_in_order(steps) -> Future:
    """send_in_order() as a Future of how many steps TDLib accepted."""
    done = Future()
    send_in_order(steps, lambda count, error: done.set_result(count) if error is None else done.set_exception(error))
    return done
