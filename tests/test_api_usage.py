"""API usage measurement: provider-reported tokens vs app counts (Gemini mocked)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import api_usage
from backend import story_service as ss
from backend import main as mm


def fake_client(replies):
    """genai.Client stand-in: each call pops the next reply (object or exception)."""
    calls = []

    class Models:
        def generate_content(self, **kw):
            calls.append(kw)
            r = replies.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

    class Client:
        def __init__(self, api_key):
            self.models = Models()

    return SimpleNamespace(Client=Client), calls


def resp(text, inp=None, out=None):
    um = None if inp is None and out is None else SimpleNamespace(prompt_token_count=inp, candidates_token_count=out)
    return SimpleNamespace(text=text, usage_metadata=um)


class Usage(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(api_usage, "USAGE_FILE", Path(self._tmp.name) / "api_usage.json")
        self._p.start()
        self._q = mock.patch.object(ss.gemini_quota, "note_failure", return_value=None)
        self._q.start()
        self._s = mock.patch.object(ss.time, "sleep", lambda s: None)
        self._s.start()

    def tearDown(self):
        self._s.stop()
        self._q.stop()
        self._p.stop()
        self._tmp.cleanup()

    def row(self, feat):
        return next((r for r in api_usage.summary(1)["today"] if r["feature"] == feat), None)

    def test_a_deleted_book_is_not_listed_as_waiting(self):
        from backend.library import library_service
        with mock.patch.object(api_usage, "PENDING_FILE", Path(self._tmp.name) / "pending_work.json"), \
                mock.patch.object(library_service, "get", side_effect=lambda i: object() if i == "a" * 32 else None):
            api_usage.set_pending("a" * 32, "hi", None, [6], "timeout")
            api_usage.set_pending("b" * 32, "en", None, [3, 4], "timeout")
            s = api_usage.summary()
            self.assertEqual([p["manga_id"] for p in s["pending"]], ["a" * 32])
            self.assertEqual(s["pending_pages"], 1)
            self.assertEqual(len(api_usage.pending()), 2, "kept, for a book that is restored from the trash")

    def test_tokens_only_as_reported_and_per_feature(self):
        g, calls = fake_client([resp("OK", 120, 7), resp("hi")])
        with mock.patch.object(ss, "_genai", g):
            with api_usage.feature("translation"):
                self.assertTrue(ss._gemini_generate_text("k", "m", "p")["ok"])
                self.assertTrue(ss._gemini_generate_text("k", "m", "p")["ok"])
        r = self.row("translation")
        self.assertEqual((r["requests"], r["failed"], r["with_usage"]), (2, 0, 1))
        self.assertEqual((r["input_tokens"], r["output_tokens"]), (120, 7), "no estimate for the reply without usage data")
        self.assertIsNone(self.row("other"))

    def test_retries_and_rate_limits_each_counted(self):
        g, calls = fake_client([Exception("503 UNAVAILABLE overloaded"), resp("OK", 10, 2)])
        with mock.patch.object(ss, "_genai", g), api_usage.feature("assistant"):
            self.assertTrue(ss._gemini_generate_text("k", "m", "p")["ok"])
        r = self.row("assistant")
        self.assertEqual((r["requests"], r["failed"], r["rate_limited"]), (2, 1, 0))
        g, _ = fake_client([Exception("429 RESOURCE_EXHAUSTED quota exceeded {'quotaId': "
                                 "'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}")])
        with mock.patch.object(ss, "_genai", g), api_usage.feature("assistant"):
            self.assertFalse(ss._gemini_generate_text("k", "m", "p").get("ok"))
        r = self.row("assistant")
        self.assertEqual((r["requests"], r["rate_limited"]), (3, 1))

    def test_outermost_label_wins_and_cache_hits(self):
        g, _ = fake_client([resp("{}", 1, 1)])
        with mock.patch.object(ss, "_genai", g), api_usage.feature("model_test"):
            with api_usage.feature("page_analysis"):
                ss._gemini_generate_text("k", "m", "p")
        self.assertEqual(self.row("model_test")["requests"], 1)
        self.assertIsNone(self.row("page_analysis"))
        api_usage.note_cache_hit("story_narration", 3)
        r = self.row("story_narration")
        self.assertEqual((r["requests"], r["cache_hits"], r["cache_hit_rate"]), (0, 3, 1.0))

    def test_measurement_failure_never_breaks_the_call(self):
        g, _ = fake_client([resp("OK", 1, 1)])
        with mock.patch.object(ss, "_genai", g), mock.patch.object(api_usage, "_save", side_effect=OSError("disk full")):
            self.assertTrue(ss._gemini_generate_text("k", "m", "p")["ok"])

    def test_api_and_old_days_dropped(self):
        api_usage.USAGE_FILE.write_text('{"days": {"2000-01-01": {"other": {"requests": 5}}}}', encoding="utf-8")
        api_usage.note_cache_hit("book_translation", 2)
        self.assertNotIn("2000-01-01", api_usage._load()["days"])
        body = TestClient(mm.app).get("/api/usage?days=7").json()
        self.assertEqual(body["days"], 7)
        self.assertEqual(len(body["by_day"]), 7)
        self.assertEqual(body["today"][0]["feature"], "book_translation")
        self.assertTrue(any("usage_metadata" in n for n in body["notes"]))


if __name__ == "__main__":
    unittest.main()
