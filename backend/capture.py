"""Browser-extension capture endpoint (Magic Copy-Paste, Stage 4).

Security model (owner-approved):
- Pairing: the app's Settings page creates a random token, shown once. Only its
  SHA-256 is stored (data/capture_pairing.json). Pairing can only be requested
  by the app itself (its own origin), never by a website or by the extension.
- Every capture request needs ``Authorization: Bearer <token>`` AND an
  ``Origin: chrome-extension://<32 a-p>`` header. The first extension that
  authenticates is bound; any other extension origin is refused afterwards.
  Websites cannot send a chrome-extension Origin, so a web page can never
  import into the library even if it guessed the endpoint.
- Limits: images per request, bytes per image, bytes per request, requests
  per minute. Images are identified by magic bytes; anything else is refused.
- Nothing is fetched by the server: the extension sends only image bytes the
  user's own browser already loaded on the page the user chose to capture.
- Captured pages are packed into a CBZ and imported through the existing
  ``/api/library/import`` code path (same validation, duplicate detection).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import tempfile
import threading
import time
import zipfile
from collections import deque
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile

from . import safe_io
from .config import CORS_ORIGINS, DATA_DIR

router = APIRouter()

PAIRING_FILE = DATA_DIR / "capture_pairing.json"
MAX_CAPTURE_IMAGES = 500
MAX_CAPTURE_IMAGE_BYTES = 30 * 1024 * 1024
MAX_CAPTURE_TOTAL_BYTES = 1024 * 1024 * 1024
MAX_REQUESTS_PER_MINUTE = 20
_EXT_ORIGIN = re.compile(r"^chrome-extension://[a-p]{32}$")
MAX_CAPTURE_TEXT_BYTES = 8 * 1024 * 1024
_lock = threading.Lock()
_recent: deque[float] = deque()
# What the extension delivered, so the OPEN app can say so (in memory only;
# titles and ids, never page content). Read only by the app's own origin.
_events: deque[dict[str, Any]] = deque(maxlen=50)
_event_seq = 0


def _note_event(kind: str, item_id: str, title: str, count: int, created: bool, **extra: Any) -> None:
    global _event_seq
    with _lock:
        _event_seq += 1
        _events.append({"seq": _event_seq, "kind": kind, "id": item_id, "title": title[:200], "count": count,
                        "created": created, "at": time.time(), **extra})

_MAGIC = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF8", ".gif"),
    (b"BM", ".bmp"),
)


def image_ext(data: bytes) -> str | None:
    """Real image type from the bytes (names and claimed types are ignored)."""
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    for magic, ext in _MAGIC:
        if data.startswith(magic):
            return ext
    return None


def _read_state() -> dict[str, Any]:
    return safe_io.read_saved(PAIRING_FILE, {})


def _write_state(state: dict[str, Any]) -> None:
    safe_io.write_json(PAIRING_FILE, state)


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _app_origin_ok(request: Request) -> bool:
    """Pair/unpair only from the app itself (or a local tool without Origin)."""
    origin = request.headers.get("origin")
    if origin is None:
        return True
    if origin in CORS_ORIGINS:
        return True
    # The app served from this same server (e.g. on the LAN, or through the
    # dev proxy, which keeps the Host header): same host AND port. Comparing
    # the hostname alone let any other local site (another port) pass.
    host = (request.headers.get("host") or "").strip().lower()
    o = urlsplit(origin)
    return o.scheme in ("http", "https") and bool(host) and o.netloc.lower() == host


def _rate_limit() -> None:
    now = time.monotonic()
    with _lock:
        while _recent and now - _recent[0] > 60:
            _recent.popleft()
        if len(_recent) >= MAX_REQUESTS_PER_MINUTE:
            raise HTTPException(status_code=429, detail="Too many capture requests. Wait a minute.")
        _recent.append(now)


def authorize(request: Request) -> None:
    """Token + extension origin check; binds the first extension that pairs."""
    origin = request.headers.get("origin") or ""
    if not _EXT_ORIGIN.match(origin):
        raise HTTPException(status_code=403, detail="Only the MangaVerse browser extension may use this endpoint.")
    auth = request.headers.get("authorization") or ""
    token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
    with _lock:
        state = _read_state()
        stored = state.get("token_sha256")
        if not stored or not token or not hmac.compare_digest(stored, _hash(token)):
            raise HTTPException(status_code=401, detail="Not paired. Create a pairing code in MangaVerse Settings.")
        bound = state.get("extension_origin")
        if bound and not hmac.compare_digest(bound, origin):
            raise HTTPException(status_code=403, detail="This pairing code belongs to a different extension.")
        if not bound:
            state["extension_origin"] = origin
            _write_state(state)


@router.get("/api/capture/pairing")
def pairing_status(request: Request) -> dict[str, Any]:
    if not _app_origin_ok(request):
        raise HTTPException(status_code=403, detail="Not allowed from this origin.")
    s = _read_state()
    return {"paired": bool(s.get("token_sha256")), "created_at": s.get("created_at"),
            "extension_bound": bool(s.get("extension_origin"))}


@router.post("/api/capture/pairing")
def create_pairing(request: Request) -> dict[str, Any]:
    """New pairing code (replaces the old one). The code is returned only now."""
    if not _app_origin_ok(request):
        raise HTTPException(status_code=403, detail="Not allowed from this origin.")
    token = "mvp_" + secrets.token_urlsafe(32)
    with _lock:
        _write_state({"token_sha256": _hash(token), "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                      "extension_origin": None})
    return {"token": token}


@router.delete("/api/capture/pairing")
def remove_pairing(request: Request) -> dict[str, Any]:
    if not _app_origin_ok(request):
        raise HTTPException(status_code=403, detail="Not allowed from this origin.")
    with _lock:
        if PAIRING_FILE.exists():
            _write_state({})
    return {"paired": False}


CAPTURE_API = 4  # 4: picture layers, empty placeholders, capture diagnostics


@router.post("/api/capture/hello")
def hello(request: Request) -> dict[str, Any]:
    """Connection test from the extension popup."""
    authorize(request)
    from .config import WEB_URL

    return {"ok": True, "app": "MangaVerse AI", "web_url": WEB_URL, "max_images": MAX_CAPTURE_IMAGES,
            "max_image_bytes": MAX_CAPTURE_IMAGE_BYTES, "max_total_bytes": MAX_CAPTURE_TOTAL_BYTES,
            "extension_version": extension_version_on_disk(),
            # What this server understands of a capture; the extension warns
            # when MangaVerse is still running older code (restart needed).
            "capture_api": CAPTURE_API}


def extension_version_on_disk() -> str | None:
    """Version of the extension files in the project folder (MV_EXTENSION_DIR
    overrides), so the popup can say when a newer version is waiting. Only the
    version string is read; nothing is executed or sent anywhere."""
    import os
    from pathlib import Path

    from .config import PROJECT_ROOT

    d = Path(os.environ.get("MV_EXTENSION_DIR") or PROJECT_ROOT / "extension")
    try:
        v = json.loads((d / "manifest.json").read_text(encoding="utf-8")).get("version")
    except (OSError, ValueError, AttributeError):
        return None
    return v if isinstance(v, str) and re.fullmatch(r"\d{1,5}(\.\d{1,5}){0,3}", v) else None


def _safe_title(title: str) -> str:
    t = re.sub(r"[^\w .,()\[\]'-]+", " ", title or "", flags=re.UNICODE)
    t = re.sub(r"\s+", " ", t).strip(" .")[:120]
    return t or "Captured chapter"


@router.post("/api/capture/import", status_code=201)
async def capture_import(request: Request, files: list[UploadFile] = File(...),
                         title: str = Form("")) -> Any:
    authorize(request)
    _rate_limit()
    if not files:
        raise HTTPException(status_code=422, detail="No images were sent.")
    if len(files) > MAX_CAPTURE_IMAGES:
        raise HTTPException(status_code=413, detail=f"Too many images (max {MAX_CAPTURE_IMAGES}).")
    pages: list[tuple[str, bytes]] = []
    seen: set[str] = set()
    total = 0
    skipped = 0
    for f in files:
        data = await f.read(MAX_CAPTURE_IMAGE_BYTES + 1)
        if len(data) > MAX_CAPTURE_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="An image is larger than 30 MB.")
        ext = image_ext(data)
        if ext is None:
            raise HTTPException(status_code=415, detail="Only PNG, JPEG, WebP, GIF and BMP images are accepted.")
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            skipped += 1
            continue
        seen.add(digest)
        total += len(data)
        if total > MAX_CAPTURE_TOTAL_BYTES:
            raise HTTPException(status_code=413, detail="The capture is larger than 1 GB.")
        pages.append((ext, data))

    from starlette.datastructures import UploadFile as _Upload
    from . import main as _main  # late import: main registers this router

    width = max(4, len(str(len(pages))))
    tmp = tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024)
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED) as z:
        for i, (ext, data) in enumerate(pages, start=1):
            info = zipfile.ZipInfo(f"page-{i:0{width}d}{ext}", date_time=(2026, 1, 1, 0, 0, 0))
            z.writestr(info, data)
    tmp.seek(0)
    upload = _Upload(file=tmp, filename=f"{_safe_title(title)}.cbz")
    try:
        result = await _main.import_manga(files=[upload], allow_duplicate=False, import_id=None)
    finally:
        tmp.close()
    out = result.model_dump() if hasattr(result, "model_dump") else dict(result)
    out["duplicates_removed"] = skipped
    mid = str(out.get("manga_id") or out.get("id") or "")
    if mid:
        _note_event("manga", mid, str(out.get("title") or title or "Captured chapter"), len(pages), True,
                    duplicates_removed=skipped)
    return out


@router.post("/api/capture/text", status_code=201)
async def capture_text(request: Request) -> Any:
    """A novel chapter the user chose to capture: the page's visible article
    HTML (or plain text). Stored as a book through the same parser as a paste;
    nothing is fetched, no script in it is ever run."""
    authorize(request)
    _rate_limit()
    try:
        declared = int(request.headers.get("content-length") or 0)
    except ValueError:
        declared = 0
    if declared > MAX_CAPTURE_TEXT_BYTES:
        raise HTTPException(status_code=413, detail="The captured text is larger than 8 MB.")
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > MAX_CAPTURE_TEXT_BYTES:
            raise HTTPException(status_code=413, detail="The captured text is larger than 8 MB.")
    if len(raw) > MAX_CAPTURE_TEXT_BYTES:
        raise HTTPException(status_code=413, detail="The captured text is larger than 8 MB.")
    try:
        body = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise HTTPException(status_code=422, detail="Send JSON: {title, html, text, url}.") from e
    if not isinstance(body, dict):
        raise HTTPException(status_code=422, detail="Send JSON: {title, html, text, url}.")
    html = str(body.get("html") or "")
    text = str(body.get("text") or "")
    title = _safe_title(str(body.get("title") or ""))
    if not html.strip() and not text.strip():
        raise HTTPException(status_code=422, detail="No text was captured.")
    from . import books

    result = books.import_text(text=text, title=title if title != "Captured chapter" else "", html=html)
    _note_event("book", result["book_id"], result.get("title", title), result.get("chapter_count", 0),
                bool(result.get("created")))
    return result


@router.get("/api/capture/events")
def capture_events(request: Request, after: int = 0) -> dict[str, Any]:
    """For the open app: captures that arrived after ``after``."""
    if not _app_origin_ok(request):
        raise HTTPException(status_code=403, detail="Not allowed from this origin.")
    with _lock:
        return {"seq": _event_seq, "events": [e for e in _events if e["seq"] > after]}

