"""Which lines of a text are titles, headings or metadata (26 Dec).

A name such as "Some Title - 006 The Something" may rightly come back from a
translation unchanged; a sentence of the story may not. The decision rests only
on where a line comes from and how it is built - never on a particular book,
file name or chapter.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

MAX_CHARS = 160
_WORD = re.compile(r"[^\W_]+(?:['’.][^\W_]+)*")
_END = re.compile(r"[.!?…。！？]+[\"'”’»」』)\]]*\s*$")
# Small words that stay in small letters inside a title (en, es and names).
_SMALL = frozenset("a an and as at but by for from in into nor of on or the to vs with de del la las el los y e en von van da di no".split())
_SPEECH = frozenset("i me my you your we us he she it they him her them i'm i'll i've i'd you're he's she's it's we're they're don't can't".split())
_QUOTES = "\"“”«»「」『』"


def words(text: str) -> list[str]:
    return [w.casefold().replace("’", "'") for w in _WORD.findall(text or "")]


def _plain_words(text: str) -> list[str]:
    """Words written small although a title would write them large."""
    return [w for w in _WORD.findall(text) if w[0].islower() and w.casefold() not in _SMALL]


def _sentence(text: str) -> bool:
    """Built like a sentence of the story (also when a site marks it as a heading)."""
    return (len(text) > MAX_CHARS or any(q in text for q in _QUOTES)
            or bool(_END.search(text)) and len(_plain_words(text)) >= 2)


def _part_of(text: str, title: str) -> bool:
    """The whole line stands in a known title: "Chapter 5" in "Chapter 5: Name"."""
    a, b = words(text), words(title)
    if not a or not b:
        return False
    if a == b:
        return True
    if len(a) < 2:
        return False
    return any(b[i:i + len(a)] == a for i in range(len(b) - len(a) + 1))


def _built_like_a_label(text: str) -> bool:
    """A line nobody marked: only the clear forms count - a numbered title
    ("Vol. 3 Chapter 12 - Some Name") or a filled-in label ("Author: Some Name").
    Written all in capitals it may be a shout in a comic, so it does not count."""
    if _END.search(text) or "," in text or not any(c.islower() for c in text):
        return False
    ws = _WORD.findall(text)
    big = [w for w in ws if w[0].isupper()]
    if not big or len(ws) > 14 or _plain_words(text) or set(words(text)) & _SPEECH:
        return False
    return any(w[0].isdigit() for w in ws) or (":" in text and len(big) >= 3)


def is_title(text: str, *, marked: bool = False, known: Iterable[Any] = ()) -> bool:
    """``marked``: the page itself says this is a heading. ``known``: titles the
    app has for this text (book, section, author)."""
    t = (text or "").strip()
    if not t or _sentence(t):
        return False
    return marked or any(_part_of(t, str(k)) for k in known if k) or _built_like_a_label(t)


def kept_as_title(source: str, reply: str) -> bool:
    """Is ``reply`` the title itself, kept as it was (only punctuation or a small
    word may differ)? A title in letters the source language alone uses may also
    come back as a name in Latin letters."""
    a, b = words(source), words(reply)
    if not a or not b:
        return False
    if re.search(r"[A-Za-zÀ-ɏ]", source):
        return set(b) <= set(a) and len(b) * 2 >= len(a)
    return bool(re.search(r"[A-Za-zÀ-ɏ]", reply)) and len(reply) <= 40 + 4 * len(source) and not _sentence(reply)
