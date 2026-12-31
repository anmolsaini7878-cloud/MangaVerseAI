"""Single source of truth for "where is page N's image?".

The HTTP reader endpoint (``/api/library/{id}/pages/{n}/image``), local OCR, the
Reading Assistant and Gemini vision all go through this module. That guarantees
they agree on:

* which page number is being addressed (always 1-based),
* the real page count of the document,
* the exact image bytes for that page.

Order of preference:

1. an existing, **validated** page image on disk (the same file the reader
   already displays);
2. for PDFs, rasterize exactly that one page on demand and cache it atomically.

Stale/truncated/undecodable cache files are regenerated instead of served, and
every failure is reported with an explicit reason (never a placeholder or a
silently blank page).
"""
from __future__ import annotations

import logging
import uuid
from pathlib import Path

from PIL import Image

from .archive import list_pages, page_image_path
from .config import is_within
from .library import MANGA_DIR, MangaEntry, _manga_dir
from .pdf_engine import PdfEngineError, page_count as pdf_page_count, render_page_image, renderer_available

logger = logging.getLogger(__name__)

# A real manga page JPEG is far larger than this. Anything smaller is treated as
# a truncated/failed write and re-rendered.
MIN_PAGE_BYTES = 1024
MIN_PAGE_PX = 32

# Cache PDF page counts by (path, size, mtime) so reconciling the catalogue does
# not re-parse a large PDF on every request.
_COUNT_CACHE: dict[str, tuple[int, int, int]] = {}


class PageImageError(Exception):
    """Raised when a page image genuinely cannot be produced."""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


def _pdf_page_count(path: Path) -> int:
    st = path.stat()
    key = str(path.resolve())
    cached = _COUNT_CACHE.get(key)
    sig = (st.st_size, int(st.st_mtime))
    if cached is not None and cached[0] == sig[0] and cached[1] == sig[1]:
        return cached[2]
    n = pdf_page_count(path)
    _COUNT_CACHE[key] = (sig[0], sig[1], n)
    return n


def effective_page_count(entry: MangaEntry) -> int:
    """The document's real page count, healing a stale catalogue value.

    PDF entries used to be able to keep a page count that did not match the
    actual document (e.g. 1 for a 30-page volume). The reader then built a
    one-page list, so navigating to page 3 rendered an empty slice (a blank
    canvas), while the assistant rejected page 3 as out of range. We reconcile
    against the stored PDF and persist the corrected value.
    """
    source_type = getattr(entry, "source_type", "") or ""
    stored_path = getattr(entry, "stored_path", None)
    stored_count = int(getattr(entry, "page_count", 0) or 0)

    if source_type == "pdf" and stored_path:
        pdf_path = Path(stored_path)
        if pdf_path.is_file():
            try:
                real = _pdf_page_count(pdf_path)
            except (PdfEngineError, OSError) as e:  # unreadable PDF: keep stored value
                logger.warning("Cannot read page count of %s: %s", pdf_path.name, e)
            else:
                if real > 0 and real != stored_count:
                    logger.info(
                        "Reconciled page count for manga %s: %s -> %s",
                        entry.manga_id, stored_count, real,
                    )
                    entry.page_count = real
                    try:
                        from .library import library_service

                        library_service.update_entry(entry.manga_id, page_count=real)
                    except Exception:  # noqa: BLE001 - healing is best-effort
                        pass
                return real
    if stored_count > 0:
        return stored_count
    return len(list_pages(entry.manga_id))


def validate_page_file(path: Path) -> tuple[bool, int, int]:
    """True when ``path`` is a decodable, non-trivial page image."""
    try:
        if not path.is_file():
            return False, 0, 0
        if path.stat().st_size < MIN_PAGE_BYTES:
            return False, 0, 0
        with Image.open(path) as im:
            im.load()
            width, height = im.size
    except Exception:  # noqa: BLE001 - corrupt/unreadable file
        return False, 0, 0
    return (width >= MIN_PAGE_PX and height >= MIN_PAGE_PX), width, height


def _cache_path(entry: MangaEntry, page_number: int) -> Path:
    pages_dir = _manga_dir(entry.manga_id) / "pages"
    return pages_dir / f"page-{page_number:04d}.jpg"


def ensure_page_image(entry: MangaEntry, page_number: int) -> Path:
    """Return a real, validated page image file for ``page_number``.

    Raises :class:`PageImageError` with an actionable message otherwise.
    """
    total = effective_page_count(entry)
    if page_number < 1 or (total > 0 and page_number > total):
        raise PageImageError(
            f"Page {page_number} does not exist: this manga has {total} page(s) "
            f"(valid page numbers: 1..{total}).",
            404,
        )

    source_type = getattr(entry, "source_type", "") or ""
    stored_path = getattr(entry, "stored_path", None)

    cached = (
        _cache_path(entry, page_number)
        if source_type == "pdf"
        else page_image_path(entry.manga_id, page_number)
    )
    if cached is not None and cached.is_file():
        if source_type != "pdf":
            # User-provided image pages are trusted as-is.
            return cached
        ok, _w, _h = validate_page_file(cached)
        if ok:
            return cached
        logger.warning(
            "Discarding invalid cached page %s for manga %s (%s bytes)",
            page_number, entry.manga_id, cached.stat().st_size,
        )
        try:
            cached.unlink()
        except OSError:
            pass

    if source_type != "pdf" or not stored_path:
        raise PageImageError(
            f"Page image not found for page {page_number} "
            f"(manga {entry.manga_id}, format {source_type or 'unknown'}).",
            404,
        )

    available, reason = renderer_available()
    if not available:
        raise PageImageError(reason or "No local PDF renderer available", 503)

    pdf_path = Path(stored_path)
    if not pdf_path.is_file():
        raise PageImageError(
            f"The stored PDF for this manga is missing: {pdf_path.name}",
            410,
        )

    try:
        data, width, height = render_page_image(pdf_path, page_number)
    except PdfEngineError as e:
        raise PageImageError(
            f"Cannot render page {page_number} of this PDF: {e}", 422
        ) from e

    pages_dir = _manga_dir(entry.manga_id) / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    target = _cache_path(entry, page_number)
    if not is_within(MANGA_DIR.resolve(), target.resolve()):
        raise PageImageError("Rendered page path escapes the manga directory", 500)

    tmp = target.with_name(f"{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_bytes(data)
        tmp.replace(target)
    except OSError as e:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        # Windows: a concurrent render of the same page already put the file in
        # place and has it open, so replace() is refused (WinError 5). That
        # copy is the same page: use it instead of failing the request.
        if isinstance(e, PermissionError) and target.is_file() and validate_page_file(target)[0]:
            return target
        raise PageImageError(f"Cannot cache rendered page {page_number}: {e}", 500) from e

    ok, w2, h2 = validate_page_file(target)
    if not ok:
        raise PageImageError(
            f"Rendered page {page_number} is empty or unreadable ({w2}x{h2})", 422
        )

    logger.info(
        "Rendered PDF page %s of manga %s (%sx%s, %s bytes)",
        page_number, entry.manga_id, width, height, len(data),
    )
    return target


def page_image_for_ai(entry: MangaEntry, page_number: int) -> dict:
    """Return the exact page image bytes the reader shows, for AI vision.

    Returns ``{"ok": True, bytes, mime_type, width, height, path}`` or
    ``{"ok": False, "error": <reason>}``. The bundled reader cache is preferred,
    so a page the reader has already rendered is immediately available to the
    assistant without a second, possibly failing, rasterization.
    """
    try:
        path = ensure_page_image(entry, page_number)
    except PageImageError as e:
        return {"ok": False, "error": str(e)}

    try:
        data = path.read_bytes()
    except OSError as e:
        return {"ok": False, "error": f"Cannot read page image: {e}"}

    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".bmp": "image/bmp",
        ".gif": "image/gif",
        ".tiff": "image/tiff",
    }.get(path.suffix.lower(), "image/jpeg")

    width = height = 0
    try:
        with Image.open(path) as im:
            width, height = im.size
        if mime not in ("image/jpeg", "image/png", "image/webp"):
            import io

            with Image.open(path) as im:
                buf = io.BytesIO()
                im.convert("RGB").save(buf, "JPEG", quality=88)
            data, mime = buf.getvalue(), "image/jpeg"
    except Exception:  # noqa: BLE001 - dimensions are informational only
        pass

    return {
        "ok": True,
        "bytes": data,
        "mime_type": mime,
        "width": width,
        "height": height,
        "path": str(path),
    }
