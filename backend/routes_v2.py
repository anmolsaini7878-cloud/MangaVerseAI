"""API routes for the master-build features (mounted by ``backend.main``).

Content cleaning, library management, personal data (bookmarks, highlights,
notes, queues, position, stats, pronunciation, character voices), story
intelligence (memory, recap, summaries, region/text narration), LAN pairing
and backup/restore. Existing routes in ``main.py`` are unchanged.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, Body, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from . import backup as backup_mod
from . import full_backup
from . import content_filter, direction_jobs, lan, story_intel, tts_providers, user_data
from .library import _manga_dir, library_service
from .page_images import effective_page_count
from .progress import progress_service

router = APIRouter()


def _entry(manga_id: str):
    entry = library_service.get(manga_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Manga not found")
    return entry


def _total(manga_id: str) -> int:
    return effective_page_count(_entry(manga_id))


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError, OverflowError):
        raise HTTPException(status_code=422, detail="page must be a number") from None


def _page_ok(manga_id: str, page: int) -> int:
    total = _total(manga_id)
    if page < 1 or page > total:
        raise HTTPException(status_code=400, detail=f"page must be between 1 and {total}")
    return total


def _ud(fn, *args, **kwargs):
    """Run a user_data call, mapping validation errors to HTTP codes."""
    try:
        return fn(*args, **kwargs)
    except user_data.UserDataError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except user_data.StaleWriteError as e:
        raise HTTPException(status_code=409, detail={"message": "A newer version exists.",
                                                     "current": e.current}) from e
    except KeyError as e:
        raise HTTPException(status_code=404, detail="Item not found") from e


# ===========================================================================
# Content cleaning
# ===========================================================================


@router.get("/api/library/{manga_id}/pages/{page_number}/clean")
def get_clean_page(manga_id: str, page_number: int) -> dict[str, Any]:
    total = _page_ok(manga_id, page_number)
    return content_filter.clean_manga_page(manga_id, page_number, total).to_dict()


@router.post("/api/library/{manga_id}/pages/{page_number}/clean/override")
def override_clean_line(manga_id: str, page_number: int, line: str = Body(...),
                        action: str = Body(...)) -> dict[str, Any]:
    total = _page_ok(manga_id, page_number)
    try:
        content_filter.save_override(_manga_dir(manga_id), page_number, line, action)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return content_filter.clean_manga_page(manga_id, page_number, total).to_dict()


@router.delete("/api/library/{manga_id}/pages/{page_number}/clean/override")
def reset_clean_overrides(manga_id: str, page_number: int) -> dict[str, Any]:
    total = _page_ok(manga_id, page_number)
    content_filter.reset_overrides(_manga_dir(manga_id), page_number)
    return content_filter.clean_manga_page(manga_id, page_number, total).to_dict()


@router.post("/api/content/clean")
def clean_custom_text(text: str = Body(..., embed=True)) -> dict[str, Any]:
    if len(text) > 100000:
        raise HTTPException(status_code=400, detail="Text is too long (max 100000 characters)")
    return content_filter.clean_text(text).to_dict()


# ===========================================================================
# Library management
# ===========================================================================


@router.patch("/api/library/{manga_id}/flags")
def patch_library_flags(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.set_flags, manga_id,
               favorite=payload.get("favorite"), hidden=payload.get("hidden"),
               custom_title=payload.get("title"), clear_title=bool(payload.get("clear_title")))


@router.get("/api/library/{manga_id}/language")
def get_book_language(manga_id: str) -> dict[str, Any]:
    """The book's source language: the owner's choice, what the app would use
    (with its evidence), and the choices."""
    from . import book_language

    entry = _entry(manga_id)
    resolved = book_language.resolve(manga_id, book_language.facts(entry.meta))
    return {"choice": book_language.get_choice(manga_id), "resolved": resolved,
            "options": book_language.options()}


@router.put("/api/library/{manga_id}/language")
def put_book_language(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Set (or clear with null) the owner's choice of this book's language."""
    from . import book_language

    _entry(manga_id)
    _ud(book_language.set_choice, manga_id, payload.get("language"))
    return get_book_language(manga_id)


@router.get("/api/library/{manga_id}/pages/{page_number}/language")
def get_page_language(manga_id: str, page_number: int) -> dict[str, Any]:
    """One page's source language: the owner's choice for this page (books
    that mix languages), and what narration and OCR would use, with evidence."""
    from . import book_language

    entry = _entry(manga_id)
    if page_number < 1:
        raise HTTPException(status_code=422, detail="Invalid page number")
    return {"page": page_number, "choice": book_language.get_page_choice(manga_id, page_number),
            "resolved": book_language.resolve_source(manga_id, page_number,
                                                     book_language.facts(entry.meta)),
            "options": book_language.options()}


@router.put("/api/library/{manga_id}/pages/{page_number}/language")
def put_page_language(manga_id: str, page_number: int, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Set (or clear with null) the owner's language for one page. Saved OCR
    and narration are not changed; the next OCR or narration of the page uses it."""
    from . import book_language

    _entry(manga_id)
    _ud(book_language.set_page_choice, manga_id, page_number, payload.get("language"))
    return get_page_language(manga_id, page_number)


@router.get("/api/library/{manga_id}/deletion-impact")
def deletion_impact(manga_id: str) -> dict[str, Any]:
    """What a permanent delete would remove (shown before confirmation)."""
    entry = _entry(manga_id)
    from .story_service import STORY_DIR

    doc = user_data.get_book(manga_id)
    ocr_dir = _manga_dir(manga_id) / "ocr"
    ocr_pages = len(list(ocr_dir.glob("page-*.json"))) if ocr_dir.is_dir() else 0
    story_dir = STORY_DIR / manga_id
    return {
        "title": entry.title,
        "source_type": entry.source_type,
        "managed_file": bool(entry.stored_path),
        "bookmarks": len(doc.get("bookmarks", [])),
        "highlights": len(doc.get("highlights", [])),
        "notes": len(doc.get("notes", [])),
        "saved_queues": len(doc.get("saved_queues", [])),
        "ocr_pages_cached": ocr_pages,
        "has_progress": progress_service.get(manga_id) is not None,
        "story_files": len(list(story_dir.glob("*.json"))) if story_dir.is_dir() else 0,
        "note": (
            "Permanent delete removes the app's managed copy of this book and all data above. "
            "Files you imported from elsewhere on your computer are not touched. "
            "'Remove from library' only hides the book and keeps everything."
        ),
    }


# ===========================================================================
# Personal data
# ===========================================================================


@router.get("/api/userdata/{manga_id}")
def get_userdata(manga_id: str) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.get_book, manga_id)


@router.post("/api/userdata/{manga_id}/bookmarks", status_code=201)
def add_bookmark(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _page_ok(manga_id, _int(payload.get("page")))
    return _ud(user_data.add_bookmark, manga_id, payload.get("page"), payload.get("label", ""),
               payload.get("region"), payload.get("kind", "page"))


@router.post("/api/userdata/{manga_id}/highlights", status_code=201)
def add_highlight(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _page_ok(manga_id, _int(payload.get("page")))
    return _ud(user_data.add_highlight, manga_id, payload.get("page"), payload.get("text", ""),
               payload.get("color", "yellow"), payload.get("region"))


@router.post("/api/userdata/{manga_id}/notes", status_code=201)
def add_note(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _page_ok(manga_id, _int(payload.get("page")))
    return _ud(user_data.add_note, manga_id, payload.get("page"), payload.get("text"),
               payload.get("anchor_text", ""), payload.get("region"))


@router.patch("/api/userdata/{manga_id}/notes/{note_id}")
def edit_note(manga_id: str, note_id: str, text: str = Body(..., embed=True)) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.update_note, manga_id, note_id, text)


@router.delete("/api/userdata/{manga_id}/{collection}/{item_id}")
def delete_userdata_item(manga_id: str, collection: str, item_id: str) -> dict[str, Any]:
    _entry(manga_id)
    ok = _ud(user_data.delete_item, manga_id, collection, item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"deleted": True}


@router.get("/api/userdata/{manga_id}/queue")
def get_queue(manga_id: str) -> dict[str, Any]:
    _entry(manga_id)
    doc = _ud(user_data.get_book, manga_id)
    return {"queue": doc["queue"], "saved_queues": doc["saved_queues"]}


@router.put("/api/userdata/{manga_id}/queue")
def put_queue(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    total = _total(manga_id)
    items = payload.get("items")
    for item in items if isinstance(items, list) else []:  # anything else: refused below, in words
        for k in ("page_start", "page_end"):
            if isinstance(item, dict) and item.get(k) and _int(item[k]) > total:
                raise HTTPException(status_code=400, detail=f"{k} exceeds the book's {total} pages")
    return _ud(user_data.set_queue, manga_id, payload.get("items", []), payload.get("index", 0),
               payload.get("repeat_queue", False), payload.get("base_updated_at"))


@router.post("/api/userdata/{manga_id}/queue/save", status_code=201)
def save_queue(manga_id: str, name: str = Body(..., embed=True)) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.save_queue_as, manga_id, name)


@router.post("/api/userdata/{manga_id}/queue/load/{queue_id}")
def load_queue(manga_id: str, queue_id: str) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.load_saved_queue, manga_id, queue_id)


@router.put("/api/userdata/{manga_id}/position")
def put_position(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Exact position. Stale writes (older ``client_ts``) are rejected with
    ``accepted: false`` and the newer stored position is returned."""
    entry = _entry(manga_id)
    total = effective_page_count(entry)
    result = _ud(user_data.save_position, manga_id, payload, total)
    if result["accepted"]:
        pos = result["position"]
        page = int(pos["page"])
        direction_jobs.save_progress(
            manga_id, pos.get("direction"), chapter_id=pos.get("chapter_id"), page_number=page,
            percent=round(100.0 * page / max(1, total), 2),
            completed=page >= total,
        )
        library_service.touch(manga_id, current_page=page, total_pages=total)
    return result


@router.get("/api/userdata/{manga_id}/position")
def get_position(manga_id: str) -> dict[str, Any]:
    entry = _entry(manga_id)
    doc = _ud(user_data.get_book, manga_id)
    pos = doc.get("position")
    if pos is None:
        prog = progress_service.get(manga_id)  # legacy page-level progress
        if prog is not None:
            pos = {"page": prog.page_number, "direction": prog.reading_direction, "legacy": True}
    return {"position": pos, "total_pages": effective_page_count(entry),
            "furthest_page": doc.get("stats", {}).get("furthest_page", 0)}


@router.post("/api/userdata/{manga_id}/time")
def add_time(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.add_reading_time, manga_id, payload.get("seconds", 0),
               bool(payload.get("narration")), bool(payload.get("new_session")))


@router.put("/api/userdata/{manga_id}/character-voices")
def put_character_voices(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.set_character_voices, manga_id, payload.get("enabled"),
               payload.get("narrator_voice"), payload.get("map"))


@router.put("/api/userdata/{manga_id}/story-prefs")
def put_story_prefs(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _entry(manga_id)
    return _ud(user_data.set_story_prefs, manga_id, payload.get("style"), payload.get("pacing"),
               payload.get("clean_text"))


@router.get("/api/history")
def get_history(limit: int = Query(50, ge=1, le=500)) -> list[dict[str, Any]]:
    out = []
    for h in user_data.history(limit):
        e = library_service.get(h["manga_id"])
        if e is not None:
            out.append({**h, "title": e.title})
    return out


@router.get("/api/stats")
def get_stats() -> dict[str, Any]:
    books = []
    totals = {"seconds_read": 0.0, "narration_seconds": 0.0, "pages_viewed": 0, "books_started": 0,
              "books_completed": 0, "bookmarks": 0, "notes": 0, "highlights": 0}
    for e in library_service.list_manga():
        doc = user_data.get_book(e.manga_id)
        st = doc.get("stats", {})
        total = e.page_count or 0
        viewed = len(st.get("pages_viewed") or [])
        prog = progress_service.get(e.manga_id)
        completed = bool(prog and prog.completed)
        totals["seconds_read"] += float(st.get("seconds_read") or 0)
        totals["narration_seconds"] += float(st.get("narration_seconds") or 0)
        totals["pages_viewed"] += viewed
        totals["books_started"] += 1 if viewed or prog else 0
        totals["books_completed"] += 1 if completed else 0
        for k in ("bookmarks", "notes", "highlights"):
            totals[k] += len(doc.get(k, []))
        books.append({"manga_id": e.manga_id, "title": e.title, "pages": total,
                      "pages_viewed": viewed, "furthest_page": st.get("furthest_page", 0),
                      "seconds_read": st.get("seconds_read", 0),
                      "narration_seconds": st.get("narration_seconds", 0),
                      "sessions": st.get("sessions", 0), "completed": completed,
                      "last_opened_at": st.get("last_opened_at")})
    return {"totals": totals, "books": books,
            "note": "Reading time counts only while a book is open and the tab is visible."}


# -- pronunciation ----------------------------------------------------------


@router.get("/api/pronunciations")
def list_pronunciations(manga_id: str | None = None) -> list[dict[str, Any]]:
    if manga_id:
        _entry(manga_id)
    return user_data.pronunciations_for(manga_id)


@router.post("/api/pronunciations", status_code=201)
def add_pronunciation(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    mid = payload.get("manga_id") or None
    if mid:
        _entry(mid)
    return _ud(user_data.add_pronunciation, mid, payload.get("term"), payload.get("say_as"),
               payload.get("ipa", ""), payload.get("note", ""), payload.get("context", ""), payload.get("voice"))


@router.delete("/api/pronunciations/{item_id}")
def delete_pronunciation(item_id: str, manga_id: str | None = None) -> dict[str, Any]:
    if manga_id:
        _entry(manga_id)
        ok = _ud(user_data.delete_item, manga_id, "pronunciations", item_id)
    else:
        ok = user_data.delete_global_pronunciation(item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"deleted": True}


# -- onboarding --------------------------------------------------------------


@router.get("/api/onboarding")
def get_onboarding() -> dict[str, Any]:
    return user_data.get_global().get("onboarding", {})


@router.put("/api/onboarding")
def put_onboarding(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    return _ud(user_data.set_onboarding, payload.get("completed"), payload.get("skipped"),
               payload.get("step_done"), payload.get("tutorial_lang"), bool(payload.get("reset")))


# ===========================================================================
# Story intelligence
# ===========================================================================


@router.get("/api/story/styles")
def story_styles() -> dict[str, Any]:
    from .story_service import NARRATION_STYLES

    return {"styles": list(NARRATION_STYLES), "pacings": list(user_data.PACINGS),
            "note": "Styles change delivery only, never the story's facts."}


@router.get("/api/story/intel/{manga_id}/boundary")
def story_boundary(manga_id: str) -> dict[str, Any]:
    total = _total(manga_id)
    return {"furthest_page": min(story_intel.reading_boundary(manga_id), total), "total_pages": total}


@router.get("/api/story/intel/{manga_id}/memory")
def get_intel_memory(manga_id: str) -> dict[str, Any]:
    _entry(manga_id)
    mem = story_intel.get_memory(manga_id)
    return {"memory": mem, "boundary": story_intel.reading_boundary(manga_id)}


@router.post("/api/story/intel/{manga_id}/memory/update")
async def update_intel_memory(manga_id: str, lang: str = Body("en", embed=True)) -> dict[str, Any]:
    return await story_intel.update_memory(manga_id, _total(manga_id), lang)


@router.put("/api/story/intel/{manga_id}/memory")
def edit_intel_memory(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _entry(manga_id)
    if len(json.dumps(payload)) > 500000:
        raise HTTPException(status_code=400, detail="Memory edit is too large")
    return {"memory": story_intel.edit_memory(manga_id, payload)}


@router.delete("/api/story/intel/{manga_id}/memory")
def reset_intel_memory(manga_id: str) -> dict[str, Any]:
    _entry(manga_id)
    return {"memory": story_intel.reset_memory(manga_id),
            "note": "Memory reset. The previous memory can be restored once."}


@router.post("/api/story/intel/{manga_id}/memory/restore")
def restore_intel_memory(manga_id: str) -> dict[str, Any]:
    _entry(manga_id)
    try:
        return {"memory": story_intel.restore_previous_memory(manga_id)}
    except FileNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/api/story/intel/{manga_id}/speech-text")
def speech_text(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Text to speak for each requested page, in order, for the narration
    queue. Uses cached AI narration when present, otherwise cleaned OCR.
    Never calls an AI provider (no quota use). Pages with nothing to read are
    returned with ``source: "none"`` so the player can say so instead of
    silently skipping them."""
    total = _total(manga_id)
    raw = payload.get("pages")
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="pages must be a non-empty list")
    if len(raw) > 200:
        raise HTTPException(status_code=400, detail="At most 200 pages per request")
    try:
        pages = [int(p) for p in raw]
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail="pages must be integers") from e
    if any(p < 1 or p > total for p in pages):
        raise HTTPException(status_code=400, detail=f"pages must be between 1 and {total}")
    lang = str(payload.get("lang") or "en")[:8]
    material = story_intel.page_material(manga_id, total, sorted(set(pages)), lang)
    out = []
    for p in pages:
        m = material.get(p)
        if m and m.get("text", "").strip():
            out.append({"page": p, "source": "ai" if m["source"] == "ai_narration" else "ocr", "text": m["text"]})
        else:
            out.append({"page": p, "source": "none", "text": ""})
    return {"pages": out, "total_pages": total, "invented_content": False}


@router.post("/api/story/intel/{manga_id}/recap")
async def story_recap(manga_id: str, lang: str = Body("en", embed=True)) -> dict[str, Any]:
    return await story_intel.recap(manga_id, _total(manga_id), lang)


@router.post("/api/story/intel/{manga_id}/summary")
async def story_summary(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    total = _total(manga_id)
    try:
        return await story_intel.summarize(
            manga_id, total, str(payload.get("kind") or "story_so_far"),
            lang=str(payload.get("lang") or "en"),
            page_start=payload.get("page_start"), page_end=payload.get("page_end"),
            detail=str(payload.get("detail") or "concise"),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/api/story/intel/{manga_id}/narrate-region")
async def story_narrate_region(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    page = _int(payload.get("page"))
    _page_ok(manga_id, page)
    try:
        region = user_data._region(payload.get("region"))  # noqa: SLF001 - shared validator
    except user_data.UserDataError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    if region is None:
        raise HTTPException(status_code=400, detail="region is required")
    style = payload.get("style")
    if style and style not in user_data.STORY_STYLES:
        raise HTTPException(status_code=400, detail="unknown style")
    from . import narration_log

    with narration_log.work(f"reader:{manga_id}:{page}", clicked=True):
        return await story_intel.narrate_region(
            manga_id, page, region, lang=str(payload.get("lang") or "en"), style=style,
            direction="rtl" if payload.get("direction") == "rtl" else "ltr",
        )


@router.post("/api/story/narrate-text")
def story_narrate_text(text: str = Body(..., embed=True)) -> dict[str, Any]:
    if len(text) > 100000:
        raise HTTPException(status_code=400, detail="Text is too long (max 100000 characters)")
    return story_intel.prepare_custom_text(text)


@router.get("/api/ai/error-help")
def ai_error_help() -> dict[str, str]:
    return dict(story_intel.AI_ERROR_HELP)


# ===========================================================================
# LAN access (pairing is the only remote-callable admin action)
# ===========================================================================


@router.get("/api/lan/whoami")
def lan_whoami(request: Request) -> dict[str, Any]:
    peer = request.client.host if request.client else None
    xff = request.headers.get("x-forwarded-for")
    local = lan.is_local_request(peer, xff)
    state = lan.status()
    paired = local or lan.device_for_cookie(request.cookies.get(lan.COOKIE_NAME)) is not None
    return {"local": local, "paired": paired, "lan_enabled": state["enabled"]}


@router.post("/api/lan/pair")
def lan_pair(request: Request, response: Response, pin: str = Body(...),
             name: str = Body("Phone")) -> dict[str, Any]:
    peer = request.client.host if request.client else None
    address = lan.client_address(peer, request.headers.get("x-forwarded-for"))
    ok, message, token = lan.pair(pin, name, address)
    if not ok:
        raise HTTPException(status_code=403, detail=message)
    response.set_cookie(lan.COOKIE_NAME, token or "", httponly=True, samesite="strict",
                        max_age=lan.PAIRING_SECONDS, path="/")
    return {"paired": True}


@router.get("/api/lan/status")
def lan_status(port: int | None = Query(None, ge=1, le=65535)) -> dict[str, Any]:
    return lan.status(port)


@router.post("/api/lan/enable")
def lan_enable(enabled: bool = Body(..., embed=True)) -> dict[str, Any]:
    out = lan.set_enabled(enabled)
    out["restart_required"] = (
        "Restart MangaVerse (RUN_MANGAVERSE.ps1) so the web app listens on your Wi-Fi."
        if enabled else "Restart MangaVerse to stop listening on the network."
    )
    return out


@router.post("/api/lan/pin")
def lan_new_pin() -> dict[str, Any]:
    return lan.regenerate_pin()


@router.delete("/api/lan/devices/{device_id}")
def lan_revoke(device_id: str) -> dict[str, Any]:
    return lan.revoke_device(device_id)


@router.delete("/api/lan/devices")
def lan_revoke_all() -> dict[str, Any]:
    return lan.revoke_device(None)


# ===========================================================================
# Backup / restore
# ===========================================================================


@router.get("/api/backup/export")
def backup_export() -> JSONResponse:
    from datetime import datetime

    data = backup_mod.export_all()
    name = f"mangaverse-backup-{datetime.now().strftime('%Y%m%d-%H%M')}.json"
    return JSONResponse(data, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.post("/api/backup/import")
async def backup_import(request: Request, dry_run: bool = Query(True)) -> dict[str, Any]:
    raw = await request.body()
    if len(raw) > backup_mod.MAX_IMPORT_BYTES:
        raise HTTPException(status_code=413, detail="Backup file is too large")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise HTTPException(status_code=400, detail="Backup is not valid JSON") from e
    try:
        return await asyncio.to_thread(backup_mod.import_backup, doc, dry_run=dry_run)
    except backup_mod.BackupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


# ---- the complete library in one file (full_backup.py) ----


@router.get("/api/backup/full")
def full_backup_download() -> StreamingResponse:
    from datetime import datetime

    name = f"mangaverse-full-{datetime.now().strftime('%Y%m%d-%H%M')}.zip"
    return StreamingResponse(full_backup.stream(), media_type="application/zip",
                             headers={"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/api/backup/full/status")
def full_backup_status(size: bool = Query(False)) -> dict[str, Any]:
    return {**full_backup.status(), **({"size": full_backup.size_now()} if size else {})}


@router.post("/api/backup/full/check")
async def full_backup_check(request: Request) -> dict[str, Any]:
    """Receive a backup file and check all of it. Changes nothing."""
    try:
        want = int(request.headers.get("content-length") or 0)
    except ValueError:
        want = 0
    room = await asyncio.to_thread(full_backup.free_bytes) - full_backup.RESERVE
    if want > room:
        raise HTTPException(status_code=507, detail=f"Not enough free disk space to read this file ({want / 2**20:.0f} MB).")
    await asyncio.to_thread(full_backup.drop_uploads)
    path = full_backup.upload_path()
    got = 0
    try:
        with path.open("wb") as f:
            async for chunk in request.stream():
                got += len(chunk)
                if got > room:
                    raise full_backup.FullBackupError("Not enough free disk space to read this file.")
                await asyncio.to_thread(f.write, chunk)
        return await asyncio.to_thread(full_backup.check, path)
    except BaseException as e:
        path.unlink(missing_ok=True)
        if isinstance(e, full_backup.FullBackupError):
            raise HTTPException(status_code=400, detail=str(e)) from e
        raise


def _full(fn, *a: Any) -> Any:
    try:
        return fn(*a)
    except full_backup.FullBackupError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/api/backup/full/restore")
def full_backup_restore(upload: str = Body(...), confirm: bool = Body(False)) -> dict[str, Any]:
    if confirm is not True:
        raise HTTPException(status_code=400, detail="Please confirm the restore first.")
    return _full(full_backup.prepare, upload)


@router.post("/api/backup/full/cancel")
def full_backup_cancel() -> dict[str, Any]:
    _full(full_backup.cancel)
    full_backup.drop_uploads()
    return full_backup.status()


@router.post("/api/backup/full/undo")
def full_backup_undo(confirm: bool = Body(False, embed=True)) -> dict[str, Any]:
    if confirm is not True:
        raise HTTPException(status_code=400, detail="Please confirm first.")
    return _full(full_backup.request_undo)


# ---------------------------------------------------------------------------
# TTS providers (provider-independent narration layer)
# ---------------------------------------------------------------------------


@router.get("/api/tts/providers")
def tts_list_providers() -> dict[str, Any]:
    return {"providers": tts_providers.list_providers(), "cost_labels": tts_providers.COST_LABELS}


@router.get("/api/tts/providers/{provider_id}")
def tts_get_provider(provider_id: str) -> dict[str, Any]:
    p = tts_providers.get_provider(provider_id)
    if p is None:
        raise HTTPException(status_code=404, detail="Unknown TTS provider")
    return p


@router.post("/api/tts/resolve")
def tts_resolve(payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    requested = payload.get("provider")
    return tts_providers.resolve_choice(requested if isinstance(requested, str) else None)


# ===========================================================================
# Recently deleted (trash) and cover management
# ===========================================================================


@router.get("/api/trash")
def trash_list() -> list[dict[str, Any]]:
    """Books in Recently deleted (restorable). Nothing is purged automatically."""
    from . import trash

    return trash.list_trash()


@router.post("/api/trash/{manga_id}/restore")
def trash_restore(manga_id: str) -> dict[str, Any]:
    from . import trash

    try:
        return trash.restore(manga_id)
    except trash.TrashError as e:
        raise HTTPException(status_code=409, detail=str(e)) from e


@router.delete("/api/trash/{manga_id}")
def trash_purge(manga_id: str) -> dict[str, Any]:
    """Delete forever (cannot be undone)."""
    from . import trash

    try:
        if not trash.purge(manga_id):
            raise HTTPException(status_code=404, detail="Not in Recently deleted")
    except trash.TrashError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return {"deleted": True}


@router.delete("/api/trash")
def trash_empty() -> dict[str, Any]:
    from . import trash

    return {"deleted": trash.purge_all()}


@router.post("/api/library/{manga_id}/cover")
def set_cover_from_page(manga_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Use a page of the book as its cover (a 400x400 thumbnail of the real page)."""
    from PIL import Image, ImageOps

    from .page_images import ensure_page_image

    entry = _entry(manga_id)
    try:
        page = int(payload.get("page"))
    except (TypeError, ValueError) as e:
        raise HTTPException(status_code=400, detail="page must be a number") from e
    _page_ok(manga_id, page)
    try:
        src = ensure_page_image(entry, page)
        with Image.open(src) as im:
            thumb = ImageOps.exif_transpose(im).convert("RGB")
            thumb.thumbnail((400, 400), Image.LANCZOS)
            canvas = Image.new("RGB", (400, 400), (255, 255, 255))
            canvas.paste(thumb, ((400 - thumb.width) // 2, (400 - thumb.height) // 2))
            out = _manga_dir(manga_id) / "cover.jpg"
            tmp = out.with_suffix(".jpg.tmp")
            canvas.save(tmp, "JPEG", quality=85)
            tmp.replace(out)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - report honestly
        raise HTTPException(status_code=422, detail=f"Could not build a cover from page {page}: {e}") from e
    library_service.update_entry(manga_id, cover_path=str(out))
    library_service.update_meta(manga_id, {"cover_page": page})
    return {"cover_url": f"/api/library/{manga_id}/cover", "cover_page": page}
