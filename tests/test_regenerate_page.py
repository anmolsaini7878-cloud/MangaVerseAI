"""Regenerate ONE page's AI narration (Gemini mocked, temp story dir)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import json
import unittest
from unittest import mock

from backend import mithi_service
from backend import story_service as ss
from tests import test_ai_narration as _tan

_Base = _tan.TestAiNarrationOrchestration


class RegenerateOnePage(unittest.TestCase):
    setUp = _Base.setUp
    tearDown = _Base.tearDown
    _set = _Base._set

    def _gen(self, **kw):
        return asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id, **kw))

    def _saved(self, lang="en"):
        return {x["page_number"]: x for x in json.loads(ss._ai_narration_path(self.manga_id, lang, None).read_text(encoding="utf-8"))}

    def _prepare(self):
        self._set("fake-key", "session")
        self.assertTrue(self._gen()["ok"])  # pages 1-3 narrated once
        progress = ss.STORY_DIR / self.manga_id / "progress.json"
        progress.parent.mkdir(parents=True, exist_ok=True)
        progress.write_text('{"current_segment": 1}', encoding="utf-8")
        self.calls.clear()
        return progress

    def test_only_the_selected_page_is_regenerated_with_one_request(self):
        progress = self._prepare()
        before = self._saved()
        new = {"narration": "NEW page 2 narration.", "dialogue": [], "characters": [], "summary": "New 2.",
               "scene_transition": False, "_model": "test-model"}
        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=lambda *a, **k: (self.calls.append(k.get("page_number", a[1] if len(a) > 1 else None)), new)[1]):
            res = self._gen(start_page=2, end_page=2, force=True)
        self.assertTrue(res["ok"])
        self.assertEqual(self.calls, [2], "exactly one Gemini request, for page 2 only")
        after = self._saved()
        self.assertEqual(after[2]["narration"], "NEW page 2 narration.")
        self.assertEqual(after[1], before[1])
        self.assertEqual(after[3], before[3])
        self.assertEqual(progress.read_text(encoding="utf-8"), '{"current_segment": 1}', "progress untouched")
        # Other language files are never touched.
        self.assertFalse(ss._ai_narration_path(self.manga_id, "hi", None).exists())

    def test_failure_keeps_the_previous_narration(self):
        progress = self._prepare()
        before = self._saved()
        with mock.patch.object(ss, "_gemini_narrate_page",
                               side_effect=lambda *a, **k: (self.calls.append(k.get("page_number", a[1] if len(a) > 1 else None)),
                                                            {"error": "quota_exhausted", "detail": "429"})[1]):
            res = self._gen(start_page=2, end_page=2, force=True)
        self.assertFalse(res["ok"])
        self.assertEqual(res["failed_page"], 2)
        self.assertEqual(self.calls, [2])
        self.assertEqual(self._saved(), before, "every page, including page 2, is unchanged")
        self.assertEqual(progress.read_text(encoding="utf-8"), '{"current_segment": 1}')

    def test_new_text_gets_new_audio_and_old_audio_is_not_reused(self):
        # Audio is cached by exact text: the regenerated narration can never be
        # served the old page audio, and other pages keep their keys.
        old = mithi_service.cache_key("Page 2 narration.", "en", "v", self.manga_id, 2)
        new = mithi_service.cache_key("NEW page 2 narration.", "en", "v", self.manga_id, 2)
        other = mithi_service.cache_key("Page 3 narration.", "en", "v", self.manga_id, 3)
        self.assertNotEqual(old, new)
        self.assertEqual(other, mithi_service.cache_key("Page 3 narration.", "en", "v", self.manga_id, 3))


if __name__ == "__main__":
    unittest.main()
