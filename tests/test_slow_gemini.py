"""Gemini answers, but slowly (29 Dec; the owner's session of 28 Dec, picture 6 of 20).

Good answers needed 100, 113 and 132 s; the app gave up after 90 s and sent the
same large request with the same limit again. Stand-in Gemini, the app's own gate,
retries, groups and counters. Nothing leaves the machine."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import time
import unittest
from unittest import mock

from backend import gemini_health as gh, gemini_limits as gl, narration_log, preparation, story_service as ss
from test_gemini_outage import BUSY, Base, read_timeout
from test_preparation import Magic as _Magic, entry


class Limits(unittest.TestCase):
    def setUp(self):
        gh.reset(); self.addCleanup(gh.reset)

    def test_longer_than_every_good_answer_seen(self):
        self.assertGreaterEqual(gl.request_timeout_s(), 133)

    def test_longer_still_after_no_answer_and_only_for_a_while(self):
        first = gl.request_timeout_s()
        gh.note_failure("service_unavailable")
        self.assertEqual(gl.request_timeout_s(), first, "a busy answer says nothing about slowness")
        gh.note_failure("timeout", sent=False)
        self.assertEqual(gl.request_timeout_s(), first, "never sent")
        gh.note_failure("timeout", ahead=True)
        self.assertEqual(gl.request_timeout_s(), 200.0)
        gh.note_success()
        self.assertEqual(gl.request_timeout_s(), 200.0, "one good answer does not make Gemini fast")
        with mock.patch.object(gh, "SLOW_FOR_S", 0.0):
            self.assertEqual(gl.request_timeout_s(), first)

    def test_the_wait_itself_counts_as_the_pause(self):
        gh.note_failure("timeout", sent_at=time.monotonic() - 150)
        self.assertLess(gh.note_failure("timeout", sent_at=time.monotonic() - 200), 6)
        gh.reset()
        for _ in range(2):
            gh.note_failure("service_unavailable", sent_at=time.monotonic() - 100)
        self.assertGreaterEqual(gh.note_failure("service_unavailable", sent_at=time.monotonic() - 100), 45, "a busy Gemini: as before")

    def test_the_limit_reported_is_the_one_that_ended_it(self):
        class Models:
            def generate_content(self, **k):
                gh.note_failure("timeout")  # another request ends meanwhile
                raise read_timeout()
        with self.assertRaises(Exception) as e:
            gl._send_now(mock.Mock(models=Models()), model="m", contents="c")  # noqa: SLF001
        self.assertEqual(gl.limit_of(e.exception), 150.0)


class Tries(Base):
    def ask_for(self, item, *, clicked=False):
        with narration_log.work(item, clicked=clicked):
            gl.set_priority("user" if clicked else "now")
            return ss._gemini_call_with_retry(lambda: gl.generate_content(None, model="m", contents=str(len(self.sent))), op="t", model="m")  # noqa: SLF001

    def run_until_over(self, item, plan):
        self.plan = list(plan)
        out = []
        for i in range(8):
            gh._until = 0.0  # noqa: SLF001
            gh._last_failure = 0.0  # noqa: SLF001
            out.append(self.ask_for(item, clicked=i == 0)["error"])
            if out[-1] == "tries_used":
                break
        return out

    def test_three_requests_without_an_answer_then_only_a_click(self):
        deadline = RuntimeError("504 DEADLINE_EXCEEDED. Deadline expired before operation could complete.")
        self.assertEqual(self.run_until_over("magic:a:b1", [read_timeout(), deadline, read_timeout()]), ["timeout", "timeout", "tries_used"])
        self.assertEqual(len(self.sent), 3)
        r = self.ask_for("magic:a:b1")
        self.assertEqual((r["error"], r.get("not_sent"), len(self.sent)), ("tries_used", True, 3))
        self.assertIn("3 requests", r["message"])
        self.assertTrue(self.ask_for("magic:a:b2")["ok"], "another picture is not blocked by it")
        self.assertTrue(self.ask_for("magic:a:b1", clicked=True)["ok"], "a click asks again")

    def test_a_busy_gemini_still_has_four(self):
        self.assertEqual(self.run_until_over("magic:a:b9", [RuntimeError(BUSY)] * 6)[-1], "tries_used")
        self.assertEqual(len(self.sent), 4)


class SmallerNextTime(_Magic):
    """Only the cases below; the inherited ones run in test_preparation."""

    def test_the_next_try_is_a_smaller_request_and_groups_grow_again(self):
        self.chapter(self.eight())
        self.g.answers = [read_timeout(), read_timeout(), {"entries": [entry(1, self.WORDS[0]), entry(2, self.WORDS[1])]}]
        for _ in range(2):
            r = self.ask(0)
            self.assertEqual((r["ok"], r["error_code"]), (False, "timeout"))
            preparation.wait_idle()
            time.sleep(0.1)
        self.assertTrue(self.ask(0)["ok"])
        self.assertEqual([x["images"] for x in self.g.sent], [8, 4, 2])
        self.assertEqual([x is not None for x in self.saved()][:3], [True, True, False])
        book = next(iter(preparation._sizes))  # noqa: SLF001

        def good(n):
            for _ in range(n):
                preparation.note_quality(book, preparation.group_size(book, 8), 0, 30)
            return preparation.group_size(book, 8)
        self.assertEqual(good(6), 2, "two groups got no answer: not tried again while Gemini is slow")
        with mock.patch.object(gh, "SLOW_FOR_S", 0.0):
            self.assertGreaterEqual(good(4), 4)

    def test_one_lost_group_does_not_keep_them_small(self):
        preparation.note_no_answer("one", 4)
        self.assertEqual(preparation.group_size("one", 8), 2)
        gh.note_failure("timeout")
        for _ in range(2):
            preparation.note_quality("one", 2, 0, 30)
        self.assertEqual(preparation.group_size("one", 8), 4)

    def test_a_busy_answer_keeps_the_group(self):
        self.chapter(self.eight())
        self.g.answers = [RuntimeError(BUSY)] * 2
        self.assertFalse(self.ask(0)["ok"])
        self.assertEqual(preparation.group_size(next(iter(preparation._sizes), "x"), 8), 8)  # noqa: SLF001


for _name in [n for n in dir(_Magic) if n.startswith("test_")]:  # not a second time here
    if _name not in SmallerNextTime.__dict__:
        setattr(SmallerNextTime, _name, None)
del _Magic, Base

if __name__ == "__main__":
    unittest.main()
