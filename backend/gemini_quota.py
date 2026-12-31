"""Gemini quota warning: what a 429 RESOURCE_EXHAUSTED says, and when it may reset.

Only facts from the API error are used:
- quota type from QuotaFailure ``quotaId`` / ``quotaMetric`` (per day, per
  minute requests, per minute tokens);
- model from ``quotaDimensions.model``;
- retry delay from ``RetryInfo.retryDelay`` (RPM/TPM).

For a confirmed per-day (RPD) quota the next reset is ESTIMATED as the next
midnight America/Los_Angeles (Google's documented daily reset), returned as a
UTC instant that the browser shows in local time (DST handled by zoneinfo).
Nothing is invented: unknown → ``reset_at`` None ("Reset time unavailable").

The saved state holds only problems that are ACTIVE NOW, one per model (22 Dec:
one record for all models stayed until a request succeeded, so every refresh
brought back errors of hours ago, or of a model no longer selected):
- a quota problem is active until its reset time;
- "busy / no answer / no connection" is active for ACTIVE_S after the last
  failure: older than that it is history, not evidence of a problem now;
- a refused key or unknown model is active until a success or a new key;
- a real success ends the problem at once. Reading the state never creates one.
"""
from __future__ import annotations

import json
import os
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from . import safe_io
from .config import DATA_DIR

PACIFIC = ZoneInfo("America/Los_Angeles")
STATE_PATH: Path = DATA_DIR / "gemini_quota_state.json"
_lock = threading.RLock()
ACTIVE_S = 900.0        # how long a failure without a reset time counts as current
PER_MINUTE_S = 90.0     # a per-minute limit for which Google gave no delay
ALL_MODELS = "*"        # the key or the connection: no model works
_last_ok: dict[str, datetime] = {}  # when each model last answered (this run)
# When the request behind a model's last "overloaded" record was sent: an answer
# that arrived before that, but is recorded after it, does not end the problem.
_failed_sent: dict[str, datetime] = {}

_QUOTA_ID = re.compile(r"""['"]quota(?:Id|Metric)['"]\s*:\s*['"]([^'"]+)['"]""")
_MODEL = re.compile(r"""['"]model['"]\s*:\s*['"]([A-Za-z0-9._\-/]+)['"]""")
_RETRY_DELAY = re.compile(r"""['"]retryDelay['"]\s*:\s*['"]([0-9]+(?:\.[0-9]+)?)s['"]""")


def is_quota_error(message: str) -> bool:
    low = (message or "").lower()
    return "resource_exhausted" in low or "resource exhausted" in low or (" 429" in f" {low}" and "quota" in low)


def quota_type(message: str) -> str | None:
    """RPD / TPM / RPM from the API's own quota ids; None if not stated."""
    ids = [q.lower() for q in _QUOTA_ID.findall(message or "")]
    if any("perday" in q or "per_day" in q for q in ids):
        return "RPD"
    if any(("token" in q) and ("perminute" in q or "per_minute" in q) for q in ids):
        return "TPM"
    if any("perminute" in q or "per_minute" in q for q in ids):
        return "RPM"
    return None


def next_pacific_midnight(at: datetime) -> datetime:
    """Next midnight in America/Los_Angeles after ``at``, as UTC (DST-aware)."""
    local = at.astimezone(PACIFIC)
    nxt = datetime(local.year, local.month, local.day, tzinfo=PACIFIC) + timedelta(days=1)
    # Rebuild from the calendar date so the wall clock is exactly 00:00 even
    # across a DST change.
    nxt = datetime(nxt.year, nxt.month, nxt.day, tzinfo=PACIFIC)
    return nxt.astimezone(timezone.utc)


def parse(message: str, *, fallback_model: str | None = None, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    kind = quota_type(message)
    m = _MODEL.search(message or "")
    model = m.group(1) if m else None
    info: dict[str, Any] = {
        "quota_type": kind,
        "model": model or fallback_model,
        "model_from_error": bool(model),
        "detected_at": now.isoformat(),
        "reset_at": None,
        "reset_basis": None,
        "retry_after_seconds": None,
    }
    if kind == "RPD":
        info["reset_at"] = next_pacific_midnight(now).isoformat()
        info["reset_basis"] = "estimate_pacific_midnight"
    elif kind in ("RPM", "TPM"):
        r = _RETRY_DELAY.search(message or "")
        if r:
            secs = float(r.group(1))
            info["retry_after_seconds"] = secs
            info["reset_at"] = (now + timedelta(seconds=secs)).isoformat()
            info["reset_basis"] = "retry_info"
    return info


def _load() -> dict[str, dict[str, Any]]:
    """Every saved problem, active or not (the older one-record file included)."""
    try:
        data = safe_io.read_json(STATE_PATH, {})  # waits for a briefly busy file
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    if isinstance(data.get("problems"), dict):
        return {str(k): v for k, v in data["problems"].items() if isinstance(v, dict)}
    if data.get("state") in ("exhausted", "overloaded"):
        return {str(data.get("model") or ALL_MODELS): data}
    return {}


def _save(problems: dict[str, dict[str, Any]]) -> None:
    text = json.dumps({"version": 2, "problems": problems})
    try:
        STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = STATE_PATH.with_name(STATE_PATH.name + ".tmp")
        try:
            tmp.write_text(text, encoding="utf-8")
            os.replace(tmp, STATE_PATH)
        except OSError:
            STATE_PATH.write_text(text, encoding="utf-8")
    except OSError:
        pass


def _time(value: Any) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def is_active(p: dict[str, Any], now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    if p.get("state") == "blocked":
        return True
    last = _time(p.get("last_at") or p.get("detected_at"))
    if p.get("state") == "exhausted":
        reset = _time(p.get("reset_at")) if p.get("reset_at") else None
        if reset is not None:
            return now < reset
        limit = PER_MINUTE_S if p.get("quota_type") in ("RPM", "TPM") else ACTIVE_S
        return last is not None and now - last < timedelta(seconds=limit)
    return p.get("state") == "overloaded" and last is not None and now - last < timedelta(seconds=ACTIVE_S)


def active_problems(now: datetime | None = None) -> dict[str, dict[str, Any]]:
    """The problems active now, per model (ALL_MODELS = key or connection)."""
    with _lock:
        return {k: v for k, v in _load().items() if is_active(v, now)}


def _record(key: str, problem: dict[str, Any]) -> None:
    now = datetime.now(timezone.utc)
    active = {k: v for k, v in _load().items() if is_active(v, now)}  # history is dropped here
    general = active.get(ALL_MODELS)
    if general and key != ALL_MODELS:
        # Google answered about this model: the connection works, and an answer
        # about its quota or existence means the key was accepted.
        accepted = problem.get("state") in ("exhausted", "blocked")
        if accepted or (general.get("reason") == "network" and problem.get("reason") == "busy"):
            del active[ALL_MODELS]
    old = active.get(key)
    same = old and old.get("state") == problem.get("state") and old.get("reason") == problem.get("reason")
    active[key] = {**problem, "detected_at": (old or {}).get("detected_at") if same else now.isoformat(),
                   "last_at": now.isoformat()}
    _save(active)


def _daily_stop(key: str) -> bool:
    p = active_problems().get(key)
    return bool(p and p.get("state") == "exhausted" and p.get("quota_type") == "RPD" and p.get("reset_at"))


KEY_RECHECK_S = 600.0


def blocked(model: str | None, now: datetime | None = None) -> tuple[str, dict[str, Any], float] | None:
    """Why a request to ``model`` cannot succeed now, asked BEFORE sending it
    (22 Dec: a read-ahead was sent right after Google had said the day's quota
    was used up). ``("quota"|"key"|"model"|"rate", problem, seconds left)`` or
    None. Only what Google itself answered blocks anything:
    - a daily quota stop, until its reset;
    - a refused key or unknown model, for KEY_RECHECK_S after the last refusal
      (then one request may find out whether it was put right);
    - a per-minute limit, for as long as Google said."""
    now = now or datetime.now(timezone.utc)
    found = active_problems(now)
    for key in (ALL_MODELS, model or ""):
        p = found.get(key)
        if not p:
            continue
        if p.get("state") == "blocked":
            last = _time(p.get("last_at") or p.get("detected_at"))
            left = KEY_RECHECK_S - (now - last).total_seconds() if last else 0.0
            if left > 0:
                return ("key" if p.get("reason") == "invalid_key" else "model"), p, left
        elif p.get("state") == "exhausted" and p.get("reset_at"):
            reset = _time(p["reset_at"])
            left = (reset - now).total_seconds() if reset else 0.0
            if left > 0:
                return ("quota" if p.get("quota_type") == "RPD" else "rate"), p, left
    return None


def _outdated(key: str, sent_at: datetime | None) -> bool:
    """The failed request was sent before the model's latest answer: it says
    nothing about now (a 120 s time limit can end after Gemini recovered)."""
    ok = max(_last_ok.values(), default=None) if key == ALL_MODELS else _last_ok.get(key)
    return sent_at is not None and ok is not None and sent_at < ok


def note_failure(message: str, *, fallback_model: str | None = None) -> dict[str, Any] | None:
    """Record a quota error; returns the quota info, or None if not a quota error."""
    if not is_quota_error(message):
        return None
    info = parse(message, fallback_model=fallback_model)
    with _lock:
        _record(fallback_model or info["model"] or ALL_MODELS, {"state": "exhausted", **info})
    return info


_OVERLOAD = re.compile(r"\b(503|500|502|504)\b|overloaded|unavailable|temporarily|internal error|deadline", re.I)


def is_overload_error(message: str) -> bool:
    """A provider-side problem (Gemini busy / down), NOT a quota limit."""
    return bool(message) and not is_quota_error(message) and bool(_OVERLOAD.search(message))


def note_overloaded(message: str, *, fallback_model: str | None = None, sent_at: datetime | None = None) -> bool:
    """Record that Gemini answered "overloaded / unavailable" (after the bounded
    retries). Never replaces a daily quota stop whose reset has not passed."""
    if not is_overload_error(message):
        return False
    m = _MODEL.search(message or "")
    return note_trouble("busy", fallback_model or (m.group(1) if m else None), sent_at=sent_at)


def note_trouble(reason: str, model: str | None, *, sent_at: datetime | None = None) -> bool:
    """Record a problem that is not a quota limit: "busy", "timeout", "network",
    "invalid_key" or "model_unavailable"."""
    blocked = reason in ("invalid_key", "model_unavailable")
    key = ALL_MODELS if reason in ("network", "invalid_key") else model or ALL_MODELS
    with _lock:
        if _daily_stop(key) or (model is None and any(map(_daily_stop, _load()))) or (not blocked and _outdated(key, sent_at)):
            return False
        _record(key, {"state": "blocked" if blocked else "overloaded", "reason": reason, "model": model})
        _failed_sent.pop(key, None)
        if sent_at is not None:
            _failed_sent[key] = sent_at
    return True


def note_success(model: str | None = None, *, sent_at: datetime | None = None,
                 answered_at: datetime | None = None) -> None:
    """A real Gemini request succeeded: the model's problem is over (and the
    key and the connection work). Without a model: everything is over. A
    request sent before a quota ran out does not prove that quota is back.
    ``answered_at``: when the answer arrived. The next request leaves the queue
    a moment before this is recorded, and its failure is news, not history."""
    now = datetime.now(timezone.utc)
    with _lock:
        if model:
            _last_ok[model] = min(now, answered_at or now)
        problems = _load()
        keep = {}
        for k, p in problems.items():
            hit = model is None or k in (model, ALL_MODELS)
            if hit and p.get("state") == "exhausted" and sent_at is not None:
                last = _time(p.get("last_at") or p.get("detected_at"))
                hit = last is None or last < sent_at
            elif hit and p.get("state") == "overloaded" and answered_at is not None and k in _failed_sent:
                hit = _failed_sent[k] < answered_at  # equal (Windows' clock has 16 ms steps): it left after the answer
            if not hit and is_active(p, now):
                keep[k] = p
        if keep != problems:
            _save(keep)


def clear() -> None:
    """The key was replaced or removed: the old key's problems are over."""
    with _lock:
        _last_ok.clear()
        _failed_sent.clear()
        if _load():
            _save({})


def status(model: str | None = None) -> dict[str, Any]:
    """The problem active now for ``model`` (or the latest of any model), or
    ``{"state": "ok"}``. Only reads: a refresh can never create a warning."""
    found = [p for k, p in active_problems().items() if model is None or k in (model, ALL_MODELS)]
    if not found:
        return {"state": "ok"}
    rank = {"blocked": 2, "exhausted": 1}
    return dict(max(found, key=lambda p: (rank.get(str(p.get("state")), 0), str(p.get("last_at") or p.get("detected_at") or ""))))
