"""OCR service with caching, confidence scores, and bounding boxes.

Wraps the local Tesseract OCR (`backend/ocr.py`). Extracted text is cached per
page under `data/manga/<manga_id>/ocr/` as JSON sidecars. Only languages
actually installed in Tesseract are used; nothing is claimed unless verified.
"""
from __future__ import annotations

import json
import logging
import re
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image

from . import safe_io
from .config import DATA_DIR
from .library import _manga_dir, _is_valid_manga_id, LibraryError
from .ocr import (
    DAMAGED_PICTURE,
    OcrError,
    LanguageDataMissing,
    NO_TESSERACT,
    cannot_read,
    OcrTimeout,
    available_languages,
    japanese_ocr_settings,
    ocr_image,
    ocr_image_bytes,
    ocr_text_and_data,
    resolve_lang,
    tesseract_available,
    tesseract_call,
    tesseract_version,
)
from .ocr import _to_tesseract_image  # noqa: E402 - shared page flattening

logger = logging.getLogger(__name__)
_TESS_VERSION: list = []


def _tesseract_info() -> dict:
    """Engine record for Tesseract results; the version is read once per run."""
    if not _TESS_VERSION:
        try:
            _TESS_VERSION.append(tesseract_version())
        except Exception:  # noqa: BLE001 - informational only
            _TESS_VERSION.append(None)
    return {"engine": "tesseract", "version": _TESS_VERSION[0]}

_early = ThreadPoolExecutor(max_workers=2, thread_name_prefix="ocr-early")
_bubbles = ThreadPoolExecutor(max_workers=4, thread_name_prefix="ocr-bubble")

OCR_DIR: Path = DATA_DIR / "ocr"
USER_CORRECTED = "User-corrected text"  # the note of a page corrected by hand

_WORD_BOX_RE = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(.*)$")


@dataclass
class OcrWord:
    text: str
    confidence: float  # 0..100
    left: int
    top: int
    width: int
    height: int
    # Tesseract layout ids (0 = unknown, e.g. caches written before they existed).
    block: int = 0
    line: int = 0


# Orientation detection. Tesseract OSD only *suggests* a rotation (its
# confidence values are low on this build even when right); the turned page is
# used only if OCR on it is clearly more confident than on the page as shown.
OSD_MIN_CONFIDENCE = 0.2
ROTATION_MIN_GAIN = 10.0  # average word confidence points


def _map_box_back(box: tuple[int, int, int, int], rotate: int, w: int, h: int) -> tuple[int, int, int, int]:
    """Map a box found in the upright (rotated clockwise by ``rotate``) image back
    to the original page's coordinates. ``w``/``h`` are the ORIGINAL size."""
    left, top, bw, bh = box
    corners = [(left, top), (left + bw, top + bh)]
    pts = []
    for xr, yr in corners:
        if rotate == 90:
            pts.append((yr, h - xr))
        elif rotate == 180:
            pts.append((w - xr, h - yr))
        elif rotate == 270:
            pts.append((w - yr, xr))
        else:
            pts.append((xr, yr))
    xs, ys = [x for x, _ in pts], [y for _, y in pts]
    return min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)


# Marks OCR text ordered by ``order_text_boxes`` (panel-style). Older caches
# lack it and are simply not treated as an ordering reference.
ORDER_NOTE = "Reading order from text layout (layout order v2)."


def _split_runs(boxes: list[dict], lo: str, hi: str) -> list[list[dict]]:
    """Group boxes whose [lo, hi] spans overlap (transitively); runs are
    separated by a real gap on that axis."""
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


def order_text_boxes(boxes: list[dict], rtl: bool) -> list[dict]:
    """Reading order for text boxes ({l, t, r, b, ...}) on a page, panel-style.

    Recursive cut: first into horizontal bands separated by a clear vertical
    gap (top to bottom), then each band into columns separated by a clear
    horizontal gap (right to left for ``rtl``, else left to right), repeated
    inside every part. Bubbles in side-by-side panels are read panel by panel
    even when one sits a little higher than the other, and a tall panel beside
    two stacked ones is read before them in RTL. With no gap either way
    (overlapping boxes) the order is top to bottom, then by side. Every box is
    returned exactly once.
    """
    if len(boxes) <= 1:
        return list(boxes)
    bands = _split_runs(boxes, "t", "b")
    if len(bands) > 1:
        return [x for band in bands for x in order_text_boxes(band, rtl)]
    cols = _split_runs(boxes, "l", "r")
    if len(cols) > 1:
        if rtl:
            cols.reverse()
        return [x for col in cols for x in order_text_boxes(col, rtl)]
    return sorted(boxes, key=lambda x: (x["t"], -x["r"] if rtl else x["l"]))


# Line ids of vertical bubble columns, numbered in reading order (right to
# left). Such a block keeps that order: sorting its columns by their top edge
# put a shorter, lower right-hand column after the left ones and reversed the
# sentence (review finding, confirmed - audit 2026-12-14).
VERTICAL_COLUMN_LINE = 900_000


def _ordered_lines(lines: dict[int, list[OcrWord]]) -> list[tuple[int, list[OcrWord]]]:
    if lines and all(k >= VERTICAL_COLUMN_LINE for k in lines):
        return sorted(lines.items())
    return sorted(lines.items(), key=lambda kv: min(x.top for x in kv[1]))


def _merge_vertical_columns(words: list[OcrWord], block: int) -> list[OcrWord]:
    """psm-5 words of one bubble -> one word per column, columns right to left
    (Tesseract gives a column's characters in reading order already)."""
    cols: dict[int, list[OcrWord]] = {}
    for w in words:
        cols.setdefault(w.line, []).append(w)
    merged = []
    for i, (_ln, ws) in enumerate(sorted(cols.items(), key=lambda kv: -min(w.left for w in kv[1]))):
        x0, y0 = min(w.left for w in ws), min(w.top for w in ws)
        x1, y1 = max(w.left + w.width for w in ws), max(w.top + w.height for w in ws)
        merged.append(OcrWord(text="".join(w.text for w in ws), confidence=sum(w.confidence for w in ws) / len(ws),
                              left=x0, top=y0, width=x1 - x0, height=y1 - y0, block=block,
                              line=VERTICAL_COLUMN_LINE + i))
    return merged


def reading_order_text(words: list[OcrWord], direction: str = "ltr") -> str | None:
    """Text in manga reading order: blocks grouped into rows top to bottom, and
    within a row right-to-left for ``rtl`` (left-to-right otherwise). Returns
    None when the words carry no layout ids (old caches)."""
    if not words or not any(w.block for w in words):
        return None
    blocks: dict[int, list[OcrWord]] = {}
    for w in words:
        blocks.setdefault(w.block, []).append(w)
    boxes = []
    for bid, ws in blocks.items():
        l = min(w.left for w in ws); t = min(w.top for w in ws)
        r = max(w.left + w.width for w in ws); b = max(w.top + w.height for w in ws)
        lines: dict[int, list[OcrWord]] = {}
        for w in ws:
            lines.setdefault(w.line, []).append(w)
        text_lines = [" ".join(x.text for x in sorted(lw, key=lambda x: x.left))
                      for _, lw in _ordered_lines(lines)]
        boxes.append({"l": l, "t": t, "r": r, "b": b, "text": "\n".join(text_lines)})
    out = [x["text"] for x in order_text_boxes(boxes, rtl=(direction == "rtl"))]
    return "\n\n".join(t for t in out if t.strip())


def _line_block_boxes(words: list[OcrWord]) -> list[dict]:
    """Blocks from whole-line boxes (PP-OCR has no block/line ids): lines of
    similar height that overlap sideways and follow each other closely are one
    block (a wrapped bubble line stays with its first line, measured 2026-12-14
    on an English page); inside a block, rows top to bottom, left to right."""
    ws = [w for w in words if w.text.strip() and w.width > 0 and w.height > 0]
    parent = list(range(len(ws)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a in range(len(ws)):
        for c in range(a + 1, len(ws)):
            x, y = ws[a], ws[c]
            hmin, hmax = min(x.height, y.height), max(x.height, y.height)
            overlap_x = min(x.left + x.width, y.left + y.width) - max(x.left, y.left)
            gap_y = max(x.top, y.top) - min(x.top + x.height, y.top + y.height)
            if hmax <= 1.6 * hmin and overlap_x > 0 and gap_y < 0.7 * hmin:
                parent[find(a)] = find(c)
    groups: dict[int, list[OcrWord]] = {}
    for k, w in enumerate(ws):
        groups.setdefault(find(k), []).append(w)
    boxes = []
    for g in groups.values():
        rows: list[list[OcrWord]] = []
        for w in sorted(g, key=lambda w: w.top + w.height / 2):
            cy = w.top + w.height / 2
            for row in rows:
                rcy = sum(x.top + x.height / 2 for x in row) / len(row)
                if abs(cy - rcy) < 0.5 * min(x.height for x in row + [w]):
                    row.append(w); break
            else:
                rows.append([w])
        boxes.append({"l": min(w.left for w in g), "t": min(w.top for w in g),
                      "r": max(w.left + w.width for w in g), "b": max(w.top + w.height for w in g),
                      "text": "\n".join(" ".join(x.text for x in sorted(row, key=lambda x: x.left)) for row in rows),
                      "words": [x for row in rows for x in sorted(row, key=lambda x: x.left)]})
    return boxes


def _block_boxes(words: list[OcrWord]) -> list[dict]:
    """One box per OCR block (lines top to bottom, words left to right)."""
    blocks: dict[int, list[OcrWord]] = {}
    for w in words:
        if w.text.strip():
            blocks.setdefault(w.block, []).append(w)
    boxes = []
    for ws in blocks.values():
        lines: dict[int, list[OcrWord]] = {}
        for w in ws:
            lines.setdefault(w.line, []).append(w)
        text_lines = [" ".join(x.text for x in sorted(lw, key=lambda x: x.left))
                      for _, lw in _ordered_lines(lines)]
        boxes.append({"l": min(w.left for w in ws), "t": min(w.top for w in ws),
                      "r": max(w.left + w.width for w in ws), "b": max(w.top + w.height for w in ws),
                      "text": "\n".join(text_lines)})
    return boxes


def _ltr_cut(boxes: list[dict], stats: dict) -> list[dict]:
    """Left-to-right panel-style cut (same rule as ``order_text_boxes`` with
    rtl=False) that also records whether side-by-side columns were found and
    whether any part could only be ordered by guessing (overlapping boxes)."""
    if len(boxes) <= 1:
        return list(boxes)
    bands = _split_runs(boxes, "t", "b")
    if len(bands) > 1:
        unit = stats.get("unit", 0)
        for upper, lower in zip(bands, bands[1:]):
            # Two multi-bubble rows in the SAME columns, closer than a bubble
            # height: as likely tall side-by-side panels (read column by
            # column) as two panel rows (read row by row). Text positions
            # cannot tell which, so the page is left in the OCR order.
            gap = min(b["t"] for b in lower) - max(b["b"] for b in upper)
            if (len(upper) > 1 and len(lower) > 1 and gap < unit
                    and all(any(a["l"] < c["r"] and c["l"] < a["r"] for a in upper) for c in lower)):
                stats["ambiguous"] = True
        return [x for band in bands for x in _ltr_cut(band, stats)]
    cols = _split_runs(boxes, "l", "r")
    if len(cols) > 1:
        stats["columns"] = True
        return [x for col in cols for x in _ltr_cut(col, stats)]
    stats["ambiguous"] = True
    return sorted(boxes, key=lambda x: (x["t"], x["l"]))


# A text block narrower than this share of the text area is bubble-sized; a
# novel paragraph spans (nearly) the whole text column.
LTR_BUBBLE_MAX_WIDTH = 0.45


def ltr_comic_order_text(words: list[OcrWord]) -> str | None:
    """Left-to-right comic reading order, ONLY with clear comic evidence.

    Applied when the page has at least 3 text blocks, the typical block is
    bubble-sized (median width at most 45% of the text area, so ordinary novel
    paragraphs never qualify), there are side-by-side text columns, and every
    part of the page can be ordered by a clear gap. Otherwise None: the OCR
    engine's own order is kept (a safe fallback beats a wrong reorder).
    """
    if not words or not any(w.block for w in words):
        return None
    boxes = _block_boxes(words)
    if len(boxes) < 3:
        return None
    area = max(b["r"] for b in boxes) - min(b["l"] for b in boxes)
    widths = sorted(b["r"] - b["l"] for b in boxes)
    if area <= 0 or widths[len(widths) // 2] > LTR_BUBBLE_MAX_WIDTH * area:
        return None
    heights = sorted(b["b"] - b["t"] for b in boxes)
    stats: dict = {"unit": heights[len(heights) // 2]}
    ordered = _ltr_cut(boxes, stats)
    if not stats.get("columns") or stats.get("ambiguous"):
        return None
    return "\n\n".join(x["text"] for x in ordered if x["text"].strip()) or None


def japanese_reading_order(words: list[OcrWord]) -> str | None:
    boxes = cjk_bubble_boxes(words)
    if boxes is None:
        return None
    out = [x["text"] for x in order_text_boxes(boxes, rtl=True)]
    return chr(10).join(t for t in out if t.strip()) or None


def _is_furigana(small: list[OcrWord], column: list[OcrWord]) -> bool:
    """Is this column the reading aid of that one: clearly smaller, close on its
    right, and beside it (not longer)? Size alone is not enough: next to a big
    piece of artwork whole dialogue columns were left out as "furigana" (28 Dec)."""
    def box(ws: list[OcrWord]) -> tuple[float, float, float, float, float]:
        s = sorted(min(w.width, w.height) for w in ws)
        return (min(w.left for w in ws), min(w.top for w in ws), max(w.left + w.width for w in ws),
                max(w.top + w.height for w in ws), s[len(s) // 2])

    if small == column or (len(small) > 1 and sum(len(w.text) for w in column) < 2):
        return False
    a, b = box(small), box(column)
    if a[4] >= 0.6 * b[4] or not -0.6 * b[4] <= a[0] - b[2] <= 0.6 * b[4]:
        return False
    return min(a[3], b[3]) - max(a[1], b[1]) >= 0.7 * (a[3] - a[1])


def cjk_bubble_boxes(words: list[OcrWord], line_boxes: bool = False) -> list[dict] | None:
    """Japanese manga reading order (owner-approved, Japanese OCR only).

    Sparse-text OCR returns loose word boxes, so speech bubbles are rebuilt by
    grouping nearby boxes. Inside a tall group (vertical writing) columns are
    read right to left and each column top to bottom; inside a wide group
    lines are read top to bottom, left to right. Groups are read in rows from
    the top, right to left. A column of clearly smaller glyphs right beside a
    larger one is furigana (a reading aid for the kanji already read) and is
    left out. Words are joined without spaces, as Japanese is written.

    ``line_boxes``: the words are whole lines/columns (PP-OCR), not single
    words or glyphs (Tesseract). Then a group is vertical when most of its own
    boxes are tall columns: a caption of six short columns is as wide as it
    is tall, and the group's outline alone read it left to right (measured
    2026-12-14, a Japanese test book p9).

    Tesseract says which characters form one line or column (block and line
    number). Those columns are kept whole, in its order, and their shape says
    which way a group is written (28 Dec: a bubble of several short columns was
    read across, line by line; on 8 real pages 57 of 113 dialogue lines came
    out whole, of 88 Tesseract had read)."""
    from . import line_groups

    if line_boxes:
        return line_groups.bubbles(words) or None
    ws = [w for w in words if w.text.strip() and w.width > 0 and w.height > 0]
    if not ws:
        return None
    sizes = sorted(min(w.width, w.height) for w in ws)
    unit = max(1, sizes[len(sizes) // 2])
    pad = 0.8 * unit
    parent = list(range(len(ws)))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a in range(len(ws)):
        for b in range(a + 1, len(ws)):
            x, y = ws[a], ws[b]
            if (x.left - pad < y.left + y.width and y.left - pad < x.left + x.width
                    and x.top - pad < y.top + y.height and y.top - pad < x.top + x.height):
                parent[find(a)] = find(b)
    groups: dict[int, list[OcrWord]] = {}
    for k, w in enumerate(ws):
        groups.setdefault(find(k), []).append(w)

    def glyph(ws_: list[OcrWord]) -> float:
        s_ = sorted(min(w.width, w.height) for w in ws_)
        return s_[len(s_) // 2]

    def japanese(txt: str) -> bool:
        return any("぀" <= ch <= "ヿ" or "一" <= ch <= "鿿" for ch in txt)

    boxes = []
    for g in groups.values():
        # Low-confidence fragments with no Japanese characters are artwork or
        # sound-effect lettering misread as Latin ("t(", "2"): not dialogue.
        if not japanese("".join(w.text for w in g)) and sum(w.confidence for w in g) / len(g) < 60:
            continue
        l = min(w.left for w in g); t = min(w.top for w in g)
        r = max(w.left + w.width for w in g); b = max(w.top + w.height for w in g)
        is_vertical = (b - t) > 1.3 * (r - l)
        if line_boxes:
            tall = sum(1 for w in g if w.height > 1.3 * w.width)
            wide = sum(1 for w in g if w.width > 1.3 * w.height)
            if tall != wide:
                is_vertical = tall > wide
        runs: dict[tuple[int, int], list[OcrWord]] = {}
        if not line_boxes and all(w.block for w in g):
            for w in g:
                runs.setdefault((w.block, w.line), []).append(w)
            shape = [(sum(len(w.text) for w in ws_), max(w.left + w.width for w in ws_) - min(w.left for w in ws_),
                      max(w.top + w.height for w in ws_) - min(w.top for w in ws_)) for ws_ in runs.values()]
            tall = sum(n for n, wide_, high in shape if n > 1 and high > 1.3 * wide_)
            wide = sum(n for n, wide_, high in shape if n > 1 and wide_ > 1.3 * high)
            if tall != wide:
                is_vertical = tall > wide
        if is_vertical and runs:  # the columns Tesseract found, right to left
            def middle(ws_: list[OcrWord]) -> float:
                return (min(w.left for w in ws_) + max(w.left + w.width for w in ws_)) / 2

            stacks: list[list[list[OcrWord]]] = []
            for run in sorted(runs.values(), key=middle, reverse=True):
                for st in stacks:
                    if abs(middle(run) - middle(st[0])) < 0.6 * min(glyph(run), glyph(st[0])):
                        st.append(run)  # the same column, further up or down
                        break
                else:
                    stacks.append([run])
            text = "".join(w.text for st in stacks for run in sorted(st, key=lambda r_: min(w.top for w in r_))
                           if not any(_is_furigana(run, o) for o in runs.values()) for w in run
                           if not any(_is_furigana([w], [o]) for o in run))
        elif is_vertical:  # vertical writing: columns right to left
            cols: list[list[OcrWord]] = []
            for w in sorted(g, key=lambda w: -(w.left + w.width / 2)):
                cx = w.left + w.width / 2
                for col in cols:
                    ccx = sum(x.left + x.width / 2 for x in col) / len(col)
                    if abs(cx - ccx) < 0.6 * unit:
                        col.append(w); break
                else:
                    cols.append([w])
            big = max(glyph(c) for c in cols)
            cols = [c for c in cols if glyph(c) >= 0.6 * big]  # drop furigana
            text = "".join("".join(w.text for w in sorted(c, key=lambda w: w.top)) for c in cols)
        else:  # horizontal writing: lines top to bottom, left to right
            lines: list[list[OcrWord]] = []
            for w in sorted(g, key=lambda w: w.top + w.height / 2):
                cy = w.top + w.height / 2
                for ln in lines:
                    lcy = sum(x.top + x.height / 2 for x in ln) / len(ln)
                    if abs(cy - lcy) < 0.6 * unit:
                        ln.append(w); break
                else:
                    lines.append([w])
            text = line_groups.join_lines(["".join(w.text for w in sorted(ln, key=lambda w: w.left)) for ln in lines])
        boxes.append({"l": l, "t": t, "r": r, "b": b, "text": text,
                      "vertical": is_vertical,
                      "confidence": sum(w.confidence for w in g) / len(g), "glyph": glyph(g)})
    return boxes


@dataclass
class OcrPageResult:
    page_number: int
    text: str
    source: str = "ocr"  # ocr | none
    lang: str | None = None
    confidence: float | None = None  # average word confidence, 0..100
    words: list[OcrWord] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    cached: bool = False
    layout: dict | None = None  # page_order.analyze(): blocks, kinds, confidences
    # Which OCR engine produced this text ("tesseract" | "ppocr") and its
    # version/models. None = saved before engines were recorded (2026-12-14);
    # such results came from Tesseract, the only engine the app had.
    engine: str | None = None
    engine_info: dict | None = None
    # What the page is written in, when the app found it out by itself
    # (page_language.detect). None = older reading, or the language was chosen.
    language: dict | None = None


def page_layout(image_path: Path, words: list[OcrWord], lang: str | None, direction: str | None,
                webtoon: bool = False, lang_implies_rtl: bool = True, line_boxes: bool = False) -> dict | None:
    """In-page reading order from the page itself (panels, bubbles, kinds).
    Chinese/Japanese bubbles are rebuilt from word boxes; vertical text means
    right-to-left. Any failure -> None (OCR is never blocked by layout)."""
    from . import page_order

    try:
        cjk = any(x in (lang or "") for x in ("jpn", "chi_"))
        boxes = cjk_bubble_boxes(words, line_boxes=line_boxes) if cjk else None
        if not boxes:
            boxes = []
            # line_boxes: whole-line boxes without Tesseract block ids (PP-OCR).
            for bx in (_line_block_boxes(words) if line_boxes else _block_boxes(words)):
                ws = [w for w in words if w.text.strip() and w.left >= bx["l"] and w.top >= bx["t"]
                      and w.left + w.width <= bx["r"] and w.top + w.height <= bx["b"]]
                lines = max(1, bx["text"].count("\n") + 1)
                boxes.append({**bx, "confidence": (sum(w.confidence for w in ws) / len(ws)) if ws else None,
                              "glyph": (bx["b"] - bx["t"]) / lines})
        if not boxes:
            return None
        vertical = sum(1 for b in boxes if b.get("vertical"))
        # The vertical-writing vote counts text-like boxes only: on real pages
        # and line-art test pages, fragments read out of the artwork outnumbered
        # the dialogue, so vertical Chinese/Japanese was read left to right
        # (audit 2026-12-14, R3). Falls back to all boxes when none qualify.
        texty = [b for b in boxes if (b.get("confidence") or 0) >= 50
                 and len(re.sub(r"[\W_]", "", str(b.get("text", "")))) >= 3]
        vote = texty or boxes
        vertical_vote = sum(1 for b in vote if b.get("vertical"))
        # The Manga Reader treats Japanese OCR as right-to-left (unchanged).
        # Magic Copy-Paste lets the language imply it only when its own
        # direction evidence is weak (see magic_paste._image_ocr_now).
        rtl = direction == "rtl" or (lang_implies_rtl and "jpn" in (lang or "")) or (cjk and vertical_vote > len(vote) / 2)
        with Image.open(image_path) as im:
            im.load()
            out = page_order.analyze(im, boxes, rtl=rtl, webtoon=webtoon)
        out["vertical_text_blocks"] = vertical
        out["joiner"] = "\n" if cjk else "\n\n"
        return out
    except Exception:  # noqa: BLE001
        return None


class OcrService:
    def __init__(self) -> None:
        OCR_DIR.mkdir(parents=True, exist_ok=True)

    # ---- cache paths ----
    def _cache_path(self, manga_id: str, page_number: int) -> Path:
        if not _is_valid_manga_id(manga_id):
            raise LibraryError(f"Invalid manga id: {manga_id!r}")
        d = _manga_dir(manga_id) / "ocr"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"page-{page_number:04d}.json"

    def _load_cache(self, manga_id: str, page_number: int) -> OcrPageResult | None:
        try:
            p = self._cache_path(manga_id, page_number)
            if not p.is_file():
                return None
            data = safe_io.read_saved(p, {})
            if not data:
                return None
            return OcrPageResult(
                page_number=data.get("page_number", page_number),
                text=data.get("text", ""),
                source=data.get("source", "ocr"),
                lang=data.get("lang"),
                confidence=data.get("confidence"),
                words=[OcrWord(**w) for w in data.get("words", [])],
                notes=data.get("notes", []),
                cached=True,
                layout=data.get("layout"),
                engine=data.get("engine"),
                engine_info=data.get("engine_info"),
                language=data.get("language"),
            )
        except safe_io.FileBusy:
            raise  # "not read yet" would recognise the page again, over a text corrected by hand
        except (OSError, TypeError):
            return None

    def _save_cache(self, result: OcrPageResult, manga_id: str) -> None:
        if not _is_valid_manga_id(manga_id):
            raise LibraryError(f"Invalid manga id: {manga_id!r}")
        p = self._cache_path(manga_id, result.page_number)
        payload = {
            "page_number": result.page_number,
            "text": result.text,
            "source": result.source,
            "lang": result.lang,
            "confidence": result.confidence,
            "words": [asdict(w) for w in result.words],
            "notes": result.notes,
        }
        if result.layout:
            payload["layout"] = result.layout
        if result.engine:
            payload["engine"] = result.engine
            payload["engine_info"] = result.engine_info
        if result.language:
            payload["language"] = result.language
        safe_io.write_json(p, payload)

    # ---- original (pre-correction) capture -------------------------------
    def _original_path(self, manga_id: str, page_number: int) -> Path:
        if not _is_valid_manga_id(manga_id):
            raise LibraryError(f"Invalid manga id: {manga_id!r}")
        d = _manga_dir(manga_id) / "ocr" / "original"
        d.mkdir(parents=True, exist_ok=True)
        return d / f"page-{page_number:04d}.json"

    def save_original(self, result: OcrPageResult, manga_id: str) -> bool:
        """Keep the first raw OCR result for a page before any correction.

        Returns True when a snapshot exists afterwards. A later correction never
        overwrites the first snapshot, so the original extraction is preserved.
        """
        p = self._original_path(manga_id, result.page_number)
        if p.is_file():
            return True
        payload = {
            "page_number": result.page_number,
            "text": result.text,
            "source": result.source,
            "lang": result.lang,
            "confidence": result.confidence,
            "words": [asdict(w) for w in result.words],
            "notes": result.notes,
        }
        if result.layout:
            payload["layout"] = result.layout
        if result.engine:
            payload["engine"] = result.engine
            payload["engine_info"] = result.engine_info
        safe_io.write_json(p, payload)
        return True

    def load_original(self, manga_id: str, page_number: int) -> OcrPageResult | None:
        """Return the preserved pre-correction OCR for a page, if any."""
        try:
            p = self._original_path(manga_id, page_number)
            if not p.is_file():
                return None
            data = safe_io.read_saved(p, {})
            if not data:
                return None
            return OcrPageResult(
                page_number=data.get("page_number", page_number),
                text=data.get("text", ""),
                source=data.get("source", "ocr"),
                lang=data.get("lang"),
                confidence=data.get("confidence"),
                words=[OcrWord(**w) for w in data.get("words", [])],
                notes=data.get("notes", []),
                cached=True,
                layout=data.get("layout"),
                engine=data.get("engine"),
                engine_info=data.get("engine_info"),
                language=data.get("language"),
            )
        except safe_io.FileBusy:
            raise  # "not read yet" would recognise the page again, over a text corrected by hand
        except (OSError, TypeError):
            return None

    def clear_cache(self, manga_id: str, page_number: int | None = None) -> int:
        """Clear cached OCR for a manga (or a single page). Returns count removed."""
        if not _is_valid_manga_id(manga_id):
            raise LibraryError(f"Invalid manga id: {manga_id!r}")
        d = _manga_dir(manga_id) / "ocr"
        removed = 0
        if d.is_dir():
            candidates = [d / f"page-{page_number:04d}.json"] if page_number is not None else list(d.glob("page-*.json"))
            for p in candidates:
                try:
                    if p.is_file():
                        p.unlink()
                        removed += 1
                except OSError:
                    pass
        return removed

    # ---- OCR execution ----
    def _average_confidence(self, words: list[OcrWord]) -> float | None:
        confs = [w.confidence for w in words if w.confidence is not None and w.confidence >= 0]
        if not confs:
            return None
        return round(sum(confs) / len(confs), 2)

    def detect_rotation(self, image: Image.Image) -> tuple[int, float]:
        """(degrees to rotate clockwise to make the page upright, confidence).
        (0, 0.0) when OSD data is missing or Tesseract cannot decide."""
        if "osd" not in available_languages():
            return 0, 0.0
        import pytesseract

        try:
            info = tesseract_call(pytesseract.image_to_osd, image, output_type=pytesseract.Output.DICT)
            return int(info.get("rotate", 0)) % 360, float(info.get("orientation_conf", 0.0))
        except OcrTimeout:
            raise  # stopped, not "upright": the picture's OCR fails and can be retried
        except Exception:  # noqa: BLE001 - too little text etc.: leave the page as it is
            return 0, 0.0

    # Page script -> OCR language, only for scripts this app reads. Measured
    # (2026-12-14) on real pages: Tesseract's script check was right on every
    # page where its confidence was >= 1 (Japanese raws 1.4-3.2, English prose
    # 4.7) and wrong on comic pages below 1 (English comic "Japanese" 0.04,
    # Korean "Katakana" 0.0); a sideways page gave "Arabic" 1.33, which is not
    # mapped. Anything else keeps the old default.
    SCRIPT_LANGS = {"Japanese": ("jpn", "Japanese"), "Hangul": ("kor", "Korean"), "Korean": ("kor", "Korean"),
                    "Han": ("chi_sim", "Chinese"), "Latin": ("eng+hin", "English"),
                    "Devanagari": ("eng+hin", "Hindi")}
    MIN_SCRIPT_CONF = 1.0

    def auto_lang(self, image: Image.Image) -> tuple[str, str]:
        """(OCR language, note) for ``lang=auto``: the page's own script when
        Tesseract is sure of it, otherwise the usual English + Hindi."""
        from .config import DEFAULT_OCR_LANG

        script, conf = None, 0.0
        if "osd" in available_languages():
            import pytesseract

            try:
                info = tesseract_call(pytesseract.image_to_osd, image, output_type=pytesseract.Output.DICT)
                script, conf = str(info.get("script") or ""), float(info.get("script_conf") or 0.0)
            except OcrTimeout:
                raise
            except Exception:  # noqa: BLE001 - too little text: no script evidence
                script, conf = None, 0.0
        hit = self.SCRIPT_LANGS.get(script or "") if conf >= self.MIN_SCRIPT_CONF else None
        if hit and script == "Latin":
            # The script check names a writing system, not a language: Latin
            # is also French, Spanish, Indonesian, romanised Hindi... and it
            # was given at 2.2-3.0 on Traditional Chinese pages (measured
            # 2026-12-14). So never claim "English" from it.
            return hit[0], (f"Script detected: Latin (confidence {conf:.1f}); language not confirmed. "
                            f"Read as {hit[0]}; choose the language if the text looks wrong.")
        if hit:
            return hit[0], f"Auto-detected script: {hit[1]} (confidence {conf:.1f}); read as {hit[0]}."
        seen = f"{script} at confidence {conf:.1f}" if script else "no script evidence"
        return DEFAULT_OCR_LANG, (f"Auto-detect was not sure of this page's language ({seen}); read as English + Hindi. "
                                  "Choose the language if the text looks wrong.")

    def page_language(self, image_path: Path, book: str | None = None, keep: dict | None = None) -> dict | None:
        """What one page is written in, from its own lettering (None = could
        not be checked). ``book``: what the book is known to be written in.
        ``keep``: gets the check's runs that are readings of the page already
        (for ``ocr_image_file(ready=...)``)."""
        from . import page_language

        if not tesseract_available():
            return None
        try:
            with Image.open(image_path) as im:
                im.load()
                return page_language.detect(im, book, keep) if keep is not None else page_language.detect(im, book)
        except Exception as e:  # noqa: BLE001 - a check, never a reason for OCR to fail
            logger.warning("Page language check failed: %s: %s", type(e).__name__, str(e)[:160])
            return None

    def same_again(self, manga_id: str, page_number: int, image_path: Path) -> OcrPageResult | None:
        """The finished reading of a page in the language of the page before
        (English, Korean or Hindi) when that reading alone proves the language: no
        other model runs. Without ``language``: read, but the page's language must
        be checked. None = nothing read: the page before was not that clear itself,
        so this one is checked and read side by side."""
        from . import page_language as pl

        before = self._load_cache(manga_id, page_number - 1) if page_number > 1 else None
        was = (before.language if before else None) or {}
        fam = (was.get("languages") or [""])[0]
        if self.reads_lines() or len(was.get("languages") or []) != 1 or fam not in pl.AGAIN_CHARS or was.get("confidence") != "high" \
                or not {pl.MODELS[fam], "eng"} <= set(available_languages()):
            return None
        sure, share = pl._share([(w.text, w.confidence) for w in before.words or []], fam)  # noqa: SLF001
        if sure < pl.AGAIN_CHARS[fam] or share < pl.CLEAN_SHARE:
            return None
        try:
            with Image.open(image_path) as im:
                im.load()
            english = _early.submit(pl.english_beside, im.copy()) if fam != "en" else None
            r = self.ocr_image_file(image_path, pl.MODELS[fam], strict=True)
            r.language = pl.same_again(im, r.words or [], fam)
            if english is not None and english.result():
                r.language = None
        except Exception:  # noqa: BLE001 - OcrError or an unreadable picture: the ordinary way reports it
            return None
        return r

    def likely_lang(self, manga_id: str, page_number: int) -> str | None:
        """The OCR languages the page before was found to be in: usually this page's, too."""
        before = self._load_cache(manga_id, page_number - 1) if page_number > 1 else None
        was = (before.language if before else None) or {}
        return was.get("ocr_lang") if was.get("languages") else None

    def begin_reading(self, image_path: Path, lang: str | None) -> Future | None:
        """Start reading a page in its likely language while its language is
        still being checked (28 Dec: one after the other cost the reader both
        times). ``finished_reading`` gives the result if the check agrees."""
        from . import page_language

        if not lang or not tesseract_available() or self.reads_lines(lang):
            return None  # (the line reader is quicker than waiting for a guess)
        try:
            with Image.open(image_path) as im:
                if page_language.check_reads(im.size, lang):
                    return None  # the check reads it on its way
        except Exception:  # noqa: BLE001 - reported by the ordinary run
            return None
        return _early.submit(self.ocr_image_file, image_path, lang, strict=True)

    def begin_rotation(self, image_path: Path) -> Future:
        """The rotation check of a page whose reading the language check makes: beside it."""
        def look() -> tuple[int, float]:
            from . import page_language

            with Image.open(image_path) as im:
                im.load()
                return self.detect_rotation(page_language.resized(_to_tesseract_image(im), page_language.reading_scale(im.size, "jpn")))
        return _early.submit(look)

    def from_check(self, image_path: Path, lang: str, run: dict | None = None) -> Future:
        """The reading made of the language check's own run (rotation, order and boxes as always)."""
        return _early.submit(self.ocr_image_file, image_path, lang, strict=True, **({"ready": run} if run else {}))

    @staticmethod
    def finished_reading(early: Future | None) -> OcrPageResult | None:
        """None = not read (or that run failed): the page is read as usual."""
        try:
            return early.result() if early is not None else None
        except OcrTimeout:
            raise
        except Exception:  # noqa: BLE001 - the ordinary run reports what is wrong
            return None

    def ocr_image_file(self, image_path: Path, lang: str | None = None, *, strict: bool = False,
                       ready: dict | None = None) -> OcrPageResult:
        """OCR a single image file on disk. Returns result (not cached).

        ``ready``: the page pass in ``lang``, already made by the language
        check (page_language.check_reads): it is not run a second time.

        ``strict``: an OCR run that FAILED (Tesseract missing, crashed, could
        not start, or failed while finding word positions) raises OcrError
        instead of returning an empty reading, so a caller that saves readings
        can never save a failure as "no text". A run that worked and found no
        text is still a normal (empty) reading."""
        if not tesseract_available():
            if strict:
                raise OcrError(NO_TESSERACT)
            return OcrPageResult(
                page_number=0, text="", source="none",
                notes=[NO_TESSERACT],
            )
        try:
            with Image.open(image_path) as img:
                img.load()
        except Exception as e:
            raise OcrError(DAMAGED_PICTURE) from e
        if ready is None:
            lines = self._read_lines(img, lang)
            if lines is not None:
                return lines
        return self._ocr_pil(img, lang=lang, strict=strict, ready=ready)

    @staticmethod
    def reads_lines(lang: str | None = None) -> bool:
        """Does the line reader (line_ocr) read pages here (in ``lang``)?"""
        from . import line_ocr

        return line_ocr.available() and (lang is None or line_ocr.supports(lang))

    def _read_lines(self, image: Image.Image, lang: str | None) -> OcrPageResult | None:
        """The page read line by line (28 Dec, docs/OCR_ACCURACY_28DEC.md); None = Tesseract reads it.
        The words are whole lines: ordered with ``line_boxes`` (engine "ppocr")."""
        from . import line_groups, line_ocr

        if not line_ocr.available():
            return None
        resolved, notes = resolve_lang(lang, available_languages())
        got = line_ocr.read(image, resolved)
        if got is None:
            return None
        words = [OcrWord(text=x["text"], confidence=x["confidence"], left=x["box"][0], top=x["box"][1],
                         width=x["box"][2] - x["box"][0], height=x["box"][3] - x["box"][1]) for x in got["lines"]]
        words = line_groups.cut_apart(words)
        if got["left_out"]:
            notes = [*notes, f"{got['left_out']} spot(s) with lettering could not be read with certainty and were left out."]
        # Each bubble is a block, its lines numbered as they are read; the columns of
        # Japanese and Chinese run from right to left, the bubbles then too.
        east = "jpn" in resolved or "chi_" in resolved
        blocks = (cjk_bubble_boxes(words, line_boxes=True) or []) if east else _line_block_boxes(words)
        blocks = order_text_boxes(blocks, rtl=2 * sum(bool(b.get("vertical")) for b in blocks) > len(blocks))
        ordered = []
        for n, b in enumerate(blocks, 1):
            for k, w in enumerate(b["words"], 1):
                w.block, w.line = n, k
                ordered.append(w)
        placed = {id(w) for w in ordered}
        words = ordered + [w for w in words if id(w) not in placed]  # (furigana: kept as a box, not in the text)
        text = ("\n" if east else "\n\n").join(b["text"] for b in blocks)
        return OcrPageResult(page_number=0, text=text, source="ocr" if text.strip() else "none", lang=resolved,
                             confidence=self._average_confidence(words), words=words, notes=notes,
                             engine=line_ocr.ENGINE, engine_info=line_ocr.info())

    def _ocr_pil(self, image: Image.Image, lang: str | None = None, *, strict: bool = False,
                 ready: dict | None = None) -> OcrPageResult:
        from . import page_language

        avail = available_languages()
        resolved, notes = resolve_lang(lang, avail)
        if not tesseract_available():
            if strict:
                raise OcrError(NO_TESSERACT)
            return OcrPageResult(
                page_number=0, text="", source="none",
                notes=[NO_TESSERACT] + notes,
            )
        why = cannot_read(lang, avail)
        if why:
            if strict:
                raise LanguageDataMissing(why)  # not "no text": it is read once the data is there
            return OcrPageResult(page_number=0, text="", source="none", notes=[why])
        scale = page_language.reading_scale(image.size, resolved)
        if scale < 1:
            image = page_language.resized(_to_tesseract_image(image), scale)
        if ready is not None and (resolved != (lang or "") or tuple(ready["size"]) != image.size):
            ready = None  # not this page as it is read here
        orig_w, orig_h = image.size
        # The page AS SHOWN is read at the same time as the rotation check
        # (23 Dec): separate Tesseract processes that used to run one after
        # another. The reading is only used when the page is read as shown
        # (or compared with the turned page), so results are the same.
        passes = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr-pass")
        try:
            shown = passes.submit(self._read_page, image, resolved, strict=strict) if ready is None else passes.submit(
                lambda: (ready["text"], resolved, [], self._words_from_data(ready["data"])))
        finally:
            passes.shutdown(wait=False)
        rotate, rconf = ((ready or {}).get("rotation") and ready["rotation"].result()) or self.detect_rotation(image)
        work = image
        try:
            text, resolved_lang, ocr_notes, words = shown.result()
            if rotate in (90, 180, 270) and rconf >= OSD_MIN_CONFIDENCE:
                turned = image.rotate(-rotate, expand=True)
                turned_page = self._read_page(turned, resolved, strict=strict)
                as_shown = self._average_confidence(words) or 0.0
                upright = self._average_confidence(turned_page[3]) or 0.0
                if upright >= as_shown + ROTATION_MIN_GAIN:
                    work = turned
                    text, resolved_lang, ocr_notes, words = turned_page
                    notes.append(f"Page looked rotated; read after turning it {rotate}° clockwise "
                                 f"(word confidence {as_shown:.0f} → {upright:.0f}). Boxes refer to the page as shown.")
                else:
                    rotate = 0
            else:
                rotate = 0
            notes.extend(ocr_notes)
        except OcrTimeout:
            raise  # never an empty page: nothing may be saved for a run that was stopped
        except OcrError as e:
            if strict:
                raise  # a failed run is not "no text"
            return OcrPageResult(page_number=0, text="", source="none", notes=[str(e)])

        if not text.strip() and not any((w.text or "").strip() for w in words):
            block_words = self._korean_block_fallback(work, resolved_lang)
            if block_words:
                words = block_words
                blocks = order_text_boxes(_block_boxes(words), rtl=False)
                text = "\n\n".join(b["text"] for b in blocks if b["text"].strip())
                notes.append("Read in block mode: the automatic page layout found no text (a known Tesseract "
                             "behaviour with Korean); only confident Hangul words were kept.")
        if not rotate:
            words, bubble_note = self._read_bubbles(work, resolved_lang, words)
            if bubble_note:
                notes.append(bubble_note)
                blocks = order_text_boxes(_block_boxes(words), rtl=False)
                text = ("\n" if "jpn" in resolved_lang or "chi_" in resolved_lang else "\n\n").join(
                    b["text"] for b in blocks if b["text"].strip())
        if rotate:
            for w in words:
                w.left, w.top, w.width, w.height = _map_box_back((w.left, w.top, w.width, w.height), rotate, orig_w, orig_h)
        if scale < 1:  # the boxes belong to the page as it is
            for w in words:
                w.left, w.top, w.width, w.height = (round(v / scale) for v in (w.left, w.top, w.width, w.height))
        confidence = self._average_confidence(words)
        return OcrPageResult(
            page_number=0,
            text=text,
            source="ocr" if text.strip() else "none",
            lang=resolved_lang,
            confidence=confidence,
            words=words,
            notes=notes,
            engine="tesseract",
            engine_info=_tesseract_info(),
        )

    def ocr_image_file_ppocr(self, image_path: Path, lang: str) -> OcrPageResult:
        """PP-OCR reading of one image (Japanese / Simplified Chinese only).
        Words are whole lines/columns: order them with line_boxes=True.
        Raises PpocrUnavailable for other languages or missing/changed models."""
        from . import ppocr_engine

        eng = ppocr_engine.engine_for(lang)
        with Image.open(image_path) as im:
            rgb = _to_tesseract_image(im).convert("RGB")
        lines = eng.read(rgb)
        words = [OcrWord(text=x["text"], confidence=x["confidence"], left=x["box"][0], top=x["box"][1],
                         width=x["box"][2] - x["box"][0], height=x["box"][3] - x["box"][1]) for x in lines]
        text = "\n".join(w.text for w in words)
        return OcrPageResult(page_number=0, text=text, source="ocr" if text.strip() else "none", lang=lang,
                             confidence=self._average_confidence(words), words=words,
                             notes=["Read with PP-OCRv5 (local, optional engine)."],
                             engine="ppocr", engine_info=dict(eng.info))

    # Measured 20 Dec: Tesseract's automatic page layout (psm 3) with the Korean
    # model returned NOTHING for two clean printed lines that each read
    # perfectly alone, and for real webtoon pictures with clear bubbles. Block
    # mode (psm 6) read them at 86-97 confidence, while on art-only pictures
    # it produced only noise at <= 58. So: Korean only, only when the page
    # pass found nothing, and only confident words that contain Hangul.
    KOREAN_BLOCK_MIN_CONF = 75.0
    _HANGUL = re.compile(r"[\uac00-\ud7a3]")

    def _korean_block_fallback(self, image: Image.Image, lang: str) -> list[OcrWord]:
        if "kor" not in lang.split("+"):
            return []
        # Second try: the red channel. Webtoon "system windows" are light text
        # on blue; in the red channel the blue turns dark and the text stays
        # bright (measured 20 Dec: 2 real system windows read this way, art-only
        # pictures still empty).
        for variant in (image, image.convert("RGB").getchannel("R")):
            words = self._korean_block_words(variant, lang)
            if words:
                return words
        return []

    def _korean_block_words(self, image: Image.Image, lang: str) -> list[OcrWord]:
        import pytesseract

        try:
            d = tesseract_call(pytesseract.image_to_data, image, lang=lang, config="--psm 6", kind="page",
                               output_type=pytesseract.Output.DICT)
        except OcrTimeout:
            raise
        except Exception:  # noqa: BLE001 - an extra attempt; the page pass result stands
            return []
        out: list[OcrWord] = []
        for i, txt in enumerate(d.get("text", [])):
            txt = (txt or "").strip()
            try:
                conf = float(d["conf"][i])
            except (TypeError, ValueError):
                continue
            if not txt or conf < self.KOREAN_BLOCK_MIN_CONF or not self._HANGUL.search(txt):
                continue
            line = int(d.get("par_num", [0])[i] or 0) * 1000 + int(d.get("line_num", [0])[i] or 0)
            out.append(OcrWord(text=txt, confidence=conf, left=int(d["left"][i]), top=int(d["top"][i]),
                               width=int(d["width"][i]), height=int(d["height"][i]),
                               block=int(d.get("block_num", [0])[i] or 0), line=line))
        return out

    def _read_bubbles(self, image: Image.Image, lang: str,
                      words: list[OcrWord]) -> tuple[list[OcrWord], str | None]:
        """Comic pages: read each speech bubble on its own (Tesseract's page
        layout pass often skips text inside drawn outlines). Words the page
        pass read well are kept; a bubble's reading replaces only missing or
        poorly read words inside it. Not a comic page -> unchanged."""
        from . import bubble_ocr

        if "jpn" in lang:
            # Japanese already runs in sparse-text mode; measured on a real
            # manga page the extra per-bubble pass only added fragments and
            # took 10x longer. (Chinese differs: measured on rendered manhua
            # pages the page pass missed 2 of 5 bubbles and the bubble pass
            # read all of them — psm 6 for wide bubbles, psm 5 for tall
            # vertical-text bubbles.)
            return words, None
        try:
            bubbles = bubble_ocr.find_bubbles(image)
        except Exception:  # noqa: BLE001
            return words, None
        # One bubble alone is read only when the page pass found no text at
        # all (measured 20 Dec on a real Korean webtoon: 3 pictures with a
        # single bubble were saved as "no text"; on pages with other text a
        # lone light region is too often a panel's open area).
        page_empty = not any((w.text or "").strip() for w in words)
        big = page_empty and not bubbles
        if big:
            bubbles = bubble_ocr.find_bubbles(image, big=True)
        if not bubbles or (len(bubbles) < 2 and not page_empty):
            return words, None
        import pytesseract

        tess_lang, _sparse = japanese_ocr_settings(lang)
        cjk = "chi_" in lang
        out = list(words)
        replaced = 0

        def within(bub: dict, ws: list[OcrWord]) -> tuple[list[OcrWord], bool]:
            l, t, r, b = bub["box"]
            inside = [w for w in ws if l <= w.left + w.width / 2 <= r and t <= w.top + w.height / 2 <= b]
            return inside, bool(inside) and sum(w.confidence for w in inside) / len(inside) >= 75

        def psm(bub: dict) -> str:
            l, t, r, b = bub["box"]
            return "--psm 5" if cjk and (b - t) > 1.3 * (r - l) else "--psm 6"

        def read(bub: dict) -> dict:
            return tesseract_call(pytesseract.image_to_data, bubble_ocr.bubble_crop(image, bub), kind="bubble",
                                  lang=tess_lang, config=psm(bub), output_type=pytesseract.Output.DICT)

        # The runs side by side (28 Dec; a bubble was read after the other), the
        # results taken in the same order as before.
        runs = {k: _bubbles.submit(read, bub) for k, bub in enumerate(bubbles) if not within(bub, words)[1]}
        for k, bub in enumerate(bubbles):
            l, t, r, b = bub["box"]
            inside, fine = within(bub, out)
            if fine:
                continue  # already read well
            config = psm(bub)
            try:
                d = runs[k].result() if k in runs else read(bub)
            except OcrTimeout:
                for f in runs.values():
                    f.cancel()
                raise  # a stopped bubble is not "nothing in it": the whole picture fails and can be retried
            except Exception:  # noqa: BLE001
                continue
            new = []
            for i, txt in enumerate(d.get("text", [])):
                txt = (txt or "").strip()
                try:
                    conf = float(d["conf"][i])
                except (TypeError, ValueError):
                    conf = -1.0
                if not txt or conf < 30:
                    continue
                line = int(d.get("par_num", [0])[i] or 0) * 1000 + int(d.get("line_num", [0])[i] or 0)
                new.append(OcrWord(text=txt, confidence=conf, left=l + int(d["left"][i]), top=t + int(d["top"][i]),
                                   width=int(d["width"][i]), height=int(d["height"][i]), block=10000 + k, line=line))
            if big and not bubble_ocr.sure_lettering([(w.text, w.confidence) for w in new]):
                continue  # a drawing
            if not new:
                continue
            if config == "--psm 5":
                # Vertical columns: Tesseract gives the characters in reading
                # order; position sorting would scramble them, so each column
                # (its "line") becomes one word, columns right to left.
                new = _merge_vertical_columns(new, 10000 + k)
            if inside and sum(len(w.text) for w in new) < 0.5 * sum(len(w.text) for w in inside):
                continue  # the bubble pass found less than the page pass: keep the page pass
            out = [w for w in out if w not in inside] + new
            replaced += 1
        if not replaced:
            return words, None
        return out, (f"{replaced} speech bubble(s) read one by one (text inside drawn outlines is often skipped "
                     f"by the page-level pass){'; vertical bubbles read as columns' if cjk else ''}.")

    def _read_page(self, image: Image.Image, resolved: str, *, strict: bool = False
                   ) -> tuple[str, str, list[str], list[OcrWord]]:
        """(text, language, notes, words) of one page picture: from ONE
        Tesseract run when that is exactly equivalent (measured
        22 Dec), else from the two separate passes."""
        both = ocr_text_and_data(image, resolved)
        if both is not None:
            return both[0], resolved, [], self._words_from_data(both[1])
        text, resolved_lang, notes = ocr_image(image, lang=resolved)
        return text, resolved_lang, notes, self._extract_words(image, resolved_lang, strict=strict)

    def _extract_words(self, image: Image.Image, lang: str, *, strict: bool = False) -> list[OcrWord]:
        """Use pytesseract image_to_data for word boxes + confidence."""
        import pytesseract  # local import to avoid hard cost at import time

        try:
            tess_lang, config = japanese_ocr_settings(lang)
            data = tesseract_call(pytesseract.image_to_data, image, lang=tess_lang, config=config,
                                  output_type=pytesseract.Output.DICT)
        except OcrTimeout:
            raise  # never "no words": nothing may be saved for a run that was stopped
        except Exception as e:
            if strict:
                # Tesseract worked on a blank picture (measured: empty data, no
                # error), so an error here is a failed run, not "no words".
                raise OcrError(f"Tesseract failed while finding the words' positions: {e}") from e
            return []
        return self._words_from_data(data)

    @staticmethod
    def _words_from_data(data: dict[str, Any]) -> list[OcrWord]:
        words: list[OcrWord] = []
        n = len(data.get("text", []))
        for i in range(n):
            txt = (data["text"][i] or "").strip()
            if not txt:
                continue
            try:
                conf = float(data["conf"][i])
            except (TypeError, ValueError):
                conf = -1.0
            try:
                left = int(data["left"][i]); top = int(data["top"][i])
                w = int(data["width"][i]); h = int(data["height"][i])
            except (TypeError, ValueError):
                continue
            try:
                block = int(data.get("block_num", [0] * n)[i]); line = int(data.get("par_num", [0] * n)[i]) * 1000 + int(data.get("line_num", [0] * n)[i])
            except (TypeError, ValueError):
                block, line = 0, 0
            words.append(OcrWord(text=txt, confidence=conf, left=left, top=top, width=w, height=h, block=block, line=line))
        return words

    # ---- public API ----
    def ocr_page(
        self,
        manga_id: str,
        page_number: int,
        image_path: Path,
        lang: str | None = None,
        use_cache: bool = True,
        force: bool = False,
        reading_direction: str | None = None,
        webtoon: bool = False,
        engine: str = "tesseract",
        language: dict | None = None,
        keep_better: bool = False,
        reading: OcrPageResult | None = None,
    ) -> OcrPageResult:
        """OCR a manga page, with cache support.

        ``language``: the page_language decision ``lang`` came from; saved with
        the reading. ``keep_better``: the new reading replaces a saved one only
        when it is not clearly worse (refreshes nobody asked for page by page).
        ``reading``: this page's reading, already made (same_again).

        ``engine``: "tesseract" (default) or "ppocr" (only when
        ``ppocr_engine.ENABLED`` and only for its languages). A cached result
        from a DIFFERENT engine is not returned as if it were this engine's.

        If `force` is False and a cached result exists, return it (cached=True).
        Otherwise run OCR, save to cache, and return.
        """
        if not _is_valid_manga_id(manga_id):
            raise LibraryError(f"Invalid manga id: {manga_id!r}")
        if not image_path.is_file():
            return OcrPageResult(
                page_number=page_number, text="", source="none",
                notes=[f"Page image not found: {image_path}"],
            )

        if engine == "ppocr":
            from . import ppocr_engine

            if not ppocr_engine.ENABLED:
                raise OcrError("PP-OCR is not enabled in this app yet.")
            if not ppocr_engine.supports(lang):
                raise OcrError(f"PP-OCR is only used for Japanese and Simplified Chinese, not {lang!r}.")
        elif engine != "tesseract":
            raise OcrError(f"Unknown OCR engine {engine!r}")

        before = self._load_cache(manga_id, page_number)
        if use_cache and not force:
            # ("tesseract" = the app's own choice: every saved reading is one.)
            if before is not None and engine in ("tesseract", before.engine or "tesseract"):
                return before

        if engine == "ppocr":
            result = self.ocr_image_file_ppocr(image_path, lang)
        else:
            result = reading or self.ocr_image_file(image_path, lang=lang)
        result.page_number = page_number
        layout = page_layout(image_path, result.words, result.lang, reading_direction, webtoon,
                             line_boxes=result.engine == "ppocr")
        result.layout = layout
        result.text, order_notes = reader_text_order(result.text, result.words, result.lang, layout,
                                                     reading_direction, webtoon, result.engine or engine)
        result.notes.extend(order_notes)
        result.language = language
        now = self._load_cache(manga_id, page_number)
        if now is not None and now != before and (USER_CORRECTED in now.notes or not force):
            return now  # corrected (or read) by someone else while this ran: the newer state stays
        if keep_better and now is not None and now.text.strip() and result.text.strip():
            from . import page_language

            old = page_language.quality(now.words, now.lang)
            if old > 1.25 * page_language.quality(result.words, result.lang):
                now.notes = [*now.notes, "The earlier reading was kept: a new one was less sure of the text."]
                return now
        if result.text.strip():
            self._save_cache(result, manga_id)
        elif (engine == "tesseract" and self._load_cache(manga_id, page_number) is None
              and (reading is not None or self._confirmed_no_text(image_path, lang))):  # (``reading`` was strict already)
            # A page Tesseract read and found no text on (21 Dec): saved, so it
            # is not read again on every visit (0.7-0.8 s each, measured).
            # Never over an existing reading: a re-run that comes back empty
            # keeps the old text, as before. The narration fingerprint ignores
            # an empty reading (story_service.page_inputs_fingerprint), so no
            # saved narration becomes "out of date" because of it.
            self._save_cache(result, manga_id)
        return result

    def _confirmed_no_text(self, image_path: Path, lang: str | None) -> bool:
        """The lenient reading came back empty: was that a run that really
        finished, or a failure that looks the same (Tesseract missing or
        crashed, word positions failed)? One strict read decides; any doubt
        means "not confirmed" and nothing is saved (the page is read again
        next time, exactly as before 21 Dec). Only ever runs once per page:
        a confirmed empty reading is saved."""
        try:
            again = self.ocr_image_file(image_path, lang=lang, strict=True)
        except Exception:  # noqa: BLE001 - OcrError, OcrTimeout or anything else: not confirmed
            return False
        return not (again.text or "").strip()

    def reprocess_page(self, manga_id: str, page_number: int, image_path: Path, lang: str | None = None,
                       reading_direction: str | None = None) -> OcrPageResult:
        """Force re-OCR of a page, replacing the cache."""
        return self.ocr_page(manga_id, page_number, image_path, lang=lang, use_cache=False, force=True,
                             reading_direction=reading_direction)

    def available_languages(self) -> list[str]:
        return list(available_languages())

    def tesseract_available(self) -> bool:
        return tesseract_available()


# Singleton
ocr_service = OcrService()


def reader_text_order(text: str, words: Any, lang: str | None, layout: dict[str, Any] | None,
                      reading_direction: str | None, webtoon: bool, engine: str = "tesseract") -> tuple[str, list[str]]:
    """The Manga Reader's reading-order rules for one page's OCR text (moved
    here unchanged from ``ocr_page`` on 21 Dec so Magic Copy-Paste uses the
    SAME rules: before, Magic kept Tesseract's raw order whenever no panels
    were found). Returns the text in reading order and the notes saying how."""
    notes: list[str] = []
    if engine == "ppocr":
        if layout and layout["text"].strip():
            text = layout["joiner"].join(b["text"] for b in layout["blocks"])
            notes.append(ORDER_NOTE)
    elif layout and layout["method"] == "panels" and layout["text"].strip():
        # Real panels found: read panel by panel in the page's direction.
        text = layout["joiner"].join(b["text"] for b in layout["blocks"])
        notes.append(
            f"Text put in reading order from the page's {layout['panels']} panels "
            f"({'right to left' if layout['direction'] == 'rtl' else 'left to right'}"
            f"{', top to bottom as one strip' if webtoon else ''}); order confidence "
            f"{round(layout['order_confidence'] * 100)}%"
            + (f", {len(layout['uncertain'])} uncertain spot(s) marked" if layout["uncertain"] else "") + ".")
        notes.append(ORDER_NOTE)
    elif "jpn" in (lang or ""):
        ordered = japanese_reading_order(words)
        if ordered and ordered.strip():
            text = ordered
            notes.append("Japanese text put in manga reading order (bubbles right to left, "
                                "vertical columns right to left); furigana left out.")
            notes.append(ORDER_NOTE)
    elif reading_direction == "rtl":
        ordered = reading_order_text(words, "rtl")
        if ordered and ordered.strip():
            text = ordered
            notes.append("Text blocks put in right-to-left manga reading order.")
            notes.append(ORDER_NOTE)
    else:
        # Left-to-right: reorder only clear comic layouts; novels and
        # ambiguous pages keep the OCR engine's own order unchanged.
        ordered = ltr_comic_order_text(words)
        if ordered and ordered.strip():
            text = ordered
            notes.append("Comic layout detected: text blocks put in left-to-right panel order.")
            notes.append(ORDER_NOTE)
    return text, notes
