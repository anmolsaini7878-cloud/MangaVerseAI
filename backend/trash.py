"""Recently deleted books (recoverable delete).

Deleting a book MOVES its own files into ``data/_trash/<manga_id>/`` instead of
erasing them:

- the library entry (``entry.json``)
- ``data/manga/<id>/``: pages, cover, OCR text and your corrections
- the app's managed copy of the file in ``uploads/`` (and its sidecar)
- reading progress, personal data (bookmarks, notes, highlights, queues, stats)
- Story Mode data (narration cache, memory, summaries)

A book of the Books reader (``kind: "book"``) is one folder, ``data/books/<id>/``:
its text and pictures, translations, place, bookmarks, notes and names.

Restore moves them back to the same places. "Delete forever" erases the trash
folder. Nothing is purged automatically.

Not recoverable (they live in shared files and are removed on delete, as
before): translation history, Reading Assistant Q&A, the book's entries in the
global reading history, and regenerable Mithi audio cache.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import DATA_DIR, UPLOAD_DIR, PROJECT_ROOT, is_within

TRASH_DIR: Path = DATA_DIR / "_trash"
_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_LOCK = threading.RLock()


class TrashError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _slot(manga_id: str) -> Path:
    if not _ID_RE.match(manga_id or ""):
        raise TrashError(f"Invalid manga id: {manga_id!r}")
    p = (TRASH_DIR / manga_id).resolve()
    if not is_within(TRASH_DIR.resolve(), p):
        raise TrashError("Invalid trash path")
    return p


def _book_paths(manga_id: str, entry: Any) -> dict[str, Path]:
    """Every per-book location that is moved, keyed by its name inside the slot."""
    from .library import _manga_dir
    from .progress import PROGRESS_DIR
    from .story_service import STORY_DIR
    from .user_data import _book_path

    paths: dict[str, Path] = {
        "manga": _manga_dir(manga_id),
        "progress.json": PROGRESS_DIR / f"{manga_id}.json",
        "userdata.json": _book_path(manga_id),
        "story": STORY_DIR / manga_id,
    }
    if entry is not None and entry.stored_path:
        sp = Path(entry.stored_path)
        try:
            safe = is_within(UPLOAD_DIR.resolve(), sp.resolve()) or is_within(PROJECT_ROOT.resolve(), sp.resolve())
        except OSError:
            safe = False
        if safe:
            paths["upload_file"] = sp
            paths["upload_meta"] = sp.with_suffix(".json")
    return paths


def move_to_trash(manga_id: str) -> dict[str, Any]:
    """Move a library book into the trash. Returns the trash record."""
    from . import direction_jobs
    from .library import library_service

    with _LOCK:
        entry = library_service.get(manga_id)
        if entry is None:
            raise TrashError("Manga not found")
        slot = _slot(manga_id)
        direction_jobs.cancel(manga_id)
        if slot.exists():  # an older trashed copy of the same id: replace it
            shutil.rmtree(slot, ignore_errors=True)
        slot.mkdir(parents=True)
        moved: dict[str, str] = {}
        for name, src in _book_paths(manga_id, entry).items():
            if src.exists():
                shutil.move(str(src), str(slot / name))
                moved[name] = str(src)
        record = {
            "manga_id": manga_id,
            "title": entry.title,
            "page_count": entry.page_count or entry.total_pages,
            "source_type": entry.source_type,
            "deleted_at": _now(),
            "moved": moved,  # name in slot -> original absolute path
            "entry": entry.to_dict(),
        }
        (slot / "entry.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
        library_service.remove_from_index(manga_id)
        return {k: v for k, v in record.items() if k not in ("moved", "entry")}


def move_book_to_trash(book_id: str) -> dict[str, Any]:
    """Move a book of the Books reader into the trash. Returns the trash record."""
    from . import books

    with _LOCK, books._lock:  # noqa: SLF001 - no place is saved into a folder that is moving
        src = books.BOOKS_DIR / book_id
        slot = _slot(book_id)
        book = books._read_json(src / "book.json", None)  # noqa: SLF001
        if not book:
            raise TrashError("Book not found")
        if (slot / "book").exists():  # it can hold notes this copy does not have
            raise TrashError("An earlier copy of this book is already in Recently deleted. Delete that one forever "
                             "first, or restore it: the two then change places.")
        slot.mkdir(parents=True, exist_ok=True)
        record = {"manga_id": book_id, "kind": "book", "title": book.get("title") or "Untitled",
                  "page_count": len(book.get("chapters") or []), "source_type": book.get("format", ""),
                  "deleted_at": _now(), "moved": {"book": str(src)}}
        try:
            (slot / "entry.json").write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            os.rename(src, slot / "book")  # the whole folder or nothing of it
        except OSError as e:
            shutil.rmtree(slot, ignore_errors=True)
            raise TrashError("A file of this book is in use just now. Nothing was removed; try again in a moment.") from e
        return {k: v for k, v in record.items() if k != "moved"}


def list_trash() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not TRASH_DIR.is_dir():
        return out
    for d in TRASH_DIR.iterdir():
        f = d / "entry.json"
        if d.is_dir() and _ID_RE.match(d.name) and f.is_file():
            try:
                rec = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            out.append({**{k: rec.get(k) for k in ("manga_id", "title", "page_count", "source_type", "deleted_at")},
                        "kind": rec.get("kind") or "manga"})
    out.sort(key=lambda r: r.get("deleted_at") or "", reverse=True)
    return out


def restore(manga_id: str) -> dict[str, Any]:
    """Move a trashed book back. Refuses if anything would be overwritten."""
    from .library import MangaEntry, library_service

    with _LOCK:
        slot = _slot(manga_id)
        f = slot / "entry.json"
        if not f.is_file():
            raise TrashError("Not in Recently deleted")
        rec = json.loads(f.read_text(encoding="utf-8"))
        if rec.get("kind") == "book":
            return _restore_book(manga_id, slot, rec)
        if library_service.get(manga_id) is not None:
            raise TrashError("A book with this id is already in the library")
        moves = []
        for name, original in (rec.get("moved") or {}).items():
            src, dst = slot / name, Path(original)
            if not src.exists():
                continue
            if dst.exists():
                raise TrashError(f"Cannot restore: {dst.name} already exists")
            moves.append((src, dst))
        for src, dst in moves:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
        library_service.restore_to_index(MangaEntry.from_dict(rec["entry"]))
        shutil.rmtree(slot, ignore_errors=True)
        return {"manga_id": manga_id, "title": rec.get("title"), "restored": True}


def _restore_book(book_id: str, slot: Path, rec: dict[str, Any]) -> dict[str, Any]:
    """The folder goes back. A copy imported again meanwhile takes its place in
    the trash, so neither copy's notes and place are lost."""
    from . import books

    dst, now = books.BOOKS_DIR / book_id, slot / "book_now"
    with books._lock:  # noqa: SLF001
        again = dst.exists()
        try:
            if again:
                os.rename(dst, now)
            try:
                dst.parent.mkdir(parents=True, exist_ok=True)
                os.rename(slot / "book", dst)
            except OSError:
                if again:
                    os.rename(now, dst)
                raise
            if again:
                os.rename(now, slot / "book")
        except OSError as e:
            raise TrashError("A file of this book is in use just now. Nothing was changed; try again in a moment.") from e
        if again:
            (slot / "entry.json").write_text(json.dumps({**rec, "deleted_at": _now()}, ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            shutil.rmtree(slot, ignore_errors=True)
    return {"manga_id": book_id, "title": rec.get("title"), "restored": True, "swapped": again}


def purge(manga_id: str) -> bool:
    """Delete forever."""
    with _LOCK:
        slot = _slot(manga_id)
        if not slot.is_dir():
            return False
        shutil.rmtree(slot)
        return True


def purge_all() -> int:
    n = 0
    for rec in list_trash():
        if purge(rec["manga_id"]):
            n += 1
    return n
