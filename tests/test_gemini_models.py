"""Tests for Gemini model configuration, retry handling, and verification.

These tests mock ONLY the network call. Model selection, retry/backoff,
error classification, and status persistence are the real implementation.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import backend.story_service as ss
from backend.settings import (
    RECOMMENDED_GEMINI_MODEL,
    SUPPORTED_GEMINI_MODELS,
    settings_service,
)


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        return super().run(result)


class TestModelConfiguration(_Healthy, unittest.TestCase):
    def test_recommended_model_is_first_and_default(self) -> None:
        self.assertEqual(RECOMMENDED_GEMINI_MODEL, "gemini-3.6-flash")
        self.assertEqual(SUPPORTED_GEMINI_MODELS[0], RECOMMENDED_GEMINI_MODEL)
        self.assertIn("gemini-3.5-flash-lite", SUPPORTED_GEMINI_MODELS)
        self.assertIn("gemini-4-hydrogen", SUPPORTED_GEMINI_MODELS)
        # Optional extra model: offered, never the default, unverified until a real test.
        self.assertIn("gemini-3.8-flash", SUPPORTED_GEMINI_MODELS)
        self.assertNotEqual(RECOMMENDED_GEMINI_MODEL, "gemini-3.8-flash")

    def test_a_restart_keeps_every_model_that_settings_offers(self):
        from backend import settings as st
        for model in SUPPORTED_GEMINI_MODELS:
            with self.subTest(model=model):
                a = st.SettingsService()
                a._settings.gemini_model = model
                a._save()
                self.assertEqual(st.SettingsService().get().gemini_model, model)
        a._settings.gemini_model = "gemini-1.5-pro"  # really gone: still replaced
        a._save()
        self.assertEqual(st.SettingsService().get().gemini_model, RECOMMENDED_GEMINI_MODEL)

    def test_settings_default_model(self) -> None:
        # A fresh Settings instance uses the recommended model.
        from backend.settings import Settings

        self.assertEqual(Settings().gemini_model, "gemini-3.6-flash")

    def test_selected_model_is_passed_to_api(self) -> None:
        """The model id from settings must reach the SDK call, not a hardcoded one."""
        captured: dict[str, object] = {}

        class FakeModels:
            def generate_content(self, model, contents, config):
                captured["model"] = model
                return mock.Mock(text='{"ok": true}')

        class FakeClient:
            def __init__(self, api_key):
                self.models = FakeModels()

        s = settings_service.get()
        orig_key, orig_model = s.gemini_api_key, s.gemini_model
        try:
            s.gemini_api_key = "fake-key"
            s.gemini_model = "gemini-4-hydrogen"
            with mock.patch.object(ss._genai, "Client", FakeClient):
                res = ss._gemini_generate_json(
                    api_key="fake-key",
                    model_name=s.gemini_model,
                    prompt="hello",
                )
            self.assertNotIn("error", res)
            self.assertEqual(captured["model"], "gemini-4-hydrogen")
            self.assertEqual(res["_model"], "gemini-4-hydrogen")
        finally:
            s.gemini_api_key, s.gemini_model = orig_key, orig_model


class TestRetryHandling(_Healthy, unittest.TestCase):
    def test_retries_429_then_succeeds(self) -> None:
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("429 Resource exhausted: rate limit")
            return "OK"

        with mock.patch.object(ss.time, "sleep", lambda _s: None):
            res = ss._gemini_call_with_retry(flaky, max_attempts=3)
        self.assertTrue(res["ok"])
        self.assertEqual(res["value"], "OK")
        self.assertEqual(calls["n"], 3)

    def test_retries_503_then_succeeds(self) -> None:
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 2:
                raise RuntimeError("503 Service Unavailable")
            return "done"

        with mock.patch.object(ss.time, "sleep", lambda _s: None):
            res = ss._gemini_call_with_retry(flaky, max_attempts=3)
        self.assertTrue(res["ok"])
        self.assertEqual(calls["n"], 2)

    def test_retries_timeout_then_succeeds(self) -> None:
        calls = {"n": 0}

        def flaky():
            calls["n"] += 1
            if calls["n"] < 2:
                raise TimeoutError("request timed out")
            return "ok"

        with mock.patch.object(ss.time, "sleep", lambda _s: None):
            res = ss._gemini_call_with_retry(flaky, max_attempts=3)
            # No answer may still have cost quota: not repeated at once, but
            # the reader is told when to ask again, and that works.
            self.assertEqual((calls["n"], res["error"]), (1, "timeout"))
            self.assertGreater(res["retry_after_s"], 0)
            res = ss._gemini_call_with_retry(flaky, max_attempts=3)
        self.assertTrue(res["ok"])

    def test_gives_up_after_max_attempts(self) -> None:
        calls = {"n": 0}

        def always_503():
            calls["n"] += 1
            raise RuntimeError("503 overloaded")

        with mock.patch.object(ss.time, "sleep", lambda _s: None):
            res = ss._gemini_call_with_retry(always_503, max_attempts=3)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "service_unavailable")
        self.assertEqual(calls["n"], 2)  # then the pause is too long for a request to wait in

    def test_invalid_key_is_not_retried(self) -> None:
        calls = {"n": 0}

        def bad_key():
            calls["n"] += 1
            raise RuntimeError("400 API key not valid. API_KEY_INVALID")

        with mock.patch.object(ss.time, "sleep", lambda _s: None):
            res = ss._gemini_call_with_retry(bad_key, max_attempts=3)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "invalid_key")
        self.assertEqual(calls["n"], 1)

    def test_unknown_model_is_not_retried(self) -> None:
        calls = {"n": 0}

        def missing():
            calls["n"] += 1
            raise RuntimeError("404 model not found")

        with mock.patch.object(ss.time, "sleep", lambda _s: None):
            res = ss._gemini_call_with_retry(missing, max_attempts=3)
        self.assertFalse(res["ok"])
        self.assertEqual(res["error"], "model_unavailable")
        self.assertEqual(calls["n"], 1)


class TestErrorClassification(_Healthy, unittest.TestCase):
    def test_labels(self) -> None:
        self.assertEqual(ss._classify_gemini_error("429 quota")["error"], "quota_or_rate_limit")
        self.assertEqual(ss._classify_gemini_error("503 unavailable")["error"], "service_unavailable")
        self.assertEqual(ss._classify_gemini_error("deadline exceeded")["error"], "timeout")
        self.assertEqual(ss._classify_gemini_error("API key not valid")["error"], "invalid_key")
        self.assertEqual(ss._classify_gemini_error("404 not found")["error"], "model_unavailable")
        self.assertEqual(ss._classify_gemini_error("weird")["error"], "gemini_call_failed")


class TestModelStatusRecording(_Healthy, unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        import backend.settings as st

        self._st = st
        self._orig = st.SETTINGS_PATH
        st.SETTINGS_PATH = Path(self._tmp.name) / "settings.json"
        self._orig_status = dict(st.settings_service.get().gemini_model_status)
        st.settings_service.get().gemini_model_status = {}

    def tearDown(self) -> None:
        self._st.SETTINGS_PATH = self._orig
        self._st.settings_service.get().gemini_model_status = self._orig_status
        self._tmp.cleanup()

    def test_record_and_read(self) -> None:
        s = self._st.settings_service
        entry = s.record_model_status(
            "gemini-3.6-flash", text_verified=True, status="connected"
        )
        self.assertTrue(entry["text_verified"])
        self.assertEqual(entry["status"], "connected")
        self.assertIn("last_tested", entry)
        read = s.model_status("gemini-3.6-flash")
        self.assertTrue(read["text_verified"])
        self.assertFalse(read.get("vision_verified", False))

    def test_gemini_38_flash_is_optional_and_unverified(self) -> None:
        s = self._st.settings_service
        self.assertIn("gemini-3.8-flash", s.supported_gemini_models())
        self.assertEqual(s.model_status("gemini-3.8-flash"), {})  # no real test yet
        # Text success alone never marks vision verified.
        s.record_model_status("gemini-3.8-flash", text_verified=True, status="connected")
        read = s.model_status("gemini-3.8-flash")
        self.assertTrue(read["text_verified"])
        self.assertFalse(read.get("vision_verified", False))

    def test_vision_failure_is_recorded_honestly(self) -> None:
        s = self._st.settings_service
        s.record_model_status(
            "gemini-4-hydrogen",
            text_verified=True,
            vision_verified=False,
            status="model_unavailable",
            error="404",
        )
        read = s.model_status("gemini-4-hydrogen")
        self.assertTrue(read["text_verified"])
        self.assertFalse(read["vision_verified"])
        self.assertEqual(read["status"], "model_unavailable")


class TestVerifyModelHonest(_Healthy, unittest.TestCase):
    def test_no_key_reports_not_configured(self) -> None:
        s = settings_service.get()
        orig = s.gemini_api_key
        try:
            s.gemini_api_key = ""
            res = ss.verify_gemini_model("gemini-3.6-flash", manga_id=None)
            self.assertFalse(res["text_verified"])
            self.assertFalse(res["vision_verified"])
            self.assertEqual(res["status"], "not_configured")
        finally:
            s.gemini_api_key = orig

    def test_text_success_but_no_consent_is_honest(self) -> None:
        s = settings_service.get()
        orig_key, orig_consent = s.gemini_api_key, s.consent_mode
        try:
            s.gemini_api_key = "fake-key"
            s.consent_mode = "none"
            # Do not touch the real settings.json during this test.
            with mock.patch.object(
                ss, "_gemini_generate_text", return_value={"ok": True, "text": "OK"}
            ), mock.patch.object(
                settings_service, "record_model_status", return_value={}
            ):
                res = ss.verify_gemini_model("gemini-3.6-flash", manga_id="abc")
            self.assertTrue(res["text_verified"])
            self.assertFalse(res["vision_verified"])
            self.assertIn("consent", res["vision_detail"].lower())
        finally:
            s.gemini_api_key, s.consent_mode = orig_key, orig_consent


if __name__ == "__main__":
    unittest.main()
