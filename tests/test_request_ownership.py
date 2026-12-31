"""Whose request is it, and what does its failure say? (23 Dec, round 27)

The owner's 23 Dec, 11:56-12:00: a Magic picture nobody waited for any more kept
the only slot for 77 s, its 504 was then reported as page 34's own failure
("automatic try 1 of 4") although page 34 had never been sent, and an old 504
arriving after a good answer put the whole app into outage mode.

Stand-in Gemini only; the real gate, retry controller, accounting and endpoints."""
import random
import threading
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from tests.test_gemini_outage import BUSY, Base, transport
from backend import api_usage, gemini_health as gh, gemini_limits as gl, story_service as ss
from backend.main import app

LATE = "504 DEADLINE_EXCEEDED. Deadline expired before operation could complete."


def today(key):
    return sum(int(r.get(key) or 0) for r in api_usage.summary(1)["today"])


class Own(Base):
    def setUp(self):
        super().setUp()
        gl._epochs.clear()
        self.addCleanup(self.assertEqual, gl._running, [])  # nothing is left behind

    def holding(self, name, priority="now", scope=None, end=None):
        """A request that is on its way until ``.go.set()``; ``end``: its error."""
        go = threading.Event(); self.addCleanup(go.set)

        def wait():
            go.wait(10)
            if end:
                raise end if isinstance(end, BaseException) else RuntimeError(end)
        self.plan.insert(0, wait)
        r = self.ask(name, priority, scope); r.go = go
        # Ended before the next test: a late answer would clear its state.
        self.addCleanup(lambda: (go.set(), r.thread.join(5)))
        for _ in range(200):
            if any(c == name for _p, c in self.sent):
                time.sleep(0.04)  # Windows' clock moves in steps of 16 ms; real answers take seconds
                return r
            time.sleep(0.01)
        self.fail(f"{name} was not sent")

    def was_sent(self, name, within=1.0):
        end = time.monotonic() + within
        while time.monotonic() < end:
            if any(c == name for _p, c in self.sent):
                return True
            time.sleep(0.01)
        return False

    def failing_but_pause_over(self):
        with gh._lock:
            gh._failures, gh._until, gh._last_failure, gh._kind = 2, 0.0, time.monotonic() - 40, "timeout"


class Abandoned(Own):
    def test_a_picture_nobody_waits_for_does_not_block_the_story(self):
        self.failing_but_pause_over()
        magic = self.holding("picture 33", scope="magic:m:session-1", end=LATE)
        page = self.ask("page 34", "ahead", scope="story:s:session-2")
        self.assertFalse(self.was_sent("page 34", 0.4))  # still wanted: one request at a time in an outage
        gl.cancel_waiting("magic:m:session-1")
        self.assertTrue(self.was_sent("page 34"))
        page.thread.join(5); self.assertTrue(page.out["ok"])
        magic.go.set(); magic.thread.join(5)
        self.assertEqual(magic.out["error"], "timeout")
        self.assertEqual(gh.failures(), 0)               # sent before page 34's answer: old news
        self.assertTrue(self.answer("page 35", "ahead")["ok"])

    def test_leaving_again_and_again_never_piles_up_requests(self):
        self.failing_but_pause_over()
        first = self.holding("one", scope="magic:a")
        gl.cancel_waiting("magic:a")
        second = self.holding("two", scope="magic:b")
        gl.cancel_waiting("magic:b")
        third = self.ask("three", scope="magic:c")
        self.assertFalse(self.was_sent("three", 0.5))    # one abandoned request is overlooked, not two
        first.go.set(); self.assertTrue(self.was_sent("three"))
        second.go.set()
        for r in (first, second, third):
            r.thread.join(5)

    def test_after_a_rate_limit_answer_everything_counts(self):
        gl.note_outcome(rate_limited=True); self.addCleanup(setattr, gl, "_limited_until_successes", 0)
        a = self.holding("a", scope="magic:a"); gl.cancel_waiting("magic:a")
        b = self.ask("b", scope="story:b")
        self.assertFalse(self.was_sent("b", 0.4))
        a.go.set(); b.thread.join(5); self.assertTrue(b.out["ok"])

    def test_its_read_ahead_does_not_block_the_next_readers(self):
        a = self.holding("group", "ahead", scope="magic:a")
        go = threading.Event(); self.plan.insert(0, lambda: go.wait(10))
        b = self.ask("next page", "ahead", scope="story:b")
        self.addCleanup(lambda: (go.set(), b.thread.join(5)))
        self.assertFalse(self.was_sent("next page", 0.3))
        gl.cancel_waiting("magic:a")
        self.assertTrue(self.was_sent("next page"))
        self.assertTrue(gl._room(False)); self.assertFalse(gl._room(True))  # a place is left for a waited page
        go.set(); a.go.set(); a.thread.join(5); b.thread.join(5)

    def test_the_answer_is_still_delivered_and_counted_once(self):
        before = {k: today(k) for k in ("requests", "failed", "abandoned")}
        a = self.holding("a", scope="magic:a"); gl.cancel_waiting("magic:a")
        a.go.set(); a.thread.join(5)
        self.assertTrue(a.out["ok"])                     # the caller saves it as always
        self.assertEqual({k: today(k) - v for k, v in before.items()}, {"requests": 1, "failed": 0, "abandoned": 1})
        self.assertTrue(api_usage.recent_attempts()[-1]["abandoned"])
        self.answer("b"); self.assertNotIn("abandoned", api_usage.recent_attempts()[-1])

    def test_coming_back_makes_it_wanted_again(self):
        a = self.holding("a", scope="magic:a"); gl.cancel_waiting("magic:a")
        self.assertEqual(gl.gate_status()["abandoned"], 1)
        self.answer("b", scope="magic:a")
        self.assertEqual(gl.gate_status()["abandoned"], 0)
        a.go.set(); a.thread.join(5)

    def test_other_readers_are_not_touched(self):
        a = self.holding("a", scope="magic:m:session-a")
        gl.cancel_waiting("magic:m:session-b"); gl.cancel_waiting("magic:m"); gl.cancel_waiting("story:m:session-a")
        self.assertEqual(gl.gate_status()["abandoned"], 0)
        a.go.set(); a.thread.join(5)


class OldNews(Own):
    def test_a_late_failure_after_a_newer_answer_is_no_outage(self):
        for bad in (LATE, BUSY, transport("ReadError")):
            old = self.holding("old", "ahead", end=bad)
            self.assertTrue(self.answer("new")["ok"]); time.sleep(0.02)
            old.go.set(); old.thread.join(5)
            self.assertEqual((gh.failures(), gl.slots(), gh.remaining()), (0, gl.SLOTS_NORMAL, 0.0), bad)
            self.assertFalse(old.out["ok"]); self.assertNotIn("not_sent", old.out)
            self.assertGreater(old.out["retry_after_s"], 0)  # that page still waits before it is asked again
            self.sent.clear()

    def test_real_trouble_is_still_noticed(self):
        self.assertTrue(self.answer("good")["ok"]); time.sleep(0.02)
        self.plan = [RuntimeError(LATE)]
        self.answer("after it")
        self.assertTrue(gh.in_outage()); self.assertEqual(gh.status()["kind"], "timeout")
        self.assertEqual(gl.slots(), gl.SLOTS_LIMITED)

    def test_the_quick_repeat_of_an_old_failure_keeps_its_pause(self):
        with mock.patch.object(gh, "DELAYS", (0.6,)):
            old = self.holding("old", end=BUSY)
            self.answer("new"); time.sleep(0.02)
            t = time.monotonic(); old.go.set(); old.thread.join(5)
        self.assertTrue(old.out["ok"]); self.assertGreaterEqual(time.monotonic() - t, 0.5)
        self.assertEqual([c for _p, c in self.sent].count("old"), 2)

    def test_a_rate_limit_answer_always_counts(self):
        self.addCleanup(setattr, gl, "_limited_until_successes", 0)
        old = self.holding("old", "ahead", end="429 RESOURCE_EXHAUSTED quota")
        self.answer("new"); old.go.set(); old.thread.join(5)
        self.assertEqual(gl.slots(), gl.SLOTS_LIMITED)


class NotSentYet(Own):
    def test_held_back_is_never_called_a_failure_of_this_page(self):
        with mock.patch.object(gh, "DELAYS", (30.0,)):
            gh.note_failure("timeout")
            before = today("requests"), today("failed")
            r = self.answer("page 34", "ahead")
        self.assertEqual((r["not_sent"], r["error"], self.sent), (True, "timeout", []))
        self.assertIn("has not been sent", r["message"]); self.assertIn("earlier request", r["message"])
        self.assertNotIn("Google may", r["solution"])
        self.assertEqual((today("requests"), today("failed")), before)

    def test_a_real_timeout_is_still_reported_as_one(self):
        self.plan = [RuntimeError(LATE)]
        r = self.answer("page")
        self.assertNotIn("not_sent", r); self.assertEqual(r["title"], "Gemini did not answer in time")

    def test_a_full_queue_hands_read_ahead_back_and_never_exceeds_the_total(self):
        running = [self.holding(f"r{i}", scope=f"magic:{i}") for i in range(gl.SLOTS_NORMAL)]
        with mock.patch.object(gl, "request_timeout_s", return_value=-29.7):  # waits at most 0.3 s
            a, n = self.answer("ahead", "ahead"), self.answer("now")
        for r in (a, n):
            self.assertTrue(r["not_sent"]); self.assertIn("still running", r["message"])
            self.assertGreaterEqual(r["retry_after_s"], gl.QUEUE_AGAIN_S)
        self.assertEqual(len(self.sent), gl.SLOTS_NORMAL)
        for r in running:
            r.go.set(); r.thread.join(5)

    def test_the_readers_are_told(self):
        """Story, Magic and Books pass it on."""
        from backend import book_translation as bt, magic_paste as mp
        import inspect
        for mod, name in ((ss.StoryService, "_generate_chapter_narration_locked"), (mp, "_narrate_image"),
                          (mp, "prepare_text"), (bt, "_ask")):
            self.assertIn("not_sent", inspect.getsource(getattr(mod, name)), name)


class Counts(Own):
    def test_running_requests_are_counted_apart(self):
        c = TestClient(app)
        a = self.holding("a"); t = c.get("/api/ai/gemini/quota-status").json()["today"]
        self.assertEqual(t["running"], 1); n = t["requests"]
        a.go.set(); a.thread.join(5)
        t = c.get("/api/ai/gemini/quota-status").json()["today"]
        self.assertEqual((t["running"], t["requests"]), (0, n + 1))
        for k in ("timeouts", "abandoned", "cancelled", "held_busy", "retries", "failed"):
            self.assertIn(k, t)

    def test_magic_and_books_stop_only_their_own_session(self):
        c = TestClient(app)
        for kind in ("magic", "book", "story"):
            name = gl.reader_scope(kind, "x", "session-0001")
            r = c.post("/api/ai/gemini/cancel-waiting", json={"kind": kind, "id": "x", "session": "session-0001"})
            self.assertEqual((r.status_code, gl._epochs.get(name)), (200, 1), kind)
            self.assertNotIn(f"{kind}:x", gl._epochs)
        self.assertEqual(c.post("/api/ai/gemini/cancel-waiting", json={"kind": "other", "id": "x"}).status_code, 422)


class SlowGemini(Own):
    def test_every_mode_ends_with_slow_answers_failures_and_stops(self):
        """1 s = 1/200 s here: answers after 1, 10, 30, 60 or 120 "seconds", some
        busy or too late, from four readers that also stop and start."""
        rnd = random.Random(27); lock = threading.Lock(); now = [0]; most = [0]

        def slow(client, *, model, contents, config_fields=None):
            with lock:
                now[0] += 1; most[0] = max(most[0], now[0]); self.sent.append((gl.PRIORITY.get(), contents))
                d, bad = rnd.choice((1, 10, 30, 60, 120)), rnd.random()
            time.sleep(d / 200)
            with lock:
                now[0] -= 1
            if bad < 0.15:
                raise RuntimeError(BUSY)
            if d == 120 or bad < 0.2:
                raise RuntimeError(LATE)
            return mock.Mock(text="ok", usage_metadata=None)

        with mock.patch.object(gl, "_send_now", side_effect=slow), mock.patch.object(gh, "DELAYS", (0.02, 0.05, 0.1)), \
                mock.patch.object(gl, "AHEAD_QUIET_S", 0.05), mock.patch.object(gh, "GIVE_UP_AFTER", 99):
            jobs, start = [], time.monotonic()
            for i in range(60):
                who = ("magic", "story", "book", "magic2")[i % 4]
                jobs.append(self.ask(f"{who} {i}", "ahead" if i % 3 else "now", f"{who}:x:session-{i // 12:04d}"))
                if i % 12 == 11:
                    gl.cancel_waiting(f"magic:x:session-{i // 12:04d}")
                time.sleep(0.01)
            for j in jobs:
                j.thread.join(max(0.1, 40 - (time.monotonic() - start)))
        self.assertFalse([j for j in jobs if j.thread.is_alive()], "a request never ended")
        self.assertLessEqual(most[0], gl.SLOTS_NORMAL)
        self.assertEqual((gl._active, gl._active_ahead, gl._waiting_now, gl._running), (0, 0, 0, []))
        self.assertTrue(all(j.out for j in jobs))
        good = [j for j in jobs if j.out.get("ok")]
        self.assertGreater(len(good), 5)


if __name__ == "__main__":
    unittest.main()
