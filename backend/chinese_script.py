"""Simplified or Traditional Chinese, from the characters DRAWN in the pictures
(25 Dec 2026).

A chapter made of pictures has no text of its own, and Tesseract's output cannot
tell the scripts apart: each model writes its own script whatever is printed
(zh_variant). Before, such a chapter was silently read as Simplified and the
listener was asked to know better.

What can be trusted is the shape. The recogniser says WHERE a character stands
and WHICH one it is (in either script); for a character whose two forms differ
(zh_variant's table), the picture itself is compared with both forms drawn from
an installed font. Each different character counts once per chapter, so a line
repeated on every page (a site's own notice) cannot decide by itself.

Measured 25 Dec on real pages: Simplified manhua and a Simplified web comic were
recognised without one contrary character; blurred 1930s Traditional newspaper
strips and Japanese pages gave no decision, never a wrong one. No decision means
"not known": the pictures are then read with both models together.
Local only, no request to anyone.
"""
from __future__ import annotations

import time
from functools import lru_cache
from pathlib import Path
from typing import Any, Callable, Iterable

from . import zh_variant

VERSION = 1
FONTS = ("C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simsun.ttc",
         "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc", "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc")
SIZE = 40            # both shapes are compared at this size
MIN_SIDE = 12        # a smaller character is only noise
MIN_CONF = 50.0
MIN_LIKENESS = 0.55  # the better form must really look like the picture
MIN_LEAD = 0.10      # ... and clearly more than the other form
MIN_CHARS = 3        # different characters needed for a decision
MAJORITY = 4         # times the other script
EXTRA_PICTURES = 8   # read once more only when the first reading decided nothing
EXTRA_BUDGET_S = 8.0

_PAIR: dict[str, str] = {}
for _p in zh_variant._PAIRS.split():  # noqa: SLF001 - the one table of character pairs
    if len(_p) == 2 and _p[0] in zh_variant._SIMP and _p[1] in zh_variant._TRAD:  # noqa: SLF001
        _PAIR[_p[0]] = _PAIR[_p[1]] = _p


def _shape(a: Any) -> Any:
    """The ink of one character, cut tight, at one size, ready to compare."""
    import numpy as np
    from PIL import Image, ImageFilter

    a = np.asarray(a, dtype=float)
    lo, hi = np.percentile(a, 3), np.percentile(a, 97)
    if hi - lo < 40:
        return None
    ink = np.clip((a - lo) / (hi - lo), 0, 1)
    if np.median(np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])) > (lo + hi) / 2:
        ink = 1 - ink
    m = ink > 0.5
    ys, xs = np.where(m.any(1))[0], np.where(m.any(0))[0]
    if len(ys) < 6 or len(xs) < 6:
        return None
    t = ink[ys[0]:ys[-1] + 1, xs[0]:xs[-1] + 1]
    if not 0.55 < t.shape[1] / t.shape[0] < 1.8:
        return None
    im = Image.fromarray((t * 255).astype("uint8")).resize((SIZE, SIZE), Image.BILINEAR)
    v = np.asarray(im.filter(ImageFilter.GaussianBlur(1.2)), dtype=float)
    v = v - v.mean()
    n = float(np.linalg.norm(v))
    return v / n if n else None


@lru_cache(maxsize=1)
def _fonts() -> tuple[str, ...]:
    return tuple(f for f in FONTS if Path(f).is_file())


@lru_cache(maxsize=2048)
def _drawn(ch: str) -> tuple[Any, ...]:
    import numpy as np
    from PIL import Image, ImageDraw, ImageFont

    out = []
    for f in _fonts():
        im = Image.new("L", (96, 96), 255)
        ImageDraw.Draw(im).text((10, 4), ch, font=ImageFont.truetype(f, 68), fill=0)
        s = _shape(np.asarray(im))
        if s is not None:
            out.append(s)
    return tuple(out)


def _cells(d: dict[str, Any]) -> Iterable[tuple[str, float, float, float, float]]:
    """Each character of a confident word with its own box (row or column)."""
    for w, c, x, y, bw, bh in zip(d.get("text") or [], d.get("conf") or [], d.get("left") or [],
                                  d.get("top") or [], d.get("width") or [], d.get("height") or []):
        w = (w or "").strip()
        n = len(w)
        try:
            if not n or float(c) < MIN_CONF or min(bw, bh) < MIN_SIDE:
                continue
        except (TypeError, ValueError):
            continue
        if n == 1 or 0.6 < bw / n / bh < 1.5:
            for i, ch in enumerate(w):
                yield ch, x + i * bw / n, y, bw / n, bh
        elif 0.6 < bh / n / bw < 1.6:
            for i, ch in enumerate(w):
                yield ch, x, y + i * bh / n, bw, bh / n


def look(image: Any, data: dict[str, Any] | None) -> dict[str, list[int]]:
    """{character pair: [times drawn Simplified, times drawn Traditional]} of one
    picture. ``data``: the word boxes of a recognition already made (any CJK model)."""
    import numpy as np

    out: dict[str, list[int]] = {}
    if not data or not _fonts():
        return out
    cells = [c for c in _cells(data) if c[0] in _PAIR]
    if not cells:
        return out
    g = np.asarray(image.convert("L"))
    h, w = g.shape
    for ch, x, y, bw, bh in cells:
        pair, best = _PAIR[ch], [-1.0, -1.0]
        for pad in (0.0, 0.1):
            for dx, dy in ((0, 0), (-0.12, 0), (0.12, 0), (0, -0.12), (0, 0.12)):
                x0, x1 = int(max(0, x + (dx - pad) * bw)), int(min(w, x + (1 + pad + dx) * bw))
                y0, y1 = int(max(0, y + (dy - pad) * bh)), int(min(h, y + (1 + pad + dy) * bh))
                if x1 - x0 < 9 or y1 - y0 < 9:
                    continue
                s = _shape(g[y0:y1, x0:x1])
                if s is None:
                    continue
                for k in (0, 1):
                    best[k] = max([best[k], *(float((s * t).sum()) for t in _drawn(pair[k]))])
        if max(best) >= MIN_LIKENESS and abs(best[0] - best[1]) >= MIN_LEAD:
            out.setdefault(pair, [0, 0])[0 if best[0] > best[1] else 1] += 1
    return out


def decide(looks: Iterable[dict[str, list[int]]]) -> dict[str, Any]:
    """The chapter's script from all its pictures; variant None = not known."""
    total: dict[str, list[int]] = {}
    for one in looks:
        for pair, (s, t) in one.items():
            e = total.setdefault(pair, [0, 0])
            e[0] += s
            e[1] += t
    simp = sorted(p[0] for p, (s, t) in total.items() if s > 2 * t)
    trad = sorted(p[1] for p, (s, t) in total.items() if t > 2 * s)
    variant = None
    if len(simp) >= MIN_CHARS and len(simp) >= MAJORITY * len(trad):
        variant = "simplified"
    elif len(trad) >= MIN_CHARS and len(trad) >= MAJORITY * len(simp):
        variant = "traditional"
    seen = simp if variant == "simplified" else trad
    return {"version": VERSION, "variant": variant, "source": "pictures", "simplified": len(simp), "traditional": len(trad),
            "detail": (f"{len(seen)} different characters in the pictures are drawn in their "
                       f"{variant.capitalize()} form ({''.join(seen[:8])})") if variant else
                      "the pictures show too few characters that differ between the two scripts"}


def from_pictures(files: list[Path], looks: Iterable[dict[str, list[int]]] = (),
                  read_file: Callable[[Path], bytes] = Path.read_bytes, workers: int = 2,
                  budget_s: float = EXTRA_BUDGET_S) -> dict[str, Any]:
    """Decide from ``looks`` (pictures already read); only when they are not
    enough, up to EXTRA_PICTURES more are read, with both Chinese models."""
    looks = list(looks)
    r = decide(looks)
    if r["variant"] or not files or not _fonts():
        return r
    from .ocr import available_languages

    have = set(available_languages() or ())
    lang = "+".join(m for m in ("chi_sim", "chi_tra", "chi_tra_vert") if m in have)
    if "chi_" not in lang:
        return r
    import io
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    from .reading_direction import probe_picks, spread_first

    def one(p: Path) -> dict[str, list[int]]:
        import pytesseract

        from .ocr import tesseract_call

        try:
            if time.monotonic() > end:
                return {}
            with Image.open(io.BytesIO(read_file(p))) as im:
                rgb = im.convert("RGB")
            if max(rgb.size) > 2400:
                rgb.thumbnail((2400, 2400), Image.LANCZOS)
            return look(rgb, tesseract_call(pytesseract.image_to_data, rgb, lang=lang, config="--psm 12",
                                            kind="page", output_type=pytesseract.Output.DICT))
        except Exception:  # noqa: BLE001 - evidence only; a failed picture counts for nothing
            return {}

    end = time.monotonic() + budget_s
    picks = spread_first(probe_picks(list(files), EXTRA_PICTURES))
    step = max(1, workers)
    with ThreadPoolExecutor(max_workers=step, thread_name_prefix="zh-script") as ex:
        for i in range(0, len(picks), step):
            if time.monotonic() > end:
                break
            looks += list(ex.map(one, picks[i:i + step]))
            r = decide(looks)
            if r["variant"]:
                break
    return r
