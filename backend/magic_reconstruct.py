"""Magic Copy-Paste — deterministic chapter reconstruction (no network, no AI).

Input: what the browser really gave (clipboard HTML / plain text / image files)
or what the extension captured (ordered blocks + image bytes). Output: ordered
blocks — headings, text (with a role) and images — plus flags explaining
everything doubtful. Nothing is invented; nothing is silently dropped:

- original order is the starting point (document order of the copied HTML /
  page DOM);
- image runs are re-ordered only when EVERY image in the run carries a
  distinct page number (file name / URL) — then the move is flagged;
- duplicates are flagged, never deleted (exact = same bytes; similar = same
  64-bit difference hash);
- an image the browser gave only as a link stays a visible "not captured"
  placeholder in its place;
- the role of a text block (dialogue, thought, caption, sfx, narration,
  heading) comes from its own punctuation/format, with a confidence; speakers
  are recorded only when the text itself names them ("KAEL: …").
HTML is only ever PARSED (never rendered or executed): scripts, styles, forms,
navigation and similar page furniture are skipped.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import io
import re
from html.parser import HTMLParser
from typing import Any
from urllib.parse import unquote, urlsplit

STRUCTURAL_RUN_MIN = 8
RECONSTRUCT_VERSION = 7  # 7 (22 Dec, owner-approved): page-based direction shared with the Manga Reader + shared RTL fallback; 5-6: text around a pictures-only chapter, numbered episode titles; 3-4 (20 Dec): website text in Korean/Japanese/Chinese, tags, separators; list numbers
MAX_DATA_URI_BYTES = 50 * 1024 * 1024

_SKIP = {"script", "style", "noscript", "template", "head", "title", "svg", "button", "nav", "form",
         "select", "textarea", "iframe", "object", "embed", "input", "footer", "canvas", "video", "audio"}
_BLOCK = {"p", "div", "li", "blockquote", "section", "article", "figure", "figcaption", "pre", "tr",
          "dd", "dt", "hr", "main", "header", "aside", "ul", "ol", "table", "center"}
_HEAD = re.compile(r"^h([1-6])$")
_IMG_ATTRS = ("src", "data-src", "data-lazy-src", "data-original", "data-url", "data-srcset", "srcset")
_ZW = dict.fromkeys(map(ord, "​‌‍﻿"), None)


def _clean(s: str) -> str:
    return re.sub(r"[ \t\r\f\v 　]+", " ", (s or "").translate(_ZW)).strip()


# Words in a page's own class / id / data-type attributes that say what a line
# is (websites mark their reader markup: "dialogue", "sfx", "system-window"...).
_HINT_WORDS = {
    "dialogue": ("dialog", "dialogue", "speech", "bubble", "balloon", "says", "line-speech"),
    "thought": ("thought", "thinking", "monologue", "inner", "think"),
    "sfx": ("sfx", "onomatopoeia", "sound-effect", "soundeffect", "sound"),
    "caption": ("caption", "figcaption", "system", "status-window", "notice", "box", "panel-text", "tl-note",
                "translator", "note"),
    "narration": ("narration", "narrator", "narrative"),
}
_SEQ_ATTRS = ("data-index", "data-page", "data-num", "data-order", "data-sequence", "data-page-number", "data-p")
_SEQ_ID = re.compile(r"(?:^|[-_])(?:page|img|image|pic|p)[-_]?(\d{1,5})$", re.I)
_SEQ_ALT = re.compile(r"\b(?:page|p\.|pg\.?|image)\s*(\d{1,5})\b", re.I)


def _hint_words(attrs: dict[str, str]) -> set[str]:
    words = re.split(r"[\s_]+", " ".join(attrs.get(k, "") for k in ("class", "id", "data-type", "data-role")).lower())
    out = set()
    for role, keys in _HINT_WORDS.items():
        for w in words:
            if w and any(w == k or w.startswith(k + "-") or w.endswith("-" + k) for k in keys):
                out.add(role)
    return out


def image_sequence(attrs: dict[str, str]) -> int | None:
    """A page number the page itself gives an image (data-index, id="page-5",
    alt="Page 5"). None when the page gives none."""
    for k in _SEQ_ATTRS:
        v = (attrs.get(k) or "").strip()
        if v.isdigit() and len(v) <= 5:
            return int(v)
    m = _SEQ_ID.search((attrs.get("id") or "").strip())
    if m:
        return int(m.group(1))
    m = _SEQ_ALT.search(attrs.get("alt") or "")
    return int(m.group(1)) if m else None


class ChapterHtml(HTMLParser):
    """Copied HTML -> ordered raw blocks [{kind, text|src, hints, ...}].
    Each text block keeps the structural evidence around it (``hints``)."""

    _ITALIC = {"em", "i", "cite"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict[str, Any]] = []
        self._buf: list[tuple[str, frozenset[str]]] = []  # (text, hints active while it was read)
        self._skip = 0
        self._heading: int | None = None
        self._stack: list[tuple[str, set[str]]] = []  # open elements and their hint words

    def _hints(self) -> list[str]:
        h: set[str] = set()
        for tag, words in self._stack:
            h |= words
            if tag == "figcaption":
                h.add("caption")
            if tag == "blockquote":
                h.add("quoted_block")
        return sorted(h)

    def _flush(self) -> None:
        parts = self._buf
        self._buf = []
        lines: list[list[tuple[str, frozenset[str]]]] = [[]]
        for text, it in parts:
            pieces = text.split("\n")
            for k, piece in enumerate(pieces):
                if k:
                    lines.append([])
                lines[-1].append((piece, it))
        for line in lines:
            t = _clean("".join(x for x, _ in line))
            if not t:
                continue
            if self._heading is not None:
                self.blocks.append({"kind": "heading", "text": t, "level": self._heading})
                continue
            # A hint describes the line only when it covers (almost) all of it.
            total = sum(len(x.strip()) for x, _ in line) or 1
            cover: dict[str, int] = {}
            for x, hs_ in line:
                for h in hs_:
                    cover[h] = cover.get(h, 0) + len(x.strip())
            hs = sorted(h for h, n in cover.items() if n >= 0.9 * total)
            self.blocks.append({"kind": "text", "text": t, **({"hints": hs} if hs else {})})

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _SKIP:
            self._skip += 1
            return
        if self._skip:
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "br":
            self._buf.append(("\n", frozenset()))
            return
        if tag in ("img", "image"):  # <picture><source> is skipped: its <img> fallback is used
            src = ""
            if tag == "image":
                src = a.get("href", "") or a.get("xlink:href", "")
            for k in _IMG_ATTRS:
                v = a.get(k, "").strip()
                if v and not src:
                    src = v.split(",")[0].strip().split(" ")[0] if "srcset" in k else v
            if not src:
                return
            self._flush()
            self.blocks.append({"kind": "image", "src": src, "alt": _clean(a.get("alt", ""))[:300],
                                "w": _int(a.get("width")), "h": _int(a.get("height")), "seq": image_sequence(a)})
            return
        if tag in _BLOCK or _HEAD.match(tag):
            self._flush()
        m = _HEAD.match(tag)
        if m:
            self._heading = int(m.group(1))
        if tag not in ("hr", "wbr", "meta", "link", "col", "area", "base", "param", "track", "source", "embed"):
            self._stack.append((tag, _hint_words(a)))

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._skip:
            return
        if tag in _BLOCK or _HEAD.match(tag):
            self._flush()
        if _HEAD.match(tag):
            self._heading = None
        for k in range(len(self._stack) - 1, -1, -1):  # tolerate unclosed inner tags
            if self._stack[k][0] == tag:
                del self._stack[k:]
                break

    def handle_data(self, data: str) -> None:
        if not self._skip:
            hs = set(self._hints())
            if any(t in self._ITALIC for t, _ in self._stack):
                hs.add("italic")
            self._buf.append((data, frozenset(hs)))

    def close(self) -> None:
        super().close()
        self._flush()


def _int(v: Any) -> int | None:
    try:
        n = int(str(v).strip().rstrip("px"))
        return n if 0 < n < 100000 else None
    except (TypeError, ValueError):
        return None


def parse_html(html: str) -> list[dict[str, Any]]:
    p = ChapterHtml()
    try:
        p.feed(html or "")
        p.close()
    except Exception:  # noqa: BLE001 - malformed HTML: keep what was parsed
        pass
    return p.blocks


def parse_text(text: str) -> list[dict[str, Any]]:
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n").translate(_ZW)
    parts = re.split(r"\n\s*\n", t) if re.search(r"\n\s*\n", t) else t.split("\n")
    out = []
    for p in parts:
        p = _clean(p.replace("\n", " "))
        if p:
            out.append({"kind": "text", "text": p})
    return out


# ------------------------------------------------------------------ images
_SIGS = ((b"\x89PNG\r\n\x1a\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"), (b"BM", "bmp"))


def image_type(data: bytes) -> str | None:
    for sig, ext in _SIGS:
        if data.startswith(sig):
            return ext
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def decode_data_uri(src: str) -> bytes | None:
    m = re.match(r"^data:image/[a-z0-9.+-]+;base64,(.*)$", src.strip(), re.I | re.S)
    if not m:
        return None
    payload = re.sub(r"\s+", "", m.group(1))
    if len(payload) * 3 // 4 > MAX_DATA_URI_BYTES:
        return None
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    return data if image_type(data) else None


def inspect_image(data: bytes) -> dict[str, Any]:
    """Size, completeness and a 64-bit difference hash. Bytes are never changed."""
    from PIL import Image, ImageFile

    info: dict[str, Any] = {"ext": image_type(data), "bytes": len(data), "w": None, "h": None,
                            "complete": False, "dhash": None, "thumb": None}
    ImageFile.LOAD_TRUNCATED_IMAGES = False
    try:
        with Image.open(io.BytesIO(data)) as im:
            info["w"], info["h"] = im.size
            im.load()
            info["complete"] = True
            # 256-bit difference hash (16x16): fine enough that different pages
            # with a white background and little ink do not look alike.
            g = im.convert("L").resize((17, 16))
            px = g.tobytes()
            bits = 0
            for r in range(16):
                for c in range(16):
                    bits = (bits << 1) | (1 if px[r * 17 + c] > px[r * 17 + c + 1] else 0)
            info["dhash"] = f"{bits:064x}"
            # Small greyscale thumbnail: confirms a hash match pixel by pixel.
            info["thumb"] = base64.b64encode(im.convert("L").resize((48, 48), Image.Resampling.BOX).tobytes()).decode()
    except Exception:  # noqa: BLE001 - truncated / broken: reported, still kept
        pass
    return info


def maybe_same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Cheap first filter for "same picture saved differently": a loose hash
    distance (unstable hash bits can flip on re-saved copies) and the small
    thumbnail. Candidates are then confirmed on the images themselves."""
    if not (a.get("dhash") and b.get("dhash") and a.get("thumb") and b.get("thumb")):
        return False
    if len(a["dhash"]) != len(b["dhash"]) or _hamming(a["dhash"], b["dhash"]) > 24:
        return False
    ta, tb = base64.b64decode(a["thumb"]), base64.b64decode(b["thumb"])
    # Resized copies of thin line art differ by up to ~24 on the thumbnail.
    return len(ta) == len(tb) and max((abs(x - y) for x, y in zip(ta, tb)), default=0) <= 48


def same_picture(data_a: bytes, data_b: bytes) -> bool:
    """Confirmation on the pictures themselves (320 px wide, lightly blurred
    greyscale): count pixels differing by more than 40/255. Measured on
    rendered pages and comic fixtures: copies (JPEG q40-95, resized x0.5 /
    x1.3) count 0; different pages - even ones differing only in one small
    label - count at least 62. Same picture = at most 12."""
    import numpy as np
    from PIL import Image, ImageFilter

    def norm(data: bytes):
        with Image.open(io.BytesIO(data)) as im:
            g = im.convert("L")
            h = max(1, round(g.height * 320 / g.width))
            return np.asarray(g.resize((320, h), Image.LANCZOS).filter(ImageFilter.GaussianBlur(1.2)), dtype=np.int16)

    try:
        a, b = norm(data_a), norm(data_b)
    except Exception:  # noqa: BLE001 - unreadable: not called the same
        return False
    if abs(a.shape[0] - b.shape[0]) > 2:
        return False
    h = min(a.shape[0], b.shape[0])
    return int((np.abs(a[:h] - b[:h]) > 40).sum()) <= 12


def _hamming(a: str, b: str) -> int:
    return bin(int(a, 16) ^ int(b, 16)).count("1")


def looks_same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Same picture saved differently (re-encoded, resized)? Both signals must
    agree: a close 256-bit difference hash AND no 48x48 greyscale thumbnail
    pixel differing by more than 16/255. Measured on rendered pages: copies
    (JPEG q40-95, half/1.3x size) differ by at most 14; different pages whose
    only change is one digit of a label differ by at least 20."""
    if not (a.get("dhash") and b.get("dhash") and a.get("thumb") and b.get("thumb")):
        return False
    if len(a["dhash"]) != len(b["dhash"]) or _hamming(a["dhash"], b["dhash"]) > 10:
        return False
    ta, tb = base64.b64decode(a["thumb"]), base64.b64decode(b["thumb"])
    return len(ta) == len(tb) and max((abs(x - y) for x, y in zip(ta, tb)), default=0) <= 16


# ------------------------------------------------------------------- roles
_QUOTE_OPEN = "\"“„「『«‘'＂"
_SPEAKER = re.compile(r"^([A-Z][A-Z0-9 .'-]{0,24}|[A-Z][a-z]+(?: [A-Z][a-z]+)?):\s+(\S.*)$")
_CH_NUM = re.compile(r"(?:chapter|chap\.?|ch\.?|episode|ep\.?|第)\s*(\d+(?:\.\d+)?)|(\d+)\s*(?:話|话|화|章|회)", re.I)


_MARKUP_REASON = {
    "dialogue": "the page marks this line as speech", "thought": "the page marks this line as a thought",
    "sfx": "the page marks this line as a sound effect", "caption": "the page marks this line as a caption / box",
    "narration": "the page marks this line as narration",
}


def classify_text(text: str, hints: list[str] | str | None = None) -> dict[str, Any]:
    """Role of one text block from every signal it carries: the page's own
    markup (class/id words, figcaption, whole-line italics) and the text's form
    (quote marks, a speaker label, brackets, sound-word shape). Signals are
    weighed together; disagreement lowers the confidence and is explained.
    Language is never a signal here."""
    t = text.strip()
    if isinstance(hints, str):
        hints = [hints]
    hints = list(hints or [])
    ev: list[tuple[str, float, str]] = []
    for h in hints:
        if h in _MARKUP_REASON:
            ev.append((h, 0.8, _MARKUP_REASON[h]))
    if "italic" in hints and len(t) < 400:
        ev.append(("thought", 0.45, "the whole line is in italics (often a thought)"))
    speaker = None
    m = _SPEAKER.match(t)
    if m and len(t) < 400:
        speaker = m.group(1).strip()
        ev.append(("dialogue", 0.8, "the line names its speaker"))
    elif t[:1] in "\u300c\u300e\uff62":
        ev.append(("dialogue", 0.8, "Japanese/Chinese quotation brackets"))
    elif t[:1] in _QUOTE_OPEN:
        ev.append(("dialogue", 0.7, "quoted speech"))
    elif re.match(r"^[\u2014\u2015-]{1,2}\s*\S", t) and len(t) < 400:
        ev.append(("dialogue", 0.45, "starts with a dash (dialogue style in some languages)"))
    if (t.startswith("(") and t.endswith(")")) or (t.startswith("\uff08") and t.endswith("\uff09")) or \
            (len(t) > 2 and t[0] == t[-1] == "*" and "*" not in t[1:-1]):
        ev.append(("thought", 0.55, "whole line in parentheses / asterisks"))
    if (t.startswith("[") and t.endswith("]")) or (t.startswith("\u3010") and t.endswith("\u3011")) or \
            (t.startswith("<") and t.endswith(">") and len(t) < 200):
        ev.append(("caption", 0.5, "bracketed note / system message"))
    letters = [c for c in t if c.isalpha()]
    if 0 < len(t) <= 16 and letters and all(not c.islower() for c in letters) and \
            (t.endswith("!") or re.search(r"(\w)\1\1", t)) and len(t.split()) <= 3:
        ev.append(("sfx", 0.5, "short capitalised sound word"))
    if not ev:
        return {"role": "narration", "role_confidence": 0.5, "role_reason": "ordinary paragraph (no other evidence)",
                "role_evidence": []}
    score: dict[str, float] = {}
    for role, w, _ in ev:
        score[role] = score.get(role, 0.0) + w
    role = max(score, key=lambda r: score[r])
    total = sum(score.values())
    conf = round(min(0.95, (score[role] / total) * min(1.0, score[role] + 0.1)), 2)
    reasons = [r for ro, _, r in ev if ro == role]
    others = [f"{r} ({ro})" for ro, _, r in ev if ro != role]
    out = {"role": role, "role_confidence": conf,
           "role_reason": "; ".join(reasons) + (f" — but also: {'; '.join(others)}" if others else ""),
           "role_evidence": [{"role": ro, "weight": w, "why": r} for ro, w, r in ev]}
    if speaker and role == "dialogue":
        out["speaker_in_text"] = speaker
    return out


# --------------------------------------------------------- page numbering
def _page_number(name: str | None) -> int | None:
    if not name:
        return None
    path = urlsplit(name).path if "://" in name else name
    stem = unquote(path.rsplit("/", 1)[-1]).rsplit(".", 1)[0]
    nums = re.findall(r"\d+", stem)
    if not nums:
        return None
    n = int(nums[-1])
    return n if n < 100000 else None


_PLAIN_NUM = re.compile(r"^(?:[a-z]{0,8}[-_ ]?)?(\d{1,4})$", re.I)


def _plain_number(name: str | None) -> int | None:
    """A file name that is only a page number ("7.jpeg", "p07.png",
    "page-7.webp"); random-looking names (ids, hashes) give None."""
    if not name:
        return None
    path = urlsplit(name).path if "://" in name else name
    stem = unquote(path.rsplit("/", 1)[-1]).rsplit(".", 1)[0]
    m = _PLAIN_NUM.match(stem)
    return int(m.group(1)) if m else None


def text_key(t: str) -> str:
    return "t:" + hashlib.sha1(re.sub(r"\s+", " ", t.strip().lower()).encode("utf-8")).hexdigest()


def block_key(b: dict[str, Any]) -> str | None:
    if b["kind"] in ("text", "heading"):
        return text_key(b["text"])
    if b["kind"] == "image" and b.get("image"):
        return "i:" + b["image"]["sha"]
    if b["kind"] == "image_ref" and b.get("url"):
        return "u:" + b["url"]
    return None


# ------------------------------------------------------------ reconstruct
def chain_from_joins(joins: list[list[bool]]) -> list[int] | None:
    """Order of strip pieces from "bottom of i continues into top of j" joins.
    Returns an order only when the joins are unambiguous (each piece has at
    most one continuation and one predecessor, no loops) and connect EVERY
    piece into one strip; otherwise None (the source order is kept)."""
    n = len(joins)
    nxt: dict[int, int] = {}
    prv: dict[int, int] = {}
    for i in range(n):
        outs = [j for j in range(n) if j != i and joins[i][j]]
        if len(outs) > 1:
            return None
        if outs:
            if outs[0] in prv:
                return None
            nxt[i], prv[outs[0]] = outs[0], i
    starts = [i for i in range(n) if i not in prv]
    if len(starts) != 1:
        return None
    order, cur, seen = [], starts[0], set()
    while cur is not None and cur not in seen:
        order.append(cur)
        seen.add(cur)
        cur = nxt.get(cur)
    return order if len(order) == n else None


def _runs(order: list[str], by_id: dict[str, dict[str, Any]]) -> list[list[str]]:
    runs: list[list[str]] = []
    cur: list[str] = []
    for i in order:
        if by_id[i]["kind"] in ("image", "image_ref"):
            cur.append(i)
        else:
            if cur:
                runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return runs


def _numbers(run: list[str], by_id: dict[str, dict[str, Any]]) -> tuple[list[int | None], list[int | None]]:
    seqs = [by_id[i].get("seq") for i in run]
    names = [_page_number((by_id[i].get("image") or {}).get("name") or by_id[i].get("name") or by_id[i].get("url"))
             for i in run]
    return seqs, names


def _complete(nums: list[int | None]) -> bool:
    return len(nums) >= 2 and all(n is not None for n in nums) and len(set(nums)) == len(nums)


_URL_HINTS = (
    (re.compile(r"(webtoon|manhwa)", re.I), "ttb", 0.25, "the site address mentions webtoon/manhwa"),
    (re.compile(r"\bmanga\b|/manga[/-]", re.I), "rtl", 0.15, "the site address mentions manga (many sites use it for "
                                                            "every comic, so this counts little)"),
)


def decide_direction(cls: dict[str, Any] | None, text_language: str | None, source_url: str | None,
                     picture_layouts: dict[str, dict[str, Any]] | None) -> tuple[str, float, list[dict[str, Any]]]:
    """Page direction from several independent kinds of evidence. The image
    classifier decides when it found real layout evidence (vertical lettering,
    panel order, ComicInfo...). Otherwise weak hints are added up and can
    decide only when at least two DIFFERENT kinds agree: the language of the
    text alone never decides. Returns (direction, confidence, evidence)."""
    ev: list[dict[str, Any]] = []
    for e in (cls or {}).get("evidence") or []:
        if e.get("supports") in ("rtl", "ltr", "ttb"):
            ev.append({"source": "pictures", "says": e["supports"], "weight": e.get("weight", 1.0), "why": e["detail"]})
    if cls and cls.get("direction") in ("rtl", "ltr", "ttb"):
        # A vertical-scroll webtoon ("ttb") turns pages left to right, as in
        # the Manga Reader's import (reading_direction, 22 Dec).
        d = "ltr" if cls["direction"] == "ttb" else cls["direction"]
        return d, round(min(0.95, float(cls.get("confidence") or 0.7)), 2), ev or [
            {"source": "pictures", "says": cls["direction"], "weight": 1.0, "why": cls.get("reason") or "layout"}]
    weak: list[dict[str, Any]] = []
    lang = (text_language or "")[:2]
    if lang == "ja":
        weak.append({"source": "text language", "says": "rtl", "weight": 0.3,
                     "why": "the chapter's text is Japanese (manga usually read right to left) — not decisive alone"})
    elif lang == "ko":
        weak.append({"source": "text language", "says": "ltr", "weight": 0.2,
                     "why": "the chapter's text is Korean (manhwa usually read left to right) — not decisive alone"})
    for rx, says, w, why in _URL_HINTS:
        if source_url and rx.search(source_url):
            weak.append({"source": "site address", "says": says, "weight": w, "why": why})
    pics = list((picture_layouts or {}).values())
    vert = sum(1 for p in pics if (p.get("vertical_text_blocks") or 0) > max(1, len(p.get("blocks") or [])) / 2)
    if pics and vert >= max(1, len(pics) // 2):
        weak.append({"source": "text inside the pictures", "says": "rtl", "weight": 0.5,
                     "why": f"{vert} of {len(pics)} analysed pictures have vertical lettering (read right to left)"})
    ev += weak
    for d in ("rtl", "ltr"):
        agree = [w for w in weak if w["says"] == d or (d == "ltr" and w["says"] == "ttb")]
        against = [w for w in weak if w not in agree and w["says"] in ("rtl", "ltr", "ttb")]
        score = sum(w["weight"] for w in agree) - sum(w["weight"] for w in against)
        if score >= 0.6 and len({w["source"] for w in agree}) >= 2:
            return d, round(min(0.8, score), 2), ev
    # Genuinely unclear: the fallback shared with the Manga Reader's import
    # (22 Dec; before, Magic fell back to left to right and the Reader to
    # right to left). Kept at confidence 0.4, so the "uncertain direction"
    # note still asks the reader to switch it if the pages read the other way.
    # A default direction chosen in Settings decides first (23 Dec).
    from .reading_direction import fallback_direction

    return fallback_direction(), 0.4, ev


def associate(order: list[str], by_id: dict[str, dict[str, Any]], illustrated: bool) -> dict[str, str]:
    """Text that belongs to a picture: short text right after it (captions,
    a panel's lines pasted under it). Long prose (an illustrated novel) is not
    attached, except a caption. Returns {text block id: image block id}."""
    out: dict[str, str] = {}
    k = 0
    while k < len(order):
        b = by_id[order[k]]
        if b["kind"] not in ("image", "image_ref"):
            k += 1
            continue
        group = []
        j = k + 1
        while j < len(order) and by_id[order[j]]["kind"] == "text":
            group.append(order[j])
            j += 1
        chars = sum(len(by_id[g]["text"]) for g in group)
        if group and not illustrated and len(group) <= 4 and chars <= 400:
            for g in group:
                out[g] = order[k]
        elif group and by_id[group[0]].get("role") == "caption":
            out[group[0]] = order[k]
        k = j if j > k + 1 else k + 1
    return out


# ---------------------------------------------------------------- page furniture
# Website text that reached the capture as ordinary text (the extension drops
# what it can see is a menu/ad/comment from the page structure; plain <div>s
# get through). Measured on a real capture (2026-12-14): 27 such blocks after
# the last picture ("Next", "Episode 3", "People who read this also like",
# nine recommended titles each with "Action · 253.4K", "Sign Up", the page's
# own title bar) were narrated and sent for translation.
_NAV = {"next", "previous", "prev", "back", "home", "menu", "sign up", "sign in", "log in", "login", "log out",
        "logout", "register", "subscribe", "share", "comments", "comment", "report", "settings", "top", "back to top",
        "read more", "more", "like", "follow", "bookmark", "download", "list", "episode list", "chapter list",
        "all episodes", "all chapters", "first", "last", "next episode", "previous episode", "next chapter",
        "previous chapter", "prev chapter", "close", "search", "privacy policy", "terms of service", "help",
        "contact us", "about us", "faq", "advertisement", "sponsored", "ad", "skip ad", "load more", "show more"}
# The same website controls on Korean, Japanese and Chinese sites (real case
# 20 Dec, Naver Webtoon: "이전", "관심", "이전화", "목록", "다음화" were read as
# the first five lines of the chapter).
_NAV |= {
    # Korean
    "이전", "다음", "이전화", "다음화", "이전 화", "다음 화", "목록", "관심", "관심웹툰", "좋아요", "댓글", "공유", "공유하기",
    "구독", "구독하기", "첫화", "첫화보기", "첫 화", "맨위로", "맨 위로", "홈", "메뉴", "로그인", "로그아웃", "회원가입", "검색",
    "더보기", "전체보기", "신고", "설정", "닫기", "베스트도전", "도전만화", "팬카페", "작가의 말", "베스트 댓글",
    "전체 댓글", "별점", "평점", "개 반응", "반응", "광고", "웹툰", "요일별", "완결",
    # Japanese
    "前へ", "次へ", "前の話", "次の話", "前話", "次話", "一覧", "目次", "話一覧", "作品一覧", "お気に入り", "いいね",
    "コメント", "シェア", "共有", "ログイン", "ログアウト", "新規登録", "会員登録", "検索", "メニュー", "ホーム",
    "トップ", "トップへ", "もっと見る", "閉じる", "広告", "フォロー", "ブックマーク", "最初から読む",
    # Chinese (simplified and traditional)
    "上一章", "下一章", "上一话", "下一话", "上一話", "下一話", "上一页", "下一页", "上一頁", "下一頁", "目录", "目錄",
    "返回", "首页", "首頁", "收藏", "点赞", "點讚", "评论", "評論", "分享", "登录", "登入", "注册", "註冊", "搜索",
    "搜尋", "菜单", "選單", "更多", "关闭", "關閉", "广告", "廣告", "关注", "關注", "书架", "書架", "加入书架",
    "加入書架", "章节列表", "章節列表",
}
_EPISODE = re.compile(r"^(?:read\s+)?(?:episode|ep\.?|chapter|ch\.?|vol(?:ume)?\.?|season|part)\s*\d+(?:\.\d+)?$", re.I)
_COUNTER = re.compile(r"^(?:[^\W\d][\w&'’/ -]{0,30}\s*[·•|]\s*)?[\d.,]+\s*[kmb]?(?:\s*(?:views?|likes?|reads?|"
                      r"subscribers?|comments?))?$", re.I)
_RECOMMEND = re.compile(r"^(?:people who read this also (?:like|read)|you (?:may|might) also like|recommended(?: for you)?|"
                        r"related(?: series| titles| stories)?|more like this|similar (?:series|titles)|popular now|"
                        r"trending(?: now)?|what to read next|readers also enjoyed)$", re.I)
# Story lines that often stand alone after the last picture: always kept.
_STORY_END = re.compile(r"^(?:the\s+end|end|fin|to\s+be\s+continued|continued\s+in.*|end\s+of\s+(?:chapter|episode|"
                        r"volume|season).*|epilogue|prologue|afterword|author'?s?\s+note.*)$", re.I)
_SENTENCE = re.compile(r'[.!?。！？…"“”「」『』]')
# Episode lists and labels in other scripts: "153. Ep. 27 …" (Naver), "12화",
# "제12화", "第12話", "第12话 …", "第3章".
_EPISODE_INTL = re.compile(r"^(?:\d+\.\s*ep\.?\s*\d+\b.*|제?\s*\d+\s*화(?:\s.*)?|第\s*[\d一二三四五六七八九十百千]+\s*"
                           r"[话話章回集卷](?:\s.*)?)$", re.I)
# Section headings of recommendation/related lists, credits and pagers.
_RECOMMEND_INTL = re.compile(r"(?:많이 본|다른 작품|관련 작품|관련 상품|추천 웹툰|인기 웹툰|최신 업데이트|함께 본|"
                             r"おすすめ|オススメ|人気作品|関連作品|この作品を読んだ人|他の作品|"
                             r"推荐|推薦|猜你喜欢|猜你喜歡|热门|熱門|相关作品|相關作品|大家都在看)")
_CREDIT = {"글", "그림", "원작", "작가", "각색", "作者", "作画", "原作", "漫画", "脚本", "编剧", "編劇", "绘", "繪", "story", "art",
           "author", "artist", "writer", "original"}
_PAGER = re.compile(r"^\d+\s*/\s*\d+$")
_TAGS = re.compile(r"^#\S+(?:\s+#\S+)*$")
_ONLY_MARKS = re.compile(r"^[\W_]+$")
# Dots that are not sentence ends: "156.", "Ep.", "Vol.", "Ch.".
_LABEL_DOTS = re.compile(r"(?:\b\d+|\b(?:ep|ch|vol|no))\.", re.I)


def _furniture_reason(text: str, page_title: str) -> str | None:
    t = re.sub(r"\s+", " ", text or "").strip()
    low = t.lower().strip(" :›»>‹«<-–—")
    if not t or len(t.split()) > 12:
        return None
    if _ONLY_MARKS.match(t) and len(t) <= 3:
        return "separator"
    if low in _NAV:
        return "navigation"
    if _EPISODE.match(low) or _EPISODE_INTL.match(t):
        return "episode/chapter label"
    if _TAGS.match(t):
        return "tag"
    if low in _CREDIT:
        return "credit label"
    if _PAGER.match(t):
        return "counter"
    if _RECOMMEND_INTL.search(t) and not _SENTENCE.search(t):
        return "recommendations heading"
    if _COUNTER.match(t) and re.search(r"\d", t):
        return "counter"
    if _RECOMMEND.match(low):
        return "recommendations heading"
    pt = re.sub(r"\s+", " ", page_title or "").strip().lower()
    plain = _LABEL_DOTS.sub("", t)
    if pt and len(t) >= 4 and (low == pt or (low in pt and not _SENTENCE.search(plain)
                                             and (len(low) >= 0.3 * len(pt) or len(t.split()) >= 2))):
        return "page title"
    return None


def page_furniture(order: list[str], by_id: dict[str, dict[str, Any]], page_title: str | None,
                   kept: set[str] | None = None) -> dict[str, str]:
    """{block id: reason} for website text in the runs BEFORE the first and
    AFTER the last picture of a picture chapter. Conservative: text between
    pictures is never touched; a block with sentence punctuation or more than
    twelve words is never furniture; short title-like lines count only inside
    a run where clear signs (navigation, counters, labels, a recommendations
    heading) are the majority. ``kept``: blocks the user restored."""
    pics = [k for k, i in enumerate(order) if by_id[i]["kind"] in ("image", "image_ref")]
    if len(pics) < 2:
        return {}
    kept = kept or set()
    out: dict[str, str] = {}
    # Structure first (20 Dec, real captures of Naver Webtoon in Korean and
    # in the browser's English translation): when the chapter's story is
    # entirely inside its pictures - at least three pictures and no text
    # between them - the text around the picture run is the website around
    # the chapter (menus, credits, author notes, comments, recommendations,
    # related products), whatever its language or wording. Story endings
    # ("To be continued") are kept; everything left out stays visible with
    # Unskip/keep.
    between = [i for i in order[pics[0]:pics[-1] + 1] if by_id[i]["kind"] in ("text", "heading")]
    pictures_only = len(pics) >= 3 and not between
    careful_runs = []
    for run in (order[:pics[0]], order[pics[-1] + 1:]):
        texts = [i for i in run if by_id[i]["kind"] in ("text", "heading")]
        # A long run (8+ texts) around a pictures-only chapter is the website
        # footer/header; a few lines there (an epilogue, "And so the night
        # ended.") get the careful rules below and are kept.
        if pictures_only and len(texts) >= STRUCTURAL_RUN_MIN:
            for i in texts:
                t = (by_id[i].get("text") or "").strip()
                if i in kept or _STORY_END.match(t.strip(" .…!~-")):
                    continue
                out[i] = _furniture_reason(t, page_title or "") or "outside the chapter's pictures (its story is in the pictures)"
        else:
            careful_runs.append(run)
    for run in careful_runs:
        texts = [i for i in run if by_id[i]["kind"] in ("text", "heading")]
        if not texts:
            continue
        strong = {i: r for i in texts if (r := _furniture_reason(by_id[i].get("text", ""), page_title or ""))}
        if len(strong) * 2 > len(texts):
            for k, i in enumerate(texts):
                t = (by_id[i].get("text") or "").strip()
                nxt = texts[k + 1] if k + 1 < len(texts) else None
                if i in strong or len(t.split()) > 12 or _STORY_END.match(t.strip(" .…!~-")):
                    continue
                if nxt is not None and strong.get(nxt) == "counter":
                    strong[i] = "listed title (followed by its counter)"
                elif len(t.split()) <= 8 and not _SENTENCE.search(t):
                    strong[i] = "title list next to website text"
        out.update({i: r for i, r in strong.items() if i not in kept})
    return out


def reconstruct(blocks: list[dict[str, Any]], *, classify_images=None, skipped: set[str] | None = None, confirm_same=None,
                moves: list[dict[str, Any]] | None = None, strip_joins=None, text_language: str | None = None,
                source_url: str | None = None, picture_layouts: dict[str, dict[str, Any]] | None = None,
                page_title: str | None = None, kept: set[str] | None = None) -> dict[str, Any]:
    """Order + flags for stored blocks (already de-overlapped across pastes).

    - ``classify_images(list[block]) -> dict | None``: content kind / direction
      / reading mode of the image sequence (content_classifier).
    - ``strip_joins(list[block]) -> list[list[bool]] | None``: does the bottom
      of image i continue into the top of image j (strip pieces)?
    - ``picture_layouts``: in-picture reading order already analysed (OCR
      layout, optionally AI-checked), by block id.
    Source order is kept unless evidence says otherwise; every change and every
    doubt is explained in ``flags`` / ``order_evidence``.
    """
    flags: list[dict[str, Any]] = []
    order = [b["id"] for b in blocks]
    by_id = {b["id"]: b for b in blocks}
    order_evidence: list[dict[str, Any]] = []

    # 1. image runs: order from the page's own numbering, file numbers or strip
    #    continuity -- only when that evidence is complete and consistent.
    # Numbering is trusted only if it is a real sequence across the WHOLE
    # chapter: a number used twice ("Page 1" on two pictures) is not a page
    # sequence, so that kind of numbering is not used anywhere.
    all_pics = [i for i in order if by_id[i]["kind"] in ("image", "image_ref")]
    all_seqs, all_names = _numbers(all_pics, by_id)

    def _repeats(vals: list[int | None]) -> bool:
        v = [x for x in vals if x is not None]
        return len(v) != len(set(v))

    seq_ok, names_ok = not _repeats(all_seqs), not _repeats(all_names)
    for kind_ok, label in ((seq_ok, "the page's own image numbering"), (names_ok, "page numbers in the file names / links")):
        if not kind_ok:
            order_evidence.append({"blocks": [], "basis": "numbering not used", "confidence": 0.0,
                                   "why": f"{label} repeats a number, so it is not a page sequence and was not used "
                                          "for ordering"})
    for run in _runs(order, by_id):
        seqs, names = _numbers(run, by_id)
        if not seq_ok:
            seqs = [None] * len(run)
        if not names_ok:
            names = [None] * len(run)
        basis, nums = None, None
        if _complete(seqs) and _complete(names) and \
                [i for _n, i in sorted(zip(seqs, run))] != [i for _n, i in sorted(zip(names, run))]:
            flags.append({"type": "order_conflict", "severity": "warn", "blocks": run,
                          "why": "the page's own numbering and the file names disagree about the order of these "
                                 "images; the captured order is kept — check it"})
            order_evidence.append({"blocks": run, "basis": "captured order", "confidence": 0.4,
                                   "why": "page numbering and file names disagree"})
            continue
        if _complete(seqs):
            basis, nums = "the page's own image numbering", seqs
        elif _complete(names):
            basis, nums = "page numbers in the file names / links", names
        if nums:
            ordered = [i for _n, i in sorted(zip(nums, run))]
            if ordered != run:
                start = order.index(run[0])
                order[start:start + len(run)] = ordered
                flags.append({"type": "reordered_by_numbers", "severity": "info", "blocks": ordered,
                              "why": f"these images arrived out of order; they were put in order using {basis}"})
                order_evidence.append({"blocks": ordered, "basis": basis, "confidence": 0.85,
                                       "why": f"reordered using {basis}"})
            else:
                order_evidence.append({"blocks": run, "basis": basis, "confidence": 0.95,
                                       "why": f"{basis} confirm the captured order"})
            lo, hi = min(nums), max(nums)
            missing = sorted(set(range(lo, hi + 1)) - set(nums))
            if missing and hi - lo + 1 <= 3 * len(nums):
                flags.append({"type": "missing_numbers", "severity": "warn", "blocks": run, "numbers": missing[:50],
                              "why": f"page number{'s' if len(missing) > 1 else ''} "
                                     f"{', '.join(map(str, missing[:12]))}{'…' if len(missing) > 12 else ''} "
                                     "missing from the sequence"})
        elif len(run) >= 2:
            # Most pictures numbered plainly ("7.jpg", "page-7.png"), a few
            # not (a banner, a credit): a gap in those numbers still means
            # pages may be missing. Evidence only - nothing is reordered.
            plain = [_plain_number((by_id[i].get("image") or {}).get("name") or by_id[i].get("name") or by_id[i].get("url"))
                     for i in run]
            got = [n for n in plain if n is not None]
            if len(got) >= 4 and len(got) * 3 >= 2 * len(run) and len(set(got)) == len(got):
                lo, hi = min(got), max(got)
                missing = sorted(set(range(lo, hi + 1)) - set(got))
                if missing and hi - lo + 1 <= 3 * len(got):
                    flags.append({"type": "missing_numbers", "severity": "warn", "blocks": run, "numbers": missing[:50],
                                  "why": f"page number{'s' if len(missing) > 1 else ''} "
                                         f"{', '.join(map(str, missing[:12]))}{'…' if len(missing) > 12 else ''} "
                                         "missing from the sequence (from the pictures' file names)"})
            imgs = [by_id[i] for i in run]
            joins = None
            if strip_joins and all(b.get("image") for b in imgs):
                try:
                    joins = strip_joins(imgs)
                except Exception:  # noqa: BLE001 - analysis failed: source order kept
                    joins = None
            src_ok = joins is not None and all(joins[k][k + 1] for k in range(len(run) - 1))
            chain = chain_from_joins(joins) if joins is not None and not src_ok else None
            if src_ok:
                order_evidence.append({"blocks": run, "basis": "strip continuity", "confidence": 0.9,
                                       "why": "each piece continues seamlessly into the next"})
            elif chain is not None and chain != list(range(len(run))):
                ordered = [run[k] for k in chain]
                start = order.index(run[0])
                order[start:start + len(run)] = ordered
                flags.append({"type": "reordered_by_continuity", "severity": "info", "blocks": ordered,
                              "why": "these pieces of one long strip were out of order: the bottom of each piece "
                                     "continues into the top of exactly one other piece, so they were joined in "
                                     "that order"})
                order_evidence.append({"blocks": ordered, "basis": "strip continuity", "confidence": 0.8,
                                       "why": "reordered so every piece continues into the next"})
            else:
                order_evidence.append({"blocks": run, "basis": "captured order", "confidence": 0.6,
                                       "why": "no numbering or continuity evidence; the order of the page is used"})
        imgs = [by_id[i]["image"] for i in run if by_id[i].get("image") and by_id[i]["image"].get("w")]
        if len(imgs) >= 3:
            ws = sorted(im["w"] for im in imgs)
            med = ws[len(ws) // 2]
            for i in run:
                im = by_id[i].get("image") or {}
                if im.get("w") and (im["w"] < 0.5 * med or im["w"] * (im.get("h") or 0) < 0.15 * med * med):
                    flags.append({"type": "small_image", "severity": "info", "blocks": [i],
                                  "why": f"much smaller than the other images here ({im['w']}×{im.get('h')} vs "
                                         f"~{med} px wide) — an icon, ad or separator?"})

    # 2. duplicates (flagged, never removed)
    seen_sha: dict[str, str] = {}
    seen_img: list[tuple[str, dict[str, Any]]] = []
    for i in order:
        im = by_id[i].get("image")
        if not im or by_id[i].get("blank"):
            continue  # empty placeholders are reported once, not as repeats
        if im["sha"] in seen_sha:
            flags.append({"type": "duplicate_exact", "severity": "warn", "blocks": [seen_sha[im["sha"]], i],
                          "why": "the same image appears twice (identical bytes). Kept: it may be intentional "
                                 "(cover, recap) — skip it if not"})
            continue
        seen_sha[im["sha"]] = i
        if im.get("dhash"):
            for other_id, other in seen_img:
                # With the pictures available: loose filter + confirmation on
                # the pictures. Without them: the stricter fingerprint rule.
                same = (maybe_same(other, im) and bool(confirm_same(other, im))) if confirm_same else looks_same(other, im)
                if same:
                    flags.append({"type": "duplicate_similar", "severity": "info", "blocks": [other_id, i],
                                  "why": "looks almost the same as an earlier image (different file). Kept"})
                    break
            seen_img.append((i, im))
    seen_text: dict[str, str] = {}
    for i in order:
        b = by_id[i]
        if b["kind"] == "text" and len(b["text"]) >= 40:
            k = text_key(b["text"])
            if k in seen_text:
                flags.append({"type": "duplicate_text", "severity": "info", "blocks": [seen_text[k], i],
                              "why": "this paragraph appears twice. Kept"})
            else:
                seen_text[k] = i

    # 3. capture problems
    for i in order:
        b = by_id[i]
        if b["kind"] == "image_ref":
            flags.append({"type": "link_only", "severity": "warn", "blocks": [i],
                          "why": b.get("note") or "the browser gave only a link to this image, not the image "
                                 "itself — use the MangaVerse extension, or copy the image and paste it here"})
        elif b.get("image") and not b["image"].get("complete"):
            flags.append({"type": "incomplete_image", "severity": "warn", "blocks": [i],
                          "why": "the image file is cut off or damaged (interrupted download?)"})
        if b.get("position_unknown"):
            flags.append({"type": "position_unknown", "severity": "warn", "blocks": [i],
                          "why": "the browser gave this image as a file without saying where it sat in the page; "
                                 "it was placed after the copied content"})

    # A paste with no pictures and almost no text: a normal copy of a picture
    # chapter carries only the page's words (menus, title), not its pictures.
    n_text_chars = sum(len(b.get("text") or "") for b in blocks if b["kind"] in ("text", "heading"))
    if not any(b["kind"] in ("image", "image_ref") for b in blocks) and n_text_chars < 400:
        flags.append({"type": "little_content", "severity": "warn", "blocks": [],
                      "why": "very little text and no pictures were captured. If this chapter is made of pictures, "
                             "a normal copy does not carry them — use the MangaVerse browser extension "
                             "(Capture Entire Chapter), or copy the pictures themselves"})

    # 4. content type and layout
    images = [by_id[i] for i in order if by_id[i]["kind"] == "image" and by_id[i].get("image")]
    refs = sum(1 for i in order if by_id[i]["kind"] == "image_ref")
    text_chars = sum(len(by_id[i]["text"]) for i in order if by_id[i]["kind"] in ("text", "heading"))
    layout: dict[str, Any] = {"view": "flow", "direction": "ltr", "kind": None, "kind_label": None,
                              "confidence": None, "reason": None, "reading_mode": None}
    n_img = len(images) + refs
    pics_at = [k for k, i in enumerate(order) if by_id[i]["kind"] in ("image", "image_ref")]
    # Text between pictures (a novel with illustrations, a chapter with
    # notes between panels): read as text with pictures in place.
    interleaved = bool(pics_at) and any(by_id[order[k]]["kind"] == "text"
                                        for k in range(pics_at[0] + 1, pics_at[-1]))
    if n_img == 0:
        layout.update(kind="text", kind_label="Text chapter (novel / web novel)", confidence=0.9,
                      reason="text only")
    elif text_chars >= max(1500, 400 * n_img):
        layout.update(kind="illustrated", kind_label="Illustrated text (novel with pictures)", confidence=0.8,
                      reason=f"{text_chars} characters of text around {n_img} image(s)")
    else:
        cls = None
        if classify_images and len(images) >= 2:
            try:
                cls = classify_images(images)
            except Exception:  # noqa: BLE001 - layout guess failed: source order kept
                cls = None
        if cls:
            vertical = cls.get("reading_mode") == "vertical"
            layout.update(kind=cls.get("kind"), kind_label=cls.get("kind_label"), confidence=cls.get("confidence"),
                          reason=cls.get("reason"), reading_mode=cls.get("reading_mode"),
                          view="strip" if vertical else "flow" if interleaved else "pages",
                          language=cls.get("language"))
            if interleaved and not vertical:
                layout["reason"] = (layout["reason"] or "") + "; text sits between the pictures, so it is shown " \
                                                              "as text with pictures"
            direction, dconf, dev = decide_direction(cls, text_language, source_url, picture_layouts)
            layout.update(direction=direction, direction_confidence=dconf, direction_evidence=dev)
            if not vertical and not interleaved and dconf < 0.6:
                flags.append({"type": "uncertain_direction", "severity": "info", "blocks": [],
                              "why": f"not enough evidence for the page direction; {'right-to-left' if direction == 'rtl' else 'left-to-right'} "
                                     "is used — switch it if the pages read the other way"})
        else:
            tall = sum(1 for im in images if im["image"].get("h") and im["image"].get("w")
                       and im["image"]["h"] >= 2.2 * im["image"]["w"])
            layout.update(kind="images", kind_label="Picture chapter", confidence=0.5,
                          view="strip" if images and tall >= max(1, len(images) // 2) else
                          "flow" if interleaved else "pages",
                          reason="layout not analysed (too few images)" if len(images) < 2 else "layout analysis "
                                 "unavailable")

    # 4b. text that belongs to a picture, and pictures whose inside order is doubtful
    associations = associate(order, by_id, illustrated=layout["kind"] in ("illustrated", "text"))
    for bid, pl in (picture_layouts or {}).items():
        if bid not in by_id:
            continue
        conf = pl.get("ai_order", {}).get("confidence") if pl.get("ai_order") else pl.get("order_confidence")
        if pl.get("blocks") and conf is not None and conf < 0.6:
            why = "; ".join(u.get("why", "") for u in (pl.get("uncertain") or [])[:2]) or "panels/bubbles are hard to order"
            flags.append({"type": "uncertain_picture_order", "severity": "info", "blocks": [bid],
                          "why": f"the reading order inside this picture is uncertain ({round(conf * 100)}%): {why}"})
            order_evidence.append({"blocks": [bid], "basis": "inside the picture", "confidence": conf, "why": why})

    # 5. user corrections (kept across re-reconstruction while blocks exist)
    for mv in moves or []:
        bid, before = mv.get("id"), mv.get("before")
        if bid in order and (before is None or before in order) and bid != before:
            order.remove(bid)
            order.insert(order.index(before) if before else len(order), bid)
    if moves:
        order_evidence.append({"blocks": [m.get("id") for m in moves], "basis": "your corrections", "confidence": 1.0,
                               "why": "moved by you"})
    skip = [i for i in (skipped or set()) if i in by_id]
    furniture = page_furniture(order, by_id, page_title, kept) if layout.get("kind") not in ("illustrated", "text") else {}
    if furniture:
        skip += [i for i in order if i in furniture and i not in skip]
        flags.append({"type": "page_furniture", "severity": "info", "blocks": [i for i in order if i in furniture],
                      "why": f"{len(furniture)} piece(s) of website text left out of the reading (navigation, "
                             "counters, recommendations, the page title); press Unskip on any that is story text"})

    # 6. completeness (evidence only)
    reasons = []
    for f in flags:
        if f["type"] in ("missing_numbers", "link_only", "incomplete_image"):
            reasons.append(f["why"])
    status = "incomplete" if any(f["type"] in ("link_only", "incomplete_image") for f in flags) else \
        "possibly_incomplete" if any(f["type"] in ("missing_numbers", "little_content") for f in flags) else \
        "complete_as_far_as_known"
    # A heading that is read; else a left-out one only if it names the chapter
    # ("Chapter 9" above the pictures) - never a footer heading such as a
    # recommendations list.
    heading = next((by_id[i]["text"] for i in order if by_id[i]["kind"] == "heading" and i not in skip), None) or \
        next((by_id[i]["text"] for i in order if by_id[i]["kind"] == "heading" and _CH_NUM.search(by_id[i]["text"] or "")),
             None)
    return {"version": RECONSTRUCT_VERSION, "order": order, "skipped": skip, "flags": flags, "layout": layout,
            "auto_skipped": furniture,
            "counts": {"images": len(images), "image_links_not_captured": refs,
                       "images_detected": len(images) + refs,
                       "images_as_data": sum(1 for b in images if not b.get("blank")),
                       "images_blank": sum(1 for b in images if b.get("blank")),
                       "images_reencoded": sum(1 for b in images if b.get("reencoded")),
                       "images_reference_only": sum(1 for i in order if by_id[i]["kind"] == "image_ref"
                                                    and not by_id[i].get("missing_reason") and by_id[i].get("url")),
                       "images_missing_by_reason": _by_reason(order, by_id),
                       "images_screen": sum(1 for b in images if b.get("capture_method") == "screen"),
                       "images_recovered": sum(1 for b in images if b.get("recovered_from")),
                       "missing_positions": _missing_positions(order, by_id),
                       "duplicates": sum(1 for f in flags if f["type"] in ("duplicate_exact", "duplicate_similar")),
                       "text_blocks": sum(1 for b in blocks if b["kind"] == "text"),
                       "headings": sum(1 for b in blocks if b["kind"] == "heading"), "text_chars": text_chars},
            "completeness": {"status": status, "reasons": reasons[:20]},
            "first_heading": heading, "order_evidence": order_evidence, "associations": associations,
            "order_confidence": round(min([e["confidence"] for e in order_evidence if e["blocks"]] or [1.0]), 2)}


def _missing_positions(order: list[str], by_id: dict[str, dict[str, Any]]) -> list[int]:
    """1-based places, among all pictures of the chapter, that are missing."""
    out, n = [], 0
    for i in order:
        k = by_id[i]["kind"]
        if k in ("image", "image_ref"):
            n += 1
            if k == "image_ref":
                out.append(n)
    return out[:1000]


def _by_reason(order: list[str], by_id: dict[str, dict[str, Any]]) -> dict[str, int]:
    out: dict[str, int] = {}
    for i in order:
        b = by_id[i]
        if b["kind"] == "image_ref":
            k = b.get("missing_reason") or ("reference_only" if b.get("url") else "unavailable")
            out[k] = out.get(k, 0) + 1
    return out


def chapter_info(title: str, heading: str | None, source_url: str | None) -> dict[str, Any]:
    """Only what the captured content states."""
    from .magic_series import parse_series

    out: dict[str, Any] = {"title": None, "series": None, "chapter_number": None, "site": None}
    for cand in (heading, title):
        if cand and _CH_NUM.search(cand):
            m = _CH_NUM.search(cand)
            out["chapter_number"] = m.group(1) or m.group(2)
            break
    # The series is the title's own name for it, decided with the site name and
    # "Read" ignored ("Read Episode 2 - Lantern Harbor King | Tappytoon" is Lantern
    # Harbor King, not "Read"); unclear titles leave it unknown.
    found = parse_series(title, heading, source_url)
    out["series"] = _clean(found["series"]) if found["series"] else None
    # The parser knows list numbers ("156. Ep. 27 …" is episode 156, 20 Dec).
    if found.get("chapter_number"):
        out["chapter_number"] = found["chapter_number"]
    out["title"] = heading or (title or None)
    if source_url:
        try:
            host = urlsplit(source_url).hostname
            out["site"] = host
        except ValueError:
            pass
    return out
