"""Reader read-ahead OCR (20 Dec, round 5): the next pages get local OCR
while the reader listens, without ever making a saved narration out of
date or touching existing OCR. Stand-ins for OCR and narration."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import json
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import main
from backend.config import DATA_DIR

MID = "c" * 32
H = {"Origin": "http://127.0.0.1:5173"}


class OcrAhead(unittest.TestCase):
    def setUp(self):
        self.ocr_calls = []
        self.have_ocr = {3}
        story = DATA_DIR / "story" / MID
        story.mkdir(parents=True, exist_ok=True)
        (story / "ai_narration_hi.json").write_text(json.dumps([{"page_number": 2, "narration": "x"}]), encoding="utf-8")

        async def fake_narr(**kw):
            self.narr_started_after = list(self.ocr_calls)
            return {"ok": True, "segments": []}

        self.p = [
            mock.patch.object(main.library_service, "get", return_value=SimpleNamespace(meta={})),
            mock.patch.object(main, "_total_page_count", return_value=6),
            mock.patch.object(main.ocr_service, "tesseract_available", return_value=True),
            mock.patch.object(main.ocr_service, "_load_cache", side_effect=lambda m, p: object() if p in self.have_ocr else None),
            mock.patch.object(main, "ocr_manga_page", side_effect=lambda m, p, **k: self.ocr_calls.append(p)),
            mock.patch.object(main.story_service, "generate_chapter_narration", side_effect=fake_narr),
        ]
        for x in self.p:
            x.start()
        self.c = TestClient(main.app)

    def tearDown(self):
        self.drain()  # the background worker may still be reading the file removed below
        for x in self.p:
            x.stop()
        (DATA_DIR / "story" / MID / "ai_narration_hi.json").unlink()

    def drain(self):
        end = time.monotonic() + 3
        while main._ocr_ahead_running and time.monotonic() < end:  # noqa: SLF001
            time.sleep(0.02)

    def narrate(self, page, priority=None):
        body = {"lang": "hi", "start_page": page, "end_page": page, **({"priority": priority} if priority else {})}
        return self.c.post(f"/api/story/ai/narrate/{MID}", json=body, headers=H)

    def test_next_pages_get_ocr_but_never_narrated_or_already_read_ones(self):
        self.assertEqual(self.narrate(1).status_code, 200)
        self.drain()
        # page 2 has a saved narration, page 3 already has OCR: both untouched
        self.assertEqual(self.ocr_calls, [])
        self.narrate(3); self.drain()
        self.assertEqual(sorted(self.ocr_calls), [4, 5])

    def test_waited_page_is_not_delayed_by_ocr(self):
        self.narrate(4)
        self.assertEqual(self.narr_started_after, [])  # "now": narration starts at once

    def test_read_ahead_page_reads_its_own_ocr_first(self):
        self.narrate(4, "ahead")
        self.assertEqual(self.narr_started_after, [4])

    def test_ocr_failure_never_breaks_narration(self):
        with mock.patch.object(main, "ocr_manga_page", side_effect=RuntimeError("tesseract crashed")):
            self.assertEqual(self.narrate(4, "ahead").status_code, 200)
