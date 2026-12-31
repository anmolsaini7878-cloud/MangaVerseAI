"""Gemini failure classification and redaction: every failure gets a stable
code, a plain explanation and a practical next step; nothing secret leaks."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest

from backend.story_service import GEMINI_ERROR_GUIDANCE, _classify_gemini_error, redact  # noqa: E402

FAKE_KEY = "AIza" + "SyTESTONLY0123456789abcdefghijklmnop"


class ClassifyTests(unittest.TestCase):
    def check(self, msg, code):
        r = _classify_gemini_error(msg)
        self.assertEqual(r["error"], code, msg)
        for k in ("title", "message", "solution"):
            self.assertTrue(r[k])
        return r

    def test_daily_quota_is_not_called_rate_limit(self):
        self.check("429 RESOURCE_EXHAUSTED Quota exceeded for metric: generate_content_free_tier_requests, "
                   "quotaId: GenerateRequestsPerDayPerProjectPerModel-FreeTier", "quota_exhausted")

    def test_per_minute_is_rate_limit(self):
        self.check("429 Quota exceeded: GenerateRequestsPerMinutePerProjectPerModel-FreeTier", "rate_limited")

    def test_plain_429_is_not_claimed_to_be_quota(self):
        self.check("429 Too Many Requests", "quota_or_rate_limit")

    def test_network(self):
        self.check("HTTPSConnectionPool(host='generativelanguage.googleapis.com'): Failed to establish a new "
                   "connection: [Errno 11001] getaddrinfo failed", "network_unavailable")

    def test_overloaded_key_model_unknown(self):
        self.check("503 UNAVAILABLE. The model is overloaded.", "service_unavailable")
        self.check("400 API key not valid. Please pass a valid API key. [reason: API_KEY_INVALID]", "invalid_key")
        self.check("404 models/gemini-0 is not found for API version v1beta", "model_unavailable")
        self.check("something strange", "gemini_call_failed")

    def test_invalid_key_is_not_retryable_others_are(self):
        self.assertFalse(_classify_gemini_error("API_KEY_INVALID")["retryable"])
        self.assertTrue(_classify_gemini_error("503 overloaded")["retryable"])

    def test_every_code_has_guidance(self):
        for code, g in GEMINI_ERROR_GUIDANCE.items():
            self.assertTrue(g["title"] and g["message"] and g["solution"], code)


class RedactionTests(unittest.TestCase):
    def test_keys_tokens_paths_removed(self):
        raw = (f"POST https://x/v1/models:generate?key={FAKE_KEY}&alt=json {FAKE_KEY} "
               r"Authorization: Bearer abc.def-ghi C:\Users\SomeUser\AppData\x /home/someone/file")
        out = redact(raw)
        self.assertNotIn(FAKE_KEY, out)
        self.assertNotIn("abc.def-ghi", out)
        self.assertNotIn("SomeUser", out)
        self.assertNotIn("someone", out)
        self.assertIn("[redacted]", out)

    def test_classified_detail_is_redacted(self):
        r = _classify_gemini_error(f"400 API key not valid: {FAKE_KEY}")
        self.assertNotIn(FAKE_KEY, r["detail"])


if __name__ == "__main__":
    unittest.main()
