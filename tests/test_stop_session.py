"""Stop drops the unsent requests of ONE playback session (23 Dec).

Stand-in Gemini only; the real gate, retry controller and endpoints run."""
import threading
import time
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from tests.test_gemini_outage import BUSY, Base
from backend import gemini_health as gh, gemini_limits as gl
from backend.main import _reader_scope, app

A, B = "aaaaaaaa1", "bbbbbbbb2"


def stop(session=None, item="x", kind="story"):
    body = {"kind": kind, "id": item, **({"session": session} if session else {})}
    r = TestClient(app).post("/api/ai/gemini/cancel-waiting", json=body)
    assert r.status_code == 200, r.text


class StopSession(Base):
    def one_slot_taken(self):
        """A request on its way, so the next ones have to queue."""
        self.hold = threading.Event()
        gl.note_outcome(rate_limited=True)
        self.addCleanup(setattr, gl, "_limited_until_successes", 0)
        self.addCleanup(self.hold.set)
        self.plan = [lambda: self.hold.wait(8)]
        first = self.ask("on its way", scope=_reader_scope("story", "x", A)); time.sleep(0.1)
        return first

    def test_stop_drops_queued_requests_of_that_session_only(self):
        first = self.one_slot_taken()
        mine = self.ask("mine", "ahead", scope=_reader_scope("story", "x", A))
        same_book = self.ask("other window", scope=_reader_scope("story", "x", B))
        regenerate = self.ask("no session", scope=_reader_scope("story", "x", None))
        book = self.ask("book", scope="book:x"); time.sleep(0.15)
        stop(A)
        mine.thread.join(3)
        self.assertEqual(mine.out["error"], "cancelled")
        self.hold.set()
        for r in (first, same_book, regenerate, book):
            r.thread.join(5)
            self.assertTrue(r.out["ok"], r.out)  # the one already sent is kept as well
        self.assertEqual(sorted(c for _p, c in self.sent), ["book", "no session", "on its way", "other window"])

    def test_stop_ends_the_pause_before_a_repeat(self):
        with mock.patch.object(gh, "DELAYS", (6.0,)):
            self.plan = [RuntimeError(BUSY)]
            r = self.ask(scope=_reader_scope("story", "x", A)); time.sleep(0.2)
            stop(A); r.thread.join(3)
        self.assertEqual((r.out.get("error"), len(self.sent)), ("cancelled", 1))

    def test_playing_again_uses_a_new_session_and_is_sent(self):
        stop(A)
        self.assertTrue(self.answer("again", scope=_reader_scope("story", "x", B))["ok"])

    def test_another_window_waiting_for_the_same_request_still_gets_it(self):
        self.one_slot_taken()
        a = self.ask("same page", scope=_reader_scope("story", "x", A)); time.sleep(0.1)
        b = self.ask("same page", scope=_reader_scope("story", "x", B)); time.sleep(0.1)
        stop(A); a.thread.join(3); self.hold.set(); b.thread.join(5)
        self.assertEqual((a.out["error"], b.out.get("ok")), ("cancelled", True))
        self.assertEqual([c for _p, c in self.sent].count("same page"), 1)

    def test_many_stops_never_cancel_a_running_reader(self):
        gl.cancel_waiting("magic:reader")
        first = self.one_slot_taken()
        r = self.ask("magic", scope="magic:reader"); time.sleep(0.1)
        for i in range(400):
            gl.cancel_waiting(f"story:x:session{i:04d}")
        self.hold.set(); r.thread.join(5); first.thread.join(5)
        self.assertTrue(r.out["ok"])

    def test_a_bad_session_is_ignored(self):
        for bad in (None, "", "short", "x" * 65, "../../etc/pw", "a b c d e f"):
            self.assertEqual(_reader_scope("story", "x", bad), "story:x")
        self.assertEqual(_reader_scope("story", "x", A), f"story:x:{A}")


class NamesForgotten(unittest.TestCase):
    def test_only_the_oldest_name_is_forgotten(self):
        """Emptying the list made running requests look cancelled."""
        with mock.patch.dict(gl._epochs, {}, clear=True):
            for i in range(499):
                gl.cancel_waiting(f"n{i}")
            gl.cancel_waiting("magic:reader")
            tok = gl._scope.set(("magic:reader", 1))
            try:
                for i in range(3):
                    gl.cancel_waiting(f"later{i}")
                self.assertFalse(gl.cancelled())
                self.assertLessEqual(len(gl._epochs), 500)
            finally:
                gl._scope.reset(tok)


if __name__ == "__main__":
    unittest.main()
