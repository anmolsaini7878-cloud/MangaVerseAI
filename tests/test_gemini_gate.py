"""The shared Gemini gate (20 Dec, round 5): pictures/pages someone is
waiting for are served before read-ahead in every feature; a rate-limit
answer slows every feature; no wait is endless. Stand-in sender only."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import asyncio
import contextvars
import threading
import time
import unittest
from unittest import mock

from backend import gemini_limits as gl, pacing


class _Healthy:
    """Every test starts with no Gemini outage remembered from another one."""

    def run(self, result=None):
        from backend import gemini_health

        gemini_health.reset()
        return super().run(result)


class Gate(_Healthy, unittest.TestCase):
    def setUp(self):
        pacing.reset()
        gl._limited_until_successes = 0  # noqa: SLF001
        self.release = {}
        self.started = []
        self.threads = []
        self.lock = threading.Lock()

        def fake(client, *, model, contents, config_fields=None):
            with self.lock:
                self.started.append(contents)
            self.release.setdefault(contents, threading.Event()).wait(5)
            return contents

        self.p = [mock.patch.object(gl, "_send_now", side_effect=fake), mock.patch.object(pacing, "MIN", 0.0),
                  mock.patch.object(pacing, "_delay", 0.0)]
        for x in self.p:
            x.start()

    def tearDown(self):
        for ev in self.release.values():
            ev.set()
        # Its queued requests end here: one of them took a slot of the next test
        # (23 Dec), and a fourth request at once is refused now.
        for t in self.threads:
            t.join(5)
        for x in self.p:
            x.stop()

    def send(self, name, pri):
        def run():
            gl.set_priority(pri)
            gl._send(None, model="m", contents=name)  # noqa: SLF001
        t = threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True)
        self.release.setdefault(name, threading.Event())
        t.start()
        self.threads.append(t)
        return t

    def wait_started(self, name, s=2.0):
        end = time.monotonic() + s
        while time.monotonic() < end:
            if name in self.started:
                return True
            time.sleep(0.01)
        return False

    def test_read_ahead_leaves_a_slot_for_the_waited_page(self):
        self.send("ahead1", "ahead")
        self.assertTrue(self.wait_started("ahead1"))
        self.send("ahead2", "ahead")
        self.assertFalse(self.wait_started("ahead2", 0.4))  # never takes the last free slot
        self.send("now1", "now")
        self.assertTrue(self.wait_started("now1", 1.0))     # starts at once
        self.release["ahead1"].set()
        self.release["now1"].set()
        self.assertTrue(self.wait_started("ahead2"))        # read-ahead still happens

    def test_waiting_page_goes_before_queued_read_ahead(self):
        self.send("now1", "now"); self.send("now2", "now")
        self.assertTrue(self.wait_started("now1") and self.wait_started("now2"))
        self.send("aheadX", "ahead")
        time.sleep(0.1)
        self.send("now3", "now")
        time.sleep(0.1)
        self.release["now1"].set()
        self.assertTrue(self.wait_started("now3"))
        self.assertNotIn("aheadX", self.started)

    def test_in_an_outage_the_waited_page_is_next_but_does_not_overtake(self):
        """Round 22 (22 Dec): overtaking a read-ahead that is already running was
        measured on 70 simulated outages and not adopted: no faster first page,
        and 6 runs instead of 2 in which nothing could be read. The running
        request shows whether Gemini is back; then the waited page goes first."""
        from backend import gemini_health

        self.send("ahead1", "ahead")
        self.assertTrue(self.wait_started("ahead1"))
        with gemini_health._lock:  # noqa: SLF001 - a failure whose pause is over
            gemini_health._failures, gemini_health._last_failure = 1, time.monotonic() - 40  # noqa: SLF001
        self.send("ahead2", "ahead")
        self.send("now1", "now")
        self.assertFalse(self.wait_started("now1", 0.4))
        self.release["ahead1"].set()
        self.assertTrue(self.wait_started("now1"))
        self.assertNotIn("ahead2", self.started)
        self.assertEqual(self.started.count("ahead1"), 1)  # never cancelled or sent again

    def test_rate_limit_answer_narrows_to_one_slot_then_recovers(self):
        gl.note_outcome(rate_limited=True)
        self.assertEqual(gl.slots(), 1)
        for _ in range(gl.CALM_AFTER):
            gl.note_outcome(rate_limited=False)
        self.assertEqual(gl.slots(), gl.SLOTS_NORMAL)

    def test_spacing_after_rate_limit_applies_to_every_feature(self):
        for ev in ("a", "b"):
            self.release[ev] = threading.Event(); self.release[ev].set()
        with mock.patch.object(pacing, "_delay", 0.5):
            t = time.monotonic()
            self.send("a", "now").join(3); self.send("b", "now").join(3)
            self.assertGreaterEqual(time.monotonic() - t, 0.45)

    def test_no_endless_wait(self):
        with mock.patch.object(gl, "request_timeout_s", return_value=-29.7):  # wait limit 0.3 s
            self.send("x1", "now"); self.send("x2", "now")
            self.assertTrue(self.wait_started("x1") and self.wait_started("x2"))
            self.send("x3", "now")
            self.assertTrue(self.wait_started("x3", 2.0))  # sent after the bounded wait

    def test_priority_reaches_worker_thread(self):
        async def endpoint():
            gl.set_priority("ahead")
            return await asyncio.to_thread(gl.PRIORITY.get)
        self.assertEqual(asyncio.run(endpoint()), "ahead")
        self.assertEqual(gl.PRIORITY.get(), "now")  # never leaks into other requests
