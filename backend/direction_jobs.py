"""Reading-direction check of a new comic, in the background (22 Dec 2026).

The check (reading_direction.detect) reads the lettering of several pages with
four OCR models: 5-9 s for most books, over 20 s for large scans. It used to
run inside the import, so opening waited for it. Now the book opens at once
with the default direction and ``meta["direction_pending"]``:

* the result is stored on the library entry, and moves the reading-progress
  record's direction only when the reader has not chosen a direction;
* the page, the zoom and everything else in the progress are never touched;
* OCR, whose dialogue order depends on the direction, waits for the result
  (``for_reading``), so nothing is saved in the wrong order;
* a check interrupted by closing the app starts again when the book is used;
* deleting the book cancels it;
* a comic imported before this check existed (22 Dec 2026) was never looked at
  and is read left to right, also a Japanese one. It is looked at once when it
  is opened, and the result is only OFFERED (``suggestion``): nothing the
  reader is used to changes by itself (kept apart from ``direction_detection``,
  which also decides the book's language and with it the saved narration).
"""
from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

from . import reading_direction, user_data
from .library import library_service, _manga_dir
from .progress import progress_service

logger = logging.getLogger(__name__)

COMICINFO = "ComicInfo.xml"
WAIT_S = 60.0  # the check itself stops after reading_direction.DETECT_BUDGET_S
_jobs: dict[str, "_Job"] = {}
_guard = threading.Lock()
_one_at_a_time = threading.Lock()  # it already uses several processes itself


class _Cancelled(Exception):
    pass


class _Job:
    def __init__(self) -> None:
        self.done = threading.Event()
        self.cancelled = False
        self.files = threading.Lock()  # held only while a page file is open

    def read(self, path: Path) -> bytes:
        with self.files:
            if self.cancelled:
                raise _Cancelled
            return path.read_bytes()


def pending(entry: Any) -> bool:
    return bool(entry is not None and (entry.meta or {}).get("direction_pending"))


def never_checked(entry: Any) -> bool:
    """An older comic whose pages were never asked for their direction."""
    meta = (entry.meta or {}) if entry is not None else {}
    if entry is None or meta.get("direction_pending") or meta.get("direction_detection") or meta.get("direction_offer"):
        return False
    pages = _manga_dir(entry.manga_id) / "pages"
    return pages.is_dir() and any(p.stem.startswith("page-") for p in pages.iterdir())


def suggestion(manga_id: str) -> str | None:
    """The direction the pages show, when an older book is read the other way."""
    entry = library_service.get(manga_id)
    meta = (entry.meta or {}) if entry is not None else {}
    found = meta.get("direction_offer") or {}
    if not found.get("detected") or found.get("kind") != "comic":
        return None
    return found["direction"] if found["direction"] != (chosen_by_reader(manga_id) or for_reading(manga_id, wait=False)) else None


def ensure(manga_id: str) -> threading.Event | None:
    """Start the check of a book that still needs one (or return the running one)."""
    if not pending(library_service.get(manga_id)):
        return None
    return _start(manga_id)


def look(manga_id: str) -> bool:
    """Look at an older book once, in the background. True while it runs."""
    if not never_checked(library_service.get(manga_id)):
        return False
    _start(manga_id)
    return True


def _start(manga_id: str) -> threading.Event:
    with _guard:
        job = _jobs.get(manga_id)
        if job is None:
            job = _jobs[manga_id] = _Job()
            threading.Thread(target=_run, args=(manga_id, job), daemon=True, name="reading-direction").start()
    return job.done


def cancel(manga_id: str) -> None:
    """Before the book's files are moved or deleted: no page file stays open."""
    with _guard:
        job = _jobs.get(manga_id)
    if job is not None:
        job.cancelled = True
        with job.files:
            pass


def chosen_by_reader(manga_id: str) -> str | None:
    """The direction saved with the reading position (the RTL/LTR button)."""
    return (user_data.get_book(manga_id).get("position") or {}).get("direction")


def for_reading(manga_id: str, wait: bool = True) -> str:
    """The direction dialogue is ordered with. Waits for a running check
    unless the reader has chosen a direction."""
    if wait and pending(library_service.get(manga_id)) and not chosen_by_reader(manga_id):
        done = ensure(manga_id)
        if done is not None:
            done.wait(WAIT_S)
    prog = progress_service.get(manga_id)
    entry = library_service.get(manga_id)
    return (prog.reading_direction if prog else None) or ((entry.meta or {}) if entry else {}).get("reading_direction", "ltr")


def _run(manga_id: str, job: _Job) -> None:
    try:
        with _one_at_a_time:
            entry = library_service.get(manga_id)
            older = never_checked(entry)
            if job.cancelled or not (pending(entry) or older):
                return
            folder = _manga_dir(manga_id)
            pages = sorted(p for p in (folder / "pages").iterdir() if p.is_file() and p.stem.startswith("page-"))
            info_file = folder / COMICINFO
            comicinfo = job.read(info_file) if info_file.is_file() else None
            info = reading_direction.detect(pages, comicinfo, read_file=job.read)
            if info.get("source_language") == "zh" and not (info.get("chinese_script") or {}).get("variant"):
                from . import chinese_script

                info["chinese_script"] = chinese_script.from_pictures(pages, read_file=job.read)
            if job.cancelled:
                return
            if older:
                library_service.update_meta(manga_id, {"direction_offer": info})
                return
            library_service.update_meta(manga_id, {"reading_direction": info["direction"], "direction_detection": info,
                                                   "direction_pending": None})
            if not chosen_by_reader(manga_id):
                progress_service.set_direction(manga_id, info["direction"])
    except Exception as e:  # noqa: BLE001 - the default direction stays; tried again at the next opening
        if not job.cancelled:
            logger.warning("Background reading-direction check failed for %s: %s", manga_id, e)
    finally:
        with _guard:
            _jobs.pop(manga_id, None)
        job.done.set()


def save_progress(manga_id: str, reading_direction: str | None, **fields: Any) -> Any:
    """Save reading progress. ``reading_direction`` None = the reader has not
    chosen one: an existing record keeps its direction, a new one starts with
    the book's own, also when the check finishes at this very moment."""
    is_new = reading_direction is None and progress_service.get(manga_id) is None
    saved = progress_service.upsert(
        manga_id, reading_direction=for_reading(manga_id, wait=False) if is_new else reading_direction, **fields)
    if is_new:
        entry = library_service.get(manga_id)
        own = (entry.meta or {}).get("reading_direction") if entry else None
        if own and own != saved.reading_direction:
            progress_service.set_direction(manga_id, own)
            saved.reading_direction = own
    return saved
