"""31 Dec 2026: every page of a request is read locally before it is sent, not
only the asked one. Real answers had the bubbles of the unread pages in the
wrong order and gave their lines to the wrong people."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import threading
import time
import unittest
from unittest import mock

from backend import gemini_limits, main, story_service as ss
from backend.ocr_service import ocr_service

MID = "d" * 32


class ReadFirst(unittest.TestCase):
    def setUp(self):
        self.read = {1}
        self.svc = ss.StoryService()
        p = mock.patch.object(ocr_service, "_load_cache", side_effect=lambda m, n: object() if n in self.read else None)
        p.start(); self.addCleanup(p.stop)

    def test_the_app_gives_its_page_reader(self):
        self.assertIs(main.story_service.page_reader, main._ocr_if_missing)

    def test_only_unread_pages_in_their_order(self):
        seen = []
        self.svc.page_reader = lambda m, n: (seen.append(n), self.read.add(n))
        self.assertEqual(self.svc._read_first(MID, [1, 2, 3]), [], "nothing left unread")
        self.assertEqual(seen, [2, 3])
        self.assertIsNone(self.svc._read_first(MID, [1, 2, 3]), "all read: nothing to do, no wait")
        self.assertEqual(seen, [2, 3])

    def test_a_slow_reading_never_holds_the_listener_long(self):
        seen, go = [], threading.Event()
        self.svc.page_reader = lambda m, n: (seen.append(n), go.wait(5))
        with mock.patch.object(ss, "READ_FIRST_S", 0.2):
            t0 = time.monotonic(); self.assertEqual(self.svc._read_first(MID, [1, 2, 3]), [2, 3]); took = time.monotonic() - t0
        self.assertLess(took, 1.5)
        go.set(); time.sleep(0.2)
        self.assertEqual(seen, [2], "no further page is begun once the request goes")

    def test_what_the_listener_waited_already_counts(self):
        self.svc.page_reader = lambda m, n: time.sleep(1.0)
        with mock.patch.object(ss, "READ_FIRST_S", 0.5), gemini_limits.waited_for():
            time.sleep(0.6)  # finding the reading direction
            t0 = time.monotonic(); self.svc._read_first(MID, [1, 2]); self.assertLess(time.monotonic() - t0, 0.3)

    def test_a_page_that_cannot_be_ready_in_time_is_not_begun(self):
        seen = []
        self.svc.page_reader = lambda m, n: (seen.append(n), time.sleep(0.3))
        with mock.patch.object(ss, "READ_FIRST_S", 0.5):
            t0 = time.monotonic(); self.svc._read_first(MID, [1, 2, 3, 4]); took = time.monotonic() - t0
        self.assertEqual(seen, [2])
        self.assertLess(took, 0.48, "and nobody waits for it")

    def test_the_asked_page_is_waited_for_the_others_are_not(self):
        """31 Dec, real run just after a start: the first page took 2.5 s, the request left
        without any text, and the lines went to the wrong people."""
        self.read, seen = set(), []
        self.svc.page_reader = lambda m, n: (time.sleep(0.4), seen.append(n))
        with mock.patch.object(ss, "READ_FIRST_S", 0.1), mock.patch.object(ss, "READ_ASKED_S", 2.0):
            t0 = time.monotonic(); self.svc._read_first(MID, [1, 2, 3]); took = time.monotonic() - t0
        self.assertEqual(seen, [1])
        self.assertLess(took, 0.9)

    def test_a_start_on_a_busy_computer_is_waited_for(self):
        """31 Dec, real run: the first page after a start was ready 4.4 s after the click, the request had
        left 0.25 s before, without the text and the tails, and two lines went to the wrong people."""
        self.read = set()
        self.svc.page_reader = lambda m, n: (time.sleep(4.4), self.read.add(n))
        t0 = time.monotonic()
        self.assertEqual(self.svc._read_first(MID, [1]), [])
        self.assertLess(time.monotonic() - t0, 5.5, "the request goes as soon as the page is read")

    def test_the_asked_page_is_not_waited_for_without_end(self):
        self.read = set()
        self.svc.page_reader = lambda m, n: time.sleep(3)
        with mock.patch.object(ss, "READ_ASKED_S", 0.3):
            t0 = time.monotonic(); self.svc._read_first(MID, [1, 2]); self.assertLess(time.monotonic() - t0, 1.0)

    def test_prepared_ahead_may_wait_longer(self):
        self.svc.page_reader = lambda m, n: time.sleep(0.4)
        token = gemini_limits.PRIORITY.set("ahead")
        try:
            with mock.patch.object(ss, "READ_FIRST_S", 0.05):
                t0 = time.monotonic(); self.svc._read_first(MID, [2]); self.assertGreater(time.monotonic() - t0, 0.35)
        finally:
            gemini_limits.PRIORITY.reset(token)

    def sent(self):
        from types import SimpleNamespace

        def clean(m, total, pages):
            return {n: SimpleNamespace(clean_text=f"line {n}" if n in self.read else "") for n in pages}

        with mock.patch("backend.content_filter.clean_manga_pages", clean), \
                mock.patch.object(ss, "resolve_page_source", lambda m, n: ("ja", "x") if n in self.read else (None, "")), \
                mock.patch.object(ss, "READ_FIRST_S", 0.4), \
                mock.patch.object(self.svc, "_send_pages", side_effect=lambda *a, **k: a[2]):
            return self.svc._narrate_pages(MID, 1, 4, 8, "en", None, "", {}, "ja", {}, None)

    def test_a_page_not_read_in_time_goes_with_the_next_request(self):
        """31 Dec, real run: pages 2 and 3 were read one second after the request had left; page 2 came back mixed up."""
        self.svc.page_reader = lambda m, n: (time.sleep(0.05 if n == 2 else 1.0), self.read.add(n))
        self.assertEqual(self.sent(), [1, 2])

    def test_a_page_without_readable_text_stays_in_the_request(self):
        self.svc.page_reader = lambda m, n: False  # tried; nothing found, or the reading failed
        self.assertEqual(self.sent(), [1, 2, 3, 4], "no request per page")

    def test_the_request_gets_the_text_of_every_page(self):
        """Through the real group path up to where the pages are sent."""
        from types import SimpleNamespace

        order = []
        self.svc.page_reader = lambda m, n: (order.append(("read", n)), self.read.add(n))

        def clean(m, total, pages):
            order.append(("text", tuple(pages)))
            return {n: SimpleNamespace(clean_text=f"line {n}" if n in self.read else "") for n in pages}

        with mock.patch("backend.content_filter.clean_manga_pages", clean), \
                mock.patch.object(ss, "resolve_page_source", lambda m, n: ("ja", "x") if n in self.read else (None, "")), \
                mock.patch.object(self.svc, "_send_pages", side_effect=lambda *a, **k: {"text": a[11], "pages": a[2], "extra": a[7]}):
            out = self.svc._narrate_pages(MID, 1, 3, 8, "en", None, "", {}, "ja", {}, None)
        self.assertEqual(out["pages"], [1, 2, 3])
        self.assertEqual(out["text"], {1: "line 1", 2: "line 2", 3: "line 3"})
        self.assertEqual(order, [("read", 2), ("read", 3), ("text", (1, 2, 3))])
        self.assertEqual(out["extra"]["source_language"], "ja")


class StoppedMeanwhile(unittest.TestCase):
    def test_stop_during_the_reading_sends_nothing(self):
        import contextvars

        svc, sent = ss.StoryService(), []
        svc.page_reader = lambda m, n: gemini_limits.cancel_waiting("story:stop-test")  # the reader presses Stop just then

        def work():
            gemini_limits.set_scope("story:stop-test")
            svc._read_first(MID, [2])
            with gemini_limits._slot():
                sent.append(1)
        with mock.patch.object(ocr_service, "_load_cache", return_value=None), self.assertRaises(gemini_limits.NotSent):
            contextvars.copy_context().run(work)
        self.assertEqual(sent, [])


class Direction(unittest.TestCase):
    def note(self, lang=None, chosen=None, found=None):
        from types import SimpleNamespace

        entry = SimpleNamespace(meta={"direction_detection": found} if found else {})
        with mock.patch("backend.library.library_service.get", return_value=entry), \
                mock.patch("backend.direction_jobs.chosen_by_reader", return_value=chosen):
            return ss._direction_note(MID, lang)

    def test_told_only_when_it_is_known(self):
        self.assertIn("the one on the RIGHT comes first", self.note("ja"))
        self.assertEqual(self.note("en"), "")
        self.assertEqual(self.note(None, found={"direction": "rtl", "detected": False}), "", "the default is no knowledge")
        self.assertIn("RIGHT", self.note("zh", found={"direction": "rtl", "detected": True}))
        self.assertIn("LEFT", self.note("ja", chosen="ltr", found={"direction": "rtl", "detected": True}), "the reader's choice first")


class Queue(unittest.TestCase):
    def test_the_app_reads_the_next_pages_in_the_background(self):
        self.assertIs(main.story_service.page_queue, main._ocr_ahead)

    def test_which_pages(self):
        from types import SimpleNamespace

        svc, asked = ss.StoryService(), []
        svc.page_queue = lambda m, pages: asked.append(pages)
        with mock.patch("backend.library.library_service.get", return_value=SimpleNamespace(page_count=20)), \
                mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
                mock.patch.object(ss.settings_service, "get", return_value=SimpleNamespace(gemini_api_key="x")), \
                mock.patch.object(ss, "_get_page_image_bytes", return_value=None), \
                mock.patch.object(svc, "get_ai_narration", return_value=[{"page_number": 1}, {"page_number": 3}]), \
                mock.patch.object(svc, "get_progress", return_value=None):
            for page in (None, 5):
                svc.look_ahead(MID, page, "en", None)
                end = time.monotonic() + 3
                while len(asked) < (1 if page is None else 2) and time.monotonic() < end:
                    time.sleep(0.02)
        self.assertEqual(asked, [[2, 4, 5, 6], [5, 6, 7, 8, 9, 10, 11, 12]])


if __name__ == "__main__":
    unittest.main()
