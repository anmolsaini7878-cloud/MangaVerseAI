"""A file another program holds for a moment (antivirus, a backup, the indexer)
is not an empty file: what it holds must survive the next save. Windows only."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import contextlib
import ctypes
import json
import threading
import time
import unittest
from pathlib import Path

from backend import api_usage, books, book_names, capture, content_filter, lan, safe_io, secure_store, settings, story_intel, translation, universal_import
from backend import library
from backend.ocr_service import ocr_service


@contextlib.contextmanager
def held(path: Path, seconds: float = 0.4):
    """Opened by somebody else without sharing, let go after a moment."""
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = ctypes.c_void_p
    k.CreateFileW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    h = k.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    if h in (None, ctypes.c_void_p(-1).value):
        raise OSError(ctypes.get_last_error())
    t = threading.Timer(seconds, lambda: k.CloseHandle(h))
    t.start()
    try:
        yield
    finally:
        t.join()


@unittest.skipUnless(_sys.platform == "win32", "file sharing rules of Windows")
class Held(unittest.TestCase):
    def file(self, path: Path, value) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        old = path.read_bytes() if path.exists() else None
        path.write_text(json.dumps(value), encoding="utf-8")
        self.addCleanup(lambda: path.write_bytes(old) if old is not None else path.unlink(missing_ok=True))
        return path

    def read(self, path: Path):
        return json.loads(path.read_text(encoding="utf-8"))

    def test_library_at_start(self):
        entry = {"manga_id": "a" * 32, "title": "Mine", "source_type": "cbz", "original_filename": "a.cbz"}
        with held(self.file(library.INDEX_PATH, {"a" * 32: entry})):
            self.assertIn("a" * 32, library._load_index())  # noqa: SLF001

    def test_settings_at_start(self):
        p = self.file(settings.SETTINGS_PATH, {**settings.Settings().to_dict(), "narration_rate": 1.35})
        with held(p):
            s = settings.SettingsService()
        self.assertEqual(s.get().narration_rate, 1.35)

    def test_a_new_key_keeps_the_others(self):
        p = self.file(secure_store.SECRETS_PATH, {"other_key": {"scheme": "x", "data": "y"}})
        with held(p):
            self.assertTrue(secure_store.save_secret("stand_in_for_a_test", "value"))
        self.assertEqual(set(self.read(p)), {"other_key", "stand_in_for_a_test"})

    def test_an_unreadable_key_file_is_kept(self):
        p = self.file(secure_store.SECRETS_PATH, {})
        p.write_text('{"half', encoding="utf-8")
        before = set(p.parent.glob("secrets.corrupt-*"))
        secure_store.save_secret("stand_in_for_a_test", "value")
        kept = set(p.parent.glob("secrets.corrupt-*")) - before
        self.assertEqual([k.read_text(encoding="utf-8") for k in kept], ['{"half'])
        for k in kept:
            k.unlink()

    def test_extension_pairing_and_lan(self):
        p = self.file(capture.PAIRING_FILE, {"token_hash": "x"})
        with held(p):
            self.assertEqual(capture._read_state(), {"token_hash": "x"})  # noqa: SLF001
        p = self.file(lan.LAN_PATH, {"enabled": True, "pin_hash": "h", "devices": [{"id": 1}]})
        with held(p):
            self.assertEqual(lan._load()["pin_hash"], "h")  # noqa: SLF001

    def test_lines_kept_or_dropped_by_hand(self):
        d = library._manga_dir("b" * 32)  # noqa: SLF001
        p = self.file(content_filter._overrides_path(d), {"1": {"force_keep": ["a"], "force_drop": []}})  # noqa: SLF001
        with held(p):
            content_filter.save_override(d, 2, "a line", "drop")
        self.assertEqual(set(self.read(p)), {"1", "2"})

    def test_links_between_the_readers(self):
        p = self.file(universal_import.LINKS_FILE, {"books:1": {"reader": "manga", "id": "2"}})
        with held(p):
            universal_import._save_link(("books", "3"), ("manga", "4"))  # noqa: SLF001
        self.assertEqual(set(self.read(p)), {"books:1", "books:3", "manga:4"})

    def test_story_memory(self):
        p = self.file(story_intel._memory_path("c" * 32), {"characters": [{"name": "Mira", "edited_by_user": True}]})  # noqa: SLF001
        with held(p):
            self.assertEqual(story_intel.get_memory("c" * 32)["characters"][0]["name"], "Mira")

    def test_names_of_a_book(self):
        p = self.file(book_names._user_path("d" * 32), [{"id": "1", "term": "Zeref", "say_as": "Zeh"}])  # noqa: SLF001
        with held(p):
            self.assertEqual(len(book_names.user_entries("d" * 32)), 1)

    def test_corrected_page_text(self):
        m = "e" * 32
        p = self.file(ocr_service._cache_path(m, 1), {"page_number": 1, "text": "Corrected by hand", "source": "corrected"})  # noqa: SLF001
        with held(p):
            r = ocr_service._load_cache(m, 1)  # noqa: SLF001
        self.assertEqual(r and r.text, "Corrected by hand")

    def test_saved_translations(self):
        p = self.file(translation.CACHE_PATH, {"k": {"text": "t"}})
        with held(p):
            self.assertEqual(translation.TranslationService()._cache.get("k"), {"text": "t"})  # noqa: SLF001

    def test_usage_counts(self):
        p = self.file(api_usage.USAGE_FILE, {"days": {"2099-01-01": {"story": {"requests": 5}}}})
        with held(p):
            api_usage.note_pages_done("story")
        self.assertIn("2099-01-01", self.read(p)["days"])

    def test_held_for_long_is_an_error_never_a_loss(self):
        p = self.file(secure_store.SECRETS_PATH, {"other_key": {"scheme": "x", "data": "y"}})
        with held(p, 2.6), self.assertRaises(safe_io.FileBusy):
            secure_store.save_secret("stand_in_for_a_test", "value")
        self.assertEqual(set(self.read(p)), {"other_key"})


if __name__ == "__main__":
    unittest.main()
