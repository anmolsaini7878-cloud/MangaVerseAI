"""Unknown-speaker labels and recovery after Gemini quota errors (Gemini mocked)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import json
import time
import unittest
from unittest import mock

from backend import story_service as ss
from tests import test_ai_narration as _tan

_Base = _tan.TestAiNarrationOrchestration


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        try:
            return super().run(result)
        finally:
            ss.pacing.reset()  # the spacing learned here must not slow later tests


class UnknownSpeakers(_Healthy, unittest.TestCase):
    def test_placeholder_names_become_unknown_but_lines_are_kept(self):
        lines = ss._dialogue_to_lines([
            {"speaker": "Unidentified", "text": "寒そうだな斉藤……"},
            {"speaker": "unknown speaker", "text": "うんさっきまで外を見てたから"},
            {"speaker": "Saito", "text": "何言ってんだよ！"},
            {"speaker": "Speaker", "text": "君達です！"},  # a real role on the page: kept
        ])
        self.assertEqual(lines, ["寒そうだな斉藤……", "うんさっきまで外を見てたから", "Saito: 何言ってんだよ！", "Speaker: 君達です！"])
        script = ss._clean_script([{"speaker": "Unidentified", "text": "Saito looks cold...", "kind": "dialogue"},
                                   {"speaker": "Saito", "text": "Yes.", "kind": "dialogue"}])
        self.assertIsNone(script[0]["speaker"])
        self.assertEqual(script[0]["text"], "Saito looks cold...")  # dialogue never dropped
        self.assertEqual(script[0]["kind"], "dialogue")
        self.assertEqual(script[1]["speaker"], "Saito")

    def test_saved_pages_are_cleaned_for_display_only(self):
        for lang in ("en", "hi"):
            saved = [{"page_number": 6, "language": lang, "narration": "x",
                      "dialogue": "Unidentified: 寒そうだな斉藤……\nUnidentified: うんさっきまで外を見てたから",
                      "script": [{"speaker": "Unidentified", "text": "Saito looks cold...", "kind": "dialogue", "tone": "neutral"}]}]
            before = json.dumps(saved, ensure_ascii=False)
            shown = ss.present_segments(saved)
            self.assertEqual(shown[0]["dialogue"], "寒そうだな斉藤……\nうんさっきまで外を見てたから")
            self.assertIsNone(shown[0]["script"][0]["speaker"])
            self.assertEqual(json.dumps(saved, ensure_ascii=False), before, "the saved data is not modified")


class QuotaRecovery(_Healthy, unittest.TestCase):
    def setUp(self):
        _Base.setUp(self)
        self._set("fake-key", "session")

    def tearDown(self):
        _Base.tearDown(self)

    _set = _Base._set

    def _narrate(self, fail_pages: dict[int, int], delay: float = 0.0):
        """Fake Gemini: page -> number of rate-limit failures before success."""
        left = dict(fail_pages)

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, **kw):
            self.calls.append({"page": page_number, "lang": lang})
            if delay:
                time.sleep(delay)
            if left.get(page_number, 0) > 0:
                left[page_number] -= 1
                return {"error": "rate_limited", "detail": "429 RESOURCE_EXHAUSTED",
                        "quota": {"quota_type": "RPM", "retry_after_seconds": 31.0}}
            return {"narration": f"Page {page_number} ({lang}).", "dialogue": [{"speaker": "Unidentified", "text": "寒そうだな"}],
                    "characters": [], "summary": f"S{page_number}.", "scene_transition": False, "_model": "m"}
        return fake

    def test_rate_limit_then_success_resumes_without_regenerating(self):
        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=self._narrate({2: 1})):
            first = asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
            self.assertFalse(first["ok"])
            self.assertEqual(first["failed_page"], 2)
            self.assertEqual(first["error_code"], "rate_limited")
            self.assertEqual(first["quota"]["retry_after_seconds"], 31.0)  # Google's RetryInfo reaches the app
            self.assertEqual([s["page_number"] for s in first["segments"]], [1])
            self.calls.clear()
            # Later (after the delay, or after an app restart: state is on disk).
            again = asyncio.run(ss.story_service.generate_chapter_narration(self.manga_id))
        self.assertTrue(again["ok"])
        self.assertEqual([c["page"] for c in self.calls], [2, 3], "page 1 is reused, never regenerated")
        self.assertEqual([s["page_number"] for s in again["segments"]], [1, 2, 3])
        self.assertEqual(again["segments"][1]["dialogue"], "寒そうだな")  # unknown speaker, line kept

    def test_same_page_same_language_is_requested_once(self):
        async def both():
            return await asyncio.gather(
                ss.story_service.generate_chapter_narration(self.manga_id, start_page=1, end_page=1),
                ss.story_service.generate_chapter_narration(self.manga_id, start_page=1, end_page=1))
        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=self._narrate({}, delay=0.2)):
            asyncio.run(both())
        self.assertEqual(len(self.calls), 1)

    def test_hindi_and_english_do_not_block_each_other(self):
        async def both():
            return await asyncio.gather(
                ss.story_service.generate_chapter_narration(self.manga_id, lang="en", start_page=1, end_page=1),
                ss.story_service.generate_chapter_narration(self.manga_id, lang="hi", start_page=1, end_page=1))
        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=self._narrate({}, delay=0.6)):
            t0 = time.perf_counter()
            en, hi = asyncio.run(both())
            took = time.perf_counter() - t0
        self.assertTrue(en["ok"] and hi["ok"])
        self.assertLess(took, 1.1, "the two languages ran side by side, not one after the other")


class RetryDoesNotWasteQuota(_Healthy, unittest.TestCase):
    """Backend retry: no repeated calls for a used-up quota (Gemini mocked)."""

    RPD = ("429 RESOURCE_EXHAUSTED quota exceeded {'quotaId': "
           "'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}")
    RPM_LONG = ("429 RESOURCE_EXHAUSTED quota exceeded {'quotaId': "
                "'GenerateRequestsPerMinutePerProjectPerModel-FreeTier'} {'retryDelay': '31s'}")
    RPM_SHORT = RPM_LONG.replace("31s", "2s")

    def _run(self, errors):
        calls = []

        def fn():
            calls.append(1)
            if len(calls) <= len(errors):
                raise RuntimeError(errors[len(calls) - 1])
            return "ok"
        sleeps = []
        with mock.patch.object(ss.time, "sleep", side_effect=sleeps.append),              mock.patch.object(ss.gemini_quota, "note_failure", return_value=None),              mock.patch.object(ss.gemini_quota, "note_success"):
            res = ss._gemini_call_with_retry(fn)
        return res, calls, sleeps

    def test_daily_quota_is_not_retried(self):
        res, calls, sleeps = self._run([self.RPD] * 3)
        self.assertFalse(res["ok"])
        self.assertEqual(len(calls), 1, "one call only: retrying a used-up daily quota just fails again")
        self.assertEqual(sleeps, [])

    def test_long_rate_limit_goes_back_to_the_app_with_googles_delay(self):
        res, calls, sleeps = self._run([self.RPM_LONG] * 3)
        self.assertFalse(res["ok"])
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleeps, [])

    def test_short_rate_limit_waits_googles_delay_then_succeeds(self):
        res, calls, sleeps = self._run([self.RPM_SHORT])
        self.assertTrue(res["ok"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [2.0])

    def test_server_errors_keep_the_existing_backoff(self):
        res, calls, sleeps = self._run(["503 UNAVAILABLE"])
        self.assertTrue(res["ok"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(len(sleeps), 1)
        self.assertTrue(3.9 <= sleeps[0] <= 5.21, sleeps)  # 4 s + jitter
        res, calls, sleeps = self._run(["503 UNAVAILABLE", "503 UNAVAILABLE"])
        self.assertEqual((res["ok"], len(calls)), (False, 2))  # one quick repeat: a busy answer may cost quota


if __name__ == "__main__":
    unittest.main()
