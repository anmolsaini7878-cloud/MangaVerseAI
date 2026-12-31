"""Tests for continuous AI page narration orchestration.

These tests mock ONLY the Gemini network call (``_gemini_narrate_page``); the
orchestration, ordering, continuity, caching, persistence and honest-failure
paths are the real implementation.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import backend.story_service as ss
from backend.settings import settings_service


class TestAiNarrationOrchestration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_story_dir = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)

        self._orig_key = settings_service.get().gemini_api_key
        self._orig_consent = settings_service.get().consent_mode

        self.manga_id = "testmanga0000000000000000000001"
        self.calls: list[dict] = []

        def fake_narrate(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None):
            self.calls.append({"page": page_number, "story_so_far": story_so_far})
            return {
                "narration": f"Page {page_number} narration.",
                "dialogue": [
                    {"speaker": "Hero", "text": f"line {page_number}", "type": "spoken"}
                ],
                "characters": ["Hero"],
                "summary": f"Summary {page_number}.",
                "scene_transition": False,
                "_model": "test-model",
            }

        self._narrate_patcher = mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake_narrate)
        self._narrate_patcher.start()

        entry = SimpleNamespace(manga_id=self.manga_id, page_count=3)
        self._lib_patcher = mock.patch("backend.library.library_service.get", return_value=entry)
        self._lib_patcher.start()

        self._ocr_patcher = mock.patch(
            "backend.ocr_service.ocr_service._load_cache", return_value=None
        )
        self._ocr_patcher.start()

    def tearDown(self) -> None:
        self._ocr_patcher.stop()
        self._lib_patcher.stop()
        self._narrate_patcher.stop()
        ss.STORY_DIR = self._orig_story_dir
        settings_service.get().gemini_api_key = self._orig_key
        settings_service.get().consent_mode = self._orig_consent
        self._tmp.cleanup()

    def _set(self, key: str, consent: str) -> None:
        settings_service.get().gemini_api_key = key
        settings_service.get().consent_mode = consent

    def test_no_key_is_honest(self) -> None:
        self._set("", "none")
        res = asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "no_api_key")
        self.assertEqual(res["segments"], [])
        self.assertEqual(self.calls, [])

    def test_no_consent_is_honest(self) -> None:
        self._set("fake-key", "none")
        res = asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "no_consent")
        self.assertEqual(res["segments"], [])
        self.assertEqual(self.calls, [])

    def test_generates_in_order_with_continuity(self) -> None:
        self._set("fake-key", "session")
        res = asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))

        self.assertTrue(res["ok"], res)
        self.assertEqual(res["count"], 3)
        self.assertEqual([s["page_number"] for s in res["segments"]], [1, 2, 3])
        self.assertEqual([s["order"] for s in res["segments"]], [0, 1, 2])

        # Continuity: page 2 sees page 1's summary; page 3 sees 1 and 2.
        self.assertEqual(self.calls[0]["story_so_far"], "")
        self.assertIn("Summary 1", self.calls[1]["story_so_far"])
        self.assertIn("Summary 1", self.calls[2]["story_so_far"])
        self.assertIn("Summary 2", self.calls[2]["story_so_far"])

        # Narration + dialogue are real content, not placeholders.
        first = res["segments"][0]
        self.assertEqual(first["narration"], "Page 1 narration.")
        self.assertIn("Hero: line 1", first["dialogue"])
        self.assertEqual(first["source"], "ai")

    def test_cached_pages_are_reused(self) -> None:
        self._set("fake-key", "session")
        asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
        first_call_count = len(self.calls)
        self.assertEqual(first_call_count, 3)

        # Second run without force should reuse the cache (no new calls).
        res = asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
        self.assertTrue(res["ok"])
        self.assertEqual(len(self.calls), first_call_count)
        self.assertEqual(res["count"], 3)

    def test_persisted_and_retrievable(self) -> None:
        self._set("fake-key", "session")
        asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
        cached = ss.story_service.get_ai_narration(self.manga_id, "en")
        self.assertEqual(len(cached), 3)
        self.assertEqual([c["page_number"] for c in cached], [1, 2, 3])

        # The on-disk file exists and is valid JSON.
        path = ss._ai_narration_path(self.manga_id, "en")
        self.assertTrue(path.is_file())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(len(data), 3)

    def test_partial_failure_keeps_prior_pages(self) -> None:
        self._set("fake-key", "session")

        def failing_narrate(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None):
            if page_number == 2:
                return {"error": "quota_or_rate_limit", "detail": "rate limited"}
            return {
                "narration": f"Page {page_number} narration.",
                "dialogue": [],
                "characters": [],
                "summary": f"Summary {page_number}.",
                "scene_transition": False,
                "_model": "test-model",
            }

        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=failing_narrate):
            res = asyncio.run(
                ss.story_service.generate_chapter_narration(self.manga_id)
            )

        self.assertFalse(res["ok"])
        self.assertEqual(res["failed_page"], 2)
        self.assertEqual([s["page_number"] for s in res["segments"]], [1])
        # Page 1 was saved despite the later failure.
        cached = ss.story_service.get_ai_narration(self.manga_id, "en")
        self.assertEqual([c["page_number"] for c in cached], [1])


if __name__ == "__main__":
    unittest.main()
