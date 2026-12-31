"""Settings tell the truth (23 Dec 2026).

- A Settings test that fails because Google is busy, too slow or out of quota
  does not undo an earlier real answer of the same model.
- The result says where the failure came from: Google's own error, the app's
  time limit, no connection, or not sent at all.
- "Test vision" is a real request, never a saved analysis.
- The default reading direction decides only when it was chosen in Settings and
  the pages do not show their direction.
"""
from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests import _testenv  # noqa: F401  (isolates data; must be first)
from backend import api_usage, main, magic_reconstruct, settings as st, story_service as ss
from backend import reading_direction as rd
from backend.settings import settings_service

M = "gemini-3.6-flash"
G504 = "504 DEADLINE_EXCEEDED. {'error': {'code': 504, 'message': 'Deadline expired before operation could complete.', 'status': 'DEADLINE_EXCEEDED'}}"
G503 = "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand.'}}"


def failed(message: str) -> dict:
    return {"ok": False, **ss._classify_gemini_error(message)}


class Base(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        s = settings_service.get()
        for target, name, value in (
            (st, "SETTINGS_PATH", Path(tmp.name) / "settings.json"),
            (api_usage, "JOURNAL_FILE", Path(tmp.name) / "api_requests.jsonl"),
            (s, "gemini_model_status", {}), (s, "gemini_api_key", "test-not-a-key"), (s, "gemini_model", M),
            (s, "consent_mode", "session"), (s, "reading_direction", "ltr"), (s, "reading_direction_chosen", False),
            (s, "analysis_cache", {}),
        ):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def press_test(self, result: dict) -> dict:
        with mock.patch.object(main, "gemini_generate_text", return_value=result) as g, \
                mock.patch.object(main, "GEMINI_SDK_AVAILABLE", True):
            out = main.test_gemini_connection()
        self.assertEqual(g.call_count, 1)  # one click = one request
        return out


class TestConnectionResult(Base):
    def test_a_passing_failure_keeps_the_earlier_verification(self) -> None:
        for message in (G504, G503, "429 RESOURCE_EXHAUSTED. quota exceeded per day"):
            with self.subTest(message[:3]):
                self.assertTrue(self.press_test({"ok": True, "text": "OK"})["text_verified"])
                settings_service.record_model_status(M, vision_verified=True, status="vision_verified")
                out = self.press_test(failed(message))
                self.assertFalse(out["ok"])
                self.assertTrue(out["temporary"])
                self.assertEqual((out["origin"], out["http"]), ("google", int(message[:3])))
                saved = settings_service.model_status(M)
                self.assertTrue(saved["text_verified"] and saved["vision_verified"])
                self.assertEqual(saved["status"], out["status"])  # and the failure itself is not hidden
                self.assertIn(message[:20], saved["error"])

    def test_a_failure_never_creates_a_verification(self) -> None:
        self.assertFalse(self.press_test(failed(G504))["text_verified"])
        self.assertFalse(settings_service.model_status(M).get("text_verified", False))

    def test_a_refused_key_or_model_ends_the_verification(self) -> None:
        for message in ("401 UNAUTHENTICATED. API key not valid.", "404 NOT_FOUND. model not found"):
            with self.subTest(message[:3]):
                self.press_test({"ok": True, "text": "OK"})
                out = self.press_test(failed(message))
                self.assertFalse(out["temporary"] or out["text_verified"])

    def test_the_origin_is_told_apart(self) -> None:
        own = {**failed("Request timeout: no answer"), "timeout": {"phase": "read", "limit_s": 120.0}}
        never = {**failed("Request timeout: connect"), "timeout": {"phase": "connect", "limit_s": 120.0}}
        for res, want in ((own, "no_answer"), (never, "network"), (failed("ConnectError: getaddrinfo failed"), "network"),
                          (failed(G504), "google"), ({"ok": False, "error": "invalid_key", "not_sent": True}, "app")):
            with self.subTest(want):
                o = ss.test_outcome(res)
                self.assertEqual(o["origin"], want)
                self.assertEqual(o["http"], 504 if want == "google" else None)

    def test_the_result_names_the_model_that_was_asked(self) -> None:
        def ask(_key, model, _prompt):
            settings_service.get().gemini_model = "gemini-3.8-flash"  # another one chosen while waiting
            return {"ok": True, "text": "OK", "asked": model}
        with mock.patch.object(main, "gemini_generate_text", side_effect=ask), \
                mock.patch.object(main, "GEMINI_SDK_AVAILABLE", True):
            self.assertEqual(main.test_gemini_connection()["model"], M)
        self.assertEqual(settings_service.model_status("gemini-3.8-flash"), {})
        self.assertGreaterEqual(settings_service.model_status(M)["ms"], 0)

    def test_verify_without_a_picture_keeps_the_picture_result(self) -> None:
        settings_service.record_model_status(M, text_verified=True, vision_verified=True, status="vision_verified")
        with mock.patch.object(ss, "_gemini_generate_text", return_value={"ok": True, "text": "OK"}), \
                mock.patch.object(ss, "GEMINI_AVAILABLE", True):
            out = ss.verify_gemini_model(M)
        self.assertFalse(out["vision_verified"])  # this check tested no picture and says so
        self.assertTrue(settings_service.model_status(M)["vision_verified"])

    def test_last_answer_comes_from_real_answers_only(self) -> None:
        for outcome, at in (("ok", "2026-12-22T19:58:14+00:00"), ("shared", "2026-12-22T20:00:00+00:00"),
                            ("failed", "2026-12-22T20:03:22+00:00")):
            api_usage._journal({"at": at, "outcome": outcome, "model": M, "ms": 65594, "wait_ms": 94, "feature": "model_test"})
        self.assertEqual(main.ai_status()["last_answers"],
                         {M: {"at": "2026-12-22T19:58:14+00:00", "ms": 65500, "feature": "model_test"}})


class TestVisionIsReal(Base):
    def run_vision(self, result: dict) -> tuple[dict, int]:
        settings_service.get().analysis_cache[ss._get_cache_key("m1", None, 1, None)] = {"source": "ai", "available": True}
        with mock.patch.object(ss, "_gemini_vision_analyze", return_value=result) as g, \
                mock.patch.object(main.library_service, "get", return_value=mock.Mock()), \
                mock.patch.object(main.ocr_service, "_load_cache", return_value=None):
            out = asyncio.run(main.test_gemini_vision("m1", 1))
        return out, g.call_count

    def test_a_saved_analysis_is_not_a_test(self) -> None:
        out, asked = self.run_vision({"error": "service_unavailable", "detail": G503})
        self.assertEqual(asked, 1)
        self.assertFalse(out["ok"] or out["vision_verified"])
        self.assertEqual((out["origin"], out["http"], out["temporary"]), ("google", 503, True))
        self.assertIn("503", out["error"])
        self.assertFalse(settings_service.model_status(M).get("vision_verified", False))

    def test_a_real_answer_verifies(self) -> None:
        out, asked = self.run_vision({"panels": [], "overall_visual_description": "A page."})
        self.assertEqual((asked, out["vision_verified"]), (1, True))


class TestDefaultDirection(Base):
    def test_not_chosen_changes_nothing(self) -> None:
        self.assertEqual((rd.fallback_direction(), rd.fallback_direction("ltr")), ("rtl", "ltr"))

    def test_chosen_decides_when_the_pages_do_not(self) -> None:
        for d in ("ltr", "rtl"):
            main.set_setting("reading_direction", main.SettingUpdate(key="reading_direction", value=d))
            self.assertEqual((rd.fallback_direction(), rd.fallback_direction("ltr")), (d, d))
            info = rd.detect([], None, read_file=lambda p: b"")
            self.assertEqual((info["direction"], info["detected"]), (d, False))
            self.assertIn("your default in Settings", info["reason"])
        out = main.set_setting("reading_direction", main.SettingUpdate(key="reading_direction", value="auto"))
        self.assertEqual((out["value"], rd.fallback_direction()), ("auto", "rtl"))
        self.assertEqual(settings_service.get().reading_direction, "rtl")  # the saved value is not reset

    def test_anything_else_is_refused(self) -> None:
        with self.assertRaises(main.HTTPException):
            main.set_setting("reading_direction", main.SettingUpdate(key="reading_direction", value="up"))

    def test_the_api_tells_whether_it_was_chosen(self) -> None:
        self.assertFalse(main.get_settings().reading_direction_chosen)
        main.set_setting("reading_direction", main.SettingUpdate(key="reading_direction", value="rtl"))
        self.assertTrue(main.get_settings().reading_direction_chosen)


if __name__ == "__main__":
    unittest.main()
