"""API efficiency 9.2/9.8: saved page narration is reused only while its
inputs (page image, OCR text incl. corrections) are unchanged. A changed page
is redone; if redoing fails, the old narration is kept (marked stale), never
lost. Only the Gemini call is mocked; files are real (isolated data dir)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import backend.story_service as ss
from backend.config import DATA_DIR
from backend.settings import settings_service

MID = "ab" * 16


class InputsChanged(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._story = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)
        st = settings_service.get()
        self._orig = (st.gemini_api_key, st.consent_mode)
        st.gemini_api_key, st.consent_mode = "fake-key", "session"
        self.base = DATA_DIR / "manga" / MID
        (self.base / "pages").mkdir(parents=True, exist_ok=True)
        (self.base / "ocr").mkdir(parents=True, exist_ok=True)
        for n in (1, 2):
            (self.base / "pages" / f"page-{n:04d}.jpg").write_bytes(b"\xff\xd8\xff page %d \xff\xd9" % n)
            self._ocr(n, f"HELLO {n}")
        self.calls: list[int] = []
        self.fail = False

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, **_k):
            if self.fail:
                return {"error": "quota_or_rate_limit", "detail": "rate limited"}
            self.calls.append(page_number)
            return {"narration": f"Page {page_number} take {len(self.calls)}.", "dialogue": [], "characters": [],
                    "summary": f"S{page_number}", "scene_transition": False, "_model": "m"}

        self._p = [mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake),
                   mock.patch("backend.library.library_service.get", return_value=SimpleNamespace(manga_id=MID, page_count=2)),
                   mock.patch("backend.ocr_service.ocr_service._load_cache", return_value=None)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        ss.STORY_DIR = self._story
        st = settings_service.get()
        st.gemini_api_key, st.consent_mode = self._orig
        shutil.rmtree(self.base, ignore_errors=True)
        self._tmp.cleanup()

    def _ocr(self, n, text):
        (self.base / "ocr" / f"page-{n:04d}.json").write_text(
            json.dumps({"page_number": n, "text": text, "words": [{"text": text}]}), encoding="utf-8")

    def run_gen(self):
        return asyncio.run(ss.story_service.generate_chapter_narration(MID))

    def test_unchanged_pages_reused(self):
        self.run_gen()
        self.assertEqual(self.calls, [1, 2])
        res = self.run_gen()
        self.assertEqual(self.calls, [1, 2], "nothing changed: no new requests")
        self.assertEqual(res["stale_pages_redone"], [])

    def test_corrected_ocr_redoes_only_that_page(self):
        self.run_gen()
        self._ocr(2, "HELLO 2 (corrected)")
        res = self.run_gen()
        self.assertEqual(self.calls, [1, 2, 2])
        self.assertEqual(res["stale_pages_redone"], [2])
        self.assertIn("take 3", [s for s in res["segments"] if s["page_number"] == 2][0]["narration"])

    def _read_late(self, during=lambda: None):
        """The page is narrated while its first reading (OCR) is running."""
        (self.base / "ocr" / "page-0001.json").unlink()
        with ss.first_reading(MID, 1):
            self.run_gen()
            self._ocr(1, "HELLO 1")
            during()

    def test_answer_that_arrives_while_the_page_is_being_read_is_not_asked_again(self):
        self._read_late(self.run_gen)  # asked for in the moment between the reading and its end
        self.assertEqual(self.calls, [1, 2])
        self.run_gen()
        ss._FIRST_READING.clear()  # noqa: SLF001 - after a restart
        r = self.run_gen()
        self.assertEqual((self.calls, r["stale_pages_redone"]), ([1, 2], []))

    def test_the_read_ahead_reading_and_the_answer_at_the_same_moment(self):
        """The app's own way: read-ahead OCR starts, the page's answer arrives before it ends."""
        from backend import main

        (self.base / "ocr" / "page-0001.json").unlink()

        def slow_ocr(_manga_id, page, **_k):
            self.run_gen()
            self._ocr(page, "HELLO 1")

        with mock.patch.object(main, "ocr_manga_page", side_effect=slow_ocr), \
                mock.patch.object(main.ocr_service, "tesseract_available", return_value=True):
            self.assertTrue(main._ocr_if_missing(MID, 1))  # noqa: SLF001
        self.run_gen()
        self.assertEqual(self.calls, [1, 2])  # one request for each page

    def test_a_correction_after_that_reading_still_redoes_the_page(self):
        self._read_late()
        self._ocr(1, "CORRECTED")
        self.assertEqual(self.run_gen()["stale_pages_redone"], [1])
        self.assertEqual(self.calls, [1, 2, 1])

    def test_replaced_page_image_redone(self):
        self.run_gen()
        (self.base / "pages" / "page-0001.jpg").write_bytes(b"\xff\xd8\xff new art \xff\xd9")
        self.assertEqual(self.run_gen()["stale_pages_redone"], [1])

    def test_failed_redo_keeps_old_narration_marked_stale(self):
        self.run_gen()
        self._ocr(1, "CHANGED")
        self.fail = True
        res = self.run_gen()
        self.assertFalse(res["ok"])
        saved = {x["page_number"]: x for x in ss.story_service.get_ai_narration(MID, "en")}
        self.assertEqual(sorted(saved), [1, 2], "no page lost")
        self.assertTrue(saved[1].get("stale"))
        self.assertIn("take 1", saved[1]["narration"])

    def test_old_saves_without_fingerprint_are_kept(self):
        self.run_gen()
        path = ss._ai_narration_path(MID, "en")  # noqa: SLF001
        data = json.loads(path.read_text(encoding="utf-8"))
        for it in data:
            it.pop("inputs_fp", None)
        path.write_text(json.dumps(data), encoding="utf-8")
        self._ocr(1, "CHANGED")
        self.run_gen()
        self.assertEqual(self.calls, [1, 2], "no evidence of staleness: kept, no new request")

    def test_two_tabs_at_once_send_each_page_once(self):
        async def both():
            return await asyncio.gather(ss.story_service.generate_chapter_narration(MID),
                                        ss.story_service.generate_chapter_narration(MID))
        a, b = asyncio.run(both())
        self.assertTrue(a["ok"] and b["ok"])
        self.assertEqual(sorted(self.calls), [1, 2], "the waiting request reused the pages, no duplicate calls")


if __name__ == "__main__":
    unittest.main()


class PacingAndPending(unittest.TestCase):
    def test_pacing_reacts_only_to_real_answers(self):
        from backend import pacing

        pacing.reset()
        self.assertEqual(pacing.delay(), pacing.MIN)
        pacing.on_rate_limited()
        self.assertAlmostEqual(pacing.delay(), pacing.MIN * 2)
        pacing.on_rate_limited(retry_after=7)
        self.assertEqual(pacing.delay(), 7.0, "Google's retryDelay wins when longer")
        for _ in range(40):
            pacing.on_success()
        self.assertEqual(pacing.delay(), pacing.MIN)
        pacing.on_rate_limited(retry_after=999)
        self.assertEqual(pacing.delay(), pacing.MAX)
        pacing.reset()


class PendingAfterQuota(InputsChanged):
    def test_quota_stop_leaves_pending_pages_then_resume_clears_them(self):
        from backend import api_usage

        self.fail = True
        res = self.run_gen()
        self.assertFalse(res["ok"])
        mine = [p for p in api_usage.pending() if p["manga_id"] == MID]
        self.assertEqual(len(mine), 1)
        self.assertEqual(mine[0]["pages"], [1, 2])
        self.assertEqual(mine[0]["reason"], "quota_or_rate_limit")
        u = api_usage.summary()
        self.assertGreaterEqual(u["pending_pages"], 2)
        self.fail = False
        self.assertTrue(self.run_gen()["ok"])
        self.assertEqual([p for p in api_usage.pending() if p["manga_id"] == MID], [], "resumed: nothing pending")
        row = next(r for r in api_usage.summary()["today"] if r["feature"] == "story_narration")
        self.assertGreaterEqual(row["pages_done"], 2)
        self.assertIsNotNone(row["requests_per_page"])
