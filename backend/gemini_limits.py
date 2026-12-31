"""Time limit for every Gemini request, and diagnostics for long waits.

Why: the google-genai SDK sends a request with NO time limit unless one is
given (its HTTP client then uses ``timeout=None``). A connection that dies
silently (Wi-Fi change, sleep/resume) could then keep a worker thread, and the
per-picture / per-section / per-book lock it holds, busy for ever.

How: every Gemini request goes through :func:`generate_content`, which adds a
per-request time limit through the SDK's own supported option
(``GenerateContentConfig.http_options = HttpOptions(timeout=<ms>)``; verified
on google-genai 3.6.1). ``Client(...)`` is created exactly as before. When the
limit is reached the SDK's HTTP client raises its own timeout error inside the
worker thread, so the normal error path runs: the call returns an honest
"timeout" error, the ``with lock:`` around it ends, and the thread is free.
Nothing here releases a lock or abandons a thread while a request runs.

Retry policy (see :func:`timeout_phase`):
- connect / pool timeout: the request never left this computer, so it is
  safe to try again (the existing bounded retries apply);
- read / write timeout: Gemini may already have received (and counted) the
  request, so this call does not repeat it. The reader that is waiting asks
  again a bounded number of times (frontend lib/geminiRecovery.ts).

Settings (environment, read on every request; invalid values -> default):
- ``MV_GEMINI_TIMEOUT_S``  per-request limit, default 150 s (1..1800); while
  Gemini is slow a third longer (:func:`request_timeout_s`);
- ``MV_LOCK_WAIT_WARN_S``  log a wait for a busy lock after this long,
  default 60 s (1..3600).

Logs never contain an API key, a prompt, page text or a narration: only the
workflow, the operation, the model name, ids, the phase and timings.
"""
from __future__ import annotations

import asyncio
import logging
import math
import os
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from typing import Any, AsyncIterator, Iterator

logger = logging.getLogger("mangaverse.gemini")

TIMEOUT_ENV = "MV_GEMINI_TIMEOUT_S"
# Good answers of 22-28 Dec needed up to 132 s (100, 113, 116 and 132 s). With 120 s,
# and since 26 Dec 90 s without a word, those were thrown away, already counted by
# Google, and asked for again (28 Dec: four minutes of silence at picture 6).
DEFAULT_TIMEOUT_S = 150.0
SLOW_FACTOR = 4 / 3  # after a request without an answer: 200 s
MIN_TIMEOUT_S, MAX_TIMEOUT_S = 1.0, 1800.0

LOCK_WARN_ENV = "MV_LOCK_WAIT_WARN_S"
DEFAULT_LOCK_WARN_S = 60.0
MIN_LOCK_WARN_S, MAX_LOCK_WARN_S = 1.0, 3600.0

_warned_values: set[tuple[str, str]] = set()
_warned_lock = threading.Lock()


def _env_seconds(name: str, default: float, lo: float, hi: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        value = float("nan")
    if value != value or not (lo <= value <= hi):  # NaN, inf or out of range
        with _warned_lock:
            first = (name, raw) not in _warned_values
            _warned_values.add((name, raw))
        if first:
            logger.warning("%s=%r is not a number of seconds between %g and %g; using %g.",
                           name, raw[:40], lo, hi, default)
        return default
    return value


def request_timeout_s() -> float:
    """The per-request Gemini time limit, in seconds; for a streamed answer, how
    long it may stay silent. Longer for a while after a request got no answer:
    the same limit again would most likely only end the next one too."""
    from . import gemini_health

    base = _env_seconds(TIMEOUT_ENV, DEFAULT_TIMEOUT_S, MIN_TIMEOUT_S, MAX_TIMEOUT_S)
    return min(MAX_TIMEOUT_S, base * SLOW_FACTOR) if gemini_health.slow() else base


def lock_warn_s() -> float:
    return _env_seconds(LOCK_WARN_ENV, DEFAULT_LOCK_WARN_S, MIN_LOCK_WARN_S, MAX_LOCK_WARN_S)


def _types() -> Any:
    from google.genai import types  # the installed SDK (google-genai)

    return types


def _request_key(model: str, contents: Any, config_fields: dict[str, Any] | None) -> str | None:
    """Fingerprint of a request: model, settings, text and picture bytes.
    None when some part cannot be read exactly (then it is never shared)."""
    import hashlib
    import json as _json

    h = hashlib.sha256()

    def add(x: Any) -> bool:
        if isinstance(x, str):
            h.update(b"s" + x.encode("utf-8", "surrogatepass") + b"\0")
        elif isinstance(x, (bytes, bytearray)):
            h.update(b"b" + bytes(x) + b"\0")
        elif isinstance(x, (list, tuple)):
            h.update(b"[")
            if not all(add(y) for y in x):
                return False
            h.update(b"]")
        elif getattr(x, "inline_data", None) is not None:
            d = x.inline_data
            if not isinstance(getattr(d, "data", None), (bytes, bytearray)):
                return False
            h.update(b"i" + str(getattr(d, "mime_type", "")).encode() + b"\0" + bytes(d.data) + b"\0")
        elif isinstance(getattr(x, "text", None), str):
            h.update(b"t" + x.text.encode("utf-8", "surrogatepass") + b"\0")
        else:
            return False
        return True

    try:
        h.update(model.encode() + b"\0" + _json.dumps(config_fields or {}, sort_keys=True, default=repr).encode())
        return h.hexdigest() if add(contents) else None
    except Exception:  # noqa: BLE001 - never block a request on fingerprinting
        return None


# Identical requests in flight at the same moment (a page asked twice by a UI
# refresh, the Reader and Magic Copy-Paste on the same picture, a retry racing
# its original): only the first is sent; the others wait for it and reuse its
# reply (counted as reuse in api_usage). If the first fails, the others get the
# same error (22 Dec: each used to send its own request into the same failure);
# the reader asks again after the shared pause. Only when the first was never
# sent (its page was left, or it was held back) does another send its own. Finished replies are NOT kept here: a caller that
# re-sends because a reply failed its checks must get a fresh answer.
_inflight: dict[str, dict[str, Any]] = {}
_inflight_lock = threading.Lock()


def generate_content(client: Any, *, model: str, contents: Any, config_fields: dict[str, Any] | None = None) -> Any:
    """The one place a Gemini request is sent. Same request as before (same
    model, contents and config fields) plus the per-request time limit;
    identical requests already in flight are not sent twice."""
    key = _request_key(model, contents, config_fields)
    if key is None:
        return _send(client, model=model, contents=contents, config_fields=config_fields)
    with _inflight_lock:
        slot = _inflight.get(key)
        leader = slot is None
        if leader:
            slot = _inflight[key] = {"done": threading.Event(), "resp": None, "ok": False, "error": None}
    if not leader:
        from . import api_usage

        # Longer than the first one's own limits (queue + request), so a slow
        # request is never sent a second time beside itself.
        done = slot["done"].wait(timeout=2 * request_timeout_s() + 60)
        if done and slot["error"] is not None:
            api_usage.mark_shared()
            raise slot["error"]
        if done and slot["ok"]:
            api_usage.mark_shared()
            logger.info("gemini request shared: an identical request was already being sent (model=%s)", model)
            return slot["resp"]
        return _send(client, model=model, contents=contents, config_fields=config_fields)
    try:
        resp = _send(client, model=model, contents=contents, config_fields=config_fields)
        slot["resp"], slot["ok"] = resp, True
        return resp
    except NotSent:
        raise
    except Exception as e:
        slot["error"] = e
        raise
    finally:
        slot["done"].set()
        with _inflight_lock:
            if _inflight.get(key) is slot:
                del _inflight[key]


# ---------------------------------------------------------------------------
# One gate for every Gemini request in the app (20 Dec, round 5). Before it,
# the Reader, Magic, Books and Story Mode each sent on their own: read-ahead
# could hold the only free moment while the listener waited for the current
# page, and a rate-limit answer slowed only Story Mode (the others kept
# sending into the limit). Now:
#  - "now" requests (the page/picture someone is waiting for) are served
#    before "ahead" requests (read-ahead, background preparation);
#  - "ahead" never takes the last free slot, so a "now" request starts at once;
#  - slots adapt: 3 normally (22 Dec, was 2: read-ahead then waited for the
#    page being read to be answered, 31 s in the owner's session, before it
#    was even sent), 1 after a rate-limit answer until 5 successes, and 1
#    while Gemini is failing (gemini_health): one probe, never a storm;
#  - consecutive sends are spaced by pacing.delay() (0.35 s normally, longer
#    after a rate-limit answer, Google's retry delay when it gives one) for
#    every feature;
#  - a wait is bounded (never forever): after the limit the request is sent,
#    or handed back when that would exceed the total.
#  - a request whose reader has left does not keep the active reader waiting
#    (_room); the total never exceeds SLOTS_NORMAL.
#  - read-ahead never goes before a page someone waits for: that page counts
#    from the moment it is asked for (waited_for), not only once it stands here.
# Nothing is dropped or reordered within a feature; the gate only decides
# WHEN a request is sent.
# ---------------------------------------------------------------------------
import contextvars as _cv
import re as _re

PRIORITY: _cv.ContextVar[str] = _cv.ContextVar("gemini_priority", default="now")
SLOTS_NORMAL = 3
SLOTS_LIMITED = 1
CALM_AFTER = 5  # successes after a rate-limit answer before 2 slots again
_gate = threading.Condition()
_active = 0
_active_ahead = 0
_last_error = -1e9  # a request just failed: its cause is being recorded (gemini_health)
_waiting_now = 0
_last_start = 0.0
_limited_until_successes = 0
_stats = {"sent": 0, "waited_now": 0, "waited_ahead": 0, "max_wait_now_s": 0.0, "max_wait_ahead_s": 0.0,
          "forced_after_limit": 0}


# Called once just before a request is queued for sending (23 Dec): local
# work that held back for this request (Magic's background picture
# preparation) resumes while Gemini answers. Never affects the request.
BEFORE_SEND: _cv.ContextVar[Any] = _cv.ContextVar("gemini_before_send", default=None)


# An explicit click. "retry": the reader pressed Play / Retry, so one request
# goes out even during the common pause. "test": Settings' connection test, the
# way to find out whether a refused key or a used-up quota works again.
EXPLICIT: _cv.ContextVar[str | None] = _cv.ContextVar("gemini_explicit", default=None)
RETRY_MIN_GAP_S = 5.0   # repeated clicks: not faster than this after a failure
SHORT_WAIT_S = 8.0      # a pause no longer than this is waited out, a longer one is handed back
QUEUE_AGAIN_S = 15.0    # handed back from a full queue: ask again after this
AHEAD_QUIET_S = 30.0    # read-ahead may ask a failing Gemini only this long after the failure


# This request prepares the group AFTER a running one (preparation.py): 1, or
# 2 for the group after that, asked for only while Gemini is slow and nothing
# can be heard.
BESIDE: _cv.ContextVar[int] = _cv.ContextVar("gemini_beside", default=0)


# Whose turn it is among the groups of one book (preparation.Lane).
TURN: _cv.ContextVar[Any] = _cv.ContextVar("gemini_turn", default=None)


def set_priority(value: str | None) -> Any:
    EXPLICIT.set("retry" if value == "user" else None)
    return PRIORITY.set("ahead" if value == "ahead" else "now")


@contextmanager
def explicit_test() -> Iterator[None]:
    tok = EXPLICIT.set("test")
    try:
        yield
    finally:
        EXPLICIT.reset(tok)


def held(model: str | None) -> tuple[str, float] | None:
    """Why this request must not be sent now, and for how long: checked before
    it is queued and again before it leaves the queue. ``None`` = send it."""
    from . import gemini_health, gemini_quota, narration_log

    explicit = EXPLICIT.get()
    if explicit == "test":
        return None
    stop = gemini_quota.blocked(model)
    if stop:
        return stop[0], stop[2]
    ahead = PRIORITY.get() == "ahead"
    failed = narration_log.failed_tries()
    if narration_log.tries_over():
        return "tries", 0.0
    if ahead and failed >= narration_log.AHEAD_TRIES:
        return "deferred", gemini_health.DELAYS[-1]  # the rest is for narration itself
    left = gemini_health.remaining(ahead)
    if explicit == "retry" and gemini_health.since_failure() >= RETRY_MIN_GAP_S:
        return None
    if left > 0:
        return "deferred", left
    if ahead and gemini_health.failures(ahead):
        if _someone_waits():
            return "deferred", QUEUE_AGAIN_S  # Gemini is failing: that page first, and alone
        if gemini_health.failures(ahead) >= gemini_health.GIVE_UP_AFTER:
            return "deferred", gemini_health.DELAYS[-1]  # rests until a page someone waits for is answered
        quiet = AHEAD_QUIET_S - gemini_health.since_failure(ahead)
        if quiet > 0:
            return "deferred", max(1.0, quiet)
    return None


def slots(ahead: bool = False) -> int:
    from . import gemini_health

    return SLOTS_LIMITED if _limited_until_successes > 0 or gemini_health.failures(ahead) > 0 else SLOTS_NORMAL


class NotSent(Exception):
    """The request was dropped BEFORE it was sent: nothing reached Google and
    it is not counted as a request. ``reason``: "deferred" (Gemini is failing),
    "cancelled" (the reader left or stopped), "queue" (it waited as long as
    allowed behind other requests), "quota" / "key" / "model" /
    "rate" (gemini_quota.blocked: it could not have succeeded), "tries" (this
    item had all its tries since the last click, narration_log.tries_over)."""

    def __init__(self, reason: str, wait_s: float = 0.0) -> None:
        super().__init__(reason)
        self.reason = reason
        self.wait_s = wait_s


# Who a request belongs to ("magic:<session>", "story:<book>"). Leaving that
# page drops its requests that are still waiting; one already sent is allowed
# to finish, because its answer is saved and will be reused.
_scope: _cv.ContextVar[tuple[str, int] | None] = _cv.ContextVar("gemini_scope", default=None)
_epochs: dict[str, int] = {}
# Requests on their way to Google now: {"scope": name or None, "ahead": bool,
# "abandoned": bool}. A sent request cannot be called back; when its reader has
# left it is "abandoned": it finishes and its answer is saved, but it no longer
# keeps the reader who is active now waiting (23 Dec: a page of the story stood
# 77 s behind a Magic picture nobody was waiting for any more).
_running: list[dict[str, Any]] = []


# Pages someone waits for, from the moment the reader asks until the reply: the
# local work before the request (the picture's text) took 0.2 s on 23 Dec, 14:15:46,
# and the read-ahead for the next picture slipped into the only slot meanwhile.
_asking: list[dict[str, Any]] = []
# ... and between two tries: {reader: until when it is expected to ask again}.
_asks_again: dict[str, float] = {}
_ask: _cv.ContextVar[dict[str, Any] | None] = _cv.ContextVar("gemini_ask", default=None)
ASKS_AGAIN_GRACE_S = 20.0  # after the pause it was told; then nobody seems to wait any more
YIELD_S = 0.5              # read-ahead looks again after this: the waited page may arrive just after it


@contextmanager
def waited_for() -> Iterator[Any]:
    """Around one reader request (after set_priority and set_scope). Yields a
    function for its reply: ``return asked(await ...)``. Read-ahead: nothing."""
    if PRIORITY.get() == "ahead":
        yield lambda reply: reply
        return
    scope = _scope.get()
    me: dict[str, Any] = {"sent": False, "at": time.monotonic()}
    again = 0.0

    def asked(reply: Any) -> Any:
        nonlocal again
        if isinstance(reply, dict) and not reply.get("ok"):
            again = float(reply.get("retry_after_s") or 0.0)
        return reply

    tok = _ask.set(me)
    with _gate:
        _asking.append(me)
        if scope:
            _asks_again.pop(scope[0], None)
        _gate.notify_all()
    try:
        yield asked
    finally:
        _ask.reset(tok)
        with _gate:
            _asking[:] = [a for a in _asking if a is not me]
            if again > 0 and scope and not cancelled():
                _asks_again[scope[0]] = time.monotonic() + again + ASKS_AGAIN_GRACE_S
            _gate.notify_all()


def waited_s() -> float:
    """How long the reader of this request has been waiting already (0: nobody waits)."""
    me = _ask.get()
    return time.monotonic() - me["at"] if me else 0.0


def _someone_waits() -> bool:
    if _asking:
        return True
    now = time.monotonic()
    for name in [n for n, until in list(_asks_again.items()) if until <= now]:
        _asks_again.pop(name, None)
    return bool(_asks_again)


def reader_scope(kind: str, item: str, session: str | None) -> str:
    """Whose request it is: one playback session of a reader, so stopping it
    never drops the requests of another window with the same book."""
    ok = session is not None and _re.fullmatch(r"[A-Za-z0-9_-]{8,64}", session)
    return f"{kind}:{item}:{session}" if ok else f"{kind}:{item}"


def set_scope(name: str) -> None:
    with _gate:
        _scope.set((name, _epochs.get(name, 0)))
        for r in _running:  # the same reader is back: what it asked for is wanted again
            if r["scope"] == name:
                r["abandoned"] = False


def cancel_waiting(name: str) -> None:
    with _gate:
        # Newest last; only the oldest name is forgotten. (Emptying the list
        # made a running request of another reader look cancelled.)
        _epochs[name] = _epochs.pop(name, 0) + 1
        _asks_again.pop(name, None)
        if len(_epochs) > 500:
            del _epochs[next(iter(_epochs))]
        for r in _running:
            if r["scope"] == name:
                r["abandoned"] = True
        _gate.notify_all()


def cancelled() -> bool:
    s = _scope.get()
    return s is not None and _epochs.get(s[0], 0) != s[1]


def pause(seconds: float) -> None:
    """Wait before a retry; NotSent as soon as nobody wants it any more."""
    from . import narration_log

    narration_log.stage("pause")
    narration_log.event("retry_wait", seconds=float(seconds), source="backend")
    if _scope.get() is None:
        time.sleep(seconds)
        return
    left = seconds
    while not cancelled():
        if left <= 0:
            return
        time.sleep(min(left, 0.5))
        left -= 0.5
    raise NotSent("cancelled")


def note_outcome(*, rate_limited: bool) -> None:
    """Called after each attempt (story_service retry loop)."""
    global _limited_until_successes
    with _gate:
        if rate_limited:
            _limited_until_successes = CALM_AFTER
        elif _limited_until_successes > 0:
            _limited_until_successes -= 1
        _gate.notify_all()


def gate_status() -> dict[str, Any]:
    with _gate:
        return {"slots": slots(), "active": _active, "waiting_now": _waiting_now,
                "abandoned": sum(r["abandoned"] for r in _running), **_stats}


def _room(ahead: bool) -> bool:
    """May one more request leave now? (_gate is held.)

    Never more than SLOTS_NORMAL at once, whatever happens. With one slot (Gemini
    is failing) ONE abandoned request does not count, so the reader who is active
    now can ask beside it; never more than one, so leaving again and again cannot
    pile requests up. After a rate-limit answer everything counts.
    Read-ahead: one at a time, and one beside it (an abandoned one is nobody's read-ahead any more),
    and one slot is left for a page someone waits for (but see ``third``)."""
    if _active >= SLOTS_NORMAL:
        return False
    left = sum(r["abandoned"] for r in _running)
    if slots(ahead) == SLOTS_LIMITED:
        mine = _active - (min(1, left) if _limited_until_successes == 0 else 0)
        return mine < SLOTS_LIMITED and not (ahead and _waiting_now)
    if not ahead:
        return True
    # One ordinary read-ahead and, beside it, one second group of the same reading
    # (preparation.py, 24 Dec). A group beside (1) may also leave while the group
    # beside the request BEFORE is still on its way: that one is then the group
    # being waited for (25 Dec). Two at once either way, one slot left free.
    # 25 Dec: the third one (2) may take the last slot: what the listener waits
    # for is then already on its way, and Gemini has been silent for long.
    third = int(BESIDE.get()) == 2
    others = sum(r["ahead"] and not r["abandoned"] and int(r.get("beside") or 0) == int(BESIDE.get()) for r in _running)
    return SLOTS_NORMAL - _active >= (1 if third else 2) and (others <= 0 or int(BESIDE.get()) == 1) and _waiting_now == 0


@contextmanager
def _slot(model: str | None = None) -> Iterator[None]:
    global _active, _active_ahead, _last_error, _waiting_now, _last_start
    from . import api_usage, gemini_health, narration_log, pacing

    pri = PRIORITY.get()
    turn = TURN.get()
    if turn is not None:
        turn.wait_turn()
    t0 = time.monotonic()
    narration_log.stage("queued")
    narration_log.event("queued", priority=pri)
    limit = request_timeout_s() + 30
    forced = False
    with _gate:
        if pri == "now":
            _waiting_now += 1
        try:
            while True:
                if cancelled():
                    raise NotSent("cancelled")
                hold = held(model)
                if hold and (pri == "ahead" or hold[0] in ("quota", "key", "model") or hold[1] > SHORT_WAIT_S):
                    raise NotSent(*hold)
                gap = _last_start + pacing.delay() - time.monotonic()
                ok = _room(pri == "ahead")
                if ok and pri == "ahead":
                    # Never just before a page someone waits for. Bounded: that
                    # page may itself be waiting for this very read-ahead.
                    look = YIELD_S - (time.monotonic() - t0)
                    if look > 0 and (gemini_health.failures(ahead=True) or any(not a["sent"] for a in _asking)):
                        gap = max(gap, look)
                if hold:
                    gap = max(gap, hold[1])
                # Nothing slips out between a failure and its being noted (a
                # read-ahead was sent straight into the outage, 22 Dec).
                gap = max(gap, _last_error + 0.3 - time.monotonic())
                if ok and gap <= 0:
                    break
                left = limit - (time.monotonic() - t0)
                if left <= 0:
                    # Waited as long as a request can last. A page someone waits
                    # for goes now, but never beyond the total limit; read-ahead
                    # is handed back (23 Dec: every waiting request was sent at
                    # this point, however many were still running).
                    if pri == "ahead" or _active >= SLOTS_NORMAL:
                        raise NotSent("queue", QUEUE_AGAIN_S)
                    forced = True
                    break
                _gate.wait(timeout=min(left, 1.0, max(0.05, gap) if ok else 1.0))
        finally:
            if pri == "now":
                _waiting_now -= 1
        _active += 1
        _active_ahead += pri == "ahead"
        mine = _scope.get()
        me = {"scope": mine[0] if mine else None, "ahead": pri == "ahead", "abandoned": False,
              "beside": int(BESIDE.get()) if pri == "ahead" else 0}
        _running.append(me)
        if (asked := _ask.get()) is not None and not asked["sent"]:
            asked["sent"] = True
            _gate.notify_all()
        _last_start = time.monotonic()
        waited = _last_start - t0
        api_usage.note_gate_wait(waited, _last_start)
        _stats["sent"] += 1
        if forced:
            _stats["forced_after_limit"] += 1
        if waited > 0.5:
            key = "now" if pri == "now" else "ahead"
            _stats[f"waited_{key}"] += 1
            _stats[f"max_wait_{key}_s"] = round(max(_stats[f"max_wait_{key}_s"], waited), 2)
    if turn is not None:
        turn.asked()
    if waited > lock_warn_s():
        logger.warning("gemini request waited %.1f s for a free slot (priority=%s, slots=%d%s)",
                       waited, pri, slots(), ", sent after the wait limit" if forced else "")
    narration_log.stage("gemini")
    narration_log.event("request_start", priority=pri, queue_s=waited, attempt=narration_log.attempts())
    try:
        yield
        api_usage.note_answered()
    except Exception:
        with _gate:
            _last_error = time.monotonic()
        raise
    finally:
        with _gate:
            _active -= 1
            _active_ahead -= pri == "ahead"
            _running[:] = [r for r in _running if r is not me]
            _gate.notify_all()
        if me["abandoned"]:
            api_usage.note_abandoned()
            narration_log.event("abandoned_end")


def _send(client: Any, *, model: str, contents: Any, config_fields: dict[str, Any] | None = None) -> Any:
    try:
        from . import api_usage

        api_usage.note_request_pictures(sum(1 for part in contents if getattr(part, "inline_data", None) is not None)
                                        if isinstance(contents, (list, tuple)) else 0)
    except Exception:  # noqa: BLE001 - counting must never stop a request
        pass
    hook = BEFORE_SEND.get()
    if hook is not None:
        try:
            hook()
        except Exception:  # noqa: BLE001 - a resume signal must never stop a request
            pass
    with _slot(model):
        return _send_now(client, model=model, contents=contents, config_fields=config_fields)


def _send_now(client: Any, *, model: str, contents: Any, config_fields: dict[str, Any] | None = None) -> Any:
    types = _types()
    listener = ON_TEXT.get()
    limit = request_timeout_s()
    # For a stream the HTTP limit is the longest silence; Gemini itself is told how
    # long the whole answer may take (_receive), or it would end one still arriving.
    whole = {"headers": {"X-Server-Timeout": str(math.ceil(limit * (1 + STREAM_EXTRA)))}} if listener is not None else {}
    config = types.GenerateContentConfig(
        **(config_fields or {}),
        http_options=types.HttpOptions(timeout=int(round(limit * 1000)), **whole),
    )
    try:
        if listener is not None:
            return _receive(client.models.generate_content_stream(model=model, contents=contents, config=config), listener, limit)
        return client.models.generate_content(model=model, contents=contents, config=config)
    except Exception as e:
        e.limit_s = limit  # type: ignore[attr-defined]  # (it may be another one by the time this is reported)
        raise


# Set around a request whose answer is used part by part while it arrives
# (picture groups): called with ALL the text so far. The request is the same
# one request; only the answer is read as a stream.
ON_TEXT: _cv.ContextVar[Any] = _cv.ContextVar("gemini_on_text", default=None)
# A request that is only a second look at an answer already in hand: no quick
# repeat when Gemini is busy (each try very likely costs quota).
ONE_TRY: _cv.ContextVar[bool] = _cv.ContextVar("gemini_one_try", default=False)
STREAM_EXTRA = 0.5  # an answer that is really arriving at the time limit may take this much longer


class _Received:
    """A streamed answer put together, with the fields the callers read."""

    def __init__(self) -> None:
        self.text = ""
        self.usage_metadata: Any = None
        self.candidates: Any = None
        self.prompt_feedback: Any = None


def _receive(chunks: Any, listener: Any, limit: float) -> _Received:
    """Read a stream to its end. The HTTP time limit only covers the gap
    between two pieces, so the limit of the whole answer is kept here."""
    out = _Received()
    t0 = time.monotonic()
    for c in chunks:
        piece = getattr(c, "text", None) or ""
        out.text += piece
        for k in ("usage_metadata", "candidates", "prompt_feedback"):
            v = getattr(c, k, None)
            if v:
                setattr(out, k, v)
        if piece:
            try:
                listener(out.text)
            except Exception:  # noqa: BLE001 - the whole answer is still checked at the end
                logger.exception("a finished part of a streamed answer could not be used early")
        spent = time.monotonic() - t0
        if spent > limit * (1 + STREAM_EXTRA if out.text else 1):
            close = getattr(chunks, "close", None)
            if close:
                close()
            raise _READ[0]("the streamed answer did not end within its time limit") if _READ else TimeoutError("timeout")
    return out


# The SDK sends through httpx2 by default (and through httpx when a custom
# transport is configured); their exception classes are distinct, so both are
# recognised.
def _timeout_classes() -> tuple[tuple[type, ...], tuple[type, ...], tuple[type, ...]]:
    pre_send: list[type] = []
    read: list[type] = []
    any_timeout: list[type] = []
    for mod_name in ("httpx2", "httpx"):
        try:
            mod = __import__(mod_name)
        except ImportError:
            continue
        pre_send += [getattr(mod, n) for n in ("ConnectTimeout", "PoolTimeout") if hasattr(mod, n)]
        read += [getattr(mod, n) for n in ("ReadTimeout",) if hasattr(mod, n)]
        if hasattr(mod, "TimeoutException"):
            any_timeout.append(mod.TimeoutException)
    return tuple(pre_send), tuple(read), tuple(any_timeout)


_PRE_SEND, _READ, _ANY_TIMEOUT = _timeout_classes()


def timeout_phase(exc: BaseException) -> str | None:
    """``"connect"`` (never sent: safe to retry), ``"read"`` / ``"write"``
    (may have been received: never retried automatically), or None when the
    error is not an HTTP time limit."""
    if _PRE_SEND and isinstance(exc, _PRE_SEND):
        return "connect"
    if _READ and isinstance(exc, _READ):
        return "read"
    if _ANY_TIMEOUT and isinstance(exc, _ANY_TIMEOUT):
        return "write"  # WriteTimeout (or another post-connect limit): treated like read
    return None


def limit_of(exc: BaseException) -> float:
    """The limit that ``exc`` ran into."""
    return getattr(exc, "limit_s", None) or request_timeout_s()


def timeout_message(phase: str, limit_s: float) -> str:
    """Plain text for the user. Classified as ``timeout`` by the existing error
    mapping; it carries no provider detail and no request content."""
    what = ("could not connect to Gemini" if phase == "connect"
            else "Gemini did not answer")
    return (f"Request timeout: {what} within {limit_s:g} s, so the request was stopped. "
            "Nothing was saved for it; earlier results are kept.")


def log_timeout(*, workflow: str, op: str, model: str | None, phase: str, limit_s: float, elapsed_s: float,
                attempt: int, attempts: int, retrying: bool) -> None:
    logger.warning(
        "Gemini request timed out: workflow=%s op=%s model=%s phase=%s limit=%gs elapsed=%.1fs attempt=%d/%d %s",
        workflow, op, model or "?", phase, limit_s, elapsed_s, attempt, attempts,
        "retrying (the request was never sent)" if retrying else "not retried automatically by this call",
    )


@contextmanager
def waited_lock(lock: threading.Lock, *, workflow: str, op: str, key: str) -> Iterator[None]:
    """``with lock:`` with a log line when the wait is long. Same locking as
    before: it always waits for the lock (never gives up, never takes it from
    the request holding it) and always releases it on the way out."""
    warn = lock_warn_s()
    t0 = time.monotonic()
    if not lock.acquire(timeout=warn):
        logger.warning("Waiting more than %gs for the %s lock: workflow=%s op=%s key=%s (another request for the "
                       "same item is still running; this one continues when it ends).", warn, op, workflow, op, key)
        lock.acquire()
        logger.warning("Got the %s lock after %.1fs: workflow=%s key=%s", op, time.monotonic() - t0, workflow, key)
    try:
        yield
    finally:
        lock.release()


@asynccontextmanager
async def waited_async_lock(lock: asyncio.Lock, *, workflow: str, op: str, key: str) -> AsyncIterator[None]:
    """``async with lock:`` with a log line when the wait is long (a timer
    only logs; the acquire itself is the plain one)."""
    warn = lock_warn_s()
    t0 = time.monotonic()
    loop = asyncio.get_running_loop()
    handle = loop.call_later(warn, lambda: logger.warning(
        "Waiting more than %gs for the %s lock: workflow=%s op=%s key=%s (another request for the same item is "
        "still running; this one continues when it ends).", warn, op, workflow, op, key))
    try:
        await lock.acquire()
    finally:
        handle.cancel()
    waited = time.monotonic() - t0
    if waited >= warn:
        logger.warning("Got the %s lock after %.1fs: workflow=%s key=%s", op, waited, workflow, key)
    try:
        yield
    finally:
        lock.release()
