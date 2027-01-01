"""Speech bubbles of a Japanese or Chinese page from whole-line readings (PP-OCR).

The recogniser gives one box per column or line. Boxes belong together when
they are written the same way (columns or lines), their letters are about the
same size, and they stand beside each other as the columns of one bubble do:
near enough and over a shared height. A drawn sound beside a bubble, or a bubble whose
columns only touch another's corner, therefore stays apart (measured 28 Dec:
joining by distance alone mixed two bubbles into one sentence on real pages).

Furigana (small kana beside or above the kanji they explain) is left out: the
kanji are read already. Nothing else is dropped here except readings the
recogniser itself is not sure of (``MIN_CONFIDENCE``).
"""
from __future__ import annotations

import copy
import re
from typing import Any

MIN_CONFIDENCE = 50.0
SAME_SIZE = 1.7        # letters of one bubble: at most this much bigger than each other
NEAR = 1.0             # gap between two columns/lines, in letters
_KANA = re.compile(r"[\u3040-\u30ffー・]+")
_KANJI = re.compile(r"[\u3400-\u9fff々]")
_LETTER = re.compile(r"\w")


class _Line:
    __slots__ = ("w", "l", "t", "r", "b", "way", "size", "text")

    def __init__(self, w: Any) -> None:
        self.w, self.l, self.t, self.r, self.b = w, w.left, w.top, w.left + w.width, w.top + w.height
        self.text = w.text.strip()
        self.way = "v" if w.height > 1.3 * w.width else "h" if w.width > 1.3 * w.height else ""
        self.size = min(w.width, w.height)


def _shared(a0: float, a1: float, b0: float, b1: float) -> float:
    """Shared stretch of two spans, as a share of the shorter one."""
    return (min(a1, b1) - max(a0, b0)) / max(1.0, min(a1 - a0, b1 - b0))


def furigana(small: _Line, big: _Line) -> bool:
    if small is big or not _KANA.fullmatch(re.sub(r"\W", "", small.text) or "-") or not _KANJI.search(big.text):
        return False
    if small.size > 0.68 * big.size:
        return False
    near = 0.45 * big.size
    if big.way != "h" and small.way != "h":  # beside a column: on its right
        return _shared(small.t, small.b, big.t, big.b) > 0.6 and -near < small.l - big.r < near
    if big.way != "v" and small.way != "v":  # above a line
        return _shared(small.l, small.r, big.l, big.r) > 0.6 and -near < big.t - small.b < near
    return False


def _joined(a: _Line, b: _Line) -> bool:
    if a.way and b.way and a.way != b.way:
        return False
    lo, hi = sorted((max(1, a.size), max(1, b.size)))
    if hi > SAME_SIZE * lo:
        return False
    beside = max(a.l, b.l) - min(a.r, b.r)
    under = max(a.t, b.t) - min(a.b, b.b)
    way = a.way or b.way
    if way != "h":
        if beside < NEAR * lo and _shared(a.t, a.b, b.t, b.b) >= 0.3:
            return True
        if way and under < 0.8 * lo and _shared(a.l, a.r, b.l, b.r) >= 0.6:  # one column in two pieces
            return True
    if way != "v":
        if under < NEAR * lo and _shared(a.l, a.r, b.l, b.r) >= 0.3:
            return True
        if way and beside < 0.8 * lo and _shared(a.t, a.b, b.t, b.b) >= 0.6:
            return True
    return False


def _rows(lines: list[_Line], way: str) -> list[_Line]:
    """Columns right to left (each from the top), or lines from the top (each from the left)."""
    mid = (lambda x: -(x.l + x.r) / 2) if way == "v" else (lambda x: (x.t + x.b) / 2)
    along = (lambda x: x.t) if way == "v" else (lambda x: x.l)
    rows: list[list[_Line]] = []
    for x in sorted(lines, key=mid):
        for row in rows:
            if abs(mid(x) - mid(row[0])) < 0.5 * min(x.size, row[0].size):
                row.append(x)
                break
        else:
            rows.append([x])
    return [x for row in rows for x in sorted(row, key=along)]


def _gutter(a: _Line, b: _Line) -> tuple[float, float] | None:
    """The gap between two lines printed on one row, from left to right."""
    if a.way == "v" or b.way == "v" or max(a.size, b.size) > SAME_SIZE * min(a.size, b.size) or _shared(a.t, a.b, b.t, b.b) < 0.6:
        return None
    return (a.r, b.l) if a.r <= b.l else (b.r, a.l) if b.r <= a.l else None


def _next_bubble(a: _Line, b: _Line, lines: list[_Line]) -> bool:
    """Two pieces on one row: the row above or below them has a clear gap at the
    same place, so these are two bubbles side by side, not one broken line."""
    def next_row(x: _Line) -> list[_Line]:
        return [y for y in lines if y is not a and y is not b and y.way != "v" and _shared(x.l, x.r, y.l, y.r) >= 0.3
                and 0 < abs(y.t + y.b - x.t - x.b) / 2 < 2 * max(x.size, y.size)]

    g = _gutter(a, b)
    if g is None:
        return False
    for c in next_row(a):
        for d in next_row(b):
            k = _gutter(c, d) if c is not d else None
            if k and k[1] - k[0] >= 0.8 * min(c.size, d.size) and min(g[1], k[1]) + a.size > max(g[0], k[0]):
                return True
    return False


def cut_apart(words: list[Any]) -> list[Any]:
    """A line found across two bubbles standing close side by side is cut between
    them: at least two rows near it have a clear gap there. (28 Dec: the words of
    both bubbles were read as one sentence.)"""
    lines = [_Line(w) for w in words if w.text.strip() and w.width > 0 and w.height > 0]
    pairs = []
    for i, a in enumerate(lines):
        for b in lines[i + 1:]:
            g = _gutter(a, b)
            if g and 0.8 * min(a.size, b.size) <= g[1] - g[0] <= 4 * max(a.size, b.size):
                pairs.append((a, b, g))
    out = []
    for w in words:
        x = _Line(w)
        gaps = [(a.t, g) for a, b, g in pairs if x.way == "h" and min(a.size, x.size) * SAME_SIZE >= max(a.size, x.size)
                and x.l + 2 * x.size < g[0] and g[1] < x.r - 2 * x.size
                and 0.5 * x.size < abs(a.t + a.b - x.t - x.b) / 2 < 4 * x.size] if pairs else []
        lo, hi = max((g[0] for _t, g in gaps), default=0), min((g[1] for _t, g in gaps), default=0)
        rows: list[float] = []
        for t, _g in gaps:
            if all(abs(t - r) > 0.5 * x.size for r in rows):
                rows.append(t)
        at = _cut_at(w.text, w.width, (lo + hi) / 2 - x.l, (hi - lo) / 2 + 1.5 * x.size) if len(rows) >= 2 and lo < hi else 0
        if not at:
            out.append(w)
            continue
        mid = int((lo + hi) / 2)
        for text, left, right in ((w.text[:at], x.l, mid), (w.text[at:], mid, x.r)):
            part = copy.copy(w)
            part.text, part.left, part.width = text.strip(), left, right - left
            out.append(part)
    return out


def join_lines(lines: list[str]) -> str:
    """Japanese and Chinese lines follow each other without a space; two lines of
    Latin letters in such a bubble do not ("WAIT FOR" + "ME" was read "WAIT FORME")."""
    out = ""
    for ln in lines:
        out += (" " if re.search(r"[A-Za-zÀ-ɏ0-9][.,!?'\"]*$", out) and re.match(r"['\"]?[A-Za-zÀ-ɏ]", ln) else "") + ln
    return out


def _cut_at(text: str, width: float, x: float, off: float) -> int:
    """Where the text is cut for a gap at ``x``: between two words, or two letters
    of a script without spaces. 0 = no such place near it."""
    step = width / max(1, len(text))
    places = [i for i in range(1, len(text)) if text[i] == " " or (_KANJI.match(text[i]) or _KANA.match(text[i]))]
    best = min(places, key=lambda i: abs(i * step - x), default=0)
    return best if best and abs(best * step - x) <= off else 0


def bubbles(words: list[Any]) -> list[dict[str, Any]]:
    """[{l,t,r,b,text,words,vertical,confidence,glyph}] of the page's bubbles, in no particular order."""
    lines = [_Line(w) for w in words if w.text.strip() and w.width > 0 and w.height > 0
             and w.confidence >= MIN_CONFIDENCE and _LETTER.search(w.text + ("x" if w.confidence >= 85 else ""))]
    lines = [x for x in lines if not any(furigana(x, y) for y in lines)]
    parent = list(range(len(lines)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a in range(len(lines)):
        for b in range(a + 1, len(lines)):
            if _joined(lines[a], lines[b]) and not _next_bubble(lines[a], lines[b], lines):
                parent[find(a)] = find(b)
    groups: dict[int, list[_Line]] = {}
    for k, x in enumerate(lines):
        groups.setdefault(find(k), []).append(x)
    out = []
    for g in groups.values():
        tall, wide = sum(x.way == "v" for x in g), sum(x.way == "h" for x in g)
        way = "v" if tall > wide else "h" if wide > tall else ("v" if len(g) == 1 and g[0].b - g[0].t > g[0].r - g[0].l else "h")
        sizes = sorted(x.size for x in g)
        out.append({"l": min(x.l for x in g), "t": min(x.t for x in g), "r": max(x.r for x in g), "b": max(x.b for x in g),
                    "text": join_lines([x.text for x in _rows(g, way)]), "words": [x.w for x in _rows(g, way)], "vertical": way == "v",
                    "confidence": sum(x.w.confidence for x in g) / len(g), "glyph": sizes[len(sizes) // 2]})
    return out
