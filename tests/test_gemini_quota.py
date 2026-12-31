"""Gemini quota warning: simulated 429 errors only (no Gemini request)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from backend import gemini_quota as q
from backend import story_service as s


def _err(quota_id: str, model: str | None = "gemini-3.6-flash", retry: str | None = "32s") -> str:
    dims = f"'quotaDimensions': {{'location': 'global', 'model': '{model}'}}, " if model else ""
    details = [f"{{'@type': 'type.googleapis.com/google.rpc.QuotaFailure', 'violations': [{{'quotaMetric': "
               f"'generativelanguage.googleapis.com/x', 'quotaId': '{quota_id}', {dims}'quotaValue': '20'}}]}}"]
    if retry:
        details.append(f"{{'@type': 'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '{retry}'}}")
    return ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'You exceeded your current quota, "
            "please check your plan and billing details.', 'status': 'RESOURCE_EXHAUSTED', 'details': ["
            + ", ".join(details) + "]}}")


RPD = _err("GenerateRequestsPerDayPerProjectPerModel-FreeTier")
RPM = _err("GenerateRequestsPerMinutePerProjectPerModel-FreeTier", retry="41.5s")
TPM = _err("GenerateContentInputTokensPerModelPerMinute-FreeTier", retry="12s")


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        return super().run(result)


class QuotaParseTests(_Healthy, unittest.TestCase):
    def test_rpd_estimates_next_pacific_midnight(self):
        now = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)  # 12:00 PST
        info = q.parse(RPD, now=now)
        self.assertEqual(info["quota_type"], "RPD")
        self.assertEqual(info["model"], "gemini-3.6-flash")
        self.assertEqual(info["reset_basis"], "estimate_pacific_midnight")
        self.assertEqual(info["reset_at"], "2026-12-08T08:00:00+00:00")  # 00:00 PST = 08:00 UTC
        self.assertIsNone(info["retry_after_seconds"], "RPD ignores the short RetryInfo")

    def test_rpm_uses_retry_info_not_daily_reset(self):
        now = datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc)
        info = q.parse(RPM, now=now)
        self.assertEqual(info["quota_type"], "RPM")
        self.assertEqual(info["reset_basis"], "retry_info")
        self.assertEqual(info["retry_after_seconds"], 41.5)
        self.assertEqual(info["reset_at"], "2026-12-07T20:00:41.500000+00:00")

    def test_tpm_detected(self):
        info = q.parse(TPM, now=datetime(2026, 12, 7, 20, 0, tzinfo=timezone.utc))
        self.assertEqual(info["quota_type"], "TPM")
        self.assertEqual(info["retry_after_seconds"], 12.0)

    def test_missing_information_gives_no_reset_time(self):
        info = q.parse("429 RESOURCE_EXHAUSTED. You exceeded your current quota.", fallback_model="m-x")
        self.assertIsNone(info["quota_type"])
        self.assertIsNone(info["reset_at"])
        self.assertEqual(info["model"], "m-x")
        self.assertFalse(info["model_from_error"])
        # RPM without RetryInfo: no invented time either.
        self.assertIsNone(q.parse(_err("GenerateRequestsPerMinutePerProjectPerModel", retry=None))["reset_at"])

    def test_dst_changes(self):
        # Day before DST starts (2026-03-08): midnight PST = 08:00 UTC.
        self.assertEqual(q.next_pacific_midnight(datetime(2026, 3, 7, 12, tzinfo=timezone.utc)).isoformat(),
                         "2026-03-08T08:00:00+00:00")
        # After DST starts: midnight PDT = 07:00 UTC.
        self.assertEqual(q.next_pacific_midnight(datetime(2026, 3, 8, 20, tzinfo=timezone.utc)).isoformat(),
                         "2026-03-09T07:00:00+00:00")
        # Day DST ends (2026-11-01): next midnight is PST again.
        self.assertEqual(q.next_pacific_midnight(datetime(2026, 11, 1, 12, tzinfo=timezone.utc)).isoformat(),
                         "2026-11-02T08:00:00+00:00")
        # Just after midnight Pacific → the following midnight.
        self.assertEqual(q.next_pacific_midnight(datetime(2026, 12, 8, 8, 1, tzinfo=timezone.utc)).isoformat(),
                         "2026-12-09T08:00:00+00:00")

    def test_classification_uses_stated_quota(self):
        self.assertEqual(s._classify_gemini_error(RPD)["error"], "quota_exhausted")
        self.assertEqual(s._classify_gemini_error(RPM)["error"], "rate_limited")
        self.assertEqual(s._classify_gemini_error(TPM)["error"], "rate_limited")


class QuotaStateTests(_Healthy, unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.p = mock.patch.object(q, "STATE_PATH", Path(self.tmp.name) / "state.json")
        self.p.start()

    def tearDown(self):
        self.p.stop()
        self.tmp.cleanup()

    def test_failure_then_success_clears_the_warning(self):
        calls = {"n": 0}

        def fail():
            raise RuntimeError(RPD)

        res = s._gemini_call_with_retry(fail, max_attempts=1)
        self.assertFalse(res["ok"])
        self.assertEqual(res["quota"]["quota_type"], "RPD")
        st = q.status()
        self.assertEqual(st["state"], "exhausted")
        self.assertTrue(st["reset_at"])
        # Reading it again (a refresh) keeps it while it is active.
        self.assertEqual(q.status()["state"], "exhausted")

        def ok():
            calls["n"] += 1
            return "fine"

        time.sleep(0.05)  # sent clearly after the failure
        self.assertTrue(s._gemini_call_with_retry(ok, max_attempts=1)["ok"])
        self.assertEqual(q.status(), {"state": "ok"}, "a solved problem leaves nothing behind")

    def test_refused_key_is_a_key_problem_not_a_quota_warning(self):
        s._gemini_call_with_retry(lambda: (_ for _ in ()).throw(RuntimeError("401 API key not valid")), max_attempts=1)
        self.assertEqual((q.status()["state"], q.status()["reason"]), ("blocked", "invalid_key"))

    def test_endpoint(self):
        from fastapi.testclient import TestClient
        from backend import main as mm
        q.note_failure(RPM)
        with mock.patch.object(mm.settings_service._settings, "gemini_api_key", "test-not-a-key"), \
                mock.patch.object(mm.settings_service._settings, "gemini_model", "gemini-3.6-flash"):
            r = TestClient(mm.app).get("/api/ai/gemini/quota-status")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["quota_type"], "RPM")


if __name__ == "__main__":
    unittest.main()
