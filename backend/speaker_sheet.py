"""Who says a line: every speech bubble cut out together with what its tail leads to.

31 Dec, real answers for a Japanese comic: order and text were right and 4 of 12
lines went to the wrong person, although the same answer described both people
correctly. The model was given text, order and panels, but never where a bubble's
tail ends, and it was not asked to look: it went by turns ("he asks, she answers").
Asked for positions instead it gave made-up ones. In a small picture that holds one
bubble and the person at its tail it cannot go wrong that easily.

So the app cuts these small pictures itself, numbers them in reading order and
sends them as ONE more image in the same request. Where the lettering is comes
from the text recognition; bubble and tail are found from the pixels. A bubble
whose tail is not found is shown with everything around it. Nothing is decided
here and no speaker is ever guessed. Pure numpy + Pillow; works for any comic,
language and reading direction.
"""
from __future__ import annotations

import difflib
import io
import logging
import math
import re
import unicodedata
from collections import Counter
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import bubble_ocr

# The numbers of the cut-outs. Not 1, 2, 3: Gemini took those for the reading order and
# joined the fifth cut-out to its own fifth line (31 Dec).
PLACE_CODES = (52, 64, 29, 91, 33, 46, 58, 79)  # places without words
CODES = (47, 12, 83, 35, 68, 21, 94, 56, 19, 72, 38, 61, 25, 87, 43, 76)
MOST = len(CODES)   # bubbles on one sheet
CELL, GAP, HEAD, ARROW = 420, 12, 40, 44
SHORT_TAIL = 0.06   # of the bubble's smaller side; anything less is an uneven outline
PAPER = 9           # shades of grey the paper inside one bubble may differ
SURE = ("dialogue", "speech", "thought")


def _distance(inside: np.ndarray) -> np.ndarray:
    """Distance of every cell to the nearest one that is not ``inside``."""
    d = np.where(inside, 1e6, 0.0).astype(np.float32)
    x = np.arange(d.shape[1], dtype=np.float32)
    far = np.float32([1e6])

    def step(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        side = np.minimum(np.concatenate((far, a[:-1])), np.concatenate((a[1:], far))) + 1.414
        return np.minimum(b, np.minimum(a + 1, side))

    for y in range(1, len(d)):
        d[y] = step(d[y - 1], d[y])
    for y in range(len(d) - 2, -1, -1):
        d[y] = step(d[y + 1], d[y])
    d = np.minimum(d, np.minimum.accumulate(d - x, axis=1) + x)
    return np.minimum(d, np.minimum.accumulate((d + x)[:, ::-1], axis=1)[:, ::-1] - x)


class _Shapes:
    """The bubble around a piece of lettering: the area that has the very colour of
    the paper behind the letters, however light the scene around it is. bubble_ocr.find_bubbles looks for bubbles to READ and has
    to judge what is one; here the place of the words is known already."""

    def __init__(self, img: Image.Image) -> None:
        g = img.convert("L")
        self.scale = max(1.0, g.width / bubble_ocr.WORK)
        if self.scale > 1:
            g = g.resize((bubble_ocr.WORK, max(1, round(g.height / self.scale))), Image.BILINEAR)
        self.g = np.asarray(g, dtype=np.int16)
        self.maps: dict[int, tuple[np.ndarray, dict[int, tuple[list[Any], bool]]]] = {}

    def _areas(self, paper: int) -> tuple[np.ndarray, dict[int, tuple[list[Any], bool]]]:
        if paper not in self.maps:
            comps, edge = bubble_ocr._label_runs(np.abs(self.g - paper) <= PAPER)  # noqa: SLF001
            where, kept = np.zeros(self.g.shape, dtype=np.int32), {}
            for i, (runs, touches) in enumerate(zip(comps, edge), 1):
                if len(runs) > 8:
                    kept[i] = (runs, touches)
                    for y, a, b in runs:
                        where[y, a:b] = i
            self.maps[paper] = (where, kept)
        return self.maps[paper]

    def around(self, box: tuple[float, float, float, float]) -> dict[str, Any] | None:
        l, t, r, b = (int(v / self.scale) for v in box)
        l, t, r, b = max(0, l - 2), max(0, t - 2), r + 3, b + 3
        inside = self.g[t:b, l:r]
        if inside.size < 20:
            return None
        shades = np.bincount(np.clip(inside, 0, 255).ravel(), minlength=256)
        paper = int(np.convolve(shades, np.ones(9), "same").argmax())  # the most frequent shade
        paper = next((p for p in self.maps if abs(p - paper) <= 3), paper)
        if len(self.maps) >= 6 and paper not in self.maps:
            return None  # a page of many colours: enough was looked at
        where, kept = self._areas(paper)
        ids, counts = np.unique(where[t:b, l:r], return_counts=True)
        best = max(((n, i) for i, n in zip(ids.tolist(), counts.tolist()) if i in kept), default=None)
        if best is None or best[0] < 0.25 * inside.size:
            return None
        runs, touches = kept[best[1]]
        area = sum(e - a for _, a, e in runs)
        if touches or area > 0.3 * self.g.size:
            return None  # the paper itself, not a bubble
        x0, x1 = min(q[1] for q in runs), max(q[2] for q in runs)
        y0, y1 = min(q[0] for q in runs), max(q[0] for q in runs) + 1
        m = np.zeros((y1 - y0, x1 - x0), dtype=bool)
        for y, a, e in runs:
            m[y - y0, a - x0:e - x0] = True
        rows = np.maximum.accumulate(m, 1) & np.maximum.accumulate(m[:, ::-1], 1)[:, ::-1]
        cols = np.maximum.accumulate(m, 0) & np.maximum.accumulate(m[::-1], 0)[::-1]
        mask = rows & cols
        part = mask[max(0, t + 2 - y0):max(0, b - 3 - y0), max(0, l + 2 - x0):max(0, r - 3 - x0)]
        if part.sum() < 0.9 * max(1, (b - t - 5) * (r - l - 5)):
            return None  # the words do not stand inside it
        return {"mask": mask, "mask_box": (x0, y0, x1, y1), "scale": self.scale,
                "areas": (where, kept, best[1])}

    def goes_under(self, bubble: dict[str, Any], end: tuple[float, float], start: tuple[float, float]) -> int:
        """The bubble that begins right where this tail stops (0: none): it is covered there, not at its end."""
        where, kept, me = bubble["areas"]
        (ex, ey), (sx, sy) = ((x / self.scale, y / self.scale) for x, y in (end, start))
        n = math.hypot(ex - sx, ey - sy) or 1.0
        for step in range(3, 19):
            x, y = int(ex + (ex - sx) / n * step), int(ey + (ey - sy) / n * step)
            if not (0 <= y < where.shape[0] and 0 <= x < where.shape[1]):
                return 0
            other = int(where[y, x])
            if other and other != me:
                return 0 if kept[other][1] or sum(b - a for _, a, b in kept[other][0]) >= 0.3 * self.g.size else other
        return 0


def tail(bubble: dict[str, Any]) -> dict[str, Any] | None:
    """Where the bubble's tail ends and where it starts, in image pixels:
    what is left of its shape when everything thin is taken away. None: no clear tail."""
    m = np.pad(bubble["mask"], 3)
    small = min(m.shape)
    r = max(3, round(small * 0.16))
    core = _distance(m) > r
    if not core.any():
        return None
    body = _distance(~core) <= r * 1.12 + 1
    rest = m & ~body
    if not rest.any() or rest.sum() > 0.3 * m.sum():
        return None  # an uneven patch of the drawing, not a bubble with a tail
    away = _distance(~body)
    ys, xs = np.nonzero(rest)
    k = int(np.argmax(away[ys, xs]))
    if away[ys[k], xs[k]] < SHORT_TAIL * small:
        return None
    # A real tail ends in a point; one that is cut off goes on beneath something (another tail, a figure).
    y, x = ys[k], xs[k]
    near = _distance(m)[max(0, y - 6):y + 7, max(0, x - 6):x + 7].max()
    # The direction the tail itself runs in, from its root to its end.
    own = (np.abs(ys - y) + np.abs(xs - x)) < 3 * away[y, x]
    root = own & (away[ys, xs] < 0.5 * away[y, x])
    use = root if root.any() else own
    cy, cx = float(ys[use].mean()), float(xs[use].mean())
    x0, y0 = bubble["mask_box"][:2]
    s = bubble["scale"]
    return {"cut": bool(near > 4.2), "end": ((xs[k] - 3 + x0) * s, (ys[k] - 3 + y0) * s), "middle": ((cx - 3 + x0) * s, (cy - 3 + y0) * s)}


def leads_out(grey: np.ndarray, found: dict[str, Any], reach: float) -> bool:
    """Does the tail run into the edge of its panel or of the picture, with nothing drawn
    on the way? Then the voice comes from outside. Only a long straight dark line counts
    as an edge; anything else in the way, and the answer is no."""
    (tx, ty), (mx, my) = found["end"], found["middle"]
    n = math.hypot(tx - mx, ty - my) or 1.0
    dx, dy = (tx - mx) / n, (ty - my) / n
    h, w = grey.shape
    long, ground = max(24, round(2.5 * reach)), None

    def edge(x: int, y: int) -> bool:
        for line, at in ((grey[y], x), (grey[:, x], y)):
            dark = np.flatnonzero(line[max(0, at - 2 * long):at + 2 * long] >= 90)
            here = at - max(0, at - 2 * long)
            before, after = dark[dark < here], dark[dark > here]
            run = (after[0] if len(after) else min(len(line), at + 2 * long) - max(0, at - 2 * long)) - (before[-1] if len(before) else -1) - 1
            if run >= long:
                return True
        return False

    for step in range(1, round(1.1 * reach)):
        x, y = round(tx + dx * step), round(ty + dy * step)
        if not (0 <= x < w and 0 <= y < h):
            return True
        shade = int(grey[y, x])
        if shade < 90:
            if edge(x, y):
                return True
            if step > 0.4 * reach:
                return False  # something is drawn there
        elif step > 0.12 * reach:
            ground = shade if ground is None else ground
            if abs(shade - ground) > 24 and step > 0.4 * reach:
                return False
    return False


def _lettering(places: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Every place that may be somebody's words. The recognition's guess of the kind
    is too often wrong to leave a bubble out ("background" on a coloured strip):
    only drawn sounds stay away; Gemini leaves out what nobody says."""
    out = []
    for p in places or []:
        text = str(p.get("text") or "")
        box = p.get("box")
        kind = str(p.get("kind") or "").lower()
        if not (isinstance(box, (list, tuple)) and len(box) == 4) or kind == "sfx":
            continue
        if not any(c.isalpha() for c in text) or (kind not in SURE and len(re.sub(r"[\W_]+", "", text)) < 2):
            continue
        out.append({"box": tuple(float(v) for v in box), "text": text, "panel": p.get("panel")})
    return out


def cut_outs(img: Image.Image, places: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """``[{"letters": box, "window": box, "tail": its end or None}]`` in reading order.
    ``places``: the recognised text blocks (box in pixels of ``img``, text, kind)."""
    w, h = img.size
    page = min(w, h * 1.0) if h < 2 * w else w  # a long strip is measured by its width
    letters = _lettering(places)
    shapes = _Shapes(img)
    grey = np.asarray(img.convert("L"), dtype=np.int16)
    if not letters:  # nothing was read: the bubbles themselves, from the top
        bubbles = [b for b in bubble_ocr.find_bubbles(img, tailed=True) if tail(b)]
        letters = [{"box": b["box"], "text": ""} for b in sorted(bubbles, key=lambda b: b["box"][1])]
    out = []
    for t in letters[:MOST]:
        l, top, r, b = t["box"]
        own = shapes.around(t["box"])
        found = tail(own) if own else None
        over = shapes.goes_under(own, found["end"], found["middle"]) if found else 0
        if over:
            found["cut"] = True
        elif found and found["cut"]:
            found = None  # blunt, and nothing covers it: no clear tail; a wrong mark is worse than none
        reach = max(0.13 * page, 0.5 * min(r - l, b - top))
        if found:
            (tx, ty), (mx, my) = found["end"], found["middle"]
            n = math.hypot(tx - mx, ty - my) or 1.0
            on = reach * (2.4 if found["cut"] else 0.8)  # a covered tail leads further than it is seen
            px, py = tx + (tx - mx) / n * on, ty + (ty - my) / n * on
            far = reach * (1.7 if found["cut"] else 1.3)
            win = (px - far, py - far, px + far, py + far)
        else:
            win = (l - 2.4 * reach, top - 2.4 * reach, r + 2.4 * reach, b + 2.4 * reach)
        out.append({"panel": t.get("panel"), "area": own["areas"][2] if own else 0, "under": over, "text": t["text"], "letters": t["box"], "tail": found["end"] if found and not found["cut"] else None,
                                        "outside": bool(found and not found["cut"] and leads_out(grey, found, reach)),
                    "goes_on": bool(found and found["cut"]),
                    "window": (max(0, round(win[0])), max(0, round(win[1])), min(w, round(win[2])), min(h, round(win[3])))})
    return out


def _font(size: int) -> Any:
    try:
        return ImageFont.load_default(size=size)
    except (TypeError, OSError):  # an older Pillow
        return ImageFont.load_default()


def _leads_away(cut: dict[str, Any], cuts: list[dict[str, Any]]) -> bool:
    """Does this tail lead to a place clearly nearer to another bubble than to its own? There too
    Gemini took whoever stands below the bubble (31 Dec, two people drawn alike: without a note)."""
    if cut["outside"]:
        return False
    x, y = (cut["window"][0] + cut["window"][2]) / 2, (cut["window"][1] + cut["window"][3]) / 2
    far = [(math.hypot((c["letters"][0] + c["letters"][2]) / 2 - x, (c["letters"][1] + c["letters"][3]) / 2 - y), c is cut) for c in cuts]
    own = next(d for d, mine in far if mine)
    return any(d < 0.7 * own for d, mine in far if not mine)


def _two_people(cuts: list[dict[str, Any]], width: float) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Tails that end side by side in ONE panel, far from each other: two different people. Measured
    on 11 pages: the same person's tails end up to 0.12 of the page's width apart, two people's from 0.25."""
    ends = [c for c in cuts if c["tail"] and not c["outside"] and c.get("panel") is not None]
    return [(a, b) for i, a in enumerate(ends) for b in ends[i + 1:] if a["panel"] == b["panel"]
            and abs(a["tail"][0] - b["tail"][0]) > 0.24 * width and abs(a["tail"][1] - b["tail"][1]) < 0.12 * width]


def sheet(img: Image.Image, places: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """``{"image": (jpeg, mime), "count": n, "lines": which number holds which words}``:
    the numbered cut-outs as one image; None when there are none."""
    img = img.convert("RGB")
    cuts = [c for c in cut_outs(img, places) if c["window"][2] - c["window"][0] > 8 and c["window"][3] - c["window"][1] > 8]
    if not cuts:
        return None
    # Tails that cross: with the words in sight even two models of three took whoever stands below the
    # bubble, 17 answers of 17 (31 Dec). So the place is shown WITHOUT words too, under a number of its own:
    # Gemini only says who is drawn there, and which words belong to it the app knows.
    pairs = [(a, b) for a in cuts for b in cuts if a["under"] and a["under"] == b["area"] and a is not b]
    crossing = [x for pair in pairs for x in pair]
    apart = [c for c in cuts if (any(c is x for x in crossing) or _leads_away(c, cuts)) and (c["tail"] or c["goes_on"])][:len(PLACE_CODES)]
    places = {code: CODES[next(i for i, x in enumerate(cuts) if x is c)] for code, c in zip(PLACE_CODES, apart)}
    told = [f"The numbers {', '.join(map(str, places))} hold no words, only a piece of the scene. \"places\" must have {len(places)} "
            f"{'entry' if len(places) == 1 else 'entries'}, one for each of them: who is drawn there. "
            + " ".join(f"The words of {n} are said by whoever is drawn in {code}." for code, n in places.items())
            + " The tails of these bubbles lead away from them: do not go by who stands under a bubble."] if places else []
    code_of = {id(c): code for c, code in zip(cuts, CODES)}
    two = [(code_of[id(a)], code_of[id(b)]) for a, b in _two_people(cuts, min(img.size))]
    if two:  # a real answer of 31 Dec saw one person where two stood, and gave that one every line
        told.append("In one panel, their tails end at two different people: " + ", ".join(f"{a} and {b}" for a, b in two[:8])
                    + ". So \"people\" has at least two entries here, however alike they look: say what tells them apart.")
    cells, alone = [], []
    for c in cuts:
        marked = c["tail"] or c["goes_on"]
        x0, y0, x1, y1 = c["window"]
        k = min(CELL / (x1 - x0), CELL / (y1 - y0), 2.0)
        cell = img.crop(c["window"]).resize((max(1, round((x1 - x0) * k)), max(1, round((y1 - y0) * k))), Image.LANCZOS)
        draw = ImageDraw.Draw(cell)
        l, t, r, b = c["letters"]
        if not marked:
            draw.rectangle([(l - x0) * k - 3, (t - y0) * k - 3, (r - x0) * k + 3, (b - y0) * k + 3], outline=(230, 0, 0), width=3)
            cells.append(cell)
            continue
        for o in cuts:  # words of other bubbles in this place would only mislead
            a, u, e, v = ((o["letters"][0] - x0) * k, (o["letters"][1] - y0) * k, (o["letters"][2] - x0) * k, (o["letters"][3] - y0) * k)
            if a < cell.width and e > 0 and u < cell.height and v > 0:
                shade = Counter(img.crop(tuple(round(q) for q in o["letters"])).quantize(8).convert("RGB").getdata()).most_common(1)
                draw.rectangle([a - 3, u - 3, e + 3, v + 3], fill=shade[0][0] if shade else "white")
        if c["tail"]:
            tx, ty = (c["tail"][0] - x0) * k, (c["tail"][1] - y0) * k
            draw.ellipse([tx - 13, ty - 13, tx + 13, ty + 13], outline=(0, 90, 255), width=4)
        # The words above, and below them ONLY the place their tail leads to: with a whole
        # scene in the cut-out a small model still took whoever stands below the bubble.
        words = img.crop((max(0, round(l - 6)), max(0, round(t - 6)), min(img.width, round(r + 6)), min(img.height, round(b + 6))))
        z = min(CELL / words.width, CELL * 0.45 / words.height, 1.6)
        words = words.resize((max(1, round(words.width * z)), max(1, round(words.height * z))), Image.LANCZOS)
        if any(c is x for x in apart):  # besides, not instead: an answer can leave "places" out (31 Dec)
            alone.append(cell)
        both = Image.new("RGB", (max(words.width, cell.width), words.height + ARROW + cell.height), "white")
        both.paste(words, (0, 0))
        d = ImageDraw.Draw(both)
        d.rectangle([0, 0, words.width - 1, words.height - 1], outline=(230, 0, 0), width=3)
        m, y = min(60, both.width // 2), words.height
        d.line([m, y + 4, m, y + ARROW - 14], fill=(0, 90, 255), width=6)
        d.polygon([(m - 13, y + ARROW - 18), (m + 13, y + ARROW - 18), (m, y + ARROW - 3)], fill=(0, 90, 255))
        both.paste(cell, (0, y + ARROW))
        cells.append(both)
    codes = [*CODES[:len(cells)], *places]
    cells += alone
    cols = min(4, len(cells))
    rows = [cells[i:i + cols] for i in range(0, len(cells), cols)]
    heights = [max(c.height for c in row) for row in rows]
    out = Image.new("RGB", (cols * (CELL + GAP) + GAP, sum(heights) + len(rows) * (HEAD + GAP) + GAP), "white")
    draw, font, n, y = ImageDraw.Draw(out), _font(34), 0, GAP
    for row, high in zip(rows, heights):
        for i, cell in enumerate(row):
            x = GAP + i * (CELL + GAP)
            draw.text((x, y), str(codes[n]), fill=(230, 0, 0), font=font)
            out.paste(cell, (x, y + HEAD))
            draw.rectangle([x - 1, y + HEAD - 1, x + cell.width, y + HEAD + cell.height], outline=(150, 150, 150))
            n += 1
        y += HEAD + high + GAP
    buf = io.BytesIO()
    out.save(buf, "JPEG", quality=82)
    said = [re.sub(r"\s+", " ", c["text"]).strip()[:40] for c in cuts]
    return {"image": (buf.getvalue(), "image/jpeg"), "count": len(cuts), "places": places,
            "pairs": [tuple(CODES[next(i for i, x in enumerate(cuts) if x is c)] for c in pair) for pair in pairs],
            "two": two, "places_note": " ".join(told),
            "lines": "; ".join((f"{i} = \u201c{t}\u201d" if t else f"{i}") + (" [its tail leads out of the panel: nobody drawn says it]" if c["outside"] else "")
                               for i, t, c in zip(CODES, said, cuts)),
            "outside": [i for i, c in zip(CODES, cuts) if c["outside"]],
            "said": dict(zip(CODES, said)),
            "crossed": [(a["text"], b["text"]) for a, b in pairs]}


def of_page(picture: Any, places: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """``sheet`` of a page given as bytes or as a function that opens it. A help on
    top: when it fails, the page is narrated without it."""
    try:
        img = picture() if callable(picture) else Image.open(io.BytesIO(picture))
        w, h = img.size
        fits = [p for p in places or [] if isinstance(p.get("box"), (list, tuple)) and len(p["box"]) == 4
                and p["box"][2] <= w * 1.01 and p["box"][3] <= h * 1.01]
        return sheet(img, fits)
    except Exception as e:  # noqa: BLE001
        logging.getLogger("mangaverse").warning("the bubbles of a page could not be cut out: %s", e)
        return None


# ---------------------------------------------------------------------------
# The answer: are the speakers the ones the picture shows?
# ---------------------------------------------------------------------------
def _key(text: Any) -> str:
    """Letters, digits and vowel signs only. The signs count: without them लड़का and
    लड़की were one name (31 Dec). 丶 is how a comma is often recognised."""
    t = unicodedata.normalize("NFC", str(text or "")).casefold()
    return "".join(c for c in t if c != "丶" and unicodedata.category(c)[0] in "LMN")


def _letter(value: Any) -> str | None:
    v = str(value or "").strip()
    return v if v and v.casefold() not in ("null", "none", "nobody", "unknown", "?") else None


def _other_place(bubble: dict[str, Any], places: dict[int, str]) -> bool:
    """The number belongs to clearly other words, and these words to another number."""
    try:
        there = _key(places.get(int(bubble.get("n"))))
    except (TypeError, ValueError):
        return False
    mine = _key(bubble["line"])[:6]
    return bool(there and mine) and len(mine) > 2 and mine[:3] not in there and any(
        _key(t).startswith(mine[:4]) for n, t in places.items() if str(n) != str(bubble.get("n")))


_NOT_CALLED = ("own", "speaks", "spoken", "about", "mention")  # "how" of a name that is no call


def _calls(data: dict[str, Any]) -> list[tuple[dict[str, Any], dict[str, Any], str, str]]:
    """(entry of "called", its bubble, the letter of who says it, the name) for every
    line that calls the one who says it: impossible, so the name is on the wrong person."""
    out = []
    bubbles = [b for b in data.get("bubbles") or [] if isinstance(b, dict) and _letter(b.get("by"))]
    who = data.get("who") if isinstance(data.get("who"), dict) else {}
    for c in data.get("called") or []:
        name, line = _key(c.get("name")) if isinstance(c, dict) else "", _key(c.get("line"))[:8] if isinstance(c, dict) else ""
        if not name or not (line or c.get("n")) or str(c.get("how") or "").strip().lower().startswith(_NOT_CALLED):
            continue
        b = next((b for b in bubbles if (_key(b.get("line")).startswith(line) if line else str(b.get("n")) == str(c["n"]))), None)
        by = _letter(b.get("by")) if b else None
        own = str(who.get(by) or "").strip() if by else ""
        said = next((d for d in data.get("dialogue") or [] if isinstance(d, dict) and b and _key(d.get("text"))
                     and _key(d.get("text"))[:8] == _key(b.get("line"))[:8]), {})
        # "हरुका" says ハルカ: the same name in two scripts. The line's own translation shows it.
        if len(own) > 1 and _key(own) != name and re.search(rf"(?<!\w){re.escape(own)}(?!\w)", str(said.get("translation") or "")):
            out.append((c, b, by, own))
        elif by and (_letter(c.get("is")) == by or _key(own) == name):
            out.append((c, b, by, str(c["name"]).strip()))
    return out


_PERSON = re.compile(r"\b(?:person|man|woman|boy|girl|lady|child|kid|figure|character)\b", re.I)


def look_for_name(data: dict[str, Any]) -> None:
    """A person whose name is certainly wrong (``_calls``) and who was "described" by
    that very name: the look becomes the description. Is it English, it is translated
    together with the other lines (spoken_language.Repair)."""
    try:
        for _c, _b, by, name in _calls(data):
            for p in data.get("people") or []:
                if not isinstance(p, dict) or str(p.get("id") or "").strip() != by:
                    continue
                if _key(p.get("said")) and _key(name) not in _key(p.get("said")):
                    continue
                look = re.sub(r"^(?:is\s+)?(?:wears|wearing|has|with)\s+", "", str(p.get("look") or "").split(",")[0].strip(), flags=re.I)
                if not look or _key(name) in _key(look):
                    continue
                if not re.search("[A-Za-z]", look):  # in the narration's language already
                    p["said"] = look
                    continue
                look = re.sub(r"^(?:an?|the)\s+", "", look, flags=re.I) if _PERSON.search(look) else f"person with {look}"
                p["said"], p["said_from_look"] = f"the {look}", True
    except Exception:  # noqa: BLE001 - a check must never fail a page
        logging.getLogger("mangaverse").exception("a description could not be taken from the look")


SOMEONE = {"hi": "कोई", "ja": "誰か", "zh": "有人", "ko": "누군가", "es": "alguien", "en": "someone"}
_QUOTED = r'"[^"]*"|“[^”]*”|«[^»]*»|「[^」]*」|『[^』]*』'


def _not_by_name(text: Any, forms: list[str], said: list[str], instead: str) -> str:
    """The narrator's own words without a name; what the characters say stays as it is."""
    text = str(text or "")
    keep = "|".join([_QUOTED, *(re.escape(x) for x in sorted(said, key=len, reverse=True) if x)])
    names = "|".join(re.escape(f) for f in sorted({f for f in forms if f}, key=len, reverse=True))
    if not names:
        return text
    name = re.compile(rf"(?<![A-Za-z])(?:{names})(?![A-Za-z\u0900-\u097F])")
    out, at = [], 0
    for m in re.finditer(keep, text):
        out += [name.sub(instead, text[at:m.start()]), m.group(0)]
        at = m.end()
    out.append(name.sub(instead, text[at:]))
    done = "".join(out)
    return done[:1].upper() + done[1:] if text[:1] != done[:1] else done


def _forms(data: dict[str, Any], by: str, name: str) -> list[str]:
    """How the wrong name of this person is written in the answer."""
    who = data.get("who") if isinstance(data.get("who"), dict) else {}
    own = str(who.get(by) or "").strip()
    return [name, own] if _key(own) == _key(name) or not own else [own, name]


def _said(data: dict[str, Any]) -> list[str]:
    return [str(d.get("translation") or d.get("text") or "").strip().strip('"“”') for d in data.get("dialogue") or [] if isinstance(d, dict)]


_FEMALE = re.compile(r"(?:ती|रही|गई|गयी|ई) (?:है|हैं|थी|थीं)|\b(?:she|her|ella)\b", re.I)
_MALE = re.compile(r"(?:ता|ते|रहा|रहे|गया|गए|ा) (?:है|हैं|था|थे)|\b(?:he|his|him|él)\b", re.I)


def _by_places(data: dict[str, Any], who: dict[str, str], sent: dict[str, Any] | None, lang: str) -> set[int]:
    """Bubbles whose tails cross or lead under another bubble: the answer says who is drawn in each place WITHOUT words, the
    sheet knows which words belong to that place - together that is who says the line, whatever
    the same answer wrote beside the words. The line gets that speaker, and the storyteller's
    words next to it the same name. Returns the numbers that are settled; where the narration
    cannot be put right with certainty, ``settle`` finds the contradiction and says so."""
    seen: dict[int, str] = {}
    for p in data.get("places") or []:
        try:
            code, letter = int(p.get("n")), _letter(p.get("who"))
        except (AttributeError, TypeError, ValueError):
            continue
        if code in ((sent or {}).get("places") or {}) and letter in who:
            seen[sent["places"][code]] = letter  # type: ignore[index]
    texts = (sent or {}).get("said") or {}
    done: set[int] = set()
    pairs = [tuple(p) for p in (sent or {}).get("pairs") or []]
    for group in [*pairs, *((n,) for n in seen if not any(n in p for p in pairs))]:
        if any(n not in seen for n in group) or len({_key(who[seen[n]]) for n in group}) < len(group):
            continue  # not seen clearly: as before
        bubbles = [b for b in data.get("bubbles") or [] if isinstance(b, dict) and _key(b.get("line"))]
        lines = [d for d in data.get("dialogue") or [] if isinstance(d, dict) and _key(d.get("text"))]
        mine = {str(b.get("n")): (b, d) for b, d in _pair(bubbles, lines)}
        both = [mine.get(str(n)) for n in group]
        if None in both or any(_other_place(b, texts) for b, _ in both):  # type: ignore[misc]
            continue
        wrong = [(b, d, who.get(_letter(b.get("by")) or "", ""), who[seen[n]]) for (b, d), n in zip(both, group)  # type: ignore[misc]
                 if _letter(b.get("by")) != seen[n] or _key(d.get("speaker")) != _key(who[seen[n]])]
        for b, n in zip((x[0] for x in both), group):  # type: ignore[index]
            b["by"] = seen[n]
        if not wrong or _tell_right(data, [(d, str(d.get("speaker") or old), new) for _b, d, old, new in wrong], lang):
            for _b, d, _old, new in wrong:
                said = {_key(d.get("translation")), _key(d["text"])} - {""}
                for part in data.get("script") or []:
                    if isinstance(part, dict) and part.get("speaker") and _key(part.get("text")) in said:
                        part["speaker"] = new
                d["speaker"] = new
            done |= set(group)
    return done


def _told_of(name: str) -> str:
    """Whether the storyteller speaks of this person as of a man, a woman or neither; "" when the words do not say."""
    if re.search(r"वाली|लड़की|महिला|औरत|\b(?:girl|woman|lady)\b", name, re.I):
        return "f"
    if re.search(r"लड़का|लड़के|आदमी|\b(?:boy|man)\b", name, re.I):
        return "m"
    return "p" if re.search(r"व्यक्ति|\bperson\b", name, re.I) else ""


def _tell_right(data: dict[str, Any], wrong: list[tuple[dict[str, Any], str, str]], lang: str) -> bool:
    """The storyteller's words beside each of these lines name the right person: "A asks, "..."" becomes
    "B asks, "..."". Everything or nothing; a clause that cannot be found is no reason to guess.
    (The script often has only the lines and who says them; then there is nothing to change in it.)"""
    someone = SOMEONE.get(str(lang or "").lower()[:2], "someone")
    bare = lambda name: re.sub(r"^(?:the|an?|द)\s+", "", str(name).strip(), flags=re.I)  # noqa: E731 - "the person", "द person"
    called = lambda name: rf"(?:(?<![A-Za-z])(?:the|an?|द)\s+)?{re.escape(bare(name))}(?![A-Za-z])"  # noqa: E731

    def clause(pieces: list[str], spoken: list[int], i: int, name: str) -> tuple[int, int, int] | None:
        """(piece, from, to) of the clause that says who speaks piece ``i``: before it, or right behind it."""
        if i > 0 and i - 1 not in spoken:
            t = pieces[i - 1]
            start = max((m.end() for m in re.finditer(r"[.!?।。！？]\s", t)), default=0)
            if re.search(called(name), t[start:], re.I):
                return i - 1, start, len(t)
        if i + 1 < len(pieces) and i + 1 not in spoken:
            t = pieces[i + 1]
            end = next((m.end() for m in re.finditer(r"[.!?।。！？](?:\s|$)", t)), len(t))
            if re.search(called(name), t[:end], re.I):
                return i + 1, 0, end
        return None

    fits: list[bool] = []  # are both told of alike ("he says")? Seen in the narration, true for the script too

    def put(pieces: list[str], spoken: list[int], needed: bool) -> list[str] | None:
        """``pieces`` with the names exchanged; None when a line or its clause is not there."""
        found = []
        for d, old, new in wrong:
            said = [k for k in (_key(d.get("translation")), _key(d["text"])) if k]
            at = [i for i in spoken if _key(pieces[i]) in said]
            hit = clause(pieces, spoken, at[0], old) if len(at) == 1 and old else None
            if hit is None and not needed:
                continue
            if hit is None or any(h[0] == hit[0] and h[1] < hit[2] and hit[1] < h[2] for h, _o, _n in found):
                return None
            found.append((hit, old, new))
        kinds = {bool(_FEMALE.search(pieces[i][a:b])) if _FEMALE.search(pieces[i][a:b]) or _MALE.search(pieces[i][a:b]) else None for (i, a, b), _o, _n in found}
        if needed:
            fits.append(len(kinds) == 1 and len(found) > 1 or kinds == {None} or all(_told_of(o) == _told_of(n) != "" for _h, o, n in found))
        alike = fits[0]
        out = list(pieces)
        for (i, a, b), old, new in sorted(found, key=lambda f: -f[0][1]):
            text = out[i][a:b]
            # "he says" does not fit the other person when they are told of differently: no name then.
            swap = {old: new, new: old} if alike and new != someone else {old: someone}

            def other(m: re.Match[str], swap: dict[str, str] = swap) -> str:
                to = next(v for k, v in swap.items() if bare(k).lower() == bare(m.group(0)).lower())
                return to[:1].upper() + to[1:] if m.group(0)[:1].isupper() else to

            text = re.sub("|".join(called(x) for x in sorted(swap, key=len, reverse=True)), other, text, flags=re.I)
            out[i] = out[i][:a] + text + out[i][b:]
        return out

    told = re.split(f"({_QUOTED})", str(data.get("narration") or ""))
    new_told = put(told, list(range(1, len(told), 2)), True)
    if new_told is None:
        return False
    script = [p for p in data.get("script") or [] if isinstance(p, dict) and isinstance(p.get("text"), str)]
    parts = put([p["text"] for p in script], [i for i, p in enumerate(script) if p.get("speaker")], False) if script else []
    if parts is None:
        return False
    data["narration"] = "".join(new_told)
    for p, text in zip(script, parts):
        p["text"] = text
    return True


def _put_right(data: dict[str, Any], who: dict[str, str], lang: str = "en") -> set[str]:
    """Take a name off the person who only CALLS it. That person gets the description of
    their own look from the same answer ("said"), the one who is called gets the name when
    the answer itself says who that is. No second request: asked again, the small model
    repeated the mistake or mixed up the descriptions (31 Dec). Returns the letters for
    which there is no description; ``settle`` tells their lines without a speaker."""
    from . import spoken_language

    left: set[str] = set()
    looks = {str(p.get("id") or "").strip(): " ".join(str(p.get("said") or "").split())[:60].strip(" .।。")
             for p in data.get("people") or [] if isinstance(p, dict)}
    for c, _b, by, name in _calls(data):
        own = who.get(by, "")
        if not own or _key(own) != _key(name) and _letter(c.get("is")) != by:
            continue
        if _key(own) != _key(name):
            # A description stands there already: only the entry in "called" is wrong.
            c["is"] = None
            continue
        others = {_key(v) for k, v in who.items() if k != by}
        new = looks.get(by) or ""
        if lang in spoken_language._OWN and spoken_language.is_description(new):  # noqa: SLF001 - was not translated
            new = ""
        if not _key(new) or _key(new) in others or _key(name) in _key(new) or len(new) == 1:
            left.add(by)
            continue
        called = _letter(c.get("is"))
        # The name goes on only to somebody who has none yet: known by the description of their look.
        called = called if called != by and called in who and _key(who[called]) == _key(looks.get(called)) else None
        forms, was = _forms(data, by, name), who[called] if called else ""
        said = _said(data)

        def told(text: Any) -> str:
            text = _not_by_name(text, forms, said, "\ue000")
            if was:
                text = _not_by_name(text, [was], said, name)
            return text.replace("\ue000", new)

        def person(value: Any) -> Any:
            return new if _key(value) in map(_key, forms) else name if was and _key(value) == _key(was) else value

        for k in ("narration", "summary"):
            if data.get(k):
                data[k] = told(data[k])
        for p in data.get("script") or []:
            if isinstance(p, dict):
                p.update(speaker=person(p.get("speaker")), text=told(p.get("text")))
        for d in data.get("dialogue") or []:
            if isinstance(d, dict):
                d["speaker"] = person(d.get("speaker"))
        for x in data.get("cast") or []:
            if isinstance(x, dict):
                x["who"] = person(x.get("who"))
        if isinstance(data.get("characters"), list):
            data["characters"] = [person(x) for x in data["characters"]]
        who[by] = new
        if called:
            who[called] = name
        else:
            c["is"] = None
        data["names_corrected"] = [*data.get("names_corrected", []), name]
    data["who"] = {**(data.get("who") or {}), **who}
    return left


def _pair(bubbles: list[dict[str, Any]], lines: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """Each bubble with its line; both are in reading order."""
    pairs: list[tuple[dict[str, Any], dict[str, Any]]] = []
    k = 0
    for b in bubbles:
        first = _key(b["line"])[:12]
        hit = next((i for i in [*range(k, len(lines)), *range(k)]
                    if _key(lines[i]["text"]).startswith(first) and not any(lines[i] is p[1] for p in pairs)), None)
        if hit is None:  # a letter or two read differently: still the same line
            near = [(difflib.SequenceMatcher(None, first, _key(d["text"])[:12], autojunk=False).ratio(), -i) for i, d in enumerate(lines)
                    if not any(d is p[1] for p in pairs)] if len(first) > 3 else []
            hit = -max(near)[1] if near and max(near)[0] >= 0.75 else None
        if hit is not None:
            pairs.append((b, lines[hit]))
            k = hit + 1
    return pairs


def _remember_looks(data: dict[str, Any], who: dict[str, str], doubtful: set[str]) -> None:
    """What a person looks like goes with their name to the next pages' notes
    (character_memory). Without it the notes said "Haruka" and nobody could tell which
    of the two people drawn on the next page that is (31 Dec, real answers)."""
    cast = [c for c in data.get("cast") or [] if isinstance(c, dict)]
    for p in data.get("people") or []:
        name = who.get(str(p.get("id") or "").strip()) if isinstance(p, dict) else None
        look = " ".join(str(p.get("look") or "").split())[:120] if name else ""
        if not look or _key(name) in doubtful:
            continue
        entry = next((c for c in cast if _key(c.get("who")) == _key(name)), None)
        if entry is None:
            entry = {"who": name, "gender": "unknown", "evidence": "none", "quote": ""}
            cast.append(entry)
        entry["look"] = look
    data["cast"] = cast


def settle(data: dict[str, Any], sent: dict[str, Any] | None = None, lang: str = "en") -> list[str]:
    """Compare every line's speaker with what the same answer found at the end of
    that bubble's tail. Returns one note for each REAL doubt; a line whose speaker
    the picture confirms gets ``speaker_seen``. The words of a line and its place are
    never changed, and no speaker is ever made up; a name that is certainly on the
    wrong person is not told either ("someone" stands there):
    ``sent``: the ``sheet`` that went with the request: which words belong to each
    number, and which bubbles' tails cross. Unless the
    places settle it, nobody is named for those two lines, with one note (31 Dec: on one page
    16 of 16 answers had them the wrong way round).
    A line given to somebody else than its tail leads to, to nobody drawn, or to the
    person it calls by name, becomes a line without a named speaker."""
    lines = [d for d in data.get("dialogue") or [] if isinstance(d, dict) and str(d.get("text") or "").strip()
             and str(d.get("type") or "spoken").lower() not in ("sfx", "caption", "narration", "sign")]
    bubbles = [b for b in data.get("bubbles") or [] if isinstance(b, dict) and _key(b.get("line"))]
    who = {str(k).strip(): str(v).strip() for k, v in (data.get("who") if isinstance(data.get("who"), dict) else {}).items()
           if isinstance(v, str) and v.strip()}
    if who:  # the letters are for the working out only: never heard, never shown
        for d in [*(data.get("dialogue") or []), *(data.get("script") or [])]:
            if isinstance(d, dict) and str(d.get("speaker") or "").strip() in who and len(str(d["speaker"]).strip()) == 1:
                d["speaker"] = who[str(d["speaker"]).strip()]
    if not lines or not bubbles:
        return []
    places = (sent or {}).get("said") or {}
    settled = _by_places(data, who, sent, lang) if places else set()
    clear = {_key(places.get(n))[:10] for n in settled}
    crossed = [[_key(t)[:10] for t in pair] for pair in (sent or {}).get("crossed") or []]
    without = _put_right(data, who, lang)
    wrong_name = {by: name for _, _, by, name in _calls(data) if by in without}
    pairs = _pair(bubbles, lines)
    named = {_key(v): letter for letter, v in who.items()}
    used: dict[str, dict[str, int]] = {}  # a name written in another language: the person it is used for most
    for b, d in pairs:
        if _letter(b.get("by")) and _key(d.get("speaker")):
            n = used.setdefault(_key(d["speaker"]), {})
            n[_letter(b["by"])] = n.get(_letter(b["by"]), 0) + 1
    told = set()
    crossing: set[int] = set()
    notes = []
    # One person for two tails that end at two different people: whose lines these are, nobody knows.
    by_code = {str(b.get("n")): _letter(b.get("by")) for b, _d in pairs}
    mixed = {x for a, b in (sent or {}).get("two") or [] if by_code.get(str(a)) and by_code.get(str(a)) == by_code.get(str(b)) for x in (str(a), str(b))}
    people = [p for p in data.get("people") or [] if isinstance(p, dict)]
    if len(people) == 1 and (mixed or len(by_code) > 1 and _key(people[0].get("look")) == _key((sent or {}).get("one_for_two")) != ""):
        mixed = set(by_code)  # it saw one person on a page with two; or just did so on another page of the same answer
        data["one_for_two"] = str(people[0].get("look") or "")
    if mixed:
        notes.append("Speaker not certain: Gemini gave the lines of two different people to one person here, so nobody is named for them.")
    for b, d in pairs:
        name, by = str(d.get("speaker") or "").strip(), _letter(b.get("by"))
        if not _key(name) or _letter(name) is None:
            continue
        says = f'"{str(d["text"]).strip()[:60]}"'
        meant = named.get(_key(name)) or max(used.get(_key(name)) or {by: 1}, key=lambda x: (used.get(_key(name)) or {by: 1})[x])
        if str(b.get("n")) in mixed:
            why = ""
        elif _other_place(b, places):
            why = f"Gemini mixed up two speech bubbles here (its guess: {name})"
        elif by is not None and str(b.get("n")) in map(str, (sent or {}).get("outside") or []):
            why = f"the speech bubble leads out of the panel, where nobody is drawn (Gemini's guess: {name})"
        elif by is None:
            why = f"the picture does not show who says it (Gemini's guess: {name})"
        elif meant != by:
            why = f"Gemini gave it to {name}, but the speech bubble leads to {who.get(by) or b.get('there') or 'somebody else'}"
        elif by in wrong_name and (_key(name) == _key(wrong_name[by]) or _key(who.get(by)) == _key(wrong_name[by])):
            why = f"Gemini gave this person's lines to {name}, but one of them calls that very person ({wrong_name[by]})"
        elif any(_key(d["text"])[:10] in p and not set(p) <= clear for p in crossed):
            # A name nobody confirmed is not told as a fact; a note next to it is not enough.
            here = next(p for p in crossed if _key(d["text"])[:10] in p and not set(p) <= clear)
            if id(here) not in crossing:
                crossing.add(id(here))
                both = " and ".join(f'"{x["text"][:40]}"' for _, x in pairs if _key(x["text"])[:10] in here)
                notes.append(f"Speaker not certain: the tails of two speech bubbles cross here, so nobody is named for {both}.")
            why = ""
        else:
            d["speaker_seen"] = True
            continue
        if not why:
            pass  # said once for all of them
        elif by not in wrong_name or by not in told:  # one note for all lines of a person with a wrong name
            notes.append(f"Speaker not certain: {says} - {why}.")
        if by in wrong_name:
            told.add(by)
            data["cast"] = [x for x in data.get("cast") or [] if not (isinstance(x, dict) and _key(x.get("who")) == _key(name))]
        said = _key(d.get("translation")) or _key(d["text"])
        if by not in told:  # what is not certain is not told as a fact either
            _tell_right(data, [(d, name, SOMEONE.get(str(lang or "").lower()[:2], "someone"))], lang)
        d["speaker"] = None
        for part in data.get("script") or []:
            if isinstance(part, dict) and part.get("speaker") and _key(part.get("text")) in (said, _key(d["text"])):
                part["speaker"] = None
    twice = {n for n in map(_key, who.values()) if sum(_key(v) == n for v in who.values()) > 1}
    for by in told:
        forms, said, instead = _forms(data, by, wrong_name[by]), _said(data), SOMEONE.get(str(lang or "").lower()[:2], "someone")
        for part in [data, *(p for p in data.get("script") or [] if isinstance(p, dict))]:
            for k in ("narration", "summary") if part is data else ("text",):
                if part.get(k):
                    part[k] = _not_by_name(part[k], forms, said, instead)
    _remember_looks(data, who, {_key(n) for n in wrong_name.values()} | twice)
    if twice:
        same = sorted({v for v in who.values() if _key(v) in twice})
        notes.append(f"Speaker not certain: two different people on this page have the same name ({', '.join(same)}).")
    return notes
