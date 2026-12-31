"""25 Dec: read-ahead asked for picture 2 while the listener's own request was
still choosing the pictures it takes along. That request then went out with one
picture: 13 requests instead of 11 for 78 pictures, and silence at picture 6."""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testenv  # noqa: E402,F401
import test_preparation as tp  # noqa: E402

from backend import gemini_limits, preparation  # noqa: E402
from backend import magic_paste as mp  # noqa: E402


@unittest.skipUnless(tp.tesseract_available(), "Tesseract not installed")
class FirstRequest(tp.Magic):
    for _n in [x for x in dir(tp.Magic) if x.startswith("test_")]:  # they run in test_preparation
        locals()[_n] = None

    def setUp(self):
        super().setUp()
        self.stack.enter_context(mock.patch.object(preparation, "START_GROUP", 4))

    def test_read_ahead_does_not_take_a_picture_from_it(self):
        self.chapter(self.eight())
        self.g.answers = [{"entries": [tp.entry(i + 1, t) for i, t in enumerate(self.WORDS[:4])]}]
        choosing, go_on, real = threading.Event(), threading.Event(), mp._group_followers  # noqa: SLF001

        def slow(*a, **k):
            choosing.set()
            go_on.wait(10)
            return real(*a, **k)

        out = {}

        def ask(i, priority):
            gemini_limits.set_priority(priority)
            out[i] = self.ask(i)

        with mock.patch.object(mp, "_group_followers", slow):
            t1 = threading.Thread(target=ask, args=(0, "user"))
            t1.start()
            self.assertTrue(choosing.wait(10))
            t2 = threading.Thread(target=ask, args=(1, "ahead"))
            t2.start()
            time.sleep(0.4)  # long enough to take picture 2, if it could
            go_on.set()
            t1.join(20)
            t2.join(20)
        self.assertEqual(len(self.g.sent), 1, "one request for the four pictures")
        self.assertEqual((out[0]["ok"], out[0]["group"]), (True, 4))
        self.assertTrue(out[1]["ok"] and out[1]["cached"], "picture 2 is answered by the first request")

    def test_the_wait_ends_by_itself(self):
        with preparation.Lane("magic:x"):
            t0 = time.monotonic()
            preparation.wait_until_planned("magic:x", 0.2)
            self.assertLess(time.monotonic() - t0, 2)
        preparation.wait_until_planned("magic:x")  # nothing runs: at once


if __name__ == "__main__":
    unittest.main()
