"""Book-level "Re-run OCR": refresh every page's OCR with the current engine
and reading-order logic, safely.

Safety rules (each page independently):
- the old OCR stays until the new result is saved (the cache write is atomic);
- a page that fails, or comes back empty, keeps its old OCR;
- a page with a user correction ("User-corrected text") is skipped and reported;
- only OCR cache files change: no manga files, progress, narration, audio,
  translations or settings are touched.

Job state is a small JSON file per book (data/ocr_rerun/<id>.json), written
after every page. A job that was running when the backend stopped is reported
as "interrupted" (never restarted automatically); Resume processes only the
pages not yet refreshed, which also retries failed pages.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from .config import DATA_DIR

JOBS_DIR: Path = DATA_DIR / "ocr_rerun"
CORRECTED_NOTE = "User-corrected text"

_lock = threading.Lock()
_running: dict[str, threading.Event] = {}  # manga_id -> cancel flag
_file_lock = threading.Lock()  # a state-file read never overlaps its replace


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _path(manga_id: str) -> Path:
    return JOBS_DIR / f"{manga_id}.json"


def _write(manga_id: str, job: dict[str, Any]) -> None:
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    p = _path(manga_id)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(job, ensure_ascii=False), encoding="utf-8")
    # Windows refuses to replace a file that is open elsewhere. Reads in this
    # process take the same lock, so they never collide with the replace; the
    # short bounded retry covers outside readers (antivirus, indexer). If every
    # attempt fails, PermissionError is raised and the previous file is intact.
    for attempt in range(20):
        try:
            with _file_lock:
                tmp.replace(p)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def _read(manga_id: str) -> dict[str, Any] | None:
    try:
        with _file_lock:
            raw = _path(manga_id).read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def status(manga_id: str) -> dict[str, Any]:
    job = _read(manga_id)
    if job is None:
        return {"state": "none"}
    with _lock:
        live = manga_id in _running
    if job.get("state") == "running" and not live:
        job["state"] = "interrupted"  # backend stopped mid-job; Resume continues
    return job


def start(
    manga_id: str,
    total_pages: int,
    *,
    resume: bool,
    lang: str,
    direction: str,
    page_image: Callable[[int], Path],
    ocr_page: Callable[..., Any],
    load_cache: Callable[[str, int], Any],
    engine: str = "tesseract",
) -> dict[str, Any]:
    """Start (or resume) the job in a background thread. Raises RuntimeError if
    one is already running for this book, or if resuming would mix engines
    (the earlier run used a different OCR engine)."""
    with _lock:
        if manga_id in _running:
            raise RuntimeError("OCR is already being re-run for this book.")
        cancel = threading.Event()
        _running[manga_id] = cancel
    try:
        prev = _read(manga_id) if resume else None
        if prev and (prev.get("engine") or "tesseract") != engine:
            raise RuntimeError(f"The earlier run used the {prev.get('engine') or 'tesseract'} OCR engine; "
                               f"start a new run instead of resuming with {engine}.")
        done = set(prev.get("done_pages", [])) if prev else set()
        skipped = set(prev.get("skipped_corrected", [])) if prev else set()
        kept = set(prev.get("kept_old", [])) if prev else set()
        job = {
            "state": "running", "total": total_pages, "lang": lang, "direction": direction, "engine": engine,
            "done_pages": sorted(done), "skipped_corrected": sorted(skipped), "kept_old": sorted(kept),
            "failed": {}, "current_page": None, "message": "Starting…",
            "started_at": (prev or {}).get("started_at") or _now(), "updated_at": _now(),
        }
        _write(manga_id, job)
    except Exception:
        with _lock:
            _running.pop(manga_id, None)
        raise
    todo = [n for n in range(1, total_pages + 1) if n not in done and n not in skipped and n not in kept]
    t = threading.Thread(
        target=_run, args=(manga_id, job, todo, cancel, lang, direction, page_image, ocr_page, load_cache, engine),
        daemon=True, name=f"ocr-rerun-{manga_id[:8]}",
    )
    t.start()
    return job


def cancel(manga_id: str) -> bool:
    with _lock:
        ev = _running.get(manga_id)
    if ev is None:
        return False
    ev.set()
    return True


def _run(manga_id, job, todo, cancel_ev, lang, direction, page_image, ocr_page, load_cache, engine="tesseract") -> None:
    try:
        for n in todo:
            if cancel_ev.is_set():
                job["state"] = "cancelled"
                job["message"] = "Cancelled. Pages already refreshed keep their new OCR; the rest keep their old OCR."
                break
            job["current_page"] = n
            job["message"] = f"Reading page {n} of {job['total']}…"
            _write(manga_id, {**job, "updated_at": _now()})
            try:
                old = load_cache(manga_id, n)
                if old is not None and CORRECTED_NOTE in (old.notes or []):
                    job["skipped_corrected"].append(n)  # never overwrite a user correction
                    continue
                img = page_image(n)
                res = ocr_page(manga_id, n, img, lang=lang, use_cache=False, force=True,
                               reading_direction=direction, **({} if engine == "tesseract" else {"engine": engine}))
                if (res.text or "").strip():
                    job["done_pages"].append(n)  # saved by ocr_page (atomic replace)
                else:
                    job["kept_old"].append(n)  # nothing readable: old OCR (if any) kept
                job["failed"].pop(str(n), None)
            except Exception as e:  # noqa: BLE001 - one page never stops the book
                job["failed"][str(n)] = f"{type(e).__name__}: {e}"[:200]
            job["updated_at"] = _now()
            _write(manga_id, job)
        else:
            job["state"] = "completed_with_errors" if job["failed"] else "completed"
            job["message"] = (f"{len(job['failed'])} page(s) failed and kept their old OCR; Resume retries them."
                              if job["failed"] else "All pages processed.")
    except Exception as e:  # noqa: BLE001
        job["state"] = "error"
        job["message"] = f"Stopped: {type(e).__name__}: {e}"[:300]
    finally:
        job["current_page"] = None
        job["updated_at"] = _now()
        try:
            _write(manga_id, job)
        finally:
            with _lock:
                _running.pop(manga_id, None)
