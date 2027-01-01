"""FastAPI application for MangaVerse AI.

Local-first by default: manga files, OCR, reading progress and settings stay on
this machine. Optional cloud AI (Google Gemini) is used only after the user saves
a key and grants external-image consent; nothing is sent automatically.

Manga reading platform endpoints:
  GET  /api/health
  POST /api/pdfs/upload
  GET  /api/pdfs/{doc_id}
  GET  /api/pdfs/{doc_id}/pages
  GET  /api/pdfs/{doc_id}/pages/{page_number}/text
  POST /api/pdfs/{doc_id}/pages/{page_number}/ocr
  GET  /api/pdfs/{doc_id}/file
  POST /api/ocr                     (upload an image; Tesseract OCR)
  GET  /api/ocr/languages
  GET  /api/story-engine

Manga library (new):
  GET    /api/library
  POST   /api/library/import
  GET    /api/library/{manga_id}
  GET    /api/library/{manga_id}/chapters
  GET    /api/library/{manga_id}/chapters/{chapter_id}/pages
  GET    /api/library/{manga_id}/cover
  GET    /api/library/{manga_id}/pages/{page_number}/image
  DELETE /api/library/{manga_id}

OCR per manga page (cached):
  POST /api/library/{manga_id}/pages/{page_number}/ocr
  GET  /api/library/{manga_id}/pages/{page_number}/ocr
  POST /api/library/{manga_id}/pages/{page_number}/ocr/correct

Reading progress:
  POST /api/progress/{manga_id}
  GET  /api/progress/{manga_id}

Translation:
  POST /api/translate
  GET  /api/translate/providers

AI story understanding / chat:
  POST /api/ai/chat
  GET  /api/ai/providers

Settings:
  GET  /api/settings
  GET  /api/settings/{key}
  PUT  /api/settings/{key}

Storage, OCR and speech are local. Translation and AI assistance use Google
Gemini only when the user has configured a key and (for page images) granted
consent. No paid APIs and no automatic paid fallback.
"""
from __future__ import annotations

import asyncio
import functools
import io as _io
import json
import threading
import logging
import re
import time
import shutil
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, Body, Request, UploadFile, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse

from .config import APP_VERSION as __version__
from . import full_backup as _full_backup

# A restored backup is put in place here, before any service reads its data.
_full_backup.apply_pending()

from .ai import ai_service, with_note
from .archive import (
    ArchiveError,
    PageRef,
    process_cbz,
    process_images,
    process_zip,
    page_image_path,
    list_pages,
)
from .config import (
    APP_NAME,
    ARCHIVE_EXT,
    CORS_ORIGINS,
    DATA_DIR,
    IMAGE_EXT,
    is_real_image,
    MAX_IMPORT_FILES,
    MAX_IMPORT_TOTAL_BYTES,
    MAX_ARCHIVE_MEMBERS,
    MAX_ARCHIVE_RATIO,
    MAX_ARCHIVE_UNCOMPRESSED_BYTES,
    MAX_SINGLE_IMPORT_BYTES,
    MAX_ARCHIVE_IMPORT_BYTES,
    IMPORT_DISK_RESERVE_BYTES,
    MAX_UPLOAD_BYTES,
    PDF_EXT,
    SUPPORTED_IMPORT_EXTS,
    SUPPORTED_OCR_LANGS,
    UPLOAD_DIR,
    ensure_dirs,
)
from .library import (
    LibraryError,
    MangaEntry,
    library_service,
    _manga_dir,
    _is_valid_manga_id,
)
from .models import (
    Chapter,
    ChatRequest,
    ChatResponse,
    DocumentInfo,
    HealthResponse,
    ImportResult,
    Manga,
    MangaListItem,
    OcrCorrectRequest,
    OcrPageResult,
    OcrWord,
    Page,
    PageListResponse,
    PageTextResponse,
    ProgressResponse,
    ProgressUpsert,
    ProviderInfo,
    Settings,
    SettingsOut,
    SettingUpdate,
    StorageInfo,
    StoryEngineInfo,
    StorySegment,        # ADD THIS
    TranslateRequest,
    TranslateResponse,
    ErrorResponse,
    NarrationSegment,
    NarrationSegmentCreate,
    NarrationSegmentUpdate,
    StoryMemory,
    StoryProgress,
    AIStorySegment,      # ADD THIS
    MithiPreviewRequest,
    MithiSynthesizeRequest,
    MithiBenchmarkRequest,
)
from .ocr import (
    DAMAGED_PICTURE,
    OcrError,
    OcrTimeout,
    available_languages,
    LINES_NOTE,
    ocr_image_bytes,
    resolve_lang,
    tesseract_available,
    tesseract_version,
    tessdata_path,
)
from .ocr_service import NO_TESSERACT, OcrPageResult as ServiceOcrPageResult, ocr_service, OcrWord as ServiceOcrWord, USER_CORRECTED
from .pdf_engine import (
    PdfEngineError,
    extract_page_images,
    extract_page_text,
    metadata as pdf_metadata,
    page_count,
    pypdf_version,
    render_page_image,
    renderer_available,
)
from .page_images import (
    PageImageError,
    effective_page_count,
    ensure_page_image,
)
from .progress import progress_service
from .settings import CANDIDATE_GEMINI_MODELS, settings_service
from . import user_data
from . import direction_jobs
from . import reading_direction
from . import mithi_service
from .story_service import story_service
from .story_service import present_segments as _present_ai_segments
from .story_service import (
    _gemini_generate_text as gemini_generate_text,
    test_outcome,
    _llm_available as story_ai_available,
    verify_gemini_model as verify_gemini_model_service,
)
from .storage import StorageError, get_document, store_pdf, store_pdf_stream, stored_pdf_path
from .story_engine import PassthroughStoryEngine
from .translation import translation_service

try:
    from google import genai as _google_genai  # noqa: F401

    GEMINI_SDK_AVAILABLE = True
except Exception:  # noqa: BLE001
    GEMINI_SDK_AVAILABLE = False

try:
    from PIL import Image

    PILLOW_VERSION: str | None = Image.__version__
except Exception:  # noqa: BLE001
    Image = None
    PILLOW_VERSION = None

ensure_dirs()

app = FastAPI(
    title=APP_NAME,
    version=__version__,
    description="Local-first manga reading platform. No cloud, no paid APIs, no AI provider.",
    # The interactive API pages load their scripts from an outside server (CDN).
    docs_url=None, redoc_url=None, openapi_url=None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(OcrTimeout)
async def _ocr_timeout_handler(request, exc: OcrTimeout):
    # Any endpoint whose OCR was stopped at its time limit (and that does not
    # report it itself): an explicit failure, never an empty result.
    return JSONResponse({"detail": str(exc), "error_code": "ocr_timeout"}, status_code=504)


@app.exception_handler(OcrError)
async def _ocr_failed_handler(request, exc: OcrError):
    # An OCR run that failed (Tesseract missing, crashed, could not start) in
    # an endpoint that does not report it itself: an explicit, retryable error
    # (before: a bare 500). Endpoints that catch OcrError keep their answers.
    return JSONResponse({"detail": f"Text recognition (OCR) failed; nothing was saved. Press Retry to try again. "
                                   f"({str(exc)[:200]})", "error_code": "ocr_failed"}, status_code=503)


from .safe_io import FileBusy as _FileBusy  # noqa: E402


@app.exception_handler(_FileBusy)
async def _file_busy_handler(request, exc: _FileBusy):
    # Saved data held by another program for longer than the retry window: say
    # so (nothing was changed) instead of showing it as empty.
    return JSONResponse({"detail": f"{exc}. Nothing was changed; please try again in a moment.",
                         "error_code": "file_busy"}, status_code=503)

from . import lan as _lan  # noqa: E402
from . import request_guard as _request_guard  # noqa: E402
from .routes_v2 import router as _v2_router  # noqa: E402


@app.middleware("http")
async def _lan_guard(request, call_next):
    """Requests from this computer pass. Requests from other devices (via the
    Vite proxy in LAN mode) need LAN enabled + a paired device, and can never
    use host-only actions. See backend/lan.py. Requests made by other websites
    are refused first (request_guard.py)."""
    no = _request_guard.refuse(request.url.path, request.headers)
    if no:
        return JSONResponse({"detail": no[1]}, status_code=no[0], headers=_request_guard.HEADERS)
    peer = request.client.host if request.client else None
    allowed, status, reason = _lan.check_request(
        request.method, request.url.path, peer,
        request.headers.get("x-forwarded-for"),
        request.cookies.get(_lan.COOKIE_NAME),
    )
    if not allowed:
        return JSONResponse({"detail": reason, "lan_required": True}, status_code=status)
    response = await call_next(request)
    for k, v in _request_guard.HEADERS.items():
        response.headers.setdefault(k, v)
    return response


# Register the v2 routes as plain routes on the app (newer FastAPI versions
# wrap include_router() lazily, which hides `.path` from code that inspects
# app.routes). Each APIRoute is self-contained, so this is equivalent.
for _route in _v2_router.routes:
    app.router.routes.append(_route)

# Books Reader (EPUB), self-contained; same registration as the v2 routes.
from .books import router as _books_router  # noqa: E402

for _route in _books_router.routes:
    app.router.routes.append(_route)

from .book_translation import router as _book_tr_router  # noqa: E402

for _route in _book_tr_router.routes:
    app.router.routes.append(_route)

from .magic_paste import router as _magic_router  # noqa: E402

for _route in _magic_router.routes:  # Magic Copy-Paste (own page, own sessions)
    app.router.routes.append(_route)
from .capture import router as _capture_router  # noqa: E402

for _route in _capture_router.routes:
    app.router.routes.append(_route)

from .narration_log import router as _timeline_router  # noqa: E402

for _route in _timeline_router.routes:
    app.router.routes.append(_route)

from .api_usage import router as _usage_router  # noqa: E402

for _route in _usage_router.routes:
    app.router.routes.append(_route)

from .grok_provider import router as _grok_router  # noqa: E402

for _route in _grok_router.routes:
    app.router.routes.append(_route)

from .name_pronunciation import router as _names_router  # noqa: E402

for _route in _names_router.routes:
    app.router.routes.append(_route)

from .universal_import import router as _universal_router  # noqa: E402

for _route in _universal_router.routes:
    app.router.routes.append(_route)

from .book_names import router as _book_names_router  # noqa: E402

for _route in _book_names_router.routes:
    app.router.routes.append(_route)

from .book_view import router as _book_view_router  # noqa: E402

for _route in _book_view_router.routes:
    app.router.routes.append(_route)

from .text_marks import router as _marks_router  # noqa: E402

for _route in _marks_router.routes:
    app.router.routes.append(_route)

from .understand import router as _understand_router  # noqa: E402

for _route in _understand_router.routes:
    app.router.routes.append(_route)

_story_engine = PassthroughStoryEngine()

logger = logging.getLogger("mangaverse.library")

_PDF_CONTENT_TYPES = {
    "application/pdf",
    "application/x-pdf",
    "application/acrobat",
    "applications/vnd.pdf",
    "text/pdf",
    "text/x-pdf",
    "",
    "application/octet-stream",
}

_IMAGE_CONTENT_TYPES = {
    "image/png", "image/jpeg", "image/jpg", "image/webp", "image/bmp",
    "image/tiff", "image/gif", "application/octet-stream", "",
}


# ===========================================================================
# Health
# ===========================================================================
def processing_mode(ram_available: int | None, cores: int | None) -> str:
    """Operating mode from MEASURED resources (re-evaluated on every call)."""
    if ram_available is None or cores is None:
        return "medium"
    if ram_available < 2 * 2**30 or cores <= 2:
        return "low"
    if ram_available >= 8 * 2**30 and cores >= 8:
        return "high"
    return "medium"


# Pages of AI story prepared ahead of the reader, per mode.
AI_AHEAD_BY_MODE = {"low": 1, "medium": 2, "high": 3}


@app.get("/api/system/capacity")
def system_capacity() -> dict[str, Any]:
    """What this computer (the one running the backend) can handle now.
    Everything here is measured locally and never sent anywhere."""
    disk = shutil.disk_usage(DATA_DIR if DATA_DIR.exists() else DATA_DIR.parent)
    try:
        import psutil
        vm = psutil.virtual_memory()
        ram_total, ram_available = int(vm.total), int(vm.available)
    except Exception:  # noqa: BLE001 - psutil missing: say unknown, do not guess
        ram_total = ram_available = None
    import os as _os_mod
    cores = _os_mod.cpu_count()
    mode = processing_mode(ram_available, cores)
    import_max = max(0, min(MAX_ARCHIVE_IMPORT_BYTES, disk.free - IMPORT_DISK_RESERVE_BYTES))
    return {
        "measured": {
            "disk_free_bytes": disk.free, "disk_total_bytes": disk.total,
            "ram_total_bytes": ram_total, "ram_available_bytes": ram_available, "cpu_cores": cores,
        },
        "unknown": [k for k, v in (("ram", ram_total), ("cpu_cores", cores)) if v is None],
        "mode": mode,
        "ai_pages_ahead": AI_AHEAD_BY_MODE[mode],
        "largest_archive_import_bytes": import_max,
        "notes": [
            "Measured on the computer running MangaVerse (not the browser device).",
            "Archive imports need free space for the extracted pages plus a 512 MB safety margin.",
        ],
    }


@app.get("/api/health", response_model=HealthResponse)
def health() -> HealthResponse:
    langs = list(available_languages())
    trans = translation_service.active_provider()
    ai = ai_service.active_provider()
    return HealthResponse(
        status="ok",
        app=APP_NAME,
        version=__version__,
        pypdf_version=pypdf_version(),
        pillow_version=PILLOW_VERSION,
        tesseract_available=tesseract_available(),
        tesseract_version=tesseract_version(),
        tesseract_languages=langs,
        tessdata_dir=tessdata_path(),
        ocr_supported_languages=list(SUPPORTED_OCR_LANGS),
        upload_dir=str(UPLOAD_DIR),
        max_upload_bytes=MAX_UPLOAD_BYTES,
        local_only=True,
        ai_story_engine=False,
        library_service=True,
        ocr_service=ocr_service.tesseract_available(),
        translation_available=bool(trans.available),
        ai_available=bool(ai.available),
        supported_import_formats=sorted(SUPPORTED_IMPORT_EXTS),
    )


# ===========================================================================
# Legacy PDF upload (unchanged behavior)
# ===========================================================================
async def _read_capped(upload: UploadFile, limit: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(status_code=413, detail=f"File exceeds maximum size of {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


@app.post("/api/pdfs/upload", response_model=DocumentInfo, status_code=201)
async def upload_pdf(file: UploadFile = File(...)) -> DocumentInfo:
    original = file.filename or "document.pdf"
    ctype = (file.content_type or "").lower()
    if ctype not in _PDF_CONTENT_TYPES and not original.lower().endswith(".pdf"):
        raise HTTPException(status_code=415, detail=f"Unsupported content type: {file.content_type!r}; expected application/pdf")

    data = await _read_capped(file, MAX_UPLOAD_BYTES)

    # Off the event loop: parsing must not freeze other requests (voice clips, saves).
    try:
        stored = await asyncio.to_thread(store_pdf, original, data)
    except StorageError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e

    try:
        count = await asyncio.to_thread(page_count, stored.stored_path)
        meta = await asyncio.to_thread(pdf_metadata, stored.stored_path)
    except PdfEngineError as e:
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=422, detail=f"Cannot parse PDF with pypdf: {e}") from e

    if count < 1:
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=422, detail="PDF has zero pages")

    return DocumentInfo(
        doc_id=stored.doc_id,
        original_filename=stored.original_filename,
        size_bytes=stored.size_bytes,
        page_count=count,
        stored_name=stored.stored_path.name,
        title=meta.get("title"),
        author=meta.get("author"),
        subject=meta.get("subject"),
        creator=meta.get("creator"),
        producer=meta.get("producer"),
        pdf_version=meta.get("pdf_version"),
        encrypted=bool(meta.get("encrypted")),
        file_url=f"/api/pdfs/{stored.doc_id}/file",
    )


def _doc_path(doc_id: str) -> Path:
    try:
        doc = get_document(doc_id)
    except StorageError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    return doc.stored_path


@app.get("/api/pdfs/{doc_id}", response_model=DocumentInfo)
def get_pdf(doc_id: str) -> DocumentInfo:
    path = _doc_path(doc_id)
    try:
        doc = get_document(doc_id)
        count = page_count(path)
        meta = pdf_metadata(path)
    except (PdfEngineError, StorageError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return DocumentInfo(
        doc_id=doc.doc_id,
        original_filename=doc.original_filename,
        size_bytes=doc.size_bytes,
        page_count=count,
        stored_name=path.name,
        title=meta.get("title"),
        author=meta.get("author"),
        subject=meta.get("subject"),
        creator=meta.get("creator"),
        producer=meta.get("producer"),
        pdf_version=meta.get("pdf_version"),
        encrypted=bool(meta.get("encrypted")),
        file_url=f"/api/pdfs/{doc.doc_id}/file",
    )


@app.get("/api/pdfs/{doc_id}/pages", response_model=PageListResponse)
def get_pages(doc_id: str) -> PageListResponse:
    path = _doc_path(doc_id)
    try:
        meta = pdf_metadata(path)
    except PdfEngineError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    pages = meta.get("pages", [])
    return PageListResponse(
        doc_id=doc_id,
        page_count=meta.get("page_count", len(pages)),
        pages=pages,
    )


def _page_text(doc_id: str, page_number: int, ocr_mode: str, lang: str) -> PageTextResponse:
    path = _doc_path(doc_id)
    try:
        total = page_count(path)
    except PdfEngineError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    if page_number < 1 or page_number > total:
        raise HTTPException(status_code=404, detail=f"Page {page_number} out of range 1..{total}")

    notes: list[str] = []
    pypdf_text = ""
    if ocr_mode != "always":
        try:
            pypdf_text = extract_page_text(path, page_number)
        except PdfEngineError as e:
            notes.append(f"pypdf extraction warning: {e}")
            pypdf_text = ""

    if pypdf_text and _page_has_text(pypdf_text) and ocr_mode != "always":
        return PageTextResponse(
            doc_id=doc_id, page_number=page_number, text=pypdf_text,
            source="pypdf", ocr_used=False, notes=notes,
        )

    if ocr_mode != "never":
        if not tesseract_available():
            notes.append("No extractable text and Tesseract is not available; returning empty text honestly.")
        else:
            try:
                images = extract_page_images(path, page_number)
            except PdfEngineError as e:
                images = []
                notes.append(f"Could not extract embedded images: {e}")
            if images:
                text, resolved, occ_notes = _ocr_embedded_page_images([img.data for img in images], lang)
                notes.extend(occ_notes)
                if text.strip():
                    return PageTextResponse(
                        doc_id=doc_id, page_number=page_number, text=text,
                        source="ocr", ocr_used=True, ocr_lang=resolved, notes=notes,
                    )
                notes.append("OCR ran on embedded image(s) but produced no text.")
            else:
                notes.append(
                    "No selectable text and no embedded page image to OCR with pypdf; "
                    "pypdf cannot rasterize this page. Use PDF.js rendering + POST /api/ocr "
                    "(frontend renders the page to an image) for scanned pages."
                )

    return PageTextResponse(
        doc_id=doc_id, page_number=page_number, text=pypdf_text or "",
        source="none" if not pypdf_text else "pypdf", ocr_used=False, notes=notes,
    )


def _page_has_text(text: str, min_chars: int = 1) -> bool:
    return len("".join(text.split())) >= min_chars


def _ocr_embedded_page_images(page_images: list, lang: str) -> tuple[str, str, list[str]]:
    combined: list[str] = []
    resolved = "eng"
    notes: list[str] = []
    for data in page_images:
        try:
            text, resolved, n = ocr_image_bytes(data, lang)
            notes.extend(n)
            if text.strip():
                combined.append(text.strip())
        except OcrTimeout:
            raise  # stopped, not unreadable: the page fails explicitly (504) and can be retried
        except OcrError as e:
            notes.append(f"Skipping undecodable/un-OCR-able image: {e}")
            continue
    return "\n".join(combined), resolved, notes


@app.get("/api/pdfs/{doc_id}/pages/{page_number}/text", response_model=PageTextResponse)
def get_page_text(
    doc_id: str,
    page_number: int,
    ocr: str = Query("auto", pattern="^(auto|always|never)$"),
    lang: str = Query("auto"),
) -> PageTextResponse:
    return _page_text(doc_id, page_number, ocr, lang)


@app.post("/api/pdfs/{doc_id}/pages/{page_number}/ocr", response_model=PageTextResponse)
def ocr_pdf_page(
    doc_id: str,
    page_number: int,
    lang: str = Query("auto"),
) -> PageTextResponse:
    return _page_text(doc_id, page_number, "always", lang)


@app.get("/api/pdfs/{doc_id}/file")
def get_pdf_file(doc_id: str) -> FileResponse:
    try:
        path = stored_pdf_path(doc_id)
    except StorageError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Unknown document id")
    return FileResponse(str(path), media_type="application/pdf", filename=path.name)


@app.post("/api/ocr")
async def ocr_upload(
    file: UploadFile = File(...),
    lang: str = Query("auto"),
):
    ctype = (file.content_type or "").lower()
    if ctype not in _IMAGE_CONTENT_TYPES:
        raise HTTPException(status_code=415, detail=f"Unsupported image content type: {file.content_type!r}")
    data = await _read_capped(file, MAX_UPLOAD_BYTES)
    if not data:
        raise HTTPException(status_code=422, detail="Empty image")
    if not tesseract_available():
        raise HTTPException(status_code=503, detail="Tesseract not available on this machine")
    try:
        # Tesseract takes seconds: run it off the event loop (it froze the whole server).
        text, resolved, notes = await asyncio.to_thread(ocr_image_bytes, data, lang)
    except OcrError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    return {"text": text, "lang": resolved, "engine": "ppocr" if LINES_NOTE in notes else "tesseract", "notes": notes}


@app.get("/api/ocr/languages")
def ocr_languages():
    return {
        "available": list(available_languages()),
        "supported": list(SUPPORTED_OCR_LANGS),
        "tesseract_available": tesseract_available(),
        "tesseract_version": tesseract_version(),
        "tessdata_dir": tessdata_path(),
    }


@app.get("/api/ocr/models")
def ocr_models() -> dict[str, list[str]]:
    """The OCR models the app uses: installed and working, installed but
    impossible to open (a damaged file), not installed. Nothing is downloaded."""
    from . import page_language

    return page_language.model_status()


@app.get("/api/parts")
def parts_status() -> dict[str, Any]:
    """The parts that are not in the source (OCR data, line reader, offline voice): there or not. Fetches nothing."""
    from . import parts

    return parts.status()


@app.post("/api/parts/install")
def parts_install(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Fetch the named parts in the background, from their publishers, checked (backend/parts.py)."""
    from . import parts

    names = payload.get("parts")
    if not isinstance(names, list) or not names or any(n not in parts.ORDER for n in names if isinstance(n, str)) or not all(isinstance(n, str) for n in names):
        raise HTTPException(status_code=422, detail=f"parts must be a list with some of: {', '.join(parts.ORDER)}")
    return parts.start(names)


@app.post("/api/parts/cancel")
def parts_cancel() -> dict[str, Any]:
    from . import parts

    return parts.cancel()


@app.get("/api/updates")
def updates_status() -> dict[str, Any]:
    """This version, and what is known of newer ones. Asks GitHub only for a person who switched on the daily look."""
    from . import updater

    updater.look_if_daily()
    return updater.status()


@app.post("/api/updates/{what}")
def updates_do(what: str) -> dict[str, Any]:
    """check, fetch, cancel, back, daily-on or daily-off (backend/updater.py). The launcher puts a fetched version in place."""
    from . import updater

    do = {"check": updater.check, "fetch": updater.start_fetch, "cancel": updater.cancel, "back": updater.ask_back,
          "daily-on": lambda: updater.set_daily(True), "daily-off": lambda: updater.set_daily(False)}
    if what not in do:
        raise HTTPException(status_code=404, detail="Unknown action")
    try:
        do[what]()
    except updater.UpdateError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    return updater.status()


@app.get("/api/ocr/max-pages", include_in_schema=True)
def ocr_max_pages() -> dict[str, int]:
    return {"max_ocr_pages_per_request": MAX_IMPORT_FILES}


@app.get("/api/story-engine", response_model=StoryEngineInfo)
def story_engine_info() -> StoryEngineInfo:
    return StoryEngineInfo(
        implemented=False,
        name=_story_engine.name,
        description=(
            "Extensible interface only. No LLM/AI story comprehension is implemented. "
            "No story events, dialogue, or speaker identities are invented."
        ),
        capabilities=["passthrough_extracted_text", "future_llm_interface_only"],
    )


# ===========================================================================
# Manga library
# ===========================================================================
def _total_page_count(entry: MangaEntry) -> int:
    """Real page count for a catalogued manga (heals stale PDF metadata)."""
    return effective_page_count(entry)


def _library_page_refs(entry: MangaEntry) -> list[PageRef]:
    """1-based page refs for the reader, independent of raster cache state.

    For PDFs every page of the document is addressable even if a particular page
    image has not been rasterized to disk yet; the image endpoint renders it on
    demand. Page numbers are derived from the real PDF page count, never from
    whichever cache files happen to exist.
    """
    if entry.source_type == "pdf":
        total = _total_page_count(entry)
        return [
            PageRef(
                page_number=n,
                file_name=f"page-{n:04d}.jpg",
                stored_name=f"page-{n:04d}.jpg",
                width=None,
                height=None,
                size_bytes=0,
            )
            for n in range(1, total + 1)
        ]

    disk = {p.page_number: p for p in list_pages(entry.manga_id)}
    total = max(_total_page_count(entry), max(disk) if disk else 0)
    refs: list[PageRef] = []
    for n in range(1, total + 1):
        ref = disk.get(n)
        if ref is None:
            ref = PageRef(
                page_number=n,
                file_name=f"page-{n:04d}.jpg",
                stored_name=f"page-{n:04d}.jpg",
                width=None,
                height=None,
                size_bytes=0,
            )
        refs.append(ref)
    return refs


def _ensure_page_image(entry: MangaEntry, page_number: int) -> Path:
    """Return a real, validated page image, rasterizing PDF pages on demand.

    Delegates to :mod:`backend.page_images`, which is the single place the
    reader, OCR and the AI assistant all resolve a page image from. Raises
    HTTPException with an actionable status/detail instead of returning a
    placeholder, a stale cache file or a blank page.
    """
    try:
        return ensure_page_image(entry, page_number)
    except PageImageError as e:
        raise HTTPException(status_code=e.status, detail=str(e)) from e


@app.get("/api/library", response_model=list[MangaListItem])
def list_library(include_hidden: bool = Query(False)) -> list[MangaListItem]:
    items: list[MangaListItem] = []
    flags = user_data.all_flags()
    for entry in library_service.list_manga():
        f = flags.get(entry.manga_id, {})
        if f.get("hidden") and not include_hidden:
            continue
        total_pages = _total_page_count(entry)
        has_cover = bool(entry.cover_path and Path(entry.cover_path).is_file()) or (
            page_image_path(entry.manga_id, 1) is not None
        )
        # Reading position lives in the progress store, not on the catalog entry,
        # so merge it in (otherwise cards always show 0% / page 0).
        prog = progress_service.get(entry.manga_id)
        items.append(
            MangaListItem(
                manga_id=entry.manga_id,
                title=f.get("custom_title") or entry.title,
                original_title=entry.title if f.get("custom_title") else None,
                favorite=bool(f.get("favorite")),
                hidden=bool(f.get("hidden")),
                furthest_page=int(f.get("furthest_page") or 0),
                format=entry.source_type,
                cover_url=(
                    f"/api/library/{entry.manga_id}/cover"
                    + (f"?v={entry.meta.get('cover_page')}" if (entry.meta or {}).get("cover_page") else "")
                ) if has_cover else None,
                total_pages=total_pages,
                total_chapters=entry.chapter_count or 1,
                reading_direction=(
                    prog.reading_direction if prog else entry.meta.get("reading_direction", "ltr")
                ),
                status=entry.meta.get("status", "reading"),
                progress_percent=(
                    prog.percent if prog is not None else entry.progress_percent
                ),
                current_page=(
                    prog.page_number if prog is not None else entry.current_page
                ),
                last_opened_at=(
                    prog.last_read_at if prog is not None else entry.last_opened_at
                ),
                created_at=entry.created_at,
                file_size_bytes=entry.meta.get("file_size_bytes", 0),
            )
        )
    return items


def _import_source_type(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext in PDF_EXT:
        return "pdf"
    if ext in ARCHIVE_EXT:
        return ext.lstrip(".")
    if ext in IMAGE_EXT:
        return "images"
    raise HTTPException(status_code=415, detail=f"Unsupported file type: {ext}")


_PDF_HASH_CACHE: dict[str, str] = {}

# Import progress, kept in memory only (never written or sent anywhere). The
# client picks a random id and polls it while the server prepares the pages.
_IMPORT_PROGRESS: dict[str, dict[str, Any]] = {}
_IMPORT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
# Fingerprints of imports running right now: a retry of the same file while
# the first attempt is still working is refused instead of making a copy.
_IMPORTS_IN_FLIGHT: set[str] = set()


def _import_progress(import_id: str | None, **fields: Any) -> None:
    if not import_id:
        return
    now = time.time()
    # list(...) copies in one step: another import thread may add an entry
    # meanwhile ("dictionary changed size during iteration" - reproduced).
    for k in [k for k, v in list(_IMPORT_PROGRESS.items()) if now - v.get("updated", now) > 3600]:
        _IMPORT_PROGRESS.pop(k, None)
    _IMPORT_PROGRESS[import_id] = {**_IMPORT_PROGRESS.get(import_id, {}), **fields, "updated": now}


@app.get("/api/library/import/progress/{import_id}")
def import_progress(import_id: str) -> dict[str, Any]:
    """What the server is doing for an import started with ?import_id=…"""
    if not _IMPORT_ID_RE.match(import_id):
        raise HTTPException(status_code=422, detail="Invalid import id")
    info = _IMPORT_PROGRESS.get(import_id)
    if info is None:
        return {"stage": "unknown"}
    return {k: v for k, v in info.items() if k != "updated"}


async def _fingerprint_uploads(files: list[UploadFile]) -> str:
    """SHA-256 over every uploaded file (name-independent, order-dependent).
    Files are rewound afterwards so the import reads them normally."""
    import hashlib

    h = hashlib.sha256()
    for f in files:
        h.update(b"\x00file\x00")
        while True:
            chunk = await f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
        await f.seek(0)
    return h.hexdigest()


def _entry_fingerprint(entry: Any) -> str | None:
    """Stored fingerprint, or (for older PDF imports) a hash of the stored PDF
    computed in memory only; nothing is written to the user's library."""
    fp = (entry.meta or {}).get("content_sha256")
    if fp:
        return fp
    if entry.source_type == "pdf" and entry.stored_path:
        if entry.manga_id in _PDF_HASH_CACHE:
            return _PDF_HASH_CACHE[entry.manga_id]
        import hashlib

        try:
            p = Path(entry.stored_path)
            if p.is_file():
                h = hashlib.sha256(b"\x00file\x00")
                with p.open("rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        h.update(chunk)
                _PDF_HASH_CACHE[entry.manga_id] = h.hexdigest()
                return _PDF_HASH_CACHE[entry.manga_id]
        except OSError:
            return None
    return None


@app.post("/api/library/import", response_model=ImportResult, status_code=201)
async def import_manga(
    files: list[UploadFile] = File(...),
    allow_duplicate: bool = Query(False, description="Import even if the same file is already in the library"),
    import_id: str | None = Query(None, description="Client-chosen id to poll /api/library/import/progress/{id}"),
) -> ImportResult:
    """Import a book. The same file(s) imported again returns 409 with the
    existing book, unless ``allow_duplicate=true`` (nothing is overwritten)."""
    if not files:
        raise HTTPException(status_code=422, detail="No files provided")
    if len(files) > MAX_IMPORT_FILES:
        raise HTTPException(status_code=413, detail=f"Too many files (max {MAX_IMPORT_FILES})")
    if import_id is not None and not _IMPORT_ID_RE.match(import_id):
        raise HTTPException(status_code=422, detail="Invalid import id")
    _import_progress(import_id, stage="checking", message="Checking the file…")
    fingerprint = await _fingerprint_uploads(files)
    if fingerprint in _IMPORTS_IN_FLIGHT:
        _import_progress(import_id, stage="failed", message="This file is already being imported.")
        raise HTTPException(status_code=409, detail={
            "error": "import_in_progress",
            "message": "This file is already being imported. Wait for that import to finish.",
        })
    if not allow_duplicate:
        for existing in library_service.list_manga():
            if _entry_fingerprint(existing) == fingerprint:
                _import_progress(import_id, stage="failed", message="Already in your library.")
                raise HTTPException(status_code=409, detail={
                    "error": "duplicate",
                    "message": f"This file is already in your library as “{existing.title}”.",
                    "duplicate_of": existing.manga_id,
                    "title": existing.title,
                })
    _IMPORTS_IN_FLIGHT.add(fingerprint)
    try:
        result = await _import_manga_impl(files, import_id)
        try:
            entry = library_service.get(result.manga_id)
            if entry is not None:
                library_service.update_meta(result.manga_id, {"content_sha256": fingerprint})
        except Exception as e:  # noqa: BLE001 - the import itself succeeded
            logger.warning("Could not record fingerprint for %s: %s", result.manga_id, e)
    except HTTPException as e:
        msg = e.detail.get("message") if isinstance(e.detail, dict) else str(e.detail)
        _import_progress(import_id, stage="failed", message=msg)
        raise
    except Exception as e:
        logger.exception("Import failed")
        _import_progress(import_id, stage="failed", message=f"Import failed: {e.__class__.__name__}")
        raise
    finally:
        _IMPORTS_IN_FLIGHT.discard(fingerprint)
    # Only reported done once the book, its pages and cover are saved.
    _import_progress(import_id, stage="done", message="Imported.", manga_id=result.manga_id)
    return result


def _check_import_size(total_bytes: int, what: str) -> None:
    if total_bytes > MAX_ARCHIVE_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail={
            "error": "file_too_large",
            "message": (f"This {what} is {total_bytes / 2**20:.0f} MB; the import limit is "
                        f"{MAX_ARCHIVE_IMPORT_BYTES / 2**20:.0f} MB (MANGAVERSE_MAX_ARCHIVE_IMPORT_BYTES)."),
        })


def _import_stored_pdf(stored: Any, first_name: str, total_bytes: int, import_id: str | None) -> ImportResult:
    """Render every page of an already-stored PDF and add it to the library.
    Blocking: call it from a worker thread."""
    title = Path(first_name).stem
    try:
        count = page_count(stored.stored_path)
        meta = pdf_metadata(stored.stored_path)
    except PdfEngineError as e:
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=422, detail=f"This PDF could not be opened: {e}. Nothing was imported.") from e
    if count < 1:
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=422, detail="PDF has zero pages")
    manga_id = stored.doc_id
    title = meta.get("title") or Path(first_name).stem

    # The PDF page count is authoritative (read with pypdf above). Rasterize
    # every page now so the reader, OCR and story mode all get real images.
    available, reason = renderer_available()
    if not available:
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(
            status_code=503,
            detail=f"PDF page rendering is unavailable on this machine: {reason}",
        )

    manga_dir = _manga_dir(manga_id)
    pages_dir = manga_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)
    # Rendered pages take roughly as much space as the PDF itself.
    free = shutil.disk_usage(manga_dir).free
    if stored.size_bytes + IMPORT_DISK_RESERVE_BYTES > free:
        shutil.rmtree(manga_dir, ignore_errors=True)
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(status_code=507, detail={
            "error": "insufficient_storage",
            "message": (f"Not enough free disk space to prepare this book's pages: about "
                        f"{(stored.size_bytes + IMPORT_DISK_RESERVE_BYTES) / 2**20:.0f} MB is needed, "
                        f"{free / 2**20:.0f} MB is free. Free some space and import again."),
        })
    rendered: list[tuple[int, int, int, int]] = []
    try:
        for n in range(1, count + 1):
            _import_progress(import_id, stage="rendering", done=n - 1, total=count,
                             message=f"Preparing page {n} of {count}…")
            img_data, w, h = render_page_image(stored.stored_path, n)
            (pages_dir / f"page-{n:04d}.jpg").write_bytes(img_data)
            rendered.append((n, w, h, len(img_data)))
    except (PdfEngineError, OSError) as e:
        shutil.rmtree(manga_dir, ignore_errors=True)
        for p in (stored.stored_path, stored.meta_path):
            try:
                p.unlink()
            except OSError:
                pass
        raise HTTPException(
            status_code=422,
            detail=(
                f"PDF opened with {count} page(s) but page rasterization failed: {e}"
            ),
        ) from e

    # Cover from the real first rendered page.
    cover_path = None
    try:
        from PIL import Image as _Image, ImageOps as _ImageOps
        with _Image.open(pages_dir / "page-0001.jpg") as first_img:
            thumb = _ImageOps.exif_transpose(first_img).convert("RGB")
            thumb.thumbnail((400, 400), _Image.LANCZOS)
            canvas = _Image.new("RGB", (400, 400), (255, 255, 255))
            canvas.paste(
                thumb,
                ((400 - thumb.width) // 2, (400 - thumb.height) // 2),
            )
            cover_path = manga_dir / "cover.jpg"
            canvas.save(cover_path, "JPEG", quality=85)
    except Exception as e:  # noqa: BLE001 - cover is optional, page images are not
        logger.warning("Could not build cover for manga %s: %s", manga_id, e)
        cover_path = None

    _import_progress(import_id, stage="saving", done=count, total=count, message="Adding the book to your library…")
    entry = library_service.create_entry(
        title=title,
        source_type="pdf",
        original_filename=first_name,
        stored_path=str(stored.stored_path),
        cover_path=str(cover_path) if cover_path else None,
        page_count=count,
        chapter_count=1,
        manga_id=manga_id,
        meta={
            "reading_direction": reading_direction.fallback_direction("ltr"),
            "status": "reading",
            "file_size_bytes": total_bytes,
            "pdf_path": str(stored.stored_path),
            "pages_rasterized": len(rendered),
            "renderer": "pypdfium2",
        },
    )
    # Build one chapter covering all pages.
    chapter_id = f"ch-{manga_id[:8]}"
    pages = []
    for n, w, h, size_bytes in rendered:
        pages.append(Page(
            page_id=f"p-{manga_id[:8]}-{n:04d}",
            chapter_id=chapter_id,
            manga_id=manga_id,
            page_number=n,
            absolute_page=n,
            image_url=f"/api/library/{manga_id}/pages/{n}/image",
            width=w,
            height=h,
            file_size_bytes=size_bytes,
            format="jpg",
        ))
    chapter = Chapter(
        chapter_id=chapter_id,
        manga_id=manga_id,
        title="Chapter 1",
        chapter_number=1,
        page_count=count,
        start_page=1,
        end_page=count,
        reading_order=1,
    )
    return ImportResult(
        manga_id=manga_id,
        title=title,
        format="pdf",
        total_pages=count,
        total_chapters=1,
        cover_url=f"/api/library/{manga_id}/cover",
        file_size_bytes=total_bytes,
        chapters=[chapter],
        pages=pages,
    )


def _unreadable_member(name: str, e: Exception) -> str:
    why = ("it is password-protected" if isinstance(e, RuntimeError) and not isinstance(e, NotImplementedError)
           else "it uses a compression method that cannot be read here (e.g. Deflate64)")
    return (f"{Path(name).name} in this archive cannot be extracted: {why}. "
            "Re-save the archive as a normal ZIP/CBZ (e.g. with 7-Zip, method Deflate) and import it again. Nothing was imported.")


def _import_archive_sync(src: Any, first_name: str, source_type: str, total_bytes: int,
                        import_id: str | None) -> ImportResult:
    """Extract a CBZ/ZIP page by page to disk (never held in RAM) and add it to
    the library. Blocking: call it from a worker thread."""
    title = Path(first_name).stem
    stored_pdf = None
    manga_id = uuid.uuid4().hex
    manga_dir = _manga_dir(manga_id)
    manga_dir.mkdir(parents=True, exist_ok=True)
    pages_dir = manga_dir / "pages"
    pages_dir.mkdir(parents=True, exist_ok=True)

    import zipfile
    try:
        with zipfile.ZipFile(src, "r") as zf:
            infos = zf.infolist()
            # Zip-bomb guards: bounded member count, bounded total
            # decompressed size and a sane compression ratio. Checked from
            # the central directory BEFORE anything is decompressed.
            if len(infos) > MAX_ARCHIVE_MEMBERS:
                raise ArchiveError(
                    f"Archive has {len(infos)} entries (limit {MAX_ARCHIVE_MEMBERS})."
                )
            declared = sum(max(0, i.file_size) for i in infos)
            if declared > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
                raise ArchiveError(
                    "Archive expands to more than "
                    f"{MAX_ARCHIVE_UNCOMPRESSED_BYTES // (1024 * 1024)} MB."
                )
            for i in infos:
                if i.compress_size > 0 and i.file_size / i.compress_size > MAX_ARCHIVE_RATIO:
                    raise ArchiveError(
                        f"Suspicious compression ratio for member {i.filename!r}."
                    )
            free = shutil.disk_usage(manga_dir).free
            if declared + IMPORT_DISK_RESERVE_BYTES > free:
                shutil.rmtree(manga_dir, ignore_errors=True)
                raise HTTPException(status_code=507, detail={
                    "error": "insufficient_storage",
                    "message": (f"Not enough free disk space to extract this archive: it needs about "
                                f"{(declared + IMPORT_DISK_RESERVE_BYTES) / 2**20:.0f} MB "
                                f"(pages plus a safety margin), {free / 2**20:.0f} MB is free on the "
                                f"drive that holds the MangaVerse data folder. Free some space and import again."),
                    "needed_bytes": declared + IMPORT_DISK_RESERVE_BYTES,
                    "free_bytes": free,
                })
            members = []
            pdf_members = []
            for info in infos:
                if info.is_dir():
                    continue
                name = info.filename
                if not _safe_member_name(name):
                    continue
                ext = Path(name).suffix.lower()
                if ext == ".pdf":
                    pdf_members.append((name, info))
                if ext not in IMAGE_EXT:
                    continue
                members.append((name, info))
            members.sort(key=lambda m: _natural_key(m[0]))
            # ComicInfo.xml (small): may declare right-to-left (reading_direction.detect).
            comicinfo = None
            ci = next((i for i in infos if not i.is_dir() and i.filename.lower().endswith("comicinfo.xml")
                       and _safe_member_name(i.filename)), None)
            if ci is not None and ci.file_size < 512 * 1024:
                try:
                    comicinfo = zf.read(ci)
                except Exception:  # noqa: BLE001 - optional metadata
                    comicinfo = None
            if not members and pdf_members:
                # A ZIP that holds a PDF book (a common way books are shared):
                # stream the PDF out and import it as a PDF.
                if len(pdf_members) > 1:
                    raise ArchiveError(
                        f"This ZIP contains {len(pdf_members)} PDF files and no page images. "
                        "Extract it and import the PDFs one at a time."
                    )
                _import_progress(import_id, stage="extracting", done=0, total=1,
                                 message="Extracting the PDF from the ZIP…")
                try:
                    with zf.open(pdf_members[0][1]) as member:
                        stored_pdf = store_pdf_stream(Path(pdf_members[0][0]).name, member, MAX_ARCHIVE_IMPORT_BYTES)
                except (RuntimeError, NotImplementedError) as e:
                    raise ArchiveError(_unreadable_member(pdf_members[0][0], e)) from e
            page_refs = []
            idx = 0
            for pos, (name, info) in enumerate(members, start=1):
                _import_progress(import_id, stage="extracting", done=pos - 1, total=len(members),
                                 message=f"Extracting page {pos} of {len(members)}…")
                ext = Path(name).suffix.lower() or ".png"
                try:
                    # Streams in 1 MB pieces; the CRC is checked on read,
                    # so a corrupt member raises BadZipFile here.
                    with zf.open(info) as member:
                        head = member.read(16)
                        if not is_real_image(head):
                            # Named like an image but is not one: skipped, like
                            # any other non-image member (never written to disk).
                            logger.warning("Archive member %r is not a real image; skipped", name)
                            continue
                        idx += 1
                        stored_name = f"page-{idx:04d}{ext}"
                        sp = pages_dir / stored_name
                        if not _within(pages_dir.resolve(), sp.resolve()):
                            raise ArchiveError("Unsafe path")
                        with sp.open("wb") as out:
                            out.write(head)
                            shutil.copyfileobj(member, out, 1024 * 1024)
                except zipfile.BadZipFile as e:
                    raise ArchiveError(f"Corrupt archive member: {name}") from e
                except (RuntimeError, NotImplementedError) as e:
                    # Encrypted entry (RuntimeError) or a compression method Python
                    # cannot read, e.g. Deflate64 from Windows "Compressed folder"
                    # (NotImplementedError). Was an uncaught 500 that left the
                    # pages extracted so far on disk (audit 2026-12-14).
                    raise ArchiveError(_unreadable_member(name, e)) from e
                page_refs.append((idx, name, stored_name, sp.stat().st_size))
    except StorageError as e:
        shutil.rmtree(manga_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail=f"The PDF inside the ZIP could not be read: {e}") from e
    except zipfile.BadZipFile as e:
        shutil.rmtree(manga_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail="This archive is damaged or incomplete, or it is not a ZIP/CBZ file. Nothing was imported. Download or copy it again.") from e
    except ArchiveError as e:
        shutil.rmtree(manga_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail=str(e)) from e
    except OSError as e:
        shutil.rmtree(manga_dir, ignore_errors=True)
        raise HTTPException(status_code=507, detail={
            "error": "write_failed",
            "message": f"Pages could not be written to disk ({e.__class__.__name__}). Check free space and try again.",
        }) from e
    if stored_pdf is not None:
        shutil.rmtree(manga_dir, ignore_errors=True)
        return _import_stored_pdf(stored_pdf, first_name, total_bytes, import_id)
    if not page_refs:
        shutil.rmtree(manga_dir, ignore_errors=True)
        raise HTTPException(status_code=422, detail="No supported images found in archive")

    # cover from first page
    cover_path = None
    try:
        from PIL import Image as _Image, ImageOps as _ImageOps
        first_img = _Image.open(pages_dir / page_refs[0][2])
        first_img = _ImageOps.exif_transpose(first_img).convert("RGB")
        first_img.thumbnail((400, 400), _Image.LANCZOS)
        canvas = _Image.new("RGB", (400, 400), (255, 255, 255))
        canvas.paste(first_img, ((400 - first_img.width) // 2, (400 - first_img.height) // 2))
        cover_path = manga_dir / "cover.jpg"
        canvas.save(cover_path, "JPEG", quality=85)
    except Exception:
        cover_path = None

    # Reading direction from the pages themselves (22 Dec): checked in the
    # background (direction_jobs), the book opens with "rtl" until then.
    if comicinfo:
        (manga_dir / direction_jobs.COMICINFO).write_bytes(comicinfo)
    _import_progress(import_id, stage="saving", done=len(page_refs), total=len(page_refs),
                     message="Adding the book to your library…")
    entry = library_service.create_entry(
        title=title,
        source_type=source_type,
        original_filename=first_name,
        cover_path=str(cover_path) if cover_path else None,
        page_count=len(page_refs),
        chapter_count=1,
        manga_id=manga_id,
        meta={
            "reading_direction": reading_direction.fallback_direction(),
            "direction_pending": True,
            "status": "reading",
            "file_size_bytes": total_bytes,
        },
    )

    direction_jobs.ensure(manga_id)

    chapter_id = uuid.uuid4().hex
    pages = []
    for idx, name, stored_name, _ in page_refs:
        sp = pages_dir / stored_name
        w = h = None
        try:
            with Image.open(sp) as im:
                w, h = im.size
        except Exception:
            pass
        pages.append(Page(
            page_id=uuid.uuid4().hex,
            chapter_id=chapter_id,
            manga_id=manga_id,
            page_number=idx,
            absolute_page=idx,
            image_url=f"/api/library/{manga_id}/pages/{idx}/image",
            width=w,
            height=h,
            file_size_bytes=_,
            format=Path(stored_name).suffix.lstrip("."),
        ))
    chapter = Chapter(
        chapter_id=chapter_id,
        manga_id=manga_id,
        title="Chapter 1",
        chapter_number=1,
        page_count=len(page_refs),
        start_page=1,
        end_page=len(page_refs),
        reading_order=1,
    )
    return ImportResult(
        manga_id=manga_id,
        title=title,
        format=source_type,
        total_pages=len(page_refs),
        total_chapters=1,
        cover_url=f"/api/library/{manga_id}/cover",
        file_size_bytes=total_bytes,
        chapters=[chapter],
        pages=pages,
    )


async def _import_manga_impl(files: list[UploadFile], import_id: str | None = None) -> ImportResult:
    if not files:
        raise HTTPException(status_code=422, detail="No files provided")
    if len(files) > MAX_IMPORT_FILES:
        raise HTTPException(status_code=413, detail=f"Too many files (max {MAX_IMPORT_FILES})")

    # Determine source type from first file.
    first = files[0]
    first_name = first.filename or "import"
    source_type = _import_source_type(first_name)

    total_bytes = 0
    manga_id = None
    title = Path(first_name).stem

    if source_type == "pdf":
        if len(files) != 1:
            raise HTTPException(status_code=422, detail="PDF import accepts a single file")
        src = first.file
        src.seek(0, 2)
        total_bytes = src.tell()
        src.seek(0)
        # Direct PDF uploads keep the 100 MB cap; ZIP/CBZ archives go up to 4 GB.
        if total_bytes > MAX_SINGLE_IMPORT_BYTES:
            raise HTTPException(status_code=413, detail=f"File exceeds maximum size of {MAX_SINGLE_IMPORT_BYTES} bytes")

        def _work() -> ImportResult:
            _import_progress(import_id, stage="saving_file", message="Saving the PDF…")
            src.seek(0)
            try:
                stored = store_pdf_stream(first_name, src, MAX_SINGLE_IMPORT_BYTES)
            except StorageError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
            return _import_stored_pdf(stored, first_name, total_bytes, import_id)

        # Off the event loop: the backend keeps answering (progress, library)
        # while a large book is prepared.
        return await run_in_threadpool(_work)

    if source_type in ("cbz", "zip"):
        if len(files) != 1:
            raise HTTPException(status_code=422, detail=f"{source_type.upper()} import accepts a single file")
        # Large archives: read from the upload's own temp file (Starlette spools
        # uploads to disk) and extract page by page to disk. Nothing is held in
        # RAM and no extra copy of the archive is written.
        src = first.file
        src.seek(0, 2)
        total_bytes = src.tell()
        src.seek(0)
        _check_import_size(total_bytes, "archive")
        return await run_in_threadpool(_import_archive_sync, src, first_name, source_type, total_bytes, import_id)

    if source_type == "images":
        # Multiple image files -> one chapter, sorted naturally.
        saved_files: list[tuple[Path, bytes]] = []
        for f in files:
            name = f.filename or "image"
            ext = Path(name).suffix.lower()
            if ext not in IMAGE_EXT:
                raise HTTPException(status_code=415, detail=f"Unsupported image type: {ext}")
            data = await _read_capped(f, MAX_SINGLE_IMPORT_BYTES)
            if not is_real_image(data[:16]):
                raise HTTPException(status_code=415, detail=(
                    f"{Path(name).name} is not a real image (its content is not PNG, JPEG, WebP, GIF, BMP or "
                    "TIFF, whatever its name says). Nothing was imported."))
            total_bytes += len(data)
            saved_files.append((Path(name), data))

        saved_files.sort(key=lambda item: _natural_key(item[0].name))

        manga_id = uuid.uuid4().hex
        manga_dir = _manga_dir(manga_id)
        manga_dir.mkdir(parents=True, exist_ok=True)
        pages_dir = manga_dir / "pages"
        pages_dir.mkdir(parents=True, exist_ok=True)

        page_refs = []
        for idx, (name, data) in enumerate(saved_files, start=1):
            ext = name.suffix.lower() or ".png"
            stored_name = f"page-{idx:04d}{ext}"
            sp = pages_dir / stored_name
            if not _within(pages_dir.resolve(), sp.resolve()):
                raise HTTPException(status_code=422, detail="Unsafe file name")
            sp.write_bytes(data)
            page_refs.append((idx, name.name, stored_name, data))

        if not page_refs:
            raise HTTPException(status_code=422, detail="No supported images provided")

        cover_path = None
        try:
            from PIL import Image as _Image, ImageOps as _ImageOps
            first_img = _Image.open(_io.BytesIO(page_refs[0][3]))
            first_img = _ImageOps.exif_transpose(first_img).convert("RGB")
            first_img.thumbnail((400, 400), _Image.LANCZOS)
            canvas = _Image.new("RGB", (400, 400), (255, 255, 255))
            canvas.paste(first_img, ((400 - first_img.width) // 2, (400 - first_img.height) // 2))
            cover_path = manga_dir / "cover.jpg"
            canvas.save(cover_path, "JPEG", quality=85)
        except Exception:
            cover_path = None

        entry = library_service.create_entry(
            title=title,
            source_type="images",
            original_filename=first_name,
            cover_path=str(cover_path) if cover_path else None,
            page_count=len(page_refs),
            chapter_count=1,
            manga_id=manga_id,
            meta={
                "reading_direction": reading_direction.fallback_direction("ltr"),
                "status": "reading",
                "file_size_bytes": total_bytes,
            },
        )

        chapter_id = uuid.uuid4().hex
        pages = []
        for idx, name, stored_name, data in page_refs:
            sp = pages_dir / stored_name
            w = h = None
            try:
                with Image.open(sp) as im:
                    w, h = im.size
            except Exception:
                pass
            pages.append(Page(
                page_id=uuid.uuid4().hex,
                chapter_id=chapter_id,
                manga_id=manga_id,
                page_number=idx,
                absolute_page=idx,
                image_url=f"/api/library/{manga_id}/pages/{idx}/image",
                width=w,
                height=h,
                file_size_bytes=len(data),
                format=Path(stored_name).suffix.lstrip("."),
            ))
        chapter = Chapter(
            chapter_id=chapter_id,
            manga_id=manga_id,
            title="Chapter 1",
            chapter_number=1,
            page_count=len(page_refs),
            start_page=1,
            end_page=len(page_refs),
            reading_order=1,
        )
        return ImportResult(
            manga_id=manga_id,
            title=title,
            format="images",
            total_pages=len(page_refs),
            total_chapters=1,
            cover_url=f"/api/library/{manga_id}/cover",
            file_size_bytes=total_bytes,
            chapters=[chapter],
            pages=pages,
        )

    raise HTTPException(status_code=415, detail=f"Unsupported source type: {source_type}")


def _natural_key(name: str) -> list[Any]:
    import re
    parts = re.split(r"(\d+)", name)
    return [int(p) if p.isdigit() else p.lower() for p in parts]


def _safe_member_name(name: str) -> bool:
    if not name or name in (".", ".."):
        return False
    if name.startswith("/") or "\\" in name:
        return False
    parts = name.replace("\\", "/").split("/")
    return all(p not in ("", "..") for p in parts)


def _within(base: Path, target: Path) -> bool:
    try:
        return target.resolve().relative_to(base.resolve()) is not None
    except ValueError:
        return False


def _page_model(manga_id: str, chapter_id: str, page_number: int, absolute_page: int, image_url: str) -> Page:
    return Page(
        page_id=uuid.uuid4().hex,
        chapter_id=chapter_id,
        manga_id=manga_id,
        page_number=page_number,
        absolute_page=absolute_page,
        image_url=image_url,
    )


@app.get("/api/library/{manga_id}", response_model=Manga)
def get_manga(manga_id: str) -> Manga:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    # Build chapter list from the manga's real page count (PDF-aware).
    pages = _library_page_refs(entry)
    total_pages = _total_page_count(entry)
    chap_id = f"ch-{manga_id[:8]}"
    chapter = Chapter(
        chapter_id=chap_id,
        manga_id=manga_id,
        title="Chapter 1",
        chapter_number=1,
        page_count=len(pages),
        start_page=1,
        end_page=len(pages),
        reading_order=1,
    )
    page_models = []
    for p in pages:
        page_models.append(Page(
            page_id=f"p-{manga_id[:8]}-{p.page_number:04d}",
            chapter_id=chap_id,
            manga_id=manga_id,
            page_number=p.page_number,
            absolute_page=p.page_number,
            image_url=f"/api/library/{manga_id}/pages/{p.page_number}/image",
            width=p.width,
            height=p.height,
            file_size_bytes=p.size_bytes,
            format=Path(p.stored_name).suffix.lstrip("."),
        ))
    # A user rename (library flags) is shown everywhere; the original is kept.
    _custom = user_data.all_flags().get(entry.manga_id, {}).get("custom_title")
    kind = entry.meta.get("classification") or {}
    return Manga(
        manga_id=entry.manga_id,
        title=_custom or entry.title,
        author=entry.meta.get("author"),
        artist=entry.meta.get("artist"),
        genre=entry.meta.get("genre"),
        description=entry.meta.get("description"),
        format=entry.source_type,
        source_path=entry.stored_path,
        cover_url=f"/api/library/{manga_id}/cover" if (
            entry.cover_path or page_image_path(manga_id, 1) is not None
        ) else None,
        total_pages=total_pages,
        total_chapters=entry.chapter_count or 1,
        file_size_bytes=entry.meta.get("file_size_bytes", 0),
        reading_direction=entry.meta.get("reading_direction", "ltr"),
        direction_pending=direction_jobs.ensure(manga_id) is not None,
        direction_looking=direction_jobs.look(manga_id),
        direction_suggestion=direction_jobs.suggestion(manga_id),
        status=entry.meta.get("status", "reading"),
        rating=entry.meta.get("rating"),
        user_notes=entry.meta.get("user_notes"),
        created_at=entry.created_at,
        updated_at=entry.updated_at,
        last_read_at=entry.last_opened_at,
        chapters=[chapter],
        pages=page_models,
        progress_percent=entry.progress_percent,
        current_page=entry.current_page,
        content_kind=kind.get("kind"),
        recommended_mode=kind.get("view") or kind.get("reading_mode"),
    )


@app.get("/api/library/{manga_id}/chapters", response_model=list[Chapter])
def list_chapters(manga_id: str) -> list[Chapter]:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    pages = _library_page_refs(entry)
    chap_id = f"ch-{manga_id[:8]}"
    return [Chapter(
        chapter_id=chap_id,
        manga_id=manga_id,
        title="Chapter 1",
        chapter_number=1,
        page_count=len(pages),
        start_page=1,
        end_page=len(pages),
        reading_order=1,
    )]


@app.get("/api/library/{manga_id}/chapters/{chapter_id}/pages", response_model=list[Page])
def list_pages_in_chapter(manga_id: str, chapter_id: str) -> list[Page]:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    pages = _library_page_refs(entry)
    out = []
    for p in pages:
        out.append(Page(
            page_id=f"p-{manga_id[:8]}-{p.page_number:04d}",
            chapter_id=chapter_id,
            manga_id=manga_id,
            page_number=p.page_number,
            absolute_page=p.page_number,
            image_url=f"/api/library/{manga_id}/pages/{p.page_number}/image",
            width=p.width,
            height=p.height,
            file_size_bytes=p.size_bytes,
            format=Path(p.stored_name).suffix.lstrip("."),
        ))
    return out


@app.get("/api/library/{manga_id}/cover")
def get_cover(manga_id: str) -> FileResponse:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    cover_path = entry.cover_path
    if cover_path:
        p = Path(cover_path)
        if p.is_file() and _within(DATA_DIR.resolve(), p.resolve()):
            return FileResponse(str(p), media_type="image/jpeg")
    # Fallback: generate from the first page (PDFs are rasterized on demand).
    total = _total_page_count(entry)
    if total > 0:
        try:
            img_path = _ensure_page_image(entry, 1)
        except HTTPException:
            img_path = None
        if img_path is not None and img_path.is_file():
            media = "image/png" if img_path.suffix.lower() == ".png" else "image/jpeg"
            return FileResponse(str(img_path), media_type=media)
    raise HTTPException(status_code=404, detail="No cover available for this manga")


@app.get("/api/library/{manga_id}/pages/{page_number}/image")
def get_page_image(manga_id: str, page_number: int) -> FileResponse:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    img_path = _ensure_page_image(entry, page_number)
    ext = img_path.suffix.lower()
    media = {
        ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
        ".webp": "image/webp", ".bmp": "image/bmp", ".tiff": "image/tiff",
        ".gif": "image/gif",
    }.get(ext, "application/octet-stream")
    return FileResponse(str(img_path), media_type=media)


@app.delete("/api/library/{manga_id}", status_code=204)
def delete_manga(request: Request, manga_id: str, permanent: bool = Query(False)) -> Response:
    """Delete a book. By default it goes to Recently deleted (restorable, see
    backend/trash.py); ``permanent=true`` erases it immediately."""
    if permanent and not _lan.is_local_request(
        request.client.host if request.client else None, request.headers.get("x-forwarded-for")
    ):
        raise HTTPException(status_code=403, detail="Permanent delete is only allowed on the host computer.")
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    if not permanent:
        from . import trash

        # Shared-file records cannot be moved per book; they are removed as before.
        translation_service.delete_history(manga_id)
        ai_service.delete_qa_history(manga_id)
        mithi_service.delete_manga_cache(manga_id)
        user_data.forget_history(manga_id)
        try:
            trash.move_to_trash(manga_id)
        except trash.TrashError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        return Response(status_code=204)
    # Remove progress + OCR cache + translation history + AI context + story data for this manga.
    progress_service.delete(manga_id)
    ocr_service.clear_cache(manga_id)
    translation_service.delete_history(manga_id)
    ai_service.delete_qa_history(manga_id)
    story_service.delete_manga_data(manga_id)
    mithi_service.delete_manga_cache(manga_id)
    user_data.delete_book(manga_id)
    user_data.forget_history(manga_id)
    direction_jobs.cancel(manga_id)
    library_service.delete_manga(manga_id)
    # 204 must not carry a body (a JSONResponse here produced invalid framing).
    return Response(status_code=204)


def _ocr_word_to_model(w) -> OcrWord:
    """Convert an OCR word dataclass/dict to the Pydantic OcrWord model."""
    if isinstance(w, dict):
        return OcrWord(**w)
    return OcrWord(
        text=getattr(w, "text", ""),
        confidence=getattr(w, "confidence", 0.0),
        left=getattr(w, "left", 0),
        top=getattr(w, "top", 0),
        width=getattr(w, "width", 0),
        height=getattr(w, "height", 0),
    )


# ===========================================================================
# OCR per manga page (cached)
# ===========================================================================
@app.post("/api/library/{manga_id}/pages/{page_number}/ocr", response_model=OcrPageResult)
def ocr_manga_page(
    manga_id: str,
    page_number: int,
    lang: str = Query("auto"),
    force: bool = Query(False),
    exact: bool = Query(False),
    keep_better: bool = Query(False, include_in_schema=False),
    replace_correction: bool = Query(False),
) -> OcrPageResult:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    # Chinese script: when the book has real evidence (language tag / own text)
    # for the other script than the one asked for, read with the evidenced one.
    # ``exact`` = the user picked this language on purpose (OCR Correction).
    if force and not replace_correction:
        # 28 Dec: "Re-OCR" on one page wrote over the text the reader had
        # corrected by hand, without a word. Only on their clear request.
        mine = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001
        if mine is not None and USER_CORRECTED in (mine.notes or []):
            raise HTTPException(status_code=409, detail="This page has text you corrected by hand. It was kept: nothing was read again.")
    script_note = None
    auto_note = None
    # Uses the real rasterized page; PDF pages are rendered on demand.
    img_path = _ensure_page_image(entry, page_number)
    from . import book_language

    if (lang or "").strip().lower() == "auto" and direction_jobs.pending(entry):
        # A new book: its first page waits for the check of what it is written in
        # (25 Dec: read before that, page 1 of a Chinese book was read as English
        # and the reading was kept). The reading order waited for it anyway.
        done = direction_jobs.ensure(manga_id)
        if done is not None:
            done.wait(direction_jobs.WAIT_S)
        entry = library_service.get(manga_id) or entry
    found: dict[str, Any] | None = None
    reading = None
    if (lang or "").strip().lower() == "auto":
        saved = None if force else ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001
        if saved is not None:
            lang, exact, found = saved.lang, True, saved.language  # already read: no second language check
        else:
            try:
                lang, auto_note, exact, found, reading = _page_ocr_language(manga_id, entry, page_number, img_path)
            except OcrError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
    if not exact and not (found and found["languages"]):
        from . import zh_variant

        lang, script_note = zh_variant.adjust_ocr_lang(
            lang, book_language.facts(entry.meta).get("chinese_script"))
    if not ocr_service.tesseract_available():
        return OcrPageResult(
            page_number=page_number, text="", source="none",
            notes=[NO_TESSERACT],
        )
    try:
        direction = direction_jobs.for_reading(manga_id)
        webtoon = ((entry.meta or {}).get("classification") or {}).get("reading_mode") == "vertical"
        result = ocr_service.ocr_page(
            manga_id, page_number, img_path, lang=lang,
            use_cache=not force, force=force, reading_direction=direction, webtoon=webtoon,
            **({"language": found} if found else {}), **({"keep_better": True} if keep_better else {}),
            **({"reading": reading} if reading else {}),
        )
    except OcrError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except LibraryError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return OcrPageResult(
        page_number=result.page_number,
        text=result.text,
        source=result.source,
        lang=result.lang,
        confidence=result.confidence,
        words=[_ocr_word_to_model(w) for w in (result.words or [])],
        notes=[n for n in (auto_note, script_note) if n] + list(result.notes or []),
        cached=result.cached,
        layout=result.layout,
        engine=result.engine,
        engine_info=result.engine_info,
        language=result.language,
    )


def _page_ocr_language(manga_id: str, entry: Any, page_number: int, img_path: Any
                       ) -> tuple[str, str | None, bool, dict[str, Any] | None, Any]:
    """Which language(s) one page is read with when nobody chose one:
    (OCR languages, note, exact, page decision, reading if already made). Strongest first: the owner's
    choice for the page or book; the page's OWN lettering (page_language: a
    Japanese chapter with one English page reads that page as English); what is
    known of the book; the old rule (script check, else English + Hindi)."""
    from . import book_language, page_language

    facts = book_language.facts(entry.meta)
    book = book_language.resolve(manga_id, facts, page_number)
    if book and book["exact"]:
        return book["ocr_lang"], book["note"], True, None, None
    reading = ocr_service.same_again(manga_id, page_number, img_path)
    if reading is not None and reading.language:
        return reading.language["ocr_lang"], reading.language["note"], False, reading.language, reading
    # The language most pages around are in: read with it while this page's own
    # language is checked. The reading counts only when the check says the same.
    guess, early = reading.lang if reading else None, None
    if reading is None:
        guess = ocr_service.likely_lang(manga_id, page_number) or (book["ocr_lang"] if book else None)
        early = ocr_service.begin_reading(img_path, guess)
    turned = ocr_service.begin_rotation(img_path) if (
        early is None and reading is None and guess in ("jpn", "chi_sim") and not ocr_service.reads_lines(guess)) else None
    runs: dict[str, Any] = {}
    found = ocr_service.page_language(img_path, book["code"] if book else None, runs)
    lang = found["ocr_lang"] if found and found["languages"] else (book["ocr_lang"] if book else None)
    if lang in runs:  # the check has read the page in this language already
        if early is not None:
            early.cancel()
        reading = ocr_service.finished_reading(ocr_service.from_check(img_path, lang, {**runs[lang], "rotation": turned}))
    elif lang != guess or (not (found and found["languages"]) and "chi_" in (lang or "")):  # (the script may still be adjusted)
        if early is not None:
            early.cancel()
        reading = None
    else:
        reading = reading or ocr_service.finished_reading(early)
    if found and found["languages"]:
        return found["ocr_lang"], found["note"], False, found, reading
    if book:
        return book["ocr_lang"], book["note"], False, found, reading
    if not ocr_service.tesseract_available():
        return "eng+hin", None, False, None, None
    from PIL import Image as _PILImage

    try:
        with _PILImage.open(img_path) as _im:
            picture = _im.convert("RGB")
    except OSError as e:  # a cut-off page was a bare "Internal Server Error" (30 Dec)
        raise OcrError(DAMAGED_PICTURE) from e
    lang, note = ocr_service.auto_lang(picture)
    if found is not None and not found.get("incomplete"):
        # Nobody knows the language and the check saw no text it is sure of: what
        # the default models "read" there is mostly art (28 Dec: old Chinese
        # strips came out as Latin and Hindi letters). Shown only when sure.
        reading = ocr_service.finished_reading(ocr_service.from_check(img_path, lang))
        if reading is not None and reading.text.strip() and page_language.quality(reading.words or [], reading.lang) < page_language.STRONG:
            reading.text, reading.words, reading.source, reading.confidence = "", [], "none", None
            note = (found["note"] + " Nothing is shown as this page's text, rather than wrong letters. If there is "
                    "text on it, choose its language and read it again.")
        return lang, note, False, found, reading
    return lang, note, False, found, None


def _ocr_page_in_its_language(manga_id: str, page_number: int, image_path: Any, lang: str | None = None,
                              automatic: bool = False, **kw: Any) -> Any:
    """Re-run OCR of one page: a page the owner set to its own language (books
    that mix languages) is read in that language; ``automatic``: every other
    page in the language found on it; otherwise as asked."""
    from . import book_language

    page = book_language.get_page_choice(manga_id, page_number)
    if page:
        lang = book_language.LANGS[page][1]
    elif automatic:
        entry = library_service.get(manga_id)
        if entry is not None:
            lang, _note, exact, found, kw["reading"] = _page_ocr_language(manga_id, entry, page_number, image_path)
            if found:
                kw.update(language=found, keep_better=True)
            if not exact and not (found and found["languages"]):
                from . import zh_variant

                lang, _n = zh_variant.adjust_ocr_lang(lang, book_language.facts(entry.meta).get("chinese_script"))
    return ocr_service.ocr_page(manga_id, page_number, image_path, lang=lang, **kw)


def _ocr_is_automatic(manga_id: str) -> bool:
    """Does the app find each page's language itself? Yes, unless the owner set
    the book's language or a fixed OCR language in Settings. "eng+hin" there is
    the old default every installation was saved with, never a wish to read
    Japanese pages as English."""
    from . import book_language

    return not book_language.get_choice(manga_id) and (settings_service.get().ocr_language or "auto") in ("auto", "eng+hin")


def _rerun_lang(manga_id: str, entry: Any) -> str:
    """Language of a book Re-run OCR: the book's own language (owner's choice,
    or its tag/text) wins over the app-wide Settings language."""
    from . import book_language, zh_variant

    classification = book_language.facts(entry.meta)
    book_lang = book_language.resolve(manga_id, classification)
    if book_lang and book_lang["exact"]:
        return book_lang["ocr_lang"]
    setting = settings_service.get().ocr_language
    lang, _note = zh_variant.adjust_ocr_lang(
        (book_lang or {}).get("ocr_lang") or (setting if setting != "auto" else None) or "eng+hin",
        classification.get("chinese_script"))
    return lang


@app.get("/api/library/{manga_id}/ocr/engines")
def ocr_engines_used(manga_id: str) -> dict[str, Any]:
    """Which OCR engine produced each saved page reading, so a book whose
    pages came from different engines is visible (read-only)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    pages: dict[str, list[int]] = {}
    for n in range(1, _total_page_count(entry) + 1):
        c = ocr_service._load_cache(manga_id, n)  # noqa: SLF001 - established accessor
        if c is not None:
            pages.setdefault(c.engine or "not recorded", []).append(n)
    return {"engines": {k: len(v) for k, v in pages.items()}, "pages": pages,
            "mixed": len([k for k in pages if k != "not recorded"]) > 1,
            "note": "'not recorded' = saved before engines were tracked (14 Dec 2026); those readings came from Tesseract."}


@app.post("/api/library/{manga_id}/ocr/rerun")
def ocr_rerun_start(manga_id: str, resume: bool = Query(False)) -> dict[str, Any]:
    """Re-run OCR for every page of one book in the background (safe refresh:
    old OCR kept on failure, user corrections skipped)."""
    from . import ocr_rerun

    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    if not ocr_service.tesseract_available():
        raise HTTPException(status_code=503, detail="Tesseract OCR is not available on this machine.")
    total = _total_page_count(entry)
    if total <= 0:
        raise HTTPException(status_code=422, detail="This book has no pages.")
    direction = direction_jobs.for_reading(manga_id)
    # Same reading as OCR of one page (ocr_manga_page): the book's Chinese
    # script evidence and its webtoon strip order. The re-run left both out,
    # so it overwrote good page OCR with differently-read text (audit 2026-12-14).
    classification = (entry.meta or {}).get("classification") or {}
    lang = _rerun_lang(manga_id, entry)
    webtoon = classification.get("reading_mode") == "vertical"
    try:
        return ocr_rerun.start(
            manga_id, total, resume=resume,
            lang=lang,
            direction=direction,
            page_image=lambda n: _ensure_page_image(entry, n),
            ocr_page=functools.partial(_ocr_page_in_its_language, webtoon=webtoon,
                                       **({"automatic": True} if _ocr_is_automatic(manga_id) else {})),
            load_cache=ocr_service._load_cache,  # noqa: SLF001 - established accessor
        )
    except RuntimeError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@app.get("/api/library/{manga_id}/ocr/rerun")
def ocr_rerun_status(manga_id: str) -> dict[str, Any]:
    from . import ocr_rerun

    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    # What a run would use, shown before it starts (nothing is changed here):
    # the same choice as ocr_rerun_start (book language first).
    lang = _rerun_lang(manga_id, entry)
    direction = direction_jobs.for_reading(manga_id, wait=False)
    title = entry.title or ""
    japanese_title = any("぀" <= ch <= "ヿ" or "一" <= ch <= "鿿" for ch in title)
    try:
        installed = list(available_languages())
    except Exception:  # noqa: BLE001 - informational only
        installed = []
    plan = {
        "lang": lang,
        # Each page is read in the language found on it; "lang" is then only
        # the fallback for pages whose language cannot be told.
        "automatic": _ocr_is_automatic(manga_id),
        "direction": direction,
        "japanese_likely": direction == "rtl" or japanese_title,
        "jpn_configured": "jpn" in lang.split("+") or "jpn_vert" in lang.split("+"),
        "jpn_installed": "jpn" in installed,
    }
    return {**ocr_rerun.status(manga_id), "plan": plan}


@app.post("/api/library/{manga_id}/ocr/rerun/cancel")
def ocr_rerun_cancel(manga_id: str) -> dict[str, Any]:
    from . import ocr_rerun

    return {"cancelled": ocr_rerun.cancel(manga_id)}


@app.get("/api/library/{manga_id}/pages/{page_number}/ocr", response_model=OcrPageResult)
def get_cached_ocr(manga_id: str, page_number: int) -> OcrPageResult:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    cached = ocr_service._load_cache(manga_id, page_number)
    if cached is None:
        raise HTTPException(status_code=404, detail="No cached OCR for this page")
    return OcrPageResult(
        page_number=cached.page_number,
        text=cached.text,
        source=cached.source,
        lang=cached.lang,
        confidence=cached.confidence,
        words=[_ocr_word_to_model(w) for w in (cached.words or [])],
        notes=cached.notes,
        cached=True,
        engine=cached.engine,
        engine_info=cached.engine_info,
        language=cached.language,
    )


@app.get(
    "/api/library/{manga_id}/pages/{page_number}/ocr/original",
    response_model=OcrPageResult,
)
def get_original_ocr(manga_id: str, page_number: int) -> OcrPageResult:
    """Return the preserved pre-correction OCR for a page (404 if none)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    original = ocr_service.load_original(manga_id, page_number)
    if original is None:
        raise HTTPException(
            status_code=404,
            detail="No original OCR snapshot for this page (it has not been corrected).",
        )
    return OcrPageResult(
        page_number=original.page_number,
        text=original.text,
        source=original.source,
        lang=original.lang,
        confidence=original.confidence,
        words=[_ocr_word_to_model(w) for w in (original.words or [])],
        notes=original.notes,
        cached=True,
        engine=original.engine,
        engine_info=original.engine_info,
    )


@app.post("/api/library/{manga_id}/pages/{page_number}/ocr/correct", response_model=OcrPageResult)
def correct_ocr(
    manga_id: str,
    page_number: int,
    req: OcrCorrectRequest,
) -> OcrPageResult:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    cached = ocr_service._load_cache(manga_id, page_number)
    text = req.corrected_text or ""
    # Preserve the first raw extraction before it is replaced by corrected text.
    if cached is not None:
        try:
            ocr_service.save_original(cached, manga_id)
        except Exception:  # noqa: BLE001 - never fail a correction over a backup
            pass
    notes = ["User-corrected text"]
    if ocr_service.load_original(manga_id, page_number) is not None:
        notes.append("Original OCR preserved")
    result = OcrPageResult(
        page_number=page_number,
        text=text,
        source="ocr",
        lang=cached.lang if cached else None,
        confidence=cached.confidence if cached else None,
        words=[_ocr_word_to_model(w) for w in (cached.words or [])] if cached else [],
        notes=notes,
        cached=True,
        # The words (positions) still come from the engine that read the page.
        engine=cached.engine if cached else None,
        engine_info=cached.engine_info if cached else None,
        language=cached.language if cached else None,
    )
    # Save corrected text into cache so subsequent reads return it.
    ocr_service._save_cache(
        ServiceOcrPageResult(
            page_number=page_number,
            text=text,
            source="ocr",
            lang=result.lang,
            confidence=result.confidence,
            words=[ServiceOcrWord(text=w.text, confidence=w.confidence, left=w.left, top=w.top, width=w.width, height=w.height) for w in result.words],
            notes=result.notes,
            engine=result.engine,
            engine_info=result.engine_info,
            language=result.language,
        ),
        manga_id,
    )
    return result


# ===========================================================================
# Reading progress
# ===========================================================================
@app.post("/api/progress/{manga_id}", response_model=ProgressResponse)
def upsert_progress(manga_id: str, req: ProgressUpsert) -> ProgressResponse:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    # Compute percent if not provided.
    total = entry.page_count or 1
    percent = req.percent
    if req.percent == 0.0 and req.page_number:
        percent = round(100.0 * req.page_number / total, 2)
    progress = direction_jobs.save_progress(
        manga_id,
        # Not sent = not chosen (it was saved as "ltr" before).
        req.reading_direction if "reading_direction" in req.model_fields_set else None,
        chapter_id=req.chapter_id,
        page_number=req.page_number,
        percent=percent,
        completed=req.completed,
    )
    # Keep library in sync.
    library_service.touch(
        manga_id,
        current_page=progress.page_number,
        total_pages=entry.page_count,
    )
    return ProgressResponse(
        manga_id=progress.manga_id,
        chapter_id=progress.chapter_id,
        page_number=progress.page_number,
        percent=progress.percent,
        reading_direction=progress.reading_direction,
        completed=progress.completed,
        last_read_at=progress.last_read_at,
        updated_at=progress.updated_at,
    )


@app.get("/api/progress/{manga_id}", response_model=ProgressResponse | None)
def get_progress(manga_id: str) -> ProgressResponse | None:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    progress = progress_service.get(manga_id)
    if progress is None:
        return ProgressResponse(
            manga_id=manga_id, chapter_id=None, page_number=1,
            percent=0.0, reading_direction=direction_jobs.for_reading(manga_id, wait=False), completed=False,
        )
    return ProgressResponse(
        manga_id=progress.manga_id,
        chapter_id=progress.chapter_id,
        page_number=progress.page_number,
        percent=progress.percent,
        reading_direction=progress.reading_direction,
        completed=progress.completed,
        last_read_at=progress.last_read_at,
        updated_at=progress.updated_at,
    )


# ===========================================================================
# Translation
# ===========================================================================
@app.post("/api/translate", response_model=TranslateResponse)
def translate(req: TranslateRequest) -> TranslateResponse:
    """Translate typed text, or a manga page's cached OCR text.

    Only text leaves the machine — never a page image. When ``text`` is empty and
    ``manga_id`` + ``page_number`` are supplied, the cached OCR text for that page
    is translated; if OCR has not been run the response explains that honestly
    instead of inventing text.
    """
    source_text = req.text or ""
    source = "text"
    if not source_text.strip() and req.manga_id and req.page_number:
        entry = library_service.get(req.manga_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Manga not found")
        cached = ocr_service._load_cache(req.manga_id, req.page_number)
        if cached is None or not (cached.text or "").strip():
            target_lang = req.target_lang or settings_service.get().response_language
            return TranslateResponse(
                translated_text="",
                source_text="",
                source_lang=req.source_lang or "auto",
                target_lang=target_lang,
                provider_id=translation_service.active_id(),
                available=False,
                error=(
                    f"No OCR text is cached for page {req.page_number}. Run OCR on "
                    "that page first (OCR & Correction), then translate."
                ),
                source="ocr",
                manga_id=req.manga_id,
                page_number=req.page_number,
            )
        source_text = cached.text
        source = "ocr"

    source_lang = req.source_lang
    if source == "ocr" and (source_lang or "auto").strip().lower() == "auto":
        # A library page: its source language comes from the one shared
        # resolver (the reader's page/book choice, import tag, evidence);
        # unknown stays "auto" (the model detects it, as before).
        from . import book_language

        resolved = book_language.resolve_source(req.manga_id, req.page_number).get("source_language")
        source_lang = resolved or source_lang
    target_lang = (req.target_lang or "").strip() or settings_service.get().response_language
    result = translation_service.translate(
        source_text,
        source_lang=source_lang,
        target_lang=target_lang,
        manga_id=req.manga_id,
        page_number=req.page_number,
    )
    return TranslateResponse(
        id=result.get("id"),
        translated_text=result.get("translated_text", ""),
        source_text=result.get("source_text", ""),
        source_lang=result.get("source_lang", req.source_lang),
        target_lang=result.get("target_lang", target_lang),
        provider_id=result.get("provider_id", "none"),
        available=bool(result.get("available", False)),
        error=result.get("error"),
        context_used=bool(result.get("context_used")),
        source=source,
        cached=bool(result.get("cached", False)),
        manga_id=req.manga_id,
        page_number=req.page_number,
    )


@app.get(
    "/api/library/{manga_id}/pages/{page_number}/translation",
    response_model=TranslateResponse,
)
def get_page_translation(
    manga_id: str,
    page_number: int,
    target_lang: str = Query(""),
) -> TranslateResponse:
    """Return a cached translation for a page's OCR text (no provider call)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    cached_ocr = ocr_service._load_cache(manga_id, page_number)
    if cached_ocr is None or not (cached_ocr.text or "").strip():
        raise HTTPException(
            status_code=404,
            detail=f"No OCR text is cached for page {page_number}. Run OCR first.",
        )
    target = (target_lang or "").strip() or settings_service.get().response_language
    # Saved under the source language the page was translated from (see translate).
    from . import book_language

    resolved = book_language.resolve_source(manga_id, page_number).get("source_language")
    found = None
    for source in dict.fromkeys((resolved or "auto", "auto")):
        found = found or translation_service.lookup(cached_ocr.text, source, target, manga_id, page_number)
    if not found:
        raise HTTPException(
            status_code=404,
            detail=f"No cached translation for page {page_number} ({target}).",
        )
    return TranslateResponse(
        id=found.get("id"),
        translated_text=found.get("translated_text", ""),
        source_text=cached_ocr.text,
        source_lang=found.get("source_lang", "auto"),
        target_lang=found.get("target_lang", target),
        provider_id=found.get("provider_id", "none"),
        available=True,
        error=None,
        source="ocr",
        cached=True,
        manga_id=manga_id,
        page_number=page_number,
    )


@app.get("/api/translate/providers", response_model=list[ProviderInfo])
def translate_providers() -> list[ProviderInfo]:
    return [ProviderInfo(**p) for p in translation_service.list_providers()]


@app.get("/api/translate/status")
def translate_status() -> dict[str, Any]:
    """Honest translation capability + the exact reason when unavailable."""
    available = translation_service.available()
    return {
        "available": available,
        "provider_id": translation_service.active_id(),
        "provider_name": translation_service.active_provider().name,
        "reason": None if available else translation_service.unavailable_reason(),
    }


@app.get("/api/translate/history")
def translate_history(
    manga_id: str | None = None, limit: int = Query(50, ge=1, le=200)
) -> list[dict[str, Any]]:
    """Persisted translation history (most recent first)."""
    return translation_service.history(manga_id=manga_id, limit=limit)


@app.delete("/api/translate/history")
def clear_translate_history(manga_id: str | None = None) -> dict[str, int]:
    """Delete translation history (all, or one manga's)."""
    return {"deleted": translation_service.delete_history(manga_id=manga_id)}


# ===========================================================================
# AI story understanding / chat
# ===========================================================================
@app.post("/api/ai/chat", response_model=ChatResponse)
def ai_chat(req: ChatRequest) -> ChatResponse:
    entry = library_service.get(req.manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")

    s = settings_service.get()
    consent = s.consent_mode in ("session", "persistent")

    # Build textual context from OCR text of the referenced page if available.
    context = req.context or ""
    if req.page_number is not None:
        cached = ocr_service._load_cache(req.manga_id, req.page_number)
        if cached and cached.text:
            context = f"Page {req.page_number} extracted text:\n{cached.text}\n\n{context}".strip()

    # Resolve exactly one page image (same file the reader shows), and only when
    # external image consent is granted.
    image: tuple[bytes, str] | None = None
    image_note = ""
    if req.page_number is not None and consent:
        # Local import so tests can patch the module attribute, and so a
        # renderer failure is isolated to this request.
        from .story_service import _get_page_image_bytes, page_image_error

        rendered = _get_page_image_bytes(req.manga_id, req.page_number)
        if rendered is None:
            image_note = page_image_error(req.manga_id, req.page_number) or (
                "the page image could not be produced"
            )
        else:
            image_bytes, mime_type, _w, _h = rendered
            image = (image_bytes, mime_type)

    def _explain(message: str) -> ChatResponse:
        # An honest app message — never an invented description of the page.
        return ChatResponse(
            id=None,
            answer=message,
            question=req.message,
            provider_id="none",
            available=True,
            error=None,
            source_pages=[req.page_number] if req.page_number else [],
            invented_content=False,
            vision_used=False,
            image_consent=consent,
        )

    if ai_service.available() and not (context.strip() or req.note.strip()) and image is None:
        # No visual and no textual context: explain honestly instead of calling
        # the model with nothing to look at.
        if req.page_number is None:
            return _explain(
                "Open this manga at a page (or select a page in the assistant) so "
                "there is something to look at."
            )
        if not consent:
            return _explain(
                "I can't analyse this page visually because external image consent "
                "is not granted. Enable it in Settings → Privacy to let the "
                "assistant see the page image, or run local OCR for this page "
                "(OCR & Correction) and ask again."
            )
        return _explain(
            f"I couldn't analyse this page visually because {image_note or 'the page image is unavailable'}. "
            "Open the page in the reader (the reader renders and caches it) or run "
            "local OCR for this page, then ask again."
        )

    result = ai_service.ask(
        req.message,
        manga_id=req.manga_id,
        chapter_id=req.chapter_id,
        page_number=req.page_number,
        context=with_note(context, req.note),
        source_pages=[req.page_number] if req.page_number else None,
        image=image,
        language=req.language or settings_service.get().response_language,
    )

    return ChatResponse(
        id=result.get("id"),
        answer=result.get("answer", ""),
        question=result.get("question", req.message),
        provider_id=result.get("provider_id", "none"),
        available=bool(result.get("available", False)),
        error=result.get("error"),
        source_pages=result.get("source_pages", []),
        invented_content=False,
        vision_used=bool(result.get("vision_used", False)),
        image_consent=consent,
    )


@app.get("/api/ai/providers", response_model=list[ProviderInfo])
def ai_providers() -> list[ProviderInfo]:
    return [ProviderInfo(**p) for p in ai_service.list_providers()]


# ===========================================================================
# Story mode / page-synchronized narration
# ===========================================================================
@app.post("/api/story/memory/{manga_id}/rebuild")
def rebuild_story_memory(manga_id: str) -> dict[str, Any]:
    """Rebuild story memory from current OCR cache (passthrough, no AI)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    from .ocr_service import ocr_service

    page_texts: list[dict[str, Any]] = []
    for page_number in range(1, (entry.page_count or 0) + 1):
        cached = ocr_service._load_cache(manga_id, page_number)
        page_texts.append(
            {
                "page_number": page_number,
                "text": cached.text if cached and cached.text else "",
                "source": cached.source if cached else "none",
                "confidence": cached.confidence if cached else None,
            }
        )
    memory = story_service.update_memory(
        manga_id,
        timeline=[{"type": "pages", "count": len(page_texts), "pages": page_texts}],
    )
    return {
        "manga_id": memory.manga_id,
        "page_count": len(page_texts),
        "rebuilt_at": memory.updated_at,
        "source_note": "Built from OCR/extracted page text only. No AI-generated content.",
    }


@app.get("/api/story/memory/{manga_id}", response_model=dict[str, Any])
def get_story_memory(manga_id: str) -> dict[str, Any]:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    memory = story_service.get_memory(manga_id)
    if memory is None:
        return {
            "manga_id": manga_id,
            "characters": [],
            "events": [],
            "timeline": [],
            "important_objects": [],
            "updated_at": None,
            "source_note": "No story memory yet. Rebuild memory from OCR text.",
        }
    return memory.model_dump()


@app.get("/api/story/session/{manga_id}/segments", response_model=list[NarrationSegment])
def list_story_segments(
    manga_id: str, chapter_id: str | None = None
) -> list[NarrationSegment]:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return story_service.list_segments(manga_id, chapter_id=chapter_id)


@app.get(
    "/api/story/session/{manga_id}/segments/{page_number}",
    response_model=NarrationSegment | None,
)
def get_story_segment(manga_id: str, page_number: int) -> NarrationSegment | None:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    segments = story_service.list_segments(manga_id)
    for s in segments:
        if s.page_number == page_number:
            return s
    return None


@app.post("/api/story/session/{manga_id}/segments/generate", response_model=list[NarrationSegment])
def generate_story_segments(
    manga_id: str,
    chapter_id: str | None = None,
    lang: str = Query("en"),
) -> list[NarrationSegment]:
    """Generate narration segments from cached OCR text (passthrough, no AI)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return story_service.generate_segments_from_ocr(manga_id, chapter_id=chapter_id, lang=lang)


@app.post("/api/story/session/{manga_id}/page-text/{page_number}", response_model=dict[str, Any])
def story_page_text(manga_id: str, page_number: int, lang: str = Query("en"),
                    chapter_id: str | None = None) -> dict[str, Any]:
    """The text of one page for reading it aloud without AI (Story Mode and the
    Manga Reader). A page whose text was never recognised is read now, on this
    PC: it used to count as "no text" and went by in silence (25 Dec).

    ``state``: ``text`` (with ``segment``), ``no_text`` (recognised: nothing to
    read), ``other_language`` (never given to this language's voice unasked) or
    ``not_read`` (could not be recognised: reading stops there, never skips)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    if not 1 <= page_number <= _total_page_count(entry):
        raise HTTPException(status_code=404, detail="Page not found")
    _ocr_if_missing(manga_id, page_number)
    found = story_service.generate_segments_from_ocr(manga_id, chapter_id=chapter_id, lang=lang, pages=[page_number])
    if found:
        own = (found[0].language or lang)[:2] == lang[:2]
        return {"page_number": page_number, "state": "text" if own else "other_language",
                "segment": found[0].model_dump(mode="json")}
    read = ocr_service._load_cache(manga_id, page_number) is not None  # noqa: SLF001
    return {"page_number": page_number, "state": "no_text" if read else "not_read", "segment": None}


@app.post("/api/story/ai/generate-segment", response_model=AIStorySegment)
async def generate_ai_story_segment(
    manga_id: str,
    chapter_id: str | None = None,
    page_number: int = Body(...),
    lang: str = Body("en"),
) -> AIStorySegment:
    """Generate an AI-enhanced story segment for a manga page.

    When no LLM provider is configured, returns an honest "unavailable"
    segment grounded in the actual OCR text. Nothing is fabricated.

    When an LLM/VLM provider is configured, this would call the provider
    with the page's OCR text and visual context to generate natural
    narration, character descriptions, dialogue, and scene information.

    Body parameters:
    - page_number: The page number to generate segment for
    - lang: Language code ("en" or "hi")
    """
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")

    # Ground AI generation in the page's real cached OCR text when available.
    # No OCR text means no invented text: the service reports honestly.
    cached = ocr_service._load_cache(manga_id, page_number)
    ocr_text = cached.text if cached is not None else ""

    return await story_service.generate_segment_from_ai(
        manga_id=manga_id,
        chapter_id=chapter_id,
        page_number=page_number,
        ocr_text=ocr_text,
        lang=lang,
    )


# ---------------------------------------------------------------------------
# Local OCR for the Reader's read-ahead pages (20 Dec, round 5). The Reader's
# AI narration uses the page's SAVED OCR only, and nothing prepared it: in the
# owner's library 113 of 114 AI-narrated pages had no OCR, so Gemini read
# them from the picture alone (no OCR grounding, nothing for the checks to
# compare). Magic always runs OCR first. Now, while the reader listens, the
# next pages are read by the same page OCR as the "OCR this page" button
# (book language, script evidence, reading direction), one page at a time
# in one background worker; a read-ahead narration request also reads its
# own page first. The page someone is waiting for is never delayed by it.
# Never touched: pages that already have OCR (and their corrections), and
# pages with a saved AI narration in any language or style (new OCR would
# mark that narration out of date and cost a new request).
# ---------------------------------------------------------------------------
OCR_AHEAD_PAGES = 2
_ocr_ahead_lock = threading.Lock()
_ocr_ahead_queue: list[tuple[str, int]] = []
_ocr_ahead_running = False


def _narrated_anywhere(manga_id: str, page_number: int) -> bool:
    from .config import DATA_DIR as _DD

    for f in (_DD / "story" / manga_id).glob("ai_narration*.json"):
        try:
            items = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True  # unreadable: assume narrated (never risk saved work)
        if any(isinstance(x, dict) and x.get("page_number") == page_number for x in items or []):
            return True
    return False


_ocr_pages: dict[tuple[str, int], threading.Lock] = {}


def _ocr_if_missing(manga_id: str, page_number: int) -> bool:
    """OCR one page for narration if it has none; True when OCR was run. The page
    is never read twice at once (background reading and a page waited for)."""
    key = (manga_id, page_number)
    with _ocr_ahead_lock:
        lock = _ocr_pages.setdefault(key, threading.Lock())
    try:
        with lock:
            return _ocr_if_missing_now(manga_id, page_number)
    finally:
        with _ocr_ahead_lock:
            if not lock.locked():
                _ocr_pages.pop(key, None)


def _read_before_languages(saved: Any) -> bool:
    """A page read with the app's old default (English + Hindi) before the app
    looked at each page's language, whose reading is not sure of either: very
    likely Japanese, Korean or Chinese read with the wrong models. It is read
    once more (then it carries a page language). Never a page corrected by hand
    or read in a language somebody chose."""
    from . import page_language
    from .ocr_service import USER_CORRECTED

    return (saved.language is None and (saved.engine or "tesseract") == "tesseract"
            and saved.lang in ("eng+hin", "eng", "hin") and USER_CORRECTED not in (saved.notes or [])
            and page_language.quality(saved.words or [], saved.lang) < page_language.STRONG)


def _ocr_if_missing_now(manga_id: str, page_number: int) -> bool:
    try:
        if not re.fullmatch(r"[0-9a-f]{32}", manga_id or "") or page_number < 1:
            return False
        if not ocr_service.tesseract_available():
            return False
        saved = ocr_service._load_cache(manga_id, page_number)  # noqa: SLF001
        if saved is not None and not _read_before_languages(saved):
            return False
        if _narrated_anywhere(manga_id, page_number):
            return False
        from .story_service import first_reading

        with first_reading(manga_id, page_number):  # an answer that arrives meanwhile stays valid
            # A page with an old reading keeps it unless the new one is better.
            ocr_manga_page(manga_id, page_number, lang="auto", force=saved is not None, exact=False,
                           keep_better=saved is not None)
        return True
    except Exception as e:  # noqa: BLE001 - OCR is support for narration, never a reason for it to fail
        logger.info("read-ahead OCR skipped for %s page %s: %s", manga_id, page_number, e)
        return False


story_service.page_reader = _ocr_if_missing  # the pages of a request are read before it is sent


def _ocr_ahead_worker() -> None:
    global _ocr_ahead_running
    from . import preparation

    while True:
        with _ocr_ahead_lock:
            if not _ocr_ahead_queue:
                _ocr_ahead_running = False
                return
        preparation.requests_first()
        with _ocr_ahead_lock:
            if not _ocr_ahead_queue:
                continue  # a newer list replaced it meanwhile
            mid, pg = _ocr_ahead_queue.pop(0)
        _ocr_if_missing(mid, pg)


def _ocr_ahead(manga_id: str, pages: list[int]) -> None:
    global _ocr_ahead_running
    with _ocr_ahead_lock:
        # A newer chapter/book replaces older queued work (no stale jobs).
        _ocr_ahead_queue[:] = [x for x in _ocr_ahead_queue if x[0] == manga_id]
        for pg in pages:
            if (manga_id, pg) not in _ocr_ahead_queue:
                _ocr_ahead_queue.append((manga_id, pg))
        if _ocr_ahead_running or not _ocr_ahead_queue:
            return
        _ocr_ahead_running = True
    threading.Thread(target=_ocr_ahead_worker, name="reader-ocr-ahead", daemon=True).start()


story_service.page_queue = _ocr_ahead


def _reader_scope(kind: str, item: str, session: str | None) -> str:
    from . import gemini_limits

    return gemini_limits.reader_scope(kind, item, session)


@app.post("/api/story/ai/narrate/{manga_id}", response_model=dict[str, Any])
async def generate_ai_narration(
    manga_id: str,
    chapter_id: str | None = Body(None),
    lang: str = Body("en"),
    start_page: int = Body(1),
    end_page: int | None = Body(None),
    force: bool = Body(False),
    style: str | None = Body(None),
    priority: str = Body("now"),
    session: str | None = Body(None),
    group: int = Body(1),
    beyond: bool = Body(False),
    slow: bool = Body(False),
) -> dict[str, Any]:
    """Generate a continuous, human-like narration for pages in order.

    ``beyond``: the next group AFTER the request that is running for
    ``start_page`` (preparation.py); ``nothing`` when there is none.
    ``slow``: beside two running ones, because Gemini is slow.

    Each page is analysed from its real rendered image (OCR is supplementary),
    and a running "story so far" summary keeps the narration consistent from one
    page to the next. Requires a configured Gemini key and image consent.

    Honest failure: if no key/consent is configured, returns ``ok: false`` with a
    clear reason and no fabricated narration.
    """
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    # "ahead" = Reader read-ahead: the shared Gemini gate serves the page the
    # reader is waiting for first (gemini_limits). Anything else is "now".
    from . import gemini_limits

    gemini_limits.set_priority(priority)
    gemini_limits.set_scope(_reader_scope("story", manga_id, session))
    from . import narration_log

    if beyond:
        gemini_limits.set_priority("ahead")
        gemini_limits.BESIDE.set(2 if slow else 1)
        look = style if style in user_data.STORY_STYLES else None
        claim = await asyncio.to_thread(story_service.claim_beyond, manga_id, start_page, lang, look, slow)
        if claim is None:
            return {"ok": True, "nothing": True, "segments": [], "count": 0}
        page, let_go = claim
        try:
            with narration_log.work(f"story:{manga_id}:{page}", clicked=False, priority="ahead"), \
                    gemini_limits.waited_for() as asked:
                await asyncio.to_thread(_ocr_if_missing, manga_id, page)
                return asked(await story_service.generate_chapter_narration(
                    manga_id=manga_id, chapter_id=chapter_id, lang=lang, start_page=page, end_page=page,
                    style=look, group=group, beside=True))
        finally:
            let_go()
    with narration_log.work(f"story:{manga_id}:{start_page}", clicked=priority == "user", priority=priority), \
            gemini_limits.waited_for() as asked:
        if end_page is not None and end_page == start_page:
            total = _total_page_count(entry)
            if priority == "ahead":
                await asyncio.to_thread(_ocr_if_missing, manga_id, start_page)  # read-ahead: nobody waits for it
            _ocr_ahead(manga_id, [p for p in range(start_page + 1, start_page + 1 + OCR_AHEAD_PAGES) if p <= total])
            if not force:
                story_service.look_ahead(manga_id, start_page + 1, lang, style if style in user_data.STORY_STYLES else None)
        return asked(await story_service.generate_chapter_narration(
            manga_id=manga_id,
            chapter_id=chapter_id,
            lang=lang,
            start_page=start_page,
            end_page=end_page,
            force=force,
            style=style if style in user_data.STORY_STYLES else None,
            group=group,
        ))


@app.get("/api/story/ai/narration/{manga_id}", response_model=dict[str, Any])
def get_ai_narration(manga_id: str, lang: str = "en", style: str | None = None) -> dict[str, Any]:
    """Return cached AI page narration in page order (empty if none yet)."""
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    segments = story_service.get_ai_narration(manga_id, lang, style)
    from .story_service import warm_client  # the module function (story_service here is the service object)

    warm_client()  # opening a book: the first request does not build it (local only, nothing sent)
    story_service.look_ahead(manga_id, None, lang, style if style in user_data.STORY_STYLES else None)  # local too
    return {
        "manga_id": manga_id,
        "lang": lang,
        "style": style or "natural",
        "count": len(segments),
        "segments": _present_ai_segments(segments),
    }


@app.get("/api/story/ai/status", response_model=dict[str, Any])
def get_ai_story_status() -> dict[str, Any]:
    """Status of AI story generation (honest, never fabricated).

    ``available`` is true only when Gemini is enabled, its SDK is importable and
    a key is stored. Without that, story mode still narrates real OCR text locally.
    """
    available = story_ai_available()
    s = settings_service.get()
    if available:
        description = (
            "AI story generation is available through Google Gemini "
            f"({s.gemini_model}). Page images and OCR text are sent only after "
            "you grant external-image consent."
        )
    else:
        description = (
            "AI story generation is unavailable: no enabled Gemini API key is "
            "configured. Save a free Gemini API key in Settings → AI Provider "
            "to enable natural, page-synchronized storytelling. Until then, story "
            "mode narrates the real OCR text locally."
        )
    return {
        "available": available,
        "name": "gemini" if available else "unavailable",
        "description": description,
        "provider_type": "google-gemini-free-tier",
        "model": s.gemini_model,
        "consent_mode": s.consent_mode,
        "notes": [
            "Google Gemini is the only cloud provider; Grok stays disabled.",
            "To enable: save a free Gemini API key in Settings → AI Provider.",
            "Only pages of the selected manga are sent, and only with consent.",
            "Without a provider, story mode narrates genuine OCR text locally.",
            "No story details, dialogue, or characters are ever fabricated.",
            "OCR text is always preferred; AI augments but never replaces OCR.",
        ],
    }


@app.post("/api/story/ai/rebuild-memory", response_model=dict[str, Any])
def ai_rebuild_story_memory(
    manga_id: str,
) -> dict[str, Any]:
    """Rebuild story memory using AI analysis.

    When no LLM provider is configured, returns an honest message
    and does not fabricate story events, characters, or timelines.

    When a provider is configured, this would analyze all pages and
    build structured memory (characters, events, timeline, important objects).

    Returns the service's assessment of what was (or wasn't) rebuilt.
    """
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return story_service.rebuild_memory_from_ai(manga_id=manga_id)


@app.get("/api/story/ai/chapter-context/{manga_id}/{chapter_id}", response_model=dict[str, Any])
def get_ai_chapter_context(
    manga_id: str,
    chapter_id: str,
) -> dict[str, Any]:
    """Get chapter context structured for AI/VLM consumption.

    Returns OCR-extracted text organized by page, suitable for passing
    to an LLM/VLM for story understanding. Never fabricates content.

    The returned data contains only actual OCR-extracted text with page references.
    When an LLM/VLM provider is configured, this endpoint's data can be passed
    to the provider for story understanding (characters, actions, dialogue, etc.).

    Returns:
        dict with chapter context organized by page number.
    """
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return story_service.get_ai_chapter_context(manga_id=manga_id, chapter_id=chapter_id)


@app.get("/api/story/progress/{manga_id}", response_model=StoryProgress | None)
def get_story_progress(manga_id: str) -> StoryProgress | None:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return story_service.get_progress(manga_id)


@app.post("/api/story/progress/{manga_id}", response_model=StoryProgress)
def save_story_progress(manga_id: str, progress: StoryProgress) -> StoryProgress:
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return story_service.save_progress(manga_id, progress)


# ===========================================================================
# Settings
# ===========================================================================
def _settings_out() -> SettingsOut:
    """Build a response model that never exposes raw API keys."""
    s = settings_service.get()
    base = s.to_dict()
    # Remove fields we set explicitly below (and never leak secrets).
    for key in (
        "analysis_cache",
        "ai_provider",
        "gemini_provider",
        "gemini_enabled",
        "gemini_model",
        "gemini_model_status",
        "grok_provider",
        "grok_enabled",
        "grok_model",
        "consent_mode",
    ):
        base.pop(key, None)
    return SettingsOut(
        **base,
        ai_provider=s.ai_provider,
        gemini_provider=s.gemini_provider,
        gemini_enabled=s.gemini_enabled,
        gemini_model=s.gemini_model,
        gemini_api_key_set=bool(s.gemini_api_key),
        gemini_api_key_masked=settings_service.masked_api_key("gemini_api_key"),
        grok_provider=s.grok_provider,
        grok_enabled=s.grok_enabled,
        grok_model=s.grok_model,
        grok_api_key_set=bool(s.grok_api_key),
        grok_api_key_masked=settings_service.masked_api_key("grok_api_key"),
        consent_mode=s.consent_mode,
        gemini_model_status=settings_service.model_status(),
        supported_gemini_models=settings_service.supported_gemini_models(),
        secure_storage=settings_service.secure_storage_available(),
        analysis_cache_size=len(s.analysis_cache),
    )


@app.get("/api/settings", response_model=SettingsOut)
def get_settings() -> SettingsOut:
    return _settings_out()


@app.get("/api/settings/storage", response_model=StorageInfo)
def storage_info() -> StorageInfo:
    info = settings_service.storage_info()
    return StorageInfo(**info)


@app.get("/api/settings/{key}")
def get_setting(key: str) -> dict[str, Any]:
    s = settings_service.get()
    if not hasattr(s, key):
        raise HTTPException(status_code=404, detail=f"Unknown setting: {key}")
    if key in ("gemini_api_key", "grok_api_key"):
        # Never return the raw key.
        return {
            "key": key,
            "value": settings_service.masked_api_key(key),
            "set": bool(getattr(s, key)),
        }
    return {"key": key, "value": getattr(s, key)}


def _forget_gemini_problems() -> None:
    """Another key: what Google said about the old one no longer applies."""
    from . import gemini_health, gemini_quota
    gemini_quota.clear()
    gemini_health.note_success()


@app.put("/api/settings/{key}")
def set_setting(key: str, req: SettingUpdate) -> dict[str, Any]:
    s = settings_service.get()
    if not hasattr(s, key):
        raise HTTPException(status_code=404, detail=f"Unknown setting: {key}")

    if key in ("gemini_api_key", "grok_api_key"):
        try:
            settings_service.set_api_key(key, str(req.value or ""))
        except RuntimeError as e:
            raise HTTPException(status_code=503, detail=str(e)) from e
        if key == "gemini_api_key":
            _forget_gemini_problems()
        return {
            "key": key,
            "value": settings_service.masked_api_key(key),
            "set": bool(getattr(settings_service.get(), key)),
        }

    if key == "gemini_model" and req.value != s.gemini_model:
        from . import gemini_health
        gemini_health.note_success()  # the pause was about the other model

    if key == "consent_mode" and req.value not in ("none", "session", "persistent"):
        raise HTTPException(
            status_code=400,
            detail="consent_mode must be one of: none, session, persistent",
        )

    if key == "reading_direction":
        # "auto" = no choice: the pages decide, and the usual default when they do not.
        if req.value not in ("auto", "ltr", "rtl"):
            raise HTTPException(status_code=400, detail="reading_direction must be one of: auto, ltr, rtl")
        chosen = req.value != "auto"
        settings_service.update(reading_direction_chosen=chosen, **({"reading_direction": req.value} if chosen else {}))
        return {"key": key, "value": req.value}

    if key == "tts_engine" and req.value not in ("browser", "mithi"):
        raise HTTPException(
            status_code=400,
            detail="tts_engine must be one of: browser, mithi",
        )
    if key == "mithi_language" and str(req.value).lower() not in ("hi", "en"):
        raise HTTPException(
            status_code=400,
            detail="mithi_language must be one of: hi, en",
        )
    if key == "mithi_voice" and str(req.value).lower() not in mithi_service.VOICE_IDS:
        raise HTTPException(
            status_code=400,
            detail="mithi_voice must be one of: " + ", ".join(mithi_service.VOICE_IDS),
        )
    if key == "mithi_gender_filter" and req.value not in ("all", "male", "female"):
        raise HTTPException(
            status_code=400,
            detail="mithi_gender_filter must be one of: all, male, female",
        )
    if key in ("mithi_language", "mithi_voice"):
        req.value = str(req.value).lower()
    if key in ("response_language", "narration_language"):
        from .story_service import SUPPORTED_LANGUAGES

        if req.value not in SUPPORTED_LANGUAGES:
            raise HTTPException(
                status_code=400,
                detail=f"{key} must be one of: {', '.join(SUPPORTED_LANGUAGES)}",
            )
    _ranges = {"narration_rate": (0.25, 4.0), "narration_pitch": (0.5, 2.0), "narration_volume": (0.0, 1.0)}
    if key in _ranges:
        lo, hi = _ranges[key]
        try:
            num = float(req.value)
        except (TypeError, ValueError):
            num = float("nan")
        if not (lo <= num <= hi):
            raise HTTPException(status_code=400, detail=f"{key} must be between {lo} and {hi}")

    # Type coercion based on current value.
    current = getattr(s, key)
    value = req.value
    if isinstance(current, bool):
        value = bool(value)
    elif isinstance(current, int):
        value = int(value)
    elif isinstance(current, float):
        value = float(value)
    settings_service.update(**{key: value})
    return {"key": key, "value": getattr(settings_service.get(), key)}


@app.delete("/api/settings/gemini_api_key")
def delete_gemini_key() -> dict[str, Any]:
    """Explicit remove-key operation. Also clears cached AI analysis."""
    settings_service.clear_api_key("gemini_api_key")
    _forget_gemini_problems()
    settings_service.clear_analysis_cache()
    return {"ok": True, "set": False}


# ===========================================================================
# AI provider status / connection test
# ===========================================================================
@app.get("/api/ai/status")
def ai_status() -> dict[str, Any]:
    """Honest provider status. Configured != verified != vision-tested."""
    from . import api_usage

    s = settings_service.get()
    key_set = bool(s.gemini_api_key)
    consent = s.consent_mode in ("session", "persistent")
    sdk = GEMINI_SDK_AVAILABLE
    selected_status = settings_service.model_status(s.gemini_model)
    return {
        "provider": "gemini",
        "model": s.gemini_model,
        "supported_models": settings_service.supported_gemini_models(),
        "model_status": settings_service.model_status(),
        "selected_model_status": selected_status,
        "last_answers": api_usage.last_answers(),
        "selected_model_verified": bool(selected_status.get("text_verified")),
        "selected_model_vision_verified": bool(selected_status.get("vision_verified")),
        "api_key_set": key_set,
        "secure_storage": settings_service.secure_storage_available(),
        "sdk_installed": sdk,
        "consent_granted": consent,
        "consent_mode": s.consent_mode,
        "grok_enabled": s.grok_enabled,
        "configured": bool(key_set and sdk),
        "vision_ready": bool(
            key_set and sdk and consent
            and selected_status.get("vision_verified")
        ),
        "note": (
            "API key saved. Use Test connection to verify the key with Google."
            if key_set else "No Gemini API key configured."
        ),
    }


@app.post("/api/ai/gemini/test")
def test_gemini_connection() -> dict[str, Any]:
    """Make a real, minimal Gemini call to verify the saved key and model id.

    This is a text-only request; it does NOT send any manga image and does not
    require image consent. A success here means "key + model id work", not
    "vision works". Exactly one request: a failure is reported, not repeated.
    """
    s = settings_service.get()
    if not s.gemini_api_key:
        return {"ok": False, "status": "not_configured",
                "error": "No Gemini API key configured."}
    if not GEMINI_SDK_AVAILABLE:
        return {"ok": False, "status": "sdk_missing",
                "error": "google-genai SDK is not installed in the backend environment."}

    from . import api_usage, gemini_limits

    model = s.gemini_model  # chosen at the click; another choice meanwhile is not what was tested
    t0 = time.monotonic()
    with api_usage.feature("model_test"), gemini_limits.explicit_test():
        # One click = one request; also the way to ask again after a quota or key stop.
        res = gemini_generate_text(
            s.gemini_api_key, model, "Reply with exactly the word: OK"
        )
    ms = round((time.monotonic() - t0) * 1000)
    # An answer that Google stopped or cut still proves the key and the model.
    if res.get("ok") or res.get("error") in ("content_blocked", "reply_cut_short"):
        settings_service.record_model_status(
            model, text_verified=True, status="connected", error="", ms=ms
        )
        return {
            "ok": True,
            "status": "connected",
            "model": model,
            "ms": ms,
            "text_verified": True,
            "reply": str(res.get("text", ""))[:80],
            "note": "Key + model id verified. Vision still requires image consent.",
        }

    status = str(res.get("error", "error"))
    detail = str(res.get("detail", ""))
    outcome = test_outcome(res)
    # A busy server, a time limit or a used-up quota does not undo an earlier
    # real answer (23 Dec: one 504 turned a working model into "Not verified").
    entry = settings_service.record_model_status(
        model, text_verified=None if outcome["temporary"] else False, status=status, error=detail,
        origin=outcome["origin"], ms=ms,
    )
    return {"ok": False, "status": status, "model": model, "ms": ms,
            "text_verified": bool(entry.get("text_verified")), "error": detail, **outcome}


@app.post("/api/ai/gemini/test-vision")
async def test_gemini_vision(manga_id: str = Body(...), page_number: int = Body(1)) -> dict[str, Any]:
    """Send one real manga page image to Gemini. Requires consent.

    Returns the structured analysis plus an explicit ``vision_verified`` flag.
    Only a genuine provider response sets that flag to true. The result is
    recorded per model so status stays honest across restarts.
    """
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")

    s = settings_service.get()
    if not s.gemini_api_key:
        return {"ok": False, "vision_verified": False, "status": "not_configured",
                "error": "No Gemini API key configured."}
    if s.consent_mode not in ("session", "persistent"):
        return {"ok": False, "vision_verified": False, "status": "consent_required",
                "error": "External image consent not granted. Grant it in Settings → Privacy."}

    cached = ocr_service._load_cache(manga_id, page_number)  # type: ignore[attr-defined]
    ocr_text = cached.text if cached else ""

    from . import gemini_limits

    model = s.gemini_model
    t0 = time.monotonic()
    with gemini_limits.explicit_test():  # one click = one request
        result = await story_service.analyze_page(
            manga_id=manga_id,
            chapter_id=None,
            page_number=page_number,
            ocr_text=ocr_text or "",
            lang=s.response_language or "en",
            # Never from the saved analysis: until 23 Dec a page analysed before
            # marked the selected model as verified without asking it anything.
            fresh=True,
        )
    ms = round((time.monotonic() - t0) * 1000)
    verified = bool(result.get("available"))
    outcome = {} if verified else test_outcome(result.pop("failure", None) or {"error": "vision_failed", "not_sent": True})
    error_text = "" if verified else " ".join(result.get("notes") or []) or "vision test failed"
    settings_service.record_model_status(
        model,
        # A new model is vision-verified only by reading a number in a picture (model_check).
        vision_verified=None if model in CANDIDATE_GEMINI_MODELS else True if verified else None if outcome["temporary"] else False,
        status="vision_verified" if verified else "vision_failed",
        error=error_text,
        origin=str(outcome.get("origin") or ""),
        ms=ms,
    )
    return {
        "ok": verified,
        "vision_verified": verified,
        "status": "vision_verified" if verified else "vision_failed",
        "model": model,
        "ms": ms,
        **outcome,
        **({"error": error_text} if error_text else {}),
        "page_number": page_number,
        "analysis": result,
    }


@app.post("/api/ai/gemini/verify-model")
async def verify_gemini_model_endpoint(
    model: str = Body(...),
    manga_id: str | None = Body(None),
    page_number: int = Body(1),
) -> dict[str, Any]:
    """Verify one specific model id: a real text call, then (if consented) a
    real image call. Records the honest result per model. Does not change the
    active model setting.
    """
    if model in CANDIDATE_GEMINI_MODELS:
        from . import model_check
        return await asyncio.to_thread(model_check.check, model)
    if manga_id and library_service.get(manga_id) is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    s = settings_service.get()
    return await asyncio.to_thread(
        verify_gemini_model_service,
        model,
        manga_id,
        int(page_number or 1),
        s.response_language or "en",
    )

# ===========================================================================
# Local Mithi v2 Flash TTS (offline; no cloud speech service)
# ===========================================================================
@app.get("/api/tts/mithi/status")
def mithi_tts_status() -> dict[str, Any]:
    """Honest model/dependency/device status. Never downloads anything."""
    return mithi_service.status()


@app.post("/api/tts/mithi/install")
def mithi_tts_install(reset: bool = Query(False)) -> dict[str, Any]:
    """Start the model download in the background (idempotent).

    Files go to ``models/mithi-v2-flash`` inside this project. Existing manga,
    OCR, progress, story and settings data are untouched.
    """
    mithi_service.install(reset=bool(reset))
    return mithi_service.status()


@app.get("/api/tts/mithi/install/status")
def mithi_tts_install_status() -> dict[str, Any]:
    s = mithi_service.status()
    return {
        "installed": s["installed"],
        "installed_bytes": s["installed_bytes"],
        "install": s["install"],
        "dependencies_ready": s["dependencies_ready"],
        "missing_dependencies": s["missing_dependencies"],
        "available": s["available"],
        "reasons": s["reasons"],
    }


# Ids of synthesis requests the listener abandoned (in memory, bounded).
_MITHI_CANCELLED: dict[str, float] = {}
_MITHI_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")


@app.post("/api/ai/gemini/cancel-waiting")
def gemini_cancel_waiting(kind: str = Body(..., embed=True), id: str = Body(..., embed=True),
                          session: str | None = Body(None, embed=True)) -> dict[str, Any]:
    """A reader was left or stopped: its Gemini requests that are still waiting are
    dropped. One already sent finishes, and its answer is saved for later."""
    from . import gemini_limits
    if kind not in ("story", "book", "magic") or not 0 < len(id) <= 100:
        raise HTTPException(status_code=422, detail="Unknown reader.")
    gemini_limits.cancel_waiting(_reader_scope(kind, id, session))
    return {"ok": True}


@app.get("/api/ai/gemini/quota-status")
def gemini_quota_status() -> dict[str, Any]:
    """The Gemini problem active NOW for the selected model (``problems``: every
    model with one). Reading it makes no Gemini request and changes nothing, so
    a refresh neither creates nor revives a warning. Plus today's
    request counts as MangaVerse counted them. Google does not tell apps how
    much quota is left, so no "remaining" number is given."""
    from . import api_usage, gemini_health, gemini_limits, gemini_quota
    s = settings_service.get()
    has_key = bool(s.gemini_api_key)  # without a key there is nothing to warn about
    out = dict(gemini_quota.status(s.gemini_model)) if has_key else {"state": "ok"}
    out["problems"] = gemini_quota.active_problems() if has_key else {}
    out["health"] = gemini_health.status()
    try:
        rows = api_usage.summary(1)["today"]
        out["today"] = {k: sum(int(r.get(k) or 0) for r in rows)
                        for k in ("requests", "failed", "rate_limited", "cache_hits", "retries", "timeouts",
                                  "abandoned", "cancelled", "held_busy")}
        # Sent and not answered yet: in no other number (23 Dec: "2 requests
        # sent" was shown while a third one was on its way).
        out["today"]["running"] = gemini_limits.gate_status()["active"]
    except Exception:  # noqa: BLE001 - counts are optional
        out["today"] = None
    out["remaining_known"] = False
    return out


@app.post("/api/tts/mithi/synthesize")
async def mithi_tts_synthesize(req: MithiSynthesizeRequest) -> dict[str, Any]:
    """Generate narration audio locally for a page, cached by content."""
    text = (req.text or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="No narration text was provided.")
    if len(text) > 12000:
        raise HTTPException(
            status_code=400,
            detail="Narration text is too long for one page (limit 12000 characters).",
        )
    if req.manga_id:
        entry = library_service.get(req.manga_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Manga not found")
        if req.page_number is not None:
            total = _total_page_count(entry)
            if req.page_number < 1 or req.page_number > total:
                raise HTTPException(
                    status_code=400,
                    detail=f"page_number must be between 1 and {total}.",
                )
    # Generation is one-at-a-time. When the page changes, the narrator
    # cancels its pending requests by id: their turn is then skipped instead
    # of delaying the audio the listener is waiting for (measured on the
    # owner's PC: 21 s queued behind pages nobody would hear). The browser's
    # own disconnect is not visible here (the LAN-guard middleware wraps the
    # request), so cancellation is explicit.
    rid = req.request_id if req.request_id and _MITHI_ID_RE.match(req.request_id) else None
    try:
        return await run_in_threadpool(
            mithi_service.synthesize,
            text,
            lang=req.language,
            voice=req.voice,
            manga_id=req.manga_id,
            page_number=req.page_number,
            force=bool(req.force),
            cancelled=(lambda: rid in _MITHI_CANCELLED) if rid else None,
        )
    except mithi_service.SynthesisCancelled as exc:
        # The client is gone; this status is never seen by anyone.
        raise HTTPException(status_code=499, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        # Model missing / dependencies missing / load failure: honest 503.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    finally:
        if rid:
            _MITHI_CANCELLED.pop(rid, None)


@app.post("/api/tts/mithi/cancel")
def mithi_tts_cancel(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """The listener moved on: skip these requests if they are still queued
    (one already generating finishes; nothing else is affected)."""
    ids = payload.get("request_ids") or []
    if not isinstance(ids, list):
        raise HTTPException(status_code=422, detail="request_ids must be a list")
    now = time.time()
    for k in [k for k, v in list(_MITHI_CANCELLED.items()) if now - v > 600]:  # see _import_progress
        _MITHI_CANCELLED.pop(k, None)
    n = 0
    for rid in ids[:64]:
        if isinstance(rid, str) and _MITHI_ID_RE.match(rid):
            _MITHI_CANCELLED[rid] = now
            n += 1
    return {"cancelled": n}


@app.post("/api/tts/mithi/warmup")
def mithi_tts_warmup(lang: str = Query("hi")) -> dict[str, Any]:
    """Load Mithi ahead of the first narration (no audio file is written)."""
    try:
        return mithi_service.warmup(lang)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/tts/mithi/preview")
def mithi_tts_preview(req: MithiPreviewRequest) -> dict[str, Any]:
    """Short, clearly-synthetic voice sample (never manga content)."""
    try:
        return mithi_service.preview(lang=req.language, voice=req.voice)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/api/tts/mithi/audio/{audio_id}")
def mithi_tts_audio(audio_id: str) -> Response:
    try:
        path = mithi_service.resolve_audio(audio_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Audio not found") from exc
    # Served without the start-of-clip click (the cached file is not changed).
    return Response(
        content=mithi_service.declick_wav(path.read_bytes()),
        media_type="audio/wav",
        headers={"Cache-Control": "public, max-age=31536000, immutable"},
    )


@app.post("/api/tts/mithi/benchmark")
def mithi_tts_benchmark(req: MithiBenchmarkRequest) -> dict[str, Any]:
    """Measure real CPU/CUDA speed. Writes data/audio/mithi/benchmark.json."""
    if req.device not in ("cpu", "cuda"):
        raise HTTPException(status_code=400, detail="device must be cpu or cuda")
    try:
        return mithi_service.benchmark_devices(
            req.device, sentences=max(1, min(int(req.sentences or 3), 10))
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
