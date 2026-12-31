"""Book-level Re-run OCR: progress, failures, corrections, recovery, data safety.
Uses the real OCR cache with a faked OCR engine (no Tesseract run needed)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import hashlib
import json
import time
import unittest
from pathlib import Path
from unittest import mock

from backend import config, ocr_rerun
from backend import ocr_service as o

MID = "c" * 32


def _wait(mid: str, timeout: float = 10.0) -> dict:
    end = time.time() + timeout
    while time.time() < end:
        st = ocr_rerun.status(mid)
        with ocr_rerun._lock:
            live = mid in ocr_rerun._running
        if st["state"] != "running" and not live:
            return st
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def _snapshot(root: Path) -> dict[str, str]:
    out = {}
    for p in root.rglob("*"):
        if p.is_file() and "ocr" not in p.relative_to(root).parts[0]:
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class OcrRerunTests(unittest.TestCase):
    def setUp(self):
        for n in range(1, 6):
            o.ocr_service._cache_path(MID, n).unlink(missing_ok=True)
        ocr_rerun._path(MID).unlink(missing_ok=True)
        # Old OCR for pages 1-4; page 3 hand-corrected.
        for n in range(1, 5):
            o.ocr_service._save_cache(o.OcrPageResult(page_number=n, text=f"old {n}", lang="eng", confidence=80.0,
                                                      notes=["User-corrected text"] if n == 3 else []), MID)
        self.calls: list[int] = []
        self.progress_seen: list[int] = []

    def _fake_ocr_image(self, fail=(), empty=()):
        def fake(path, lang=None):
            n = int(Path(path).stem)
            self.calls.append(n)
            # Progress file is already updated for earlier pages when this one starts.
            self.progress_seen.append(len(ocr_rerun._read(MID)["done_pages"]))
            if n in fail:
                raise o.OcrError("engine crashed")
            words = [o.OcrWord(f"R{n}", 90, 600, 160, 200, 100, 1, 1), o.OcrWord(f"L{n}", 90, 150, 100, 200, 100, 2, 1)]
            return o.OcrPageResult(page_number=0, text="" if n in empty else f"L{n} R{n}", lang="eng",
                                   confidence=90.0, words=[] if n in empty else words)
        return fake

    def _start(self, total=5, resume=False, **kw):
        with mock.patch.object(o.ocr_service, "ocr_image_file", side_effect=self._fake_ocr_image(**kw)):
            def page_image(n):
                p = config.DATA_DIR / "rerun_imgs" / f"{n}.png"
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(b"x")
                return p
            ocr_rerun.start(MID, total, resume=resume, lang="eng", direction="rtl", page_image=page_image,
                            ocr_page=o.ocr_service.ocr_page, load_cache=o.ocr_service._load_cache)
            return _wait(MID)

    def test_full_run_progress_failures_corrections_and_marker(self):
        before = _snapshot(config.DATA_DIR)
        st = self._start(fail={2}, empty={4})
        self.assertEqual(st["state"], "completed_with_errors")
        self.assertEqual(st["done_pages"], [1, 5])
        self.assertEqual(st["skipped_corrected"], [3])
        self.assertEqual(st["kept_old"], [4])
        self.assertIn("2", st["failed"])
        self.assertNotIn(3, self.calls, "a hand-corrected page is never re-OCR'd")
        self.assertEqual(self.progress_seen, [0, 1, 1, 1])  # saved after every page
        load = o.ocr_service._load_cache
        self.assertEqual(load(MID, 2).text, "old 2")  # failed -> old OCR kept
        self.assertEqual(load(MID, 3).text, "old 3")  # correction preserved
        self.assertEqual(load(MID, 4).text, "old 4")  # empty result never replaces OCR
        fresh = load(MID, 1)
        self.assertEqual(fresh.text.split("\n\n"), ["R1", "L1"])  # RTL layout order
        self.assertIn(o.ORDER_NOTE, fresh.notes)
        self.assertEqual(fresh.confidence, 90.0)
        # Nothing outside the OCR cache / job file changed (progress, audio, settings...).
        after = _snapshot(config.DATA_DIR)
        changed = {k for k in set(before) | set(after) if before.get(k) != after.get(k)}
        ocr_dir = str(Path("manga") / MID / "ocr")
        self.assertEqual({k for k in changed if not k.startswith("rerun_imgs")},
                         {str(Path(ocr_dir) / "page-0001.json"), str(Path(ocr_dir) / "page-0005.json")})

    def test_resume_only_retries_unfinished_and_failed_pages(self):
        self._start(fail={2})
        self.calls.clear()
        st = self._start(resume=True)
        self.assertEqual(self.calls, [2], "successful and corrected pages are not reprocessed")
        self.assertEqual(st["state"], "completed")
        self.assertEqual(sorted(st["done_pages"]), [1, 2, 4, 5])

    def test_interrupted_job_is_reported_and_not_restarted(self):
        ocr_rerun._write(MID, {"state": "running", "total": 5, "done_pages": [1], "skipped_corrected": [],
                               "kept_old": [], "failed": {}})
        self.assertEqual(ocr_rerun.status(MID)["state"], "interrupted")
        self.assertEqual(self.calls, [])
        st = self._start(resume=True)
        self.assertNotIn(1, self.calls)
        self.assertEqual(st["state"], "completed")

    def test_no_duplicate_job_for_the_same_book(self):
        with ocr_rerun._lock:
            ocr_rerun._running[MID] = mock.Mock()
        try:
            with self.assertRaises(RuntimeError):
                ocr_rerun.start(MID, 5, resume=False, lang="eng", direction="ltr", page_image=lambda n: Path("x"),
                                ocr_page=o.ocr_service.ocr_page, load_cache=o.ocr_service._load_cache)
        finally:
            with ocr_rerun._lock:
                ocr_rerun._running.pop(MID, None)

    def test_cancel_keeps_old_ocr_for_remaining_pages(self):
        ev_started = []

        def slow(path, lang=None):
            ev_started.append(1)
            time.sleep(0.3)
            return o.OcrPageResult(page_number=0, text="new", lang="eng", confidence=90.0)

        with mock.patch.object(o.ocr_service, "ocr_image_file", side_effect=slow):
            img = config.DATA_DIR / "rerun_imgs" / "1.png"
            img.parent.mkdir(parents=True, exist_ok=True)
            img.write_bytes(b"x")
            ocr_rerun.start(MID, 5, resume=False, lang="eng", direction="ltr", page_image=lambda n: img,
                            ocr_page=o.ocr_service.ocr_page, load_cache=o.ocr_service._load_cache)
            time.sleep(0.1)
            self.assertTrue(ocr_rerun.cancel(MID))
            st = _wait(MID)
        self.assertEqual(st["state"], "cancelled")
        self.assertEqual(o.ocr_service._load_cache(MID, 4).text, "old 4")

    def test_endpoint_404_and_status(self):
        from fastapi.testclient import TestClient
        from backend import main as mm
        c = TestClient(mm.app)
        self.assertEqual(c.post("/api/library/" + "d" * 32 + "/ocr/rerun").status_code, 404)
        self.assertEqual(c.get("/api/library/" + "d" * 32 + "/ocr/rerun").status_code, 404)
        self.assertEqual(json.loads(json.dumps(ocr_rerun.status("e" * 32))), {"state": "none"})


if __name__ == "__main__":
    unittest.main()


class RerunPlanAndWarnings(unittest.TestCase):
    """Pre-check of OCR languages, and saved narration warnings reaching the app."""

    def _plan(self, title, direction, lang, installed):
        from types import SimpleNamespace
        from fastapi.testclient import TestClient
        from backend import main as mm
        entry = SimpleNamespace(title=title, meta={"reading_direction": direction})
        with mock.patch.object(mm.library_service, "get", return_value=entry), \
                mock.patch.object(mm.progress_service, "get", return_value=None), \
                mock.patch.object(mm.settings_service, "get", return_value=SimpleNamespace(ocr_language=lang)), \
                mock.patch.object(mm, "available_languages", return_value=installed):
            return TestClient(mm.app).get("/api/library/" + "f" * 32 + "/ocr/rerun").json()["plan"]

    def test_japanese_book_without_jpn_is_flagged(self):
        p = self._plan("Volume 1", "rtl", "eng+hin", ("eng", "hin"))
        self.assertEqual(p["lang"], "eng+hin")
        self.assertTrue(p["japanese_likely"])
        self.assertFalse(p["jpn_configured"])
        self.assertFalse(p["jpn_installed"])

    def test_japanese_title_with_jpn_configured_is_fine(self):
        p = self._plan("ランタンの港の物語", "ltr", "jpn+eng", ("eng", "jpn"))
        self.assertTrue(p["japanese_likely"])
        self.assertTrue(p["jpn_configured"])
        self.assertTrue(p["jpn_installed"])

    def test_ltr_english_book_is_not_flagged(self):
        p = self._plan("Star Pilgrim", "ltr", "eng+hin", ("eng", "hin"))
        self.assertFalse(p["japanese_likely"])

    def test_plan_read_changes_no_settings(self):
        from backend.settings import settings_service
        before = settings_service.get().ocr_language
        self._plan("Volume 1", "rtl", "eng+hin", ("eng",))
        self.assertEqual(settings_service.get().ocr_language, before)

    def test_saved_order_warnings_reach_the_app_unchanged(self):
        from types import SimpleNamespace
        from fastapi.testclient import TestClient
        from backend import main as mm
        item = {"page_number": 1, "narration": "x", "order_check": ["A dialogue line is listed twice."]}
        with mock.patch.object(mm.library_service, "get", return_value=SimpleNamespace(title="t", meta={})), \
                mock.patch.object(mm.story_service, "get_ai_narration", return_value=[item]):
            seg = TestClient(mm.app).get("/api/story/ai/narration/" + "f" * 32 + "?lang=hi").json()["segments"][0]
        self.assertEqual(seg["order_check"], ["A dialogue line is listed twice."])


class StateFileLocking(unittest.TestCase):
    """Windows: os.replace fails with PermissionError while another thread holds
    the target open. Writes retry briefly; the last valid state always survives."""

    MID2 = "9" * 32

    def setUp(self):
        ocr_rerun._path(self.MID2).unlink(missing_ok=True)
        ocr_rerun._write(self.MID2, {"state": "running", "done_pages": [1]})

    def test_transient_access_denied_is_retried(self):
        real = Path.replace
        calls = {"n": 0}

        def flaky(self_, target):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise PermissionError(5, "Access is denied")
            return real(self_, target)

        with mock.patch.object(Path, "replace", flaky):
            ocr_rerun._write(self.MID2, {"state": "running", "done_pages": [1, 2]})
        self.assertEqual(calls["n"], 3)
        self.assertEqual(ocr_rerun._read(self.MID2)["done_pages"], [1, 2])

    def test_persistent_failure_raises_after_a_short_bounded_wait_and_keeps_old_state(self):
        with mock.patch.object(Path, "replace", side_effect=PermissionError(5, "Access is denied")) as rep:
            t0 = time.time()
            with self.assertRaises(PermissionError):
                ocr_rerun._write(self.MID2, {"state": "running", "done_pages": [1, 2, 3]})
            took = time.time() - t0
        self.assertEqual(rep.call_count, 20)
        self.assertLess(took, 3.0)
        self.assertEqual(ocr_rerun._read(self.MID2)["done_pages"], [1])  # previous valid state intact

    def test_other_errors_are_not_retried(self):
        with mock.patch.object(Path, "replace", side_effect=OSError(28, "No space left on device")) as rep:
            with self.assertRaises(OSError):
                ocr_rerun._write(self.MID2, {"state": "x"})
        self.assertEqual(rep.call_count, 1)
        self.assertEqual(ocr_rerun._read(self.MID2)["done_pages"], [1])

    def test_concurrent_status_reads_and_writes(self):
        import threading
        stop = threading.Event()
        bad: list = []

        def reader():
            while not stop.is_set():
                st = ocr_rerun._read(self.MID2)
                if st is None or "done_pages" not in st:
                    bad.append(st)

        ts = [threading.Thread(target=reader) for _ in range(3)]
        for t in ts:
            t.start()
        try:
            for i in range(300):
                ocr_rerun._write(self.MID2, {"state": "running", "done_pages": list(range(i))})
        finally:
            stop.set()
            for t in ts:
                t.join()
        self.assertEqual(bad, [], "a reader never sees a missing or partial state")
        self.assertEqual(len(ocr_rerun._read(self.MID2)["done_pages"]), 299)

    def test_write_failure_mid_job_leaves_a_resumable_state(self):
        # The job's final state write fails: the file keeps the last good
        # progress, which reads back as "interrupted" and can be resumed.
        ocr_rerun._write(self.MID2, {"state": "running", "total": 3, "done_pages": [1], "skipped_corrected": [],
                                     "kept_old": [], "failed": {}})
        self.assertEqual(ocr_rerun.status(self.MID2)["state"], "interrupted")
