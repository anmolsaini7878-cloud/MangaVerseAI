"""Pages of plain prose (a novel): is every sentence of the page there? (26 Dec)

A small model told such a page in its own words and left out the sentence the
scene turned on; its list of the page's lines did not have it either, so no
check could see it. A printed page of prose is read almost without fault by the
local OCR, so its sentences can be compared one by one. A sentence that is
missing is translated and told in its place (story_service); nothing is
written new. English pages only: the other scripts are not read well enough
to be a judge."""
from __future__ import annotations

import re
from typing import Any

from .spoken_language import _ENGLISH, _latin_runs  # noqa: F401 - one list of little words
from . import title_lines as tl

MIN_LETTERS = 300      # a page of prose; a comic page has fewer, in short lines
MIN_LINE = 32          # letters per printed line, on average (speech bubbles: 8 to 20)
MIN_LITTLE = 0.2       # share of little words; OCR of a drawing has next to none
FEW = 1 / 3            # more missing than this: told in other words, not forgotten

NOTE = (" This page is prose. List EVERY sentence of it in \"dialogue\" in its order, the storyteller's sentences too "
        "(type \"narration\"), and tell all of them in \"narration\" and \"script\" with the words of their "
        "translations: none left out, none shortened, none told twice.")

_NAME = r"\s*\(([A-Z][\w'’. -]{0,30})\)"
# a quotation, or a thought in brackets, with the name that some books print after it
_QUOTE = re.compile(r"[“\"]([^“”\"]+)[”\"](?:" + _NAME + r")?|(\([^()]{12,}\))" + _NAME)


def is_prose(ocr_text: str) -> bool:
    lines = [ln for ln in (ocr_text or "").splitlines() if sum(c.isalpha() for c in ln) >= 3]
    letters = sum(c.isalpha() for ln in lines for c in ln)
    if letters < MIN_LETTERS or letters < MIN_LINE * len(lines):
        return False
    latin = sum(c.isascii() and c.isalpha() for ln in lines for c in ln)
    ws = tl.words(ocr_text)
    return latin >= 0.95 * letters and sum(w in _ENGLISH for w in ws) >= MIN_LITTLE * len(ws)


def sentences(ocr_text: str) -> list[tuple[str, str | None]]:
    """(sentence, the name a "(Name)" after it gives) in the order of the page."""
    text = re.sub(r"\s*\n\s*", " ", ocr_text or "")
    out: list[tuple[str, str | None]] = []

    def add(s: str, who: str | None = None) -> None:
        if len([w for w in tl.words(s) if not w.isdigit()]) >= 4:
            out.append((s.strip(), who))

    done = 0
    for m in _QUOTE.finditer(text):
        for s in re.split(r"(?<=[.!?…])\s+", text[done:m.start()]):
            add(s)
        add(m.group(1) or m.group(3), m.group(2) or m.group(4))
        done = m.end()
    for s in re.split(r"(?<=[.!?…])\s+", text[done:]):
        add(s)
    return out


def _grams(text: str) -> set[str]:
    t = "".join(c for c in text.casefold() if c.isalnum())
    return {t[i:i + 5] for i in range(len(t) - 4)}


def missing(ocr_text: str, data: dict[str, Any]) -> tuple[list[tuple[int, str, str | None]], int]:
    """Sentences of the page that no listed line holds, each with the place in
    "dialogue" where it belongs, and how many sentences the page has."""
    rows = sentences(ocr_text)
    listed = [_grams(str(d.get("text") or "")) if isinstance(d, dict) else set() for d in data.get("dialogue") or []]
    everything = set().union(*listed) if listed else set()
    out, place = [], 0
    for s, who in rows:
        g = _grams(s)
        if not g or len(g & everything) >= 0.5 * len(g):
            best = max(range(len(listed)), key=lambda i: len(g & listed[i]), default=None) if g else None
            if best is not None and best + 1 > place:
                place = best + 1
        else:
            out.append((place, s, who))
    return out, len(rows)


def add_missing(ocr_text: str, data: dict[str, Any], lang: str) -> int:
    """Put forgotten sentences into the list of lines, still to be translated.
    Many missing ones mean that the page was told in other words: then nothing
    is added (it would be heard twice) and the reader is told."""
    if not is_prose(ocr_text) or not isinstance(data.get("dialogue"), list):
        return 0
    lost, n = missing(ocr_text, data)
    if not lost:
        return 0
    if len(lost) > max(1, FEW * n):
        unc = data.get("uncertain") if isinstance(data.get("uncertain"), list) else []
        data["uncertain"] = [*unc, f"May be shortened: {len(lost)} of {n} sentences of this page are told in other words, "
                                   "so MangaVerse could not check that each of them is there."]
        return 0
    for place, s, who in reversed(lost):
        data["dialogue"].insert(place, {"speaker": who, "text": s, "translation": s, "type": "spoken" if who else "narration",
                                        "panel": None, "from_page": True})
    return len(lost)
