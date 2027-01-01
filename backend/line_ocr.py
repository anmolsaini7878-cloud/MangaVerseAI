"""The app's own text reader for comic pages (28 Dec 2026): finds every line or
column of lettering, then reads each one alone. Tesseract stays for what this
reader does not do (pages full of prose, turned pages) and whenever its model files are
missing, damaged or switched off (``MANGAVERSE_LINE_OCR=0``): ``read`` and ``languages`` then
return None and the caller goes on exactly as before 28 Dec.

Models (``models/line_ocr``, checked against SHA256SUMS before first use; where
they come from: SOURCE.json there): PP-OCRv6 tuned for manga (finding; reading
of Japanese, Chinese and Latin letters), PP-OCRv5 Korean and Devanagari readers.
Run by the installed onnxruntime on the processor; no new package, no network.

Measured 28 Dec (docs/OCR_ACCURACY_28DEC.md). A model that does not know a
script is never sure of what it "reads" (0 of 700 lines at 0.9 and more), so
the lines themselves tell a page's languages. Korean, Hindi and Spanish lines are read a second
time by Tesseract, one line at a time: each knows letters the other does not.
"""
from __future__ import annotations

import difflib
import hashlib
import importlib.util
import json
import logging
import math
import os
import re
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

try:
    import numpy as np
except ImportError:  # an installation without the local voice's packages: Tesseract reads
    np = None  # type: ignore[assignment]
from PIL import Image, ImageOps

from .config import PROJECT_ROOT

logger = logging.getLogger(__name__)

ENGINE = "ppocr"
MODEL_DIR: Path = Path(os.environ.get("MANGAVERSE_LINE_OCR_DIR") or PROJECT_ROOT / "models" / "line_ocr")
FILES = {"find": ("find.onnx",), "cjk": ("cjk.onnx", "cjk.txt"), "korean": ("korean6.onnx", "korean6.txt"),
         "devanagari": ("devanagari.onnx", "devanagari.txt"), "devanagari_print": ("devanagari_print.onnx", "devanagari_print.txt")}
# A letter one cut of the line gets wrong, a slightly tighter cut often gets right (and
# another reader too); the signs above a Hindi word need room above the line.
# (reader, wider on all sides, wider above; in heights of the line), all heard equally.
VOICES = {"korean": (("korean", 0.0, 0.0), ("korean", -0.03, 0.0), ("korean", -0.06, 0.0)),
          "devanagari": (("devanagari_print", 0.0, 0.1), ("devanagari_print", 0.0, 0.2), ("devanagari", 0.0, 0.0))}
SUPPORTED = {"jpn", "chi_sim", "chi_tra", "eng", "spa", "kor", "hin"}

LONG_SIDE = 1280             # the page as the finder sees it (960 lost 18 of 217 lines of small web pages)
FOUND, FOUND_BOX, GROW = 0.15, 0.25, 1.4   # the finder's own published settings
SLANT = 3                    # degrees; less is read as it stands
CLOSER = 1792                # Hindi pages, a second look: small labels, and the signs above the letters
STRIP = 2.0                  # taller than this many widths: looked at in pieces
MAX_PIECES = 40
THREADS = 4
SURE = 0.90                  # a line in a script the reader knows
SURE_OWN = 0.85              # ... for the Korean and Devanagari readers
KEEP = 50.0                  # a less certain line is left out (and counted in the note)
PROSE_LINES, PROSE_LETTERS = 10, 600  # so many wide lines of Latin or Hindi text: a book page, Tesseract's own field
INSIDE = 90                  # a region this large (pixels) that nobody could read is looked at from near
SIGNS = 85.0                 # numbers and signs alone: often art, so only when sure

HAN, KANA = re.compile(r"[\u3400-\u9fff]"), re.compile(r"[\u3041-\u3096\u30a1-\u30fa]")
HANGUL, DEVA = re.compile(r"[\uac00-\ud7a3]"), re.compile(r"[\u0900-\u097f]")
LATIN = re.compile(r"[A-Za-z\u00c0-\u024f]")
EAST = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")

_lock = threading.RLock()    # one page at a time: two would only share the same processor
_models: dict[str, Any] = {}
_checked: dict[str, str] = {}
_broken: str | None = None
_pages: OrderedDict[str, "Page"] = OrderedDict()


class Unavailable(RuntimeError):
    pass


def switched_on() -> bool:
    return os.environ.get("MANGAVERSE_LINE_OCR", "1").strip().lower() not in ("0", "off", "no", "false")


def available() -> bool:
    return switched_on() and _broken is None and np is not None and importlib.util.find_spec("onnxruntime") is not None and all((MODEL_DIR / f).is_file() for fs in FILES.values() for f in (*fs, "SHA256SUMS"))


def look_again() -> None:
    """The models were just fetched (parts.py)."""
    global _broken
    with _lock:
        _broken = None
        _checked.clear()
        _models.clear()
        _pages.clear()


def supports(lang: str | None) -> bool:
    toks = [t for t in re.split(r"[+,\s]+", (lang or "").lower()) if t]
    return bool(toks) and all(t.replace("_vert", "") in SUPPORTED for t in toks)


def _check(name: str) -> Path:
    """The file, if it is exactly the one that was measured."""
    p = MODEL_DIR / name
    if name not in _checked:
        sums = dict((n.strip(), h) for h, _s, n in (x.partition(" *") for x in (MODEL_DIR / "SHA256SUMS").read_text(encoding="utf-8").splitlines()) if n)
        got = hashlib.sha256(p.read_bytes()).hexdigest()
        if sums.get(name) != got:
            raise Unavailable(f"model file changed or damaged: {name}")
        _checked[name] = got
    return p


def _model(which: str) -> Any:
    with _lock:
        if which not in _models:
            import onnxruntime as ort

            so = ort.SessionOptions()
            so.log_severity_level = 3
            so.intra_op_num_threads = THREADS
            so.enable_cpu_mem_arena = False  # (every line has another size: the arena only grew)
            net = ort.InferenceSession(str(_check(FILES[which][0])), so, providers=["CPUExecutionProvider"])
            chars: list[str] = []
            if which != "find":
                chars = ["", *_check(FILES[which][1]).read_text(encoding="utf-8").split("\n")]
                n = net.get_outputs()[0].shape[-1]
                if " " not in chars:  # (the PP-OCR lists leave the gap out, it comes last)
                    chars.append(" ")
                if isinstance(n, int) and n != len(chars):
                    raise Unavailable(f"{which}: the reader and its character list do not match")
            _models[which] = (net, net.get_inputs()[0].name, chars)
        return _models[which]


def info() -> dict[str, Any]:
    try:
        names = json.loads((MODEL_DIR / "SOURCE.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        names = {}
    return {"engine": ENGINE, "models": {k: names[k].get("name") for k in _models if isinstance(names, dict) and k in names},
            "sha256": {k: _checked[FILES[k][0]][:16] for k in _models if FILES[k][0] in _checked}}


# ---- finding ----------------------------------------------------------------
def _areas(mask: Any) -> list[list[tuple[int, int, int]]]:
    """Connected areas, each as its stretches (row, from, to)."""
    parent: list[int] = []

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    runs: list[tuple[int, int, int]] = []
    above: list[tuple[int, int, int]] = []
    for y in np.flatnonzero(mask.any(axis=1)).tolist():
        edge = np.diff(np.concatenate(([0], mask[y].astype(np.int8), [0])))
        here: list[tuple[int, int, int]] = []
        near = above if above and runs[above[0][2]][0] == y - 1 else []
        k = 0
        for a, b in zip(np.flatnonzero(edge == 1).tolist(), np.flatnonzero(edge == -1).tolist()):
            i = len(parent)
            parent.append(i)
            runs.append((y, a, b))
            here.append((a, b, i))
            while k < len(near) and near[k][1] <= a:
                k += 1
            j = k
            while j < len(near) and near[j][0] < b:
                parent[find(i)] = find(near[j][2])
                j += 1
        above = here
    out: dict[int, list[tuple[int, int, int]]] = {}
    for i, r in enumerate(runs):
        out.setdefault(find(i), []).append(r)
    return list(out.values())


class Box(tuple):
    """(left, top, right, bottom) of a line on the page; ``turn`` = (middle x, middle y,
    width, height, degrees) of lettering written on a slant, else None."""

    turn: tuple[float, float, float, float, float] | None = None

    def moved(self, dy: int) -> "Box":
        b = Box((self[0], self[1] + dy, self[2], self[3] + dy))
        if self.turn:
            b.turn = (self.turn[0], self.turn[1] + dy, *self.turn[2:])
        return b


def _slant(xy: Any) -> tuple[float, float, float, float, float] | None:
    """The smallest turned frame around the points, if the lettering is clearly on a slant."""
    a = np.radians(np.arange(-45, 45, 1.0))
    u, v = np.outer(xy[:, 0], np.cos(a)) + np.outer(xy[:, 1], np.sin(a)), np.outer(xy[:, 1], np.cos(a)) - np.outer(xy[:, 0], np.sin(a))
    w, h = u.max(0) - u.min(0), v.max(0) - v.min(0)
    k, flat = int((w * h).argmin()), 45
    if abs(k - flat) < SLANT or w[k] * h[k] > 0.88 * w[flat] * h[flat] or max(w[k], h[k]) < 1.4 * min(w[k], h[k]):
        return None
    mu, mv = (u.max(0) + u.min(0))[k] / 2, (v.max(0) + v.min(0))[k] / 2
    return (float(mu * np.cos(a[k]) - mv * np.sin(a[k])), float(mu * np.sin(a[k]) + mv * np.cos(a[k])), float(w[k]), float(h[k]), float(k - flat))


def cut_out(rgb: Image.Image, box: Any) -> Image.Image:
    """The line's own picture, set straight."""
    t = getattr(box, "turn", None)
    if not t:
        return rgb.crop(box)
    x, y, w, h, deg = t
    c, d = math.cos(math.radians(deg)), math.sin(math.radians(deg))
    return rgb.transform((max(3, round(w)), max(3, round(h))), Image.AFFINE,
                         (c, -d, x - c * w / 2 + d * h / 2, d, c, y - d * w / 2 - c * h / 2), Image.BICUBIC,
                         fillcolor=rgb.getpixel((min(rgb.width - 1, max(0, int(x))), min(rgb.height - 1, max(0, int(box[1]))))))


def _find(rgb: Image.Image, side: int = LONG_SIDE) -> list[Box]:
    w, h = rgb.size
    k = side / max(w, h)
    nw, nh = max(32, round(w * k / 32) * 32), max(32, round(h * k / 32) * 32)
    a = np.asarray(rgb.resize((nw, nh), Image.BILINEAR), np.float32)[:, :, ::-1] / 255.0
    a = (a - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
    net, name, _c = _model("find")
    sure = net.run(None, {name: a.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    out = []
    for g in _areas(sure > FOUND):
        x0, x1, y0, y1 = min(r[1] for r in g), max(r[2] for r in g), g[0][0], g[-1][0] + 1
        bw, bh, n = x1 - x0, y1 - y0, sum(r[2] - r[1] for r in g)
        if min(bw, bh) < 2 or sum(float(sure[y, p:q].sum()) for y, p, q in g) / n < FOUND_BOX:
            continue
        d = bw * bh * GROW / (2 * (bw + bh))
        box = (max(0, int((x0 - d) * w / nw)), max(0, int((y0 - d) * h / nh)),
               min(w, math.ceil((x1 + d) * w / nw)), min(h, math.ceil((y1 + d) * h / nh)))
        if min(box[2] - box[0], box[3] - box[1]) < 3:
            continue
        line = Box(box)
        if bw > 4 and bh > 4:
            sx, sy = w / nw, h / nh
            t = _slant(np.array([(x * sx, (y + e) * sy) for y, p, q in g for x in (p, q) for e in (0, 1)], np.float32))
            if t:
                d = t[2] * t[3] * GROW / (2 * (t[2] + t[3]))
                line.turn = (t[0], t[1], t[2] + 2 * d, t[3] + 2 * d, t[4])
        out.append(line)
    return out


def _pieces(h: int, w: int) -> list[tuple[int, int]]:
    """A webtoon strip in overlapping pieces (from, to); an ordinary page whole."""
    if h <= STRIP * w:
        return [(0, h)]
    high = int(1.6 * w)
    step = max(int(1.2 * w), math.ceil((h - high) / (MAX_PIECES - 1)))
    high = max(high, int(step * 1.3))
    tops = list(range(0, max(1, h - high), step)) + [max(0, h - high)]
    return [(t, min(h, t + high)) for t in dict.fromkeys(tops)]


def find_lines(rgb: Image.Image, side: int = LONG_SIDE) -> list[tuple[int, int, int, int]]:
    w, h = rgb.size
    if w > STRIP * h:  # (a strip lying down: as it is)
        return _find(rgb, side)
    parts = _pieces(h, w)
    if len(parts) == 1:
        return _find(rgb, side)
    out: list[tuple[int, int, int, int]] = []
    cut: list[tuple[int, int, int, int]] = []
    for t, b in parts:
        for found in _find(rgb.crop((0, t, w, b)), side):
            x0, y0, x1, y1 = found
            box = found.moved(t)
            if (y0 <= 2 and t > 0) or (y1 >= b - t - 2 and b < h):
                cut.append(box)  # cut by the edge: as a rule whole in the next piece
                continue
            for i, o in enumerate(out):
                sx, sy = min(o[2], box[2]) - max(o[0], box[0]), min(o[3], box[3]) - max(o[1], box[1])
                small = min((o[2] - o[0]) * (o[3] - o[1]), (x1 - x0) * (y1 - y0))
                if sx > 0 and sy > 0 and sx * sy > 0.5 * small:  # the same line, seen in both pieces
                    if (x1 - x0) * (y1 - y0) > (o[2] - o[0]) * (o[3] - o[1]):
                        out[i] = box
                    break
            else:
                out.append(box)
    return _long_columns(out, cut)


def _long_columns(whole: list[tuple[int, int, int, int]], cut: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
    """Columns longer than a piece are seen in parts, each piece another one: put
    together where the parts share a stretch of the same column."""
    def tall(b: tuple[int, int, int, int]) -> bool:
        return b[3] - b[1] > 1.5 * (b[2] - b[0])

    long: list[tuple[int, int, int, int]] = []
    for b in sorted([b for b in whole + cut if tall(b)], key=lambda b: b[1]):
        for i, o in enumerate(long):
            wide = max(o[2] - o[0], b[2] - b[0])
            if min(o[2], b[2]) - max(o[0], b[0]) > 0.6 * wide and min(o[3], b[3]) - b[1] > 0.5 * wide:
                long[i] = Box((min(o[0], b[0]), o[1], max(o[2], b[2]), max(o[3], b[3])))
                break
        else:
            long.append(b)
    return [b for b in whole if not tall(b)] + long


# ---- reading ----------------------------------------------------------------
Letters = list  # [(letter, certainty 0-1)]


def _spell(which: str, crop: Image.Image) -> Letters:
    if crop.height > 1.5 * crop.width:
        crop = crop.rotate(90, expand=True)  # a column: its top becomes the left
    net, name, chars = _model(which)
    if which == "devanagari_print":  # dark letters on light paper, 80 high, in grey
        g = ImageOps.autocontrast(crop.convert("L"), cutoff=1)
        edge = np.asarray(g)
        if np.median(np.concatenate((edge[0], edge[-1], edge[:, 0], edge[:, -1]))) < 110:
            g = ImageOps.invert(g)
        wide = math.ceil(min(2048, max(16, 80 * g.width / g.height)) / 4) * 4
        z = net.run(None, {name: (np.asarray(g.resize((wide, 80), Image.BICUBIC), np.float32)[None, None] / 255.0 - 0.5) / 0.5})[0][0]
        z = np.exp(z - z.max(1, keepdims=True))
        p = z / z.sum(1, keepdims=True)
    else:
        a = np.asarray(crop.resize((min(3200, max(16, round(48 * crop.width / crop.height))), 48), Image.BILINEAR), np.float32)
        p = net.run(None, {name: ((a[:, :, ::-1] / 255.0 - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)})[0][0]
    best = p.argmax(1)
    at = np.flatnonzero((best != 0) & np.concatenate(([True], best[1:] != best[:-1])))
    return [(chars[best[i]], float(p[i, best[i]])) for i in at]


def _said(letters: Letters) -> tuple[str, float]:
    return "".join(c for c, _p in letters).strip(), sum(p for _c, p in letters) / len(letters) if letters else 0.0


def _vote(readings: list[Letters], own: int | None = None) -> tuple[str, float]:
    """One line from several readings of it, letter by letter: at every place the
    letter with the most certainty behind it. No letter that nobody read. The gaps
    between words come from the first ``own`` readings (Tesseract puts one after every Korean syllable)."""
    heard = [[(c, p) for c, p in x if not c.isspace()] for x in readings]
    heard = [x for x in heard if x]
    if not heard:
        return "", 0.0
    said = [[c for c, _p in x] for x in heard]

    def like(a: list[str], b: list[str]) -> bool:
        return a is b or difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.34

    # the reading most others are like, the surest of those: one that read something
    # else altogether never decides alone, however sure it is
    frame = heard[max(range(len(heard)), key=lambda i: (sum(like(said[i], b) for b in said), _said(heard[i])[1]))]
    mine = [c for c, _p in frame]
    place: list[dict[str, float]] = [{} for _ in frame]
    gap: list[dict[str, float]] = [{} for _ in range(len(frame) + 1)]
    voices = 0
    for x, letters in zip(heard, said):
        m = difflib.SequenceMatcher(None, mine, letters, autojunk=False)
        if x is not frame and m.ratio() < 0.34:
            continue  # it read something else
        voices += 1
        for _op, i0, i1, j0, j1 in m.get_opcodes():
            both = min(i1 - i0, j1 - j0)
            for k in range(both):
                c, p = x[j0 + k]
                place[i0 + k][c] = place[i0 + k].get(c, 0.0) + p
            for k in range(i0 + both, i1):
                place[k][""] = place[k].get("", 0.0) + 0.6
            if j1 - j0 > both:
                more = x[j0 + both:j1]
                t = "".join(c for c, _p in more)
                gap[i0 + both][t] = gap[i0 + both].get(t, 0.0) + min(p for _c, p in more)
    out, sure = [], []
    for i in range(len(frame) + 1):
        if gap[i]:
            t, v = max(gap[i].items(), key=lambda x: x[1])
            if v > 0.5 * voices:
                out.append(t)
                sure.append(v / voices)
        if i < len(frame):
            t, v = max(place[i].items(), key=lambda x: x[1])
            out.append(t)
            sure.append(v / voices)
    return _spaced("".join(out), max((_said(x)[0] for x in readings[:own] if x), key=lambda t: t.count(" "), default="")), sum(sure) / len(sure)


def _wider(b: Any, k: int, top: int, rgb: Image.Image) -> Any:
    if not k and not top:
        return b
    x = Box((max(0, b[0] - k), max(0, b[1] - k - top), min(rgb.width, b[2] + k), min(rgb.height, b[3] + k)))
    if x[2] - x[0] < 3 or x[3] - x[1] < 3:
        return b
    t = getattr(b, "turn", None)
    if t:
        a = math.radians(t[4])
        x.turn = (t[0] + top / 2 * math.sin(a), t[1] - top / 2 * math.cos(a), t[2] + 2 * k, t[3] + 2 * k + top, t[4])
    return x


_EAST = "\u3040-\u30ff\u3400-\u9fff々ー"
_NARROW = re.compile(rf"(?<=[{_EAST}])[,?!:](?!\d)|(?<=[？！])[?!]")


def _signs(t: str) -> str:
    """Signs after Japanese or Chinese letters in the width they are printed in there."""
    comma = "、" if KANA.search(t) else "，"
    for _ in range(2):
        t = _NARROW.sub(lambda m: {",": comma, "?": "？", "!": "！", ":": "："}[m.group()], t)
    return t


class Page:
    """One picture's lines; every reader is asked at most once per line."""

    def __init__(self, rgb: Image.Image) -> None:
        self.rgb = rgb
        self.boxes = find_lines(rgb)
        self.closer: list[Box] | None = None
        self.spelled: dict[tuple[str, float, float, Any], Letters] = {}

    def look_closer(self) -> list[Box]:
        """The lines of a second, larger look, and those only the first one found."""
        if self.closer is None:
            found = find_lines(self.rgb, CLOSER)
            self.closer = found + [b for b in self.boxes if not any(_share(b, o) > 0.2 for o in found)]
        return self.closer

    def look_inside(self, which: str, b: Any, own: Any) -> list[tuple[Any, str, float]]:
        """A large region that could not be read (drawn sounds): many small words in
        one region, or lettering that runs upwards. Only what is read clearly, the same
        in two cuts, and in the page's own script (``own``: drawn Korean claps were read
        as Japanese ones)."""
        def clear(t: str, c: float, sure: float, n: int) -> bool:
            return c >= sure and _letters(t) >= n and len(own.findall(t)) * 2 > _letters(t)

        x0, y0, x1, y1 = b
        part = self.rgb.crop((x0, y0, x1, y1))
        out = []
        if min(part.size) >= INSIDE:
            for q in _find(part, 960):
                if (q[2] - q[0]) * (q[3] - q[1]) < 0.7 * part.width * part.height:
                    t, c = _said(_spell(which, cut_out(part, q)))
                    if clear(t, c, SURE, 2) and t == _said(_spell(which, cut_out(part, _wider(q, round(-0.06 * (q[3] - q[1])), 0, part))))[0]:
                        out.append((Box((q[0] + x0, q[1] + y0, q[2] + x0, q[3] + y0)), _matras(t), c))
        if not out and y1 - y0 > 1.5 * (x1 - x0):
            t, c = _said(_spell(which, cut_out(self.rgb, b).rotate(270, expand=True)))
            if clear(t, c, SURE_OWN, 3):
                out.append((b, _matras(t), c))
        return out

    def _spell(self, which: str, b: Any, more: float = 0.0, top: float = 0.0) -> Letters:
        key = (which, more, top, tuple(b))
        if key not in self.spelled:
            t = getattr(b, "turn", None)
            high = min(t[2], t[3]) if t else min(b[2] - b[0], b[3] - b[1])
            self.spelled[key] = _spell(which, cut_out(self.rgb, _wider(b, round(more * high), round(top * high), self.rgb)))
        return self.spelled[key]

    def line(self, which: str, b: Any) -> tuple[str, float]:
        """One reading: enough to know a script by."""
        t, c = _said(self._spell(which, b))
        return (_signs(t) if which == "cjk" else _matras(t)), c

    def best(self, which: str, b: Any, more: Letters | None = None) -> tuple[str, float, bool]:
        """All voices for the line (``more``: another reader's); were they all of one mind?"""
        got = [self._spell(v, b, k, top) for v, k, top in VOICES[which]]
        t, c = _vote(got + ([more] if more else []), len(got))
        return _matras(t), c, len({"".join(ch for ch, _p in x if not ch.isspace()) for x in got}) == 1


def _share(a: Any, b: Any) -> float:
    """How much of the smaller box lies in the other."""
    x, y = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return x * y / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) if x > 0 and y > 0 else 0.0


def _matras(t: str) -> str:
    return re.sub("ँं|ंँ", "ँ", t)  # one sign, never both


def _page(image: Image.Image) -> Page:
    from .ocr import _to_tesseract_image

    rgb = _to_tesseract_image(image).convert("RGB")
    key = hashlib.sha1(repr(rgb.size).encode() + rgb.tobytes()).hexdigest()  # noqa: S324 - a name, not a secret
    with _lock:
        page = _pages.pop(key, None) or Page(rgb)
        _pages[key] = page
        while len(_pages) > 3:
            _pages.popitem(last=False)
        return page


def forget() -> None:
    """Drop remembered pages and models (tests; memory)."""
    global _broken
    with _lock:
        _pages.clear()
        _models.clear()
        _checked.clear()
        _broken = None


def _failed(e: Exception) -> None:
    global _broken
    if isinstance(e, Unavailable):
        _broken = str(e)
    logger.warning("Line OCR not used, Tesseract reads instead: %s: %s", type(e).__name__, str(e)[:200])


def _letters(t: str) -> int:
    return len(HAN.findall(t)) + len(KANA.findall(t)) + len(HANGUL.findall(t)) + len(DEVA.findall(t)) - len(re.findall("[\u0964-\u096f]", t)) + len(LATIN.findall(t))


def languages(image: Image.Image, book: str | None = None) -> dict[str, Any] | None:
    """The page's languages from its lines, in ``page_language.detect``'s form;
    None when they do not say it clearly (that check then looks itself)."""
    if not available():
        return None
    try:
        return _languages(image, book)
    except Exception as e:  # noqa: BLE001 - the other check answers
        _failed(e)
        return None


def _languages(image: Image.Image, book: str | None) -> dict[str, Any] | None:
    from . import page_language as pl
    from .content_classifier import is_spanish
    from .ocr import available_languages
    from .zh_variant import from_text

    got: dict[str, list[str]] = {"cjk": [], "latin": [], "ko": [], "hi": []}
    unsure = 0
    with _lock:
        page = _page(image)
        for box in page.boxes:
            x0, y0, x1, y1 = box
            t, c = page.line("cjk", box)
            if c >= SURE and _letters(t):
                got["cjk" if HAN.search(t) or KANA.search(t) else "latin"].append(t)
                continue
            if min(x1 - x0, y1 - y0) < 10 or unsure > 40:
                continue
            for which, code, own in (("korean", "ko", HANGUL), ("devanagari", "hi", DEVA)):
                t2, c2 = page.line(which, box)
                if c2 >= SURE_OWN and len(own.findall(t2)) >= 2 and (which != "korean" or c2 >= 0.95 or page.best(which, box)[2]):
                    # (Korean letters are seen in artwork too, but not the same ones in every cut)
                    got[code].append(t2)
                    break
            else:
                unsure += _letters(t) >= 2
    east = "".join(got["cjk"])
    kana, han = len(KANA.findall(east)), len(HAN.findall(east))
    web = re.compile(r"\S*(?:www\.|\.com|\.net|\.org|https?:)\S*", re.I)
    latin = [x for x in (web.sub(" ", t) for t in got["latin"]) if LATIN.search(x)]
    words = [w for t in latin for w in re.findall(r"[A-Za-z\u00c0-\u024f']{2,}", t)]
    confidence = "high"
    n = {"ja": 0, "zh": 0, "ko": len(HANGUL.findall("".join(got["ko"]))), "hi": len(DEVA.findall("".join(got["hi"]))),
         "en": sum(map(len, words))}
    if kana >= 3 and kana * 12 >= han:
        n["ja"] = kana + han
    elif pl.family(book) == "ja" and han <= pl.KANJI_ONLY_MAX:
        n["ja"], confidence = han, "medium"  # only kanji: the book says so
    else:
        n["zh"] = han
    if n["ko"] >= 5 and n["ja"] and len(set(KANA.findall(east))) < 5:
        n["ja"] = 0  # the same one or two signs again and again: drawn Korean claps, not Japanese
    need = {"ja": 6, "zh": 5, "ko": 5, "hi": 8, "en": 12}
    order = sorted((f for f in n if n[f] >= need[f]), key=lambda f: -n[f] * (0.4 if f == "en" else 1.0))
    if not order:
        return None
    best = order[0]
    langs = [best] + [f for f in order[1:] if n[f] >= 0.02 * n[best] and (f != "en" or (n[f] >= 14 and len(words) >= 4))]
    langs = langs[:pl.MAX_LANGUAGES]
    why = ""
    if "zh" in langs:
        v = from_text(east).get("variant")
        code = {"simplified": "zh-Hans", "traditional": "zh-Hant"}.get(v or "") or (book if book in ("zh-Hans", "zh-Hant") else "zh")
        why = "" if code != "zh" else " (Simplified or Traditional not certain; every character is read as it is drawn)"
        langs[langs.index("zh")] = code
    if "en" in langs and is_spanish(" ".join(latin)):
        langs[langs.index("en")] = "es"
    have = set(available_languages() or ())
    ocr = pl.ocr_languages(langs, have)
    return {"version": pl.VERSION, "languages": langs, "ocr_lang": ocr, "confidence": confidence, "empty": False,
            "scores": {f: float(v) for f, v in n.items()}, "missing_models": [],
            "note": f"Page language found automatically: {' and '.join(pl.LABELS[c] for c in langs)}{why}; read as {ocr}."}


def _spaced(b: str, a: str) -> str:
    """``b``'s letters with ``a``'s gaps between words (Tesseract puts a gap after every Korean syllable)."""
    x, y = b.replace(" ", ""), a.replace(" ", "")
    gaps, n = set(), 0
    for ch in a:
        if ch == " ":
            gaps.add(n)
        else:
            n += 1
    cut = set()
    for _op, i0, i1, j0, j1 in difflib.SequenceMatcher(None, y, x, autojunk=False).get_opcodes():
        if i1 - i0 == j1 - j0:
            cut |= {j0 + g - i0 for g in gaps if i0 <= g <= i1}
    return "".join((" " if i in cut and i else "") + c for i, c in enumerate(x))


def _agree(lang: str, a: str, ca: float, b: str, cb: float) -> tuple[str, float]:
    """One line read by this reader (a) and by Tesseract (b), confidences 0-100."""
    la, lb = _letters(a), _letters(b)
    like = bool(la and lb and 0.6 <= lb / la <= 1.7)
    if like and (cb >= 60 if lang == "spa" else ca < 85 <= cb):  # (Spanish: for the accents)
        return b, cb
    return a, ca


def _tesseract_line(rgb: Image.Image, box: tuple[int, int, int, int], lang: str) -> tuple[str, float]:
    import pytesseract

    from .ocr import tesseract_call

    crop = cut_out(rgb, box).convert("L")
    lo, hi = crop.getextrema()
    dark = sum(crop.histogram()[:128]) > crop.width * crop.height / 2
    sheet = Image.new("L", (crop.width + 20, crop.height + 20), lo if dark else hi)
    sheet.paste(crop, (10, 10))
    k = 48 / max(1, crop.height)
    if k > 1:
        sheet = sheet.resize((int(sheet.width * k), int(sheet.height * k)), Image.BICUBIC)
    d = tesseract_call(pytesseract.image_to_data, sheet, lang=lang, config="--psm 7", kind="bubble",
                       output_type=pytesseract.Output.DICT)
    words = [(str(t).strip(), float(c)) for t, c in zip(d["text"], d["conf"]) if str(t).strip()]
    n = sum(len(t) for t, _c in words)
    return " ".join(t for t, _c in words), sum(len(t) * c for t, c in words) / n if n else 0.0


def read(image: Image.Image, lang: str) -> dict[str, Any] | None:
    """{"lines": [{text, confidence, box}], "left_out": n} of a page in ``lang``, or
    None: Tesseract is to read this page."""
    if not available() or not supports(lang):
        return None
    try:
        return _read(image, [t.replace("_vert", "") for t in lang.lower().split("+")])
    except Exception as e:  # noqa: BLE001 - Tesseract reads the page
        _failed(e)
        return None


def _read(image: Image.Image, langs: list[str]) -> dict[str, Any] | None:
    from .ocr import available_languages

    east = any(x == "jpn" or x.startswith("chi_") for x in langs)
    lines, second, near = [], [], 0
    with _lock:
        page = _page(image)
        for box in page.look_closer() if "hin" in langs else page.boxes:
            t, c = page.line("cjk", box)
            own, agreed = "cjk", False
            for which, code, rx in (("korean", "kor", HANGUL), ("devanagari", "hin", DEVA)):
                if code in langs and (c < SURE or not _letters(t)):
                    t2, c2 = page.line(which, box)
                    if rx.search(t2) and (c2 >= c or not east) or not t:
                        t, c, agreed = page.best(which, box)
                        own = code
            if own == "cjk" and not east and (HAN.search(t) or KANA.search(t)):
                c = 0.0  # drawn sounds or art on a page in another language
            elif own == "cjk" and _letters(t) and not (HAN.search(t) or KANA.search(t)) and not {"eng", "spa"} & set(langs) and c < SURE:
                c = min(c, 0.49)
            if c < SURE_OWN and near < 4 and min(box[2] - box[0], box[3] - box[1]) >= INSIDE:
                near += 1
                which = "korean" if "kor" in langs else "devanagari_print" if "hin" in langs else "cjk"
                inside = page.look_inside(which, box, HANGUL if "kor" in langs else DEVA if "hin" in langs else EAST if east else LATIN)
                if inside and max(q for _b, _t, q in inside) > c:
                    lines += [{"text": t2, "confidence": round(100 * c2, 1), "box": b2} for b2, t2, c2 in inside]
                    continue
            lines.append({"text": t, "confidence": round(100 * c, 1), "box": box})
            again = ("kor" if own == "kor" and not (agreed and c >= SURE) else None) if own != "cjk" else ("spa" if "spa" in langs else "eng" if "eng" in langs else None)
            if own == "cjk" and (HAN.search(t) or KANA.search(t)):
                again = None
            if again and _letters(t) >= 1 and c > 0.3 and (again != "eng" or c < 0.85):
                second.append((len(lines) - 1, again))
        rgb = page.rgb
    big = [x for x in lines if min(x["box"][2] - x["box"][0], x["box"][3] - x["box"][1]) >= 12]
    tall = sum(1 for x in big if x["box"][3] - x["box"][1] > 1.5 * (x["box"][2] - x["box"][0]) and len(x["text"]) > 2)
    if not east:
        wide = sum(1 for x in lines if x["box"][2] - x["box"][0] > 0.35 * rgb.width and x["confidence"] >= KEEP)
        if (wide >= PROSE_LINES and sum(_letters(x["text"]) for x in lines) >= PROSE_LETTERS) or (tall >= 3 and tall > len(big) / 2):
            return None  # a book page, or a page lying on its side
    good = [x for x in big if x["confidence"] >= KEEP and _letters(x["text"])]
    known = [x for x in good if x["confidence"] >= 100 * SURE_OWN and _letters(x["text"]) >= 3]
    if len(big) >= 4 and len(good) * 3 < len(big) and not known:
        return None  # turned, or in a script nobody here knows (a few plain words among much artwork are kept)
    have = set(available_languages() or ())
    from .ocr_service import _bubbles

    asked = [(i, code, _bubbles.submit(_tesseract_line, rgb, lines[i]["box"], code)) for i, code in second if code in have]
    for i, code, f in asked:
        try:
            b, cb = f.result()
        except Exception as e:  # noqa: BLE001 - a second opinion: the first reading stands without it
            logger.warning("Second reading of a line failed: %s", type(e).__name__)
            continue
        x = lines[i]
        if code == "kor":  # one voice more
            x["text"], c, _one = page.best("korean", x["box"], [(ch, cb / 100) for ch in b])
            c *= 100
        else:
            x["text"], c = _agree(code, x["text"], x["confidence"], b, cb)
        x["confidence"] = round(c, 1)
    kept = [x for x in lines if x["text"].strip() and x["confidence"] >= (KEEP if _letters(x["text"]) else SIGNS)]
    left_out = sum(1 for x in lines if x not in kept and _letters(x["text"]) >= 2 and x["box"][3] - x["box"][1] >= 12)
    return {"lines": kept, "left_out": left_out}
