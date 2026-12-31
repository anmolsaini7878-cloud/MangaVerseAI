"""Books Reader: EPUB import and reading (separate from the manga Library).

Pure standard library (zipfile, xml.etree, html.parser): no native DLLs, no
new packages. An EPUB is a ZIP of XHTML documents; the reading order is the
OPF "spine". Text is extracted paragraph by paragraph so it can be narrated.

Safety (application-wide reading-file rules): the upload must be a real ZIP
with EPUB structure (container.xml -> OPF -> spine); entry count, expanded
size, compression ratio and per-document size are capped; unsafe entry names
and executable payloads are rejected; nothing is ever extracted to disk or
executed. Books live in ``data/books/<id>/``; ids are content hashes, so
importing the same file again reuses the stored book.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import posixpath
import re
import threading
import time
import zipfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import unquote
from xml.etree import ElementTree as ET

from fastapi import APIRouter, Body, File, HTTPException, UploadFile
from pydantic import BaseModel, Field

from . import safe_io
from .config import DATA_DIR, MAX_ARCHIVE_RATIO, MAX_UPLOAD_BYTES

BOOKS_DIR: Path = DATA_DIR / "books"
MAX_EPUB_BYTES = MAX_UPLOAD_BYTES  # same cap as a PDF upload
MAX_EPUB_ENTRIES = 5000
MAX_EPUB_EXPANDED = 300 * 1024 * 1024
MAX_DOC_BYTES = 10 * 1024 * 1024  # one chapter file
MAX_CHAPTERS = 5000
BOOK_PARSER_VERSION = 1
_EXECUTABLE_EXT = {".exe", ".dll", ".bat", ".cmd", ".ps1", ".msi", ".apk", ".vbs", ".scr", ".com", ".jar", ".sh"}
_BOOK_ID = re.compile(r"^[0-9a-f]{32}$")
_lock = threading.Lock()


class BookError(ValueError):
    """The file is not a readable, safe EPUB (message is shown to the user)."""


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _decode(raw: bytes) -> str:
    """UTF-8; stray non-UTF-8 bytes (common in converted EPUBs) are read as
    Windows-1252, byte by byte, so one bad dash never garbles a chapter."""
    text = raw.decode("utf-8", errors="surrogateescape")
    if not re.search("[\udc80-\udcff]", text):  # (letter by letter it was most of a large book's import)
        return text
    return "".join(bytes([ord(c) - 0xDC00]).decode("cp1252", errors="replace")
                   if "\udc80" <= c <= "\udcff" else c for c in text)


_BLOCK = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "blockquote", "br", "tr",
          "section", "article", "aside", "figcaption", "dt", "dd", "pre", "hr"}
_SKIP = {"script", "style", "svg", "math", "nav"}


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.paragraphs: list[str] = []
        self.headings: list[str] = []
        self.title = ""
        self._buf: list[str] = []
        self._skip = 0
        self._in_title = False
        self._heading: list[str] | None = None
        # Footnotes: markers (noteref) are not read inside the sentence; note
        # bodies (footnote/endnote) are kept and read after the chapter.
        self.notes: list[str] = []
        self._ref: list[Any] = []   # [tag, depth] while inside a note marker
        self._note: list[Any] = []  # [tag, depth] while inside a note body
        self._note_buf: list[str] = []
        # The small reading above a Japanese or Chinese word (ruby) repeats the
        # word: shown, not read a second time.
        self._reading = False
        self._mute: list[Any] = []  # [tag, depth]: shown, not read (a document's own table of contents)

    @staticmethod
    def _semantics(attrs: Any) -> set[str]:
        a = {k.lower(): (v or "") for k, v in attrs}
        kinds = set(a.get("epub:type", "").lower().split())
        role = a.get("role", "").lower()
        if role.startswith("doc-"):
            kinds.add(role[4:])
        return kinds

    def _flush(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self._buf)).strip()
        self._buf = []
        if text:
            self.paragraphs.append(text)

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in _SKIP:
            self._skip += 1
            return
        if self._ref:
            if tag == self._ref[0]:
                self._ref[1] += 1
            return
        if self._note:
            if tag == self._note[0]:
                self._note[1] += 1
            self._note_buf.append(" ")
            return
        if self._mute:
            if tag == self._mute[0]:
                self._mute[1] += 1
            return
        if any(k == "class" and v and "mv-mute" in v.split() for k, v in attrs):
            self._flush()
            self._mute = [tag, 1]
            return
        if tag in ("rt", "rp"):
            self._reading = True
            return
        if tag in ("td", "th"):
            self._buf.append(" ")  # two cells are two words
        kinds = self._semantics(attrs)
        if "noteref" in kinds:
            self._ref = [tag, 1]
            return
        if kinds & {"footnote", "endnote", "rearnote"}:
            self._flush()
            self._note, self._note_buf = [tag, 1], []
            return
        if tag == "title":
            self._in_title = True
        if tag in _BLOCK:
            self._flush()
        if re.fullmatch(r"h[1-6]", tag):
            self._heading = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            self._skip = max(0, self._skip - 1)
            return
        if self._ref:
            if tag == self._ref[0]:
                self._ref[1] -= 1
                if self._ref[1] <= 0:
                    self._ref = []
            return
        if self._note:
            if tag == self._note[0]:
                self._note[1] -= 1
                if self._note[1] <= 0:
                    text = re.sub(r"\s+", " ", "".join(self._note_buf)).strip()
                    text = re.sub(r"^(?:\[?\d{1,4}\]?|[*\u2020\u2021]|\u21a9\ufe0e?)\s*", "", text)  # leading note number / back-link
                    text = re.sub(r"\s*\u21a9\ufe0e?$", "", text)
                    if text:
                        self.notes.append(text)
                    self._note, self._note_buf = [], []
            else:
                self._note_buf.append(" ")
            return
        if self._mute:
            if tag == self._mute[0]:
                self._mute[1] -= 1
                if self._mute[1] <= 0:
                    self._mute = []
            return
        if tag in ("rt", "rp", "ruby"):
            self._reading = False
            return
        if tag == "title":
            self._in_title = False
        if re.fullmatch(r"h[1-6]", tag) and self._heading is not None:
            h = re.sub(r"\s+", " ", "".join(self._heading)).strip()
            if h:
                self.headings.append(h)
            self._heading = None
        if tag in _BLOCK:
            self._flush()

    def handle_data(self, data: str) -> None:
        if self._skip or self._ref or self._reading or self._mute:
            return
        if self._note:
            self._note_buf.append(data)
            return
        if self._in_title:
            self.title += data
            return
        self._buf.append(data)
        if self._heading is not None:
            self._heading.append(data)

    def close(self) -> None:
        super().close()
        self._flush()


def _norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s.lower())


def _safe_name(name: str) -> bool:
    if not name or name.startswith(("/", "\\")) or "\\" in name or re.match(r"^[A-Za-z]:", name):
        return False
    return ".." not in name.split("/")


def _xml(raw: bytes) -> ET.Element:
    if b"<!ENTITY" in raw:  # no entity tricks in a package file
        raise BookError("Not a safe EPUB: the package file declares XML entities.")
    try:
        return ET.fromstring(raw)
    except ET.ParseError as e:
        raise BookError(f"Not a readable EPUB: broken package file ({e}).") from e


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


class _Epub:
    """A validated, opened EPUB: zip, names, metadata, manifest, spine."""

    def __init__(self, z, names, meta, manifest, spine, base, fixed_layout):
        self.z, self.names, self.meta, self.manifest = z, names, meta, manifest
        self.spine, self.base, self.fixed_layout = spine, base, fixed_layout


def _is_protected(raw: bytes) -> bool:
    """Encrypted contents. Fonts scrambled by the two published methods are no
    protection of the book (its text is open): only those fonts are not used."""
    if b"EncryptedData" not in raw:
        return False
    methods = re.findall(rb"""EncryptionMethod[^>]*Algorithm\s*=\s*["']([^"']+)""", raw)
    fonts = {b"http://www.idpf.org/2008/embedding", b"http://ns.adobe.com/pdf/enc#RC"}
    return len(methods) < len(re.findall(rb"<(?:\w+:)?EncryptedData\b", raw)) or any(m not in fonts for m in methods)


def _open_epub(data: bytes) -> _Epub:
    """All EPUB safety checks (shared by the text and the image paths)."""
    if not data.startswith(b"PK\x03\x04"):
        raise BookError("Not an EPUB: the file is not a ZIP-based e-book.")
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise BookError("Not an EPUB: the archive is damaged.") from e
    infos = z.infolist()
    if len(infos) > MAX_EPUB_ENTRIES:
        raise BookError(f"Not a safe EPUB: too many files inside ({len(infos)}).")
    expanded = sum(i.file_size for i in infos)
    if expanded > MAX_EPUB_EXPANDED:
        raise BookError("Not a safe EPUB: it expands to more than 300 MB.")
    for i in infos:
        if not _safe_name(i.filename):
            raise BookError(f"Not a safe EPUB: unsafe file name inside ({i.filename!r}).")
        if posixpath.splitext(i.filename.lower())[1] in _EXECUTABLE_EXT:
            raise BookError(f"Not a safe EPUB: it contains a program file ({i.filename}).")
        if i.compress_size and i.file_size / i.compress_size > MAX_ARCHIVE_RATIO:
            raise BookError("Not a safe EPUB: an entry is compressed suspiciously well.")
    names = {i.filename for i in infos}
    if "mimetype" in names and z.read("mimetype").strip() != b"application/epub+zip":
        raise BookError("Not an EPUB: the archive says it is a different kind of file.")
    if "META-INF/encryption.xml" in names and _is_protected(z.read("META-INF/encryption.xml")):
        raise BookError("This EPUB is DRM-protected; MangaVerse cannot read protected books.")
    if "META-INF/container.xml" not in names:
        raise BookError("Not an EPUB: META-INF/container.xml is missing.")
    root = _xml(z.read("META-INF/container.xml"))
    opf_path = next((r.get("full-path") for r in root.iter() if _local(r.tag) == "rootfile"), None)
    if not opf_path or not _safe_name(opf_path) or opf_path not in names:
        raise BookError("Not an EPUB: the package file named in container.xml is missing.")
    opf = _xml(z.read(opf_path))
    base = posixpath.dirname(opf_path)

    meta: dict[str, str] = {}
    manifest: dict[str, tuple[str, str, str]] = {}
    spine: list[str] = []
    for el in opf.iter():
        tag = _local(el.tag)
        if tag in ("title", "creator", "language") and tag not in meta and (el.text or "").strip():
            meta[tag] = el.text.strip()
        elif tag == "item" and el.get("id") and el.get("href"):
            href = posixpath.normpath(posixpath.join(base, unquote(el.get("href", "").split("#")[0])))
            manifest[el.get("id")] = (href, el.get("media-type", ""), el.get("properties", ""))
        elif tag == "itemref" and el.get("idref") and el.get("linear", "yes") != "no":
            spine.append(el.get("idref"))
    if not spine:
        raise BookError("Not a readable EPUB: it has no reading order (empty spine).")

    fixed = any(_local(el.tag) == "meta" and (el.get("property") == "rendition:layout"
                                              and (el.text or "").strip() == "pre-paginated")
                or (el.get("name") == "fixed-layout" and el.get("content") == "true")
                for el in opf.iter())
    return _Epub(z, names, meta, manifest, spine, base, fixed)


def _spine_docs(ep: _Epub):
    """(href) of each readable HTML document in reading order (nav/TOC skipped)."""
    for idref in ep.spine:
        if idref not in ep.manifest:
            continue
        href, media, props = ep.manifest[idref]
        low = f"{idref} {href}".lower()
        if "nav" in props.split() or "table-of-contents" in low or re.search(r"(^|[^a-z])toc([^a-z]|$)", low):
            continue
        if "html" not in media and not href.lower().endswith((".html", ".htm", ".xhtml")):
            continue
        if href not in ep.names or not _safe_name(href):
            continue
        if ep.z.getinfo(href).file_size > MAX_DOC_BYTES:
            raise BookError(f"Not a safe EPUB: one chapter file is larger than 10 MB ({href}).")
        yield href


def parse_epub(data: bytes) -> dict[str, Any]:
    """EPUB bytes -> {title, author, language, chapters:[{title, paragraphs}]}.
    Raises BookError with a plain explanation for anything unsafe or unreadable."""
    ep = _open_epub(data)
    z, names, meta, manifest, spine = ep.z, ep.names, ep.meta, ep.manifest, ep.spine
    chapters: list[dict[str, Any]] = []
    for idref in spine:
        if idref not in manifest:
            continue
        href, media, props = manifest[idref]
        low = f"{idref} {href}".lower()
        if "nav" in props.split() or "table-of-contents" in low or re.search(r"(^|[^a-z])toc([^a-z]|$)", low):
            continue  # the table of contents is navigation, not story text
        if "html" not in media and not href.lower().endswith((".html", ".htm", ".xhtml")):
            continue
        if href not in names or not _safe_name(href):
            continue
        info = z.getinfo(href)
        if info.file_size > MAX_DOC_BYTES:
            raise BookError(f"Not a safe EPUB: one chapter file is larger than 10 MB ({href}).")
        ex = _TextExtractor()
        try:
            ex.feed(_decode(z.read(href)))
            ex.close()
        except Exception:  # noqa: BLE001 - one broken chapter must not lose the book
            continue
        paragraphs = ex.paragraphs
        title = (ex.headings[0] if ex.headings else ex.title.strip()) or f"Section {len(chapters) + 1}"
        # Many EPUBs repeat the heading as the first paragraph: read it once.
        while paragraphs and _norm(paragraphs[0]) == _norm(title):
            paragraphs = paragraphs[1:]
        if ex.notes:
            paragraphs = paragraphs + [f"Note: {n}" for n in ex.notes]
        if not paragraphs:
            continue  # cover / blank page: nothing to read
        chapters.append({"title": title[:300], "paragraphs": paragraphs})
        if len(chapters) > MAX_CHAPTERS:
            raise BookError(f"Not a supported EPUB: more than {MAX_CHAPTERS} chapters.")
    if not chapters:
        raise BookError("This EPUB has no readable text (it may be images only or DRM-protected).")
    return {
        "title": meta.get("title") or "Untitled book",
        "author": meta.get("creator") or "",
        "language": meta.get("language") or "",
        "chapters": chapters,
    }


class _ImageRefs(HTMLParser):
    """<img src> and SVG <image href> in document order."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[str] = []
        self.text_chars = 0
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "img" and a.get("src"):
            self.refs.append(a["src"])
        elif tag == "image":
            ref = a.get("xlink:href") or a.get("href")
            if ref:
                self.refs.append(ref)

    def handle_endtag(self, tag):
        if tag in ("script", "style") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.text_chars += len(re.sub(r"\s+", "", data))


def epub_profile(data: bytes) -> dict[str, Any]:
    """Local look at an EPUB: how much text and how many pictures per document.
    Raises BookError for anything unsafe (same checks as parse_epub)."""
    ep = _open_epub(data)
    docs = 0
    text = 0
    images: list[str] = []
    image_docs = 0
    for href in _spine_docs(ep):
        r = _ImageRefs()
        try:
            r.feed(_decode(ep.z.read(href)))
            r.close()
        except Exception:  # noqa: BLE001 - a broken document is skipped
            continue
        docs += 1
        text += r.text_chars
        base = posixpath.dirname(href)
        refs = [posixpath.normpath(posixpath.join(base, unquote(x.split("#")[0]))) for x in r.refs
                if not re.match(r"^[a-z][a-z0-9+.-]*:", x, re.I)]
        if refs:
            image_docs += 1
        images.extend(refs)
    return {"fixed_layout": ep.fixed_layout, "documents": docs, "text_chars": text, "images": images,
            "documents_with_images": image_docs, "title": ep.meta.get("title") or "",
            "language": ep.meta.get("language") or ""}


def epub_page_images(data: bytes) -> list[tuple[str, bytes]]:
    """Page images of a picture EPUB (comic/manga) in reading order: only real
    images (checked by signature), exact duplicates once, nothing outside the
    archive."""
    from .config import is_real_image

    ep = _open_epub(data)
    prof = epub_profile(data)
    out: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    for ref in prof["images"]:
        if ref not in ep.names or not _safe_name(ref):
            continue
        info = ep.z.getinfo(ref)
        if info.file_size > 50 * 1024 * 1024:
            raise BookError(f"Not a safe EPUB: one image is larger than 50 MB ({ref}).")
        raw = ep.z.read(ref)
        if not is_real_image(raw[:16]):
            continue
        h = hashlib.sha256(raw).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        out.append((ref, raw))
    return out


# ---------------------------------------------------------------------------
# Text PDF and plain-text adapters (Books Reader)
# ---------------------------------------------------------------------------

_SENT_END = re.compile(r"[.!?。！？…」』\"”’:]\s*$")


def _column_lines(page: Any) -> list[str] | None:
    """Two-column pages whose PDF draws text row by row across both columns
    (plain extraction then merges the columns into one line). pypdf's layout
    mode keeps horizontal positions; a gutter that is blank on every row and
    rows with text on both sides of it are required. A full-width line is
    allowed only above or below the columns (titles, running headers).
    Anything less -> None (plain extraction, as before)."""
    rows = [r.rstrip() for r in (page.extract_text(extraction_mode="layout") or "").splitlines()]
    body = [r for r in rows if r.strip()]
    if len(body) < 8:
        return None
    width = max(len(r) for r in body)
    for c in range(int(width * 0.3), int(width * 0.7)):
        blank = lambda r: len(r) <= c - 1 or not r[c - 1:c + 2].strip()  # noqa: E731
        both = [i for i, r in enumerate(rows) if r[:c].strip() and r[c:].strip() and blank(r)]
        if len(both) < 3:
            continue
        first, last = both[0], both[-1]
        crossing = [i for i, r in enumerate(rows) if r.strip() and not blank(r)]
        if any(first <= i <= last for i in crossing):
            continue
        top = [rows[i].strip() for i in range(first) if rows[i].strip()]
        bottom = [rows[i].strip() for i in range(last + 1, len(rows)) if rows[i].strip()]
        mid = rows[first:last + 1]
        left = [r[:c].strip() for r in mid]
        right = [r[c:].strip() for r in mid]
        if sum(1 for x in left if x) < 5 or sum(1 for x in right if x) < 5:
            continue
        return top + left + right + bottom
    return None


def _pdf_page_lines(reader: Any, limit: int | None = None) -> list[list[str]]:
    pages = []
    for i, page in enumerate(reader.pages):
        if limit is not None and i >= limit:
            break
        try:
            cols = _column_lines(page)
        except Exception:  # noqa: BLE001 - layout guess failed: plain extraction below
            cols = None
        if cols is not None:
            pages.append(cols)
            continue
        try:
            t = page.extract_text() or ""
        except Exception:  # noqa: BLE001 - one unreadable page is left empty
            t = ""
        pages.append([ln.rstrip() for ln in t.replace("\r", "").split("\n")])
    return pages


def _drop_headers_footers(pages: list[list[str]]) -> list[list[str]]:
    """Remove running headers/footers: page numbers, and short lines repeated at
    the top or bottom of most pages."""
    def key(ln: str) -> str:
        return re.sub(r"\d+", "#", ln.strip().lower())

    edge: dict[str, int] = {}
    for lines in pages:
        nonblank = [ln for ln in lines if ln.strip()]
        for ln in nonblank[:2] + nonblank[-2:]:
            if len(ln.strip()) <= 80:
                edge[key(ln)] = edge.get(key(ln), 0) + 1
    common = {k for k, n in edge.items() if len(pages) >= 4 and n >= len(pages) * 0.5}
    out = []
    for lines in pages:
        nonblank_idx = [i for i, ln in enumerate(lines) if ln.strip()]
        edges = set(nonblank_idx[:2] + nonblank_idx[-2:])
        kept = []
        for i, ln in enumerate(lines):
            st = ln.strip()
            if i in edges and (re.fullmatch(r"[-–—\s]*\d{1,4}[-–—\s]*", st) or key(ln) in common):
                continue
            kept.append(ln)
        out.append(kept)
    return out


def pdf_text_to_book_text(pages: list[list[str]]) -> str:
    """Join wrapped lines into paragraphs (blank line = paragraph break; a line
    that ends a sentence and is clearly shorter than the text width also ends
    one). Paragraphs that continue on the next page are joined."""
    pages = _drop_headers_footers(pages)
    widths = sorted(len(ln.strip()) for lines in pages for ln in lines if ln.strip())
    full = widths[int(len(widths) * 0.8)] if widths else 60
    paras: list[str] = []
    cur: list[str] = []

    def flush() -> None:
        if cur:
            paras.append(" ".join(cur))
            cur.clear()

    for lines in pages:
        for ln in lines:
            st = ln.strip()
            if not st:
                flush()
                continue
            if ln.startswith((_CUT, _ALONE)):
                flush()
                paras.append(ln)
                continue
            if _HEADING.match(st) and len(st) <= 120 and not _CONTENTS_LINE.search(st):
                flush()
                paras.append(st)
                continue
            if cur and cur[-1].endswith("-") and not cur[-1].endswith(" -"):
                cur[-1] = cur[-1][:-1] + st  # hyphenated word split over lines
            else:
                cur.append(st)
            if _SENT_END.search(st) and len(st) < full * 0.75:
                flush()
    flush()
    return "\n\n".join(paras)


_CUT, _ALONE = "\ufdd0", "\ufdd1"  # a line the PDF's own contents list names: chapter / smaller heading


def _outline_headings(reader: Any, pages: list[list[str]]) -> bool:
    """Marks the heading lines a PDF's own contents list (outline) names, on the
    pages it names. False when the outline gives no chapters."""
    items: list[tuple[int, str, int]] = []

    def walk(x: Any, depth: int) -> None:
        for y in x:
            if isinstance(y, list):
                walk(y, depth + 1)
            elif len(items) < 5000:
                n = reader.get_destination_page_number(y)
                if n is not None and 0 <= n < len(pages) and _norm(str(y.title or "")):
                    items.append((depth, _norm(str(y.title)), n))

    walk(reader.outline, 0)
    levels = [d for d, _t, _n in items]
    split = next((d for d in sorted(set(levels)) if levels.count(d) >= 2), None)
    if split is None:
        return False
    # Parts that hold many chapters: the chapters are the sections.
    while split < max(levels) and sum(1 for d in levels if d <= split) * 25 < len(pages):
        split += 1
    found: list[tuple[int, int, int, str]] = []
    for depth, title, n in items:
        for i, ln in enumerate(pages[n]):
            for k in (1, 2, 3):  # a heading may run over some lines
                words = " ".join(x.strip() for x in pages[n][i:i + k])
                if ln.strip() and _norm(words) == title and not any(f[0] == n and i < f[2] and f[1] < i + k for f in found):
                    found.append((n, i, i + k, (_CUT if depth <= split else _ALONE) + words))
                    break
            else:
                continue
            break
    if sum(1 for f in found if f[3][0] == _CUT) < 2:
        return False
    for n, i, j, line in found:
        pages[n][i:j] = [line] + [""] * (j - i - 1)
    return True


def parse_pdf_book(path: Path) -> dict[str, Any]:
    from pypdf import PdfReader

    from . import pdf_access

    try:
        reader = PdfReader(str(path))
        access = pdf_access.text_access(reader)  # never more than an empty password
        if access == pdf_access.LOCKED:
            raise BookError("This PDF is password-protected; MangaVerse cannot read protected books.")
        if access not in pdf_access.TEXT_ALLOWED:
            raise BookError("This PDF does not permit text extraction, not even for accessibility. "
                            "It opens as pages in the Manga Reader, where OCR reads them.")
        pages = _pdf_page_lines(reader)
        try:
            cut = _outline_headings(reader, pages)
        except Exception:  # noqa: BLE001 - a damaged outline: chapter lines decide, as without one
            cut = False
        text = pdf_text_to_book_text(pages)
        info_title = ""
        try:
            info_title = str((reader.metadata or {}).get("/Title") or "")
        except Exception:  # noqa: BLE001
            pass
    except BookError:
        raise
    except Exception as e:  # noqa: BLE001
        raise BookError(f"Cannot read this PDF's text: {e.__class__.__name__}") from e
    if len(text.strip()) < 50:
        raise BookError("This PDF has no text layer (scanned pages). Open it in the Manga Reader, where OCR reads the pages.")
    book = parse_text(text, info_title or path.stem, marked=cut)
    if access == pdf_access.ACCESSIBILITY:
        # Owner decision 2026-12-12: this text may be used for accessible
        # reading and narration only — never copied, exported or sent on.
        book["text_access"] = pdf_access.ACCESSIBILITY
    return book


def _utf16_without_mark(data: bytes) -> str | None:
    """UTF-16 saved without its mark: every second byte of Western text is zero."""
    head = data[:4096]
    if len(head) < 16 or b"\x00" not in head:
        return None
    for name, zeros in (("utf-16-le", head[1::2]), ("utf-16-be", head[::2])):
        other = head[::2] if name == "utf-16-le" else head[1::2]
        if zeros.count(0) > len(zeros) * 0.4 and not other.count(0):
            try:
                return data.decode(name)
            except UnicodeDecodeError:
                return None
    return None


#: Encodings of older text files, and the letters their language is made of.
_OLD_ENCODINGS = (("cp932", r"[\u3040-\u30ff\u4e00-\u9fff\u3000-\u303f\uff01-\uff5e]", r"[\u3040-\u30ff]"),
                  ("euc_jp", r"[\u3040-\u30ff\u4e00-\u9fff\u3000-\u303f\uff01-\uff5e]", r"[\u3040-\u30ff]"),
                  ("cp949", r"[\uac00-\ud7a3\u3000-\u303f]", r"[\uc774\ub2e4\ub294\uc744\uc5d0\uac00\uc758\uace0\ud558\uc740\uc9c0\uadf8\uc0ac]"),
                  ("gb18030", r"[\u4e00-\u9fff\u3000-\u303f\uff01-\uff5e\u2010-\u2026]", r"[\u7684\u4e00\u662f\u4e86\u4e0d\u5728\u6709\u4eba\u8fd9\u6211\u4ed6\u4f60]"),
                  ("big5", r"[\u4e00-\u9fff\u3000-\u303f\uff01-\uff5e\u2010-\u2026]", r"[\u7684\u4e00\u662f\u4e86\u4e0d\u5728\u6709\u4eba\u9019\u6211\u4ed6\u4f60]"),
                  ("cp1251", r"[\u0410-\u044f\u0401\u0451]", r"[\u043e\u0435\u0430\u0438\u043d\u0442]"))


def _other_encoding(data: bytes) -> str | None:
    """A text file that is not UTF-8: the encoding whose letters make sense.
    None when nothing fits clearly (then Western, as before)."""
    sample = data[:200_000]
    best: tuple[float, str] | None = None
    high = sum(1 for b in sample if b >= 0x80)
    if high < 8:
        return None
    for name, letters, common in _OLD_ENCODINGS:
        text = sample.decode(name, errors="replace")
        foreign = [c for c in text if ord(c) >= 0x80]
        if not foreign or text.count("\ufffd") > max(1, len(foreign) * 0.002):
            continue
        t = "".join(foreign)
        good = len(re.findall(letters, t)) / len(t)
        usual = len(re.findall(common, t)) / len(t)
        if name == "cp1251":  # single bytes fit any file: only running Russian text counts
            if high < len(sample) * 0.4 or usual < 0.35 or re.search(r"[\u0430-\u044f][\u0410-\u042f]{2}[\u0430-\u044f]", t):
                continue
        need = 0.25 if name in ("cp932", "euc_jp", "cp1251") else 0.03 if name != "cp949" else 0.06
        if good > 0.9 and usual > need and (best is None or good + usual / need / 10 > best[0]):
            best = (good + usual / need / 10, name)
    return data.decode(best[1], errors="replace") if best else None


def decode_text_file(data: bytes) -> str:
    """A .txt web novel: UTF-8/UTF-16 (BOM) text only; binary is refused."""
    plain16 = _utf16_without_mark(data)
    if data.startswith(b"\xff\xfe") or data.startswith(b"\xfe\xff"):
        text = data.decode("utf-16", errors="replace")
    elif plain16:
        text = plain16
    else:
        if b"\x00" in data[:4096]:
            raise BookError("Not a text file (it contains binary data).")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = _other_encoding(data) or _decode(data)
    ctrl = sum(1 for ch in text[:20000] if ord(ch) < 32 and ch not in "\n\r\t\f")
    if ctrl > 20:
        raise BookError("Not a text file (it contains binary data).")
    return text


def store_book(parsed: dict[str, Any], source: bytes, fmt: str, filename: str) -> tuple[dict[str, Any], bool]:
    """Store a parsed book (any adapter). Same content -> same book (no copy)."""
    book_id = hashlib.sha256(b"\x00" + fmt.encode() + b"\x00" + source).hexdigest()[:32]
    d = BOOKS_DIR / book_id
    with _lock:
        existing = _read_json(d / "book.json", None)
        if existing and existing.get("parser_version") == BOOK_PARSER_VERSION:
            return existing, False
        book = {"book_id": book_id, "format": fmt, "filename": filename, "parser_version": BOOK_PARSER_VERSION,
                "imported_at": _now(), **parsed}
        d.mkdir(parents=True, exist_ok=True)
        (d / f"source.{fmt}").write_bytes(source)
        _write_json(d / "book.json", book)
    return book, True


MAX_TEXT_CHARS = 20_000_000
_HEADING = re.compile(r"^\s*(?:chapter|ch\.|episode|prologue|epilogue|第\s*[0-9一二三四五六七八九十百千]+\s*[章話话回]|"
                      r"제\s*\d+\s*[화장]|अध्याय)\b.*$|^\s*第\s*[0-9一二三四五六七八九十百千]+\s*[章話话回].*$",
                      re.IGNORECASE)


#: "Chapter One ........ 12" in a printed table of contents is not where the chapter begins.
_CONTENTS_LINE = re.compile(r"(?:(?:\s?[.\u2026\u00b7]){4,}|\t)\s*\d{1,4}\s*$")


def guess_language(text: str) -> str:
    """Script-based guess (no network): hi, ja, ko, zh, es or en."""
    sample = text[:20000]
    counts = {"hi": len(re.findall(r"[ऀ-ॿ]", sample)),
              "ja": len(re.findall(r"[぀-ヿ]", sample)),
              "ko": len(re.findall(r"[가-힯]", sample)),
              "zh": len(re.findall(r"[一-鿿]", sample))}
    letters = max(1, len(re.findall(r"[^\W\d_]", sample)))
    if counts["ja"] > letters * 0.05:
        return "ja"  # kana means Japanese even with many kanji
    best = max(counts, key=lambda k: counts[k])
    if counts[best] > letters * 0.2:
        return best
    from .content_classifier import is_spanish

    return "es" if is_spanish(sample) else "en"


LONG_SECTION = 3000


def _cut_long(chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A long text without chapter lines in parts a page can show quickly."""
    out: list[dict[str, Any]] = []
    for c in chapters:
        ps = c["paragraphs"]
        if len(ps) <= LONG_SECTION:
            out.append(c)
            continue
        for k in range(0, len(ps), LONG_SECTION // 2):
            out.append({"title": c["title"] if not k else f"{c['title'][:180]} ({k // (LONG_SECTION // 2) + 1})",
                        "paragraphs": ps[k:k + LONG_SECTION // 2]})
    return out


def parse_text(text: str, title: str = "", *, marked: bool = False) -> dict[str, Any]:
    """Pasted text -> book: sections start at chapter-style heading lines;
    paragraphs are separated by blank lines (or single lines if there are none)."""
    text = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) < 1:
        raise BookError("There is no text to import.")
    if len(text) > MAX_TEXT_CHARS:
        raise BookError("The text is longer than 20 million characters.")
    lines = text.split("\n")
    blocks_mode = "\n\n" in text
    chapters: list[dict[str, Any]] = []
    cur_title, cur_paras, buf = "", [], []

    def flush_para() -> None:
        p = re.sub(r"\s+", " ", " ".join(buf)).strip()
        buf.clear()
        if p:
            cur_paras.append(p)

    def flush_chapter() -> None:
        nonlocal cur_paras
        flush_para()
        if cur_paras:
            chapters.append({"title": cur_title or f"Section {len(chapters) + 1}", "paragraphs": cur_paras})
        cur_paras = []

    for line in lines:
        if marked:  # the file itself says where its chapters begin
            if line.startswith(_CUT):
                flush_para()
                if cur_paras or cur_title:
                    if not cur_paras:  # a part title with nothing under it is text, not lost
                        cur_paras.append(cur_title)
                        cur_title = ""
                    flush_chapter()
                cur_title = line.strip(_CUT).strip()
                continue
            line = line.strip(_ALONE)
        elif _HEADING.match(line) and len(line.strip()) <= 200 and not _CONTENTS_LINE.search(line):
            flush_chapter()
            cur_title = line.strip()
            continue
        if not line.strip():
            flush_para()
        elif blocks_mode:
            buf.append(line)
        else:
            buf.append(line)
            flush_para()
    flush_chapter()
    if not chapters:
        raise BookError("There is no readable text to import.")
    chapters = _cut_long(chapters)
    first = next((ln.strip() for ln in lines if ln.strip()), "")
    return {"title": (title or "").strip()[:200] or first[:80] or "Pasted text",
            "author": "", "language": guess_language(text), "chapters": chapters}


class _PastedHtml(HTMLParser):
    """Blocks of pasted web HTML in document order: ("h", level, text) and
    ("p", 0, text). Scripts, styles and hidden template content are dropped;
    nothing is fetched or executed — this only reads the markup as text."""

    _BLOCK = {"p", "div", "li", "blockquote", "pre", "section", "article", "tr", "dd", "dt", "figcaption"}
    _SKIP = {"script", "style", "noscript", "template", "head", "title", "svg", "button", "nav", "form"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[tuple[str, int, str]] = []
        self._buf: list[str] = []
        self._heading = 0
        self._skip = 0

    def _flush(self) -> None:
        t = re.sub(r"[ \t\f\v\u00a0\u200b]+", " ", "".join(self._buf)).strip()
        self._buf.clear()
        if t:
            for part in (x.strip() for x in t.split("\n")) if not self._heading else [re.sub(r"\s+", " ", t)]:
                if part:
                    self.blocks.append(("h", self._heading, part) if self._heading else ("p", 0, part))

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in self._SKIP:
            self._skip += 1
        elif self._skip:
            return
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush()
            self._heading = int(tag[1])
        elif tag in self._BLOCK:
            self._flush()
        elif tag == "br":
            self._buf.append("\n")

    def handle_startendtag(self, tag: str, attrs: Any) -> None:
        if tag == "br" and not self._skip:
            self._buf.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self._SKIP:
            self._skip = max(0, self._skip - 1)
        elif self._skip:
            return
        elif tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            self._flush()
            self._heading = 0
        elif tag in self._BLOCK:
            self._flush()

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self._buf.append(data)


def parse_html(html: str, title: str = "") -> dict[str, Any] | None:
    """Pasted web HTML -> book with its own paragraphs and chapters, or None
    when the HTML carries no usable structure (the plain text is used then).

    Chapters split at the highest heading level that occurs at least twice;
    a single heading above it is the title. Chapter-style text lines
    ("Chapter 3", "第3章") also split, exactly as for plain text."""
    if not html or len(html) > MAX_TEXT_CHARS * 2:
        return None
    ps = _PastedHtml()
    try:
        ps.feed(html)
        ps.close()
    except Exception:  # noqa: BLE001 - odd markup: fall back to plain text
        return None
    ps._flush()  # noqa: SLF001
    blocks = ps.blocks
    if not blocks or sum(1 for b in blocks if b[0] == "p") == 0:
        return None
    levels = sorted({lv for k, lv, _ in blocks if k == "h"})
    split = next((lv for lv in levels if sum(1 for k, x, _ in blocks if k == "h" and x == lv) >= 2), None)
    doc_title = ""
    first_h = next((b for b in blocks if b[0] == "h"), None)
    if first_h and (split is None or first_h[1] < split):
        doc_title = first_h[2]
    chapters: list[dict[str, Any]] = []
    cur_title, cur = "", []

    def flush() -> None:
        nonlocal cur
        if cur:
            chapters.append({"title": cur_title or f"Section {len(chapters) + 1}", "paragraphs": cur})
        cur = []

    for kind, lv, text in blocks:
        if kind == "h" and (lv == split or _HEADING.match(text)) and len(text) <= 200:
            flush()
            cur_title = text
        elif kind == "h" and text == doc_title:
            continue
        elif kind == "p" and _HEADING.match(text) and len(text) <= 200:
            flush()
            cur_title = text
        else:
            cur.append(text)
    flush()
    if not chapters:
        return None
    joined = "\n".join(p for c in chapters for p in c["paragraphs"])
    return {"title": (title or "").strip()[:200] or doc_title[:200] or chapters[0]["paragraphs"][0][:80],
            "author": "", "language": guess_language(joined), "chapters": chapters, "structure": "html"}


# ---------------------------------------------------------------------------
# Storage (data/books/<id>/)
# ---------------------------------------------------------------------------

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _book_dir(book_id: str) -> Path:
    if not _BOOK_ID.match(book_id or ""):
        raise HTTPException(status_code=404, detail="Book not found")
    return BOOKS_DIR / book_id


def _write_json(path: Path, value: Any) -> None:
    # Unique temp file, flushed, swapped in; same-file reads/writes serialised
    # and brief Windows "file in use" collisions retried (safe_io).
    try:
        book = BOOKS_DIR / path.relative_to(BOOKS_DIR).parts[0]
    except ValueError:
        book = None
    if book is not None and path.name != "book.json" and not book.is_dir():  # (book.json makes a new book)
        return  # deleted while this was being made (a translation on its way): the folder must not come back
    safe_io.write_json(path, value)


def _read_json(path: Path, default: Any) -> Any:
    try:
        return safe_io.read_json(path, default)
    except (OSError, ValueError):
        return default


def store_epub(data: bytes, filename: str) -> tuple[dict[str, Any], bool]:
    """Parse and save; returns (summary, created). Same bytes -> same book."""
    book_id = hashlib.sha256(data).hexdigest()[:32]
    d = BOOKS_DIR / book_id
    with _lock:
        existing = _read_json(d / "book.json", None)
        if existing and existing.get("parser_version") == BOOK_PARSER_VERSION:
            return _summary(existing), False
        parsed = parse_epub(data)  # raises BookError before anything is written
        d.mkdir(parents=True, exist_ok=True)
        (d / "source.epub").write_bytes(data)
        book = {"book_id": book_id, "format": "epub", "filename": Path(filename or "book.epub").name[:200],
                "parser_version": BOOK_PARSER_VERSION, "imported_at": _now(), **parsed}
        _write_json(d / "book.json", book)
        return _summary(book), True


def _summary(book: dict[str, Any]) -> dict[str, Any]:
    chapters = book.get("chapters") or []
    progress = _progress(book["book_id"], chapters)
    return {
        "book_id": book["book_id"], "title": book.get("title", ""), "author": book.get("author", ""),
        "language": book.get("language", ""), "format": book.get("format", "epub"),
        "chapter_count": len(chapters),
        "word_count": sum(len(p.split()) for c in chapters for p in c.get("paragraphs", [])),
        "imported_at": book.get("imported_at"), "progress": progress or None,
        "accessibility_only": is_accessibility_only(book),
        **_place(chapters, progress),
    }


def _progress(book_id: str, chapters: list[dict[str, Any]]) -> dict[str, Any]:
    """The saved place, or {}. A place this book does not have never opens
    somewhere else: an unknown paragraph means the start of its section."""
    p = _read_json(BOOKS_DIR / book_id / "progress.json", {})
    if not isinstance(p, dict) or type(p.get("chapter")) is not int or not 0 <= p["chapter"] < len(chapters):
        return {}
    count = len(chapters[p["chapter"]].get("paragraphs") or [])
    if type(p.get("paragraph")) is not int or not 0 <= p["paragraph"] < max(1, count):
        return {"chapter": p["chapter"], "paragraph": 0, "updated_at": p.get("updated_at")}
    return p


def _place(chapters: list[dict[str, Any]], progress: dict[str, Any]) -> dict[str, Any]:
    """How far the reader is, measured in letters, not in chapters."""
    sizes = [sum(map(len, c.get("paragraphs", []))) for c in chapters]
    c, p = progress.get("chapter"), progress.get("paragraph") or 0
    if not isinstance(c, int) or not 0 <= c < len(chapters) or not sum(sizes):
        return {"percent": None}
    done = sum(sizes[:c]) + sum(map(len, chapters[c]["paragraphs"][:p]))
    end = c == len(chapters) - 1 and p >= len(chapters[c]["paragraphs"]) - 1
    return {"percent": 100 if end else min(99, int(100 * done / sum(sizes)))}


def is_accessibility_only(book: dict[str, Any]) -> bool:
    """Text taken under a PDF's accessibility-only permission: reading and
    narration only (no copying, export, download or sending elsewhere)."""
    return book.get("text_access") == "accessibility"


# The book being read, kept parsed while its book.json is unchanged: every
# section opened or translated used to parse the WHOLE book again (~9 ms for a
# 3.6 MB novel, ~42 ms for 18 MB; measured 13 Dec 2026). One book only, and
# only files up to 16 MB: bigger books are read each time as before, so memory
# stays bounded. Keyed by modified time + size; a re-import replaces the file.
# Callers must treat the returned book as read-only (none modify it).
_LOAD_CACHE: dict[str, Any] = {}
_LOAD_CACHE_MAX_BYTES = 16 * 1024 * 1024
_load_cache_lock = threading.Lock()


def _load(book_id: str) -> dict[str, Any]:
    path = _book_dir(book_id) / "book.json"
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key is not None:
        with _load_cache_lock:
            if _LOAD_CACHE.get("key") == key:
                return _LOAD_CACHE["book"]
    book = _read_json(path, None)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    if key is not None and key[2] <= _LOAD_CACHE_MAX_BYTES:
        with _load_cache_lock:
            _LOAD_CACHE.clear()
            _LOAD_CACHE.update(key=key, book=book)
    return book


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

router = APIRouter()


@router.post("/api/books/import", status_code=201)
async def import_book(file: UploadFile = File(...)) -> dict[str, Any]:
    name = (file.filename or "").lower()
    if not name.endswith(".epub"):
        raise HTTPException(status_code=415, detail="Books Reader imports EPUB files (.epub). "
                                                    "PDF books open in the PDF reader; manga in the Library.")
    data = await file.read(MAX_EPUB_BYTES + 1)
    if len(data) > MAX_EPUB_BYTES:
        raise HTTPException(status_code=413, detail=f"File exceeds maximum size of {MAX_EPUB_BYTES} bytes")
    try:
        # Off the event loop: parsing a large EPUB took seconds and froze the server.
        summary, created = await asyncio.to_thread(store_epub, data, file.filename or "book.epub")
    except BookError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {**summary, "created": created}


@router.post("/api/books/import-text", status_code=201)
def import_text(text: str = Body(..., embed=True), title: str = Body("", embed=True),
                html: str = Body("", embed=True)) -> dict[str, Any]:
    """Pasted text (e.g. a web-novel chapter) as a book. Local only. When the
    clipboard also held HTML, its headings and paragraphs are kept."""
    try:
        parsed = parse_html(html, title) or parse_text(text, title)
    except BookError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    data = json.dumps([parsed["title"], text], ensure_ascii=False).encode("utf-8")
    book_id = hashlib.sha256(data).hexdigest()[:32]
    d = BOOKS_DIR / book_id
    with _lock:
        existing = _read_json(d / "book.json", None)
        if existing:
            return {**_summary(existing), "created": False}
        book = {"book_id": book_id, "format": "text", "filename": "", "parser_version": BOOK_PARSER_VERSION,
                "imported_at": _now(), **parsed}
        d.mkdir(parents=True, exist_ok=True)
        (d / "source.txt").write_text(text, encoding="utf-8")
        _write_json(d / "book.json", book)
    return {**_summary(book), "created": True}


@router.get("/api/books")
def list_books() -> dict[str, Any]:
    out = []
    if BOOKS_DIR.is_dir():
        for d in BOOKS_DIR.iterdir():
            book = _read_json(d / "book.json", None) if _BOOK_ID.match(d.name) else None
            if book:
                out.append(_summary(book))
    out.sort(key=lambda b: (b.get("progress") or {}).get("updated_at") or b.get("imported_at") or "", reverse=True)
    return {"books": out}


@router.get("/api/books/{book_id}")
def get_book(book_id: str) -> dict[str, Any]:
    book = _load(book_id)
    return {**_summary(book), "chapters": [
        {"index": i, "title": c["title"], "paragraph_count": len(c["paragraphs"]),
         "chars": sum(map(len, c["paragraphs"]))}
        for i, c in enumerate(book.get("chapters") or [])]}


@router.delete("/api/books/{book_id}")
def delete_book(book_id: str) -> dict[str, Any]:
    """Moved to Recently deleted (backend/trash.py), never erased here."""
    from . import trash

    _load(book_id)  # 404 when there is no such book
    try:
        return trash.move_book_to_trash(book_id)
    except trash.TrashError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.get("/api/books/{book_id}/chapters/{index}")
def get_chapter(book_id: str, index: int) -> dict[str, Any]:
    chapters = _load(book_id).get("chapters") or []
    if not 0 <= index < len(chapters):
        raise HTTPException(status_code=404, detail="Chapter not found")
    return {"index": index, "title": chapters[index]["title"], "paragraphs": chapters[index]["paragraphs"],
            "chapter_count": len(chapters)}


class PageTop(BaseModel):
    paragraph: int = Field(ge=0)
    at: int = Field(ge=0)
    of: int = Field(ge=0)
    page: int | None = Field(None, ge=0)  # PDF pages: the page, and how far down (at/of)


@router.put("/api/books/{book_id}/progress")
def save_progress(book_id: str, chapter: int = Body(...), paragraph: int = Body(0),
                  offset: int | None = Body(None, ge=0, le=10_000_000), check: str | None = Body(None, max_length=40),
                  view: PageTop | None = Body(None), client_ts: float | None = Body(None, allow_inf_nan=False)) -> dict[str, Any]:
    """The reading place. ``offset``: how far the paragraph was heard, in the text
    ``check`` stands for; ``view``: the words at the top of the page. A place that
    is older (``client_ts``) than the saved one changes nothing."""
    chapters = _load(book_id).get("chapters") or []
    if not 0 <= chapter < len(chapters):
        raise HTTPException(status_code=422, detail="Chapter out of range")
    paragraph = max(0, min(int(paragraph), len(chapters[chapter]["paragraphs"]) - 1))
    now = time.time() * 1000
    # A clock that runs ahead must not lock out every later place.
    ts = min(client_ts, now) if client_ts is not None else now
    progress: dict[str, Any] = {"chapter": chapter, "paragraph": paragraph, "updated_at": _now(), "client_ts": ts}
    if offset and check:
        progress.update(offset=offset, check=check)
    if view is not None and view.paragraph < len(chapters[chapter]["paragraphs"]):
        progress["view"] = view.model_dump(exclude_none=True)
    with _lock:
        have = _progress(book_id, chapters)
        if type(have.get("client_ts")) in (int, float) and ts < have["client_ts"] <= now:
            return have
        _write_json(_book_dir(book_id) / "progress.json", progress)
    return progress
