"""What an edited text keeps of the formatting it had."""

from __future__ import annotations

from bisect import bisect_left
from difflib import SequenceMatcher
from os.path import commonprefix
import re

from .long_text import units_table

_WORDS = re.compile(r"\w+|\s+|[^\w\s]+")
# These stand for the very words they cover, so they go when one changes.
_EXACT = frozenset({"textEntityTypeMentionName", "textEntityTypeCustomEmoji", "textEntityTypeDateTime"})


def _segments(old, new):
    """The edit as (same, old start, old end, new start, new end) pieces."""
    words, others = _WORDS.findall(old), _WORDS.findall(new)
    o = n = 0
    for _, a, b, c, d in SequenceMatcher(None, words, others).get_opcodes():
        before, after = "".join(words[a:b]), "".join(others[c:d])
        head = len(commonprefix([before, after]))
        tail = len(commonprefix([before[head:][::-1], after[head:][::-1]]))
        for same, left, right in ((True, head, head), (False, len(before) - head - tail, len(after) - head - tail),
                                  (True, tail, tail)):
            if left or right:
                yield same, o, o + left, n, n + right
            o, n = o + left, n + right


def kept_entities(old: str, new: str, entities) -> list[dict]:
    """The *entities* of *old* (TDLib's, offsets in UTF-16 units) where they
    belong in *new*.

    One follows its words wherever they moved and takes in what was typed
    inside it, not what was typed next to it. It goes when most of its words
    did; a mention, as soon as one of them changed.
    """
    table, new_table = units_table(old), units_table(new)
    segments = list(_segments(old, new))
    kept = []
    for entity in entities:
        begin = bisect_left(table, entity["offset"])
        end = bisect_left(table, entity["offset"] + entity["length"])
        survived, start, stop = 0, None, 0
        for same, o1, o2, n1, n2 in segments:
            if o2 <= begin or o1 >= end:
                continue
            if same:
                first, last = max(o1, begin), min(o2, end)
                survived += last - first
                n1, n2 = n1 + first - o1, n1 + last - o1
            elif o1 < begin or o2 > end:
                continue  # Replaced together with words outside the entity.
            start, stop = n1 if start is None else start, n2
        if not survived or start >= stop:
            continue
        length = stop - start
        if (entity.get("type") or {}).get("@type") in _EXACT:
            fits = survived == end - begin == length
        else:
            fits = 2 * survived >= min(end - begin, length)
        if fits:
            kept.append(dict(entity, offset=new_table[start], length=new_table[stop] - new_table[start]))
    return kept
