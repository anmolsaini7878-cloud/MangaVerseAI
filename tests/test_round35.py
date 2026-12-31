"""25 Dec, round 35: the group beside a running request never goes first, and a
page whose text was never recognised is recognised, not passed over as empty."""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testenv  # noqa: E402,F401

from backend import gemini_limits, main, preparation  # noqa: E402

BOOK = "story:order"


class WhoGoesFirst(unittest.TestCase):
    def units(self, *numbers):
        return [preparation.Unit(id=str(n), number=n, image=(b"", "image/png"), ocr_text="", scope_note="", mark=str(n),
                                 open=lambda: None, save=lambda res: None, free=lambda: None) for n in numbers]

    def run_two(self, slow_s):
        """The listener's pages 1-4 take ``slow_s`` to be looked at, pages 5-6 nothing."""
        sent = []

        def look(job):
            if job.units[0].number == 1:
                time.sleep(slow_s)

        def narrate(asked, on_picture=None):
            if asked[0]["number"] == 1:
                time.sleep(slow_s)  # the request itself takes longer to put together, too
            with gemini_limits._slot("test"):  # noqa: SLF001
                sent.append([a["number"] for a in asked])
            return {"error": "gemini_unavailable"}

        def go(numbers, beside, planned):
            gemini_limits.BESIDE.set(beside)
            with preparation.Lane(BOOK) as lane:
                lane.planned()
                planned.set()
                preparation.prepare(self.units(*numbers), book=BOOK, narrate=narrate, ocr_lang="", lane=lane)

        with mock.patch.object(preparation._Job, "look", look):  # noqa: SLF001
            a, b = threading.Event(), threading.Event()
            t1 = threading.Thread(target=go, args=((1, 2, 3, 4), False, a))
            t1.start()
            self.assertTrue(a.wait(5))
            t2 = threading.Thread(target=go, args=((5, 6), True, b))
            t2.start()
            t1.join(20)
            t2.join(20)
        preparation.wait_idle()
        return sent

    def test_the_group_beside_never_goes_before_the_pages_waited_for(self):
        self.assertEqual(self.run_two(0.6)[:2], [[1, 2, 3, 4], [5, 6]])

    def test_it_does_not_wait_longer_than_needed(self):
        t0 = time.monotonic()
        self.assertEqual(len(self.run_two(0.0)), 2)
        self.assertLess(time.monotonic() - t0, 3)
        self.assertEqual(preparation._lanes, {})  # noqa: SLF001

    def test_a_first_request_that_ends_without_asking_does_not_block_it(self):
        gone = preparation.Lane(BOOK)
        gone.__enter__()
        threading.Timer(0.3, gone.end).start()
        t0 = time.monotonic()
        with preparation.Lane(BOOK) as lane:
            token = gemini_limits.BESIDE.set(True)
            try:
                lane.wait_turn()
            finally:
                gemini_limits.BESIDE.reset(token)
        self.assertLess(time.monotonic() - t0, 5)


class PageText(unittest.TestCase):
    MID = "c" * 32

    def ask(self, *, segment=None, cached=True, lang="en"):
        found = [SimpleNamespace(language=segment[0], text=segment[1],
                                 model_dump=lambda mode=None: {"text": segment[1], "language": segment[0]})] if segment else []
        with mock.patch.object(main.library_service, "get", return_value=object()), \
                mock.patch.object(main, "_total_page_count", return_value=5), \
                mock.patch.object(main, "_ocr_if_missing") as ocr, \
                mock.patch.object(main.story_service, "generate_segments_from_ocr", return_value=found), \
                mock.patch.object(main.ocr_service, "_load_cache", return_value=object() if cached else None):
            out = main.story_page_text(self.MID, 3, lang=lang, chapter_id=None)
        ocr.assert_called_once_with(self.MID, 3)
        return out

    def test_text_no_text_other_language_and_not_read_are_told_apart(self):
        self.assertEqual(self.ask(segment=("en", "HELLO"))["state"], "text")
        self.assertEqual(self.ask(cached=True)["state"], "no_text")
        self.assertEqual(self.ask(segment=("zh", "你好"))["state"], "other_language")
        out = self.ask(cached=False)
        self.assertEqual((out["state"], out["segment"]), ("not_read", None), "never taken for a page without text")

    def test_pages_outside_the_book(self):
        with mock.patch.object(main.library_service, "get", return_value=object()), \
                mock.patch.object(main, "_total_page_count", return_value=5):
            for page in (0, 6):
                with self.assertRaises(main.HTTPException):
                    main.story_page_text(self.MID, page, lang="en", chapter_id=None)

    def test_the_same_page_is_never_read_twice_at_once(self):
        running, most, done = [0], [0], []

        def one(mid, page):
            running[0] += 1
            most[0] = max(most[0], running[0])
            time.sleep(0.1)
            running[0] -= 1
            done.append(page)
            return True

        with mock.patch.object(main, "_ocr_if_missing_now", one):
            ts = [threading.Thread(target=main._ocr_if_missing, args=(self.MID, 2)) for _ in range(3)]  # noqa: SLF001
            [t.start() for t in ts]
            [t.join(5) for t in ts]
        self.assertEqual((most[0], len(done)), (1, 3))


if __name__ == "__main__":
    unittest.main()
