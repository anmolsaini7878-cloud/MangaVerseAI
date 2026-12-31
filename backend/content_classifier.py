"""Multi-signal content classification for the universal import (R5, owner
requirement 2026-12-12).

The reader choice never rests on one signal. Each file is reduced to EVIDENCE
from independent signal families, and every decision lists the evidence used:

- structure   : file format facts — EPUB fixed layout / page-progression-direction,
                ComicInfo.xml, PDF viewer direction, outline/TOC, chapter folders
- layout      : per-page geometry from the actual pixels — aspect ratio, panel
                count (gutter XY-cut), single-column strips, seamless joins
                between consecutive images (vertical scroll)
- text        : text regions found in the pixels (block texture) and their
                orientation (vertical columns vs horizontal lines), text-layer
                density, line/paragraph patterns, dialogue marks, numbered
                headings, lettering case (Western comics letter in CAPITALS)
- images      : how pictures are distributed through a text book
- chapters    : chapter count, numbering, size
- language    : metadata / text script (supporting evidence ONLY)

Rules the owner set:
- colour is measured for the report but is NEVER used to decide manga/manhwa/manhua;
- language or country alone never decides an origin: an origin label (Japanese
  manga, Korean manhwa, Chinese manhua) needs agreement from at least two
  different signal families, otherwise the item is a "comic (origin not
  determined)" — still opened in the Manga Reader;
- below the confidence threshold the result is a RECOMMENDATION and the UI
  offers the other reader (no re-upload needed).

Everything here is local (Pillow + numpy + pypdf); no network, no AI calls.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, field
from typing import Any, Iterable
from xml.etree import ElementTree as ET

import numpy as np
from PIL import Image

AUTO_CONFIDENCE = 0.70      # at/above: "selected automatically"
MEDIUM_CONFIDENCE = 0.50    # below: "recommendation (uncertain)"
SAMPLE_IMAGES = 10
# Lettering-shape signal (22 Dec): measured on real pages, horizontal comics
# gave 17-47 wide words and 0 tall ones; Japanese manga 3-5 wide (below this).
LETTERING_WORDS_MIN = 15
# ...and consistently: Korean manhwa ~12 wide words per picture read, Japanese
# manga ~1.3 (6 pictures of a real raw gave 8 wide, 1 tall).
LETTERING_PER_PICTURE = 4
WORK_WIDTH = 360            # pixels; analysis runs on small greyscale copies

KIND_LABELS = {
    "manga": "Japanese manga",
    "manhwa": "Korean manhwa",
    "manhua": "Chinese manhua",
    "webtoon": "Vertical webtoon",
    "western_comic": "Western comic",
    "graphic_novel": "Graphic novel",
    "comic": "Comic / manga (origin not determined)",
    "novel": "Novel",
    "light_novel": "Light novel",
    "web_novel": "Web novel",
    "illustrated_book": "Illustrated book",
    "document": "Text document",
}
PAGE_KINDS = {"manga", "manhwa", "manhua", "webtoon", "western_comic", "graphic_novel", "comic"}


@dataclass
class Evidence:
    family: str      # structure | layout | text | images | chapters | language
    signal: str      # short machine name
    detail: str      # plain-language explanation shown to the user
    supports: str    # what it points to (a kind, "pages", "text", "rtl", "ja", ...)
    weight: float = 1.0

    def as_dict(self) -> dict[str, Any]:
        return {"family": self.family, "signal": self.signal, "detail": self.detail,
                "supports": self.supports, "weight": round(self.weight, 2)}


@dataclass
class Facts:
    """What a format adapter could find out (all optional)."""
    fmt: str = ""
    page_images: list[Image.Image] = field(default_factory=list)   # sampled, in order
    total_pages: int = 0
    text_chars_per_page: list[int] = field(default_factory=list)   # PDF text layer
    text: str = ""                                                  # body text (books)
    chapters: list[dict[str, Any]] = field(default_factory=list)   # [{title, chars}]
    images_in_text: int = 0                                         # pictures inside a text book
    text_docs: int = 0
    docs_with_images: int = 0
    direction_hint: str | None = None                               # rtl / ltr from structure
    direction_source: str = ""
    fixed_layout: bool = False
    metadata_language: str = ""
    comicinfo_manga: str | None = None                              # ComicInfo <Manga>
    title: str = ""
    chapter_folders: int = 0
    protected_note: str = ""
    text_access: str = ""        # pdf_access: open / copy / accessibility / none / locked
    # Lettering read INSIDE the page pictures (22 Dec, reading_direction.detect
    # only): its language is one signal like any other language, and its text
    # is used only for the capital-letter lettering check, never as book text.
    picture_language: str | None = None
    picture_text: str = ""
    # Shape of the confident multi-character words read there: wide boxes =
    # horizontal lettering, tall = vertical. Used only when the page-level
    # text regions do not show an orientation (see _page_kind).
    picture_words_horizontal: int = 0
    picture_words_vertical: int = 0
    picture_samples: int = 0


# --------------------------------------------------------------------- pixels
def _grey(img: Image.Image, width: int = WORK_WIDTH) -> np.ndarray:
    im = img.convert("L")
    w, h = im.size
    if w > width:
        im = im.resize((width, max(1, round(h * width / w))), Image.BILINEAR)
    return np.asarray(im, dtype=np.int16)


def _colourfulness(img: Image.Image) -> float:
    im = img.convert("RGB")
    im.thumbnail((200, 200))
    a = np.asarray(im, dtype=np.int16)
    return float(np.mean(a.max(axis=2) - a.min(axis=2)) / 255.0)


def _background(g: np.ndarray) -> int:
    border = np.concatenate([g[:3].ravel(), g[-3:].ravel(), g[:, :3].ravel(), g[:, -3:].ravel()])
    return 255 if np.median(border) >= 128 else 0


def _art_fraction(sub: np.ndarray, bg: int, cell: int = 6) -> float:
    """Share of small cells that are filled (far from the paper colour) and
    smooth (no stroke/paper alternation) — shading, screentone, solid fills,
    photographs. Lines of text never form such cells."""
    h, w = sub.shape
    gh, gw = h // cell, w // cell
    if gh == 0 or gw == 0:
        return 0.0
    t = sub[: gh * cell, : gw * cell].reshape(gh, cell, gw, cell).swapaxes(1, 2).reshape(gh, gw, -1)
    mean, std = t.mean(axis=2), t.std(axis=2)
    filled = np.abs(mean - bg) > 90
    return float((filled & (std < 38)).mean())


def _gutters(profile_ok: np.ndarray, min_run: int) -> list[tuple[int, int]]:
    """Content spans separated by runs (>= min_run) of gutter lines."""
    spans, start, run = [], None, 0
    for i, ok in enumerate(profile_ok):
        if ok:
            run += 1
            if start is not None and run >= min_run:
                spans.append((start, i - run + 1))
                start = None
        else:
            if start is None:
                start = i
            run = 0
    if start is not None:
        spans.append((start, len(profile_ok)))
    return [s for s in spans if s[1] - s[0] >= 4]


def _panels(g: np.ndarray, bg: int, depth: int = 0) -> list[tuple[int, int, int, int]]:
    """Recursive XY-cut on gutter lines: rows/columns that are (almost) all
    background. Returns leaf boxes (y0, y1, x0, x1) in page coordinates."""
    h, w = g.shape
    near = np.abs(g - bg) <= 28
    rows = near.mean(axis=1) >= 0.97
    cols = near.mean(axis=0) >= 0.97
    min_run = max(4, round(min(h, w) * 0.012))  # wider than a word space
    rspans = _gutters(rows, min_run)
    cspans = _gutters(cols, min_run)
    if depth >= 4:
        return [(0, h, 0, w)]
    if len(rspans) > 1:
        out = []
        for y0, y1 in rspans:
            out += [(y0 + a, y0 + b, c, d) for a, b, c, d in _panels(g[y0:y1], bg, depth + 1)]
        return out
    if len(cspans) > 1:
        out = []
        for x0, x1 in cspans:
            out += [(a, b, x0 + c, x0 + d) for a, b, c, d in _panels(g[:, x0:x1], bg, depth + 1)]
        return out
    if rspans and cspans:
        (y0, y1), (x0, x1) = rspans[0], cspans[0]
        if (y1 - y0) < h - 2 or (x1 - x0) < w - 2:  # trim margins and look again
            return [(y0 + a, y0 + b, x0 + c, x0 + d) for a, b, c, d in _panels(g[y0:y1, x0:x1], bg, depth + 1)]
    return [(0, h, 0, w)]


def _text_blocks(g: np.ndarray, block: int = 12) -> np.ndarray:
    """Boolean grid: blocks with text-like texture — almost only paper and ink
    (few midtones), several ink strokes, many light/dark transitions."""
    h, w = g.shape
    gh, gw = h // block, w // block
    if gh == 0 or gw == 0:
        return np.zeros((0, 0), dtype=bool)
    t = g[: gh * block, : gw * block].reshape(gh, block, gw, block).swapaxes(1, 2)
    ink = t < 100
    paper = t > 190
    mid = ~(ink | paper)
    ink_f = ink.mean(axis=(2, 3))
    paper_f = paper.mean(axis=(2, 3))
    mid_f = mid.mean(axis=(2, 3))
    trans = (np.abs(np.diff(ink.astype(np.int8), axis=3)).sum(axis=(2, 3))) / (block * block)
    return (ink_f > 0.06) & (ink_f < 0.45) & (paper_f > 0.45) & (mid_f < 0.18) & (trans > 0.10)


def _components(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    """Connected groups on the block grid: (y0, y1, x0, x1, cells)."""
    seen = np.zeros_like(mask, dtype=bool)
    out = []
    H, W = mask.shape
    for y in range(H):
        for x in range(W):
            if not mask[y, x] or seen[y, x]:
                continue
            stack = [(y, x)]
            seen[y, x] = True
            ys, xs, n = [y, y], [x, x], 0
            while stack:
                cy, cx = stack.pop()
                n += 1
                ys[0], ys[1] = min(ys[0], cy), max(ys[1], cy)
                xs[0], xs[1] = min(xs[0], cx), max(xs[1], cx)
                for ny, nx in ((cy + 1, cx), (cy - 1, cx), (cy, cx + 1), (cy, cx - 1)):
                    if 0 <= ny < H and 0 <= nx < W and mask[ny, nx] and not seen[ny, nx]:
                        seen[ny, nx] = True
                        stack.append((ny, nx))
            out.append((ys[0], ys[1] + 1, xs[0], xs[1] + 1, n))
    return out


def _bubble_text(g: np.ndarray) -> tuple[int, int, int]:
    """Speech bubbles / caption boxes: enclosed white regions that hold ink.
    Returns (bubbles, vertical, horizontal) where the orientation comes from
    the shape of the ink inside each bubble (tall = vertical columns)."""
    h2 = g[::2, ::2]
    white = h2 >= 232
    H, W = white.shape
    page = H * W
    out = [0, 0, 0]
    for y0, y1, x0, x1, n in _components(white):
        bh, bw = y1 - y0, x1 - x0
        if not (0.002 * page <= n <= 0.12 * page) or y0 == 0 or x0 == 0 or y1 >= H or x1 >= W:
            continue
        if n / max(1, bh * bw) < 0.45 or bh < 6 or bw < 6:
            continue
        # ink inside the inner part (skips the outline), full resolution
        Y0, Y1 = (y0 + bh * 0.12) * 2, (y1 - bh * 0.12) * 2
        X0, X1 = (x0 + bw * 0.12) * 2, (x1 - bw * 0.12) * 2
        inner = g[int(Y0):int(Y1), int(X0):int(X1)]
        ink = inner < 120
        frac = ink.mean() if ink.size else 0
        if ink.sum() < 15 or not (0.02 <= frac <= 0.40):
            continue
        ys, xs = np.nonzero(ink)
        ih, iw = ys.max() - ys.min() + 1, xs.max() - xs.min() + 1
        out[0] += 1
        if ih >= 1.25 * iw:
            out[1] += 1
        elif iw >= 1.25 * ih:
            out[2] += 1
    return out[0], out[1], out[2]


def _line_pattern(g: np.ndarray) -> tuple[float, float, int]:
    """(fraction of page height in text-line bands, line-height consistency,
    number of lines). Works on a higher-resolution copy with a threshold
    relative to the paper colour, so thin grey body text still counts; the
    consistency is measured on line HEIGHTS, so paragraph gaps do not matter."""
    if float(np.median(g)) < 110:  # light text on a dark ("night mode") page
        g = 255 - g
    paper = float(np.percentile(g, 90))
    if paper < 128:
        return 0.0, 0.0, 0
    dark = g < min(paper - 45, 170)
    rows = dark.mean(axis=1)
    # Relative threshold: in tightly set text the rows between lines still hold
    # a few ascenders/descenders, so split at the valleys of the profile.
    busy = rows[rows > 0.008]
    on = rows > max(0.008, 0.3 * float(np.percentile(busy, 75))) if busy.size else rows > 0.008
    bands, start = [], None
    for i, v in enumerate(on):
        if v and start is None:
            start = i
        elif not v and start is not None:
            bands.append((start, i))
            start = None
    if start is not None:
        bands.append((start, len(on)))
    max_h = max(6, g.shape[0] // 30)
    thin = [(a, b) for a, b in bands if 3 <= b - a <= max_h
            and 0.08 <= dark[a:b].mean() <= 0.45 and dark[a:b].any(axis=0).mean() >= 0.25]
    if len(thin) < 6:
        return 0.0, 0.0, len(thin)
    hs = np.array([b - a for a, b in thin], dtype=float)
    consistency = 1.0 - min(1.0, float(np.std(hs) / max(1.0, np.mean(hs))))
    cover = sum(b - a for a, b in thin) / g.shape[0]
    return cover, consistency, len(thin)


@dataclass
class PageStats:
    aspect: float
    panels: int
    text_regions: int
    vertical_text: int
    horizontal_text: int
    text_page: bool
    midtone: float
    colour: float
    single_column: bool


def page_stats(img: Image.Image) -> PageStats:
    g = _grey(img)
    h, w = g.shape
    bg = _background(g)
    boxes = []
    for b in _panels(g, bg):
        if (b[1] - b[0]) * (b[3] - b[2]) < 0.015 * h * w:
            continue
        # A panel holds art: filled or shaded areas. Blocks of plain text
        # between paragraph gaps are not panels.
        if _art_fraction(g[b[0]:b[1], b[2]:b[3]], bg) >= 0.12:
            boxes.append(b)
    xs = {(b[2] // max(1, w // 8), b[3] // max(1, w // 8)) for b in boxes}
    cover, reg, lines = _line_pattern(_grey(img, WORK_WIDTH * 2))
    mid = float(((g > 70) & (g < 190)).mean())
    text_page = lines >= 8 and cover > 0.12 and reg > 0.55 and mid < 0.22 and len(boxes) <= 2
    if text_page:
        bubbles, vert, horiz = 0, 0, 0
    else:
        bubbles, vert, horiz = _bubble_text(g)
    return PageStats(aspect=h / max(1, w), panels=len(boxes), text_regions=bubbles, vertical_text=vert,
                     horizontal_text=horiz, text_page=bool(text_page), midtone=mid,
                     colour=_colourfulness(img), single_column=len(xs) <= 1)


def seamless_join(a: Image.Image, b: Image.Image) -> bool:
    """Bottom rows of one image continue into the top rows of the next (a strip
    cut into pieces) — strong vertical-scroll evidence."""
    if a.width != b.width:
        return False
    ga, gb = _grey(a), _grey(b)
    if ga.shape[1] != gb.shape[1]:
        return False
    last, first = ga[-2:].mean(axis=0), gb[:2].mean(axis=0)
    bg = _background(ga)
    content = (np.abs(last - bg) > 40).mean()
    if content < 0.15 or np.std(last) < 15 or np.std(first) < 15:  # plain edge: a margin, not a cut
        return False
    return float(np.mean(np.abs(last - first))) < 10.0


# ------------------------------------------------------------------- text
_CJK_KANA = re.compile(r"[぀-ヿ]")
_HANGUL = re.compile(r"[가-힯]")
_HAN = re.compile(r"[一-鿿]")
_DIALOGUE = re.compile(r"[“”\"「」『』]")
_NUM_HEADING = re.compile(r"^\s*(\d+(\.\d+)+|\d+\.)\s+\S", re.M)
_DOC_WORDS = re.compile(r"\b(Abstract|Introduction|References|Bibliography|Appendix|Table of Contents|Figure \d+|Table \d+)\b")
_JP_HONORIFIC = re.compile(r"\b\w+-(san|kun|chan|sama|senpai|sensei|dono)\b")
_WEB_NOVEL_NOTES = re.compile(r"(Translator'?s? Note|TL ?Note|Editor'?s? Note|Patreon|Discord|advance chapters)", re.I)
_NARRATIVE = re.compile(r"\b(he|she|his|her|him|they|their|i|me|my|said|asked|replied|looked|walked|thought|"
                        r"felt|smiled|whispered|had|was|were)\b", re.I)
_CH_NUM = re.compile(r"(chapter|ch\.?|第)\s*\d+", re.I)


def script_language(text: str) -> str | None:
    sample = text[:20000]
    if not sample:
        return None
    kana, hangul, han = (len(r.findall(sample)) for r in (_CJK_KANA, _HANGUL, _HAN))
    letters = len(re.findall(r"[A-Za-z]", sample))
    deva = len(re.findall(r"[ऀ-ॿ]", sample))
    best = max(("ja", kana * 3 + han * (1 if kana else 0)), ("ko", hangul), ("zh", han if not kana else 0),
               ("en", letters // 3), ("hi", deva), key=lambda t: t[1])
    return best[0] if best[1] > 20 else None


# Frequent little words that are written in one of the two languages only.
_ES_WORDS = frozenset("que qué la el en un los las una por para con pero está esta este esto eso como cómo más muy porque del al "
                      "se su sus es son fue hay ya sí nos les ella ellos usted tengo tiene cuando donde dónde todo "
                      "todos nada quién también aquí ahora señor bien vamos puede ser estoy eres mi tu te lo le".split())
_EN_WORDS = frozenset("the and you that this is are was were with for not have has what your from they she his her "
                      "him who will can all but there here when where why how do did out just know get of to it in "
                      "on be my we if at so then them been would could should".split())


# Little words of French, Portuguese and Italian, which share some of Spanish's.
_NEAR_WORDS = frozenset("je ne pas est des dans avec vous une cette et pour mais sur il elle qui sont ce "
                        "não você uma com para os um isso ele ela meu seu "
                        "che non di sono è per questo della ma ho mio".split()) - _ES_WORDS


def is_spanish(text: str | None) -> bool:
    """Is this Latin-letter text Spanish? (25 Dec: Latin letters were taken as
    English, so a Spanish chapter was spoken untranslated by the English voice.)
    Only on clear evidence: enough of Spanish's own little words, and far more
    than English ones. Accents are not needed (OCR often loses them)."""
    words = re.findall(r"[^\W\d_]+", (text or "")[:20000].lower())
    es = [w for w in words if w in _ES_WORDS]
    en = sum(1 for w in words if w in _EN_WORDS)
    near = sum(1 for w in words if w in _NEAR_WORDS)
    return len(es) >= 5 and len(set(es)) >= 4 and len(es) >= 3 * max(en, near) and len(es) >= 0.12 * len(words)


# ----------------------------------------------------------------- classify
def _add(ev: list[Evidence], *a, **k) -> None:
    ev.append(Evidence(*a, **k))


def classify(f: Facts) -> dict[str, Any]:
    ev: list[Evidence] = []
    stats = [page_stats(im) for im in f.page_images[:SAMPLE_IMAGES]]
    n = len(stats)

    # ---- pages vs text -----------------------------------------------------
    pages_score = text_score = 0.0
    if f.text_chars_per_page:
        med = sorted(f.text_chars_per_page)[len(f.text_chars_per_page) // 2]
        if med >= 400:
            text_score += 2
            _add(ev, "text", "text_layer", f"selectable text on most pages (~{med} characters per page)", "text", 2)
        elif med <= 80:
            pages_score += 1.2
            _add(ev, "text", "no_text_layer", "pages have little or no selectable text", "pages", 1.2)
        else:
            _add(ev, "text", "some_text_layer", f"some selectable text (~{med} characters per page)", "mixed", 0)
    if n:
        sparse = sum(1 for s in stats if s.midtone < 0.03 and not s.text_page and s.panels == 0
                     and s.text_regions <= 1)
        n = max(1, n - sparse) if sparse < n else n
        panel_pages = sum(1 for s in stats if s.panels >= 3 and not s.text_page)
        text_pages = sum(1 for s in stats if s.text_page)
        if panel_pages >= max(1, n * 0.4):
            pages_score += 2.2
            _add(ev, "layout", "panels", f"{panel_pages} of {n} sampled pages are divided into panels", "pages", 2.2)
        bubble_pages = sum(1 for s in stats if s.text_regions >= 1 and not s.text_page)
        if bubble_pages >= max(1, n * 0.4):
            pages_score += 1.8
            _add(ev, "text", "speech_bubbles", f"speech bubbles / captions with text on {bubble_pages} of {n} sampled pages",
                 "pages", 1.8)
        if text_pages >= max(1, n * 0.5):
            text_score += 2.2
            _add(ev, "layout", "text_pages", f"{text_pages} of {n} sampled pages are evenly spaced lines of text", "text", 2.2)
        elif text_pages == 0 and not f.text:
            pages_score += 0.8
            _add(ev, "layout", "no_text_pages", "no sampled page looks like a page of running text", "pages", 0.8)
    if f.fixed_layout:
        pages_score += 1.5
        _add(ev, "structure", "fixed_layout", "the EPUB is fixed-layout (each page is a picture)", "pages", 1.5)
    if f.text.strip():
        words = len(f.text.split())
        # Text per unit: sampled PDF pages, or EPUB/TXT documents/chapters.
        units = len(f.text_chars_per_page) if f.fmt == "pdf" else (f.text_docs or len(f.chapters) or 1)
        per_doc = len(f.text) / max(1, units)
        if words > 3000 and per_doc > 600:
            text_score += 2.5
            _add(ev, "text", "running_text", f"{words:,} words of running text", "text", 2.5)
        elif f.fmt == "epub" and f.docs_with_images and per_doc < 150:
            pages_score += 2
            _add(ev, "images", "picture_pages", "each document is a picture with almost no text", "pages", 2)
    if f.fmt == "epub" and not f.fixed_layout and not f.page_images and f.text:
        text_score += 1.5
        _add(ev, "structure", "reflowable_text_epub", "a reflowable EPUB of text (no page pictures)", "text", 1.5)
    if f.comicinfo_manga is not None:
        pages_score += 1.5
        _add(ev, "structure", "comicinfo", f"ComicInfo.xml (Manga = {f.comicinfo_manga or 'not set'})", "pages", 1.5)
    if f.fmt in ("cbz", "zip", "images") and not f.text:
        pages_score += 0.8
        _add(ev, "structure", "image_container", "the file is a set of page images", "pages", 0.8)
    if f.protected_note:
        _add(ev, "structure", "protected_pdf", f.protected_note, "pages", 0)
    if f.text_access == "accessibility":
        from .pdf_access import NOTES

        _add(ev, "structure", "accessibility_text", NOTES["accessibility"], "text", 0)
    if f.fmt == "txt":
        text_score += 3
        _add(ev, "structure", "plain_text", "a file of running text", "text", 3)

    total = pages_score + text_score
    if total == 0:
        reader, conf = ("books" if f.text else "manga"), 0.4
    else:
        reader = "manga" if pages_score >= text_score else "books"
        conf = max(pages_score, text_score) / total
        conf = min(0.97, conf * min(1.0, 0.55 + total / 8))  # little evidence -> lower confidence

    # ---- specific kind ------------------------------------------------------
    lang = (f.metadata_language or "").split("-")[0].lower()
    text_lang = script_language(f.text) if f.text else (f.picture_language or None)
    if reader == "manga":
        kind, kconf, mode, direction = _page_kind(f, stats, ev, lang or (text_lang or ""))
    else:
        kind, kconf, mode, direction = _text_kind(f, ev, lang or (text_lang or ""))
    colour = round(float(np.mean([s.colour for s in stats])), 3) if stats else None

    final = round(conf * (0.75 + 0.25 * kconf), 3)
    level = "high" if final >= AUTO_CONFIDENCE else "medium" if final >= MEDIUM_CONFIDENCE else "low"
    other = "books" if reader == "manga" else "manga"
    return {
        "reader": reader,
        "kind": kind,
        "kind_label": KIND_LABELS[kind],
        "reading_mode": mode,
        # How it is first shown. Pictures more than twice as high as wide are too small to read as one
        # page on the screen: they are scrolled, also when their lettering says manga. Only the view;
        # the direction and the way the page is read (reading_mode) stay as they were found.
        "view": "vertical" if reader == "manga" and any(e.signal == "tall_strips" for e in ev) else mode,
        "direction": direction,
        "confidence": final,
        "level": level,
        "auto_selected": level == "high",
        "recommendation": None if level == "high" else
        f"Recommended: {KIND_LABELS[kind]} in the {'Manga' if reader == 'manga' else 'Books'} Reader — "
        f"the evidence is not conclusive, so you can open it in the {'Books' if other == 'books' else 'Manga'} Reader instead.",
        "evidence": [e.as_dict() for e in ev],
        "reason": "; ".join(e.detail for e in sorted(ev, key=lambda e: -e.weight)[:3]) or "not enough evidence",
        "measured": {"sampled_pages": n, "colourfulness": colour,
                     "note": "colour is reported only; it is never used to decide manga/manhwa/manhua"},
        "language": lang or text_lang,
        # Simplified vs Traditional, only from a language tag or the book's own
        # text (OCR cannot tell them apart — see zh_variant). None = unknown.
        "chinese_script": _chinese_script(f, lang or text_lang),
    }


def _chinese_script(f: Facts, lang: str | None) -> dict[str, Any] | None:
    if lang != "zh":
        return None
    from . import zh_variant

    return zh_variant.detect(f.metadata_language, f.text)


def _page_kind(f: Facts, stats: list[PageStats], ev: list[Evidence], lang: str):
    n = len(stats)
    tall = sum(1 for s in stats if s.aspect >= 2.2)
    imgs = f.page_images[:SAMPLE_IMAGES]
    joins = sum(1 for a, b in zip(imgs, imgs[1:]) if seamless_join(a, b))
    single_col = sum(1 for s in stats if s.single_column)
    webtoon = 0.0
    if n and tall >= n * 0.5:
        webtoon += 2.5
        _add(ev, "layout", "tall_strips", f"{tall} of {n} images are tall strips (height ≥ 2.2 × width)", "webtoon", 2.5)
    pairs = max(1, len(imgs) - 1)
    if joins >= 2 or (joins and pairs <= 2):
        webtoon += 1.5 + min(1.0, joins / pairs)
        _add(ev, "layout", "seamless_join", f"{joins} consecutive image pair(s) continue each other (one cut-up strip)", "webtoon", 1.5)
    widths = {im.width for im in imgs}
    # Same width means something only for loose images (every PDF page has it).
    if f.fmt != "pdf" and n >= 3 and single_col >= n * 0.8 and len(widths) == 1:
        webtoon += 1.0
        _add(ev, "layout", "single_column", "every image has the same width and one column of full-width panels",
             "webtoon", 1.0)

    vert = sum(s.vertical_text for s in stats)
    horiz = sum(s.horizontal_text for s in stats)
    orient = None
    if vert + horiz >= 4:
        if vert >= 1.8 * horiz:
            orient = "vertical"
            _add(ev, "text", "vertical_text", f"text regions run in vertical columns ({vert} vs {horiz} horizontal)", "vertical", 1)
        elif horiz >= 1.8 * vert:
            orient = "horizontal"
            _add(ev, "text", "horizontal_text", f"text regions run in horizontal lines ({horiz} vs {vert} vertical)", "horizontal", 1)

    if orient is None and f.picture_words_horizontal >= LETTERING_WORDS_MIN \
            and f.picture_words_horizontal >= 5 * f.picture_words_vertical \
            and f.picture_words_horizontal >= LETTERING_PER_PICTURE * max(1, f.picture_samples):
        orient = "horizontal"
        _add(ev, "text", "horizontal_lettering",
             f"the words read inside the pictures run in horizontal lines ({f.picture_words_horizontal} wide vs "
             f"{f.picture_words_vertical} tall)", "horizontal", 1)
    if orient == "vertical" and webtoon:
        webtoon -= 1.0
    direction = f.direction_hint
    if direction:
        _add(ev, "structure", "direction", f"reading direction {direction.upper()} declared by {f.direction_source}", direction, 1.5)
    caps = _caps_lettering(f.text or f.picture_text)
    if caps:
        _add(ev, "text", "caps_lettering", "lettering is in capital letters (Western comic convention)", "western", 1)
    if lang:
        _add(ev, "language", "language", f"language: {lang} (supporting evidence only)", lang, 0.5)

    # Origin = the language signal PLUS at least one agreeing signal from a
    # different family (never language alone, never colour).
    agree = {
        "manga": lang == "ja" and (direction == "rtl" or orient == "vertical"),
        "manhwa": lang == "ko" and (webtoon >= 2.5 or orient == "horizontal" or direction == "ltr"),
        "manhua": lang == "zh" and (webtoon >= 2.5 or orient is not None or direction is not None),
        "western": lang == "en" and (caps or direction == "ltr" or orient == "horizontal"),
    }
    origin = next((k for k, v in agree.items() if v), None)
    if origin:
        _add(ev, "language", "origin", f"origin supported by language {lang} and an independent layout/structure signal",
             origin, 0)

    if webtoon >= 2.5:
        kind = {"manhwa": "manhwa", "manhua": "manhua"}.get(origin or "", "webtoon")
        if kind != "webtoon":
            _add(ev, "layout", "webtoon_format", "read as a vertical-scroll webtoon", "webtoon", 0)
        return kind, min(1.0, webtoon / 4), "vertical", "ttb"

    if origin == "western":
        long_volume = f.total_pages >= 120 and not f.chapter_folders
        if long_volume:
            _add(ev, "chapters", "single_volume", f"one long volume ({f.total_pages} pages, no chapter folders)",
                 "graphic_novel", 0.5)
        return ("graphic_novel" if long_volume else "western_comic"), 0.85, "paged", direction or "ltr"
    if origin in ("manga", "manhwa", "manhua"):
        default_dir = "rtl" if origin == "manga" or (origin == "manhua" and orient == "vertical") else "ltr"
        return origin, 0.9, "paged", direction or default_dir
    # Not enough independent evidence for an origin.
    if direction is None and orient == "vertical":
        _add(ev, "text", "vertical_suggests_rtl", "vertical text usually means right-to-left page order", "rtl", 0.5)
        direction = "rtl"
    return "comic", 0.6, "paged", direction


def _caps_lettering(text: str) -> bool:
    letters = re.findall(r"[A-Za-z]", text or "")
    return len(letters) > 200 and sum(1 for c in letters if c.isupper()) / len(letters) > 0.8


def _text_kind(f: Facts, ev: list[Evidence], lang: str):
    text = f.text or ""
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    dialogue = sum(1 for p in paras if _DIALOGUE.search(p)) / max(1, len(paras))
    num_heads = len(_NUM_HEADING.findall(text))
    doc_words = len(_DOC_WORDS.findall(text))
    chapters = f.chapters or []
    nch = len(chapters)
    avg = sum(c.get("chars", 0) for c in chapters) / max(1, nch)
    numbered = sum(1 for c in chapters if _CH_NUM.search(c.get("title", "")))
    scores = {"novel": 0.5, "light_novel": 0.0, "web_novel": 0.0, "illustrated_book": 0.0, "document": 0.0}

    if dialogue >= 0.12:
        scores["novel"] += 1.5
        scores["light_novel"] += 0.8
        scores["web_novel"] += 0.8
        _add(ev, "text", "dialogue", f"{dialogue:.0%} of paragraphs contain dialogue", "fiction", 1.5)
    if num_heads >= 5 or doc_words >= 3:
        scores["document"] += 1.5 + min(1.5, num_heads / 20 + doc_words / 6)
        _add(ev, "text", "document_structure", f"numbered headings ({num_heads}) / document terms ({doc_words})", "document", 1.5)
    sample_words = text[:300000].split()
    narrative = len(_NARRATIVE.findall(" ".join(sample_words))) * 1000 / max(1, len(sample_words))
    if narrative >= 45 and num_heads < 5:
        for k in ("novel", "light_novel", "web_novel"):  # all story fiction
            scores[k] += 1.2
        _add(ev, "text", "narrative_prose", f"story narration (pronouns and past-tense verbs, {narrative:.0f} per 1000 words)",
             "fiction", 1.2)
    elif dialogue < 0.04 and paras:
        scores["document"] += 0.8
        _add(ev, "text", "no_dialogue", "almost no dialogue or story narration", "document", 0.8)
    if nch >= 30 and numbered >= nch * 0.6 and avg < 25000:
        scores["web_novel"] += 2
        _add(ev, "chapters", "many_short_chapters", f"{nch} numbered chapters, ~{int(avg):,} characters each", "web_novel", 2)
    if _WEB_NOVEL_NOTES.search(text):
        scores["web_novel"] += 1
        _add(ev, "text", "web_notes", "translator/author notes typical of web serials", "web_novel", 1)
    if f.fmt == "txt":
        scores["web_novel"] += 0.5
    pics = f.images_in_text
    if pics:
        ratio = f.docs_with_images / max(1, f.text_docs)
        if ratio >= 0.5:
            scores["illustrated_book"] += 2
            _add(ev, "images", "pictures_throughout", f"pictures in {f.docs_with_images} of {f.text_docs} sections", "illustrated_book", 2)
        else:
            _add(ev, "images", "some_illustrations", f"{pics} illustration(s) between text chapters", "illustrations", 0.3)
    honor = len(_JP_HONORIFIC.findall(text[:400000]))
    jp_families = set()
    if lang == "ja":
        jp_families.add("language")
        _add(ev, "language", "metadata_language", "Japanese text", "ja", 0.5)
    if honor >= 5:
        jp_families.add("text")
        _add(ev, "text", "honorifics", f"Japanese honorifics in the text ({honor}×, e.g. -san/-kun)", "ja", 0.8)
    if f.direction_hint == "rtl":
        jp_families.add("structure")
    if pics and jp_families and len(jp_families | {"images"}) >= 2 and dialogue >= 0.12:
        scores["light_novel"] += 1.5 + 0.5 * len(jp_families)
    kind = max(scores, key=lambda k: scores[k])
    ordered = sorted(scores.values(), reverse=True)
    kconf = min(1.0, 0.5 + (ordered[0] - ordered[1]) / 3)
    return kind, kconf, "text", "ltr"


# --------------------------------------------------------------- adapters
def _open_images(blobs: Iterable[bytes]) -> list[Image.Image]:
    out = []
    for b in blobs:
        try:
            im = Image.open(io.BytesIO(b))
            im.draft("L", (WORK_WIDTH * 2, WORK_WIDTH * 8))
            im.load()
            out.append(im)
        except Exception:  # noqa: BLE001 - unreadable images are simply not sampled
            continue
    return out


def _sample_idx(n: int, k: int = SAMPLE_IMAGES) -> list[int]:
    if n <= k:
        return list(range(n))
    # The body of the book: covers, credits and afterwords sit at the ends.
    lo, hi = (round(n * 0.05), round(n * 0.95)) if n >= 40 else (0, n)
    span = hi - lo
    # consecutive pairs matter for seamless-join detection: take runs of two
    starts = sorted({lo + round(i * (span - 2) / max(1, k // 2 - 1)) for i in range(k // 2)})
    return sorted({j for s in starts for j in (s, s + 1) if j < n})


_IMG_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tif", ".tiff")


def facts_from_archive(data: bytes, fmt: str = "cbz") -> Facts:
    f = Facts(fmt=fmt)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = sorted((i for i in z.infolist() if not i.is_dir() and i.filename.lower().endswith(_IMG_EXT)
                        and "__MACOSX" not in i.filename), key=lambda i: _natural(i.filename))
        f.total_pages = len(names)
        f.chapter_folders = len({i.filename.rsplit("/", 1)[0] for i in names if "/" in i.filename})
        idx = _sample_idx(len(names))
        f.page_images = _open_images(z.read(names[i]) for i in idx if names[i].file_size < 60 * 1024 * 1024)
        ci = next((i for i in z.infolist() if i.filename.lower().endswith("comicinfo.xml")), None)
        if ci and ci.file_size < 512 * 1024:
            try:
                root = ET.fromstring(z.read(ci))  # noqa: S314 - small, no DTD processing in ElementTree
                manga = root.findtext("Manga")
                f.comicinfo_manga = (manga or "").strip()
                f.metadata_language = (root.findtext("LanguageISO") or "").strip()
                f.title = (root.findtext("Series") or root.findtext("Title") or "").strip()
                if f.comicinfo_manga == "YesAndRightToLeft":
                    f.direction_hint, f.direction_source = "rtl", "ComicInfo.xml"
            except ET.ParseError:
                pass
    return f


def facts_from_images(blobs: list[bytes]) -> Facts:
    f = Facts(fmt="images", total_pages=len(blobs))
    f.page_images = _open_images(blobs[i] for i in _sample_idx(len(blobs)))
    return f


def facts_from_pdf(src: Any) -> Facts:
    from pypdf import PdfReader

    from . import pdf_access

    f = Facts(fmt="pdf")
    reader = PdfReader(src)
    f.text_access = pdf_access.text_access(reader)
    if f.text_access == pdf_access.LOCKED:
        f.protected_note = pdf_access.NOTES[pdf_access.LOCKED]
        return f
    text_allowed = f.text_access in pdf_access.TEXT_ALLOWED
    if not text_allowed:
        f.protected_note = pdf_access.NOTES[pdf_access.NONE]
    n = len(reader.pages)
    f.total_pages = n
    idx = _sample_idx(n, 12)
    texts = []
    for i in idx if text_allowed else []:
        try:
            t = reader.pages[i].extract_text() or ""
        except Exception:  # noqa: BLE001
            t = ""
        texts.append(t)
        f.text_chars_per_page.append(len("".join(t.split())))
    f.text = "\n\n".join(texts)
    # Pictures count as illustrations only in a PDF that has a real text layer.
    if text_allowed and any(c > 80 for c in f.text_chars_per_page):
        f.text_docs, f.docs_with_images = _pdf_picture_pages(reader)
        f.images_in_text = f.docs_with_images
    try:
        prefs = reader.trailer["/Root"].get("/ViewerPreferences")
        prefs = prefs.get_object() if prefs is not None else None
        if prefs is not None and str(prefs.get("/Direction", "")) == "/R2L":
            f.direction_hint, f.direction_source = "rtl", "the PDF's viewer settings"
        lang = reader.trailer["/Root"].get("/Lang")
        if lang:
            f.metadata_language = str(lang)
    except Exception:  # noqa: BLE001
        pass
    try:
        outline = reader.outline
        f.chapters = [{"title": getattr(o, "title", ""), "chars": 0} for o in outline if not isinstance(o, list)]
    except Exception:  # noqa: BLE001
        pass
    f.page_images = _render_pdf_pages(src, idx[:SAMPLE_IMAGES])
    return f


def _pdf_picture_pages(reader: Any, limit: int = 800) -> tuple[int, int]:
    """(pages looked at, pages that place a large picture) — resources only,
    nothing is decoded."""
    seen = with_pics = 0
    for page in reader.pages[:limit]:
        seen += 1
        try:
            xo = page.get("/Resources", {}).get("/XObject")
            xo = xo.get_object() if xo is not None else {}
            for ref in xo.values():
                o = ref.get_object()
                if o.get("/Subtype") == "/Image" and int(o.get("/Width", 0)) * int(o.get("/Height", 0)) >= 300 * 300:
                    with_pics += 1
                    break
        except Exception:  # noqa: BLE001
            continue
    return seen, with_pics


def _render_pdf_pages(src: Any, idx: list[int]) -> list[Image.Image]:
    try:
        import pypdfium2 as pdfium
    except Exception:  # noqa: BLE001 - no renderer: classify from text only
        return []
    try:
        src.seek(0)
        doc = pdfium.PdfDocument(src.read(), password="")
    except Exception:  # noqa: BLE001
        return []
    out = []
    try:
        for i in idx:
            if i >= len(doc):
                continue
            page = doc[i]
            w = page.get_width()
            bm = page.render(scale=max(0.2, min(2.0, WORK_WIDTH * 2.5 / max(1.0, w))))
            out.append(bm.to_pil())
    finally:
        doc.close()
    return out


def facts_from_epub(data: bytes) -> Facts:
    from . import books

    f = Facts(fmt="epub")
    ep = books._open_epub(data)  # noqa: SLF001 - same safety checks as the Books import
    prof = books.epub_profile(data)
    f.fixed_layout = prof["fixed_layout"]
    f.metadata_language = prof["language"]
    f.title = prof["title"]
    f.text_docs = prof["documents"]
    f.docs_with_images = prof["documents_with_images"]
    f.images_in_text = len(prof["images"])
    try:
        opf_spine = _spine_direction(ep)
        if opf_spine:
            f.direction_hint, f.direction_source = opf_spine, "the EPUB's page-progression-direction"
    except Exception:  # noqa: BLE001
        pass
    if prof["text_chars"] > 0:
        try:
            parsed = books.parse_epub(data)
            f.chapters = [{"title": c.get("title", ""), "chars": sum(len(p) for p in c.get("paragraphs", []))}
                          for c in parsed.get("chapters", [])]
            f.text = "\n\n".join(p for c in parsed.get("chapters", []) for p in c.get("paragraphs", []))[:2_000_000]
        except books.BookError:
            pass
    pics = prof["images"]
    if pics and (f.fixed_layout or prof["text_chars"] < 150 * max(1, prof["documents"])):
        idx = _sample_idx(len(pics))
        f.page_images = _open_images(ep.z.read(pics[i]) for i in idx if pics[i] in ep.names)
        f.total_pages = len(pics)
    return f


def _spine_direction(ep: Any) -> str | None:
    for name in ep.names:
        if name.lower().endswith(".opf"):
            m = re.search(rb'page-progression-direction\s*=\s*"(rtl|ltr)"', ep.z.read(name)[:200000])
            if m:
                return m.group(1).decode()
    return None


def facts_from_text(text: str) -> Facts:
    from . import books

    f = Facts(fmt="txt", text=text[:2_000_000])
    try:
        parsed = books.parse_text(text, "x")
        f.chapters = [{"title": c.get("title", ""), "chars": sum(len(p) for p in c.get("paragraphs", []))}
                      for c in parsed.get("chapters", [])]
    except Exception:  # noqa: BLE001
        pass
    return f


def _natural(s: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]
