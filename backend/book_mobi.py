"""MOBI and AZW3 (KF8) without copy protection -> the same ``Doc`` as other formats.

Written from the public descriptions of the format (PalmDB container, PalmDOC and
HUFF/CDIC compression, INDX tables, KF8 skeletons and fragments). A file with
copy protection is refused; nothing here removes or works around protection.
"""
from __future__ import annotations

import html
import re
import struct
from typing import Any

from .book_formats import Doc
from .books import _norm, BookError

MAX_TEXT = 100 * 1024 * 1024
_NOT_A_PICTURE = (b"FLIS", b"FCIS", b"FDST", b"DATP", b"SRCS", b"PAGE", b"VIDE", b"AUDI", b"RESC", b"CMET", b"FONT",
                  b"BOUN", b"kind", b"INDX", b"\xe9\x8e\r\n", b"DOCL")


def _u32(b: bytes, o: int) -> int:
    return struct.unpack_from(">I", b, o)[0]


def _u16(b: bytes, o: int) -> int:
    return struct.unpack_from(">H", b, o)[0]


class _Head:
    """Record 0 of a MOBI part (a file may hold an old part and a KF8 part)."""

    def __init__(self, recs: list[bytes], base: int) -> None:
        h = recs[base]
        self.base, self.h = base, h
        self.compression, self.count, self.encryption = _u16(h, 0), _u16(h, 8), _u16(h, 12)
        self.mobi = h[16:20] == b"MOBI"
        self.length = _u32(h, 20) if self.mobi else 0
        self.codec = "utf-8" if self.mobi and _u32(h, 28) == 65001 else "cp1252"
        self.version = _u32(h, 36) if self.mobi else 1
        self.flags = _u16(h, 242) if self.length >= 228 and len(h) > 244 else 0
        self.exth: dict[int, list[bytes]] = {}
        if self.mobi and _u32(h, 128) & 0x40 and h[16 + self.length:20 + self.length] == b"EXTH":
            o = 16 + self.length
            n, p = _u32(h, o + 8), o + 12
            for _ in range(min(n, 2000)):
                if p + 8 > len(h):
                    break
                k, size = _u32(h, p), _u32(h, p + 4)
                if size < 8:
                    break
                self.exth.setdefault(k, []).append(h[p + 8:p + size])
                p += size

    def at(self, o: int) -> int:
        """A record number from the header; -1 = there is none."""
        if self.length + 16 < o + 4 or len(self.h) < o + 4:
            return -1
        v = _u32(self.h, o)
        return -1 if v == 0xFFFFFFFF else v


def _palmdoc(b: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(b)
    while i < n:
        c = b[i]
        i += 1
        if 1 <= c <= 8:
            out += b[i:i + c]
            i += c
        elif c < 0x80:
            out.append(c)
        elif c >= 0xC0:
            out += bytes((32, c ^ 0x80))
        elif i < n:
            v = (c << 8) | b[i]
            i += 1
            dist, size = (v >> 3) & 0x7FF, (v & 7) + 3
            if not dist or dist > len(out):
                raise BookError("This Kindle file is damaged: its text cannot be unpacked.")
            for _ in range(size):
                out.append(out[-dist])
    return bytes(out)


class _Huff:
    def __init__(self, recs: list[bytes]) -> None:
        h = recs[0]
        if h[:4] != b"HUFF":
            raise BookError("This Kindle file is damaged: its dictionary is missing.")
        a, b = _u32(h, 8), _u32(h, 12)
        self.first = []
        for i in range(256):
            v = _u32(h, a + 4 * i)
            size = v & 0x1F
            self.first.append((size, v & 0x80, (((v >> 8) + 1) << (32 - size)) - 1))
        pairs = struct.unpack_from(">64I", h, b)
        self.low = [0] + [pairs[2 * i] << (31 - i) for i in range(32)]
        self.high = [0] + [((pairs[2 * i + 1] + 1) << (31 - i)) - 1 for i in range(32)]
        self.words: list[tuple[bytes, bool] | None] = []
        for c in recs[1:]:
            if c[:4] != b"CDIC":
                raise BookError("This Kindle file is damaged: its dictionary is missing.")
            total, bits = _u32(c, 8), _u32(c, 12)
            for i in range(min(1 << bits, total - len(self.words))):
                o = _u16(c, 16 + 2 * i)
                n = _u16(c, 16 + o)
                self.words.append((c[18 + o:18 + o + (n & 0x7FFF)], bool(n & 0x8000)))

    def unpack(self, b: bytes, depth: int = 0) -> bytes:
        if depth > 40:
            raise BookError("This Kindle file is damaged: its text cannot be unpacked.")
        left = len(b) * 8
        value = int.from_bytes(b + bytes(8), "big")
        total = left + 64
        pos, out = 0, []
        while True:
            code = (value >> (total - pos - 32)) & 0xFFFFFFFF
            size, done, high = self.first[code >> 24]
            if not size:
                raise BookError("This Kindle file is damaged: its text cannot be unpacked.")
            if not done:
                while size < 32 and code < self.low[size]:
                    size += 1
                high = self.high[size]
            pos += size
            if pos > left:
                break
            i = (high - code) >> (32 - size)
            word = self.words[i]
            if word is None:
                raise BookError("This Kindle file is damaged: its text cannot be unpacked.")
            if not word[1]:
                self.words[i] = None  # a word that contains itself is a damaged file
                word = (self.unpack(word[0], depth + 1), True)
                self.words[i] = word
            out.append(word[0])
        return b"".join(out)


def _trim(b: bytes, flags: int) -> bytes:
    """Without the extra bytes Kindle puts behind each text record."""
    more = flags >> 1
    while more:
        if more & 1 and b:
            size = shift = 0
            for c in reversed(b[-4:]):
                size |= (c & 0x7F) << shift
                shift += 7
                if c & 0x80:
                    break
            b = b[:len(b) - size] if size <= len(b) else b""
        more >>= 1
    return b[:-((b[-1] & 3) + 1)] if flags & 1 and b else b


def _text(recs: list[bytes], h: _Head) -> bytes:
    if h.compression == 17480:
        a, n = h.at(112), h.at(116)
        huff = _Huff(recs[h.base + a:h.base + a + n])
        unpack: Any = huff.unpack
    elif h.compression == 2:
        unpack = _palmdoc
    elif h.compression == 1:
        unpack = bytes
    else:
        raise BookError("This Kindle file uses a compression MangaVerse does not know.")
    out, size = [], 0
    for i in range(1, h.count + 1):
        part = unpack(_trim(recs[h.base + i], h.flags))
        size += len(part)
        if size > MAX_TEXT:
            raise BookError("Not a safe Kindle file: it expands to far more than a book.")
        out.append(part)
    return b"".join(out)


# ----------------------------------------------------------------- index tables
def _number(b: bytes, o: int) -> tuple[int, int]:
    v = n = 0
    while o + n < len(b) and n < 5:
        c = b[o + n]
        n += 1
        v = (v << 7) | (c & 0x7F)
        if c & 0x80:
            break
    return v, n


def _index(recs: list[bytes], at: int) -> tuple[list[tuple[bytes, dict[int, list[int]]]], dict[int, bytes]]:
    main = recs[at]
    if main[:4] != b"INDX":
        return [], {}
    t = _u32(main, 4)
    tags, control = [], 1
    if main[t:t + 4] == b"TAGX":
        control = _u32(main, t + 8)
        tags = [tuple(main[o:o + 4]) for o in range(t + 12, t + _u32(main, t + 4), 4)]
    n = _u32(main, 24)
    words: dict[int, bytes] = {}
    for k in range(_u32(main, 52)):
        c = recs[at + n + 1 + k]
        o = 0
        while o < len(c) and c[o]:
            size, used = _number(c, o)
            words[k * 0x10000 + o] = c[o + used:o + used + size]
            o += used + size
    out = []
    for k in range(1, n + 1):
        r = recs[at + k]
        idxt, count = _u32(r, 20), _u32(r, 24)
        starts = [_u16(r, idxt + 4 + 2 * i) for i in range(count)] + [idxt]
        for a, end in zip(starts, starts[1:]):
            size = r[a]
            name, o = r[a + 1:a + 1 + size], a + 1 + size
            ctl, o = r[o:o + control], o + control
            plan, c = [], 0
            for tag, per, mask, stop in tags:
                if stop == 1:
                    c += 1
                    continue
                v = ctl[c] & mask
                if not v:
                    continue
                if v == mask and bin(mask).count("1") > 1:
                    total, used = _number(r, o)
                    o += used
                    plan.append((tag, per, None, total))
                else:
                    while not mask & 1:
                        mask >>= 1
                        v >>= 1
                    plan.append((tag, per, v, None))
            vals: dict[int, list[int]] = {}
            for tag, per, times, total in plan:
                got: list[int] = []
                begin = o
                while (len(got) < times * per) if times is not None else (o - begin < total):
                    if o >= end:
                        break
                    v, used = _number(r, o)
                    o += used
                    got.append(v)
                vals[tag] = got
            out.append((name, vals))
    return out, words


# ------------------------------------------------------------------------ parse
def parse_mobi(data: bytes) -> Doc:
    try:
        return _parse(data)
    except (struct.error, IndexError, KeyError, ValueError, OverflowError) as e:
        if isinstance(e, BookError):
            raise
        raise BookError("This Kindle file is damaged or incomplete.") from e


def _parse(data: bytes) -> Doc:
    n = _u16(data, 76)
    starts = [_u32(data, 78 + 8 * i) for i in range(n)] + [len(data)]
    if n < 2 or any(a > b for a, b in zip(starts, starts[1:])):
        raise BookError("This Kindle file is damaged or incomplete.")
    recs = [data[a:b] for a, b in zip(starts, starts[1:])]
    h = _Head(recs, 0)
    if h.encryption:
        raise BookError("This Kindle book has copy protection (DRM); MangaVerse cannot read protected books.")
    first = h.at(108)
    main = h
    if h.version != 8 and 121 in h.exth:
        b = _u32(h.exth[121][0], 0)
        if 0 < b < len(recs) and recs[b][16:20] == b"MOBI":
            main = _Head(recs, b)  # the newer, better part of a file with both
            if main.encryption:
                raise BookError("This Kindle book has copy protection (DRM); MangaVerse cannot read protected books.")
    doc = Doc()
    text = lambda b: b.decode(h.codec, "replace").strip("\0 ")  # noqa: E731
    doc.title = text(h.exth[503][0]) if 503 in h.exth else text(h.h[_u32(h.h, 84):_u32(h.h, 84) + _u32(h.h, 88)]) if h.mobi else text(data[:32])
    doc.title = html.unescape(doc.title)
    doc.author = "; ".join(html.unescape(text(a)) for a in h.exth.get(100, [])[:3])
    doc.language = text(h.exth[524][0]) if 524 in h.exth else ""

    def picture(i: int) -> str:
        at = first + i
        if first < 0 or i < 0 or at >= len(recs) or recs[at][:4] in _NOT_A_PICTURE:
            return ""
        return doc.add(recs[at])

    if 201 in h.exth and len(h.exth[201][0]) >= 4:
        doc.cover = picture(_u32(h.exth[201][0], 0))
    raw = _text(recs, main)
    if main.version == 8:
        _kf8(recs, main, raw, doc, picture)
    else:
        _mobi6(recs, main, raw, doc, picture)
    return doc


def _toc(recs: list[bytes], h: _Head, codec: str) -> list[tuple[str, int, dict[int, list[int]]]]:
    at = h.at(244)
    if at < 0 or h.base + at >= len(recs):
        return []
    try:
        rows, words = _index(recs, h.base + at)
    except (IndexError, struct.error):
        return []
    return [(html.unescape(words[v[3][0]].decode(codec, "replace")), (v.get(4) or [0])[0], v) for _name, v in rows if v.get(3) and v[3][0] in words]


def _mobi6(recs: list[bytes], h: _Head, raw: bytes, doc: Doc, picture: Any) -> None:
    toc = [(t, d, v[1][0]) for t, d, v in _toc(recs, h, h.codec) if v.get(1)]
    marks = {int(m) for m in re.findall(rb"filepos=[\"']?(\d{1,10})", raw)} | {p for _t, _d, p in toc}
    out, last = [], 0
    for p in sorted(x for x in marks if x < len(raw)):
        q = p
        lt, gt = raw.rfind(b"<", 0, q), raw.rfind(b">", 0, q)
        if lt > gt:
            q = lt  # inside a tag: before it
        if q < last:
            q = last
        out += [raw[last:q], b'<a id="fp%d"></a>' % p]
        last = q
    s = b"".join([*out, raw[last:]]).decode(h.codec, "replace")
    m = re.search(r"<body[^>]*>(.*)</body>", s, re.I | re.S)
    s = m[1] if m else s
    s = re.sub(r"""<img\b([^>]*?)\brecindex=["']?0*(\d+)["']?""", lambda x: f'<img{x[1]}src="{picture(int(x[2]) - 1)}"', s, flags=re.I)
    s = re.sub(r"""<a\b([^>]*?)\bfilepos=["']?0*(\d+)["']?""", lambda x: f'<a{x[1]}href="#fp{x[2]}"', s, flags=re.I)

    def look(x: re.Match[str]) -> str:
        """MOBI says space above and first-line indent with old attributes."""
        a = x[2]
        css = []
        w = re.search(r"""\bwidth=["']?(-?[\d.]+)(em|pt)?""", a, re.I)
        if w and float(w[1]) > 0:
            css.append(f"text-indent:{min(4.0, float(w[1]) / (12 if (w[2] or '').lower() == 'pt' else 1)):.2g}em")
        return f"<{x[1]}{a}" + (f' style="{";".join(css)}"' if css and "style=" not in a else "") + ">"

    s = re.sub(r"<(p|div)\b([^>]*)>", look, s, flags=re.I)
    doc.sections = [p for p in re.split(r"<\s*/?\s*mbp:pagebreak[^>]*>(?:\s*</mbp:pagebreak>)?", s, flags=re.I) if p.strip()]
    doc.toc = [(t, d, f"#fp{p}") for t, d, p in toc]
    # Old Kindle files print chapter names as big bold lines. A line that is
    # word for word an entry of the contents list is that chapter's heading.
    names = {_norm(t) for t, _d, _p in toc} - {""}
    if len([1 for s in doc.sections if re.search(r"<h[1-6]\b", s, re.I)]) < 2:
        def heading(x: re.Match[str]) -> str:
            words = html.unescape(re.sub(r"<[^>]*>", "", x[2]))
            return f"<h2{x[1]}>{x[2]}</h2>" if _norm(words) in names else x[0]

        doc.sections = [re.sub(r"<p\b([^>]*)>((?:(?!<p\b|</p>).){1,600})</p>", heading, s, count=12, flags=re.I | re.S)
                        for s in doc.sections]


def _kf8(recs: list[bytes], h: _Head, raw: bytes, doc: Doc, picture: Any) -> None:
    flows = [raw]
    f, n = h.at(192), h.at(196)
    if f > 0 and recs[h.base + f][:4] == b"FDST":
        r = recs[h.base + f]
        at = [struct.unpack_from(">II", r, 12 + 8 * i) for i in range(min(n, (len(r) - 12) // 8))]
        flows = [raw[a:b] for a, b in at] or flows
    body = flows[0]
    skel, frag = h.at(252), h.at(248)
    parts: list[bytes] = []
    spans: list[int] = []   # where each part begins in the whole
    frags: list[tuple[int, dict[int, list[int]]]] = []
    if skel > 0 and frag > 0:
        frags = [(int(name), v) for name, v in _index(recs, h.base + frag)[0]]
        k = 0
        for _name, v in _index(recs, h.base + skel)[0]:
            at, size = v[6][0], v[6][1]
            page, o = body[at:at + size], at + size
            for ins, fv in frags[k:k + v[1][0]]:
                ln = fv[6][1]
                page = page[:ins - at] + body[o:o + ln] + page[ins - at:]
                o += ln
            k += v[1][0]
            parts.append(page)
            spans.append(at)
    else:
        parts, spans = [body], [0]
    marks: list[dict[int, str]] = [{} for _ in parts]

    def place(fid: int, off: int) -> str:
        """An anchor put at that place; '' when the file points nowhere."""
        if fid >= len(frags):
            return ""
        pos = frags[fid][0] + off
        k = max((i for i, a in enumerate(spans) if a <= pos), default=-1)
        if k < 0 or pos - spans[k] > len(parts[k]):
            return ""
        q = pos - spans[k]
        if parts[k][q:q + 1] != b"<":
            lt, gt = parts[k].rfind(b"<", 0, q), parts[k].rfind(b">", 0, q)
            q = lt if lt > gt else q
        name = marks[k].setdefault(q, f"kp{k}-{q}")
        return f"{k}#{name}"

    toc = []
    for t, d, v in _toc(recs, h, h.codec):
        if len(v.get(6) or []) >= 2:
            ref = place(v[6][0], v[6][1])
            if ref:
                toc.append((t, d, ref))
    links = {m: place(int(m[0], 32), int(m[1], 32)) for p in parts
             for m in re.findall(rb"kindle:pos:fid:([0-9A-V]{4}):off:([0-9A-V]{10})", p)}
    css: list[str] = []
    for i, p in enumerate(parts):
        for q in sorted(marks[i], reverse=True):
            p = p[:q] + f'<a id="{marks[i][q]}"></a>'.encode() + p[q:]
        s = p.decode(h.codec, "replace")
        for m in re.findall(r"kindle:flow:([0-9A-V]{4})\?mime=text/css", s):
            k = int(m, 32)
            if 0 < k < len(flows):
                t = flows[k].decode(h.codec, "replace")
                if t not in css:
                    css.append(t)

        def flow(m: re.Match[str]) -> str:
            """A drawing kept beside the text (often only the frame of a picture)."""
            k = int(m[1], 32)
            return flows[k].decode(h.codec, "replace") if 0 < k < len(flows) and b"<svg" in flows[k][:3000] else m[0]

        s = re.sub(r"""<img\b[^>]*src=["']kindle:flow:([0-9A-V]{4})\?mime=image/svg\+xml["'][^>]*/?>""", flow, s)
        s = re.sub(r"kindle:embed:([0-9A-V]{4})(?:\?mime=[\w/+.-]+)?", lambda m: picture(int(m[1], 32) - 1), s)
        s = re.sub(r"kindle:pos:fid:([0-9A-V]{4}):off:([0-9A-V]{10})",
                   lambda m: links.get((m[1].encode(), m[2].encode()), ""), s)
        m2 = re.search(r"<body[^>]*>(.*)</body>", s, re.S | re.I)
        doc.sections.append(m2[1] if m2 else s)
    doc.css = "\n".join(css)
    doc.toc = toc
