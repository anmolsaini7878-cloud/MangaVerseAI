"""Test data isolation. Import this BEFORE any ``backend`` module.

Points the app at a throwaway data/upload directory so tests can never read,
overwrite or delete a real user's library, settings, progress or API key.

Every test module imports this itself, so isolation holds however the suite is
started (``discover -s tests``, ``discover -s tests -t .``, or running one file
directly). Relying on ``tests/__init__.py`` alone was not enough: plain
``discover -s tests`` never imports the package, and a run on 2026-12-07 wrote
test records into the real ``data/`` folder that way.

Idempotent: if ``MANGAVERSE_DATA_DIR`` is already set, nothing changes. Set
``MANGAVERSE_TEST_USE_REAL_DATA=1`` only if you deliberately want real data.
"""
import os
import tempfile

if os.environ.get("MANGAVERSE_TEST_USE_REAL_DATA") != "1" and not os.environ.get("MANGAVERSE_DATA_DIR"):
    _root = os.path.realpath(tempfile.mkdtemp(prefix="mangaverse-test-"))
    os.environ["MANGAVERSE_DATA_DIR"] = os.path.join(_root, "data")
    os.environ["MANGAVERSE_UPLOAD_DIR"] = os.path.join(_root, "uploads")
    os.makedirs(os.environ["MANGAVERSE_DATA_DIR"], exist_ok=True)
    os.makedirs(os.environ["MANGAVERSE_UPLOAD_DIR"], exist_ok=True)
# Where the owner's own books and captures lie, for the tests that read (never
# write) real pages. Anywhere else those tests are skipped, and say so.
OWNER_ROOT = os.environ.get("MANGAVERSE_OWNER_ROOT") or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# A long real novel (500 chapters); MANGAVERSE_OWNER_EPUB names it, else skipped.
OWNER_EPUB = __import__("pathlib").Path(os.environ.get("MANGAVERSE_OWNER_EPUB") or os.path.join(OWNER_ROOT, "no-such-book.epub"))


class _NotHere(dict):
    def __missing__(self, key):  # type: ignore[no-untyped-def]
        import unittest

        raise unittest.SkipTest("made from a private chapter; not part of the public source")


def private_json(name):  # type: ignore[no-untyped-def]
    """A fixture taken from a real chapter: kept locally only (see .gitignore)."""
    import json

    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", *name.split("/"))
    if not os.path.isfile(path):
        return _NotHere()
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def needs_tesseract(*langs):  # type: ignore[no-untyped-def]
    """Skips a test, with the reason, where Tesseract or its data is missing; elsewhere it runs for real."""
    import functools
    import unittest

    def wrap(test):  # type: ignore[no-untyped-def]
        @functools.wraps(test)
        def run(*a, **k):  # type: ignore[no-untyped-def]
            from backend.ocr import available_languages

            have = available_languages()
            missing = [x for x in langs or ("eng",) if x not in have]
            if missing:
                raise unittest.SkipTest("Tesseract is not installed" if not have else f"Tesseract has no data for: {', '.join(missing)}")
            return test(*a, **k)
        return run
    return wrap


# No background voice-model load when a test switches the voice to Mithi
# (tests that check the warm-up call it directly).
os.environ.setdefault("MANGAVERSE_NO_PREWARM", "1")


# Since 22 Dec 2026 a refused key, a used-up quota or an outage holds back later
# requests (gemini_limits.held). Each test starts with a Gemini nothing is known
# about, as after a new key: one test's stand-in failure must not block the next.
def _fresh_gemini() -> None:
    import sys

    quota = sys.modules.get("backend.gemini_quota")
    if quota is None:
        return
    quota.clear()
    sys.modules["backend.gemini_health"].reset() if "backend.gemini_health" in sys.modules else None
    limits = sys.modules.get("backend.gemini_limits")
    if limits is not None:
        limits._last_error = -1e9
        limits._limited_until_successes = 0
        limits.set_priority("now")


def _install_fresh_gemini() -> None:
    import unittest

    if getattr(unittest.TestCase, "_mv_fresh", False):
        return
    plain = unittest.TestCase.run

    def run(self, result=None):
        _fresh_gemini()
        return plain(self, result)

    unittest.TestCase.run = run
    unittest.TestCase._mv_fresh = True


_install_fresh_gemini()
