"""Safe JSON file reads and writes on Windows.

Windows refuses to replace a file while another thread or program has it open
("Access is denied" / "being used by another process"), and a reader that opens
the file exactly while it is being replaced fails the same way. Magic
Copy-Paste reads its chapter session from several requests at once (text
preparation, pictures read ahead, progress saves), so that collision happened
in normal use and showed "This chapter session file could not be read."
(reproduced 13 Dec 2026: 141 failed reads in 6 s of concurrent use).

This module:
  * serialises reads and writes of the SAME file inside this program (one lock
    per file), so they never collide with each other;
  * retries briefly when another program (antivirus, indexer, backup) holds the
    file for a moment;
  * writes to a unique temporary file, flushes it to disk, then swaps it in, so
    a crash or a failed write never leaves half a file in place;
  * never turns a read error into "empty": a file that cannot be read raises
    ``FileBusy`` or ``FileCorrupt``, so callers cannot overwrite good data.
"""

from __future__ import annotations

import json
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

_RETRY_SECONDS = 2.0
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


class FileBusy(OSError):
    """The file stayed locked by another program for longer than the retry window."""


class FileCorrupt(ValueError):
    """The file exists but does not contain valid JSON."""


def file_lock(path: Path | str) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(str(path)))
    with _guard:
        return _locks.setdefault(key, threading.Lock())


def _transient(e: OSError) -> bool:
    # PermissionError covers WinError 5 / 32 and errno 13 (sharing violations).
    return isinstance(e, PermissionError) or getattr(e, "winerror", None) in (5, 32, 33)


def _retry(fn, what: Path):
    deadline = time.monotonic() + _RETRY_SECONDS
    delay = 0.01
    while True:
        try:
            return fn()
        except FileNotFoundError:
            raise
        except OSError as e:
            if not _transient(e) or time.monotonic() >= deadline:
                if _transient(e):
                    raise FileBusy(f"{what.name} is in use by another program") from e
                raise
            time.sleep(delay)
            delay = min(delay * 2, 0.2)


def read_json(path: Path | str, default: Any = None, *, missing_ok: bool = True) -> Any:
    """Parsed JSON. Missing file -> ``default`` (or FileNotFoundError when
    ``missing_ok`` is False). Busy -> FileBusy. Invalid JSON -> FileCorrupt."""
    p = Path(path)
    with file_lock(p):
        try:
            raw = _retry(lambda: p.read_bytes(), p)
        except FileNotFoundError:
            if missing_ok:
                return default
            raise
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        raise FileCorrupt(f"{p.name} is not valid JSON ({len(raw)} bytes)") from e


def read_saved(path: Path | str, default: Any, *, tries: int = 1) -> Any:
    """What a file holds that is read, changed and saved again. A busy file is
    waited for and then an error (``FileBusy``), never ``default``: "empty" would
    be saved over it. One that cannot be read is kept under another name.
    ``tries``: at the start of the app nobody can press Retry, so wait longer."""
    for left in range(tries - 1, -1, -1):
        try:
            value = read_json(path, default)
            return value if isinstance(value, type(default)) else default
        except FileBusy:
            if not left:
                raise
        except FileCorrupt:
            set_aside(path)
            return default
    return default


def write_json(path: Path | str, value: Any, *, keep_previous: Path | str | None = None) -> None:
    """Write atomically. ``keep_previous``: move the current file there first
    (a last-good copy for recovery), inside the same lock so readers in this
    program never see the moment between the two steps."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(value, ensure_ascii=False).encode("utf-8")
    tmp = p.with_name(f"{p.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        with file_lock(p):
            if keep_previous is not None and p.exists():
                prev = Path(keep_previous)
                _retry(lambda: os.replace(p, prev), p)
            _retry(lambda: os.replace(tmp, p), p)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def set_aside(path: Path | str, label: str = "corrupt") -> Path | None:
    """Keep an unreadable file for inspection instead of deleting it."""
    p = Path(path)
    dest = p.with_name(f"{p.stem}.{label}-{time.strftime('%Y%m%d-%H%M%S')}{p.suffix}")
    try:
        with file_lock(p):
            _retry(lambda: os.replace(p, dest), p)
        return dest
    except OSError:
        return None
