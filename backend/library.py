"""Manga library service (local-first, safe storage).

Catalogues imported manga (PDF, CBZ, ZIP, image folders). Every manga lives
inside the project under `data/manga/<manga_id>/`. The catalog index is kept in
`data/library/index.json`. Nothing is written outside the project; user data is
preserved; deletions remove only this app's own files.
"""
from __future__ import annotations

import json
import shutil
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR, PROJECT_ROOT, UPLOAD_DIR, is_within
from . import safe_io

LIBRARY_DIR: Path = DATA_DIR / "library"
MANGA_DIR: Path = DATA_DIR / "manga"
INDEX_PATH: Path = LIBRARY_DIR / "index.json"

# Supported source file types.
PDF_EXT = {".pdf"}
CBZ_EXT = {".cbz"}
ZIP_EXT = {".zip"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tiff", ".gif"}

MAX_MANGA_DISPLAY_NAME = 200


class LibraryError(Exception):
    """Raised for library operation failures."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _safe_name(name: str) -> str:
    """Display-safe name (never used as a path component)."""
    name = (name or "manga").replace("\x00", "").strip()
    name = "".join(ch for ch in name if ord(ch) >= 32)
    if not name:
        name = "manga"
    return name[:MAX_MANGA_DISPLAY_NAME]


def _manga_dir(manga_id: str) -> Path:
    if not _is_valid_manga_id(manga_id):
        raise LibraryError(f"Invalid manga id: {manga_id!r}")
    d = (MANGA_DIR / manga_id).resolve()
    if not is_within(MANGA_DIR.resolve(), d):
        raise LibraryError("Manga dir escapes library root")
    return d


def _is_valid_manga_id(manga_id: str) -> bool:
    return bool(manga_id) and all(c in "abcdef0123456789" for c in manga_id) and len(manga_id) == 32


def ensure_dirs() -> None:
    LIBRARY_DIR.mkdir(parents=True, exist_ok=True)
    MANGA_DIR.mkdir(parents=True, exist_ok=True)


def _load_index() -> dict[str, dict[str, Any]]:
    ensure_dirs()
    return safe_io.read_saved(INDEX_PATH, {}, tries=5)


def _save_index(index: dict[str, dict[str, Any]]) -> None:
    ensure_dirs()
    # Unique temp file + lock + retry: a fixed ".json.tmp" shared by two saves
    # failed with WinError 32 / 2 (reproduced: 221 of 476 concurrent touches).
    safe_io.write_json(INDEX_PATH, index)


@dataclass
class MangaEntry:
    manga_id: str
    title: str
    source_type: str  # pdf | cbz | zip | images
    original_filename: str
    stored_path: str | None = None  # for pdf: the stored pdf path
    cover_path: str | None = None
    page_count: int = 0
    chapter_count: int = 0
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    last_opened_at: str | None = None
    progress_percent: float = 0.0
    current_page: int = 0
    total_pages: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "MangaEntry":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class LibraryService:
    """In-memory-ish library backed by persisted JSON index + per-manga dirs."""

    def __init__(self) -> None:
        ensure_dirs()
        self._lock = threading.RLock()
        self._index: dict[str, MangaEntry] = {
            mid: MangaEntry.from_dict(e) for mid, e in _load_index().items()
        }

    def _persist(self) -> None:
        # Snapshot and write together, so saves land in order and the index
        # is never iterated while another request adds or removes a manga.
        with self._lock:
            _save_index({mid: e.to_dict() for mid, e in list(self._index.items())})

    def list_manga(self) -> list[MangaEntry]:
        """Return manga sorted by last opened (newest first), then created."""
        return sorted(
            self._index.values(),
            key=lambda m: (m.last_opened_at or m.created_at, m.created_at),
            reverse=True,
        )

    def get(self, manga_id: str) -> MangaEntry | None:
        return self._index.get(manga_id)

    def create_entry(
        self,
        title: str,
        source_type: str,
        original_filename: str,
        stored_path: str | None = None,
        cover_path: str | None = None,
        page_count: int = 0,
        chapter_count: int = 0,
        meta: dict[str, Any] | None = None,
        manga_id: str | None = None,
    ) -> MangaEntry:
        if manga_id is None:
            manga_id = uuid.uuid4().hex
        if not _is_valid_manga_id(manga_id):
            raise LibraryError(f"Invalid manga id: {manga_id!r}")
        entry = MangaEntry(
            manga_id=manga_id,
            title=_safe_name(title),
            source_type=source_type,
            original_filename=_safe_name(original_filename),
            stored_path=stored_path,
            cover_path=cover_path,
            page_count=page_count,
            chapter_count=chapter_count,
            meta=meta or {},
        )
        self._index[manga_id] = entry
        self._persist()
        return entry

    def update_entry(self, manga_id: str, **fields: Any) -> MangaEntry:
        entry = self._index.get(manga_id)
        if entry is None:
            raise LibraryError(f"Manga not found: {manga_id}")
        for k, v in fields.items():
            if hasattr(entry, k):
                setattr(entry, k, v)
        entry.updated_at = _now()
        self._index[manga_id] = entry
        self._persist()
        return entry

    def update_meta(self, manga_id: str, changes: dict[str, Any]) -> MangaEntry:
        """Change some metadata keys in one step (None removes a key), so a
        background result and another change to the same book never undo each
        other."""
        with self._lock:
            entry = self._index.get(manga_id)
            if entry is None:
                raise LibraryError(f"Manga not found: {manga_id}")
            meta = {**(entry.meta or {}), **changes}
            return self.update_entry(manga_id, meta={k: v for k, v in meta.items() if v is not None or k not in changes})

    def touch(self, manga_id: str, current_page: int | None = None, total_pages: int | None = None) -> MangaEntry:
        """Mark manga as opened; optionally update reading progress page."""
        entry = self._index.get(manga_id)
        if entry is None:
            raise LibraryError(f"Manga not found: {manga_id}")
        entry.last_opened_at = _now()
        if current_page is not None:
            entry.current_page = max(0, current_page)
        if total_pages is not None:
            entry.total_pages = max(0, total_pages)
        if entry.total_pages > 0:
            entry.progress_percent = round(100.0 * entry.current_page / entry.total_pages, 2)
        else:
            entry.progress_percent = 0.0
        self._index[manga_id] = entry
        self._persist()
        return entry

    def delete_manga(self, manga_id: str) -> None:
        entry = self._index.pop(manga_id, None)
        if entry is None:
            raise LibraryError(f"Manga not found: {manga_id}")
        # Remove the manga directory (pages, cover, meta).
        mdir = _manga_dir(manga_id)
        if mdir.is_dir() and is_within(MANGA_DIR.resolve(), mdir):
            shutil.rmtree(mdir, ignore_errors=True)
        # For PDFs stored in uploads/, remove the stored file + sidecar.
        if entry.stored_path:
            try:
                p = Path(entry.stored_path)
                if p.is_file() and (is_within(UPLOAD_DIR.resolve(), p.resolve()) or is_within(PROJECT_ROOT.resolve(), p.resolve())):
                    p.unlink(missing_ok=True)
                meta_p = p.with_suffix(".json")
                if meta_p.is_file():
                    meta_p.unlink(missing_ok=True)
            except OSError:
                pass
        self._persist()

    def remove_from_index(self, manga_id: str) -> None:
        """Drop an entry WITHOUT deleting files (used by the trash, which has
        already moved the book's files away)."""
        if self._index.pop(manga_id, None) is not None:
            self._persist()

    def restore_to_index(self, entry: MangaEntry) -> None:
        """Put a trashed entry back (files already moved back by the trash)."""
        if not _is_valid_manga_id(entry.manga_id):
            raise LibraryError(f"Invalid manga id: {entry.manga_id!r}")
        entry.updated_at = _now()
        self._index[entry.manga_id] = entry
        self._persist()

    def set_cover(self, manga_id: str, cover_path: str | None) -> None:
        self.update_entry(manga_id, cover_path=cover_path)


# Singleton
library_service = LibraryService()
