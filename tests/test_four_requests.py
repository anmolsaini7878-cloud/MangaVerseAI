"""Owner's rule of 24 Dec: at most 4 requests that fail for one part, everything
counted (quick repeat, read-ahead, unusable replies); then only a click asks again."""
import unittest
from unittest import mock

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

from backend import api_usage, gemini_health, gemini_limits as gl, narration_log as nl, story_service as ss


class FourRequests(unittest.TestCase):
    def setUp(self):
        gemini_health.reset()
        nl._failed.clear()  # noqa: SLF001
        self.sent = 0
        # The pauses between tries are not the subject here.
        for p in (mock.patch.object(gemini_health, "remaining", return_value=0.0), mock.patch.object(gl, "pause"),
                  mock.patch.object(gl, "AHEAD_QUIET_S", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(gemini_health.reset)
        self.addCleanup(nl._failed.clear)  # noqa: SLF001
        self.addCleanup(gl.set_priority, "now")

    def ask(self, item="magic:s:p1", priority="now", error="503 UNAVAILABLE. overloaded"):
        def send():
            self.sent += 1
            if error:
                raise RuntimeError(error)
            return "good"

        gl.set_priority(priority)
        with nl.work(item, clicked=priority == "user", priority=priority):
            return ss._gemini_call_with_retry(send, op="t", model="m")  # noqa: SLF001

    def test_never_a_fifth_request_however_often_it_is_asked(self):
        out = [self.ask() for _ in range(10)]
        self.assertEqual(self.sent, 4, "the quick repeat is counted too")
        self.assertEqual(out[-1]["error"], "tries_used")
        self.assertTrue(out[-1]["not_sent"])

    def test_the_fourth_failure_says_so_itself(self):
        out = [self.ask() for _ in range(10)]
        first = next(o for o in out if o["error"] == "tries_used")
        self.assertFalse(first.get("not_sent"), "it was sent, and it was the last one")
        self.assertEqual(first["cause"], "service_unavailable")

    def test_read_ahead_leaves_two_for_narration(self):
        for _ in range(8):
            r = self.ask(priority="ahead")
        self.assertEqual(self.sent, 2)
        self.assertTrue(r["not_sent"])
        for _ in range(8):
            self.ask()
        self.assertEqual(self.sent, 4)

    def test_a_click_allows_it_again_and_a_good_answer_comes_through(self):
        for _ in range(8):
            self.ask()
        self.assertTrue(self.ask(priority="user", error="")["ok"])
        self.assertEqual(self.sent, 5)

    def test_an_unusable_reply_is_one_of_the_four(self):
        with nl.work("magic:s:p1"):
            api_usage.note_unusable("story_narration")
            api_usage.note_unusable("story_narration")
        for _ in range(8):
            self.ask()
        self.assertEqual(self.sent, 2)

    def test_a_connection_that_never_reached_google_is_not_counted(self):
        try:
            import httpx2 as httpx  # what the Google library sends with now
        except ImportError:
            import httpx
        self.assertEqual(ss._transport_phase(httpx.ConnectError("no network")), "connect")  # noqa: SLF001
        with nl.work("magic:s:p1"), mock.patch.object(gemini_health, "note_failure", return_value=1.0):
            ss._gemini_call_with_retry(mock.Mock(side_effect=httpx.ConnectError("no network")), op="t", model="m")  # noqa: SLF001
            self.assertEqual(nl.failed_tries(), 0)

    def test_other_pictures_have_their_own_count(self):
        for _ in range(8):
            self.ask()
        self.ask("magic:s:p2")
        self.assertGreater(self.sent, 4)


if __name__ == "__main__":
    unittest.main()
