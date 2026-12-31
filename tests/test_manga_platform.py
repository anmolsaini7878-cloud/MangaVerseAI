"""Tests for the manga platform backend services and routes."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import io
import json
import shutil
import sys
import zipfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from backend import config as _CFG  # isolated data dir (see tests/__init__.py)

import unittest

from backend.library import library_service, _is_valid_manga_id
from tests._library_guard import clear_library, restore_library
from backend.archive import process_images, list_pages, page_image_path
from backend.settings import settings_service
from backend.progress import progress_service
from backend.ai import ai_service
from backend.translation import translation_service


def _make_png_bytes(text="x") -> bytes:
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (200, 200), "white")
    ImageDraw.Draw(img).text((10, 10), text, fill="black")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class TestLibraryService(unittest.TestCase):
    def setUp(self):
        self._saved = clear_library()

    def tearDown(self):
        restore_library(self._saved)

    def test_crud(self):
        entry = library_service.create_entry("Test Manga", "pdf", "test.pdf", page_count=10)
        self.assertTrue(entry.manga_id)
        self.assertEqual(entry.title, "Test Manga")
        self.assertEqual(entry.page_count, 10)
        got = library_service.get(entry.manga_id)
        self.assertIsNotNone(got)
        self.assertEqual(got.title, "Test Manga")
        all_manga = library_service.list_manga()
        self.assertGreaterEqual(len(all_manga), 1)
        touched = library_service.touch(entry.manga_id, current_page=3, total_pages=10)
        self.assertEqual(touched.current_page, 3)
        self.assertEqual(touched.progress_percent, 30.0)
        library_service.delete_manga(entry.manga_id)
        self.assertIsNone(library_service.get(entry.manga_id))

    def test_is_valid_manga_id(self):
        self.assertTrue(_is_valid_manga_id("a" * 32))
        self.assertFalse(_is_valid_manga_id(""))
        self.assertFalse(_is_valid_manga_id("g" * 32))
        self.assertFalse(_is_valid_manga_id("ab"))


class TestArchiveImport(unittest.TestCase):
    def setUp(self):
        self._saved = clear_library()

    def tearDown(self):
        restore_library(self._saved)
        import shutil
        mdir = _CFG.DATA_DIR / "manga" / ("a" * 32)
        if mdir.is_dir():
            shutil.rmtree(mdir, ignore_errors=True)

    def test_process_images(self):
        manga_id = "a" * 32
        p1 = _CFG.DATA_DIR / "_t1.png"
        p2 = _CFG.DATA_DIR / "_t2.png"
        p1.write_bytes(_make_png_bytes("page1"))
        p2.write_bytes(_make_png_bytes("page2"))
        try:
            result = process_images([p1, p2], manga_id)
            self.assertEqual(result.page_count, 2)
            self.assertEqual(result.source_type, "images")
            pages = list_pages(manga_id)
            self.assertEqual(len(pages), 2)
            img = page_image_path(manga_id, 1)
            self.assertIsNotNone(img)
            self.assertTrue(img.is_file())
        finally:
            for p in (p1, p2):
                p.unlink(missing_ok=True)


class TestProgressService(unittest.TestCase):
    def tearDown(self):
        # Only remove this test's own progress record - never the user's.
        progress_service.delete("b" * 32)

    def test_upsert_and_resume(self):
        manga_id = "b" * 32
        p = progress_service.upsert(manga_id, chapter_id="c1", page_number=5, percent=50.0)
        self.assertEqual(p.page_number, 5)
        self.assertEqual(p.percent, 50.0)
        resumed = progress_service.resume(manga_id)
        self.assertIsNotNone(resumed)
        self.assertEqual(resumed["page_number"], 5)
        self.assertEqual(resumed["percent"], 50.0)
        progress_service.delete(manga_id)
        self.assertIsNone(progress_service.resume(manga_id))


class TestSettingsService(unittest.TestCase):
    def setUp(self):
        # IMPORTANT: never run against the real data dir — reset() deletes API
        # secrets, which would wipe a user's saved DPAPI-encrypted key.
        import tempfile

        import backend.secure_store as secure_store
        import backend.settings as settings_mod

        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self._orig_settings_path = settings_mod.SETTINGS_PATH
        self._orig_secrets_path = secure_store.SECRETS_PATH
        self._orig_settings = settings_service.get()
        settings_mod.SETTINGS_PATH = tmp / "settings.json"
        secure_store.SECRETS_PATH = tmp / "secrets.json"
        settings_service.reset()

    def tearDown(self):
        import backend.secure_store as secure_store
        import backend.settings as settings_mod

        settings_service._settings = self._orig_settings
        settings_mod.SETTINGS_PATH = self._orig_settings_path
        secure_store.SECRETS_PATH = self._orig_secrets_path
        self._tmp.cleanup()

    def test_crud(self):
        s = settings_service.get()
        self.assertEqual(s.theme, "dark")
        self.assertEqual(s.response_language, "en")
        settings_service.update(theme="light", reader_mode="vertical", response_language="hi")
        s2 = settings_service.get()
        self.assertEqual(s2.theme, "light")
        self.assertEqual(s2.reader_mode, "vertical")
        self.assertEqual(s2.response_language, "hi")
        info = settings_service.storage_info()
        self.assertTrue(info["local_only"])
        self.assertFalse(info["external_uploads"])


class TestTranslationUnavailable(unittest.TestCase):
    def test_unavailable(self):
        # Availability follows the single saved Gemini config. Clear the key in
        # memory only (never on disk) so this exercises the honest path without
        # touching the user's real key or consent setting.
        s = settings_service.get()
        orig_key, orig_enabled = s.gemini_api_key, s.gemini_enabled
        try:
            s.gemini_api_key = ""
            s.gemini_enabled = False
            self.assertFalse(translation_service.available())
            result = translation_service.translate("hello", "en", "hi")
            self.assertFalse(result["available"])
            self.assertTrue(
                "No Gemini API key" in result["error"]
                or "No translation provider" in result["error"]
            )
            providers = translation_service.list_providers()
            self.assertTrue(any(p["id"] == "gemini" for p in providers))
            self.assertTrue(all(p["id"] != "gemini" or not p["available"] for p in providers))
        finally:
            s.gemini_api_key = orig_key
            s.gemini_enabled = orig_enabled


class TestAIUnavailable(unittest.TestCase):
    def test_unavailable(self):
        # Availability now follows the single saved Gemini config, so clear the
        # key in memory (never on disk) to exercise the honest unavailable path.
        from backend.settings import settings_service

        s = settings_service.get()
        orig_key = s.gemini_api_key
        try:
            s.gemini_api_key = ""
            self.assertFalse(ai_service.available())
            result = ai_service.ask("What happened?", "manga-1")
            self.assertFalse(result["available"])
            self.assertFalse(result["invented_content"])
            self.assertTrue("No LLM" in result["error"] or "No LLM/AI" in result["error"])
        finally:
            s.gemini_api_key = orig_key


if __name__ == "__main__":
    unittest.main()
