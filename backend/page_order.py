"""Reading order INSIDE a comic page, from the page itself (R5 part 2).

What is measured (never the language or country of the book):
- panels: recursive cut along gutters (plain bands of page background); the
  panels are read top row first, and inside a row right-to-left for an RTL
  book, left-to-right otherwise; a webtoon strip is simply read top to bottom;
- text blocks: OCR boxes (or rebuilt CJK bubbles); each is placed in the panel
  that contains it and read inside its panel by the same gap rule;
- what each block is, from its surroundings on the page:
    dialogue  — text inside an enclosed, rounded light area (a speech bubble);
    thought   — a bubble whose text is wrapped in parentheses (the usual
                lettering convention); cloud-shaped bubbles are not guessed;
    caption   — text inside an enclosed rectangular box (narration box);
    narration — sentence text on open background (webtoon/novel narration);
    sfx       — large lettering on artwork, not enclosed, low OCR confidence;
    background— small text drawn inside the art (signs, labels);
    unknown   — not enough evidence. Nothing is forced into a category.
- confidence: every block and the page order carry a 0..1 confidence, and
  every place where the order had to be decided without a clear gap is listed
  in ``uncertain``. No speaker is ever assigned here.

Pure numpy/Pillow on a downscaled copy; nothing leaves the computer.
"""
from __future__ import annotations

import re

from collections import deque
from typing import Any

import numpy as np
from PIL import Image

from .content_classifier import _art_fraction, _background, _gutters, _grey

WORK = 540  # analysis width (px)
KINDS = ("dialogue", "thought", "caption", "narration", "sfx", "background", "unknown")


# ------------------------------------------------------------------ panels
def _close_gaps(ok: np.ndarray, max_gap: int) -> np.ndarray:
    """A gutter on a real scan is not always perfectly clean: a row or two of
    JPEG/scan noise inside it broke the run (measured on a real Japanese raw,
    2026-12-14: gutters ~8 rows wide at analysis size, interrupted after 2-4
    rows, so no gutter was ever found). Short breaks BETWEEN gutter lines are
    bridged; a break at either end, or a longer one, is left as it is, so
    artwork is never turned into a gutter by this step alone."""
    out = ok.copy()
    idx = np.flatnonzero(ok)
    for a, b in zip(idx[:-1], idx[1:]):
        if 1 < b - a <= max_gap + 1:
            out[a + 1:b] = True
    return out


def _gutter_spans(ok: np.ndarray, pure: np.ndarray, min_run: int, gap: int) -> list[tuple[int, int]]:
    """Content spans between gutters. A gutter is a run of gutter lines at
    least ``min_run`` long (short noisy breaks bridged), or a thinner run whose
    lines are ALL perfectly clean from end to end: real pages often use thin
    gutters between columns (measured: ~5 px on a 2828 px wide raw, 1 line at
    analysis size)."""
    closed = _close_gaps(ok, gap)
    gutter = np.zeros(len(closed), dtype=bool)
    i, n = 0, len(closed)
    while i < n:
        if not closed[i]:
            i += 1
            continue
        j = i
        while j < n and closed[j]:
            j += 1
        if j - i >= min_run or bool(pure[i:j].all()):
            gutter[i:j] = True
        i = j
    spans, start = [], None
    for k in range(n):
        if gutter[k]:
            if start is not None:
                spans.append((start, k))
                start = None
        elif start is None:
            start = k
    if start is not None:
        spans.append((start, n))
    return spans


def _framed(sub: np.ndarray, bg: int, on_page_edge: tuple[bool, bool, bool, bool] = (False,) * 4) -> bool:
    """A panel drawn with a border: a near-continuous dark line along each
    edge (top, bottom, left, right) that is not on the page edge, with at
    least two drawn edges (a bleed panel has no line where it runs off the
    page). Text on open paper never draws such lines."""
    h, w = sub.shape
    if h < 12 or w < 12:
        return False
    far = np.abs(sub.astype(np.int16) - bg) > 80
    k = 3
    edges = (far[:k, :].any(axis=0).mean(), far[-k:, :].any(axis=0).mean(),
             far[:, :k].any(axis=1).mean(), far[:, -k:].any(axis=1).mean())
    drawn = [e >= 0.9 for e in edges]
    return sum(drawn) >= 2 and all(d or o for d, o in zip(drawn, on_page_edge))


def _shared_line(g: np.ndarray, bg: int) -> int | None:
    """Two panels side by side with one drawn line between them and no gutter
    (28 Dec, a real Japanese raw: the left panel's words came before the end of
    the right panel's). The line is thin and unbroken from the very top to the
    very bottom; a door or a post in the artwork hardly ever is."""
    h, w = g.shape
    if h < 40 or w < 80:
        return None
    far = np.abs(g.astype(np.int16) - bg) > 80
    # a scan is seldom quite upright: the line may wander by one pixel
    near = far.copy()
    near[:, 1:] |= far[:, :-1]
    near[:, :-1] |= far[:, 1:]
    full = near.mean(axis=0) >= 0.985
    side = max(20, round(w * 0.15))
    best = None
    x = side
    while x < w - side:
        if not full[x]:
            x += 1
            continue
        end = x
        while end < w and full[end]:
            end += 1
        # thin: a dark area (night, a black panel) is no line
        if end - x <= 6 and end < w - side:
            mid = (x + end) // 2
            left, right = far[:, max(0, x - 6):x].mean(), far[:, end:end + 6].mean()
            if min(left, right) < 0.5 and (best is None or abs(mid - w / 2) < abs(best - w / 2)):
                best = mid
        x = end
    return best


def _cut(g: np.ndarray, bg: int, rtl: bool, y0: int, x0: int, depth: int, out: list,
         lined: bool = False) -> None:
    # Trim the region to its content first, so its ends are the outermost
    # panel borders (page margins would hide a border crossing a blank row).
    content = np.abs(g.astype(np.int16) - bg) > 28
    ys, xs = np.flatnonzero(content.any(axis=1)), np.flatnonzero(content.any(axis=0))
    if not len(ys) or not len(xs):
        return
    g = g[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
    y0, x0 = y0 + int(ys[0]), x0 + int(xs[0])
    h, w = g.shape
    near = np.abs(g.astype(np.int16) - bg) <= 28
    # A gutter is background along the line AND at both of its ends: a blank
    # row inside a bordered panel is crossed by the panel's own border lines.
    kx, ky = max(2, round(w * 0.02)), max(2, round(h * 0.02))
    rows = (near.mean(axis=1) >= 0.97) & near[:, :kx].all(axis=1) & near[:, -kx:].all(axis=1)
    cols = (near.mean(axis=0) >= 0.97) & near[:ky, :].all(axis=0) & near[-ky:, :].all(axis=0)
    min_run = max(4, round(min(h, w) * 0.012))
    gap = max(2, round(min(h, w) * 0.005))
    rows_pure = (near.mean(axis=1) >= 0.999) & near[:, :kx].all(axis=1) & near[:, -kx:].all(axis=1)
    cols_pure = (near.mean(axis=0) >= 0.999) & near[:ky, :].all(axis=0) & near[-ky:, :].all(axis=0)
    rspans = _gutter_spans(rows, rows_pure, min_run, gap)
    cspans = _gutter_spans(cols, cols_pure, min_run, gap)
    if depth < 5 and len(rspans) > 1:
        for a, b in rspans:
            _cut(g[a:b], bg, rtl, y0 + a, x0, depth + 1, out, lined)
        return
    if depth < 5 and len(cspans) > 1:
        for a, b in (reversed(cspans) if rtl else cspans):
            _cut(g[:, a:b], bg, rtl, y0, x0 + a, depth + 1, out, lined)
        return
    if depth < 5 and rspans and cspans:
        (a, b), (c, d) = rspans[0], cspans[0]
        if (b - a) < h - 2 or (d - c) < w - 2:
            _cut(g[a:b, c:d], bg, rtl, y0 + a, x0 + c, depth + 1, out, lined)
            return
    line = _shared_line(g, bg) if depth < 5 else None
    if line is not None:
        for a, b in (((line, w), (0, line)) if rtl else ((0, line), (line, w))):
            _cut(g[:, a:b], bg, rtl, y0, x0 + a, depth + 1, out, True)
        return
    out.append((x0, y0, x0 + w, y0 + h, lined))


def panels(img: Image.Image, rtl: bool) -> list[tuple[int, int, int, int]]:
    """Panel boxes (l, t, r, b) in IMAGE pixels, in reading order. A page with
    no gutters gives one box: the whole content area."""
    g = _grey(img, WORK)
    bg = _background(g)
    raw: list[tuple[int, int, int, int, bool]] = []  # the last: cut at a drawn line, so a panel for certain
    _cut(g, bg, rtl, 0, 0, 0, raw)
    s = img.width / g.shape[1]
    page_area = g.shape[0] * g.shape[1]
    # A panel holds artwork (filled/shaded areas); a block of text with blank
    # lines around it (a novel paragraph, a caption on open paper) is not one.
    H, W = g.shape

    def edge(p: tuple[int, ...]) -> tuple[bool, bool, bool, bool]:  # top, bottom, left, right
        return p[1] <= 2, p[3] >= H - 2, p[0] <= 2, p[2] >= W - 2

    keep = [p for p in raw if (p[2] - p[0]) * (p[3] - p[1]) >= 0.01 * page_area
            and (p[4] or _art_fraction(g[p[1]:p[3], p[0]:p[2]], bg) >= 0.04
                 or _framed(g[p[1]:p[3], p[0]:p[2]], bg, edge(p)))]
    # Between panels that are certain, a light one (a caption stuck out through
    # its border) counts too: dropped, its words went to a neighbouring panel.
    if len(keep) >= 2:
        keep = [p for p in raw if p in keep or
                ((p[2] - p[0]) >= 0.4 * W and (p[3] - p[1]) >= 0.08 * H and any(q[1] >= p[3] for q in keep)
                 and any(q[3] <= p[1] for q in keep))]
    return [(round(l * s), round(t * s), round(r * s), round(b * s)) for l, t, r, b, _ in keep] or \
        [(0, 0, img.width, img.height)]


# -------------------------------------------------------------- ordering
def _runs(boxes: list[dict], lo: str, hi: str) -> list[list[dict]]:
    runs: list[list[dict]] = []
    end = 0
    for bx in sorted(boxes, key=lambda x: x[lo]):
        if runs and bx[lo] < end:
            runs[-1].append(bx)
            end = max(end, bx[hi])
        else:
            runs.append([bx])
            end = bx[hi]
    return runs


def _order_in_panel(boxes: list[dict], rtl: bool, guesses: list[dict]) -> list[dict]:
    """Gap-based cut (bands top to bottom, then columns by direction). Where
    boxes overlap on both axes the order is top-then-side and that spot is
    recorded as a guess."""
    if len(boxes) <= 1:
        return list(boxes)
    bands = _runs(boxes, "t", "b")
    if len(bands) > 1:
        return [x for band in bands for x in _order_in_panel(band, rtl, guesses)]
    cols = _runs(boxes, "l", "r")
    if len(cols) > 1:
        if rtl:
            cols.reverse()
        return [x for col in cols for x in _order_in_panel(col, rtl, guesses)]
    out = sorted(boxes, key=lambda x: (x["t"], -x["r"] if rtl else x["l"]))
    guesses.append({"ids": [b["id"] for b in out], "why": "these text blocks overlap; read top to bottom"})
    return out


def _overlap(a: dict, p: tuple[int, int, int, int]) -> float:
    w = max(0, min(a["r"], p[2]) - max(a["l"], p[0]))
    h = max(0, min(a["b"], p[3]) - max(a["t"], p[1]))
    area = max(1, (a["r"] - a["l"]) * (a["b"] - a["t"]))
    return w * h / area


# ------------------------------------------------------------ block kinds
def _enclosure(light: np.ndarray, box: tuple[int, int, int, int], limit: int) -> tuple[bool, float]:  # noqa: C901
    """Flood the light area around a text box (text itself counts as light).
    Enclosed if it stays inside the page and below ``limit`` cells; returns
    (enclosed, fill ratio of its bounding box: ~0.79 ellipse, ~1.0 rectangle).

    The answer depends only on the flooded region (does it touch the page edge,
    is it larger than ``limit``, its size and bounding box), not on the order
    cells are visited, so this walks flat byte arrays with a plain stack: same
    results as the original queue-based version (checked by
    tests/test_page_order_speed.py), several times faster."""
    h, w = light.shape
    l, t, r, b = box
    m = light.copy()
    m[max(0, t):min(h, b), max(0, l):min(w, r)] = True
    sy, sx = min(h - 1, max(0, (t + b) // 2)), min(w - 1, max(0, (l + r) // 2))
    if not m[sy, sx]:
        return False, 0.0
    cells = bytearray(np.ascontiguousarray(m, dtype=np.uint8).tobytes())  # 1 = light, 0 = dark/seen
    start = sy * w + sx
    cells[start] = 0
    stack = [start]
    pop, push = stack.pop, stack.append
    n = 0
    last_row = (h - 1) * w
    y0, y1, x0, x1 = sy, sy, sx, sx
    while stack:
        i = pop()
        n += 1
        if n > limit:
            return False, 0.0
        y, x = divmod(i, w)
        if y == 0 or i >= last_row or x == 0 or x == w - 1:
            return False, 0.0
        if y < y0:
            y0 = y
        elif y > y1:
            y1 = y
        if x < x0:
            x0 = x
        elif x > x1:
            x1 = x
        for j in (i + w, i - w, i + 1, i - 1):
            if cells[j]:
                cells[j] = 0
                push(j)
    bbox = (y1 - y0 + 1) * (x1 - x0 + 1)
    return True, n / max(1, bbox)


_SPEECH = re.compile(r"[\n.,?;:…、。，．？；：]")  # said, not heard: a drawn sound is one line without these


def _paper_around(light: np.ndarray, box: tuple[int, int, int, int]) -> float:
    """How much of the narrow frame around a text box is light. (``_enclosure`` counts
    the text itself as light: lettering straight on dark art is its own "box".)"""
    h, w = light.shape
    l, t, r, b = max(0, box[0]), max(0, box[1]), min(w, box[2]), min(h, box[3])
    x0, y0, x1, y1 = max(0, l - 2), max(0, t - 2), min(w, r + 2), min(h, b + 2)
    cells = (x1 - x0) * (y1 - y0) - (r - l) * (b - t)
    return float(light[y0:y1, x0:x1].sum() - light[t:b, l:r].sum()) / cells if cells > 0 else 1.0


def _kind(bx: dict, light: np.ndarray, scale: float, page_cells: int, text_h: float) -> tuple[str, float, str]:
    text = bx["text"].strip()
    small = (round(bx["l"] / scale), round(bx["t"] / scale), round(bx["r"] / scale) + 1, round(bx["b"] / scale) + 1)
    # A bubble or caption box hugs its text: at most ~10x the text's area.
    # A larger enclosed light area is a panel's open background.
    text_cells = max(1, (small[2] - small[0]) * (small[3] - small[1]))
    enclosed, fill = _enclosure(light, small, min(int(page_cells * 0.25), 10 * text_cells))
    glyph = bx.get("glyph", 0) or (bx["b"] - bx["t"]) / max(1, text.count("\n") + 1)
    conf = bx.get("confidence")
    paren = (text[:1] in "(（" and text[-1:] in ")）")
    sentence = len(text.split()) >= 4 or len(text) >= 12
    letters = sum(ch.isalpha() for ch in text)
    if letters < 2 or (conf is not None and conf < 50 and not (glyph > 2.2 * text_h and len(text) <= 12)):
        # Fragments and low-confidence OCR (often artwork or screentone read
        # as letters): not labelled, so nothing is built on a misreading.
        return "unknown", 0.2, "the OCR is unsure of this text"
    if glyph > 2.2 * text_h and (conf is None or conf < 70) and len(text) <= 12:
        return "sfx", 0.6, "large lettering on the artwork, unlike the dialogue text"
    if glyph > 1.6 * text_h and len(text) <= 12 and not sentence and not _SPEECH.search(text) and (not enclosed or _paper_around(light, small) < 0.3):
        # Read clearly (the line reader does), so the OCR's doubt no longer tells it.
        return "sfx", 0.6, "short, larger lettering on the open artwork"
    if enclosed:
        if fill >= 0.9:
            return "caption", 0.7, "text in an enclosed rectangular box"
        if fill >= 0.55:
            if paren:
                return "thought", 0.6, "bubble text in parentheses (thought lettering)"
            return "dialogue", 0.75, "text in an enclosed rounded bubble"
        return "unknown", 0.3, "enclosed area of irregular shape (could be a cloud bubble or art)"
    if sentence and (conf is None or conf >= 70):
        return "narration", 0.5, "sentence text on open background"
    if len(text) <= 12:
        return "background", 0.4, "short text inside the art"
    return "unknown", 0.3, "not enough evidence"


# ------------------------------------------------------------------ main
def analyze(img: Image.Image, boxes: list[dict], rtl: bool, webtoon: bool = False) -> dict[str, Any]:
    """Order ``boxes`` ({l,t,r,b,text[,confidence,glyph]} in image pixels) on
    the page ``img``. Returns blocks in reading order with panel index, kind
    and confidences, the page text, an overall order confidence and the
    uncertain spots."""
    boxes = [dict(b, id=i) for i, b in enumerate(boxes) if str(b.get("text", "")).strip()]
    if not boxes:
        return {"blocks": [], "text": "", "order_confidence": 0.0, "method": "none", "panels": 0,
                "uncertain": [], "direction": "rtl" if rtl else "ltr"}
    pan = panels(img, rtl and not webtoon)
    guesses: list[dict] = []
    if webtoon:
        # One strip read top to bottom: panels are stacked; sideways cuts
        # inside a panel still follow the book's direction.
        pan = sorted(pan, key=lambda p: (p[1], p[0]))
    owner: dict[int, int | None] = {}
    for b in boxes:
        best, share = None, 0.0
        for k, p in enumerate(pan):
            o = _overlap(b, p)
            if o > share:
                best, share = k, o
        owner[b["id"]] = best if share >= 0.5 else None
    assigned = sum(1 for v in owner.values() if v is not None)
    ordered: list[dict] = []
    if len(pan) >= 2 and assigned >= 0.6 * len(boxes):
        method = "panels"
        groups: dict[int, list[dict]] = {k: [] for k in range(len(pan))}
        loose = [b for b in boxes if owner[b["id"]] is None]
        for b in boxes:
            if owner[b["id"]] is not None:
                groups[owner[b["id"]]].append(b)
        for b in loose:  # text across a gutter: with the nearest panel, flagged
            cy, cx = (b["t"] + b["b"]) / 2, (b["l"] + b["r"]) / 2
            k = min(range(len(pan)), key=lambda i: abs((pan[i][1] + pan[i][3]) / 2 - cy) + abs((pan[i][0] + pan[i][2]) / 2 - cx))
            groups[k].append(b)
            owner[b["id"]] = k
            guesses.append({"ids": [b["id"]], "why": "this text crosses a panel border; read with the nearest panel"})
        for k in range(len(pan)):
            ordered += _order_in_panel(groups[k], rtl, guesses)
        base = 0.9
    else:
        method = "text-gaps"
        ordered = _order_in_panel(boxes, rtl, guesses)
        base = 0.7 if len(boxes) > 1 else 0.9
    guessed = {i for gq in guesses for i in gq["ids"]}
    order_conf = round(max(0.2, base - 0.5 * len(guessed) / len(boxes)), 2)

    g = _grey(img, WORK)
    bg = _background(g)
    light = (g >= 200) if bg >= 128 else (g <= 60)
    scale = img.width / g.shape[1]
    heights = sorted((b["b"] - b["t"]) / max(1, b["text"].count("\n") + 1) for b in boxes)
    text_h = heights[len(heights) // 2]
    blocks = []
    for n, b in enumerate(ordered):
        kind, kconf, why = _kind(b, light, scale, g.shape[0] * g.shape[1], text_h)
        blocks.append({"order": n + 1, "text": b["text"], "box": [b["l"], b["t"], b["r"], b["b"]],
                       "panel": owner.get(b["id"]), "kind": kind, "kind_confidence": kconf, "kind_reason": why,
                       "confidence": None if b.get("confidence") is None else round(float(b["confidence"]), 1),
                       "order_confidence": 0.4 if b["id"] in guessed else order_conf, "speaker": None})
    id_to_order = {b["id"]: n + 1 for n, b in enumerate(ordered)}
    uncertain = [{"blocks": sorted(id_to_order[i] for i in gq["ids"]), "why": gq["why"]} for gq in guesses]
    return {"blocks": blocks, "text": "\n\n".join(b["text"] for b in blocks), "order_confidence": order_conf,
            "method": method, "panels": len(pan), "uncertain": uncertain, "direction": "rtl" if rtl else "ltr",
            "continues": continues_hint(blocks)}


_END = re.compile(r"[.!?。！？…」』）)\"'”’~ー—-]\s*$")


def continues_hint(blocks: list[dict]) -> dict[str, Any] | None:
    """Cross-page continuity, from the text only: the last readable dialogue,
    caption or narration on the page ends without closing punctuation, so the
    sentence probably carries on over the page turn. A hint with its reason,
    never a merge; None when there is nothing to say."""
    for b in reversed(blocks):
        if b["kind"] in ("dialogue", "thought", "caption", "narration") and b["kind_confidence"] >= 0.5:
            t = b["text"].strip()
            if len(t) >= 4 and not _END.search(t):
                return {"block": b["order"], "confidence": 0.5,
                        "why": "the last text on the page ends without closing punctuation"}
            return None
    return None
