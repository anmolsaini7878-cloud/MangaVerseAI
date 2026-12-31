"""Temporary Gemini trouble must be waited out, shared and bounded (22 Dec).

Stand-in Gemini only: nothing here can reach the network. Every case runs the
real gate, retry controller and usage accounting."""
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

import tests._testenv  # noqa: F401
from backend import api_usage, gemini_health as gh, gemini_limits as gl, pacing, story_service as ss

BUSY = ("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. "
        "Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}")


def read_timeout():
    try:
        import httpx2 as h
    except ImportError:
        import httpx as h
    return h.ReadTimeout("no answer")


def transport(name):
    try:
        import httpx2 as h
    except ImportError:
        import httpx as h
    return getattr(h, name)("[WinError 10054] An existing connection was forcibly closed by the remote host")


class Base(unittest.TestCase):
    def setUp(self):
        gh.reset(); pacing.reset()
        gl._limited_until_successes = 0
        self.plan, self.sent = [], []
        for p in (mock.patch.object(gh, "DELAYS", (0.05, 0.1, 0.2, 0.3)), mock.patch.object(pacing, "delay", return_value=0.0),
                  mock.patch.object(gl, "_send_now", side_effect=self.fake), mock.patch.object(ss.gemini_quota, "note_overloaded"),
                  mock.patch.object(ss.gemini_quota, "note_failure", return_value=None),
                  mock.patch.object(ss.gemini_quota, "note_success")):
            p.start(); self.addCleanup(p.stop)
        self.addCleanup(gh.reset)

    def fake(self, client, *, model, contents, config_fields=None):
        self.sent.append((gl.PRIORITY.get(), contents))
        step = self.plan.pop(0) if self.plan else "ok"
        if isinstance(step, BaseException):
            raise step
        if callable(step):
            step()
        return SimpleNamespace(text="ok", usage_metadata=None)

    def ask(self, text="x", priority="now", scope=None):
        out = {}

        def run():
            gl.set_priority(priority)
            if scope:
                gl.set_scope(scope)
            out.update(ss._gemini_call_with_retry(lambda: gl.generate_content(None, model="m", contents=text).text, op="t", model="m"))
        t = threading.Thread(target=run); t.start()
        out_t = SimpleNamespace(thread=t, out=out)
        return out_t

    def answer(self, *a, **k):
        r = self.ask(*a, **k); r.thread.join(20)
        self.assertFalse(r.thread.is_alive(), "a request must always end")
        return r.out


class Outage(Base):
    def test_first_request_503_then_ok(self):
        self.plan = [RuntimeError(BUSY)]
        self.assertTrue(self.answer()["ok"])
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(gh.failures(), 0)

    def test_exhaustion_is_bounded_and_says_when_to_ask_again(self):
        self.plan = [RuntimeError(BUSY)] * 50
        r = self.answer()
        self.assertEqual((r["ok"], r["error"], len(self.sent)), (False, "service_unavailable", 2))
        self.assertGreater(r["retry_after_s"], 0)
        # Still failing: every later round is one single probe.
        self.answer(); self.answer()
        self.assertEqual(len(self.sent), 4)

    def test_recovery_after_a_long_outage(self):
        self.plan = [RuntimeError(BUSY)] * 5
        tries = 0
        while not (r := self.answer())["ok"]:
            tries += 1
            self.assertLess(tries, 8)
        self.assertFalse(gh.status()["failing"])
        self.assertEqual(gl.slots(), gl.SLOTS_NORMAL)

    def test_pause_grows_with_jitter_and_respects_google(self):
        with mock.patch.object(gh, "DELAYS", (1.5, 3.0, 8.0, 12.0, 16.0, 20.0)):
            got = [gh.note_failure("service_unavailable") for _ in range(9)]
            for g, base in zip(got, (1.5, 3, 8, 12, 16, 20, 20, 20, 20)):
                self.assertTrue(base <= g <= base * 1.3 + 0.01, (g, base))
            self.assertGreaterEqual(gh.note_failure("service_unavailable", 90), 90)
        self.assertEqual(gh.provider_delay(RuntimeError("503 {'retryDelay': '21s'}")), 21.0)
        e = RuntimeError("503"); e.response = SimpleNamespace(headers={"retry-after": "12"})
        self.assertEqual(gh.provider_delay(e), 12.0)

    def test_read_ahead_sends_nothing_during_the_pause(self):
        with mock.patch.object(gh, "DELAYS", (30.0,)):
            gh.note_failure("service_unavailable")
            before = api_usage.recent_attempts()
            r = self.answer(priority="ahead")
        self.assertTrue(r["not_sent"]); self.assertEqual(self.sent, [])
        self.assertEqual(r["error"], "service_unavailable"); self.assertGreater(r["retry_after_s"], 20)
        self.assertEqual(api_usage.recent_attempts(), before, "a request that was not sent is not counted")

    def test_queued_read_ahead_is_dropped_when_the_outage_begins(self):
        """The owner's 11:13: a queued read-ahead was sent into the outage."""
        hold = threading.Event()

        def fail():
            hold.wait(5)
            raise RuntimeError(BUSY)
        gh.note_failure("service_unavailable")  # one slot from now on
        time.sleep(0.08)
        with mock.patch.object(gh, "DELAYS", (0.4,)):
            self.plan = [fail]
            now = self.ask("page")
            time.sleep(0.1)
            ahead = self.ask("later", "ahead")
            time.sleep(0.1)
            hold.set(); now.thread.join(5); ahead.thread.join(5)
        self.assertTrue(now.out["ok"])
        self.assertTrue(ahead.out["not_sent"])
        self.assertEqual([c for _p, c in self.sent], ["page", "page"])

    def test_no_request_storm_from_many_callers(self):
        with mock.patch.object(gh, "DELAYS", (0.05, 9.0)):
            self.plan = [RuntimeError(BUSY)] * 100
            self.answer()
            many = [self.ask(f"p{i}", "ahead") for i in range(20)]
            for r in many:
                r.thread.join(5)
        self.assertEqual(len(self.sent), 2)

    def test_read_timeout_is_not_repeated_here_but_can_be_asked_again(self):
        self.plan = [read_timeout()]
        r = self.answer()
        self.assertEqual((r["error"], len(self.sent)), ("timeout", 1))
        self.assertGreater(r["retry_after_s"], 0)
        self.assertTrue(self.answer()["ok"])

    def test_broken_connections_are_network_errors(self):
        self.plan = [transport("ConnectError")]  # never sent: repeated at once
        self.assertTrue(self.answer()["ok"])
        gh.reset(); self.sent.clear()
        for name in ("ReadError", "RemoteProtocolError"):
            self.plan = [transport(name)]
            r = self.answer()
            self.assertEqual(r["error"], "network_unavailable", name)
            self.assertIn("retry_after_s", r)
            gh.reset()
        self.assertEqual(len(self.sent), 2)

    def test_classification(self):
        for msg, code in ((BUSY, "service_unavailable"), ("500 INTERNAL. {'error': {'code': 500}}", "service_unavailable"),
                          ("502 Bad Gateway", "service_unavailable"), ("504 DEADLINE_EXCEEDED. {}", "timeout"),
                          ("400 INVALID_ARGUMENT. {}", "invalid_request"), ("API key not valid", "invalid_key"),
                          ("429 RESOURCE_EXHAUSTED quota", "quota_or_rate_limit")):
            self.assertEqual(ss._classify_gemini_error(msg)["error"], code, msg)

    def test_a_real_error_is_neither_repeated_nor_an_outage(self):
        self.plan = [RuntimeError("400 API key not valid")]
        r = self.answer()
        self.assertEqual((r["error"], len(self.sent), gh.failures()), ("invalid_key", 1, 0))


class Gate(Base):
    def test_read_ahead_runs_beside_the_page_being_read(self):
        hold = threading.Event()
        self.plan = [lambda: hold.wait(5)]
        now = self.ask("page"); time.sleep(0.1)
        self.assertTrue(self.answer("later", "ahead")["ok"])  # used to wait for "page" (31 s for the owner)
        self.assertTrue(now.thread.is_alive())
        hold.set(); now.thread.join(5)

    def test_leaving_drops_waiting_requests_only(self):
        hold = threading.Event()
        gl.note_outcome(rate_limited=True)  # one slot
        self.plan = [lambda: hold.wait(5)]
        sent = self.ask("sent", scope="magic:a"); time.sleep(0.1)
        waiting = self.ask("waiting", "ahead", scope="magic:a")
        other = self.ask("other", scope="magic:b"); time.sleep(0.1)
        gl.cancel_waiting("magic:a")
        waiting.thread.join(3)
        self.assertEqual(waiting.out["error"], "cancelled")
        hold.set(); sent.thread.join(5); other.thread.join(5)
        self.assertTrue(sent.out["ok"] and other.out["ok"])
        self.assertEqual([c for _p, c in self.sent], ["sent", "other"])
        self.assertTrue(self.answer("again", scope="magic:a")["ok"])  # coming back works
        gl._limited_until_successes = 0

    def test_leaving_ends_a_pause_between_retries(self):
        with mock.patch.object(gh, "DELAYS", (6.0,)):
            self.plan = [RuntimeError(BUSY)]
            r = self.ask(scope="story:x"); time.sleep(0.2)
            gl.cancel_waiting("story:x"); t = time.monotonic(); r.thread.join(5)
        self.assertLess(time.monotonic() - t, 1.5)
        self.assertEqual((r.out["error"], len(self.sent)), ("cancelled", 1))

    def test_accounting_adds_up(self):
        before = api_usage.summary(1)["today"]
        total = lambda rows, k: sum(int(x.get(k) or 0) for x in rows)
        self.plan = [RuntimeError(BUSY), "ok", read_timeout()]
        self.answer("a"); self.answer("b")
        after = api_usage.summary(1)["today"]
        d = {k: total(after, k) - total(before, k) for k in ("requests", "failed", "retries", "cache_hits")}
        self.assertEqual(d, {"requests": 3, "failed": 2, "retries": 1, "cache_hits": 0})

    def test_queue_time_is_logged_apart_from_gemini_time(self):
        hold = threading.Event()
        gl.note_outcome(rate_limited=True)
        self.plan = [lambda: hold.wait(5)]
        a = self.ask("a"); time.sleep(0.1); b = self.ask("b"); time.sleep(0.4)
        hold.set(); a.thread.join(5); b.thread.join(5)
        self.assertGreaterEqual(api_usage.recent_attempts()[-1]["wait_ms"], 300)
        gl._limited_until_successes = 0


if __name__ == "__main__":
    unittest.main()
