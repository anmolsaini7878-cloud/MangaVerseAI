"""Small book files for the import tests, made here (no one else's text).

``tests/fixtures/books/word.*`` were saved by Microsoft Word 16. The files made
in this module (EPUB, FB2, Markdown, HTML, TXT, MOBI, AZW3) are synthetic: they
follow the formats, but no other program wrote them.
"""
from __future__ import annotations

import base64
import io
import struct
import zipfile
import zlib
from pathlib import Path

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "books"


def png(w: int = 60, h: int = 40, rgb: tuple[int, int, int] = (200, 40, 30)) -> bytes:
    def chunk(k: bytes, d: bytes) -> bytes:
        return struct.pack(">I", len(d)) + k + d + struct.pack(">I", zlib.crc32(k + d))

    raw = b"".join(b"\0" + bytes(rgb) * w for _ in range(h))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


LONG = " ".join(f"Sentence number {i} walks on through the quiet garden." for i in range(1, 9))


def epub(files: dict[str, bytes | str] | None = None, *, drop: tuple[str, ...] = ()) -> bytes:
    """An EPUB 3 with a cover, contents, CSS, pictures, a table, lists, notes, links and five languages."""
    page = lambda body, head="": (f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><head><title>x</title>'  # noqa: E731
                                  f'<link rel="stylesheet" href="../css/s.css"/>{head}</head><body>{body}</body></html>')
    f: dict[str, bytes | str] = {
        "META-INF/container.xml": '<container xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OPS/p.opf" media-type="application/oebps-package+xml"/></rootfiles></container>',
        "OPS/p.opf": '<package xmlns="http://www.idpf.org/2007/opf" version="3.0"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>The Garden Sample</dc:title><dc:creator>Test Writer</dc:creator><dc:language>en</dc:language></metadata><manifest>'
                     '<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/><item id="cv" href="text/cover.xhtml" media-type="application/xhtml+xml"/>'
                     '<item id="c1" href="text/c1.xhtml" media-type="application/xhtml+xml"/><item id="c2" href="text/c2.xhtml" media-type="application/xhtml+xml"/><item id="c3" href="text/c3.xhtml" media-type="application/xhtml+xml"/>'
                     '<item id="css" href="css/s.css" media-type="text/css"/><item id="img" href="img/cover.png" media-type="image/png" properties="cover-image"/><item id="i2" href="img/pic.png" media-type="image/png"/></manifest>'
                     '<spine><itemref idref="cv"/><itemref idref="c1"/><itemref idref="c2"/><itemref idref="c3"/></spine></package>',
        "OPS/nav.xhtml": page('<nav epub:type="toc"><ol><li><a href="text/c1.xhtml">One: The Gate</a><ol><li><a href="text/c1.xhtml#wall">The Wall</a></li></ol></li><li><a href="text/c2.xhtml">Two: Many Tongues</a></li><li><a href="text/c3.xhtml">Three: The End</a></li></ol></nav>'),
        "OPS/css/s.css": "@import 'http://evil.example/x.css'; body{color:#123456;background:url(http://evil.example/b.png)} .big{font-size:24px;color:#aa0000} .hid{display:none} p.first::first-letter{font-size:2em} h2{text-align:center}",
        "OPS/img/cover.png": png(300, 450, (30, 90, 160)), "OPS/img/pic.png": png(),
        "OPS/text/cover.xhtml": page('<div><img src="../img/cover.png" alt="Cover"/></div>'),
        "OPS/text/c1.xhtml": page('<h2>One: The Gate</h2><p class="first">The gate was old.<a epub:type="noteref" href="#n1">1</a> It <em>creaked</em> and <strong>groaned</strong>.</p>'
                                  f'<p>{LONG}</p><p class="hid">These words must never be hidden.</p>'
                                  '<h3 id="wall">The Wall</h3><ul><li>first stone</li><li>second stone</li></ul>'
                                  '<table><tr><th>Name</th><th>Age</th></tr><tr><td>Mira</td><td>31</td></tr></table>'
                                  '<p>See <a href="c3.xhtml#end">the end</a> or <a href="https://example.org/">a page outside</a>.</p>'
                                  '<p><img src="../img/pic.png" alt="A red card"/></p><p><img src="../img/missing.png" alt="A lost picture"/></p>'
                                  + "".join(f"<p>{n}. {LONG}</p>" for n in range(1, 16)) +
                                  '<aside epub:type="footnote" id="n1"><p>1 Older than the town.</p></aside>'
                                  '<script>window.__evil = 1</script><img src="x" onerror="window.__evil = 2"/><a href="javascript:window.__evil=3">odd link</a><iframe src="http://evil.example/"></iframe>'),
        "OPS/text/c2.xhtml": page('<h2>Two: Many Tongues</h2><p lang="hi">यह हिन्दी का अनुच्छेद है।</p><p lang="ja"><ruby>日本語<rt>にほんご</rt></ruby>の段落です。</p><p lang="zh">这是中文段落。</p><p lang="ko">한국어 문단입니다.</p><p lang="es">El niño comió piñas.</p>'),
        "OPS/text/c3.xhtml": page(f'<h2>Three: The End</h2><p>Before the end.</p><p id="end">This is the end of the garden.</p><p>{LONG}</p>'),
        **(files or {}),
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        for k, v in f.items():
            if k not in drop:
                z.writestr(k, v, zipfile.ZIP_DEFLATED)
    return buf.getvalue()


def fb2() -> bytes:
    pic = base64.b64encode(png(200, 300)).decode()
    return f"""<?xml version="1.0" encoding="utf-8"?><FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0" xmlns:l="http://www.w3.org/1999/xlink">
<description><title-info><author><first-name>Test</first-name><last-name>Writer</last-name></author><book-title>The FB2 Sample</book-title><lang>en</lang><coverpage><image l:href="#c.png"/></coverpage></title-info></description>
<body><title><p>The FB2 Sample</p></title><section><title><p>Chapter One</p></title><p>First <emphasis>words</emphasis><a l:href="#n1" type="note">[1]</a> here.</p><poem><stanza><v>A line of verse</v><v>Another line</v></stanza></poem><image l:href="#c.png"/></section>
<section><title><p>Глава вторая</p></title><p>Второй раздел книги.</p><subtitle>A smaller head</subtitle><p>Its text.</p></section></body>
<body name="notes"><section id="n1"><title><p>1</p></title><p>The words of the note.</p></section></body><binary id="c.png" content-type="image/png">{pic}</binary></FictionBook>""".encode()


MARKDOWN = """---
title: The Markdown Sample
author: Test Writer
---
# The Markdown Sample

## One

Some *slanted* and **strong** words, and `code`.

- first
- second
  - below

| Name | Age |
|------|-----|
| Mira | 31  |

## Two

यह हिन्दी है। <script>window.__evil = 1</script>

> A quiet quotation.

```
plain  code
```

[outside](https://example.org) and [bad](javascript:alert(1)).
""".encode()

HTML = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>The Web Sample</title><style>p{color:green}</style></head><body>
<div><section><h2>One</h2><p>Some <b>words</b> &amp; more.</p><img alt="A dot" src="data:image/png;base64,%s"></section>
<section><h2>Two</h2><p>第二章的内容。</p><p onclick="window.__evil=1">Click me.</p><iframe src="http://evil.example/"></iframe></section></div></body></html>""" % base64.b64encode(png()).decode()


# ------------------------------------------------------------------- Kindle
def _pdb(records: list[bytes], name: bytes = b"sample") -> bytes:
    at = 78 + 8 * len(records) + 2
    head = name.ljust(32, b"\0") + struct.pack(">HHIIIIII4s4sIIH", 0, 0, 0, 0, 0, 0, 0, 0, b"BOOK", b"MOBI", 0, 0, len(records))
    table = b""
    for i, r in enumerate(records):
        table += struct.pack(">II", at, i)
        at += len(r)
    return head + table + b"\0\0" + b"".join(records)


def _record0(*, text_len: int, count: int, compression: int = 1, encryption: int = 0, version: int = 6, first_image: int = 0xFFFFFFFF,
             title: str = "The Kindle Sample", exth: dict[int, bytes] | None = None, more: dict[int, int] | None = None) -> bytes:
    h = bytearray(b"\0" * 264)
    struct.pack_into(">HHIHHHH", h, 0, compression, 0, text_len, count, 4096, encryption, 0)
    h[16:20] = b"MOBI"
    struct.pack_into(">IIIII", h, 20, 248, 2, 65001, 1, version)
    for o in range(40, 80, 4):
        struct.pack_into(">I", h, o, 0xFFFFFFFF)
    struct.pack_into(">I", h, 108, first_image)
    struct.pack_into(">I", h, 128, 0x40)
    for o in (192, 196, 244, 248, 252, 256, 260):
        struct.pack_into(">I", h, o, 0xFFFFFFFF)
    for o, v in (more or {}).items():
        struct.pack_into(">I", h, o, v)
    items = b"".join(struct.pack(">II", k, len(v) + 8) + v for k, v in (exth or {}).items())
    ex = b"EXTH" + struct.pack(">II", len(items) + 12, len(exth or {})) + items
    ex += b"\0" * (-len(ex) % 4)
    t = title.encode()
    struct.pack_into(">II", h, 84, len(h) + len(ex), len(t))
    return bytes(h) + ex + t + b"\0\0"


def _palmdoc(data: bytes) -> bytes:
    """Uses every kind of code of the compression: literals, spaces and repeats."""
    out, i = bytearray(), 0
    while i < len(data):
        for n in range(10, 2, -1):
            k = data.rfind(data[i:i + n], max(0, i - 2047), i) if i + n <= len(data) else -1
            if k >= 0 and k + n <= i:
                out += struct.pack(">H", 0x8000 | (i - k) << 3 | (n - 3))
                i += n
                break
        else:
            c = data[i]
            if c == 32 and i + 1 < len(data) and 0x40 <= data[i + 1] < 0x80:
                out.append(data[i + 1] ^ 0x80)
                i += 2
            elif c == 0 or 9 <= c < 0x80:
                out.append(c)
                i += 1
            else:
                out += bytes((1, c))
                i += 1
    return bytes(out)


def mobi(*, encryption: int = 0, compression: int = 2) -> bytes:
    body = ('<html><head><guide></guide></head><body><h1>The Kindle Sample</h1><p>Before the chapters, <a filepos=@@@@@@@@@@>jump</a>.</p><mbp:pagebreak/>'
            '<h2>Chapter One</h2><p width="1em">First words, first words, first words of the book — हिन्दी भी।</p><img recindex="00001" alt="card"/><mbp:pagebreak/>'
            '<h2>Chapter Two</h2><p>Second words of the book.</p></body></html>').encode()
    body = body.replace(b"@@@@@@@@@@", b"%010d" % body.index(b"<h2>Chapter Two"))
    parts = [body[i:i + 4096] for i in range(0, len(body), 4096)]
    if compression == 17480:
        coded, extra = _huff(parts)
    else:
        coded, extra = [_palmdoc(p) if compression == 2 else p for p in parts], []
    n = 1 + len(coded)
    more = {112: n, 116: len(extra)} if extra else {}
    return _pdb([_record0(text_len=len(body), count=len(coded), compression=compression, encryption=encryption, first_image=n + len(extra),
                          exth={100: b"Test Writer", 524: b"en", 201: struct.pack(">I", 0)}, more=more), *coded, *extra, png(200, 300)])


def _huff(parts: list[bytes]) -> tuple[list[bytes], list[bytes]]:
    """The simplest valid HUFF/CDIC pair: 256 words, one byte each, 8-bit codes."""
    # code c (8 bits) -> word 255 - c, as the format counts from the highest code down
    quick = b"".join(struct.pack(">I", 8 | 0x80 | (255 << 8)) for _ in range(256))
    pairs = b"".join(struct.pack(">II", 0, 0xFFFFFFFF if i > 8 else 0) for i in range(1, 33))
    head = b"HUFF" + struct.pack(">III", 24, 24, 24 + 1024) + b"\0" * 8
    words = b"".join(struct.pack(">H", 0x8001) + bytes((i,)) for i in range(256))
    table = b"".join(struct.pack(">H", 512 + 3 * i) for i in range(256))
    cdic = b"CDIC" + struct.pack(">III", 16, 256, 8) + table + words
    return [bytes(255 - c for c in p) for p in parts], [head + quick + pairs, cdic]


def _vint(v: int) -> bytes:
    out = [v & 0x7F | 0x80]
    while v > 0x7F:
        v >>= 7
        out.insert(0, v & 0x7F)
    return bytes(out)


def _indx(tags: list[tuple[int, int, int]], rows: list[tuple[bytes, dict[int, list[int]]]], words: list[bytes] = ()) -> list[bytes]:  # type: ignore[assignment]
    """An index table: header, one record of rows, and its words."""
    tagx = b"TAGX" + struct.pack(">II", 12 + 4 * (len(tags) + 1), 1) + b"".join(bytes((t, per, mask, 0)) for t, per, mask in tags) + bytes((0, 0, 0, 1))
    head = bytearray(192)
    head[0:4] = b"INDX"
    struct.pack_into(">I", head, 4, 192)
    struct.pack_into(">I", head, 24, 1)
    struct.pack_into(">I", head, 52, 1 if words else 0)
    data, at = bytearray(192), []
    data[0:4] = b"INDX"
    for name, vals in rows:
        at.append(len(data))
        data += bytes((len(name),)) + name + bytes((sum(mask for t, _p, mask in tags if t in vals),))
        for t, _p, _m in tags:
            data += b"".join(map(_vint, vals.get(t, [])))
    struct.pack_into(">II", data, 20, len(data), len(rows))
    data += b"IDXT" + b"".join(struct.pack(">H", a) for a in at)
    return [bytes(head) + tagx, bytes(data), *([b"".join(_vint(len(w)) + w for w in words)] if words else [])]


def azw3(*, encryption: int = 0) -> bytes:
    """KF8: two skeletons with one fragment each, a style sheet, a picture and a contents list."""
    b32 = lambda v, n: "".join("0123456789ABCDEFGHIJKLMNOPQRSTUV"[v >> 5 * i & 31] for i in range(n - 1, -1, -1))  # noqa: E731
    skel = ['<html><head><link rel="stylesheet" href="kindle:flow:0001?mime=text/css"/></head><body></body></html>'] * 2
    frag = [f'<h2>Chapter One</h2><p class="x">First words of the book.</p><p>Go to <a href="kindle:pos:fid:0001:off:{b32(0, 10)}">two</a>.</p><img src="kindle:embed:0001?mime=image/png" alt="card"/>',
            "<h2>Chapter Two</h2><p>दूसरा अध्याय यहाँ है।</p>"]
    text, skels, frags = b"", [], []
    for i, (s, f) in enumerate(zip(skel, frag)):
        a, sb, fb = len(text), s.encode(), f.encode()
        skels.append((b"SKEL%010d" % i, {1: [1], 6: [a, len(sb)]}))
        frags.append((b"%010d" % (a + sb.index(b"</body>")), {6: [0, len(fb)]}))
        text += sb + fb
    css = b".x{font-weight:bold}"
    raw = text + css
    parts = [raw[i:i + 4096] for i in range(0, len(raw), 4096)]
    recs = [b"", *[_palmdoc(p) for p in parts]]
    where = {}
    words = [b"Chapter One", b"Chapter Two"]
    for name, group in (("skel", _indx([(1, 1, 1), (6, 2, 2)], skels)), ("frag", _indx([(6, 2, 1)], frags)),
                        ("ncx", _indx([(3, 1, 1), (4, 1, 2), (6, 2, 4)], [(b"0", {3: [0], 4: [0], 6: [0, 0]}), (b"1", {3: [12], 4: [0], 6: [1, 0]})], words))):
        where[name] = len(recs)
        recs += group
    where["img"] = len(recs)
    recs.append(png(200, 300))
    where["fdst"] = len(recs)
    recs.append(b"FDST" + struct.pack(">II", 12, 2) + struct.pack(">IIII", 0, len(text), len(text), len(raw)))
    recs[0] = _record0(text_len=len(raw), count=len(parts), compression=2, encryption=encryption, version=8, first_image=where["img"],
                       exth={100: b"Test Writer", 503: b"The AZW3 Sample", 524: b"en", 201: struct.pack(">I", 0)},
                       more={192: where["fdst"], 196: 2, 244: where["ncx"], 248: where["frag"], 252: where["skel"]})
    return _pdb(recs)


def pdf() -> bytes:
    """Three pages of running text with an outline."""
    from pypdf import PdfReader, PdfWriter

    lines = [["Chapter 1", "The first page of this small book has some words to read."], ["Chapter 2", "The second page speaks about a silver river and a bridge."],
             ["Chapter 3", "The third page is the last one, and it ends the story."]]
    objs = ["<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [4 0 R 6 0 R 8 0 R] /Count 3 >>", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    for n, (head, first) in enumerate(lines):
        rows = [head, first, *(f"Line {k} of page {n + 1} goes on with the quiet story of the garden wall" for k in range(1, 26)), "and here the page is done."]
        body = "BT /F1 12 Tf 16 TL 72 740 Td " + " ".join(f"({r}) Tj T*" for r in rows) + " ET"
        objs += [f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * n} 0 R >>", f"<< /Length {len(body)} >>\nstream\n{body}\nendstream"]
    out, at = b"%PDF-1.4\n", []
    for k, o in enumerate(objs, 1):
        at.append(len(out))
        out += f"{k} 0 obj\n{o}\nendobj\n".encode()
    x = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode() + b"".join(b"%010d 00000 n \n" % a for a in at)
    out += f"trailer << /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{x}\n%%EOF\n".encode()
    w = PdfWriter()
    for p in PdfReader(io.BytesIO(out)).pages:
        w.add_page(p)
    for i in range(3):
        w.add_outline_item(title=f"Chapter {i + 1}", page_number=i)
    w.add_metadata({"/Title": "The PDF Sample"})
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def all_files() -> dict[str, bytes]:
    return {"garden.epub": epub(), "sample.fb2": fb2(), "sample.md": MARKDOWN, "sample.html": HTML.encode(), "sample.mobi": mobi(),
            "huff.mobi": mobi(compression=17480), "sample.azw3": azw3(), "sample.pdf": pdf(),
            "sample.txt": f"Chapter 1\n\nThe plain text begins.\n\n{LONG}\n\nChapter 2\n\nIt ends here.".encode(),
            **{p.name: p.read_bytes() for p in sorted(FIXTURES.glob("word.*"))}}


if __name__ == "__main__":
    import sys

    for _n, _b in all_files().items():
        (Path(sys.argv[1]) / _n).write_bytes(_b)
