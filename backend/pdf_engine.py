"""PDF engine: **pypdf** for structure/text, **pypdfium2** for rasterization.

PyMuPDF (`fitz` / `_mupdf.pyd`) is NOT used. On this machine Windows Application
Control blocks PyMuPDF's native `_mupdf.pyd`, so the backend uses pypdf for
parsing/text + pypdfium2 (Google PDFium) for real page rasterization, with
Pillow and Tesseract for images/OCR. No cloud, no paid services.

If the rasterizer cannot be imported (or its DLL is blocked), rendering is
reported as unavailable with an explicit error - a placeholder image is never
substituted for a real page.
"""
from __future__ import annotations

import io
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pypdf
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from .config import PDF_MAGIC

try:  # Pillow is required for OCR image handling.
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None  # type: ignore

# Page rasterization. PyMuPDF is blocked by Windows Application Control on this
# machine, so rendering uses pypdfium2 (Google PDFium, pure wheel + its own DLL).
# If that import fails, rendering is reported as unavailable - never faked.
try:
    import pypdfium2 as _pdfium
    _PDFIUM_IMPORT_ERROR: str | None = None
except Exception as _e:  # pragma: no cover - depends on the host
    _pdfium = None
    _PDFIUM_IMPORT_ERROR = f"{type(_e).__name__}: {_e}"

# PDFium is not thread-safe. FastAPI runs sync endpoints in a thread pool and the
# reader can request several pages at once, so all rasterization is serialized.
# Without this, concurrent renders can fail or return blank pages.
_PDFIUM_LOCK = threading.Lock()


# What the person reads when a PDF cannot be opened (they were pypdf's own words before, 30 Dec).
LOCKED_MESSAGE = "it is protected with a password. MangaVerse does not open locked PDFs; save a copy without a password if it is yours"
DAMAGED_MESSAGE = "it is damaged or incomplete. Download or copy it again"


class PdfEngineError(Exception):
    """Raised when a PDF cannot be read or a page index is invalid."""


@dataclass
class PageImage:
    name: str
    data: bytes


def pypdf_version() -> str:
    return pypdf.__version__


def open_reader(path: Path | str) -> PdfReader:
    """Open a PDF with pypdf, validating the magic header. Honest errors."""
    p = Path(path)
    if not p.is_file():
        raise PdfEngineError(f"PDF not found: {p}")
    try:
        raw = p.read_bytes()
    except OSError as e:
        raise PdfEngineError(f"Cannot read PDF: {e}") from e
    if PDF_MAGIC not in raw[:1024]:
        raise PdfEngineError("Not a PDF: missing %PDF- header")
    try:
        reader = PdfReader(io.BytesIO(raw))
    except (PdfReadError, ValueError, OSError) as e:
        raise PdfEngineError(DAMAGED_MESSAGE) from e
    # Handle encrypted PDFs honestly: try empty password; reject if still locked.
    try:
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as e:  # noqa: BLE001
                raise PdfEngineError(LOCKED_MESSAGE) from e
            # Verify we can actually read pages now.
            _ = len(reader.pages)
    except PdfEngineError:
        raise
    except Exception as e:  # noqa: BLE001
        raise PdfEngineError(LOCKED_MESSAGE) from e
    return reader


def page_count(path: Path | str) -> int:
    reader = open_reader(path)
    try:
        return len(reader.pages)
    except Exception as e:  # noqa: BLE001
        raise PdfEngineError(f"Cannot determine page count: {e}") from e


def _norm_page_index(page_number: int, total: int) -> int:
    """Accept 1-based page numbers (public API). Validate range."""
    if total <= 0:
        raise PdfEngineError("PDF has no pages")
    if page_number < 1 or page_number > total:
        raise PdfEngineError(f"Page {page_number} out of range 1..{total}")
    return page_number - 1


def _meta_str(value: Any) -> str | None:
    if value is None:
        return None
    try:
        s = str(value)
    except Exception:  # noqa: BLE001
        return None
    s = s.strip()
    return s or None


def metadata(path: Path | str) -> dict[str, Any]:
    reader = open_reader(path)
    total = len(reader.pages)
    info = reader.metadata
    meta: dict[str, Any] = {
        "page_count": total,
        "encrypted": bool(reader.is_encrypted),
        "title": None,
        "author": None,
        "subject": None,
        "creator": None,
        "producer": None,
        "creation_date": None,
        "modification_date": None,
        "pdf_version": None,
    }
    if info is not None:
        meta.update(
            title=_meta_str(info.title),
            author=_meta_str(info.author),
            subject=_meta_str(info.subject),
            creator=_meta_str(info.creator),
            producer=_meta_str(info.producer),
            creation_date=_meta_str(info.creation_date),
            modification_date=_meta_str(info.modification_date),
        )
    try:
        meta["pdf_version"] = reader.pdf_header
    except Exception:  # noqa: BLE001
        meta["pdf_version"] = None
    # Per-page geometry (points). PDF pages are 1/72 inch.
    pages_info: list[dict[str, Any]] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            box = page.mediabox
            w = float(box.width)
            h = float(box.height)
        except Exception:  # noqa: BLE001
            w = h = None
        pages_info.append({"page_number": i, "width": w, "height": h})
    meta["pages"] = pages_info
    return meta


def extract_page_text(path: Path | str, page_number: int) -> str:
    """Page-wise text extraction with pypdf. `page_number` is 1-based."""
    reader = open_reader(path)
    total = len(reader.pages)
    idx = _norm_page_index(page_number, total)
    try:
        text = reader.pages[idx].extract_text() or ""
    except Exception as e:  # noqa: BLE001
        raise PdfEngineError(f"Text extraction failed for page {page_number}: {e}") from e
    return text


def extract_all_text(path: Path | str) -> list[str]:
    reader = open_reader(path)
    out: list[str] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            out.append(page.extract_text() or "")
        except Exception as e:  # noqa: BLE001
            raise PdfEngineError(f"Text extraction failed for page {i}: {e}") from e
    return out


def extract_page_images(path: Path | str, page_number: int) -> list[PageImage]:
    """Extract embedded images from a page (typical for scanned pages).

    Returns raw image bytes; callers open them with Pillow for OCR. Honest:
    pypdf cannot rasterize vector content; only *embedded* images are returned.
    """
    reader = open_reader(path)
    total = len(reader.pages)
    idx = _norm_page_index(page_number, total)
    page = reader.pages[idx]
    results: list[PageImage] = []
    try:
        images = page.images
    except Exception as e:  # noqa: BLE001
        raise PdfEngineError(f"Cannot enumerate images on page {page_number}: {e}") from e
    for img in images:
        try:
            data = img.data
            name = getattr(img, "name", None) or f"image-{len(results)}"
            if data:
                results.append(PageImage(name=name, data=data))
        except Exception:  # noqa: BLE001 - skip individual undecodable images
            continue
    return results


def page_has_extractable_text(text: str, min_chars: int = 1) -> bool:
    """A page is 'has text' if pypdf returns at least min_chars of non-space."""
    return len("".join(text.split())) >= min_chars


# ---------------------------------------------------------------------------
# Page rasterization (real rendering, no placeholder images)
# ---------------------------------------------------------------------------
def renderer_available() -> tuple[bool, str | None]:
    """Whether a local PDF renderer is importable. Returns (available, reason)."""
    if _pdfium is None:
        return False, (
            "No local PDF renderer available (pypdfium2 could not be imported: "
            f"{_PDFIUM_IMPORT_ERROR})"
        )
    return True, None


def render_page_image(
    path: Path | str,
    page_number: int,
    *,
    scale: float = 2.0,
    quality: int = 88,
) -> tuple[bytes, int, int]:
    """Rasterize one PDF page to JPEG bytes. `page_number` is 1-based.

    Raises PdfEngineError with an explicit message when rendering is not
    possible (missing renderer, bad page number, unreadable page). Callers must
    propagate that error instead of substituting a placeholder image.
    """
    available, reason = renderer_available()
    if not available:
        raise PdfEngineError(reason or "No local PDF renderer available")

    # Validate the document and the page range with pypdf first (honest errors,
    # encrypted-PDF handling shared with the rest of the engine).
    reader = open_reader(path)
    total = len(reader.pages)
    idx = _norm_page_index(page_number, total)

    p = Path(path)
    with _PDFIUM_LOCK:
        doc = None
        try:
            try:
                doc = _pdfium.PdfDocument(str(p.resolve()))
            except Exception as e:  # noqa: BLE001
                raise PdfEngineError(f"Cannot open PDF for rendering: {e}") from e
            try:
                page = doc[idx]
            except Exception as e:  # noqa: BLE001
                raise PdfEngineError(f"Cannot load page {page_number} for rendering: {e}") from e
            try:
                bitmap = page.render(scale=scale)
            except Exception as e:  # noqa: BLE001
                raise PdfEngineError(f"Cannot render page {page_number}: {e}") from e
            try:
                pil = bitmap.to_pil().convert("RGB")
            except Exception as e:  # noqa: BLE001
                raise PdfEngineError(f"Cannot decode rendered page {page_number}: {e}") from e
        finally:
            if doc is not None:
                try:
                    doc.close()
                except Exception:  # noqa: BLE001
                    pass

        width, height = pil.size
        if width < 2 or height < 2:
            raise PdfEngineError(
                f"Page {page_number} rendered to an empty image ({width}x{height})"
            )
        buf = io.BytesIO()
        try:
            pil.save(buf, "JPEG", quality=quality)
        except Exception as e:  # noqa: BLE001
            raise PdfEngineError(f"Cannot encode rendered page {page_number}: {e}") from e
    return buf.getvalue(), width, height
