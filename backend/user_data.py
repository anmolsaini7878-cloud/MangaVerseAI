"""Personal reading data: bookmarks, highlights, notes, narration queues,
pronunciation dictionary, character voices, exact position, statistics,
library flags (favorite / hidden / custom title) and onboarding state.

Storage: one JSON document per book in ``data/userdata/<manga_id>.json`` plus
``data/userdata/_global.json`` for app-wide data (global pronunciations,
reading history, onboarding/tutorial state). Writes are atomic (temp file +
replace) and serialized with a process lock so concurrent requests from the
reader, story mode and a phone cannot interleave and lose data.

Nothing here leaves the machine, and nothing here is AI-generated.
"""
from __future__ import annotations

import json
import math
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import safe_io
from .config import DATA_DIR, is_within

USERDATA_DIR: Path = DATA_DIR / "userdata"
GLOBAL_PATH: Path = USERDATA_DIR / "_global.json"
SCHEMA_VERSION = 1

_LOCK = threading.RLock()

HIGHLIGHT_COLORS = ("yellow", "green", "blue", "pink", "purple")
QUEUE_KINDS = ("page", "range", "chapter", "book", "region", "panel", "text", "summary", "recap")
MAX_TEXT = 20000
MAX_LABEL = 200
MAX_HISTORY = 500


class UserDataError(ValueError):
    """Validation error → HTTP 400."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _valid_manga_id(manga_id: str) -> bool:
    return bool(manga_id) and len(manga_id) == 32 and all(c in "0123456789abcdef" for c in manga_id)


def _book_path(manga_id: str) -> Path:
    if not _valid_manga_id(manga_id):
        raise UserDataError(f"Invalid manga id: {manga_id!r}")
    p = (USERDATA_DIR / f"{manga_id}.json").resolve()
    if not is_within(USERDATA_DIR.resolve(), p):
        raise UserDataError("Path escapes user-data directory")
    return p


def _read(path: Path, default: dict[str, Any]) -> dict[str, Any]:
    # A file in use raises FileBusy (after retries) and an unreadable one is kept
    # under another name: neither may look like "no bookmarks or notes", because
    # the next change would then save that empty document over the real one.
    try:
        data = safe_io.read_json(path, None)
    except safe_io.FileCorrupt:
        safe_io.set_aside(path)
        data = None
    merged = json.loads(json.dumps(default))
    if isinstance(data, dict):
        merged.update(data)
    return merged


def _write(path: Path, data: dict[str, Any]) -> None:
    safe_io.write_json(path, data)


def _book_default(manga_id: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "manga_id": manga_id,
        "flags": {"favorite": False, "hidden": False, "custom_title": None},
        "bookmarks": [],
        "highlights": [],
        "notes": [],
        "queue": {"items": [], "index": 0, "repeat_queue": False, "updated_at": None},
        "saved_queues": [],
        "pronunciations": [],
        "character_voices": {"enabled": False, "narrator_voice": None, "map": {}},
        "position": None,
        "stats": {
            "seconds_read": 0,
            "narration_seconds": 0,
            "pages_viewed": [],
            "sessions": 0,
            "furthest_page": 0,
            "first_opened_at": None,
            "last_opened_at": None,
        },
        "story_prefs": {"style": "natural", "pacing": "normal", "clean_text": True},
    }


def _global_default() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "pronunciations": [],
        "history": [],
        "onboarding": {
            "completed": False,
            "skipped": False,
            "completed_at": None,
            "tutorial_steps_done": [],
            "tutorial_lang": "en",
        },
    }


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------


def _page(v: Any, name: str = "page") -> int:
    try:
        n = int(v)
    except (TypeError, ValueError) as e:
        raise UserDataError(f"{name} must be an integer") from e
    if n < 1 or n > 100000:
        raise UserDataError(f"{name} out of range")
    return n


def _opt_page(v: Any, name: str) -> int | None:
    return None if v in (None, "") else _page(v, name)


def _text(v: Any, name: str, limit: int = MAX_TEXT, required: bool = False) -> str:
    s = "" if v is None else str(v)
    s = s.replace("\x00", "").strip()
    if required and not s:
        raise UserDataError(f"{name} is required")
    if len(s) > limit:
        raise UserDataError(f"{name} is too long (max {limit} characters)")
    return s


def _region(v: Any) -> dict[str, float] | None:
    """Normalized rectangle (0..1) relative to the page image."""
    if v in (None, {}):
        return None
    if not isinstance(v, dict):
        raise UserDataError("region must be an object {x, y, w, h}")
    try:
        r = {k: float(v[k]) for k in ("x", "y", "w", "h")}
    except (KeyError, TypeError, ValueError) as e:
        raise UserDataError("region needs numeric x, y, w, h in 0..1") from e
    for k, val in r.items():
        if not 0.0 <= val <= 1.0:
            raise UserDataError(f"region.{k} must be within 0..1")
    if r["w"] < 0.01 or r["h"] < 0.01 or r["x"] + r["w"] > 1.0001 or r["y"] + r["h"] > 1.0001:
        raise UserDataError("region is empty or outside the page")
    return r


# ---------------------------------------------------------------------------
# Book document access
# ---------------------------------------------------------------------------


def get_book(manga_id: str) -> dict[str, Any]:
    with _LOCK:
        return _read(_book_path(manga_id), _book_default(manga_id))


def _mutate_book(manga_id: str, fn) -> Any:
    with _LOCK:
        path = _book_path(manga_id)
        doc = _read(path, _book_default(manga_id))
        result = fn(doc)
        doc["updated_at"] = _now()
        _write(path, doc)
        return result


def delete_book(manga_id: str) -> bool:
    with _LOCK:
        p = _book_path(manga_id)
        if p.is_file():
            p.unlink()
            return True
        return False


def get_global() -> dict[str, Any]:
    with _LOCK:
        return _read(GLOBAL_PATH, _global_default())


def _mutate_global(fn) -> Any:
    with _LOCK:
        doc = _read(GLOBAL_PATH, _global_default())
        result = fn(doc)
        _write(GLOBAL_PATH, doc)
        return result


# ---------------------------------------------------------------------------
# Flags (favorite / hidden / custom title)
# ---------------------------------------------------------------------------


def set_flags(manga_id: str, favorite: bool | None = None, hidden: bool | None = None,
              custom_title: str | None = None, clear_title: bool = False) -> dict[str, Any]:
    def fn(doc):
        f = doc["flags"]
        if favorite is not None:
            f["favorite"] = bool(favorite)
        if hidden is not None:
            f["hidden"] = bool(hidden)
        if clear_title:
            f["custom_title"] = None
        elif custom_title is not None:
            f["custom_title"] = _text(custom_title, "title", MAX_LABEL, required=True)
        return dict(f)
    return _mutate_book(manga_id, fn)


def all_flags() -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if not USERDATA_DIR.is_dir():
        return out
    with _LOCK:
        for p in USERDATA_DIR.glob("*.json"):
            if p.name.startswith("_") or not _valid_manga_id(p.stem):
                continue
            doc = _read(p, _book_default(p.stem))
            out[p.stem] = {
                **doc.get("flags", {}),
                "furthest_page": doc.get("stats", {}).get("furthest_page", 0),
                "last_opened_at": doc.get("stats", {}).get("last_opened_at"),
            }
    return out


# ---------------------------------------------------------------------------
# Bookmarks / highlights / notes
# ---------------------------------------------------------------------------


def add_bookmark(manga_id: str, page: Any, label: Any = "", region: Any = None,
                 kind: str = "page") -> dict[str, Any]:
    item = {
        "id": uuid.uuid4().hex,
        "page": _page(page),
        "label": _text(label, "label", MAX_LABEL),
        "region": _region(region),
        "kind": "selection" if kind == "selection" else "page",
        "created_at": _now(),
    }
    return _mutate_book(manga_id, lambda d: (d["bookmarks"].append(item), item)[1])


def add_highlight(manga_id: str, page: Any, text: Any = "", color: Any = "yellow",
                  region: Any = None) -> dict[str, Any]:
    color = str(color or "yellow")
    if color not in HIGHLIGHT_COLORS:
        raise UserDataError(f"color must be one of {', '.join(HIGHLIGHT_COLORS)}")
    region_v = _region(region)
    text_v = _text(text, "text", 4000)
    if not text_v and region_v is None:
        raise UserDataError("A highlight needs selected text or a page region")
    item = {"id": uuid.uuid4().hex, "page": _page(page), "text": text_v, "color": color,
            "region": region_v, "created_at": _now()}
    return _mutate_book(manga_id, lambda d: (d["highlights"].append(item), item)[1])


def add_note(manga_id: str, page: Any, text: Any, anchor_text: Any = "", region: Any = None) -> dict[str, Any]:
    item = {
        "id": uuid.uuid4().hex,
        "page": _page(page),
        "text": _text(text, "note", 10000, required=True),
        "anchor_text": _text(anchor_text, "anchor_text", 2000),
        "region": _region(region),
        "created_at": _now(),
        "updated_at": _now(),
    }
    return _mutate_book(manga_id, lambda d: (d["notes"].append(item), item)[1])


def update_note(manga_id: str, note_id: str, text: Any) -> dict[str, Any]:
    new_text = _text(text, "note", 10000, required=True)

    def fn(doc):
        for n in doc["notes"]:
            if n["id"] == note_id:
                n["text"] = new_text
                n["updated_at"] = _now()
                return n
        raise KeyError(note_id)
    return _mutate_book(manga_id, fn)


def delete_item(manga_id: str, collection: str, item_id: str) -> bool:
    if collection not in ("bookmarks", "highlights", "notes", "pronunciations", "saved_queues"):
        raise UserDataError("unknown collection")

    def fn(doc):
        before = len(doc[collection])
        doc[collection] = [x for x in doc[collection] if x.get("id") != item_id]
        return len(doc[collection]) < before
    return _mutate_book(manga_id, fn)


# ---------------------------------------------------------------------------
# Narration queue
# ---------------------------------------------------------------------------


def _queue_item(raw: dict[str, Any], manga_id: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise UserDataError("queue item must be an object")
    kind = str(raw.get("kind") or "page")
    if kind not in QUEUE_KINDS:
        raise UserDataError(f"kind must be one of {', '.join(QUEUE_KINDS)}")
    start = _opt_page(raw.get("page_start"), "page_start")
    end = _opt_page(raw.get("page_end"), "page_end")
    if kind in ("page", "range", "region", "panel") and start is None:
        raise UserDataError("page_start is required for this queue item")
    if start is not None and end is not None and end < start:
        raise UserDataError("page_end must be >= page_start")
    text = _text(raw.get("text"), "text")
    if kind == "text" and not text:
        raise UserDataError("text is required for a text item")
    return {
        "id": str(raw.get("id") or uuid.uuid4().hex)[:64],
        "kind": kind,
        "manga_id": manga_id,
        "page_start": start,
        "page_end": end if end is not None else start,
        "region": _region(raw.get("region")),
        "text": text,
        "label": _text(raw.get("label"), "label", MAX_LABEL),
        "status": raw.get("status") if raw.get("status") in ("pending", "playing", "done", "error") else "pending",
        "repeat": bool(raw.get("repeat", False)),
        "progress": max(0, int(raw.get("progress") or 0)),
    }


def set_queue(manga_id: str, items: Any, index: Any = 0, repeat_queue: Any = False,
              base_updated_at: str | None = None) -> dict[str, Any]:
    """Replace the current queue. ``base_updated_at`` (optional) rejects a
    write based on an older queue snapshot — prevents a stale tab from
    clobbering a queue edited elsewhere."""
    if not isinstance(items, list):
        raise UserDataError("items must be a list")
    if len(items) > 500:
        raise UserDataError("queue is limited to 500 items")
    clean = [_queue_item(x, manga_id) for x in items]
    try:
        idx = int(index or 0)
    except (TypeError, ValueError) as e:
        raise UserDataError("index must be an integer") from e
    idx = max(0, min(idx, max(0, len(clean) - 1)))

    def fn(doc):
        cur = doc["queue"]
        if base_updated_at and cur.get("updated_at") and base_updated_at < cur["updated_at"]:
            raise StaleWriteError(cur)
        doc["queue"] = {"items": clean, "index": idx, "repeat_queue": bool(repeat_queue),
                        "updated_at": _now()}
        return doc["queue"]
    return _mutate_book(manga_id, fn)


def save_queue_as(manga_id: str, name: Any) -> dict[str, Any]:
    nm = _text(name, "name", MAX_LABEL, required=True)

    def fn(doc):
        snap = {"id": uuid.uuid4().hex, "name": nm, "items": doc["queue"]["items"],
                "repeat_queue": doc["queue"].get("repeat_queue", False), "created_at": _now()}
        doc["saved_queues"].append(snap)
        doc["saved_queues"] = doc["saved_queues"][-50:]
        return snap
    return _mutate_book(manga_id, fn)


def load_saved_queue(manga_id: str, queue_id: str) -> dict[str, Any]:
    def fn(doc):
        for q in doc["saved_queues"]:
            if q["id"] == queue_id:
                items = [dict(x, status="pending", progress=0) for x in q["items"]]
                doc["queue"] = {"items": items, "index": 0,
                                "repeat_queue": q.get("repeat_queue", False), "updated_at": _now()}
                return doc["queue"]
        raise KeyError(queue_id)
    return _mutate_book(manga_id, fn)


class StaleWriteError(Exception):
    def __init__(self, current: dict[str, Any]):
        super().__init__("stale write rejected")
        self.current = current


# ---------------------------------------------------------------------------
# Exact position (with stale-write guard) + stats + history
# ---------------------------------------------------------------------------

POSITION_FIELDS = {
    "page": int, "chapter_id": str, "panel_id": str, "segment_index": int,
    "paragraph_index": int, "text_offset": int, "playback_seconds": float,
    # How far the page's narration was heard: in the text ``text_check`` stands for,
    # on page ``text_page``. ``page_at``: the part of a page (0-1) at the reading line.
    "text_page": int, "text_check": str, "page_at": float,
    "reader_mode": str, "zoom": float, "direction": str, "narration_lang": str,
    "voice": str, "playback_mode": str, "narration_source": str, "style": str,
}


def save_position(manga_id: str, data: dict[str, Any], total_pages: int | None = None) -> dict[str, Any]:
    """Save the exact reading/listening position.

    ``client_ts`` (ms since epoch, from the client clock at the moment the
    position was produced) orders writes: an older write — e.g. a slow
    autosave that lands after a newer one — is rejected and the newer stored
    position is returned with ``accepted: false``.
    """
    if not isinstance(data, dict):
        raise UserDataError("position must be an object")
    pos: dict[str, Any] = {}
    for key, typ in POSITION_FIELDS.items():
        if key not in data or data[key] is None:
            continue
        try:
            pos[key] = typ(data[key])
        except (TypeError, ValueError) as e:
            raise UserDataError(f"{key} has the wrong type") from e
        if typ is str:
            pos[key] = pos[key][:120]
    if "page" not in pos:
        raise UserDataError("page is required")
    pos["page"] = _page(pos["page"])
    if total_pages:
        pos["page"] = min(pos["page"], max(1, int(total_pages)))
    if pos.get("reader_mode") and pos["reader_mode"] not in ("single", "double", "vertical"):
        raise UserDataError("reader_mode must be single, double or vertical")
    if pos.get("direction") and pos["direction"] not in ("ltr", "rtl"):
        raise UserDataError("direction must be ltr or rtl")
    try:
        client_ts = float(data.get("client_ts") or time.time() * 1000)
    except (TypeError, ValueError) as e:
        raise UserDataError("client_ts must be a number") from e
    if not all(math.isfinite(v) for v in (client_ts, *pos.values()) if isinstance(v, float)):
        raise UserDataError("numbers must be finite")
    client_ts = min(client_ts, time.time() * 1000)  # a clock ahead must not lock out every later place
    pos["client_ts"] = client_ts

    def fn(doc):
        cur = doc.get("position") or {}
        if cur and client_ts < float(cur.get("client_ts") or 0) <= time.time() * 1000:
            return {"accepted": False, "position": cur}
        pos["updated_at"] = _now()
        pos["revision"] = int(cur.get("revision") or 0) + 1
        doc["position"] = pos
        st = doc["stats"]
        st["furthest_page"] = max(int(st.get("furthest_page") or 0), pos["page"])
        viewed = set(st.get("pages_viewed") or [])
        viewed.add(pos["page"])
        st["pages_viewed"] = sorted(viewed)[:100000]
        st["last_opened_at"] = pos["updated_at"]
        st["first_opened_at"] = st.get("first_opened_at") or pos["updated_at"]
        return {"accepted": True, "position": pos}
    result = _mutate_book(manga_id, fn)
    if result["accepted"]:
        _record_history(manga_id, pos["page"])
    return result


def add_reading_time(manga_id: str, seconds: Any, narration: bool = False, new_session: bool = False) -> dict[str, Any]:
    try:
        secs = float(seconds)
    except (TypeError, ValueError) as e:
        raise UserDataError("seconds must be a number") from e
    # A single heartbeat can never add more than 10 minutes (protects stats
    # from a tab that slept or a bogus client).
    secs = max(0.0, min(secs, 600.0))

    def fn(doc):
        st = doc["stats"]
        key = "narration_seconds" if narration else "seconds_read"
        st[key] = round(float(st.get(key) or 0) + secs, 1)
        if new_session:
            st["sessions"] = int(st.get("sessions") or 0) + 1
        return st
    return _mutate_book(manga_id, fn)


def _record_history(manga_id: str, page: int) -> None:
    def fn(doc):
        hist = doc["history"]
        # Collapse consecutive events for the same book into one entry.
        if hist and hist[-1].get("manga_id") == manga_id:
            hist[-1]["page"] = page
            hist[-1]["at"] = _now()
        else:
            hist.append({"manga_id": manga_id, "page": page, "at": _now()})
        doc["history"] = hist[-MAX_HISTORY:]
    _mutate_global(fn)


def history(limit: int = 50) -> list[dict[str, Any]]:
    return list(reversed(get_global().get("history", [])))[: max(1, min(limit, MAX_HISTORY))]


def forget_history(manga_id: str) -> None:
    _mutate_global(lambda d: d.__setitem__(
        "history", [h for h in d["history"] if h.get("manga_id") != manga_id]))


# ---------------------------------------------------------------------------
# Pronunciation dictionary
# ---------------------------------------------------------------------------


def _pron_item(term: Any, say_as: Any, ipa: Any = "", note: Any = "",
               context: Any = "", voice: Any = None) -> dict[str, Any]:
    item = {
        "id": uuid.uuid4().hex,
        "term": _text(term, "term", 120, required=True),
        "say_as": _text(say_as, "say_as", 200, required=True),
        "ipa": _text(ipa, "ipa", 200),
        "note": _text(note, "note", 500),
        "created_at": _now(),
    }
    ctx = _text(context, "context", 120)
    if ctx:
        item["context"] = ctx  # only in sentences that also contain this
    if voice not in (None, "", "hi", "en"):
        raise UserDataError("voice must be hi, en or empty (both)")
    if voice:
        item["voice"] = voice
    return item


def _pron_key(p: dict[str, Any]) -> tuple[str, str, str]:
    """One entry per word, context and voice: a new one replaces only that."""
    return (p["term"].lower(), (p.get("context") or "").lower(), p.get("voice") or "")


def add_pronunciation(manga_id: str | None, term: Any, say_as: Any, ipa: Any = "", note: Any = "",
                      context: Any = "", voice: Any = None) -> dict[str, Any]:
    item = _pron_item(term, say_as, ipa, note, context, voice)

    def upsert(doc):
        lst = [p for p in doc["pronunciations"] if _pron_key(p) != _pron_key(item)]
        lst.append(item)
        doc["pronunciations"] = lst
        return item
    if manga_id:
        return _mutate_book(manga_id, upsert)
    return _mutate_global(upsert)


def delete_global_pronunciation(item_id: str) -> bool:
    def fn(doc):
        before = len(doc["pronunciations"])
        doc["pronunciations"] = [p for p in doc["pronunciations"] if p["id"] != item_id]
        return len(doc["pronunciations"]) < before
    return _mutate_global(fn)


def pronunciations_for(manga_id: str | None) -> list[dict[str, Any]]:
    """Effective dictionary: per-book entries override global ones."""
    glob = {_pron_key(p): dict(p, scope="global") for p in get_global().get("pronunciations", [])}
    if manga_id:
        for p in get_book(manga_id).get("pronunciations", []):
            glob[_pron_key(p)] = dict(p, scope="book")
    # Book entries LAST: the reader applies entries in order and a later entry
    # for the same word wins, so a book's own spelling beats a global one even
    # when their voice/context differ (e.g. global "Kael" for the Hindi voice
    # only vs this book's "Kael" for every voice). Audit 2026-12-14.
    return sorted(glob.values(), key=lambda p: (p["scope"] == "book", _pron_key(p)))


# ---------------------------------------------------------------------------
# Character voices / story preferences
# ---------------------------------------------------------------------------


def set_character_voices(manga_id: str, enabled: Any = None, narrator_voice: Any = None,
                         mapping: Any = None) -> dict[str, Any]:
    def fn(doc):
        cv = doc["character_voices"]
        if enabled is not None:
            cv["enabled"] = bool(enabled)
        if narrator_voice is not None:
            cv["narrator_voice"] = _text(narrator_voice, "narrator_voice", 200) or None
        if mapping is not None:
            if not isinstance(mapping, dict) or len(mapping) > 200:
                raise UserDataError("map must be an object with at most 200 characters")
            cv["map"] = {
                _text(k, "character", 120, required=True): _text(v, "voice", 200)
                for k, v in mapping.items() if str(v or "").strip()
            }
        return cv
    return _mutate_book(manga_id, fn)


STORY_STYLES = ("natural", "cinematic", "suspenseful", "horror", "emotional", "romance", "action",
                "sad", "comedy", "dramatic", "calm")
PACINGS = ("short", "normal", "relaxed")


def set_story_prefs(manga_id: str, style: Any = None, pacing: Any = None, clean_text: Any = None) -> dict[str, Any]:
    if style is not None and style not in STORY_STYLES:
        raise UserDataError(f"style must be one of {', '.join(STORY_STYLES)}")
    if pacing is not None and pacing not in PACINGS:
        raise UserDataError(f"pacing must be one of {', '.join(PACINGS)}")

    def fn(doc):
        sp = doc["story_prefs"]
        if style is not None:
            sp["style"] = style
        if pacing is not None:
            sp["pacing"] = pacing
        if clean_text is not None:
            sp["clean_text"] = bool(clean_text)
        return sp
    return _mutate_book(manga_id, fn)


# ---------------------------------------------------------------------------
# Onboarding / tutorial
# ---------------------------------------------------------------------------


def set_onboarding(completed: Any = None, skipped: Any = None, step_done: Any = None,
                   tutorial_lang: Any = None, reset: bool = False) -> dict[str, Any]:
    def fn(doc):
        ob = doc["onboarding"]
        if reset:
            doc["onboarding"] = _global_default()["onboarding"]
            return doc["onboarding"]
        if completed is not None:
            ob["completed"] = bool(completed)
            ob["completed_at"] = _now() if completed else None
        if skipped is not None:
            ob["skipped"] = bool(skipped)
        if step_done:
            sid = _text(step_done, "step", 80)
            if sid and sid not in ob["tutorial_steps_done"]:
                ob["tutorial_steps_done"].append(sid)
        if tutorial_lang in ("en", "hi"):
            ob["tutorial_lang"] = tutorial_lang
        return ob
    return _mutate_global(fn)
