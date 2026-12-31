"""Reading progress service (local-first).

Persists reading progress per manga under `data/progress/`. Autosave on page
change, resume from last page, percent calculation, completion tracking.
"""
from __future__ import annotations

import json
import threading
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR, is_within
from . import safe_io

PROGRESS_DIR: Path = DATA_DIR / "progress"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _is_valid_manga_id(manga_id: str) -> bool:
    return bool(manga_id) and all(c in "abcdef0123456789" for c in manga_id) and len(manga_id) == 32


@dataclass
class Progress:
    manga_id: str
    chapter_id: str | None = None
    page_number: int = 1
    percent: float = 0.0
    reading_direction: str = "ltr"
    completed: bool = False
    last_read_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Progress":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


class ProgressError(Exception):
    pass


class ProgressService:
    def __init__(self) -> None:
        PROGRESS_DIR.mkdir(parents=True, exist_ok=True)
        # upsert is load -> change -> save; two at once (autosave + another tab)
        # lost one change, and shared a fixed temp file (WinError 32 / 2).
        self._lock = threading.Lock()

    def _path(self, manga_id: str) -> Path:
        if not _is_valid_manga_id(manga_id):
            raise ProgressError(f"Invalid manga id: {manga_id!r}")
        p = (PROGRESS_DIR / f"{manga_id}.json").resolve()
        if not is_within(PROGRESS_DIR.resolve(), p):
            raise ProgressError("Progress path escapes directory")
        return p

    def _load(self, manga_id: str) -> Progress | None:
        p = self._path(manga_id)
        if not p.is_file():
            return None
        try:
            data = safe_io.read_json(p, None)  # retries a briefly busy file
            return Progress.from_dict(data) if isinstance(data, dict) else None
        except safe_io.FileBusy:
            # Never report "no progress" for a file that is only busy: upsert
            # would then save a fresh record over the real one.
            raise
        except (OSError, safe_io.FileCorrupt, TypeError):
            return None

    def _save(self, progress: Progress) -> None:
        # Unique temp file + lock + retry on Windows sharing errors.
        safe_io.write_json(self._path(progress.manga_id), progress.to_dict())

    def get(self, manga_id: str) -> Progress | None:
        return self._load(manga_id)

    def upsert(self, *args: Any, **kwargs: Any) -> Progress:
        with self._lock:
            return self._upsert_unlocked(*args, **kwargs)

    def _upsert_unlocked(
        self,
        manga_id: str,
        chapter_id: str | None = None,
        page_number: int | None = None,
        percent: float | None = None,
        reading_direction: str | None = None,
        completed: bool | None = None,
    ) -> Progress:
        progress = self._load(manga_id)
        if progress is None:
            progress = Progress(manga_id=manga_id)
        if chapter_id is not None:
            progress.chapter_id = chapter_id
        if page_number is not None:
            progress.page_number = max(0, page_number)
        if percent is not None:
            progress.percent = max(0.0, min(100.0, percent))
        if reading_direction is not None:
            progress.reading_direction = reading_direction
        if completed is not None:
            progress.completed = completed
        progress.updated_at = _now()
        progress.last_read_at = _now()
        self._save(progress)
        return progress

    def set_direction(self, manga_id: str, reading_direction: str) -> None:
        """Only the direction of an existing record (page, times and percent stay)."""
        with self._lock:
            progress = self._load(manga_id)
            if progress is not None and progress.reading_direction != reading_direction:
                progress.reading_direction = reading_direction
                self._save(progress)

    def resume(self, manga_id: str) -> dict[str, Any] | None:
        """Return resume target or None if no progress recorded."""
        progress = self._load(manga_id)
        if progress is None:
            return None
        return {
            "manga_id": progress.manga_id,
            "chapter_id": progress.chapter_id,
            "page_number": progress.page_number,
            "percent": progress.percent,
            "reading_direction": progress.reading_direction,
            "completed": progress.completed,
            "last_read_at": progress.last_read_at,
        }

    def delete(self, manga_id: str) -> bool:
        p = self._path(manga_id)
        if p.is_file():
            try:
                p.unlink()
                return True
            except OSError:
                return False
        return False

    def list_all(self) -> list[Progress]:
        out: list[Progress] = []
        if PROGRESS_DIR.is_dir():
            for p in PROGRESS_DIR.glob("*.json"):
                try:
                    data = json.loads(p.read_text(encoding="utf-8"))
                    out.append(Progress.from_dict(data))
                except (OSError, json.JSONDecodeError, TypeError):
                    continue
        out.sort(key=lambda x: (x.last_read_at or "", x.updated_at or ""), reverse=True)
        return out


# Singleton
progress_service = ProgressService()
