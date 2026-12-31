"""Round 22 (22 Dec): the wait for a narration is shown and logged stage by
stage, and time in our own queue is never taken for time at Google.
Stand-in Gemini only; nothing is sent anywhere."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import contextvars
import json
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import api_usage, gemini_health, gemini_limits as gl, gemini_quota as gq, narration_log as nl, pacing
from backend import story_service as ss
from backend.main import app

MODEL = "gemini-3.6-flash"
BUSY = "503 UNAVAILABLE. {'error': {'code': 503, 'message': 'high demand', 'status': 'UNAVAILABLE'}}"


class Base(unittest.TestCase):
    def setUp(self):
        gemini_health.reset(); pacing.reset()
        gl._limited_until_successes = 0  # noqa: SLF001
        nl._live.clear(); nl._sent.clear()  # noqa: SLF001
        nl.TIMELINE_FILE.unlink(missing_ok=True)
        self.gates, self.sent = {}, []
        self.busy = {}

        def fake(client, *, model, contents, config_fields=None):
            self.sent.append(contents)
            self.gates.setdefault(contents, threading.Event()).wait(5)
            n = self.busy.get(contents, 0)
            if n:
                self.busy[contents] = n - 1
                raise RuntimeError(BUSY)
            return SimpleNamespace(text="{}")
        p = mock.patch.object(gl, "_send_now", side_effect=fake)
        p.start(); self.addCleanup(p.stop)
        self.addCleanup(lambda: [g.set() for g in self.gates.values()])

    def start(self, name, item, pri="now", hold=False, attempts=1):
        g = self.gates.setdefault(name, threading.Event())
        g.clear() if hold else g.set()
        out = {}

        def go():
            gl.set_priority(pri)
            with api_usage.feature("story_narration"), nl.work(item, clicked=pri == "user", priority=pri):
                out.update(ss._gemini_call_with_retry(  # noqa: SLF001
                    lambda: gl.generate_content(None, model=MODEL, contents=name), max_attempts=attempts, model=MODEL))
        t = threading.Thread(target=contextvars.Context().run, args=(go,), daemon=True)
        t.out = out
        t.start()
        return t

    def until(self, fn, s=3.0):
        end = time.monotonic() + s
        while time.monotonic() < end:
            if fn():
                return True
            time.sleep(0.01)
        return False

    def lines(self):
        return [json.loads(x) for x in nl.TIMELINE_FILE.read_text(encoding="utf-8").splitlines()]


class Stages(Base):
    ITEM = "magic:s1:b1-32"

    def test_gemini_is_only_named_once_the_request_has_left(self):
        with mock.patch.object(pacing, "_delay", 0.8), mock.patch.object(gl, "_last_start", time.monotonic()):
            t = self.start("p", self.ITEM, hold=True)
            self.assertTrue(self.until(lambda: nl.live(self.ITEM)["stage"] == "queued"))
            self.assertEqual((self.sent, nl.live(self.ITEM)["attempt"]), ([], 0))
            self.assertTrue(self.until(lambda: nl.live(self.ITEM)["stage"] == "gemini"))
        live = nl.live(self.ITEM)
        self.assertEqual(live["attempt"], 1)
        self.assertLess(live["seconds"], 0.5)  # the 0.8 s in the queue are not in it
        self.gates["p"].set(); t.join(5)
        self.assertEqual(nl.live(self.ITEM), {"stage": "none", "seconds": 0.0, "attempt": 0})

    def test_attempts_count_real_requests_until_there_is_an_answer(self):
        self.busy["p"] = 1
        self.start("p", self.ITEM).join(5)
        self.assertEqual(nl.attempts(self.ITEM), 1)
        gemini_health._until = time.monotonic() + 60  # noqa: SLF001
        self.start("p", self.ITEM).join(5)
        self.assertEqual((len(self.sent), nl.attempts(self.ITEM)), (1, 1))  # held back by the pause: not an attempt
        gemini_health.reset()
        self.start("p", self.ITEM).join(5)
        self.assertEqual(len(self.sent), 2)
        self.assertEqual(nl.attempts(self.ITEM), 0)  # answered

    def test_a_click_counts_from_one_again(self):
        nl._sent[self.ITEM] = (4, time.monotonic())  # noqa: SLF001
        t = self.start("p", self.ITEM, "user", hold=True)
        self.assertTrue(self.until(lambda: nl.live(self.ITEM)["stage"] == "gemini"))
        self.assertEqual(nl.live(self.ITEM)["attempt"], 1)
        self.gates["p"].set(); t.join(5)

    def test_pictures_read_in_one_request_share_its_stage(self):
        seen = {}

        def go():
            with nl.work("magic:s1:a"):
                nl.also(["magic:s1:b"]); nl.stage("gemini"); seen.update(nl.live("magic:s1:b"))
        contextvars.Context().run(go)
        self.assertEqual((seen["stage"], seen["attempt"]), ("gemini", 1))
        self.assertEqual(nl.live("magic:s1:b")["stage"], "none")

    def test_the_timeline_has_every_step_and_no_content(self):
        self.busy["secret prompt"] = 1
        with mock.patch.object(gemini_health, "DELAYS", (0.1,) * 7):
            self.start("secret prompt", self.ITEM, attempts=2).join(8)
        rows = [r for r in self.lines() if r.get("item") == self.ITEM]
        self.assertEqual([r["event"] for r in rows], ["prepare_start", "queued", "request_start", "request_end", "retry_wait",
                                                     "queued", "request_start", "request_end", "finished"])
        ends = [r for r in rows if r["event"] == "request_end"]
        self.assertEqual([(r["outcome"], r.get("http")) for r in ends], [("failed", 503), ("ok", None)])
        self.assertEqual([r["attempt"] for r in rows if r["event"] == "request_start"], [1, 2])
        self.assertEqual(len({r["id"] for r in ends}), 1)
        self.assertTrue(all("." in r["at"] for r in rows))  # milliseconds
        self.assertNotIn("secret", nl.TIMELINE_FILE.read_text(encoding="utf-8"))

    def test_a_log_that_cannot_be_written_never_stops_a_request(self):
        with mock.patch.object(nl, "TIMELINE_FILE", nl.TIMELINE_FILE.parent):  # a folder
            t = self.start("p", self.ITEM); t.join(5)
        self.assertTrue(t.out["ok"])


class QueueTimeIsNotGeminiTime(Base):
    def test_a_503_after_a_long_queue_is_a_warning(self):
        """14:51:00: queued before the last good answer, sent after it, 503."""
        gemini_health.note_failure("service_unavailable"); gemini_health._until = 0  # noqa: SLF001
        gemini_health._last_failure -= 60  # noqa: SLF001 - read-ahead may ask again
        now = self.start("now", "magic:s1:a", hold=True)
        self.assertTrue(self.until(lambda: "now" in self.sent))
        self.busy["ahead"] = 1
        ahead = self.start("ahead", "magic:s1:b", "ahead")
        time.sleep(0.4)
        self.assertNotIn("ahead", self.sent)
        self.gates["now"].set(); now.join(5); ahead.join(5)
        self.assertEqual(self.sent, ["now", "ahead"])
        self.assertEqual(gq.status(MODEL)["state"], "overloaded")
        row = api_usage.recent_attempts()[-1]
        self.assertGreaterEqual(row["wait_ms"], 300)

    def test_the_answer_counts_from_its_arrival_not_from_its_recording(self):
        """The next request leaves the queue between the two."""
        from datetime import datetime, timedelta, timezone

        arrived = datetime.now(timezone.utc) - timedelta(milliseconds=60)
        gq.note_success(MODEL, sent_at=arrived - timedelta(seconds=70), answered_at=arrived)
        self.assertFalse(gq.note_trouble("busy", MODEL, sent_at=arrived - timedelta(milliseconds=1)))
        self.assertTrue(gq.note_trouble("busy", MODEL, sent_at=arrived + timedelta(milliseconds=1)))
        # Recorded the other way round (the failure was quicker): the same result.
        gq.note_success(MODEL, sent_at=arrived - timedelta(seconds=70), answered_at=arrived)
        self.assertEqual(gq.status(MODEL)["state"], "overloaded")
        gq.note_success(MODEL, sent_at=arrived, answered_at=arrived + timedelta(milliseconds=30))
        self.assertEqual(gq.status(MODEL)["state"], "ok")  # a later answer ends it

    def test_two_moments_never_change_places(self):
        a = time.monotonic()
        for i in range(3000):  # converted at different times, the order and distance stay
            self.assertEqual(round((ss._sent_at(a + 0.001) - ss._sent_at(a)).total_seconds(), 4), 0.001)  # noqa: SLF001
        # The same clock step: the failure left the queue after the answer.
        at = ss._sent_at(a)  # noqa: SLF001
        gq.note_success(MODEL, sent_at=at, answered_at=at)
        self.assertTrue(gq.note_trouble("busy", MODEL, sent_at=at))
        gq.note_success(MODEL, sent_at=at, answered_at=at)
        self.assertEqual(gq.status(MODEL)["state"], "overloaded")

    def test_a_failure_really_sent_before_the_last_answer_stays_history(self):
        self.busy["old"] = 1
        old = self.start("old", "magic:s1:a", hold=True)
        self.assertTrue(self.until(lambda: "old" in self.sent))
        self.start("new", "magic:s1:b").join(5)
        self.gates["old"].set(); old.join(5)
        self.assertEqual(gq.status(MODEL)["state"], "ok")

    def test_the_average_time_leaves_the_queue_out(self):
        api_usage.USAGE_FILE.unlink(missing_ok=True)
        with mock.patch.object(pacing, "_delay", 0.6), mock.patch.object(gl, "_last_start", time.monotonic()):
            self.start("p", "magic:s1:a").join(5)
        row = next(r for r in api_usage.summary(1)["today"] if r["feature"] == "story_narration")
        self.assertGreaterEqual(row["ms"], 500)       # as before: the whole time
        self.assertGreaterEqual(row["queue_ms"], 500)
        self.assertLess(row["avg_ms"], 300)
        self.assertEqual((row["requests"], row["failed"]), (1, 0))


class Endpoints(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(app)
        nl.TIMELINE_FILE.unlink(missing_ok=True)

    def test_live_only_reads(self):
        r = self.c.get("/api/narration/live", params={"item": "story:abc:3"})
        self.assertEqual(r.json(), {"stage": "none", "seconds": 0.0, "attempt": 0})
        self.assertFalse(nl.TIMELINE_FILE.exists())
        self.assertEqual(self.c.get("/api/narration/live", params={"item": "../x"}).status_code, 422)

    def test_a_click_keeps_the_time_it_was_made(self):
        for ago_s, kept in ((2, True), (3600, False)):
            sent = time.time() - ago_s
            self.c.post("/api/narration/event", json={"event": "play_click", "item": "magic:s1:a", "at_ms": sent * 1000})
            from datetime import datetime

            at = datetime.fromisoformat(json.loads(nl.TIMELINE_FILE.read_text(encoding="utf-8").splitlines()[-1])["at"]).timestamp()
            self.assertEqual(abs(at - sent) < 0.01, kept)

    def test_a_stop_says_why(self):
        for ev, code in (("stopped", "sleep_timer"), ("paused", None), ("resumed", None), ("gave_up", "service_unavailable")):
            self.assertEqual(self.c.post("/api/narration/event", json={"event": ev, "item": "magic:s1:a", "code": code}).status_code, 200)
            row = json.loads(nl.TIMELINE_FILE.read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual((row["event"], row.get("code")), (ev, code))

    def test_browser_events_are_checked(self):
        nl.set_request("another-request")  # must not be taken for this event's
        self.addCleanup(nl.set_request, None)
        post = lambda b, **h: self.c.post("/api/narration/event", json=b, headers=h).status_code  # noqa: E731
        ok = {"event": "voice_start", "item": "magic:s1:b1-32", "seconds": 1.5}
        self.assertEqual(post(ok), 200)
        self.assertEqual(post(ok, origin="https://example.com"), 403)
        self.assertEqual(post({**ok, "event": "request_end"}), 422)  # only the backend may say this
        self.assertEqual(post({**ok, "item": "magic:s1:x\n{}"}), 422)
        rows = nl.TIMELINE_FILE.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(rows), 1)
        self.assertEqual({k: v for k, v in json.loads(rows[0]).items() if k != "at"},
                         {"event": "voice_start", "item": "magic:s1:b1-32", "source": "browser", "seconds": 1.5})


if __name__ == "__main__":
    unittest.main()
