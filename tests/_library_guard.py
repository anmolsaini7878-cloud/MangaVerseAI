"""Non-destructive guard for tests that need an empty library catalog.

Several unit tests operate on an empty in-memory catalog, but the catalog is
persisted to ``data/library/index.json`` - which also holds the user's real
imported manga. Blanking it took the user's library with it.

These helpers snapshot the on-disk index and the in-memory catalogue, and put
both back afterwards, so running the test suite never destroys user data.
"""
from __future__ import annotations

from backend.library import INDEX_PATH, MangaEntry, _load_index, library_service


def clear_library() -> str | None:
    """Empty the catalogue in memory and on disk; return a restore token."""
    saved = INDEX_PATH.read_text(encoding="utf-8") if INDEX_PATH.is_file() else None
    library_service._index = {}
    library_service._persist()
    return saved


def restore_library(saved: str | None) -> None:
    """Restore the catalogue captured by :func:`clear_library`."""
    if saved is None:
        # There was no index file before the test: leave no empty file behind.
        try:
            INDEX_PATH.unlink(missing_ok=True)
        except OSError:
            pass
        library_service._index = {}
        return
    INDEX_PATH.write_text(saved, encoding="utf-8")
    library_service._index = {
        mid: MangaEntry.from_dict(e) for mid, e in _load_index().items()
    }
