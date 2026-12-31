"""Shared outage state for Gemini (22 Dec).

Why (the owner's real session, 22 Dec 11:12-11:14): a read-ahead got no answer,
then the page being read AND a read-ahead group each ran their own quick
retries (1.5 s, 3 s) against a Gemini answering 503. Six requests were spent in
two minutes, in parallel, and both gave up although Google said "usually
temporary".

Now every feature shares one picture of Gemini's health:
- each temporary failure (busy / no answer / no connection) lengthens a common
  pause (DELAYS; random extra up to 30 %, or Google's own delay when it is
  longer), and one real answer ends it;
- during that pause nothing is sent (gemini_limits); after it ONE request asks;
- a failed request very likely costs quota (the owner's 22 Dec: the free tier's
  20 requests a day were used up by 5 answers and 14 failures), so the pauses
  grow fast. After GIVE_UP_AFTER failures the pause is longer than the readers
  let read-ahead wait (frontend geminiRecovery MAX_AUTO_WAIT_S). The page the
  listener waits for goes through it, with at most MAX_OUTAGE_TRIES tries;
- a request that got no answer (time limit) counts twice: it held the reader
  for two minutes and Google may have counted it;
- the page someone waits for is not made to wait once more after it: the time
  that request took is taken off the pause (28 Dec: 91 s without an answer,
  then 51 s of pause);
- for SLOW_FOR_S after it Gemini counts as slow: requests get a longer limit
  (gemini_limits), and picture groups get smaller (preparation);
- a connection that could not be made never reached Google and costs nothing:
  it is tried again soon (FREE_DELAYS);
- the caller is told when asking again makes sense (``retry_after_s``).

- a failure only counts if it is news: a request that was sent BEFORE Gemini's
  latest real answer and fails after it says nothing about now (23 Dec: such a
  504 put the whole app into outage mode while the warning, which already had
  this rule in gemini_quota, rightly stayed away).

- a failed read-ahead is counted apart (23 Dec): it holds back read-ahead, as
  every failure does, but never the page someone waits for (the 503 of picture 34
  made picture 33 wait 101 s without ever being sent).

Quota and rate-limit answers are NOT handled here (gemini_quota, pacing).
In memory only: a restart starts healthy.
"""
from __future__ import annotations

import random
import re
import threading
import time
from typing import Any

DELAYS = (4.0, 15.0, 45.0, 90.0, 240.0, 420.0, 600.0)
FREE_DELAYS = (1.5, 3.0, 8.0, 12.0, 16.0, 20.0)
GIVE_UP_AFTER = 5
JITTER = 0.3
MAX_HINT_S = 300.0  # a provider delay longer than this is not waited for blindly
FORGET_AFTER_S = 1200.0  # longer than the longest pause
SLOW_FOR_S = 1200.0
OUTAGE_FROM = 2  # failures in a row: from here on one request per round

_lock = threading.Lock()
_failures = 0  # may have cost quota
_free = 0      # never reached Google
_until = 0.0
_last_failure = 0.0
_kind: str | None = None
# The same for failed read-ahead: seen by read-ahead only (``ahead=True``).
_ahead_failures = 0
_ahead_free = 0
_ahead_until = 0.0
_ahead_last_failure = 0.0
_ahead_kind: str | None = None
_no_answer_at = -1e9  # when a request last ended without an answer
_last_ok = -1e9  # when Gemini last really answered (monotonic)

_RETRY_DELAY = re.compile(r"""['"]retryDelay['"]\s*:\s*['"]([0-9]+(?:\.[0-9]+)?)s['"]""")


def provider_delay(exc: BaseException) -> float | None:
    """The delay Google gave (RetryInfo in the error, or a Retry-After header)."""
    m = _RETRY_DELAY.search(str(exc))
    raw: Any = m.group(1) if m else None
    if raw is None:
        headers = getattr(getattr(exc, "response", None), "headers", None)
        try:
            raw = headers.get("retry-after") if headers is not None else None
        except Exception:  # noqa: BLE001
            raw = None
    try:
        value = float(raw)  # an HTTP date is not used
    except (TypeError, ValueError):
        return None
    return min(MAX_HINT_S, value) if value > 0 else None


def outdated(sent_at: float | None) -> bool:
    """Was this request sent before Gemini's latest real answer?"""
    return sent_at is not None and sent_at < _last_ok


def note_failure(kind: str, hint_s: float | None = None, *, sent: bool = True, sent_at: float | None = None,
                 ahead: bool = False) -> float:
    """A temporary failure; returns the seconds before asking again makes sense.
    ``sent=False``: the request certainly never left this computer.
    ``sent_at`` (monotonic): when it left the queue. An outdated failure still
    gets its own pause, but does not change the state everybody shares.
    ``ahead``: a read-ahead failed; only read-ahead waits for it."""
    global _failures, _free, _until, _last_failure, _kind
    global _ahead_failures, _ahead_free, _ahead_until, _ahead_last_failure, _ahead_kind, _no_answer_at
    now = time.monotonic()
    with _lock:
        if kind == "timeout" and sent:
            _no_answer_at = now
        if outdated(sent_at):
            return max(_until - now, max(DELAYS[0], hint_s or 0.0) * (1.0 + random.random() * JITTER))
        if now - _last_failure > FORGET_AFTER_S:
            _failures = _free = 0
        if now - _ahead_last_failure > FORGET_AFTER_S:
            _ahead_failures = _ahead_free = 0
        if ahead:
            # Its pause grows with every failure, as before (22 Dec).
            if sent:
                base = DELAYS[min(_failures + _ahead_failures + 1, len(DELAYS)) - 1]
                _ahead_failures += 2 if kind == "timeout" else 1
            else:
                _ahead_free += 1
                base = FREE_DELAYS[min(_free + _ahead_free, len(FREE_DELAYS)) - 1]
            delay = max(base, hint_s or 0.0) * (1.0 + random.random() * JITTER)
            _ahead_until, _ahead_last_failure, _ahead_kind = max(_ahead_until, _until, now + delay), now, kind
            return _ahead_until - now
        if sent:
            # The pause itself does not jump: the listener has already waited.
            step = _failures + 1
            _failures += 2 if kind == "timeout" else 1
            base = DELAYS[min(step, len(DELAYS)) - 1]
            if kind == "timeout" and sent_at is not None:
                base = max(DELAYS[0], base - (now - sent_at))
        else:
            _free += 1
            base = FREE_DELAYS[min(_free, len(FREE_DELAYS)) - 1]
        base = max(base, hint_s or 0.0)
        delay = base * (1.0 + random.random() * JITTER)
        _until, _last_failure, _kind = max(_until, now + delay), now, kind
        return _until - now


def note_success(answered_at: float | None = None) -> None:
    """``answered_at`` (monotonic): when the answer arrived, if not just now."""
    global _failures, _free, _until, _kind, _last_ok, _ahead_failures, _ahead_free, _ahead_until, _ahead_kind
    with _lock:
        _last_ok = max(_last_ok, answered_at if answered_at is not None else time.monotonic())
        _failures, _free, _until, _kind = 0, 0, 0.0, None
        _ahead_failures, _ahead_free, _ahead_until, _ahead_kind = 0, 0, 0.0, None


def remaining(ahead: bool = False) -> float:
    """Seconds left of the common pause (0 = none); ``ahead``: for read-ahead."""
    return max(0.0, (max(_until, _ahead_until) if ahead else _until) - time.monotonic())


def failures(ahead: bool = False) -> int:
    """Failures in a row that a waited page (``ahead``: a read-ahead) minds."""
    now = time.monotonic()
    n = 0 if now - _last_failure > FORGET_AFTER_S else _failures + _free
    if ahead and now - _ahead_last_failure <= FORGET_AFTER_S:
        n += _ahead_failures + _ahead_free
    return n


def in_outage() -> bool:
    """Gemini is down: single requests, no quick repeat. Read-ahead's failures
    count here (they save a request) and add no waiting for anybody."""
    return failures(ahead=True) > 0 and _failures + _ahead_failures >= OUTAGE_FROM


def slow() -> bool:
    """A request ended without an answer a short while ago (it may just need
    longer than usual now; a good answer meanwhile does not change that)."""
    return time.monotonic() - _no_answer_at < SLOW_FOR_S


def since_failure(ahead: bool = False) -> float:
    return time.monotonic() - (max(_last_failure, _ahead_last_failure) if ahead else _last_failure)


def kind(ahead: bool = False) -> str | None:
    """What is wrong: busy, no answer, or no connection."""
    return (_kind if failures() else None) or (_ahead_kind if ahead and failures(ahead=True) else None)


def status() -> dict[str, Any]:
    """For the page someone waits for."""
    n = failures()
    return {"failing": n > 0, "failures_in_a_row": n, "kind": _kind if n else None,
            "next_try_in_s": round(remaining(), 1) if n else 0.0}


def reset() -> None:
    """Tests only."""
    global _last_failure, _last_ok, _ahead_last_failure, _no_answer_at
    note_success()
    _no_answer_at = -1e9
    _last_failure, _last_ok, _ahead_last_failure = 0.0, -1e9, 0.0
