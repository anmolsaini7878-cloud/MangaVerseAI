"""Adaptive request pacing for Gemini (API efficiency 9.5).

Book-by-book generation already runs one request at a time (a lock per
book/language). What adapts is the spacing between consecutive requests:

- a rate-limit answer (429) doubles the spacing — or uses Google's own
  ``retryDelay`` when that is longer — up to ``MAX``;
- each success eases it back by 20% toward ``MIN`` (additive-increase /
  multiplicative-decrease style, here multiplicative both ways).

Nothing is guessed: the spacing only reacts to answers that really happened.
The state is in memory (a restart starts at ``MIN``) and is reported on the
usage dashboard.
"""
from __future__ import annotations

import threading
import time
from typing import Any

MIN = 0.35
MAX = 20.0
_lock = threading.Lock()
_delay = MIN
_last_change: float | None = None
_rate_limited = 0


def delay() -> float:
    return _delay


def on_success() -> None:
    global _delay, _last_change
    with _lock:
        new = max(MIN, _delay * 0.8)
        if new != _delay:
            _delay, _last_change = new, time.time()


def on_rate_limited(retry_after: float | None = None) -> None:
    global _delay, _last_change, _rate_limited
    with _lock:
        _rate_limited += 1
        _delay = min(MAX, max(_delay * 2, float(retry_after or 0)))
        _last_change = time.time()


def status() -> dict[str, Any]:
    return {"spacing_seconds": round(_delay, 2), "min_seconds": MIN, "max_seconds": MAX,
            "rate_limit_answers_since_start": _rate_limited, "last_change": _last_change,
            "note": "Spacing between Gemini requests: doubled after a rate-limit answer, eased back 20% after "
                    "each success."}


def reset() -> None:
    """Tests only."""
    global _delay, _last_change, _rate_limited
    with _lock:
        _delay, _last_change, _rate_limited = MIN, None, 0
