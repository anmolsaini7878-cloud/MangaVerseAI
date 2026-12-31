"""Re-run OCR for a whole book must read pages the way single-page OCR does.

Review finding, confirmed (audit 2026-12-14): the re-run passed neither the
webtoon strip order nor the Chinese-script evidence, so it overwrote good page
OCR with text read in panel order / with the wrong Chinese model.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from unittest import mock

from fastapi.testclient import TestClient

from backend import main, ocr_rerun
from backend.library import library_service


class RerunUsesBookOptions(unittest.TestCase):
    def test_webtoon_and_chinese_script(self):
        entry = library_service.create_entry(
            title="strip", source_type="images", original_filename="x", page_count=3, chapter_count=1,
            meta={"classification": {"reading_mode": "vertical", "chinese_script": {"variant": "traditional"}}})
        seen = {}

        def fake_start(manga_id, total, **kw):
            seen.update(kw)
            return {"started": True}
        old_lang = main.settings_service.get().ocr_language
        main.settings_service.get().ocr_language = "chi_sim"  # in memory only (isolated data dir)
        try:
            with mock.patch.object(ocr_rerun, "start", fake_start), \
                 mock.patch.object(main.ocr_service, "tesseract_available", lambda: True), \
                 mock.patch.object(main, "_total_page_count", lambda e: 3):
                r = TestClient(main.app).post(f"/api/library/{entry.manga_id}/ocr/rerun")
        finally:
            main.settings_service.get().ocr_language = old_lang
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(seen["lang"], "chi_tra", "the book's Traditional-Chinese evidence was ignored")
        self.assertEqual(getattr(seen["ocr_page"], "keywords", {}).get("webtoon"), True,
                         "the webtoon strip order was not passed to page OCR")


if __name__ == "__main__":
    unittest.main()
