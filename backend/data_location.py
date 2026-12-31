"""Where one person's library, settings and logs are kept.

Never inside the program folder: replacing the program (an update) cannot touch
them, and they cannot be published or shared together with the program.

- Windows: ``%LOCALAPPDATA%\\MangaVerseAI\\library`` (readable only for that
  Windows account and administrators), macOS: ``~/Library/Application
  Support/MangaVerseAI/library``, Linux: ``$XDG_DATA_HOME`` or
  ``~/.local/share``, then ``MangaVerseAI/library``.
- Two copies of the program never share a library by accident. A library notes
  which program folder uses it (``installation.json``); a second copy beside it
  gets its own, ``library-2``. When the noted program folder is gone (moved,
  renamed, installed again), the next copy continues with its library.
- A program folder that already holds a library of its own (``data/`` with a
  library or settings: installed before this rule) goes on using it.
- ``MANGAVERSE_DATA_DIR`` / ``MANGAVERSE_UPLOAD_DIR`` always win.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

NOTE = "installation.json"


def user_base() -> Path:
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "MangaVerseAI"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "MangaVerseAI"
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "MangaVerseAI"


def has_own_library(program: Path) -> bool:
    data = program / "data"
    return any((data / x).is_file() for x in ("settings.json", "library/index.json", "secrets.json"))


def _same(a: str, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(str(b)))


def _noted(folder: Path) -> str | None:
    """The program folder a library belongs to; None when it has no note.
    An unreadable note counts as somebody else's: a library is never guessed."""
    try:
        return str(json.loads((folder / NOTE).read_text(encoding="utf-8"))["program"])
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return "?"


def _gone(noted: str) -> bool:
    """The program is no longer there (an unplugged drive does not count)."""
    p = Path(noted)
    return noted != "?" and bool(p.anchor) and Path(p.anchor).exists() and not (p / "backend" / "main.py").is_file()


def _note(folder: Path, program: Path, new: bool) -> bool:
    """Write the note. False when another copy was faster (``new`` only)."""
    folder.mkdir(parents=True, exist_ok=True)
    text = json.dumps({"program": str(program)}, ensure_ascii=False)
    if not new:
        tmp = folder / f"{NOTE}.{os.getpid()}.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, folder / NOTE)
        return True
    try:
        with open(folder / NOTE, "x", encoding="utf-8") as f:
            f.write(text)
        return True
    except FileExistsError:
        return False


def library_root(program: Path, base: Path | None = None) -> Path:
    """The folder that holds ``data``, ``uploads`` and ``logs`` of this copy."""
    if has_own_library(program):
        return program
    base = base or user_base()
    folders = [base / ("library" if n == 1 else f"library-{n}") for n in range(1, 100)]
    for f in folders:
        noted = _noted(f)
        if noted is not None and _same(noted, program):
            return f
    for f in folders:
        noted = _noted(f)
        if noted is None:
            if _note(f, program, new=True) or _same(_noted(f) or "?", program):
                return f
        elif _gone(noted):
            _note(f, program, new=False)
            return f
    raise RuntimeError(f"No free library folder under {base}. Set MANGAVERSE_DATA_DIR and MANGAVERSE_UPLOAD_DIR.")
