"""Saved narration, bookmarks and notes: a file in use or damaged is never taken
for an empty one (it would be saved over the real data)."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import json
import threading
import time
import unittest
from unittest import mock

from backend import safe_io, story_service as ss, user_data as ud

MID = "d" * 32
PAGES = [{"page_number": i, "narration": f"page {i}"} for i in range(1, 41)]


class StoreCollisions(unittest.TestCase):
    def setUp(self):
        self.narr = ss._ai_narration_path(MID, "hi")  # noqa: SLF001
        ss._write_json(self.narr, PAGES)  # noqa: SLF001
        self.addCleanup(lambda: [f.unlink() for f in self.narr.parent.glob("ai_narration*")])
        self.book = ud._book_path(MID)  # noqa: SLF001
        self.addCleanup(lambda: [f.unlink() for f in self.book.parent.glob(MID + "*")])

    def test_readers_and_a_writer_never_lose_a_page_or_a_save(self):
        stop, short, errors = threading.Event(), [], []

        def read():
            while not stop.is_set():
                try:
                    n = len(ss.story_service.get_ai_narration(MID, "hi"))
                    if n != len(PAGES):
                        short.append(n)
                except Exception as e:  # noqa: BLE001
                    errors.append(repr(e))
        ts = [threading.Thread(target=read) for _ in range(4)]
        for t in ts:
            t.start()
        try:
            end = time.monotonic() + 1.5
            while time.monotonic() < end:
                ss.story_service._save_ai_narration(MID, "hi", PAGES)  # noqa: SLF001 - must not raise
        finally:
            stop.set()
            for t in ts:
                t.join()
        self.assertEqual((short, errors), ([], []))

    def test_busy_is_an_error_not_empty(self):
        busy = mock.patch.object(safe_io, "read_json", side_effect=safe_io.FileBusy("busy"))
        with busy, self.assertRaises(safe_io.FileBusy):
            ss.story_service.get_ai_narration(MID, "hi")
        ud.set_flags(MID, favorite=True)
        with busy, self.assertRaises(safe_io.FileBusy):
            ud.set_flags(MID, hidden=True)
        self.assertTrue(ud.get_book(MID)["flags"]["favorite"])

    def test_busy_file_gives_a_clear_retryable_answer(self):
        from fastapi.testclient import TestClient
        from backend.main import app, library_service
        with mock.patch.object(library_service, "get", return_value=object()), \
             mock.patch.object(safe_io, "read_json", side_effect=safe_io.FileBusy("x.json is in use by another program")):
            r = TestClient(app).get(f"/api/story/ai/narration/{MID}?lang=hi")
        self.assertEqual((r.status_code, r.json().get("error_code")), (503, "file_busy"), r.text)

    def test_damaged_file_is_kept(self):
        for path, load in ((self.narr, lambda: ss.story_service.get_ai_narration(MID, "hi")), (self.book, lambda: ud.get_book(MID))):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"half', encoding="utf-8")
            load()
            kept = list(path.parent.glob(path.stem + ".corrupt-*"))
            self.assertEqual([k.read_text(encoding="utf-8") for k in kept], ['{"half'])

    def _ai(self):
        """An AiService on its own files, with a provider that counts its calls."""
        import tempfile
        from pathlib import Path
        from backend import ai
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        for name, value in (("AI_DIR", Path(d.name)), ("NOTES_PATH", Path(d.name) / "notes.json"), ("CONTEXT_PATH", Path(d.name) / "ctx.json")):
            p = mock.patch.object(ai, name, value)
            p.start()
            self.addCleanup(p.stop)
        provider = mock.Mock(id="p", available=True)
        provider.ask.return_value = "answer"

        def service():
            s = ai.AiService()
            s.active_provider = lambda: provider
            return s
        return ai, service, provider

    def test_ai_history_busy_at_start_is_not_lost(self):
        ai, service, provider = self._ai()
        service().ask("first?", MID)
        with mock.patch.object(safe_io, "read_json", side_effect=safe_io.FileBusy("busy")):
            s = service()  # the app still starts
            provider.ask.reset_mock()
            with self.assertRaises(safe_io.FileBusy):
                s.ask("second?", MID)
            provider.ask.assert_not_called()  # no request wasted
            with self.assertRaises(safe_io.FileBusy):
                s.qa_history(MID)
        s.ask("second?", MID)  # free again
        self.assertEqual({q["question"] for q in service().qa_history(MID)}, {"first?", "second?"})

    def test_damaged_ai_history_is_kept(self):
        ai, service, _ = self._ai()
        for bad in ('[{"half', '[{"unknown": 1}]', '{"not": "a list"}'):
            ai.NOTES_PATH.write_text(bad, encoding="utf-8")
            with mock.patch.object(safe_io.time, "strftime", return_value=str(abs(hash(bad)))):
                service().ask("new?", MID)
        kept = {f.read_text(encoding="utf-8") for f in ai.AI_DIR.glob("notes.corrupt-*")}
        self.assertEqual(len(kept), 3)

    def test_files_written_before_still_load(self):
        self.narr.write_text(json.dumps(PAGES, ensure_ascii=False, indent=2), encoding="utf-8")
        self.assertEqual(len(ss.story_service.get_ai_narration(MID, "hi")), len(PAGES))


if __name__ == "__main__":
    unittest.main()
