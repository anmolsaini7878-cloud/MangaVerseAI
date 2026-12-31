"""API usage measurement (Part 9, "measure first").

Every Gemini attempt made through ``story_service._gemini_call_with_retry`` is
counted here, per UTC day and per feature (story narration, page analysis,
book translation, …). Two kinds of numbers are kept strictly apart:

- counted by the app: requests, failures, rate-limit answers, images sent,
  answers served from a saved result instead of a request (cache hits), time;
- reported by the provider: input/output tokens from the response's
  ``usage_metadata``. Requests whose response carried no usage data are
  counted as such; their tokens are never guessed.

Nothing here sends anything anywhere; the file is ``data/api_usage.json``.
"""
from __future__ import annotations

import contextlib
import json
import threading
import time
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from typing import Any, Iterator

from fastapi import APIRouter

from . import safe_io
from .config import DATA_DIR

router = APIRouter()

USAGE_FILE = DATA_DIR / "api_usage.json"
KEEP_DAYS = 60
FEATURES = {
    "story_narration": "Story narration (one page per request)",
    "page_analysis": "Page analysis (vision)",
    "story_intel": "Characters / recap",
    "assistant": "Ask about this page",
    "understand": "Meaning of selected text",
    "translation": "Translation",
    "book_translation": "Books translation",
    "magic_layout": "Magic Copy-Paste: reading order of uncertain pictures",
    "model_test": "Model / key test",
    "grok": "Grok (optional provider)",
    "other": "Other",
}
_FIELDS = ("requests", "failed", "rate_limited", "images", "cache_hits", "with_usage",
           "input_tokens", "output_tokens", "ms", "retries", "pages_done",
           # 22 Dec: what kind of failure, and what was NOT sent. The first
           # group splits ``failed`` (and ``requests``), which count as before;
           # the held_* / cancelled / local_invalid group was never sent and is
           # in no other number.
           "busy", "timeouts", "unknown_outcome", "unreached", "unusable", "thinking_tokens",
           # Part of ``ms`` spent in MangaVerse's own queue, before sending (22 Dec).
           "queue_ms",
           "shared_failed", "held_busy", "held_quota", "held_blocked", "cancelled", "local_invalid",
           # Sent (so also in ``requests``), but its reader had left before the
           # answer came. The answer is saved all the same (23 Dec).
           "abandoned")
PENDING_FILE = DATA_DIR / "story" / "pending_work.json"

_feature: ContextVar[str] = ContextVar("mv_api_feature", default="other")
_local = threading.local()
_lock = threading.Lock()


def current_feature() -> str:
    """The label of the Gemini calls being made now (for diagnostics)."""
    return _feature.get()


@contextlib.contextmanager
def feature(name: str) -> Iterator[None]:
    """Label the Gemini calls made inside this block (the outermost label
    wins, so a model test that runs a page analysis counts as a model test)."""
    if _feature.get() != "other":
        yield
        return
    tok = _feature.set(name if name in FEATURES else "other")
    try:
        yield
    finally:
        _feature.reset(tok)


def capture(resp: Any, *, image: bool | int = False) -> None:
    """Called inside a Gemini call with the SDK response: keeps its usage."""
    um = getattr(resp, "usage_metadata", None)
    inp = getattr(um, "prompt_token_count", None) if um is not None else None
    out = getattr(um, "candidates_token_count", None) if um is not None else None
    _local.usage = (inp if isinstance(inp, int) else None, out if isinstance(out, int) else None)
    think = getattr(um, "thoughts_token_count", None) if um is not None else None
    _local.thinking = think if isinstance(think, int) else None
    if image:
        _local.image = int(image)  # True -> 1; a request with several pictures -> their number


def set_usage(input_tokens: Any, output_tokens: Any) -> None:
    """For non-Gemini providers: the token counts their reply reported."""
    _local.usage = (input_tokens if isinstance(input_tokens, int) else None,
                    output_tokens if isinstance(output_tokens, int) else None)


def mark_image() -> None:
    _local.image = True


def _today() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _load() -> dict[str, Any]:
    d = safe_io.read_saved(USAGE_FILE, {})
    return d if isinstance(d.get("days"), dict) else {"days": {}}


def _save(d: dict[str, Any]) -> None:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    d["days"] = {k: v for k, v in d["days"].items() if k >= cutoff}
    safe_io.write_json(USAGE_FILE, d)


def _bump(feat: str, **inc: int) -> None:
    try:
        with _lock:
            d = _load()
            row = d["days"].setdefault(_today(), {}).setdefault(feat, {k: 0 for k in _FIELDS})
            for k, v in inc.items():
                row[k] = int(row.get(k, 0)) + int(v)
            _save(d)
    except Exception:  # noqa: BLE001 - measuring must never break a feature
        pass


def mark_shared() -> None:
    """This attempt reused the reply of an identical request already being
    sent (gemini_limits): counted as a reuse, never as a second request."""
    _local.shared = True


def shared() -> bool:
    return bool(getattr(_local, "shared", False))


HELD = {"deferred": "held_busy", "queue": "held_busy", "rate": "held_busy", "tries": "held_blocked", "quota": "held_quota", "key": "held_blocked",
        "model": "held_blocked", "cancelled": "cancelled"}


def note_not_sent(reason: str) -> None:
    """A request was held back before sending: nothing reached Google."""
    if reason in HELD:
        _bump(_feature.get(), **{HELD[reason]: 1})


def note_local_invalid() -> None:
    """A picture failed the local check, so no request was made for it."""
    _bump(_feature.get(), local_invalid=1)


def note_unusable(feat: str | None = None) -> None:
    """Google answered (and counted the request) but the reply failed a check."""
    from . import narration_log

    narration_log.failed_try()
    _bump(feat or _feature.get(), unusable=1)


def begin_attempt() -> float:
    _local.usage = None
    _local.image = False
    _local.shared = False
    _local.req_pictures = None
    _local.gate_wait = 0.0
    _local.sent_at = None
    _local.answered_at = None
    _local.thinking = None
    _local.abandoned = False
    return time.monotonic()


def note_gate_wait(seconds: float, sent_at: float | None = None) -> None:
    """Time this attempt waited in MangaVerse's own queue before it was sent
    (22 Dec: ``ms`` alone made a queue wait look like a slow Gemini)."""
    _local.gate_wait = max(0.0, float(seconds))
    _local.sent_at = sent_at


def note_abandoned() -> None:
    """The reader who asked had left before this request ended (gemini_limits)."""
    _local.abandoned = True


def sent_at() -> float | None:
    """The moment this attempt left the queue (monotonic)."""
    return getattr(_local, "sent_at", None)


def gate_wait() -> float:
    return float(getattr(_local, "gate_wait", 0.0) or 0.0)


def note_answered() -> None:
    """The moment Google's answer arrived (gemini_limits), before the next
    request may leave the queue."""
    _local.answered_at = time.monotonic()


def answered_at() -> float | None:
    return getattr(_local, "answered_at", None)


def note_request_pictures(n: int) -> None:
    """Pictures in the request being sent (gemini_limits counts them at the
    one sending point, 21 Dec). Before, the count came only from a received
    answer, so a failed or rate-limited picture request was logged with 0."""
    _local.req_pictures = max(0, int(n))


def _pictures() -> int:
    req = getattr(_local, "req_pictures", None)
    return int(req) if req is not None else int(getattr(_local, "image", False) or 0)


# One line per Gemini attempt (20 Dec: the dashboard said "9 failed, 1
# rate-limited" and nothing recorded which request failed or why). Only
# metadata: time, feature, operation, model, duration, outcome and a short
# error with anything key-like removed - never prompts, pictures or keys.
JOURNAL_FILE = DATA_DIR / "api_requests.jsonl"
JOURNAL_KEEP = 2000
_KEYLIKE = __import__("re").compile(r"AIza[0-9A-Za-z_\-]{10,}|(?i:key|token|secret)=\S+")


def _journal(entry: dict[str, Any]) -> None:
    try:
        line = json.dumps(entry, ensure_ascii=False)
        with _lock:
            JOURNAL_FILE.parent.mkdir(parents=True, exist_ok=True)
            with JOURNAL_FILE.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
            if JOURNAL_FILE.stat().st_size > 600_000:  # keep the newest JOURNAL_KEEP lines
                lines = JOURNAL_FILE.read_text(encoding="utf-8").splitlines()[-JOURNAL_KEEP:]
                tmp = JOURNAL_FILE.with_suffix(".tmp")
                tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
                tmp.replace(JOURNAL_FILE)
    except Exception:  # noqa: BLE001 - measuring must never break a feature
        pass


def note_attempt_details(*, op: str | None = None, model: str | None = None, error: str | None = None,
                         retry_after_s: float | None = None, timeout_phase: str | None = None, **more: Any) -> None:
    """Details of the attempt being ended (set just before end_attempt)."""
    _local.details = {k: v for k, v in {"op": op, "model": model, "retry_after_s": retry_after_s,
                                         "timeout": timeout_phase,
                                         "error": _KEYLIKE.sub("[removed]", error)[:2000] if error else None, **more}.items()
                      if v is not None}


def recent_attempts(limit: int = 200) -> list[dict[str, Any]]:
    try:
        lines = JOURNAL_FILE.read_text(encoding="utf-8").splitlines()[-max(1, min(limit, JOURNAL_KEEP)):]
    except OSError:
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def last_answers() -> dict[str, dict[str, Any]]:
    """Per model: when Gemini last really answered a request and how long that
    took. From the journal, so only real answers count (never saved results)."""
    out: dict[str, dict[str, Any]] = {}
    for a in recent_attempts(JOURNAL_KEEP):
        if a.get("outcome") == "ok" and a.get("model"):
            out[str(a["model"])] = {"at": a.get("at"), "ms": max(0, int(a.get("ms") or 0) - int(a.get("wait_ms") or 0)),
                                    "feature": a.get("feature")}
    return out


def end_attempt(started: float, *, ok: bool, rate_limited: bool = False) -> None:
    """Record one request (called once per attempt, retries included)."""
    details = getattr(_local, "details", None) or {}
    _local.details = None
    is_shared = shared()
    thinking = getattr(_local, "thinking", None)
    left = bool(getattr(_local, "abandoned", False))
    _local.abandoned = False
    _journal({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "feature": _feature.get(),
              "outcome": ("shared" if ok else "shared_failed") if is_shared else
              ("ok" if ok else ("rate_limited" if rate_limited else "failed")),
              "ms": int((time.monotonic() - started) * 1000), "images": _pictures(),
              **({"wait_ms": int(_local.gate_wait * 1000)} if getattr(_local, "gate_wait", 0) >= 0.05 else {}),
              **({"tokens": list(_local.usage)} if getattr(_local, "usage", None) else {}),
              **({"thinking_tokens": thinking} if thinking else {}), **({"abandoned": True} if left else {}), **details})
    usage = getattr(_local, "usage", None)
    if getattr(_local, "shared", False) and ok:
        _local.usage = None
        _local.image = False
        _local.shared = False
        _bump(_feature.get(), cache_hits=1, ms=int((time.monotonic() - started) * 1000))
        return
    if is_shared:  # the identical request it waited for failed: that one is counted
        _local.usage = None
        _local.image = False
        _local.shared = False
        _bump(_feature.get(), shared_failed=1)
        return
    inc = {"requests": 1, "failed": 0 if ok else 1, "rate_limited": 1 if rate_limited else 0,
           "images": _pictures(),
           "ms": int((time.monotonic() - started) * 1000), "queue_ms": int(gate_wait() * 1000)}
    if left:
        inc["abandoned"] = 1
    if thinking:
        inc["thinking_tokens"] = thinking
    if not ok:
        inc["busy"] = 1 if details.get("code") == "service_unavailable" else 0
        inc["timeouts"] = 1 if details.get("code") == "timeout" and details.get("reached") != "no" else 0
        inc["unknown_outcome"] = 1 if details.get("reached") == "unknown" else 0
        inc["unreached"] = 1 if details.get("reached") == "no" else 0
    if usage is not None and (usage[0] is not None or usage[1] is not None):
        inc.update(with_usage=1, input_tokens=usage[0] or 0, output_tokens=usage[1] or 0)
    _local.usage = None
    _local.image = False
    _bump(_feature.get(), **inc)


def note_retry() -> None:
    """A request that repeats an earlier failed attempt (also counted in requests)."""
    _bump(_feature.get(), retries=1)


def note_pages_done(feat: str, count: int = 1) -> None:
    """Pages actually produced by requests (cache hits not included)."""
    if count > 0:
        _bump(feat if feat in FEATURES else "other", pages_done=count)


# ---- pending work: what a quota stop left undone, so it can be resumed.
def _pending_load() -> list[dict[str, Any]]:
    return safe_io.read_saved(PENDING_FILE, [])


def _pending_save(items: list[dict[str, Any]]) -> None:
    safe_io.write_json(PENDING_FILE, items)


def set_pending(manga_id: str, lang: str, style: str | None, pages: list[int], reason: str,
                reset_at: str | None = None) -> None:
    """Record (or clear, with no pages) the pages a book still needs."""
    try:
        with _lock:
            items = [p for p in _pending_load()
                     if not (p.get("manga_id") == manga_id and p.get("lang") == lang
                             and (p.get("style") or "natural") == (style or "natural"))]
            if pages:
                items.append({"manga_id": manga_id, "lang": lang, "style": style or "natural",
                              "pages": sorted(set(int(x) for x in pages)), "reason": reason,
                              "reset_at": reset_at, "at": datetime.now(timezone.utc).isoformat()})
            _pending_save(items)
    except Exception:  # noqa: BLE001 - bookkeeping must never break a feature
        pass


def pending() -> list[dict[str, Any]]:
    return _pending_load()


def note_cache_hit(feat: str, count: int = 1) -> None:
    """A saved result was used instead of a request."""
    if count > 0:
        _bump(feat if feat in FEATURES else "other", cache_hits=count)


def summary(days: int = 7) -> dict[str, Any]:
    d = _load()["days"]
    today = datetime.now(timezone.utc).date()
    keys = [(today - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(days)]

    def total(day_keys: list[str]) -> dict[str, dict[str, int]]:
        out: dict[str, dict[str, int]] = {}
        for k in day_keys:
            for feat, row in (d.get(k) or {}).items():
                acc = out.setdefault(feat, {f: 0 for f in _FIELDS})
                for f in _FIELDS:
                    acc[f] += int(row.get(f, 0))
        return out

    def rows(t: dict[str, dict[str, int]]) -> list[dict[str, Any]]:
        res = []
        for feat, r in sorted(t.items(), key=lambda kv: -kv[1]["requests"]):
            served = r["requests"] - r["failed"] + r["cache_hits"]
            res.append({"feature": feat, "label": FEATURES.get(feat, feat), **r,
                        "cache_hit_rate": round(r["cache_hits"] / served, 3) if served else None,
                        # Time at Google only; days before 22 Dec did not record the queue.
                        "avg_ms": round(max(0, r["ms"] - r["queue_ms"]) / r["requests"]) if r["requests"] else None,
                        "requests_per_page": round(r["requests"] / r["pages_done"], 2) if r["pages_done"] else None,
                        "ms_per_page": round(max(0, r["ms"] - r["queue_ms"]) / r["pages_done"]) if r["pages_done"] else None})
        return res

    from . import pacing
    from .library import library_service

    last = rows(total(keys))
    narr = next((r for r in last if r["feature"] == "story_narration"), None)
    # A deleted book needs nothing any more; restored from the trash, it is listed again.
    waiting = [p for p in pending() if library_service.get(str(p.get("manga_id") or "")) is not None]
    left = sum(len(p.get("pages") or []) for p in waiting)
    return {
        "pending": waiting,
        "pending_pages": left,
        # Only from this app's own measured ratio; None when there is none yet.
        "pending_estimate_requests": (round(left * narr["requests_per_page"]) if narr and narr["requests_per_page"]
                                      else None),
        "pacing": pacing.status(),
        "today": rows(total(keys[:1])),
        "last_days": rows(total(keys)),
        "days": days,
        "by_day": [{"day": k, "requests": sum(int(r.get("requests", 0)) for r in (d.get(k) or {}).values())} for k in reversed(keys)],
        "notes": [
            "Requests, failures, rate-limit answers, images and cache hits are counted by MangaVerse.",
            "Tokens are only what Google reported in each response (usage_metadata); requests without that data are not estimated.",
            "Google's own quota counters can differ (other apps on the same key, requests Google rejected before counting).",
            "Failed includes requests Google may still have counted against your quota: busy answers and requests without an answer.",
            "Held back = not sent at all (Gemini busy, quota used up, key refused, or the page was left); one page can be held back more than once. Counted since 22 Dec 2026.",
            "Reader had left = sent, but the page was left or stopped before the answer came; a good answer is saved and used later. Counted since 23 Dec 2026.",
            "Retries are also counted in requests. Pages done = pages produced by requests (saved pages reused are cache hits).",
            "The pending estimate uses only this app's measured requests per page.",
        ],
    }


@router.get("/api/usage")
def get_usage(days: int = 7) -> dict[str, Any]:
    return summary(max(1, min(int(days), KEEP_DAYS)))


@router.get("/api/usage/attempts")
def get_attempts(limit: int = 200) -> dict[str, Any]:
    """The newest Gemini attempts (metadata only), newest last."""
    items = recent_attempts(max(1, min(int(limit), JOURNAL_KEEP)))
    return {"attempts": items, "count": len(items)}
