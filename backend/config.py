"""Application configuration and filesystem safety.

The library, settings and logs live in the person's own data folder
(data_location.py), never in the program folder. No API keys here. Tesseract is the only external binary used, and it is
located on the local machine (never downloaded or installed by this app).
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from .data_location import library_root

# Project root = parent of this file's directory.
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

# Data locations: the person's own data folder, outside the program. The
# environment overrides exist so the test-suite (and portable installs) can use
# an isolated directory and never touch a real user's library.
_DATA, _UPLOADS = os.environ.get("MANGAVERSE_DATA_DIR"), os.environ.get("MANGAVERSE_UPLOAD_DIR")
_ROOT: Path | None = None if _DATA and _UPLOADS else library_root(PROJECT_ROOT)
UPLOAD_DIR: Path = Path(_UPLOADS) if _UPLOADS else _ROOT / "uploads"  # type: ignore[operator]
DATA_DIR: Path = Path(_DATA) if _DATA else _ROOT / "data"  # type: ignore[operator]
# The launcher's logs of the two programs (they can name books).
LOG_DIR: Path = DATA_DIR / "logs" if _DATA else _ROOT / "logs"  # type: ignore[operator]
PAGES_DIR: Path = DATA_DIR / "pages"
AUDIO_DIR: Path = DATA_DIR / "audio"
MANGA_DIR: Path = DATA_DIR / "manga"

APP_NAME = "MangaVerse AI"
APP_VERSION = "2.1.1"

# Hard limit for uploaded PDFs (bytes). Override with MANGAVERSE_MAX_UPLOAD_BYTES.
MAX_UPLOAD_BYTES: int = int(os.environ.get("MANGAVERSE_MAX_UPLOAD_BYTES", str(100 * 1024 * 1024)))

# Maximum number of pages we will OCR in one request (safety bound).
MAX_OCR_PAGES_PER_REQUEST: int = int(os.environ.get("MANGAVERSE_MAX_OCR_PAGES", "20"))

# Languages this app offers for OCR/narration. Actual availability is checked
# against the installed Tesseract language data at runtime; nothing is assumed.
SUPPORTED_OCR_LANGS = ("eng", "hin", "jpn", "jpn_vert", "chi_sim", "chi_tra", "chi_sim_vert", "chi_tra_vert", "kor", "spa")

# Project-local Tesseract language data (git-ignored). When it holds at least
# eng.traineddata, the backend points ONLY its own Tesseract processes at it
# (TESSDATA_PREFIX set in-process); nothing system-wide is changed. Otherwise
# the Tesseract install's own tessdata is used.
LOCAL_TESSDATA_DIR: Path = Path(os.environ.get("MANGAVERSE_TESSDATA_DIR") or (PROJECT_ROOT / "models" / "tessdata"))
DEFAULT_OCR_LANG = "eng+hin"

# CORS origins for the local Vite frontend.
CORS_ORIGINS = [
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "http://127.0.0.1:5174",
    "http://localhost:5174",
    "http://127.0.0.1:4173",
    "http://localhost:4173",
]

# The app's page address (the Vite frontend), told to the paired browser
# extension so its "Open in MangaVerse" button opens the right page.
WEB_URL = os.environ.get("MV_WEB_URL") or "http://127.0.0.1:5173"

# Common Windows install locations for Tesseract 5.x.
TESSERACT_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
]

PDF_MAGIC = b"%PDF-"

# Supported manga source formats.
SUPPORTED_IMPORT_EXTS = {".pdf", ".cbz", ".zip", ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}
PDF_EXT = {".pdf"}
CBZ_EXT = {".cbz"}
ZIP_EXT = {".zip"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}


def is_real_image(head: bytes) -> bool:
    """True when the first bytes are a PNG, JPEG, WebP, GIF, BMP or TIFF
    signature. File names and claimed types are never trusted (Part 11)."""
    return (head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff")
            or (head[:4] == b"RIFF" and head[8:12] == b"WEBP") or head.startswith(b"GIF8")
            or head.startswith(b"BM") or head[:4] in (b"II*\x00", b"MM\x00*"))


ARCHIVE_EXT = {".cbz", ".zip"}
MAX_IMPORT_FILES = 50
MAX_IMPORT_TOTAL_BYTES = 500 * 1024 * 1024  # 500 MB total import cap
MAX_SINGLE_IMPORT_BYTES = MAX_UPLOAD_BYTES  # per-file cap same as upload
# Archive (CBZ/ZIP) extraction guards against zip bombs.
MAX_ARCHIVE_MEMBERS = int(os.environ.get("MANGAVERSE_MAX_ARCHIVE_MEMBERS", "5000"))
MAX_ARCHIVE_UNCOMPRESSED_BYTES = int(
    os.environ.get("MANGAVERSE_MAX_ARCHIVE_UNCOMPRESSED_BYTES", str(8 * 1024 * 1024 * 1024))
)
MAX_ARCHIVE_RATIO = 200  # images barely compress; >200:1 is not a real comic page
# Large CBZ/ZIP imports are read from the upload's own temp file and extracted
# page by page to disk (never held in RAM), so the cap is about disk space, not
# memory. Free disk space is checked against the archive's declared size first.
MAX_ARCHIVE_IMPORT_BYTES = int(os.environ.get("MANGAVERSE_MAX_ARCHIVE_IMPORT_BYTES", str(4 * 1024 * 1024 * 1024)))
IMPORT_DISK_RESERVE_BYTES = 512 * 1024 * 1024  # always leave this much free

# Reader defaults.
DEFAULT_READER_MODE = "single"  # single | double | vertical
DEFAULT_READING_DIRECTION = "ltr"  # ltr | rtl
DEFAULT_ZOOM = 1.2
THUMBNAIL_SIZE = (400, 400)


def ensure_dirs() -> None:
    """Create required local directories. Never touches anything outside the data folder."""
    for d in (UPLOAD_DIR, PAGES_DIR, AUDIO_DIR, MANGA_DIR, DATA_DIR):
        d.mkdir(parents=True, exist_ok=True)


def find_tesseract() -> str | None:
    """Locate the Tesseract executable. Honest: returns None if not found.

    Order: TESSERACT_CMD env var -> PATH -> common Windows install dirs.
    We never download, install, or modify security policy to find it.
    """
    env = os.environ.get("TESSERACT_CMD")
    if env:
        p = Path(env)
        if p.is_file():
            return str(p)
    which = shutil.which("tesseract")
    if which:
        return which
    for cand in TESSERACT_CANDIDATES:
        try:
            if cand and Path(cand).is_file():
                return cand
        except OSError:
            continue
    return None


def tessdata_dir(tesseract_cmd: str | None) -> Path | None:
    """Best-effort location of the tessdata directory for a tesseract binary."""
    env = os.environ.get("TESSDATA_PREFIX")
    if env and Path(env).is_dir():
        return Path(env)
    if tesseract_cmd:
        base = Path(tesseract_cmd).resolve().parent
        for cand in (base / "tessdata", base.parent / "tessdata", base / ".." / "tessdata"):
            try:
                cand = cand.resolve()
            except OSError:
                continue
            if cand.is_dir():
                return cand
    return None


def is_within(base: Path, target: Path) -> bool:
    """True if `target` (resolved) is `base` or inside it. Safe against `..`."""
    try:
        base_r = base.resolve()
        target_r = target.resolve()
    except OSError:
        return False
    try:
        target_r.relative_to(base_r)
        return True
    except ValueError:
        return False
