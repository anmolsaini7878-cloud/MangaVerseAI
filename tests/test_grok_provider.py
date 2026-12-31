"""Grok optional provider: never called unless key + switch + explicit action.
Every network call is mocked: no request ever reaches api.x.ai here."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import api_usage, grok_provider as gp
from backend import story_service as ss
from backend import main as mm

KEY = "xai-TESTKEY-1234567890"


def settings(**kw):
    base = dict(grok_api_key="", grok_enabled=False, grok_model="grok-4.7")
    base.update(kw)
    return SimpleNamespace(**base)


class Grok(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self._ps = [mock.patch.object(gp, "STATUS_FILE", tmp / "grok_status.json"),
                    mock.patch.object(api_usage, "USAGE_FILE", tmp / "api_usage.json")]
        for p in self._ps:
            p.start()
        self.post = mock.patch.object(gp, "_post", side_effect=AssertionError("network call"))
        self.post_mock = self.post.start()
        self.c = TestClient(mm.app)

    def tearDown(self):
        self.post.stop()
        for p in self._ps:
            p.stop()
        self._tmp.cleanup()

    def use(self, **kw):
        return mock.patch.object(gp.settings_service, "get", return_value=settings(**kw))

    def test_defaults_disabled_and_no_request_without_key_and_switch(self):
        for kw in ({}, {"grok_api_key": KEY}, {"grok_enabled": True}):
            with self.use(**kw):
                r = self.c.post("/api/grok/verify")
                self.assertEqual(r.status_code, 409, kw)
                self.assertIn("No request was sent", r.json()["detail"]["message"])
                self.assertFalse(gp.generate_text("x")["ok"])
        self.post_mock.assert_not_called()
        with self.use():
            st = self.c.get("/api/grok/status").json()
        self.assertEqual((st["enabled"], st["api_key_set"], st["primary_provider"], st["automatic_fallback"]),
                         (False, False, "gemini", False))
        self.assertTrue(any("charge" in n for n in st["notes"]))

    def test_verify_sends_one_small_request_and_records(self):
        self.post_mock.side_effect = None
        self.post_mock.return_value = {"model": "grok-4.7", "choices": [{"message": {"content": "OK"}}],
                                       "usage": {"prompt_tokens": 12, "completion_tokens": 1}}
        with self.use(grok_api_key=KEY, grok_enabled=True):
            r = self.c.post("/api/grok/verify").json()
            st = self.c.get("/api/grok/status").json()
        self.assertTrue(r["verified"])
        self.assertTrue(st["verified"])
        self.assertEqual(self.post_mock.call_count, 1)
        payload, key = self.post_mock.call_args.args[:2]
        self.assertEqual(key, KEY)
        self.assertEqual(payload["model"], "grok-4.7")
        self.assertEqual(len(payload["messages"]), 1)
        row = next(x for x in api_usage.summary(1)["today"] if x["feature"] == "grok")
        self.assertEqual((row["requests"], row["input_tokens"], row["output_tokens"]), (1, 12, 1))
        self.assertNotIn(KEY, gp.STATUS_FILE.read_text(encoding="utf-8"))
        with self.use(grok_api_key=KEY, grok_enabled=True, grok_model="grok-other"):
            self.assertFalse(self.c.get("/api/grok/status").json()["verified"], "a different model is not verified")

    def test_errors_are_classified_and_key_never_echoed(self):
        self.post_mock.side_effect = gp.GrokError("invalid_api_key", "HTTP 401: bad key ***")
        with self.use(grok_api_key=KEY, grok_enabled=True):
            r = self.c.post("/api/grok/verify").json()
        self.assertFalse(r["verified"])
        self.assertEqual(r["error"], "invalid_api_key")
        self.assertNotIn(KEY, str(r))
        self.assertEqual(gp._scrub(f"echo {KEY} back", KEY), "echo *** back")

    def test_gemini_failure_never_falls_back_to_grok(self):
        class Models:
            def generate_content(self, **kw):
                raise Exception("401 API key not valid")
        g = SimpleNamespace(Client=lambda api_key: SimpleNamespace(models=Models()))
        with self.use(grok_api_key=KEY, grok_enabled=True), mock.patch.object(ss, "_genai", g), \
                mock.patch.object(ss.gemini_quota, "note_failure", return_value=None):
            self.assertFalse(ss._gemini_generate_text("k", "m", "p").get("ok"))
        self.post_mock.assert_not_called()
        src = Path(ss.__file__).read_text(encoding="utf-8")
        self.assertNotIn("grok_provider", src, "story pipeline has no route to Grok")


if __name__ == "__main__":
    unittest.main()
