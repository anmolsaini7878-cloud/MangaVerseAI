"""Tests for the story mode service (passthrough, no AI)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))
from backend import config as _CFG  # isolated data dir (see tests/__init__.py)

import unittest

from backend.story_service import story_service
from backend.models import StoryProgress
from backend.library import library_service
from tests._library_guard import clear_library, restore_library


class TestStoryService(unittest.TestCase):
    def setUp(self):
        self._saved = clear_library()

    def tearDown(self):
        restore_library(self._saved)
        import shutil
        for mid in ("a" * 32, "b" * 32, "c" * 32, "d" * 32):
            for d in (_CFG.DATA_DIR / "story" / mid, _CFG.DATA_DIR / "manga" / mid):
                if d.is_dir():
                    shutil.rmtree(d, ignore_errors=True)

    def test_generate_segments_from_ocr_passthrough(self):
        manga_id = "a" * 32
        library_service.create_entry("Test Manga", "images", "test.png", manga_id=manga_id, page_count=3)
        # No OCR cache -> no segments
        segs = story_service.generate_segments_from_ocr(manga_id, lang="en")
        self.assertEqual(segs, [])

        # Simulate cached OCR on page 1 and 3
        from backend.ocr_service import ocr_service
        from backend.ocr_service import OcrPageResult as ServiceOcrPageResult, OcrWord as ServiceOcrWord

        ocr_service._save_cache(
            ServiceOcrPageResult(page_number=1, text="Hello world", source="ocr", lang="eng"),
            manga_id,
        )
        ocr_service._save_cache(
            ServiceOcrPageResult(page_number=3, text="The end", source="ocr", lang="eng"),
            manga_id,
        )
        segs = story_service.generate_segments_from_ocr(manga_id, chapter_id="ch1", lang="en")
        self.assertEqual(len(segs), 2)
        self.assertEqual(segs[0].text, "Hello world")
        self.assertEqual(segs[0].page_number, 1)
        self.assertEqual(segs[0].source, "ocr")
        self.assertEqual(segs[0].chapter_id, "ch1")
        self.assertEqual(segs[0].order, 0)
        self.assertEqual(segs[1].text, "The end")
        self.assertEqual(segs[1].page_number, 3)
        self.assertEqual(segs[1].order, 1)

    def test_list_segments_ordered(self):
        manga_id = "b" * 32
        library_service.create_entry("Manga", "images", "t.png", manga_id=manga_id, page_count=2)
        story_service.generate_segments_from_ocr(manga_id, lang="en")
        segs = story_service.list_segments(manga_id)
        self.assertEqual(len(segs), 0)  # no OCR cache

    def test_story_progress_save_and_get(self):
        manga_id = "c" * 32
        library_service.create_entry("Manga", "images", "t.png", manga_id=manga_id, page_count=5)
        prog = StoryProgress(manga_id=manga_id, chapter_id="ch1", current_segment=3, total_segments=10)
        saved = story_service.save_progress(manga_id, prog)
        self.assertEqual(saved.current_segment, 3)
        got = story_service.get_progress(manga_id)
        self.assertIsNotNone(got)
        self.assertEqual(got.current_segment, 3)
        self.assertEqual(got.total_segments, 10)

    def test_the_page_itself_is_saved_and_older_places_still_load(self):
        manga_id = "e" * 32
        library_service.create_entry("Manga", "images", "t.png", manga_id=manga_id, page_count=40)
        story_service.save_progress(manga_id, StoryProgress(manga_id=manga_id, current_segment=17, current_page=23))
        self.assertEqual(story_service.get_progress(manga_id).current_page, 23)
        old = StoryProgress(**{"manga_id": manga_id, "current_segment": 2, "total_segments": 18})
        self.assertIsNone(old.current_page)

    def test_delete_manga_data(self):
        manga_id = "d" * 32
        library_service.create_entry("Manga", "images", "t.png", manga_id=manga_id, page_count=2)
        story_service.save_progress(manga_id, StoryProgress(manga_id=manga_id))
        story_service.generate_segments_from_ocr(manga_id, lang="en")
        # create a segment file manually
        result = story_service.delete_manga_data(manga_id)
        self.assertTrue(result)
        # segments dir gone
        import os
        self.assertFalse((_CFG.DATA_DIR / "story" / manga_id).is_dir())


if __name__ == "__main__":
    unittest.main()
