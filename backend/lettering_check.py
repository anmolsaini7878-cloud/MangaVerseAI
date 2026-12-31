"""Finds lettering in a picture WITHOUT trusting the page's saved OCR (24 Dec).

Why: the real 8-picture test lost the word "YOU". The saved OCR had not read it
either, so every existing check (Gemini's lines against the OCR) called the
answer complete. The word stood in a speech bubble that the capture had cut in
two: "YOU" at the end of picture 24, "BASTARD! WHAT DID YOU SAY?!" at the top of
picture 25.

How (all on this computer, nothing is sent anywhere):
1. ``find_blocks``: groups of letter-sized dark shapes on a light ground, from
   the pixels alone. It needs no language and no OCR.
2. ``read_blocks``: the groups are enlarged, put under each other on one sheet
   and read by Tesseract ONCE. A word the full-page run missed is often read
   here, because the sheet has no artwork.
3. ``seam``: the end of a picture and the start of the next one put together
   again; a group of letters crossing the cut is one split bubble.
4. ``missing_from``: what was read with confidence but is in none of the reply's
   lines. Detection only: nothing is ever added to a narration from here.

Limits, on purpose: lettering drawn over artwork (most sound effects) and light
text in coloured windows are not found (tried 24 Dec: it found no more and gave
a false alarm); vertical text is located but not read.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from typing import Any

WORK_W = 900          # pictures are looked at in this width
BRIGHT = 185          # lighter than this is "paper"
KNOWN_CONF = 70.0     # Tesseract's confidence for a word that may count as a neighbour
MIN_CONF = 88.0       # ... and for a word that is called missing (misreads were 69-81)
SEAM_H = 0.42         # part of the width looked at on each side of a cut
SHEET_LETTERS = (34, 46)  # letters are enlarged to these heights: two readings of the same place
AGREED_CONF = 50.0    # a word both readings agree on needs only this


def _gray(img: Any) -> Any:
    import numpy as np

    im = img.convert("L")
    if im.width != WORK_W:
        im = im.resize((WORK_W, max(1, round(im.height * WORK_W / im.width))))
    return np.asarray(im)


def _components(mask: Any) -> list[tuple[int, int, int, int, int]]:
    """Connected shapes of a mask as (x0, y0, x1, y1, pixels). Run based."""
    import numpy as np

    h, w = mask.shape
    pad = np.zeros((h, w + 2), dtype=np.int8)
    pad[:, 1:-1] = mask
    d = np.diff(pad, axis=1)
    ys, xs = np.nonzero(d == 1)
    _, xe = np.nonzero(d == -1)
    n = len(ys)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    first = np.searchsorted(ys, np.arange(h + 1)).tolist()
    sx, ex = xs.tolist(), xe.tolist()
    for y in range(1, h):
        i, j, ie, je = first[y - 1], first[y], first[y], first[y + 1]
        while i < ie and j < je:
            if sx[i] <= ex[j] and sx[j] <= ex[i]:  # touching, corners included
                a, b = find(i), find(j)
                if a != b:
                    parent[max(a, b)] = min(a, b)
            if ex[i] < ex[j]:
                i += 1
            else:
                j += 1
    boxes: dict[int, list[int]] = {}
    for k in range(n):
        r = find(k)
        y = int(ys[k])
        b = boxes.get(r)
        if b is None:
            boxes[r] = [sx[k], y, ex[k], y + 1, ex[k] - sx[k]]
        else:
            b[0], b[2], b[3] = min(b[0], sx[k]), max(b[2], ex[k]), y + 1
            b[4] += ex[k] - sx[k]
    return [tuple(b) for b in boxes.values()]  # type: ignore[misc]


def find_blocks(img: Any) -> list[dict[str, Any]]:
    """Places that look like lettering: ``{"box": (x0, y0, x1, y1), "letters":
    n, "size": letter height, "light": text lighter than its ground}`` in a
    picture WORK_W wide, top to bottom."""
    g = _gray(img)
    out = [{**b, "light": False} for b in _blocks_of(g)] + [{**b, "light": True} for b in _blocks_of(255 - g)]
    return sorted(_side_by_side(out), key=lambda b: (b["box"][1], b["box"][0]))


def _over_the_cut(blocks: list[dict[str, Any]], img: Any, cut: int) -> list[dict[str, Any]]:
    """A picture can end between two lines of a bubble that stand far apart.
    The lines on both sides of the cut are one text when there is nothing but
    the bubble's own ground between them (no outline, no drawing)."""
    import numpy as np

    g = _gray(img)
    blocks = list(blocks)
    for a in [b for b in blocks if b["box"][3] <= cut + 2]:
        p = a["box"]
        for b in blocks:
            q = b["box"]
            size = min(a["size"], b["size"])
            if (b is a or q[1] < cut - 2 or a["light"] != b["light"] or max(a["size"], b["size"]) > 1.5 * size
                    or q[1] - p[3] > 2.0 * size or min(p[2], q[2]) - max(p[0], q[0]) < 0.5 * min(p[2] - p[0], q[2] - q[0])):
                continue
            between = g[p[3] + 2:q[1] - 2, min(p[0], q[0]):max(p[2], q[2])]
            if a["light"]:
                between = 255 - between
            if between.size and float(np.mean(between >= BRIGHT)) < 0.995:
                continue
            blocks.remove(b)
            blocks[[x is a for x in blocks].index(True)] = {
                **a, "letters": a["letters"] + b["letters"],
                "box": (min(p[0], q[0]), p[1], max(p[2], q[2]), q[3])}
            break
    return blocks


def _side_by_side(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Pieces of one text that stand beside each other become one block."""
    blocks = list(blocks)
    i = 0
    while i < len(blocks):
        a = blocks[i]
        for j in range(i + 1, len(blocks)):
            b = blocks[j]
            p, q = a["box"], b["box"]
            size = min(a["size"], b["size"])
            tall = min(p[3] - p[1], q[3] - q[1])
            if (a["light"] == b["light"] and max(a["size"], b["size"]) <= 1.5 * size
                    and max(p[0], q[0]) - min(p[2], q[2]) <= 1.8 * size
                    and min(p[3], q[3]) - max(p[1], q[1]) >= 0.7 * tall):
                blocks[i] = {**a, "letters": a["letters"] + b["letters"],
                             "box": (min(p[0], q[0]), min(p[1], q[1]), max(p[2], q[2]), max(p[3], q[3]))}
                del blocks[j]
                break
        else:
            i += 1
    return blocks


def _blocks_of(g: Any) -> list[dict[str, Any]]:
    """Dark letters on a light ground (for light letters: the negative)."""
    import numpy as np

    h, w = g.shape
    paper = g >= BRIGHT
    integral = np.pad(paper.astype(np.int32).cumsum(0).cumsum(1), ((1, 0), (1, 0)))

    def light(x0: int, y0: int, x1: int, y1: int) -> float:
        x0, y0, x1, y1 = max(0, x0), max(0, y0), min(w, x1), min(h, y1)
        area = max(1, (x1 - x0) * (y1 - y0))
        return float(integral[y1, x1] - integral[y0, x1] - integral[y1, x0] + integral[y0, x0]) / area

    letters = []
    for x0, y0, x1, y1, n in _components(~paper):
        bw, bh = x1 - x0, y1 - y0
        if not (4 <= bh <= 64 and 2 <= bw <= 90) or n < 10:
            continue
        # Light all round: the frame just outside the shape is paper.
        m = 3
        ring = ((x1 - x0 + 2 * m) * (y1 - y0 + 2 * m), light(x0 - m, y0 - m, x1 + m, y1 + m))
        inside = light(x0, y0, x1, y1) * bw * bh
        frame = (ring[1] * ring[0] - inside) / max(1, ring[0] - bw * bh)
        if frame < 0.86:
            continue
        letters.append((x0, y0, x1, y1))
    if not letters:
        return []
    tall = [b for b in letters if b[3] - b[1] >= 11]
    # Neighbours: a gap below about one letter height, similar size.
    n = len(letters)
    parent = list(range(n))

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    order = sorted(range(n), key=lambda i: letters[i][1])
    for oi, i in enumerate(order):
        a = letters[i]
        ha = a[3] - a[1]
        for j in order[oi + 1:]:
            b = letters[j]
            if b[1] - a[3] > 48:
                break
            hb = b[3] - b[1]
            size = max(ha, hb)
            dx, dy = max(a[0], b[0]) - min(a[2], b[2]), max(a[1], b[1]) - min(a[3], b[3])
            if dx <= 1.0 * size and dy <= 1.1 * size:
                parent[find(i)] = find(j)
    groups: dict[int, list[tuple[int, int, int, int]]] = {}
    for i in range(n):
        groups.setdefault(find(i), []).append(letters[i])
    out = []
    for bs in groups.values():
        big = [b for b in bs if b in tall]
        if len(big) < 2:
            continue
        hs = sorted(b[3] - b[1] for b in big)
        size = hs[len(hs) // 2]
        x0, y0 = min(b[0] for b in bs), min(b[1] for b in bs)
        x1, y1 = max(b[2] for b in bs), max(b[3] for b in bs)
        # Letters of one text have about the same height; scribbles do not.
        even = sum(0.6 * size <= x <= 1.5 * size for x in hs) / len(hs)
        if even < 0.6 or light(x0 - 4, y0 - 4, x1 + 4, y1 + 4) < 0.5:
            continue
        out.append({"box": (x0, y0, x1, y1), "letters": len(big), "size": size})
    return out


def read_blocks(img: Any, blocks: list[dict[str, Any]], lang: str) -> list[dict[str, Any]]:
    """Each block with ``words``: [(word, confidence)]. Read twice, in two
    sizes: a word both readings give is as good as a clear one (the real lost
    "YOU" was read right, with a confidence of only 69)."""
    if not blocks:
        return []
    first, second = (_read_in_size(img, blocks, lang, size) for size in SHEET_LETTERS)
    out = []
    for b, one, two in zip(blocks, first, second):
        again = [key(w) for w, c in two if c >= AGREED_CONF]
        words = []
        for w, c in one:
            k = key(w)
            if k and k in again:
                again.remove(k)
                c = max(c, MIN_CONF if c >= AGREED_CONF else c)
            elif len(k) <= 3:
                c = min(c, MIN_CONF - 1)  # a short word only one reading gives is no evidence
            words.append((w, c))
        out.append({**b, "words": words})
    return out


def _read_in_size(img: Any, blocks: list[dict[str, Any]], lang: str, letter: int) -> list[list[tuple[str, float]]]:
    from PIL import Image, ImageOps

    src = img.convert("RGB")
    k = src.width / WORK_W
    tiles = []
    for b in blocks:
        x0, y0, x1, y1 = b["box"]
        m = max(6, b["size"] // 2)
        t = src.crop((round(max(0, x0 - m) * k), round(max(0, y0 - m) * k),
                      min(src.width, round((x1 + m) * k)), min(src.height, round((y1 + m) * k))))
        f = min(4.0, letter / max(1.0, b["size"] * k))
        if b.get("light"):
            t = ImageOps.invert(t)
        tiles.append(t.resize((max(1, round(t.width * f)), max(1, round(t.height * f)))))
    gap = 60
    sheet = Image.new("RGB", (max(t.width for t in tiles) + 2 * gap, sum(t.height + gap for t in tiles) + gap), "white")
    y, spans = gap, []
    for t in tiles:
        sheet.paste(t, (gap, y))
        spans.append((y - gap // 2, y + t.height + gap // 2))
        y += t.height + gap
    words = _read_sheet(sheet, lang)
    return [[(str(t), float(c)) for t, c, cy in words if a <= cy < z] for a, z in spans]


def _read_sheet(sheet: Any, lang: str) -> list[tuple[str, float, float]]:
    """(word, confidence, middle height) for a sheet; psm 6 = one text block."""
    import pytesseract

    from .ocr import resolve_lang, tesseract_call

    use, _notes = resolve_lang(lang)
    d = tesseract_call(pytesseract.image_to_data, sheet, lang=use, config="--psm 6", kind="page",
                       output_type=pytesseract.Output.DICT)
    out = []
    for i, t in enumerate(d["text"]):
        t = str(t).strip()
        c = float(d["conf"][i])
        if t and c >= 0:
            out.append((t, c, d["top"][i] + d["height"][i] / 2))
    return out


def key(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "").casefold() if ch.isalnum())


def _words(text: str) -> list[str]:
    return [k for k in (key(x) for x in re.split(r"[\s/|\-\u2013\u2014\u2026.]+", (text or "").replace("\u2019", "'"))) if k]


# Letters that comic lettering makes Tesseract confuse (all measured on the
# owner's chapter: ARE -> APE, DID -> DIO, BUT -> BLIT, PUT -> PLT).
_CONFUSED = str.maketrans({"r": "p", "d": "o", "q": "o", "0": "o", "l": "i", "1": "i", "u": "i", "5": "s", "8": "b"})


def _shape(word: str) -> str:
    return re.sub("i+", "i", word.translate(_CONFUSED))


def _like(a: str, b: str) -> bool:
    if a == b or _shape(a) == _shape(b) or (a[-1:] == "p" and a[:-1] == b):  # "ME?" read as "MEP"
        return True
    if min(len(a), len(b)) < 4:
        return False
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() >= 0.7


def _take(word: str, have: list[str], clear: bool = True) -> bool:
    """Is ``word`` in the reply? Each word of the reply answers for ONE word of
    the picture ("YOU BASTARD! WHAT DID YOU SAY?!" has two YOU)."""
    if len(word) == 1:  # "I", "A" - or a scribble: it never uses up a longer word
        if word in have:
            have.remove(word)
            return True
        return False
    if word not in have:
        for i in range(len(have) - 1):  # "FOR ME" read as one word
            if _shape(have[i] + have[i + 1]) == _shape(word):
                del have[i:i + 2]
                return True
    rules = [lambda h: h == word, lambda h: _like(word, h)]
    if clear:  # a scribble must not use up part of a real word ("tH" of "THERE")
        rules.append(lambda h: word in h or (len(h) >= 4 and h in word))
    for same in rules:
        for i, h in enumerate(have):
            if same(h):
                if h != word and len(h) > len(word) + 1 and word in h:
                    have[i] = h.replace(word, "", 1)  # "wont" read as "won" + "t", or two words written as one
                else:
                    del have[i]
                return True
    return False


_TWO = frozenset("am an as at be by do go he if in is it me my no of oh on or ow so to up us we".split())


def missing_from(blocks: list[dict[str, Any]], lines: list[str]) -> list[list[str]]:
    """Per block: words read with confidence that no line of the reply has.
    Detection only. A two-letter word needs three clearly read neighbours."""
    have = [w for ln in lines for w in _words(ln)]
    out = []
    for b in blocks:
        gone, known = [], 0
        best: dict[str, float] = {}
        for t, c in b.get("words") or []:
            for w in _words(t):
                best[w] = max(best.get(w, 0.0), c)
        for w, c in [(w, c) for t, c in b.get("words") or [] for w in _words(t)]:
            if _take(w, have, c >= KNOWN_CONF):
                known += c >= KNOWN_CONF
            elif best[w] >= MIN_CONF and w.isalpha() and (len(w) >= 3 or w in _TWO):
                gone.append(w)
        long = sum(len(w) >= 3 for w in gone)
        out.append([w for w in gone if len(w) >= 3 or known + long >= 3])
    return out


def is_one_scroll(a: Any, b: Any) -> bool:
    """Was one long picture cut between ``a`` and ``b``? The last rows of one
    and the first rows of the other then look alike."""
    import numpy as np

    if a is None or b is None or abs(a.width - b.width) > 0.02 * max(a.width, b.width):
        return False
    # Only the few rows at the cut are looked at.
    end = _gray(a.crop((0, a.height - 4, a.width, a.height)))[-1].astype(np.int16)
    start = _gray(b.crop((0, 0, b.width, 4)))[0].astype(np.int16)
    return float(np.abs(end - start).mean()) <= 14.0


def text_goes_on(a: Any, b: Any) -> bool:
    """Is a text cut between ``a`` and ``b`` although the drawings around it
    change there? A webtoon is often cut exactly where a new panel begins, so
    most of the row differs while a bubble lies across the cut (24 Dec, pictures
    73/74: "THESE | BASTARDS ARE..." was told twice; also 29/30 and 40/41). Asked
    only about the place of the text itself: letters cut in two go on at the same
    places on the other side; between two lines both sides have letters of one
    size on the same empty ground."""
    import numpy as np

    if a is None or b is None or abs(a.width - b.width) > 0.02 * max(a.width, b.width):
        return False
    k = a.width / WORK_W
    up, down = min(a.height, round(150 * k)), min(b.height, round(150 * k))
    if up < 20 * k or down < 20 * k:
        return False
    top = a.convert("RGB").crop((0, a.height - up, a.width, a.height))
    both = under(top, [b], down)
    cut = round(top.height * WORK_W / top.width)
    end = _gray(a.crop((0, a.height - 4, a.width, a.height)))[-1].astype(np.int16)
    start = _gray(b.crop((0, 0, b.width, 4)))[0].astype(np.int16)
    for t in _over_the_cut(find_blocks(both), both, cut):
        x0, y0, x1, y1 = t["box"]
        if not (y0 < cut - 4 and y1 > cut + 4 and t["letters"] >= 4):
            continue
        row_a, row_b = end[x0:x1], start[x0:x1]
        ink_a, ink_b = ((row_a >= BRIGHT, row_b >= BRIGHT) if t["light"] else (row_a < BRIGHT, row_b < BRIGHT))
        if max(ink_a.mean(), ink_b.mean()) >= 0.03:
            if float((ink_a & ink_b).sum()) >= 0.4 * float((ink_a | ink_b).sum()):
                return True
            continue
        halves = [find_blocks(both.crop(box)) for box in ((0, 0, both.width, top.height), (0, top.height, both.width, both.height))]
        if all(any(h["light"] == t["light"] and h["letters"] >= 2 and 2 * abs(h["size"] - t["size"]) <= t["size"]
                   and h["box"][0] < x1 and h["box"][2] > x0 for h in half) for half in halves):
            return True
    return False


def under(img: Any, following: list[Any], extra: int) -> Any:
    """``img`` with the first ``extra`` rows of what follows put under it."""
    from PIL import Image

    img = img.convert("RGB")
    extra = min(extra, sum(f.height for f in following))
    both = Image.new("RGB", (img.width, img.height + extra), "white")
    both.paste(img, (0, 0))
    y = img.height
    for f in following:
        if y >= both.height:
            break
        both.paste(f.convert("RGB"), (0, y))
        y += f.height
    return both


def scan(img: Any, following: Any | None, lang: str, *, read: bool = True) -> dict[str, Any]:
    """The lettering that STARTS in ``img``. When ``following`` (a picture, or
    the next few in order) continues the same scroll its beginning is put under
    ``img`` first, so a bubble cut in two (or by several short pictures) is seen
    and read whole. ``cut``: where ``img`` ends (WORK_W wide)."""
    img = img.convert("RGB")
    chain: list[Any] = []
    last = img
    for f in ([] if following is None else following if isinstance(following, (list, tuple)) else [following]):
        if not (is_one_scroll(last, f) or text_goes_on(last, f)):
            break
        chain.append(f)
        last = f
    joined = bool(chain)
    cut = round(img.height * WORK_W / img.width)
    total = sum(f.height for f in chain)
    extra = round(SEAM_H * img.width)
    while True:
        both = under(img, chain, extra) if joined else img
        found = find_blocks(both)
        if joined:
            found = _over_the_cut(found, both, cut)
        blocks = [b for b in found if b["box"][1] < cut - 2]
        end = round(both.height * WORK_W / both.width)
        # The lettering runs to the end of what was added: look further down.
        if not joined or extra >= total or not any(b["box"][3] > max(cut + 2, end - 40) for b in blocks):
            break
        extra *= 2
    out = []
    for b in read_blocks(both, blocks, lang) if read else [{**b, "words": []} for b in blocks]:
        split = joined and b["box"][3] > cut + 2
        out.append({"box": list(b["box"]), "letters": b["letters"], "size": b["size"], "split": split,
                    "words": b["words"]})
    return {"cut": cut, "joined": joined, "chain": len(chain), "blocks": out}


_LEGAL = re.compile(r"copyright|all rights reserved|protected under|unauthori[sz]ed|tappytoon|www|webtoons?\.com", re.I)


def _not_story(b: dict[str, Any]) -> bool:
    """Site addresses, credits and legal notices: the narrator leaves them out."""
    text = " ".join(t for t, _c in b.get("words") or [])
    if not text:
        return False
    x0, y0, x1, y1 = b["box"]
    if len(key(text)) <= 4 and text.isascii() and y1 - y0 > 1.5 * (x1 - x0):
        return True  # a few letters in a tall box: strokes of the artwork
    if _LEGAL.search(text):
        return True
    from .content_filter import clean_text

    return not clean_text(text).clean_text.strip()


PROSE_WORDS = 110       # words on one picture ...
PROSE_BLOCK_WORDS = 45  # ... or in one block: more than any speech bubble holds


def is_prose(s: dict[str, Any]) -> bool:
    """A page of a novel: its reply retells the text and lists only the spoken
    lines, so "a word is not in the lines" says nothing (measured on a real
    light novel: all 31 pages looked incomplete)."""
    n = [len([w for w, c in b.get("words") or [] if c >= KNOWN_CONF and len(key(w)) >= 2]) for b in s["blocks"]]
    return sum(n) > PROSE_WORDS or max(n, default=0) > PROSE_BLOCK_WORDS


def own_part(scans: list[dict[str, Any] | None], i: int, before: dict[str, Any] | None = None) -> float:
    """Down to here (WORK_W wide) the lettering of picture ``i`` belongs to a
    bubble that began in a picture before it; it is judged there, on the joined
    picture. 0: nothing does."""
    own, down = 0.0, 0.0
    for prev in [*reversed(scans[:i]), before]:
        if not prev:
            break
        down += prev["cut"]
        own = max([own] + [b["box"][3] - down for b in prev["blocks"] if b["split"]])
    return own


_END = re.compile(r"[\s\"'\u201c\u201d\u2018\u2019\u300c\u300d]+")


def told_again(before: list[str], lines: list[dict[str, Any]], own: list[dict[str, Any]] | None) -> list[int]:
    """Lines of a picture that repeat the end of a line already told with the
    picture before it, where a bubble is cut between the two (the real case:
    "YOU BASTARD! WHAT DID YOU SAY?!" and then again "BASTARD! WHAT DID YOU
    SAY?!"). ``own``: the lettering that is really the picture's own (None: it
    could not be read); a line that stands there too is no repetition."""
    out = []
    told = [t for t in before if t and t.strip()]
    for i, line in enumerate(lines[:3]):
        if line.get("type") == "sfx":
            continue
        text = str(line.get("text") or "")
        words = _words(text)
        if not words:
            marks = _END.sub("", text)
            if i == 0 and marks and any(_END.sub("", t) == marks for t in told[-2:]):
                out.append(i)
            continue
        if own is None:
            k = key(text)
            if i == 0 and len(k) >= 3 and any(key(t).endswith(k) for t in told):
                out.append(i)
            continue
        same = any(len(w) >= len(words) and all(_like(a, b) for a, b in zip(w[-len(words):], words))
                   for w in map(_words, told))
        here = [" ".join(w for w, _c in b.get("words") or []) for b in own]
        if same and any(missing_from([{"words": [(w, 99.0) for w in words]}], here)[0]):
            out.append(i)
        elif not same:
            break  # the picture's own lines have begun
    return out


def judged(scans: list[dict[str, Any] | None], i: int, before: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """The blocks of picture ``i`` that say something about its reply."""
    s = scans[i]
    if not s or is_prose(s):
        return []
    own_from = own_part(scans, i, before)
    return [b for b in s["blocks"] if b["box"][1] >= own_from and b["box"][1] > 3 and not _not_story(b)
            # Where nothing could be joined, a word cut by the edge is no evidence.
            and (s["joined"] or b["box"][3] < s["cut"] - 3)]


def check_reply(scans: list[dict[str, Any] | None], lines: list[list[str]],
                before: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """What each picture's reply lacks. ``scans``/``lines``: the pictures of one
    request in order; ``before``: the scan of the picture just before them.

    ``lost``: words read in the picture that are in none of its lines (for a
    split bubble: nor in the next picture's); ``moved``: they stand in a
    neighbour's lines instead."""
    out = []
    for i in range(len(scans)):
        mine = judged(scans, i, before)
        lost, moved = [], []
        nxt = lines[i + 1] if i + 1 < len(lines) else []
        gone = missing_from(mine, lines[i])
        if any(gone):
            split = [b for b in mine if b["split"]]
            near = (lines[i - 1] if i else []) + nxt
            for b, g in zip(mine, gone):
                if not g:
                    continue
                if b in split:
                    # Its second half may have been told with the next picture.
                    others = [x for x in mine if x is not b] + (judged(scans, i + 1) if i + 1 < len(scans) else [])
                    g = missing_from([*others, b], lines[i] + nxt)[-1]
                    if g:
                        lost.append({"words": g, "box": b["box"], "split": True})
                    continue
                left = [{**b, "words": [(w, 99.0) for w in g]}]
                away = [w for w in g if w not in missing_from(left, near)[0]]
                if len(away) >= 2 and len(away) >= 0.6 * len(g):
                    moved.append({"words": g, "box": b["box"], "split": b["split"]})
                else:
                    lost.append({"words": g, "box": b["box"], "split": b["split"]})
        out.append({"lost": lost, "moved": moved})
    return out
