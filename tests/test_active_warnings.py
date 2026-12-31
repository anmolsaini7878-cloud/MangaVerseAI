"""Warnings show only problems that are active now (owner's rule, 22 Dec).

"Refresh must preserve an existing active warning, remove resolved warnings,
and never invent a warning when nothing is wrong." A refresh = asking the
status endpoint again; an app restart = the state read back from its file.
Stand-in errors only: no Gemini request.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend import gemini_health as gh, gemini_quota as q, main as mm, story_service as ss

BUSY = "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand.', 'status': 'UNAVAILABLE'}}"
DAILY = "429 RESOURCE_EXHAUSTED. {'quotaId': 'GenerateRequestsPerDayPerProjectPerModel-FreeTier'} quota"
MINUTE = "429 RESOURCE_EXHAUSTED. {'quotaId': 'GenerateRequestsPerMinutePerProjectPerModel-FreeTier', 'retryDelay': '30s'} quota"
M, OTHER = "gemini-3.6-flash", "gemini-3.8-flash"


class ActiveWarnings(unittest.TestCase):
    def setUp(self):
        gh.reset()
        q._last_ok.clear()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.json"
        st = mm.settings_service._settings
        for p in (mock.patch.object(q, "STATE_PATH", self.path), mock.patch.object(st, "gemini_api_key", "test-not-a-key"),
                  mock.patch.object(st, "gemini_model", M), mock.patch.object(ss.time, "sleep"),
                  mock.patch.object(ss.pacing, "on_rate_limited"), mock.patch.object(ss.gemini_limits, "note_outcome"),
                  mock.patch.object(ss.gemini_limits, "pause")):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gh.reset)
        self.client = TestClient(mm.app)

    def ask(self, error=None, model=M):
        def fn():
            if error is None:
                return "ok"
            raise (error if isinstance(error, Exception) else RuntimeError(error))
        # As Settings' Test connection sends it: after a quota or key stop a
        # reader's own requests are held back (test_request_protection).
        with ss.gemini_limits.explicit_test():
            return ss._gemini_call_with_retry(fn, model=model)

    def refresh(self):
        r = self.client.get("/api/ai/gemini/quota-status")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def age(self, **delta):
        """Make every saved problem older."""
        d = json.loads(self.path.read_text("utf-8"))
        for p in d["problems"].values():
            for k in ("detected_at", "last_at", "reset_at"):
                if p.get(k):
                    p[k] = (datetime.fromisoformat(p[k]) - timedelta(**delta)).isoformat()
        self.path.write_text(json.dumps(d), "utf-8")

    # 1. active: stays
    def test_active_problem_survives_every_refresh(self):
        import httpx
        cases = {"busy": (BUSY, "overloaded", "busy"), "daily": (DAILY, "exhausted", None), "minute": (MINUTE, "exhausted", None),
                 "key": ("401 API key not valid", "blocked", "invalid_key"), "model": ("404 NOT_FOUND model", "blocked", "model_unavailable"),
                 "network": (httpx.ConnectError("getaddrinfo failed"), "overloaded", "network"),
                 "timeout": (httpx.ReadTimeout("t"), "overloaded", "timeout")}
        for name, (err, state, reason) in cases.items():
            with self.subTest(name):
                q.clear()
                gh.reset()
                self.ask(err)
                first = self.refresh()
                self.assertEqual((first["state"], first.get("reason")), (state, reason))
                saved = self.path.read_text("utf-8")
                for _ in range(3):
                    again = self.refresh()
                    self.assertEqual((again["state"], again["detected_at"]), (state, first["detected_at"]))
                self.assertEqual(self.path.read_text("utf-8"), saved, "a refresh changes nothing")

    # 2. solved: gone, also after refresh, restart and in every other place
    def test_success_removes_the_warning_for_good(self):
        for err in (BUSY, MINUTE, DAILY, "401 API key not valid"):
            with self.subTest(err[:12]):
                self.ask(err)
                self.assertNotEqual(self.refresh()["state"], "ok")
                self.age(seconds=1)  # the next request is sent clearly later
                self.assertTrue(self.ask()["ok"])
                for _ in range(3):
                    r = self.refresh()
                    self.assertEqual((r["state"], r["problems"]), ("ok", {}))
                self.assertEqual(q._load(), {}, "nothing left in the file to come back")

    # 3. no problem: nothing
    def test_no_problem_no_warning_and_no_file(self):
        for _ in range(3):
            r = self.refresh()
            self.assertEqual((r["state"], r["problems"], r["health"]["failing"]), ("ok", {}, False))
        self.assertFalse(self.path.exists(), "a refresh writes nothing")

    def test_no_real_request_is_made_by_a_refresh(self):
        self.ask(BUSY)
        with mock.patch.object(ss.gemini_limits, "_send_now", side_effect=AssertionError("request sent")):
            self.refresh()

    # 4. history never comes back
    def test_old_errors_are_history(self):
        self.ask(BUSY)
        self.age(minutes=16)
        self.assertEqual(self.refresh()["state"], "ok")
        self.ask(DAILY)
        self.assertEqual(self.refresh()["state"], "exhausted")
        self.age(hours=25)
        self.assertEqual(self.refresh()["state"], "ok", "the daily quota was reset")
        self.ask(BUSY, OTHER)
        self.assertEqual(self.refresh()["state"], "ok")
        self.assertEqual(set(q._load()), {OTHER}, "a new problem does not carry old ones along")

    def test_a_continuing_problem_keeps_its_start_and_stays_active(self):
        self.ask(BUSY)
        self.age(minutes=10)
        since = self.refresh()["detected_at"]
        self.ask(BUSY)
        self.age(minutes=10)  # first failure 20 minutes ago, last one 10
        r = self.refresh()
        self.assertEqual(r["state"], "overloaded")
        self.assertEqual(datetime.fromisoformat(r["detected_at"]) + timedelta(minutes=10), datetime.fromisoformat(since))

    def test_file_of_the_previous_version(self):
        now = datetime.now(timezone.utc)
        old = {"state": "exhausted", "quota_type": "RPD", "model": M, "detected_at": now.isoformat()}
        self.path.write_text(json.dumps({**old, "reset_at": (now + timedelta(hours=1)).isoformat()}), "utf-8")
        self.assertEqual(self.refresh()["state"], "exhausted")
        self.path.write_text(json.dumps({**old, "reset_at": (now - timedelta(hours=1)).isoformat()}), "utf-8")
        self.assertEqual(self.refresh()["state"], "ok")
        self.path.write_text(json.dumps({"state": "recovered", "model": M, "recovered_at": now.isoformat()}), "utf-8")
        self.assertEqual(self.refresh()["state"], "ok")
        self.path.write_text(json.dumps({"state": "overloaded", "model": M, "detected_at": (now - timedelta(hours=5)).isoformat()}), "utf-8")
        self.assertEqual(self.refresh()["state"], "ok")
        self.path.write_text("{damaged", "utf-8")
        self.assertEqual(self.refresh()["state"], "ok")

    # 5. only the problem that concerns the user now
    def test_another_models_problem_is_not_shown_and_not_cleared(self):
        self.ask(DAILY, OTHER)
        self.assertEqual(self.refresh()["state"], "ok")
        self.assertIn(OTHER, self.refresh()["problems"])
        self.ask()  # the selected model works
        with mock.patch.object(mm.settings_service._settings, "gemini_model", OTHER):
            self.assertEqual(self.refresh()["state"], "exhausted")

    def test_late_failure_of_an_old_request_is_not_a_new_problem(self):
        before = datetime.now(timezone.utc) - timedelta(seconds=100)
        q.note_success(M)
        self.assertFalse(q.note_trouble("timeout", M, sent_at=before))
        self.assertFalse(q.note_overloaded(BUSY, fallback_model=M, sent_at=before))
        self.assertEqual(self.refresh()["state"], "ok")
        self.assertTrue(q.note_trouble("timeout", M, sent_at=datetime.now(timezone.utc)))

    def test_answer_to_a_request_sent_before_the_quota_ran_out_is_no_recovery(self):
        before = datetime.now(timezone.utc)
        self.ask(DAILY)
        q.note_success(M, sent_at=before)
        self.assertEqual(self.refresh()["state"], "exhausted")

    def test_a_different_answer_from_google_ends_the_older_general_problem(self):
        import httpx
        self.ask("401 API key not valid")
        self.ask(DAILY)  # the key was accepted
        self.assertEqual(self.refresh()["state"], "exhausted")
        q.clear()
        self.ask(httpx.ConnectError("getaddrinfo failed"))
        self.ask(BUSY)  # connected again
        r = self.refresh()
        self.assertEqual((r["reason"], list(r["problems"])), ("busy", [M]))

    # 6. a changed key ends the old key's problems
    def test_new_or_removed_key_clears(self):
        with mock.patch.object(mm.settings_service, "set_api_key"), mock.patch.object(mm.settings_service, "clear_api_key"), \
                mock.patch.object(mm.settings_service, "clear_analysis_cache"):
            self.ask("401 API key not valid")
            self.assertEqual(self.client.put("/api/settings/gemini_api_key", json={"key": "gemini_api_key", "value": "x"}).status_code, 200)
            self.assertEqual(self.refresh()["state"], "ok")
            self.ask(BUSY)
            self.client.delete("/api/settings/gemini_api_key")
            self.assertEqual(self.refresh()["state"], "ok")


if __name__ == "__main__":
    unittest.main()
