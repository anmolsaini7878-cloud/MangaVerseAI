"""The page someone waits for goes first, and read-ahead never costs it time (23 Dec).

The owner's 23 Dec, 14:15:46: Play on picture 33 while Gemini was failing. The
read-ahead for picture 34 reached the queue 71 ms earlier, took the only slot, got
a 503, and its failure made picture 33 wait 101 s without ever being sent. At
14:14:33 the read-ahead's 503 had already blocked picture 33's own quick repeat.

Stand-in Gemini only; the real endpoints, gate, retry controller and accounting."""
import asyncio
import random
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

import tests._testenv  # noqa: F401
from backend import api_usage, book_translation as bt, gemini_health as gh, gemini_limits as gl, magic_paste as mp, main as mm, pacing, story_service as ss

BUSY = ("503 UNAVAILABLE. {'error': {'code': 503, 'message': 'This model is currently experiencing high demand. "
        "Spikes in demand are usually temporary. Please try again later.', 'status': 'UNAVAILABLE'}}")
LATE = "504 DEADLINE_EXCEEDED. Deadline expired before operation could complete."
SID = "e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5e5"


class Readers(unittest.TestCase):
    """Requests enter through the endpoints; the local work before a request
    (reading the picture's text) takes ``prep`` seconds."""

    def setUp(self):
        gh.reset(); pacing.reset(); gl._epochs.clear(); gl._limited_until_successes = 0
        self.t0 = time.monotonic(); self.sent = []; self.answers = {}; self.threads = []; self.now = self.most = 0
        self.google_s = 0.05; self.lock = threading.Lock(); self.prep = {}
        self.client = TestClient(mm.app)

        async def story(**k):
            return await asyncio.to_thread(self.work, f"story {k['start_page']}")
        for p in (mock.patch.object(gl, "_send_now", side_effect=self.google), mock.patch.object(pacing, "delay", return_value=0.0),
                  mock.patch.object(mp, "_app_origin"), mock.patch.object(ss.gemini_quota, "note_overloaded"),
                  mock.patch.object(ss.gemini_quota, "note_failure", return_value=None), mock.patch.object(ss.gemini_quota, "note_success"),
                  mock.patch.object(mm.library_service, "get", return_value=object()), mock.patch.object(mm, "_total_page_count", return_value=99),
                  mock.patch.object(mm, "_ocr_if_missing"), mock.patch.object(mm, "_ocr_ahead"),
                  mock.patch.object(mm.story_service, "generate_chapter_narration", side_effect=story),
                  mock.patch.object(mp, "narrate_image", side_effect=lambda sid, bid, *a: self.work(bid)),
                  mock.patch.object(bt, "translate_section", side_effect=lambda book, i, *a, **k: self.work(f"section {i}"))):
            p.start(); self.addCleanup(p.stop)
        self.addCleanup(gh.reset)
        self.addCleanup(ss.narration_log._failed.clear)  # noqa: SLF001 - each test counts its own tries
        self.addCleanup(lambda: getattr(gl, "_asks_again", {}).clear())
        self.addCleanup(lambda: self.assertEqual((gl._active, gl._waiting_now, gl._running, getattr(gl, "_asking", [])), (0, 0, [], [])))
        self.addCleanup(lambda: [t.join(10) for t in self.threads])

    def google(self, client, *, model, contents, config_fields=None):
        with self.lock:
            self.sent.append(contents); self.now += 1; self.most = max(self.most, self.now)
            a = self.answers.get(contents, "ok"); a = a.pop(0) if isinstance(a, list) and a else ("ok" if a == [] else a)
        try:
            if callable(a):
                a = a()
            else:
                time.sleep(self.google_s)
        finally:
            with self.lock:
                self.now -= 1
        if a != "ok":
            raise RuntimeError(a)
        return SimpleNamespace(text="ok", usage_metadata=None)

    def work(self, name):
        time.sleep(self.prep.get(name, 0.0))
        r = ss._gemini_call_with_retry(lambda: gl.generate_content(None, model="m", contents=name).text, op="t", model="m")
        return r if r.get("ok") else {**r, "error_code": r.get("error")}

    def ask(self, name, priority="now", session="session-0001"):
        """As the browser does it; ``.out`` is the reply."""
        kind, _, n = name.partition(" ")
        url, body = {
            "story": ("/api/story/ai/narrate/book-1", {"lang": "hi", "start_page": int(n or 0), "end_page": int(n or 0)}),
            "section": (f"/api/books/{'b' * 32}/chapters/{n}/translate", {"target": "hi"}),
        }.get(kind, (f"/api/magic/sessions/{SID}/blocks/{name}/narration", {"lang": "hi", "ai": True}))
        r = SimpleNamespace(out=None)

        def run():
            r.out = self.client.post(url, json={**body, "priority": priority, "session": session}).json()
        r.thread = threading.Thread(target=run); self.threads.append(r.thread); r.thread.start()
        return r

    def done(self, *rs):
        for r in rs:
            r.thread.join(20); self.assertFalse(r.thread.is_alive(), "a request must always end")
        return [r.out for r in rs]

    def stop(self, kind="magic", item=SID, session="session-0001"):
        self.assertEqual(self.client.post("/api/ai/gemini/cancel-waiting", json={"kind": kind, "id": item, "session": session}).status_code, 200)

    def until(self, what, s=5.0):
        end = time.monotonic() + s
        while not what() and time.monotonic() < end:
            time.sleep(0.005)
        self.assertTrue(what())

    def failing(self, n=3, ago=57.0, kind="service_unavailable"):
        """Gemini has failed n times; the pause is over (as at 14:15:46)."""
        with gh._lock:
            gh._failures, gh._until, gh._last_failure, gh._kind = n, time.monotonic() - 0.1, time.monotonic() - ago, kind


class OwnersPlay(Readers):
    def test_14_15_46_play_on_picture_33(self):
        """Log: picture 33 (b1-40) arrives at .114 and reaches the queue at .327;
        picture 34 (b1-41) arrives at .164 and reaches it at .256."""
        self.failing(3, ago=57.0)
        self.prep = {"b1-40": 0.213, "b1-41": 0.092}
        self.answers = {"b1-41": BUSY}               # what Google said to picture 34; 33 is never refused here
        p33 = self.ask("b1-40", "user"); time.sleep(0.05); p34 = self.ask("b1-41", "ahead")
        r33, r34 = self.done(p33, p34)
        self.assertEqual(self.sent[:1], ["b1-40"], f"sent first: {self.sent}; picture 33 got {r33}")
        self.assertTrue(r33["ok"])

    def test_14_14_33_read_ahead_does_not_block_the_quick_repeat(self):
        """Log: 33 got a 503 at 28.451 and would repeat 4.6 s later; 34's 503 at
        30.202 made that repeat wait 12.5 s more, so it was handed back."""
        with mock.patch.object(gh, "DELAYS", (0.4, 15.0, 45.0, 90.0)):
            self.answers = {"b1-40": [BUSY], "b1-41": lambda: time.sleep(0.2) or BUSY}
            self.google_s = 0.1
            r33, r34 = self.done(self.ask("b1-40", "now"), self.ask("b1-41", "ahead"))
        self.assertTrue(r33["ok"], f"picture 33 got {r33}")
        self.assertEqual(self.sent.count("b1-40"), 2)
        self.assertFalse(r34["ok"])


class Order(Readers):
    def test_the_read_ahead_arrives_first(self):
        """Two connections: the later request can arrive earlier."""
        self.failing()
        p34 = self.ask("b1-41", "ahead"); time.sleep(0.15); p33 = self.ask("b1-40", "user")
        r34, r33 = self.done(p34, p33)
        self.assertEqual(self.sent, ["b1-40"]); self.assertTrue(r33["ok"]); self.assertTrue(r34["not_sent"])

    def test_between_two_tries_the_place_is_kept(self):
        """Picture 33 was told to wait; the read-ahead may not use the moment the
        pause ends."""
        with mock.patch.object(gh, "DELAYS", (0.3, 0.3)), mock.patch.object(gl, "AHEAD_QUIET_S", 0.0), mock.patch.object(gl, "YIELD_S", 0.05, create=True):
            self.failing(2)
            self.answers = {"b1-40": [BUSY]}
            r33, = self.done(self.ask("b1-40")); self.assertFalse(r33["ok"]); self.assertGreater(r33["retry_after_s"], 0)
            time.sleep(0.5)
            r34, = self.done(self.ask("b1-41", "ahead")); self.assertTrue(r34["not_sent"]); self.assertEqual(self.sent, ["b1-40"])
            self.assertTrue(self.done(self.ask("b1-40"))[0]["ok"])
            self.assertTrue(self.done(self.ask("b1-41", "ahead"))[0]["ok"])  # answered: read-ahead goes on

    def test_a_reader_that_vanished_does_not_stop_read_ahead_for_ever(self):
        with mock.patch.object(gh, "DELAYS", (0.05, 0.05)), mock.patch.object(gl, "AHEAD_QUIET_S", 0.0), \
                mock.patch.object(gl, "ASKS_AGAIN_GRACE_S", 0.1, create=True), mock.patch.object(gl, "YIELD_S", 0.05, create=True):
            self.failing(2); self.answers = {"b1-40": [BUSY]}
            r, = self.done(self.ask("b1-40")); time.sleep(r["retry_after_s"] + 0.3)
            self.assertTrue(self.done(self.ask("b1-41", "ahead"))[0]["ok"])

    def test_while_gemini_works_read_ahead_still_runs_beside_it(self):
        self.google_s = 0.4; self.prep = {"b1-40": 0.15}
        p33 = self.ask("b1-40", "user"); time.sleep(0.03); p34 = self.ask("b1-41", "ahead")
        self.until(lambda: self.now == 2); self.assertEqual(self.sent, ["b1-40", "b1-41"])
        self.assertTrue(all(r["ok"] for r in self.done(p33, p34)))

    def test_waiting_for_the_very_same_picture_is_no_deadlock(self):
        """Narration reaches the picture its read-ahead is about to ask for: both
        need that picture's lock (backend/magic_paste)."""
        for failing in (False, True):
            gh.reset(); self.sent.clear(); lock = threading.Lock(); real = self.work
            if failing:
                self.failing()

            def work(name):
                with lock:
                    return real(name)
            with mock.patch.object(self, "work", side_effect=work):
                t = time.monotonic(); p = self.ask("b1-41", "ahead"); time.sleep(0.05); q = self.ask("b1-41")
                self.assertTrue(self.done(p, q)[1]["ok"])
            self.assertLess(time.monotonic() - t, 2.0)


class Apart(Readers):
    def test_failed_read_ahead_never_delays_the_waited_page(self):
        """However often read-ahead fails and however: the page someone waits for
        is sent at once, and nothing says that it is unavailable."""
        for bad in (BUSY, LATE):
            with self.subTest(bad[:3]):
                gh.reset(); self.sent.clear()
                for i in range(6):
                    gh.note_failure("timeout" if bad is LATE else "service_unavailable", ahead=True)
                self.assertEqual((gh.failures(), gh.remaining(), gl.slots()), (0, 0.0, gl.SLOTS_NORMAL))
                self.assertFalse(gh.status()["failing"]); self.assertGreater(gh.remaining(ahead=True), 60)
                r34, = self.done(self.ask("b1-41", "ahead")); self.assertTrue(r34["not_sent"])
                t = time.monotonic(); r33, = self.done(self.ask("b1-40"))
                self.assertTrue(r33["ok"]); self.assertLess(time.monotonic() - t, 1.0); self.assertEqual(self.sent, ["b1-40"])

    def test_known_outage_costs_no_quick_repeat(self):
        """Read-ahead found out that Gemini is down: the waited page asks once and
        hands back its own short pause, as before."""
        self.answers = {"b1-40": BUSY}
        for _ in range(2):
            gh.note_failure("service_unavailable", ahead=True)
        r, = self.done(self.ask("b1-40"))
        self.assertEqual(self.sent, ["b1-40"]); self.assertLessEqual(r["retry_after_s"], 4 * 1.3 + 0.1)

    def test_read_ahead_itself_still_backs_off(self):
        """Its own pauses are as long as before, and its failures are not repeated."""
        with mock.patch.object(gh.random, "random", return_value=0.0):
            got = [round(gh.note_failure("service_unavailable", ahead=True)) for _ in range(5)]
        self.assertEqual(got, [4, 15, 45, 90, 240])
        gh.reset(); self.answers = {"b1-41": BUSY}
        self.done(self.ask("b1-41", "ahead")); self.assertEqual(self.sent, ["b1-41"])  # one request, no quick repeat

    def test_a_failure_of_the_waited_page_holds_read_ahead_back_too(self):
        gh.note_failure("service_unavailable")
        self.assertGreater(gh.remaining(ahead=True), 3)
        self.assertTrue(self.done(self.ask("b1-41", "ahead"))[0]["not_sent"]); self.assertEqual(self.sent, [])

    def test_repeated_503_keeps_the_retry_limits(self):
        """The waited page: one quick repeat at the start of trouble, then single
        requests; its pauses grow; read-ahead adds no request and no pause."""
        self.answers = {"b1-40": BUSY, "b1-41": BUSY}; waits = []
        with mock.patch.object(gh, "DELAYS", (0.1, 0.2, 0.4, 0.8, 1.6)), mock.patch.object(gl, "SHORT_WAIT_S", 0.15), \
                mock.patch.object(gh.random, "random", return_value=0.0):
            for n in range(4):
                p33, p34 = self.ask("b1-40"), self.ask("b1-41", "ahead")
                r33, r34 = self.done(p33, p34); self.assertFalse(r33["ok"])
                if n >= 2:  # 2 + 1 + 1 requests: the owner's limit of 24 Dec
                    self.assertEqual((r33["error"], bool(r33.get("not_sent"))), ("tries_used", n == 3)); continue
                self.assertFalse(r33.get("not_sent"))
                waits.append(r33["retry_after_s"]); time.sleep(r33["retry_after_s"] + 0.02)
        self.assertEqual(self.sent.count("b1-40"), 4); self.assertLessEqual(self.sent.count("b1-41"), 1)
        self.assertEqual(waits, sorted(waits))

    def test_a_good_answer_ends_both(self):
        gh.note_failure("timeout"); gh.note_failure("timeout", ahead=True); gh.note_success()
        self.assertEqual((gh.failures(ahead=True), gh.remaining(ahead=True), gh.kind(True)), (0, 0.0, None))

    def test_an_old_read_ahead_failure_is_old_news(self):
        t = time.monotonic(); time.sleep(0.04); gh.note_success()
        gh.note_failure("timeout", sent_at=t, ahead=True); self.assertEqual(gh.failures(ahead=True), 0)


class StopAndPlay(Readers):
    def test_play_again_goes_first_and_the_stopped_one_is_forgotten(self):
        self.failing(1); self.answers = {"b1-40": [BUSY]}
        self.done(self.ask("b1-40", "user")); self.stop()
        self.failing(3); self.prep = {"b1-40": 0.2}; self.sent.clear()
        p33 = self.ask("b1-40", "user", "session-0002"); time.sleep(0.03); p34 = self.ask("b1-41", "ahead", "session-0002")
        r33, r34 = self.done(p33, p34)
        self.assertTrue(r33["ok"]); self.assertEqual(self.sent, ["b1-40"]); self.assertTrue(r34["not_sent"])

    def test_stop_while_it_is_on_its_way_leaves_nothing_behind(self):
        """Its late 503 may not keep the place of a reader who has gone."""
        self.failing(1); self.answers = {"b1-40": lambda: time.sleep(0.3) or BUSY}
        p = self.ask("b1-40", "user"); self.until(lambda: self.now == 1); self.stop(); self.done(p)
        self.assertFalse(gl._asks_again)

    def test_quick_clicks_send_no_storm(self):
        self.answers = {"b1-40": BUSY}
        for i in range(6):
            self.done(self.ask("b1-40", "user", f"session-{i:04d}")); self.stop(session=f"session-{i:04d}")
        self.assertLessEqual(len(self.sent), 2)


class Switching(Readers):
    def test_each_reader_goes_before_every_other_readers_read_ahead(self):
        waited = {"magic": "b1-40", "story": "story 7", "book": "section 3"}
        ahead = ["b1-41", "story 8", "section 4"]
        for kind, name in waited.items():
            with self.subTest(kind):
                gh.reset(); getattr(gl, "_asks_again", {}).clear(); self.failing(3); self.sent.clear(); self.prep = {name: 0.2}
                p = self.ask(name, "user", "session-0009"); time.sleep(0.02)
                others = self.done(*[self.ask(a, "ahead", f"session-{i:04d}") for i, a in enumerate(ahead)])
                self.assertTrue(self.done(p)[0]["ok"]); self.assertEqual(self.sent, [name])
                self.assertTrue(all(r["not_sent"] and r["retry_after_s"] > 0 for r in others), others)

    def test_magic_left_for_the_story_left_for_a_book(self):
        """Failures in one reader; the next reader's page goes at once, first."""
        self.answers = {"b1-41": BUSY, "story 8": BUSY}
        self.done(self.ask("b1-41", "ahead")); self.stop()
        r, = self.done(self.ask("story 7", "user", "session-0002")); self.assertTrue(r["ok"])
        self.done(self.ask("story 8", "ahead", "session-0002")); self.stop("story", "book-1", "session-0002")
        self.assertTrue(self.done(self.ask("section 3", "user", "session-0003"))[0]["ok"])
        self.assertEqual([x for x in self.sent if x in ("story 7", "section 3")], ["story 7", "section 3"])


class Races(Readers):
    def test_random_arrivals_never_let_read_ahead_go_first(self):
        """100 rounds: random local work, random arrival (the read-ahead up to
        0.03 s earlier), three readers, Gemini failing."""
        rnd = random.Random(28); wrong = []
        with mock.patch.object(gl, "YIELD_S", 0.12, create=True):
            for i in range(100):
                gh.reset(); getattr(gl, "_asks_again", {}).clear(); self.failing(rnd.choice((1, 3, 4))); self.sent.clear(); self.google_s = 0.005
                w = rnd.choice(("b1-40", "story 7", "section 3")); a = rnd.choice(("b1-41", "story 8", "section 4"))
                self.prep = {w: rnd.random() * 0.04, a: rnd.random() * 0.02}
                jobs = [(0.03 * rnd.random(), w, "user"), (0.03 * rnd.random(), a, "ahead")]
                rs = []; t = 0.0
                for d, name, pri in sorted(jobs):
                    time.sleep(max(0.0, d - t)); t = d; rs.append(self.ask(name, pri))
                self.done(*rs)
                if self.sent[:1] != [w]:
                    wrong.append((i, w, a, list(self.sent)))
        self.assertEqual(wrong, [])

    def test_mixed_load_ends_and_keeps_the_limits(self):
        rnd = random.Random(29); early = []

        def google(name):
            def go():
                if name.startswith("A") and gh.failures(ahead=True) and gl._someone_waits():
                    early.append(name)
                time.sleep(rnd.choice((0.005, 0.02, 0.05))); x = rnd.random()
                return BUSY if x < 0.35 else LATE if x < 0.45 else "ok"
            return go
        names = [f"{'A' if i % 3 else 'W'}{i}" for i in range(60)]; self.answers = {n: google(n) for n in names}
        with mock.patch.object(gh, "DELAYS", (0.02, 0.05, 0.1)), mock.patch.object(gl, "AHEAD_QUIET_S", 0.05), \
                mock.patch.object(gl, "YIELD_S", 0.02, create=True), mock.patch.object(gl, "ASKS_AGAIN_GRACE_S", 0.05, create=True):
            rs = []
            for i, n in enumerate(names):
                rs.append(self.ask(n, "ahead" if n[0] == "A" else "now", f"session-{i // 10:04d}")); time.sleep(0.01)
                if i % 20 == 19:
                    self.stop(session=f"session-{i // 10:04d}")
            self.done(*rs)
        self.assertLessEqual(self.most, gl.SLOTS_NORMAL)
        self.assertLessEqual(len(early), 1, early)  # only one that had left just before the failure was known


if __name__ == "__main__":
    unittest.main()
