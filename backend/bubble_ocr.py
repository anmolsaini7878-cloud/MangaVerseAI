"""Speech-bubble OCR for comic pages (R5 part 2).

Tesseract's page layout analysis often drops text that sits inside a drawn
outline (a speech bubble or a bordered panel): on a clean test page it read
nothing from a bubble whose inside alone it reads perfectly. So on comic pages
the bubbles are found from the pixels and each one is read on its own, with
everything outside the bubble (including its outline) blanked to paper.

A bubble = a connected light region that
- does not touch the page edge (it is enclosed by an outline),
- is bubble-sized (0.15 %–9 % of the page),
- has text strokes inside (dark holes filling 2–45 % of its area).

Words already read well by the normal pass are kept; a bubble's own reading
replaces only words inside it that were missing or poorly read. Pure numpy +
Pillow (no native image libraries); nothing leaves the computer.
"""
from __future__ import annotations

from typing import Any

import numpy as np
from PIL import Image

from .content_classifier import _background

WORK = 900          # analysis width (px)
MIN_SHARE, MAX_SHARE = 0.0015, 0.09
# Only for a page on which nothing at all was read: a big balloon or caption
# field with a few words (29 Dec: one of 16 % of the page, with 2-3 words, was
# "no text" on 3 of 8 clean pages). Too wide for pages with other text, where
# such a region is usually a panel's open area; its words must be confident.
BIG_SHARE, BIG_INK = 0.40, 0.004


def sure_lettering(words: list[tuple[str, float]]) -> bool:
    """Lettering, not a drawing: a whole word read with confidence, and the rest
    not guesswork (art alone gave at most 58 in block mode, measured 20 Dec)."""
    return bool(words) and sum(c for _, c in words) / len(words) >= 60 and any(
        c >= 80 and (sum(x.isalnum() for x in w) >= 3 or any(ord(x) > 0x900 and x.isalnum() for x in w)) for w, c in words)


def _label_runs(mask: np.ndarray) -> tuple[list[list[tuple[int, int, int]]], list[bool]]:
    """Connected components (4-connectivity) of True cells via row runs.
    Returns runs per component [(row, x0, x1)] and whether it touches the edge."""
    h, w = mask.shape
    parent: list[int] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    runs: list[tuple[int, int, int]] = []
    prev: list[tuple[int, int, int]] = []  # (x0, x1, run index) in previous row
    for y in range(h):
        row = mask[y]
        d = np.diff(np.concatenate(([0], row.view(np.int8), [0])))
        starts, ends = np.flatnonzero(d == 1), np.flatnonzero(d == -1)
        cur = []
        j = 0
        for x0, x1 in zip(starts.tolist(), ends.tolist()):
            idx = len(runs)
            runs.append((y, x0, x1))
            parent.append(idx)
            while j < len(prev) and prev[j][1] <= x0:
                j += 1
            k = j
            while k < len(prev) and prev[k][0] < x1:
                ra, rb = find(idx), find(prev[k][2])
                if ra != rb:
                    parent[ra] = rb
                k += 1
            cur.append((x0, x1, idx))
        prev = cur
    comps: dict[int, list[tuple[int, int, int]]] = {}
    for i, r in enumerate(runs):
        comps.setdefault(find(i), []).append(r)
    out, edge = [], []
    for rs in comps.values():
        out.append(rs)
        edge.append(any(y in (0, h - 1) or x0 == 0 or x1 == w for y, x0, x1 in rs))
    return out, edge


def find_bubbles(img: Image.Image, big: bool = False, tailed: bool = False) -> list[dict[str, Any]]:
    """Enclosed light regions with text inside: [{box (image px), mask, area}].
    ``big``: also large ones with little text (see BIG_SHARE). ``tailed``: keep a
    bubble whose long tail spans over a face next to it (speaker_sheet.py)."""
    max_share, min_ink = (BIG_SHARE, BIG_INK) if big else (MAX_SHARE, 0.02)
    g0 = img.convert("L")
    scale = 1.0
    if g0.width > WORK:
        scale = g0.width / WORK
        g0 = g0.resize((WORK, max(1, round(g0.height / scale))), Image.BILINEAR)
    g = np.asarray(g0, dtype=np.int16)
    bg = _background(g)
    light = (g >= 200) if bg >= 128 else (g <= 55)
    dark = (g <= 110) if bg >= 128 else (g >= 150)
    h, w = g.shape
    page = h * w
    comps, edge = _label_runs(light)
    found = []
    for rs, touches in zip(comps, edge):
        if touches:
            continue
        area = sum(x1 - x0 for _, x0, x1 in rs)
        if not (MIN_SHARE * page <= area <= max_share * page):
            continue
        y0 = min(r[0] for r in rs); y1 = max(r[0] for r in rs) + 1
        x0 = min(r[1] for r in rs); x1 = max(r[2] for r in rs)
        m = np.zeros((y1 - y0, x1 - x0), dtype=bool)
        for y, a, b in rs:
            m[y - y0, a - x0:b - x0] = True
        # Fill the holes the text makes: span between first and last light
        # cell on each row AND each column (exact for convex bubbles).
        rows_f = np.zeros_like(m)
        for i in range(m.shape[0]):
            nz = np.flatnonzero(m[i])
            if len(nz):
                rows_f[i, nz[0]:nz[-1] + 1] = True
        cols_f = np.zeros_like(m)
        for j in range(m.shape[1]):
            nz = np.flatnonzero(m[:, j])
            if len(nz):
                cols_f[nz[0]:nz[-1] + 1, j] = True
        filled = rows_f & cols_f
        holes = filled & ~m & dark[y0:y1, x0:x1]
        share = holes.sum() / max(1, filled.sum())
        if not (min_ink <= share <= 0.45):
            continue
        found.append({"box": (round(x0 * scale), round(y0 * scale), round(x1 * scale), round(y1 * scale)),
                      "mask": filled, "mask_box": (x0, y0, x1, y1), "scale": scale, "area": int(filled.sum())})
    # A region holding another candidate is a panel's open area, not a bubble.
    def inside(a, b):
        return a["box"][0] >= b["box"][0] and a["box"][1] >= b["box"][1] and \
            a["box"][2] <= b["box"][2] and a["box"][3] <= b["box"][3] and a is not b
    def within(a, b):  # its middle lies in the shape itself, not only between its outermost ends
        x0, y0, x1, y1 = b["mask_box"]
        cx, cy = (a["mask_box"][0] + a["mask_box"][2]) // 2, (a["mask_box"][1] + a["mask_box"][3]) // 2
        return a is not b and x0 <= cx < x1 and y0 <= cy < y1 and bool(b["mask"][cy - y0, cx - x0])
    return [b for b in found if not any((within if tailed else inside)(o, b) for o in found)]


def bubble_crop(img: Image.Image, bubble: dict[str, Any]) -> Image.Image:
    """The bubble's inside only; everything outside it set to the paper colour."""
    l, t, r, b = bubble["box"]
    crop = img.convert("L").crop((l, t, r, b))
    mask = Image.fromarray((bubble["mask"] * 255).astype(np.uint8)).resize(crop.size, Image.NEAREST)
    # Pull the mask in by ~2 px so the outline's anti-aliased inner edge goes too.
    from PIL import ImageFilter

    mask = mask.filter(ImageFilter.MinFilter(5))
    paper = Image.new("L", crop.size, 255)
    return Image.composite(crop, paper, mask)
