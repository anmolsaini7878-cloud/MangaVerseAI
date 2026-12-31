"""The visual side of the Books Reader: original layout, contents, search, covers.

``book.json`` (chapters and paragraphs) stays what narration, progress, marks
and translations count by. This module only shows those same paragraphs the way
the book's own file lays them out:

- EPUB: from its own ``source.epub``;
- DOCX, DOC, ODT, RTF, HTML, Markdown, FB2, MOBI, AZW3: from ``content.zip``,
  written once at import;
- PDF: its real pages as pictures, with the place of every paragraph on them;
- plain text: nothing to add, the reader shows the paragraphs.

What is needed to find things (``view.json``) is made on first opening, so
books imported before this existed work without importing them again. If the
layout ever counts paragraphs differently from ``book.json``, the plain text is
shown instead: never a page whose words are not the ones read aloud.
"""
from __future__ import annotations

import hashlib
import io
import json
import logging
import posixpath
import re
import threading
import unicodedata
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import quote, unquote
from xml.etree import ElementTree as ET

from fastapi import APIRouter, HTTPException, Query, Response

from . import book_tree as bt
from . import books
from .books import BookError, _decode, _local, _safe_name
from .config import is_real_image

logger = logging.getLogger(__name__)
router = APIRouter()
VIEW_VERSION = 1
SECTION_MAX = 600           # paragraphs; a longer run without headings is cut between two blocks
MAX_ASSET = 50 * 1024 * 1024
_FONT = (b"OTTO", b"\x00\x01\x00\x00", b"true", b"wOFF", b"wOF2")
_building: dict[str, threading.Lock] = {}
_building_lock = threading.Lock()


# --------------------------------------------------------- other formats -> zip
_HEAD = re.compile(r"h([1-6])$")


def _divide(b: bt.TreeBuilder) -> list[tuple[list[Any], str | None]]:
    """The blocks of a long document as sections, cut at its own headings:
    the highest level that occurs at least twice."""
    levels: dict[int, int] = {}

    def size(n: Any) -> int:
        if not isinstance(n, bt._N):  # noqa: SLF001
            return 0
        return sum(size(c) for c in n.c) or 1

    def heads(n: Any) -> int:
        k = 0
        for c in n.c:
            if isinstance(c, bt._N):  # noqa: SLF001
                m = _HEAD.match(c.t)
                if m:
                    levels[int(m[1])] = levels.get(int(m[1]), 0) + 1
                    k += 1
                k += heads(c)
        return k

    heads(b.root)
    split = next((lv for lv in sorted(levels) if levels[lv] >= 2), None)
    while split and split < max(levels) and sum(k for lv, k in levels.items() if lv <= split) * 150 < size(b.root):
        split = min(lv for lv in levels if lv > split)  # parts that hold many chapters

    def flat(n: Any) -> list[Any]:
        """Wrappers around headings are opened; everything else stays whole."""
        out: list[Any] = []
        for c in n.c:
            if isinstance(c, bt._N) and c.t in ("div", "section", "article", "body") and any(  # noqa: SLF001
                    split and k <= split for k in _levels_in(c)):
                if c.a.get("id"):
                    out.append(bt._N("a", {"id": c.a["id"]}))  # noqa: SLF001
                out += flat(c)
            else:
                out.append(c)
        return out

    def _levels_in(n: Any) -> set[int]:
        found = set()
        for c in n.c:
            if isinstance(c, bt._N):  # noqa: SLF001
                m = _HEAD.match(c.t)
                if m:
                    found.add(int(m[1]))
                found |= _levels_in(c)
        return found

    parts: list[list[Any]] = [[]]
    n = 0
    for c in flat(b.root):
        m = _HEAD.match(c.t) if isinstance(c, bt._N) else None  # noqa: SLF001
        if (m and split and int(m[1]) <= split or n >= SECTION_MAX) and any(
                isinstance(x, bt._N) and x.t != "a" for x in parts[-1]):  # noqa: SLF001
            carry = []
            while parts[-1] and isinstance(parts[-1][-1], bt._N) and parts[-1][-1].t == "a" and not parts[-1][-1].c:  # noqa: SLF001
                carry.insert(0, parts[-1].pop())  # an anchor just before a heading belongs to it
            parts.append(carry)
            n = 0
        parts[-1].append(c)
        n += size(c)
    return [(p, None) for p in _notes_home(parts)]


def _notes_home(parts: list[list[Any]]) -> list[list[Any]]:
    """Word processors keep all footnotes together; each one belongs to the
    section that refers to it, and is read after that section."""
    node = bt._N  # noqa: SLF001
    notes: dict[str, Any] = {}

    def take(nodes: list[Any]) -> None:
        for c in list(nodes):
            if isinstance(c, node):
                if c.a.get("id") and set(c.a.get("kinds", "").split()) & {"footnote", "endnote", "rearnote"}:
                    notes[c.a["id"]] = c
                    nodes.remove(c)
                else:
                    take(c.c)

    def refs(nodes: list[Any]) -> Any:
        for c in nodes:
            if isinstance(c, node):
                if c.a.get("raw", "").startswith("#"):
                    yield "b-" + c.a["raw"][1:]
                yield from refs(c.c)

    for p in parts:
        take(p)
    for p in parts:
        p += [notes.pop(r) for r in list(refs(p)) if r in notes]
    parts[-1] += notes.values()  # nobody refers to them: kept at the end
    return parts


def _attr(v: Any) -> str:
    return str(v).replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def _write(nodes: list[Any]) -> str:
    """Tree -> HTML again (only what the tree allows), for storing a section."""
    out: list[str] = []
    kebab = lambda k: re.sub(r"[A-Z]", lambda m: "-" + m[0].lower(), k)  # noqa: E731
    for n in nodes:
        if isinstance(n, bt._T):  # noqa: SLF001
            out.append(n.s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))
            continue
        a = []
        for k, v in n.a.items():
            if k == "class":
                a.append(f'class="{_attr(" ".join(c[3:] if c.startswith("bk-") else c for c in v.split()))}"')
            elif k == "id":
                a.append(f'id="{_attr(v[2:])}"')
            elif k == "raw":
                a.append(f'href="{_attr(v)}"')
            elif k == "style":
                css = ";".join(f"{kebab(x)}:{y}" for x, y in {**v, **n.a.get("colour", {})}.items())
                a.append(f'style="{_attr(css)}"')
            elif k == "colour" and "style" not in n.a:
                a.append(f'style="{_attr(";".join(f"{kebab(x)}:{y}" for x, y in v.items()))}"')
            elif k == "kinds":
                a.append(f'epub:type="{_attr(v)}"')
            elif k != "colour":
                a.append(f'{k}="{_attr(v)}"')
        head = f"<{n.t}{' ' if a else ''}{' '.join(a)}"
        if n.t in ("br", "hr", "img", "wbr"):
            out.append(head + "/>")
        else:
            out.append(f"{head}>{_write(n.c)}</{n.t}>")
    return "".join(out)


class _Keep(bt.TreeBuilder):
    """Keeps what storing needs besides the page: note marks and raw links."""

    def _attrs(self, name: str, tag: str, a: dict[str, str]) -> dict[str, Any]:
        out = super()._attrs(name, tag, a)
        kinds = self._semantics(a.items()) & {"noteref", "footnote", "endnote", "rearnote"}
        if kinds:
            out["kinds"] = " ".join(sorted(kinds))
        if "mv-mute" in a.get("class", "").split():
            out["class"] = " ".join([*out.get("class", "").split(), "mv-mute"]).strip()
        if name == "a" and a.get("href"):
            out["raw"] = a["href"]
        return out


def store_document(data: bytes, filename: str) -> tuple[dict[str, Any], bool, str]:
    """Any of the document formats -> a book. (book, created, format)"""
    from . import book_formats as bf

    try:
        fmt, doc = bf.parse(data, filename)
    except BookError:
        raise
    except Exception as e:  # noqa: BLE001 - a broken file is said to be broken, never half a book
        logger.warning("book file not readable: %s", e.__class__.__name__)
        raise BookError("This file is damaged and cannot be read completely, so nothing was imported.") from e
    book_id = hashlib.sha256(b"\x00" + fmt.encode() + b"\x00" + data).hexdigest()[:32]
    old = books._read_json(books.BOOKS_DIR / book_id / "book.json", None)  # noqa: SLF001
    if old:
        return old, False, fmt
    parsed, files, view = pack(doc, Path(filename or "").stem)
    d = books.BOOKS_DIR / book_id
    d.mkdir(parents=True, exist_ok=True)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, blob in files.items():
            text = name.endswith((".html", ".css", ".svg"))
            z.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), blob, zipfile.ZIP_DEFLATED if text else zipfile.ZIP_STORED)
    tmp = d / "content.tmp"
    tmp.write_bytes(buf.getvalue())
    tmp.replace(d / "content.zip")
    _save_cover(d, view, files.get(view.pop("cover_name", ""), b""))
    books._write_json(d / "view.json", view)  # noqa: SLF001
    book, created = books.store_book(parsed, data, fmt, Path(filename or f"book.{fmt}").name[:200])
    return book, created, fmt


def pack(doc: Any, stem: str) -> tuple[dict[str, Any], dict[str, bytes], dict[str, Any]]:
    """(book.json fields, files of content.zip, view.json) of a parsed document."""
    asset = lambda ref: ref if ref in doc.assets else None  # noqa: E731
    pages: list[str] = []
    where: dict[int, list[int]] = {}   # the document's own section -> pages
    single = len(doc.sections) == 1
    css = [doc.css] if doc.css else []
    for i, s in enumerate(doc.sections):
        b = bt.read(s, asset=asset) if not single else _Keep(asset=asset)
        if single:
            b.feed(s)
            b.close()
            parts = [_write(p) for p, _t in _divide(b)]
        else:
            parts = [s]
        css += [t for k, t in b.sheets if k == "css" and t not in css]
        where[i] = list(range(len(pages), len(pages) + len(parts)))
        pages += parts
    chapters: list[dict[str, Any]] = []
    docs: list[list[str]] = []
    titled: list[bool] = []
    waiting: list[str] = []
    files: dict[str, bytes] = {}
    ids: dict[str, int] = {}
    for i, page in enumerate(pages):
        name = f"s{i + 1:04d}.html"
        b = bt.read(page, asset=asset)
        paragraphs = [*b.paragraphs[bt.cut_title(b.paragraphs, bt.title_of(b, 0)):], *(f"Note: {n}" for n in b.notes)]
        if not paragraphs and not b.pictures and not b.headings:
            continue
        files[name] = page.encode("utf-8")
        waiting.append(name)
        if paragraphs:
            chapters.append({"title": bt.title_of(b, len(chapters) + 1)[:300], "paragraphs": paragraphs})
            docs.append(waiting)
            titled.append(bool(b.headings))
            waiting = []
        for x in re.findall(r'\bid="([^"]+)"', page):
            ids.setdefault(x, i)
    def link(m: re.Match[str], own: int) -> str:
        """An address inside the document -> the stored page it is on."""
        page = ids.get(m[2])
        if page is None and m[1]:
            page = (where.get(int(m[1])) or [None])[0]
        return m[0] if page is None or page == own and not m[1] else f'href="s{page + 1:04d}.html#{m[2]}"'

    for i, page in enumerate(pages):
        if f"s{i + 1:04d}.html" in files:
            files[f"s{i + 1:04d}.html"] = re.sub(r'\bhref="(\d*)#([^"]*)"', lambda m, i=i: link(m, i), page).encode("utf-8")
    if not chapters:
        raise BookError("There is no readable text in this file"
                        + (" (only pictures)." if doc.assets else "."))
    if len(chapters) > books.MAX_CHAPTERS:
        raise BookError(f"Not a supported book: more than {books.MAX_CHAPTERS} chapters.")
    docs[-1] += waiting
    files.update(doc.assets)
    if css:
        files["style.css"] = "\n".join(css).encode("utf-8")
    at = {n: c for c, names in enumerate(docs) for n in names}
    toc = []
    for title, depth, ref in doc.toc:
        sec, _, frag = ref.partition("#")
        page = ids.get(frag) if not sec or single else (where.get(int(sec)) or [None])[0]
        c = at.get(f"s{page + 1:04d}.html") if page is not None else None
        if c is not None and title:
            toc.append({"title": title[:300], "depth": min(6, depth), "chapter": c, **({"id": "b-" + frag} if frag else {})})
    sample = "\n".join(p for c in chapters[:40] for p in c["paragraphs"][:40])
    first = next((c["title"] for c in chapters if not re.fullmatch(r"Section \d+", c["title"])), "")
    parsed = {"title": (doc.title or (first if single else "") or stem or "Untitled book")[:300], "author": doc.author[:300],
              "language": (doc.language or books.guess_language(sample))[:20], "chapters": chapters}
    view = {"v": VIEW_VERSION, "kind": "content", "docs": docs, "titled": titled, "toc": toc or _plain_toc(chapters), "limits": doc.limits,
            "cover_name": doc.cover or ""}
    return parsed, files, view


def _plain_toc(chapters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"title": c["title"], "depth": 0, "chapter": i} for i, c in enumerate(chapters)]


# ------------------------------------------------------------------- view.json
def _save_cover(d: Path, view: dict[str, Any], raw: bytes) -> None:
    """A small picture for the book list; without one nothing is invented."""
    view["cover"] = False
    if not raw or len(raw) > MAX_ASSET:
        return
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as im:
            if im.width * im.height > 80_000_000 or min(im.size) < 40:
                return
            im.draft("RGB", (800, 800))
            pic = im.convert("RGB")
            pic.thumbnail((400, 600))
            pic.save(d / "cover.jpg", "JPEG", quality=85)
        view["cover"] = True
    except Exception as e:  # noqa: BLE001 - a book without a cover picture is still a book
        logger.info("no cover made: %s", e.__class__.__name__)


def view_of(book_id: str) -> dict[str, Any]:
    """The book's view.json; made once, also for books imported long ago."""
    d = books._book_dir(book_id)  # noqa: SLF001
    path = d / "view.json"
    v = books._read_json(path, None)  # noqa: SLF001
    if v and v.get("v") == VIEW_VERSION:
        return v
    book = books._load(book_id)  # noqa: SLF001
    with _building_lock:
        lock = _building.setdefault(book_id, threading.Lock())
    with lock:
        v = books._read_json(path, None)  # noqa: SLF001
        if v and v.get("v") == VIEW_VERSION:
            return v
        chapters = book.get("chapters") or []
        plain = {"v": VIEW_VERSION, "kind": "text", "toc": _plain_toc(chapters), "limits": [], "cover": False}
        fmt = book.get("format")
        try:
            v = _epub_view(d, chapters) if fmt == "epub" else _pdf_view(d, chapters) if fmt == "pdf" else plain
        except Exception as e:  # noqa: BLE001 - the text itself is safe in book.json
            logger.warning("book layout not available (%s): %s", fmt, e.__class__.__name__)
            v = {**plain, "limits": ["The original layout of this book could not be opened; its text is shown."]}
        books._write_json(path, v)  # noqa: SLF001
        return v


class _Nav(HTMLParser):
    """The contents list of an EPUB 3 (nav.xhtml)."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.items: list[tuple[str, int, str]] = []
        self._nav = 0
        self._ol = 0
        self._a: list[str] | None = None
        self._href = ""

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        a = {k: v or "" for k, v in attrs}
        if tag == "nav":
            self._nav = 1 if "toc" in a.get("epub:type", "toc").split() else 0
        elif self._nav and tag == "ol":
            self._ol += 1
        elif self._nav and tag == "a":
            self._a, self._href = [], a.get("href", "")

    def handle_endtag(self, tag: str) -> None:
        if tag == "nav":
            self._nav = 0
        elif tag == "ol":
            self._ol = max(0, self._ol - 1)
        elif tag == "a" and self._a is not None:
            t = re.sub(r"\s+", " ", "".join(self._a)).strip()
            if t:
                self.items.append((t, max(0, self._ol - 1), self._href))
            self._a = None

    def handle_data(self, data: str) -> None:
        if self._a is not None:
            self._a.append(data)


def _ncx(root: ET.Element) -> list[tuple[str, int, str]]:
    out: list[tuple[str, int, str]] = []

    def walk(el: ET.Element, depth: int) -> None:
        for p in el:
            if _local(p.tag) != "navPoint":
                continue
            label = next((" ".join("".join(x.itertext()).split()) for x in p if _local(x.tag) == "navLabel"), "")
            src = next((x.get("src", "") for x in p if _local(x.tag) == "content"), "")
            if label and src:
                out.append((label, depth, src))
            if depth < 6:
                walk(p, depth + 1)

    for m in root.iter():
        if _local(m.tag) == "navMap":
            walk(m, 0)
    return out


def _epub_view(d: Path, chapters: list[dict[str, Any]]) -> dict[str, Any]:
    ep = books._open_epub((d / "source.epub").read_bytes())  # noqa: SLF001
    docs: list[list[str]] = []
    titled: list[bool] = []
    waiting: list[str] = []
    for href in books._spine_docs(ep):  # noqa: SLF001
        ex = books._TextExtractor()  # noqa: SLF001
        try:
            ex.feed(_decode(ep.z.read(href)))
            ex.close()
        except Exception:  # noqa: BLE001 - as at import
            continue
        title = bt.title_of(ex, 0)
        waiting.append(href)
        if len(ex.paragraphs) - bt.cut_title(ex.paragraphs, title) + len(ex.notes):
            docs.append(waiting)
            titled.append(bool(ex.headings))
            waiting = []
    if not docs or len(docs) != len(chapters):
        raise BookError("layout and text differ")
    docs[-1] += waiting
    at = {h: c for c, names in enumerate(docs) for h in names}
    items: list[tuple[str, int, str]] = []
    base = ""
    nav = next((h for h, _m, p in ep.manifest.values() if "nav" in p.split()), None)
    if nav and nav in ep.names:
        n = _Nav()
        n.feed(_decode(ep.z.read(nav)))
        items, base = n.items, nav
    if not items:
        ncx = next((h for h, m, _p in ep.manifest.values() if m == "application/x-dtbncx+xml" or h.endswith(".ncx")), None)
        if ncx and ncx in ep.names:
            raw = ep.z.read(ncx)
            if b"<!ENTITY" not in raw:
                try:
                    items, base = _ncx(ET.fromstring(raw)), ncx
                except ET.ParseError:
                    pass
    toc = []
    for title, depth, ref in items[:20000]:
        c = at.get(bt.resolve(base, ref))
        if c is not None:
            frag = unquote(ref.partition("#")[2])
            toc.append({"title": title[:300], "depth": min(6, depth), "chapter": c, **({"id": "b-" + frag} if frag else {})})
    view: dict[str, Any] = {"v": VIEW_VERSION, "kind": "epub", "docs": docs, "titled": titled, "toc": toc or _plain_toc(chapters),
                            "fixed": bool(ep.fixed_layout), "limits": []}
    _save_cover(d, view, _epub_cover(ep, docs[0]))
    return view


def _epub_cover(ep: Any, first: list[str]) -> bytes:
    pick = next((h for h, m, p in ep.manifest.values() if "cover-image" in p.split()), None)
    if not pick:
        opf = ep.z.read(next(r.get("full-path") for r in books._xml(ep.z.read("META-INF/container.xml")).iter() if _local(r.tag) == "rootfile"))  # noqa: SLF001
        ident = next((el.get("content") for el in books._xml(opf).iter() if _local(el.tag) == "meta" and el.get("name") == "cover"), None)  # noqa: SLF001
        pick = ep.manifest.get(ident, (None,))[0] if ident else None
    if pick and not re.search(r"\.x?html?$", pick, re.I) and pick in ep.names and is_real_image(ep.z.read(pick)[:16]):
        return ep.z.read(pick)
    for href in first[:2]:  # else the picture of a cover page: one with a picture and next to no text
        r = books._ImageRefs()  # noqa: SLF001
        r.feed(_decode(ep.z.read(href)))
        if r.refs and r.text_chars < 60:
            name = bt.resolve(href, r.refs[0])
            if name in ep.names and is_real_image(ep.z.read(name)[:16]):
                return ep.z.read(name)
    return b""


# --------------------------------------------------------------- one chapter
def _package(d: Path) -> zipfile.ZipFile | None:
    """The book's own file. Checked when it was imported; every entry is still read with a limit."""
    for name in ("content.zip", "source.epub"):
        if (d / name).is_file():
            return zipfile.ZipFile(d / name)
    return None


def _entry(z: zipfile.ZipFile, name: str, cap: int) -> bytes | None:
    if not _safe_name(name):
        return None
    try:
        return z.read(name) if z.getinfo(name).file_size <= cap else None
    except (KeyError, zipfile.BadZipFile, RuntimeError, OSError, zipfile.zlib.error):  # type: ignore[attr-defined]
        return None


def _names(z: zipfile.ZipFile) -> tuple[set[str], dict[str, str]]:
    names = set(z.namelist())
    return names, {n.lower(): n for n in names}


def _obfuscated(z: zipfile.ZipFile, names: set[str]) -> set[str]:
    if "META-INF/encryption.xml" not in names:
        return set()
    raw = _entry(z, "META-INF/encryption.xml", 5_000_000) or b""
    return {unquote(u) for u in re.findall(r'CipherReference[^>]*URI="([^"]+)"', raw.decode("utf-8", "replace"))}


@router.get("/api/books/{book_id}/view/{index}")
def chapter_view(book_id: str, index: int) -> dict[str, Any]:
    chapters = books._load(book_id).get("chapters") or []  # noqa: SLF001
    if not 0 <= index < len(chapters):
        raise HTTPException(status_code=404, detail="Chapter not found")
    v = view_of(book_id)
    if v["kind"] not in ("epub", "content"):
        return {"kind": v["kind"], "pages": [], "css": "", "colours": ""}
    d = books._book_dir(book_id)  # noqa: SLF001
    try:
        with _package(d) as z:  # type: ignore[union-attr]
            return _render(book_id, z, v, index, len(chapters[index]["paragraphs"]))
    except (OSError, zipfile.BadZipFile, AttributeError) as e:
        logger.warning("book page not available: %s", e.__class__.__name__)
        return {"kind": "text", "pages": [], "css": "", "colours": "", "note": "The book's own file could not be opened; its text is shown."}


def _render(book_id: str, z: zipfile.ZipFile, v: dict[str, Any], index: int, expected: int) -> dict[str, Any]:
    names, low = _names(z)
    at = {h: c for c, hs in enumerate(v["docs"]) for h in hs}
    skip = _obfuscated(z, names)
    fixed = bool(v.get("fixed"))
    url = lambda n: f"/api/books/{book_id}/asset/{quote(n)}"  # noqa: E731
    pages, sheets, count = [], [], 0
    for href in v["docs"][index]:
        raw = _entry(z, href, books.MAX_DOC_BYTES)
        if raw is None:
            continue

        def find(ref: str, base: str = href) -> str | None:
            if re.match(r"[a-z][a-z0-9+.-]*:", ref, re.I) or ref.startswith("//"):
                return None
            n = bt.resolve(base, ref)
            return n if n in names else low.get(n.lower())

        def asset(ref: str, find: Any = find) -> str | None:
            if re.match(r"data:image/(png|jpe?g|gif|webp|bmp);base64,[A-Za-z0-9+/=\s]+$", ref, re.I) and len(ref) < 8_000_000:
                return ref
            n = find(ref)
            return url(n) if n else None

        def link(ref: str, find: Any = find, href: str = href) -> dict[str, Any] | None:
            if re.match(r"(https?://|mailto:)", ref, re.I):
                return {"href": ref[:2000]}
            if re.match(r"[a-z][a-z0-9+.-]*:", ref, re.I):
                return None
            path, _, frag = ref.partition("#")
            n = find(path) if path else href
            if n in at:
                return {"to": at[n], **({"at": "b-" + unquote(frag)} if frag else {})}
            return None

        b = bt.read(_decode(raw), asset=asset, link=link, fixed=fixed)
        nodes, n = bt.finish(b, bt.title_of(b, 0))
        count += n
        own = [("link", "style.css")] if v["kind"] == "content" and "style.css" in names else []
        for kind, x in own + b.sheets:
            base = href
            if kind == "link":
                base = "style.css" if own and x == "style.css" else find(x) or ""
                raw_css = _entry(z, base, 2_000_000) if base else None
                x = _decode(raw_css) if raw_css else ""
            if x and (x, base) not in sheets:
                sheets.append((x, base))
        pages.append({"nodes": nodes, **({"size": b.viewport} if fixed and b.viewport else {})})
    if count != expected:
        logger.warning("book page not used: %d paragraphs on the page, %d in the text", count, expected)
        return {"kind": "text", "pages": [], "css": "", "colours": "",
                "note": "The original layout of this section does not match its text, so the text is shown."}
    lay, col = [], []
    for x, base in sheets:
        def load(ref: str, base: str = base) -> str | None:
            r = _entry(z, bt.resolve(base, ref), 2_000_000)
            return _decode(r) if r else None

        def font(ref: str, base: str = base) -> str | None:
            n = bt.resolve(base, ref)
            n = n if n in names else low.get(n.lower())
            return url(n) if n and n not in skip else None

        a, c = bt.stylesheet(x, ".mv-bk", fixed=fixed, load=load, font=font)
        lay.append(a)
        col.append(c)
    return {"kind": v["kind"], "pages": pages, "css": "\n".join(lay), "colours": "\n".join(col), "fixed": fixed}


_ASSET_HEADERS = {"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=31536000, immutable",
                  "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; img-src data:; sandbox"}


@router.get("/api/books/{book_id}/asset/{name:path}")
def asset_file(book_id: str, name: str) -> Response:
    """A picture or font of the book; nothing else in the file is ever served."""
    d = books._book_dir(book_id)  # noqa: SLF001
    raw = None
    if d.is_dir():
        try:
            z = _package(d)
            if z is not None:
                with z:
                    raw = _entry(z, name, MAX_ASSET)
        except (OSError, zipfile.BadZipFile):
            raw = None
    if raw is None:
        raise HTTPException(status_code=404, detail="Not in this book")
    if raw[:4] in _FONT:
        kind = {b"wOFF": "font/woff", b"wOF2": "font/woff2", b"OTTO": "font/otf"}.get(raw[:4], "font/ttf")
    elif is_real_image(raw[:16]):
        kind = ("image/jpeg" if raw[:2] == b"\xff\xd8" else "image/png" if raw[:2] == b"\x89P" else "image/gif" if raw[:2] == b"GI"
                else "image/webp" if raw[:2] == b"RI" else "image/bmp" if raw[:2] == b"BM" else "")
        if not kind:  # TIFF: no browser shows it
            from PIL import Image

            out = io.BytesIO()
            with Image.open(io.BytesIO(raw)) as im:
                im.convert("RGB").save(out, "PNG")
            raw, kind = out.getvalue(), "image/png"
    elif b"<svg" in raw[:3000].lower():
        kind = "image/svg+xml"  # shown as a picture only; opened by itself, it is sandboxed without scripts
    else:
        raise HTTPException(status_code=404, detail="Not a picture or font")
    return Response(raw, media_type=kind, headers=_ASSET_HEADERS)


@router.get("/api/books/{book_id}/cover")
def cover(book_id: str) -> Response:
    d = books._book_dir(book_id)  # noqa: SLF001
    if (d / "book.json").is_file():
        view_of(book_id)
    if not (d / "cover.jpg").is_file():
        return Response(status_code=204)
    return Response((d / "cover.jpg").read_bytes(), media_type="image/jpeg",
                    headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "private, max-age=86400"})


@router.get("/api/books/{book_id}/layout")
def layout(book_id: str) -> dict[str, Any]:
    """How this book can be shown: contents, kind of layout, PDF page sizes."""
    books._load(book_id)  # noqa: SLF001 - 404 for an unknown book
    v = view_of(book_id)
    # Which section titles are words of the book itself (read aloud before the text).
    titled = v.get("titled") or [not re.fullmatch(r"Section \d+|.* \(\d+\)", c["title"]) for c in books._load(book_id).get("chapters") or []]  # noqa: SLF001
    return {"titled": titled, **{k: v[k] for k in ("kind", "toc", "limits", "fixed", "sizes", "starts", "firsts") if k in v}}


# -------------------------------------------------------------------- search
def _pattern(q: str) -> re.Pattern[str] | None:
    words = unicodedata.normalize("NFC", q).split()
    return re.compile(r"\s+".join(re.escape(w) for w in words), re.IGNORECASE) if words else None


@router.get("/api/books/{book_id}/search")
def search(book_id: str, q: str = Query("", max_length=200), limit: int = Query(200, ge=1, le=500)) -> dict[str, Any]:
    """Every place where the words occur, in reading order. Local; no AI."""
    book = books._load(book_id)  # noqa: SLF001
    pat = _pattern(q)
    hits: list[dict[str, Any]] = []
    total = 0
    for c, ch in enumerate(book.get("chapters") or [] if pat else []):
        for p, text in enumerate([ch["title"], *ch["paragraphs"]], start=-1):
            if p == -1 and re.fullmatch(r"Section \d+", text):
                continue  # a name MangaVerse gave, not words of the book
            t = unicodedata.normalize("NFC", text)
            for m in pat.finditer(t):  # type: ignore[union-attr]
                total += 1
                if len(hits) < limit:
                    a, b = max(0, m.start() - 60), min(len(t), m.end() + 80)
                    hits.append({"chapter": c, "paragraph": max(0, p), "title": p == -1,
                                 "before": ("…" if a else "") + t[a:m.start()], "match": m[0],
                                 "after": t[m.end():b] + ("…" if b < len(t) else "")})
    return {"total": total, "hits": hits}


# ------------------------------------------------------------------------ PDF
def _squeeze(text: str) -> tuple[str, list[int]]:
    """Letters only (no spaces, no hyphens), and where each one was."""
    out, at = [], []
    for i, ch in enumerate(text):
        for x in unicodedata.normalize("NFKC", ch):
            if not x.isspace() and x not in "-\u00ad\u2010\u2011\ufffe\ufffd\x02" and x.isprintable():
                out.append(x)
                at.append(i)
    return "".join(out), at


def _spans(s: str, page: str, pos: int, n: int = 20) -> list[tuple[int, int]]:
    """Where a paragraph stands on a page: whole, or in the pieces a page end,
    a column or a footnote broke it into."""
    k = page.find(s, pos)
    if k < 0 and len(s) > n:
        k = page.find(s)
    if k >= 0:
        return [(k, k + len(s))]
    out: list[tuple[int, int]] = []
    o = 0
    while o < len(s):
        piece = s[o:o + n]
        k = page.find(piece, pos, None if len(piece) == n else pos + 60)
        if k < 0:
            o += 1 if len(piece) == n else len(s)
            continue
        j = len(piece)
        while o + j < len(s) and k + j < len(page) and s[o + j] == page[k + j]:
            j += 1
        out.append((k, k + j))
        o, pos = o + j, k + j
    return out


def _pdf(path: Path) -> Any:
    from . import pdf_engine

    if pdf_engine._pdfium is None:  # noqa: SLF001
        raise BookError("No PDF renderer on this computer.")
    return pdf_engine._pdfium.PdfDocument(str(path.resolve()))  # noqa: SLF001


def _pdf_view(d: Path, chapters: list[dict[str, Any]]) -> dict[str, Any]:
    from . import pdf_engine

    sizes: list[list[float]] = []
    pages: list[str] = []
    outline: list[tuple[str, int, int]] = []
    with pdf_engine._PDFIUM_LOCK:  # noqa: SLF001 - pdfium is not thread-safe
        doc = _pdf(d / "source.pdf")
        try:
            for i in range(len(doc)):
                page = doc[i]
                sizes.append([round(x, 1) for x in page.get_size()])
                tp = page.get_textpage()
                pages.append(_squeeze(tp.get_text_range())[0])
                tp.close()
                page.close()
            try:
                for x in doc.get_toc(max_depth=6):
                    title, at = _bookmark(x)
                    if title and at is not None:
                        outline.append((title, int(x.level), at))
            except Exception as e:  # noqa: BLE001 - a PDF without a usable outline
                logger.info("no outline: %s", e.__class__.__name__)
        finally:
            doc.close()
    starts: list[list[int]] = []
    now, found, total = 0, 0, 0
    for ch in chapters:
        row = []
        for p in ch["paragraphs"]:
            s = _squeeze(p)[0]
            total += 1
            hit = None
            for k in range(now, min(len(pages), now + 4)):
                if s[:24] and (s[:24] in pages[k] or len(s) > 60 and s[20:44] in pages[k]):
                    hit = k
                    break
            if hit is None and len(s) >= 40:  # further away: only when it is there once
                far = [k for k, t in enumerate(pages) if s[:40] in t]
                hit = far[0] if len(far) == 1 and far[0] >= now else None
            if hit is not None:
                now, found = hit, found + 1
            row.append(now)
        starts.append(row)
    firsts: list[list[int]] = []
    flat = [(k, c, p) for c, row in enumerate(starts) for p, k in enumerate(row)]
    j = 0
    for k in range(len(pages)):
        while j + 1 < len(flat) and flat[j][0] < k:
            j += 1
        firsts.append([flat[j][1], flat[j][2]] if flat else [0, 0])
    limits = []
    if total and found < total * 0.9:
        limits.append("The place of some paragraphs on the PDF pages could not be found; they are marked only in the text view.")
    named: dict[tuple[str, int], int] = {}
    for c, ch in enumerate(chapters):
        for back in (0, 1):  # its first paragraph may begin on the page after the heading
            named.setdefault((books._norm(ch["title"]), starts[c][0] - back), c)  # noqa: SLF001
    toc = []
    for t, lv, k in outline:
        if 0 <= k < len(pages):
            c = named.get((books._norm(t), k))  # noqa: SLF001
            place = (c, 0) if c is not None else firsts[k]
            toc.append({"title": t[:300], "depth": min(6, lv), "chapter": place[0], "paragraph": place[1], "page": k})
    if not toc:
        toc = [{**t, "page": starts[t["chapter"]][0]} for t in _plain_toc(chapters)]
    view: dict[str, Any] = {"v": VIEW_VERSION, "kind": "pdf", "toc": toc, "limits": limits, "sizes": sizes, "starts": starts,
                            "firsts": firsts}
    _save_cover(d, view, _page_jpeg(d / "source.pdf", 0, 400))
    return view


def _bookmark(x: Any) -> tuple[str, int | None]:
    """pypdfium2 changed this between versions 4 and 5."""
    if hasattr(x, "get_title"):
        dest = x.get_dest()
        return x.get_title().strip(), dest.get_index() if dest else None
    return (x.title or "").strip(), x.page_index


def _page_jpeg(path: Path, index: int, width: int) -> bytes:
    from . import pdf_engine

    with pdf_engine._PDFIUM_LOCK:  # noqa: SLF001
        doc = _pdf(path)
        try:
            if not 0 <= index < len(doc):
                raise HTTPException(status_code=404, detail="No such page")
            page = doc[index]
            w, h = page.get_size()
            scale = min(width / max(1.0, w), 6000 / max(1.0, h), 8.0)
            pic = page.render(scale=scale).to_pil().convert("RGB")
            page.close()
        finally:
            doc.close()
    out = io.BytesIO()
    pic.save(out, "JPEG", quality=90)
    return out.getvalue()


def _pdf_source(book_id: str) -> tuple[Path, dict[str, Any]]:
    book = books._load(book_id)  # noqa: SLF001
    path = books._book_dir(book_id) / "source.pdf"  # noqa: SLF001
    if book.get("format") != "pdf" or not path.is_file():
        raise HTTPException(status_code=404, detail="This book has no PDF pages")
    return path, book


@router.get("/api/books/{book_id}/pdf/{index}/image")
def pdf_page_image(book_id: str, index: int, w: int = Query(1200, ge=100, le=4000)) -> Response:
    path, _book = _pdf_source(book_id)
    try:
        raw = _page_jpeg(path, index, w)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - said to the reader, no made-up page
        raise HTTPException(status_code=422, detail=f"This page cannot be shown ({e.__class__.__name__}).") from e
    return Response(raw, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff",
                                                           "Cache-Control": "private, max-age=31536000, immutable"})


@router.get("/api/books/{book_id}/pdf/{index}/lines")
def pdf_page_lines(book_id: str, index: int) -> dict[str, Any]:
    """Where the lines of a page are and which paragraph each belongs to."""
    path, book = _pdf_source(book_id)
    v = view_of(book_id)
    if v["kind"] != "pdf" or not 0 <= index < len(v["sizes"]):
        raise HTTPException(status_code=404, detail="No such page")
    from . import pdf_engine
    import ctypes

    raw = pdf_engine._pdfium.raw  # noqa: SLF001
    chars: list[tuple[str, float, float, float, float]] = []
    with pdf_engine._PDFIUM_LOCK:  # noqa: SLF001
        doc = _pdf(path)
        try:
            page = doc[index]
            w, h = page.get_size()
            tp = page.get_textpage()
            box = [ctypes.c_double() for _ in range(4)]
            for i in range(tp.count_chars()):
                code = raw.FPDFText_GetUnicode(tp.raw, i)
                raw.FPDFText_GetCharBox(tp.raw, i, *box)
                left, right, bottom, top = (x.value for x in box)
                chars.append((chr(code) if 0 < code < 0x110000 and not 0xD800 <= code < 0xE000 else " ", left, right, bottom, top))
            x0, y0 = page.get_bbox()[0], page.get_bbox()[1]
            tp.close()
            page.close()
        finally:
            doc.close()
    flat, at = _squeeze("".join(c[0] for c in chars))
    owner: dict[int, tuple[int, int]] = {}
    near = [(c, p) for c, row in enumerate(v["starts"]) for p, k in enumerate(row) if k == index]
    first = near[0] if near else tuple(v["firsts"][index])
    before = []  # what began on an earlier page may go on here
    c, p = first
    for _ in range(3):
        p -= 1
        if p < 0:
            c -= 1
            if c < 0:
                break
            p = len(v["starts"][c]) - 1
        before.insert(0, (c, p))
    pos = 0
    for c, p in before + near:
        s = _squeeze(book["chapters"][c]["paragraphs"][p])[0]
        span = _spans(s, flat, pos) if s else []
        if span and (span[0][1] - span[0][0] > 3 or (c, p) in near):
            pos = span[-1][1]
        for a, b in span:
            for x in range(a, b):
                owner.setdefault(at[x], (c, p))
    lines: list[dict[str, Any]] = []
    cur: list[int] = []

    def end() -> None:
        ink = [i for i in cur if not chars[i][0].isspace() and chars[i][2] > chars[i][1]]
        cur.clear()
        if not ink:
            return
        l, r = min(chars[i][1] for i in ink), max(chars[i][2] for i in ink)
        b_, t = min(chars[i][3] for i in ink), max(chars[i][4] for i in ink)
        who = owner.get(ink[0]) or next((owner[i] for i in ink if i in owner), None)
        line: dict[str, Any] = {"x": round((l - x0) / w, 4), "y": round(1 - (t - y0) / h, 4), "w": round((r - l) / w, 4), "h": round((t - b_) / h, 4)}
        if not books.is_accessibility_only(book):
            line["text"] = "".join(chars[i][0] for i in range(ink[0], ink[-1] + 1))
        if who:
            line["c"], line["p"] = who
        lines.append(line)

    for i, ch in enumerate(chars):
        if ch[0] in "\r\n":
            end()
            continue
        if cur and ch[2] > ch[1] and not ch[0].isspace():
            last = next((chars[j] for j in reversed(cur) if not chars[j][0].isspace() and chars[j][2] > chars[j][1]), None)
            size = max(6.0, ch[4] - ch[3], *(chars[j][4] - chars[j][3] for j in cur[-6:]))
            if last and (abs((ch[3] + ch[4]) - (last[3] + last[4])) > 2.4 * size or ch[1] - last[2] > 3 * size
                         or owner.get(i) and owner.get(cur[-1]) and owner[i] != owner[cur[-1]]):
                end()
        cur.append(i)
    end()
    return {"lines": lines}
