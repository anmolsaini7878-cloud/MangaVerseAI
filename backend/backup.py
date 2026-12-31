"""Export / import of personal reading data (Part 27).

Exported: reading progress, exact positions, bookmarks, highlights, notes,
narration queues, pronunciation dictionaries, character-voice maps, story
memory, story progress, content-cleaning overrides, OCR corrections (corrected
text + preserved original) and non-secret preferences.

Never exported: API keys (they live only in DPAPI/OS storage), the AI analysis
cache, manga page images or the original files (back those up by copying the
files you imported).

Import is **non-destructive**:
* the current data is snapshotted to ``data/_backups/auto-<ts>.json`` first;
* items are merged by id; for single records (position, progress, memory) the
  newer timestamp wins, so an old backup never overwrites newer reading data;
* books that are not in this library are reported and skipped.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import safe_io, user_data
from .config import DATA_DIR

FORMAT = "mangaverse-backup"
VERSION = 1
AUTO_DIR: Path = DATA_DIR / "_backups"
MAX_IMPORT_BYTES = 50 * 1024 * 1024

_PREF_EXCLUDE = {"analysis_cache", "gemini_api_key", "grok_api_key", "gemini_model_status"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _read_json(p: Path) -> Any:
    # Busy is an error, not "nothing there": what is there may be newer than the backup.
    try:
        return safe_io.read_json(p, None)
    except safe_io.FileCorrupt:
        return None


def _book_export(manga_id: str, title: str, page_count: int) -> dict[str, Any]:
    from .library import _manga_dir
    from .ocr_service import ocr_service
    from .progress import progress_service
    from .story_service import STORY_DIR

    prog = progress_service.get(manga_id)
    corrections: dict[str, Any] = {}
    for n in range(1, max(0, page_count) + 1):
        original = ocr_service.load_original(manga_id, n)
        if original is None:
            continue  # only corrected pages have an original snapshot
        cur = ocr_service._load_cache(manga_id, n)  # noqa: SLF001
        corrections[str(n)] = {"corrected": cur.text if cur else "", "original": original.text}
    sdir = STORY_DIR / manga_id
    try:
        mdir = _manga_dir(manga_id)
        overrides = _read_json(mdir / "content_overrides.json") or {}
    except Exception:  # noqa: BLE001
        overrides = {}
    return {
        "title": title,
        "page_count": page_count,
        "progress": prog.to_dict() if prog else None,
        "userdata": user_data.get_book(manga_id),
        "story_memory": _read_json(sdir / "intel_memory.json"),
        "story_progress": _read_json(sdir / "progress.json"),
        "content_overrides": overrides,
        "ocr_corrections": corrections,
    }


def export_all() -> dict[str, Any]:
    from .library import library_service
    from .settings import settings_service

    books = {
        e.manga_id: _book_export(e.manga_id, e.title, e.page_count or 0)
        for e in library_service.list_manga()
    }
    prefs = {k: v for k, v in settings_service.get().to_dict().items() if k not in _PREF_EXCLUDE}
    glob = user_data.get_global()
    return {
        "format": FORMAT,
        "version": VERSION,
        "created_at": _now(),
        "contains_api_keys": False,
        "books": books,
        "global": {"pronunciations": glob.get("pronunciations", []),
                   "history": glob.get("history", []),
                   "onboarding": glob.get("onboarding", {})},
        "preferences": prefs,
    }


class BackupError(ValueError):
    pass


def _has_key_field(v: Any) -> bool:
    """A field of that name, not the words in somebody's note."""
    if isinstance(v, dict):
        return any(k in ("gemini_api_key", "grok_api_key") for k in v) or any(_has_key_field(x) for x in v.values())
    return isinstance(v, list) and any(_has_key_field(x) for x in v)


def validate(doc: Any) -> dict[str, Any]:
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise BackupError("Not a MangaVerse backup file.")
    if int(doc.get("version") or 0) > VERSION:
        raise BackupError("This backup was made by a newer MangaVerse version.")
    if not isinstance(doc.get("books", {}), dict):
        raise BackupError("Backup 'books' section is malformed.")
    if _has_key_field(doc):
        raise BackupError("Backup unexpectedly contains API-key fields; refusing to import it.")
    return doc


def _merge_list(cur: list[dict[str, Any]], incoming: list[Any]) -> tuple[list[dict[str, Any]], int]:
    ids = {x.get("id") for x in cur if isinstance(x, dict)}
    added = 0
    for item in incoming or []:
        if isinstance(item, dict) and item.get("id") and item["id"] not in ids:
            cur.append(item)
            ids.add(item["id"])
            added += 1
    return cur, added


def _newer(a: dict[str, Any] | None, b: dict[str, Any] | None, *keys: str) -> bool:
    """True if ``b`` is strictly newer than ``a`` by the first key present."""
    if not b:
        return False
    if not a:
        return True
    for k in keys:
        if a.get(k) is not None or b.get(k) is not None:
            return str(b.get(k) or "") > str(a.get(k) or "")
    return False


def import_backup(doc: Any, dry_run: bool = False) -> dict[str, Any]:
    """The whole file is gone through once without writing: one malformed book
    in it is found before the first book is changed, not after."""
    try:
        report = _merge(doc, True)
    except BackupError:
        raise
    except (TypeError, ValueError, KeyError, AttributeError) as e:
        raise BackupError("This backup is malformed. Nothing was changed.") from e
    return report if dry_run else _merge(doc, False)


def _merge(doc: Any, dry_run: bool) -> dict[str, Any]:
    from .library import _manga_dir, library_service
    from .ocr_service import OcrPageResult, ocr_service
    from .progress import progress_service
    from .story_service import STORY_DIR

    doc = validate(doc)
    report: dict[str, Any] = {"dry_run": dry_run, "books": {}, "skipped_books": [], "snapshot": None}
    if not dry_run:
        AUTO_DIR.mkdir(parents=True, exist_ok=True)
        snap = AUTO_DIR / f"auto-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
        snap.write_text(json.dumps(export_all(), ensure_ascii=False), encoding="utf-8")
        report["snapshot"] = str(snap.name)

    for manga_id, b in doc.get("books", {}).items():
        entry = library_service.get(manga_id)
        if entry is None or not isinstance(b, dict):
            report["skipped_books"].append({"manga_id": manga_id, "title": (b or {}).get("title"),
                                            "reason": "not in this library"})
            continue
        r: dict[str, Any] = {"title": entry.title}
        cur = user_data.get_book(manga_id)
        inc = b.get("userdata") or {}
        for coll in ("bookmarks", "highlights", "notes", "pronunciations", "saved_queues"):
            merged, added = _merge_list(list(cur.get(coll, [])), inc.get(coll, []))
            cur[coll] = merged
            r[coll] = added
        if _newer(cur.get("position"), inc.get("position"), "client_ts", "updated_at"):
            cur["position"] = inc["position"]
            r["position"] = "restored"
        if _newer(cur.get("queue"), inc.get("queue"), "updated_at") and (inc.get("queue") or {}).get("items"):
            cur["queue"] = inc["queue"]
            r["queue"] = "restored"
        st, ist = cur.get("stats", {}), inc.get("stats", {}) or {}
        st["furthest_page"] = max(int(st.get("furthest_page") or 0), int(ist.get("furthest_page") or 0))
        for k in ("seconds_read", "narration_seconds"):
            st[k] = max(float(st.get(k) or 0), float(ist.get(k) or 0))
        cur["stats"] = st
        for k in ("character_voices", "story_prefs", "flags"):
            if inc.get(k) and not cur.get(k):
                cur[k] = inc[k]

        prog_in = b.get("progress")
        prog_cur = progress_service.get(manga_id)
        if prog_in and _newer(prog_cur.to_dict() if prog_cur else None, prog_in, "updated_at"):
            r["progress"] = "restored"
            if not dry_run:
                progress_service.upsert(manga_id, chapter_id=prog_in.get("chapter_id"),
                                        page_number=int(prog_in.get("page_number") or 1),
                                        percent=float(prog_in.get("percent") or 0),
                                        reading_direction=prog_in.get("reading_direction") or "ltr",
                                        completed=bool(prog_in.get("completed")))

        sdir = STORY_DIR / manga_id
        for name, key in (("intel_memory.json", "story_memory"), ("progress.json", "story_progress")):
            incoming = b.get(key)
            existing = _read_json(sdir / name)
            if isinstance(incoming, dict) and (existing is None or _newer(existing, incoming, "updated_at", "last_segment_at")):
                r[key] = "restored"
                if not dry_run:
                    sdir.mkdir(parents=True, exist_ok=True)
                    safe_io.write_json(sdir / name, incoming)

        overrides = b.get("content_overrides")
        if isinstance(overrides, dict) and overrides:
            p = _manga_dir(manga_id) / "content_overrides.json"
            existing = _read_json(p) or {}
            added = {k: v for k, v in overrides.items() if k not in existing}
            r["content_overrides"] = len(added)
            if added and not dry_run:
                existing.update(added)
                safe_io.write_json(p, existing)

        corrections = b.get("ocr_corrections") or {}
        restored = 0
        for page_s, c in corrections.items():
            try:
                n = int(page_s)
            except ValueError:
                continue
            if not (1 <= n <= (entry.page_count or 0)) or not isinstance(c, dict):
                continue
            if ocr_service.load_original(manga_id, n) is not None:
                continue  # this page already has the user's own correction here
            restored += 1
            if not dry_run:
                original = OcrPageResult(page_number=n, text=str(c.get("original", "")), source="ocr",
                                         notes=["Original OCR (restored from backup)"])
                ocr_service.save_original(original, manga_id)
                ocr_service._save_cache(  # noqa: SLF001
                    OcrPageResult(page_number=n, text=str(c.get("corrected", "")), source="ocr",
                                  notes=["User-corrected text", "Restored from backup"]),
                    manga_id,
                )
        r["ocr_corrections"] = restored
        if not dry_run:
            path = user_data._book_path(manga_id)  # noqa: SLF001
            with user_data._LOCK:  # noqa: SLF001
                user_data._write(path, cur)  # noqa: SLF001
        report["books"][manga_id] = r

    g = doc.get("global") or {}
    if not dry_run:
        def merge_global(d):
            d["pronunciations"], added = _merge_list(d.get("pronunciations", []), g.get("pronunciations", []))
            report["global_pronunciations"] = added
        user_data._mutate_global(merge_global)  # noqa: SLF001
    return report
