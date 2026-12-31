"""What happens between a click on Play and the first sound (22 Dec).

Why: a wait of 4 min 37 s showed only "preparing", and afterwards the click,
the stages and the start of the voice could not be found in any log.

- ``event()`` appends one line to ``data/narration_timeline.jsonl``: time (ms),
  what happened, which item, and numbers. Never a key, a prompt, page text or
  a narration.
- the live stage of an item ("local", "queued", "gemini", "pause") is kept in
  memory for the reader's status line. ``attempt`` counts requests really sent
  for that item since the click, so time in our own queue is never shown as
  waiting for Gemini.

Nothing here sends anything, decides anything, or can stop a narration.
"""
from __future__ import annotations

import contextlib
import json
import re
import threading
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Iterator

from fastapi import APIRouter, Body, HTTPException, Request

from .config import DATA_DIR

router = APIRouter()

TIMELINE_FILE = DATA_DIR / "narration_timeline.jsonl"
MAX_BYTES, KEEP_LINES = 1_500_000, 4000
ITEM_RE = re.compile(r"^(magic|story|book|reader):[A-Za-z0-9_-]{1,100}:[A-Za-z0-9_-]{1,60}$")
BROWSER_EVENTS = frozenset({"play_click", "retry_wait", "voice_requested", "voice_start", "stopped",
                            "paused", "resumed", "gave_up", "silence"})
_FORGET_S = 1800.0

_lock = threading.Lock()
_file_lock = threading.Lock()
_live: dict[str, dict[str, Any]] = {}
_sent: dict[str, tuple[int, float]] = {}  # item -> (requests sent since the click, when)
# item -> (requests that failed since the click, when). At most MAX_TRIES (owner's
# rule, 24 Dec), of them AHEAD_TRIES for read-ahead, so narration has some left.
_failed: dict[str, tuple[int, float]] = {}
MAX_TRIES = 4
AHEAD_TRIES = 2
# ... and of requests that got no answer at all one less: each of them takes minutes.
MAX_NO_ANSWER = 3
_no_answer: dict[str, int] = {}  # item -> how many of its failed ones those were
_FAILED_FORGET_S = 6 * 3600.0
# The items being worked on here (a group request works on several pictures).
_items: ContextVar[list[str] | None] = ContextVar("narration_items", default=None)
_request: ContextVar[str | None] = ContextVar("narration_request", default=None)


def event(name: str, *, at: datetime | None = None, **fields: Any) -> None:
    """One line in the timeline. Never raises. ``at``: when it happened, if
    that was not now (browser events arrive a little later: sort by ``at``)."""
    try:
        given = fields.pop("items", None)  # a browser event: belongs to no request here
        items = given or _items.get() or []
        rid = None if given else _request.get()
        row = {"at": (at or datetime.now(timezone.utc)).isoformat(timespec="milliseconds"), "event": name,
               **({"item": items[0]} if items else {}), **({"with": items[1:]} if len(items) > 1 else {}),
               **({"id": rid} if rid else {}),
               **{k: (round(v, 3) if isinstance(v, float) else v) for k, v in fields.items() if v is not None}}
        with _file_lock:
            TIMELINE_FILE.parent.mkdir(parents=True, exist_ok=True)
            with TIMELINE_FILE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            if TIMELINE_FILE.stat().st_size > MAX_BYTES:
                lines = TIMELINE_FILE.read_text(encoding="utf-8").splitlines()[-KEEP_LINES:]
                tmp = TIMELINE_FILE.with_suffix(".tmp")
                tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                tmp.replace(TIMELINE_FILE)
    except Exception:  # noqa: BLE001 - a log must never stop a narration
        pass


def set_request(request_id: str | None) -> None:
    _request.set(request_id)


def _set_stage(rec: dict[str, Any], name: str) -> None:
    rec["stage"], rec["since"] = name, time.monotonic()


def _enter(item: str) -> None:
    rec = _live.get(item)
    if rec is None:
        rec = _live[item] = {"users": 0}
        _set_stage(rec, "local")
    rec["users"] += 1


@contextlib.contextmanager
def work(item: str, *, clicked: bool = False, priority: str = "now") -> Iterator[None]:
    """Around the preparation of one picture, page or section."""
    with _lock:
        now = time.monotonic()
        for k in [k for k, (_n, at) in _sent.items() if now - at > _FORGET_S]:
            del _sent[k]
        for k in [k for k, (_n, at) in _failed.items() if now - at > _FAILED_FORGET_S]:
            del _failed[k]
            _no_answer.pop(k, None)
        if clicked:
            _failed.pop(item, None)  # asked for by the reader: allowed again
            _no_answer.pop(item, None)
        if clicked and item not in _live:
            _sent.pop(item, None)  # a new click counts from 1 again
        _enter(item)
    items = [item]
    tok = _items.set(items)
    _request.set(None)  # no request yet for this item
    event("prepare_start", priority=priority)
    t0 = time.monotonic()
    try:
        yield
    finally:
        event("finished", priority=priority, total_s=time.monotonic() - t0)
        _items.reset(tok)
        with _lock:
            for k in items:
                rec = _live.get(k)
                if rec is not None:
                    rec["users"] -= 1
                    if rec["users"] <= 0:
                        del _live[k]


def also(items: list[str]) -> None:
    """These pictures are read in the same request."""
    mine = _items.get()
    if mine is None:
        return
    with _lock:
        for k in items:
            if k not in mine:
                mine.append(k)
                _enter(k)


def stage(name: str) -> None:
    """The work of this context has reached ``name``."""
    items = _items.get()
    if not items:
        return
    with _lock:
        now = time.monotonic()
        for k in items:
            rec = _live.get(k)
            if rec is not None:
                _set_stage(rec, name)
            if name == "gemini":
                _sent[k] = (_sent.get(k, (0, 0.0))[0] + 1, now)


def answered() -> None:
    """A good answer: the next request for these items is a first one again."""
    with _lock:
        for k in _items.get() or []:
            _sent.pop(k, None)


def failed_try(*, no_answer: bool = False) -> None:
    """A request that reached Google (or may have) gave nothing usable. Counted
    for the item it was sent for, not for the pictures that came along."""
    k = next(iter(_items.get() or []), "")
    if k:
        with _lock:
            _failed[k] = (_failed.get(k, (0, 0.0))[0] + 1, time.monotonic())
            if no_answer:
                _no_answer[k] = _no_answer.get(k, 0) + 1


def tries_over() -> bool:
    """This item had all the requests one click allows."""
    k = next(iter(_items.get() or []), "")
    with _lock:
        return _failed.get(k, (0, 0.0))[0] >= MAX_TRIES or _no_answer.get(k, 0) >= MAX_NO_ANSWER


def failed_tries() -> int:
    k = next(iter(_items.get() or []), "")
    with _lock:
        return _failed.get(k, (0, 0.0))[0]


def attempts(item: str | None = None) -> int:
    k = item or next(iter(_items.get() or []), "")
    with _lock:
        return _sent.get(k, (0, 0.0))[0]


def live(item: str) -> dict[str, Any]:
    with _lock:
        rec = _live.get(item)
        n = _sent.get(item, (0, 0.0))[0]
        if rec is None:
            return {"stage": "none", "seconds": 0.0, "attempt": n}
        return {"stage": rec["stage"], "seconds": round(time.monotonic() - rec["since"], 1), "attempt": n}


def _check(item: str) -> str:
    if not ITEM_RE.match(item):
        raise HTTPException(status_code=422, detail="Unknown item.")
    return item


@router.get("/api/narration/live")
def live_stage(item: str) -> dict[str, Any]:
    """Where the preparation of this item is now. Only reads."""
    return live(_check(item))


@router.post("/api/narration/event")
def browser_event(request: Request, event_name: str = Body(..., alias="event"), item: str = Body(...),
                  seconds: float | None = Body(None), code: str | None = Body(None),
                  at_ms: float | None = Body(None)) -> dict[str, bool]:
    """What only the browser knows: the click, its pauses, the first sound."""
    from .capture import _app_origin_ok

    if not _app_origin_ok(request):
        raise HTTPException(status_code=403, detail="Not allowed from this origin.")
    if event_name not in BROWSER_EVENTS:
        raise HTTPException(status_code=422, detail="Unknown event.")
    # The browser's own moment: a busy server took 1.3 s to receive a click,
    # which was then logged after the work it had started. Only a plausible
    # time is taken (another device's clock may be wrong).
    when = None
    if at_ms is not None and abs(time.time() * 1000 - at_ms) < 60_000:
        when = datetime.fromtimestamp(at_ms / 1000, timezone.utc)
    event(event_name, items=[_check(item)], source="browser", at=when,
          seconds=seconds if seconds is not None and 0 <= seconds < 1e6 else None,
          code=code if code and re.fullmatch(r"[a-z_]{1,40}", code) else None)
    return {"ok": True}
