"""Universal import (gap audit A / owner corrections 1 and R5).

One entry point for every supported reading file. ``content_classifier`` looks
at the actual content with many independent signals (structure, page layout,
panels, text regions and their direction, picture distribution, scrolling
layout, chapters, language as supporting evidence only) and decides:

- the reader: Manga Reader (manga, manhwa, manhua, webtoons, comics, graphic
  novels) or Books Reader (novels, light novels, web novels, illustrated books,
  text documents);
- the reading mode: paged right-to-left / left-to-right, vertical scroll, text.

The file is then handed to the EXISTING importer for that reader (library
import or Books store), unchanged. When confidence is not high, the result is
a recommendation and the UI offers the other reader. Switching never asks for
the file again: the other view is prepared once from the copy already stored,
and later switches reuse it (``data/reader_links.json``).
"""
from __future__ import annotations

import asyncio
import json
import logging
import tempfile
import threading
import zipfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, File, HTTPException, Query, UploadFile

from . import safe_io
from . import book_view, books
from . import content_classifier as cc
from .config import DATA_DIR, MAX_UPLOAD_BYTES

logger = logging.getLogger(__name__)
router = APIRouter()

LINKS_FILE = DATA_DIR / "reader_links.json"
SOURCES_DIR = DATA_DIR / "import_sources"   # original EPUBs of picture imports (for "open as book")
_links_lock = threading.Lock()
DOCUMENTS = (".docx", ".doc", ".odt", ".rtf", ".html", ".htm", ".xhtml", ".md", ".markdown", ".fb2", ".mobi", ".azw",
             ".azw3", ".prc")   # always books; the contents decide which kind (book_formats)
_IMAGE_EXT = (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif", ".tiff", ".tif")


# ------------------------------------------------------------ classification
def _fallback(kind_reader: str, why: str) -> dict[str, Any]:
    return {"reader": kind_reader, "kind": "comic" if kind_reader == "manga" else "novel",
            "kind_label": cc.KIND_LABELS["comic" if kind_reader == "manga" else "novel"],
            "reading_mode": "paged" if kind_reader == "manga" else "text", "direction": None,
            "confidence": 0.4, "level": "low", "auto_selected": False,
            "recommendation": f"Could not analyse the content ({why}); opened in the "
                              f"{'Manga' if kind_reader == 'manga' else 'Books'} Reader. You can switch.",
            "evidence": [], "reason": why, "measured": {}, "language": None}


def _classify(build, default_reader: str) -> dict[str, Any]:
    try:
        return cc.classify(build())
    except books.BookError:
        raise
    except Exception as e:  # noqa: BLE001 - analysis must never block an import
        logger.warning("content classification failed: %s", e.__class__.__name__)
        return _fallback(default_reader, f"analysis error: {e.__class__.__name__}")


def _for_kind(cls: dict[str, Any], as_kind: str | None) -> str:
    if as_kind == "manga":
        return "manga"
    if as_kind == "book":
        return "books"
    return cls["reader"]


# ------------------------------------------------------------------ helpers
def _ext(name: str) -> str:
    return Path(name or "").suffix.lower()


async def _manga_from_pages(pages: list[tuple[str, bytes]], title: str) -> Any:
    """Picture pages → CBZ → the existing library import (same validation)."""
    from starlette.datastructures import UploadFile as _Upload
    from . import main as _main
    from .capture import _safe_title

    if not pages:
        raise HTTPException(status_code=422, detail="No page images found.")
    width = max(4, len(str(len(pages))))
    tmp = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for i, (name, data) in enumerate(pages, start=1):
            info = zipfile.ZipInfo(f"page-{i:0{width}d}{Path(name).suffix.lower() or '.jpg'}",
                                   date_time=(2026, 1, 1, 0, 0, 0))
            z.writestr(info, data)
    tmp.seek(0)
    try:
        return await _main.import_manga(files=[_Upload(file=tmp, filename=f"{_safe_title(title)}.cbz")],
                                        allow_duplicate=False, import_id=None)
    finally:
        tmp.close()


def _apply_to_manga(manga_id: str, cls: dict[str, Any]) -> dict[str, Any] | None:
    """Remember the classification on the library entry and set the reading
    direction it found (only when there was evidence for one). A CBZ/ZIP
    import already decided the direction from its pages, lettering language
    included (reading_direction.detect, 22 Dec): that decision is kept and
    returned, never replaced by this file-level guess."""
    from .library import library_service

    entry = library_service.get(manga_id)
    if entry is None:
        return None
    meta = entry.meta or {}
    detection = meta.get("direction_detection")
    if meta.get("direction_pending"):
        detection = {"pending": True}  # being checked in the background (direction_jobs)
    changes: dict[str, Any] = {}
    changes["classification"] = {k: cls.get(k) for k in ("kind", "kind_label", "reading_mode", "view", "direction",
                                                      "confidence", "level", "reason", "language",
                                                      "chinese_script")}
    if cls.get("direction") in ("rtl", "ltr") and not detection:
        changes["reading_direction"] = cls["direction"]
    library_service.update_meta(manga_id, changes)
    return detection


def _summary(cls: dict[str, Any]) -> dict[str, Any]:
    return {k: cls.get(k) for k in ("reader", "kind", "kind_label", "reading_mode", "direction", "confidence",
                                    "level", "auto_selected", "recommendation", "reason", "evidence", "measured",
                                    "language", "chinese_script")}


def _book_result(book: dict[str, Any], created: bool, cls: dict[str, Any]) -> dict[str, Any]:
    return {"reader": "books", "id": book["book_id"], "title": book.get("title", ""), "created": created,
            "classification": _summary(cls), "other_reader_available": book.get("format") in ("pdf", "epub"),
            "accessibility_only": books.is_accessibility_only(book)}


def _incomplete(path: Path) -> bool:
    """True when a page picture is cut off or damaged. The end of the file is
    enough for a whole one; only without its end mark is it really decoded."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            head = fh.read(12)
            fh.seek(max(0, size - 256))
            tail = fh.read()
        if head.startswith(b"\xff\xd8") and b"\xff\xd9" in tail:
            return False
        if head.startswith(b"\x89PNG") and b"IEND" in tail:
            return False
        if head.startswith(b"RIFF") and int.from_bytes(head[4:8], "little") + 8 <= size:
            return False
        from PIL import Image

        with Image.open(path) as im:
            im.load()
        return False
    except Exception:  # noqa: BLE001 - whatever the decoder says, the picture is not whole
        return True


def _damaged_pages(manga_id: str) -> list[int]:
    from .main import _manga_dir

    out = []
    try:
        for p in sorted((_manga_dir(manga_id) / "pages").glob("page-*")):
            if _incomplete(p) and p.stem[5:].isdigit():
                out.append(int(p.stem[5:]))
    except OSError:
        pass
    return out


def _manga_result(res: Any, cls: dict[str, Any], other: bool) -> dict[str, Any]:
    d = res.model_dump() if hasattr(res, "model_dump") else dict(res)
    detection = _apply_to_manga(d["manga_id"], cls)
    summary = _summary(cls)
    if detection:
        summary["direction"] = detection.get("direction")
        summary["direction_pending"] = bool(detection.get("pending"))
        summary["direction_detected"] = bool(detection.get("detected"))
        summary["direction_reason"] = detection.get("reason")
    return {"reader": "manga", "id": d["manga_id"], "title": d.get("title", ""), "created": True,
            "classification": summary, "other_reader_available": other, "import": d,
            # Said at the import (23 Dec: a cut-off picture was imported without a word).
            "damaged_pages": [] if d.get("format") == "pdf" else _damaged_pages(d["manga_id"])}


async def _read_capped(f: UploadFile, cap: int) -> bytes:
    data = await f.read(cap + 1)
    if len(data) > cap:
        raise HTTPException(status_code=413, detail=f"{f.filename} is larger than {cap // (1024 * 1024)} MB.")
    return data


def _scanned_book_note(cls: dict[str, Any]) -> dict[str, Any]:
    protected = any(e.get("signal") == "protected_pdf" for e in cls.get("evidence", []))
    why = ("This is a text book, but the PDF does not permit text extraction (not even for accessibility), so it "
           "opens as pages, where OCR reads the pictures (as before)." if protected else
           "This looks like a scanned text book: there is no text to show in the Books Reader, so it opens as "
           "pages, where OCR reads the text.")
    return {**cls, "reader": "manga", "level": "medium" if cls["level"] == "high" else cls["level"],
            "auto_selected": False, "kind_label": "Protected text book" if protected else "Scanned text book",
            "reading_mode": "paged", "direction": None, "recommendation": why}


# ------------------------------------------------------------------- import
@router.post("/api/import", status_code=201)
async def universal_import(
    files: list[UploadFile] = File(...),
    allow_duplicate: bool = Query(False),
    import_id: str | None = Query(None),
    as_kind: str | None = Query(None, pattern="^(manga|book)$"),
) -> dict[str, Any]:
    """Import any supported reading file; the content decides the reader."""
    from . import main as _main

    # Reading and storing a whole book runs beside the event loop (26 Dec: a large
    # EPUB held up every other answer, narration's too, for two seconds).
    aside = asyncio.to_thread
    if not files:
        raise HTTPException(status_code=422, detail="No files provided")
    first = files[0]
    ext = _ext(first.filename or "")
    single = len(files) == 1

    if (ext in (".epub", ".txt") or ext in DOCUMENTS) and not single:
        raise HTTPException(status_code=422, detail=f"Import one {ext} file at a time.")

    if ext == ".txt":
        data = await _read_capped(first, MAX_UPLOAD_BYTES)
        try:
            text = await aside(books.decode_text_file, data)
            parsed = await aside(books.parse_text, text, Path(first.filename).stem)
        except books.BookError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        cls = await aside(_classify, lambda: cc.facts_from_text(text), "books")
        book, created = await aside(books.store_book, parsed, data, "txt", first.filename or "book.txt")
        return _book_result(book, created, {**cls, "reader": "books"})

    if ext in DOCUMENTS or (first.filename or "").lower().endswith(".fb2.zip"):
        data = await _read_capped(first, MAX_UPLOAD_BYTES)
        if as_kind == "manga":
            raise HTTPException(status_code=422, detail=f"A {ext} file has no pages to show in the Manga Reader. Import it as a book.")
        try:
            book, created, fmt = await aside(book_view.store_document, data, first.filename or "book")
        except books.BookError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        sample = "\n\n".join(p for c in book["chapters"][:30] for p in c["paragraphs"][:60])
        cls = await aside(_classify, lambda: cc.facts_from_text(sample), "books")
        view = await aside(book_view.view_of, book["book_id"])
        return {**_book_result(book, created, {**cls, "reader": "books"}), "format": fmt, "limits": view.get("limits", [])}

    if ext == ".epub":
        data = await _read_capped(first, books.MAX_EPUB_BYTES)
        try:
            cls = await aside(_classify, lambda: cc.facts_from_epub(data), "books")
            pages = await aside(books.epub_page_images, data) if _for_kind(cls, as_kind) == "manga" else []
            if as_kind == "manga" and not pages:
                raise books.BookError("This EPUB has no page images to show in the Manga Reader.")
            if pages:
                profile = await aside(books.epub_profile, data)
                title = profile["title"] or Path(first.filename).stem
                res = await _manga_from_pages(pages, title)
                has_text = profile["text_chars"] > 0
                out = _manga_result(res, {**cls, "reader": "manga"}, other=has_text)
                if has_text:  # keep the original so "open as book" needs no re-upload
                    SOURCES_DIR.mkdir(parents=True, exist_ok=True)
                    (SOURCES_DIR / f"{out['id']}.epub").write_bytes(data)
                return out
            if cls["reader"] == "manga":  # guessed pages, but there are no page pictures
                cls = {**cls, "kind": "novel", "kind_label": cc.KIND_LABELS["novel"], "reading_mode": "text",
                       "level": "low", "auto_selected": False,
                       "recommendation": "The layout looked like pages, but this EPUB has no page pictures, "
                                         "so it opens as text."}
            book, created = await aside(books.store_epub, data, first.filename or "book.epub")
        except books.BookError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        return _book_result(book, created, {**cls, "reader": "books"})

    if ext == ".pdf" and single:
        src = first.file
        src.seek(0)
        cls = await aside(_classify, lambda: cc.facts_from_pdf(src), "manga")
        src.seek(0)
        if _for_kind(cls, as_kind) == "books":
            src.seek(0, 2)
            size = src.tell()
            src.seek(0)
            if size > MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="PDF is larger than the book size limit.")
            data = src.read()
            if not data.startswith(b"%PDF-"):
                raise HTTPException(status_code=422, detail="Not a PDF: missing %PDF- header")
            parsed = None
            with tempfile.TemporaryDirectory() as td:
                p = Path(td) / ((Path(first.filename or "book.pdf").stem[:80] or "book") + ".pdf")
                p.write_bytes(data)
                try:
                    parsed = await aside(books.parse_pdf_book, p)
                except books.BookError as e:
                    if as_kind == "book":
                        raise HTTPException(status_code=422, detail=str(e)) from e
            if parsed is not None:
                book, created = await aside(books.store_book, parsed, data, "pdf", first.filename or "book.pdf")
                return _book_result(book, created, {**cls, "reader": "books"})
            src.seek(0)
            cls = _scanned_book_note(cls)
        res = await _main.import_manga(files=files, allow_duplicate=allow_duplicate, import_id=import_id)
        # The Books Reader needs a text layer: offered only when the PDF has one.
        other = cls.get("kind_label") not in ("Scanned text book", "Protected text book") and any(
            e.get("signal") in ("text_layer", "some_text_layer") for e in cls.get("evidence", []))
        return _manga_result(res, {**cls, "reader": "manga"}, other=other)

    # CBZ, ZIP, images (and anything else): the existing importer validates and
    # stores; the classifier only adds the content type and reading mode.
    def build() -> cc.Facts:
        if ext in (".cbz", ".zip") and single:
            first.file.seek(0)
            raw = first.file.read(MAX_UPLOAD_BYTES + 1)
            first.file.seek(0)
            return cc.facts_from_archive(raw, ext.lstrip("."))
        blobs = []
        for f in files[:: max(1, len(files) // cc.SAMPLE_IMAGES)][: cc.SAMPLE_IMAGES * 2]:
            if _ext(f.filename or "") in _IMAGE_EXT:
                f.file.seek(0)
                blobs.append(f.file.read(60 * 1024 * 1024))
                f.file.seek(0)
        facts = cc.facts_from_images(blobs)
        facts.total_pages = len(files)
        return facts

    cls = await aside(_classify, build, "manga") if ext in (".cbz", ".zip") + _IMAGE_EXT else _fallback("manga", "unknown type")
    if cls["reader"] == "books":  # pictures of text pages: no text for the Books Reader
        cls = _scanned_book_note(cls)
    for f in files:
        f.file.seek(0)
    res = await _main.import_manga(files=files, allow_duplicate=allow_duplicate, import_id=import_id)
    return _manga_result(res, {**cls, "reader": "manga"}, False)


# ------------------------------------------------------------------ switch
def _links() -> dict[str, dict[str, str]]:
    return safe_io.read_saved(LINKS_FILE, {})


def _save_link(a: tuple[str, str], b: tuple[str, str]) -> None:
    with _links_lock:
        links = _links()
        links[f"{a[0]}:{a[1]}"] = {"reader": b[0], "id": b[1]}
        links[f"{b[0]}:{b[1]}"] = {"reader": a[0], "id": a[1]}
        safe_io.write_json(LINKS_FILE, links)


def _linked(reader: str, item_id: str) -> dict[str, str] | None:
    from .library import library_service

    link = _links().get(f"{reader}:{item_id}")
    if not link:
        return None
    if link["reader"] == "manga" and library_service.get(link["id"]) is None:
        return None
    if link["reader"] == "books" and not (books.BOOKS_DIR / link["id"] / "book.json").is_file():
        return None
    return link


@router.post("/api/import/switch", status_code=201)
async def switch_reader(kind: str = Body(..., embed=True), item_id: str = Body(..., embed=True)) -> dict[str, Any]:
    """'Open in the other reader' without importing again. The first time, the
    other view is prepared from the copy MangaVerse already stored; afterwards
    the same view is reused. Nothing existing is changed or deleted."""
    from starlette.datastructures import UploadFile as _Upload
    from . import main as _main
    from .library import library_service

    if kind not in ("book", "manga"):
        raise HTTPException(status_code=422, detail="kind must be 'book' or 'manga'")
    here = ("books" if kind == "book" else "manga", item_id)
    link = _linked(*here)
    if link:
        cls = {"kind": None, "reason": "the view you opened before", "level": "high"}
        return {"reader": link["reader"], "id": link["id"], "title": "", "created": False,
                "classification": cls, "other_reader_available": True, "reused": True}

    if kind == "book":  # a book → its source as pages
        d = books._book_dir(item_id)  # noqa: SLF001 - validates the id
        meta = books._read_json(d / "book.json", None)  # noqa: SLF001
        if not meta:
            raise HTTPException(status_code=404, detail="Book not found")
        fmt = meta.get("format")
        src = d / f"source.{fmt}"
        if fmt == "epub" and src.is_file():
            pages = books.epub_page_images(src.read_bytes())
            if not pages:
                raise HTTPException(status_code=422, detail="This EPUB has no pictures to show as pages.")
            res = await _manga_from_pages(pages, meta.get("title") or "Book")
        elif fmt == "pdf" and src.is_file():
            with src.open("rb") as fh:
                res = await _main.import_manga(files=[_Upload(file=fh, filename=meta.get("filename") or "book.pdf")],
                                               allow_duplicate=True, import_id=None)
        else:
            raise HTTPException(status_code=422, detail="This book has no page version (it is plain text).")
        out = _manga_result(res, {"kind": "comic", "reading_mode": "paged", "direction": None, "level": "high",
                                  "reason": "opened by you as pages"}, True)
        _save_link(here, ("manga", out["id"]))
        return {**out, "reused": False}

    entry = library_service.get(item_id)  # manga pages → the same PDF as a book
    if entry is None:
        raise HTTPException(status_code=404, detail="Not found")
    kept_epub = SOURCES_DIR / f"{item_id}.epub"
    if kept_epub.is_file():
        try:
            data = kept_epub.read_bytes()
            book, created = books.store_epub(data, (entry.original_filename or "book").rsplit(".", 1)[0] + ".epub")
        except books.BookError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        _save_link(here, ("books", book["book_id"]))
        return {**_book_result(book, created, {"kind": "novel", "reading_mode": "text", "level": "high",
                                               "reason": "opened by you as a book"}), "reused": False}
    if entry.source_type != "pdf" or not entry.stored_path or not Path(entry.stored_path).is_file():
        raise HTTPException(status_code=422, detail="Only PDF and EPUB imports can be opened in the Books Reader.")
    p = Path(entry.stored_path)
    try:
        parsed = books.parse_pdf_book(p)
    except books.BookError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if entry.title:
        parsed["title"] = entry.title
    book, created = books.store_book(parsed, p.read_bytes(), "pdf", entry.original_filename or p.name)
    _save_link(here, ("books", book["book_id"]))
    out = _book_result(book, created, {"kind": "novel", "reading_mode": "text", "level": "high",
                                      "reason": "opened by you as a book"})
    return {**out, "reused": False}

