"""29 Dec, release check on the installed app: a failed Gemini request is told in
plain words, and work still running when a chapter is removed leaves nothing behind."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import shutil
import unittest
from unittest import mock

from backend import magic_paste as mp
from backend import story_service as ss

BUSY = ("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand.', "
        "'status': 'UNAVAILABLE'}}")


class PlainFailure(unittest.TestCase):
    def test_what_google_says_is_told_in_plain_words(self):
        for raw, code in ((BUSY, "service_unavailable"), ("401 UNAUTHENTICATED {'error': 1}", "invalid_key"),
                          ("404 NOT_FOUND {'error': 1}", "model_unavailable"), ("504 DEADLINE {'error': 1}", "timeout"),
                          ("429 RESOURCE_EXHAUSTED {'error': 1}", "quota_or_rate_limit")):
            res = {"ok": False, **ss._classify_gemini_error(raw)}
            text = ss.plain_failure(res)
            self.assertNotIn("{", text)
            self.assertIn(code, text)
            self.assertIn(res["message"], text)

    def test_a_fault_without_words_of_its_own_keeps_its_detail(self):
        self.assertIn("strange", ss.plain_failure({"ok": False, **ss._classify_gemini_error("something strange")}))
        self.assertIn("bad field", ss.plain_failure({"ok": False, **ss._classify_gemini_error("400 INVALID: bad field")}))
        self.assertEqual(ss.plain_failure({"error": "x", "detail": "y"}), "x: y")

    def test_translation_and_assistant_use_it(self):
        from backend import ai, translation

        fail = {"ok": False, **ss._classify_gemini_error(BUSY)}
        s = mock.Mock(gemini_api_key="k", gemini_enabled=True, gemini_model="m", response_language="en", consent_mode="none")
        with mock.patch("backend.settings.settings_service.get", return_value=s), \
                mock.patch("backend.story_service._gemini_generate_text", return_value=fail):
            for call in (lambda: translation.GeminiTranslationProvider().translate("Hello", "en", "hi"),
                         lambda: ai.GeminiLLMProvider().ask("What?", "text")):
                with self.assertRaises(RuntimeError) as e:
                    call()
                self.assertNotIn("{", str(e.exception))
                self.assertIn("service_unavailable", str(e.exception))


class RemovedWhileWorking(unittest.TestCase):
    def test_nothing_is_written_for_a_removed_chapter(self):
        sid = mp.new_session("gone")["id"]
        mp._note_layout(sid, "eng", "0" * 64, "k")
        self.assertTrue((mp.MAGIC_DIR / sid / "cache").is_dir())
        shutil.rmtree(mp.MAGIC_DIR / sid)
        mp._note_layout(sid, "eng", "0" * 64, "k")
        self.assertFalse((mp.MAGIC_DIR / sid).exists(), "the folder does not come back")


if __name__ == "__main__":
    unittest.main()
