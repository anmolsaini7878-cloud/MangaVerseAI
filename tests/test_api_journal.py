"""Per-attempt record of Gemini requests (20 Dec): every failure says what
failed and why; no key or content is ever written. Stand-in calls only."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from backend import api_usage, story_service as ss


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        return super().run(result)


class Journal(_Healthy, unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.p = [mock.patch.object(api_usage, "JOURNAL_FILE", self.tmp / "j.jsonl"),
                  mock.patch.object(api_usage, "USAGE_FILE", self.tmp / "u.json"),
                  mock.patch.object(ss.time, "sleep", lambda s: None)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()

    def rows(self):
        return [json.loads(x) for x in (self.tmp / "j.jsonl").read_text(encoding="utf-8").splitlines()]

    def test_retry_then_success_records_each_attempt_with_reason(self):
        calls = {"n": 0}

        def fn():
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("503 UNAVAILABLE: The model is overloaded. key=AIzaSyFAKEFAKEFAKEFAKE")
            return "fine"

        with mock.patch.object(ss.gemini_quota, "note_success"), mock.patch.object(ss.pacing, "on_success"):
            r = ss._gemini_call_with_retry(fn, op="json_vision", model="m")  # noqa: SLF001
        self.assertTrue(r["ok"])
        rows = self.rows()
        self.assertEqual([x["outcome"] for x in rows], ["failed", "ok"])
        self.assertEqual(rows[0]["op"], "json_vision")
        self.assertIn("503", rows[0]["error"])
        self.assertNotIn("AIza", json.dumps(rows))  # nothing key-like is ever written

    def test_permanent_error_is_not_retried(self):
        def fn():
            raise RuntimeError("400 INVALID_ARGUMENT: API key not valid")

        with mock.patch.object(ss, "_quota_failure", return_value={"ok": False}):
            ss._gemini_call_with_retry(fn, op="text", model="m")  # noqa: SLF001
        self.assertEqual(len(self.rows()), 1)

    def test_recent_attempts_reads_back(self):
        t = api_usage.begin_attempt()
        api_usage.note_attempt_details(op="translation", model="m")
        api_usage.end_attempt(t, ok=True)
        self.assertEqual(api_usage.recent_attempts()[-1]["op"], "translation")


class PictureLanguageAndReuse(_Healthy, unittest.TestCase):
    def test_probe_needs_a_clear_margin(self):
        from backend import magic_paste as mp

        s = {"id": "x", "blocks": []}
        images = [{"image": {"sha": "a" * 64}}] * 3
        fake = {"text": ["그런", "일이", "abc"], "conf": ["95", "92", "90"]}
        with mock.patch.object(mp, "_image_file", return_value=Path(__file__)), \
             mock.patch("PIL.Image.open") as op, \
             mock.patch("backend.ocr.available_languages", return_value=("kor", "eng", "jpn")), \
             mock.patch("backend.ocr.tesseract_call", return_value=fake):
            op.return_value.__enter__.return_value.convert.return_value = object()
            r = mp._picture_language(s, images)  # noqa: SLF001
        self.assertIsNone(r["lang"])  # 4 Hangul vs 3 Latin: not decisive, nothing changes
        self.assertEqual(r["votes"]["ko"], 4)


class NarrationReuseAfterOcrChange(_Healthy, unittest.TestCase):
    def test_same_picture_new_ocr_text_reuses_saved_narration(self):
        from backend import magic_paste as mp

        tmp = Path(tempfile.mkdtemp())
        prev = tmp / "narr-old.json"
        prev.write_text(json.dumps({"narration": "पहले की कहानी", "script": [], "summary": "s"}), encoding="utf-8")
        b = {"id": "b1", "kind": "image", "image": {"sha": "a" * 64}}
        s = {"id": "x", "blocks": [b], "reconstruction": {"order": ["b1"], "skipped": []}}

        def cache_file(sid, blk, lang, style, ocr_text):
            return prev if ocr_text is None else tmp / "narr-new-key.json"  # exact key: not saved

        with mock.patch.object(mp, "load", return_value=s), \
             mock.patch.object(mp, "_picture_job", return_value={"text": "새 OCR 텍스트", "scope": ""}), \
             mock.patch.object(mp, "_narr_cache_file", side_effect=cache_file), \
             mock.patch.object(ss, "_gemini_narrate_page", side_effect=AssertionError("no request")), \
             mock.patch.object(ss, "_gemini_narrate_group", side_effect=AssertionError("no request")), \
             mock.patch.object(api_usage, "note_cache_hit"):
            r = mp._narrate_image("x", "b1", "hi", ai=True, ocr_lang="kor")  # noqa: SLF001
        self.assertTrue(r["ok"] and r["cached"])
        self.assertEqual(r["spoken"], "पहले की कहानी")
