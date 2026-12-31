"""Magic Copy-Paste chapter session files: no "could not be read" from
concurrent use, safe recovery, and translations never wiped (13 Dec 2026)."""

from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import os
import threading
import time
import unittest
from unittest import mock

from fastapi import HTTPException

from backend import book_translation as bt
from backend import magic_paste as mp
from backend import safe_io
from backend.config import DATA_DIR

assert "temp" in str(DATA_DIR).lower() or "tmp" in str(DATA_DIR).lower(), DATA_DIR  # never real data


def _session(n_blocks: int = 200) -> dict:
    s = mp.new_session("io test")
    s["blocks"] = [{"id": f"b{i}", "kind": "text", "text": "line " * 40} for i in range(n_blocks)]
    s["counter"] = 0
    mp.save(s)
    return s


class ConcurrentUse(unittest.TestCase):
    def test_reads_during_saves_never_fail_and_no_update_is_lost(self):
        """The app's own pattern: saves under the session lock, reads without it
        (text preparation, pictures read ahead). This used to fail ~140 times in 6 s."""
        sid = _session()["id"]
        errors: list[str] = []
        done = {"n": 0}
        stop = threading.Event()

        def writer():
            while not stop.is_set():
                try:
                    with mp._lock(sid):
                        s = mp.load(sid)
                        s["counter"] += 1
                        mp.save(s)
                        done["n"] += 1
                except Exception as e:  # noqa: BLE001
                    errors.append(f"save {type(e).__name__}: {getattr(e, 'detail', e)}")

        def reader():
            while not stop.is_set():
                try:
                    mp.load(sid)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"load {type(e).__name__}: {getattr(e, 'detail', e)}")

        ts = [threading.Thread(target=writer) for _ in range(2)] + [threading.Thread(target=reader) for _ in range(3)]
        for t in ts:
            t.start()
        time.sleep(4)
        stop.set()
        for t in ts:
            t.join()
        self.assertEqual(errors[:5], [], f"{len(errors)} errors")
        self.assertGreater(done["n"], 20)
        self.assertEqual(mp.load(sid)["counter"], done["n"], "every save kept")
        left = [f for f in os.listdir(mp._dir(sid)) if f.endswith(".tmp")]
        self.assertEqual(left, [], "no temp files left behind")

    def test_another_program_holding_the_file_briefly_is_waited_for(self):
        s = _session(5)
        p = mp._path(s["id"])
        held = open(p, "rb")  # noqa: SIM115 - Windows: blocks replacing the file while open
        threading.Timer(0.4, held.close).start()
        s["counter"] = 7
        mp.save(s)  # retried until the other program let go
        self.assertEqual(mp.load(s["id"])["counter"], 7)

    def test_file_held_too_long_is_a_clear_busy_message_not_a_wipe(self):
        s = _session(5)
        with mock.patch.object(safe_io, "_RETRY_SECONDS", 0.2), open(mp._path(s["id"]), "rb"):
            s["counter"] = 9
            with self.assertRaises(OSError):
                mp.save(s)
        self.assertEqual(mp.load(s["id"])["counter"], 0, "the saved session is unchanged")


class Recovery(unittest.TestCase):
    def test_damaged_file_recovers_previous_version_and_keeps_the_damaged_one(self):
        s = _session(3)
        s["counter"] = 1
        mp.save(s)  # session.prev.json now holds counter 0
        s["counter"] = 2
        mp.save(s)
        p = mp._path(s["id"])
        p.write_bytes(p.read_bytes()[:100])  # a half-written file
        got = mp.load(s["id"])
        self.assertEqual(got["counter"], 1, "the previous good version")
        self.assertEqual(got["info"]["recovered"]["problem"], "damaged")
        kept = [f for f in os.listdir(mp._dir(s["id"])) if ".corrupt-" in f]
        self.assertEqual(len(kept), 1, "the damaged file is kept, not deleted")
        with mp._lock(s["id"]):
            r = mp.load(s["id"])
            mp.save(r)
        self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["counter"], 1, "a good file again")

    def test_interrupted_save_missing_file_recovers(self):
        s = _session(3)
        mp.save(s)
        os.replace(mp._path(s["id"]), mp._prev_path(s["id"]))  # crash between the two steps
        self.assertEqual(mp.load(s["id"])["id"], s["id"])

    def test_no_copy_at_all_is_reported_honestly(self):
        with self.assertRaises(HTTPException) as c:
            mp.load("f" * 32)
        self.assertEqual(c.exception.status_code, 404)
        s = mp.new_session("only one version")
        p = mp._path(s["id"])
        p.write_text("{broken", encoding="utf-8")
        with self.assertRaises(HTTPException) as c:
            mp.load(s["id"])
        self.assertEqual(c.exception.status_code, 500)
        self.assertIn("nothing was deleted", c.exception.detail)
        self.assertEqual(p.read_text(encoding="utf-8"), "{broken", "left untouched")

    def test_old_sessions_without_a_previous_copy_still_load(self):
        s = _session(2)
        mp._prev_path(s["id"]).unlink(missing_ok=True)
        self.assertEqual(mp.load(s["id"])["id"], s["id"])

    def test_listing_shows_a_recovered_chapter(self):
        s = _session(2)
        mp.save(s)
        mp._path(s["id"]).write_text("{", encoding="utf-8")
        self.assertIn(s["id"], [x["id"] for x in mp.list_sessions()["sessions"]])


class TranslationsNeverWiped(unittest.TestCase):
    def test_busy_store_fails_clearly_and_keeps_saved_translations(self):
        s = _session(0)
        s["blocks"] = [{"id": "t1", "kind": "text", "text": "これは日本語の文章です。"}]
        s["language"] = "ja"
        mp.rebuild(s)
        self.assertEqual([b["id"] for b in mp.reading_order(s)], ["t1"])
        mp.save(s)
        store = mp._dir(s["id"]) / "translations" / "en.json"
        safe_io.write_json(store, {"batches": {"k": ["saved earlier"]}})
        before = store.read_bytes()
        with mock.patch.object(safe_io, "read_json", side_effect=safe_io.FileBusy("busy")), \
                mock.patch.object(bt, "_call", side_effect=AssertionError("no Gemini request")):
            with mock.patch.object(mp, "load", return_value=s):
                out = mp.prepare_text(s["id"], "en", True)
        self.assertFalse(out["ok"])
        self.assertEqual(out["error_code"], "store_busy")
        self.assertEqual(out["units"]["t1"]["source"], "needs_translation", "never marked translated")
        self.assertEqual(store.read_bytes(), before, "saved translations untouched")

    def test_damaged_store_is_set_aside_not_deleted(self):
        d = mp._dir(_session(0)["id"]) / "translations"
        d.mkdir(parents=True, exist_ok=True)
        (d / "en.json").write_text("{nope", encoding="utf-8")
        self.assertEqual(bt._read_store(d / "en.json"), {})
        self.assertEqual(len([f for f in os.listdir(d) if ".corrupt-" in f]), 1)


class BackgroundPicturePreparation(unittest.TestCase):
    """Local OCR of upcoming pictures while the reader looks at the chapter:
    in order, each picture once, no AI request, obsolete work stopped."""

    def _chapter(self, n=4):
        from fastapi.testclient import TestClient
        from PIL import Image, ImageDraw
        import io as _io
        from backend import main as mm

        def png(word):
            im = Image.new("RGB", (400, 300), "white")
            ImageDraw.Draw(im).text((40, 120), word, fill="black")
            b = _io.BytesIO(); im.save(b, "PNG"); return b.getvalue()
        c = TestClient(mm.app)
        app = {"Origin": "http://127.0.0.1:5173"}
        sid = c.post("/api/magic/sessions", json={}, headers=app).json()["id"]
        c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps({"file_count": n})},
               files=[("files", (f"{i}.png", png(f"PANEL {i}"), "image/png")) for i in range(n)], headers=app)
        ids = [b["id"] for b in mp.reading_order(mp.load(sid)) if b["kind"] == "image"]
        return c, app, sid, ids

    def _wait(self, sid, timeout=60):
        t = time.time()
        while time.time() - t < timeout:
            st = mp.prepare_pictures_status(sid)
            if not st.get("running"):
                return st
            time.sleep(0.05)
        self.fail("preparation did not finish")

    @_testenv.needs_tesseract()
    def test_prepares_in_order_once_each_and_never_calls_ai(self):
        from backend.ocr_service import ocr_service
        c, app, sid, ids = self._chapter(4)
        seen = []
        real = ocr_service.ocr_image_file

        def spy(f, *a, **k):
            seen.append(Path(f).name)
            return real(f, *a, **k)
        from pathlib import Path
        with mock.patch.object(ocr_service, "ocr_image_file", side_effect=spy), \
                mock.patch("backend.story_service._gemini_narrate_page", side_effect=AssertionError("no AI")), \
                mock.patch.object(bt, "_call", side_effect=AssertionError("no AI")):
            r = c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"ocr_lang": "eng", "from_block": ids[1]}, headers=app)
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["total"], 3, "from the current place to the end")
            st = self._wait(sid)
            self.assertEqual((st["done"], st["failed"]), (3, 0))
            s = mp.load(sid)
            shas = {b["id"]: b["image"]["sha"] for b in s["blocks"] if b["kind"] == "image"}
            self.assertEqual([x.split(".")[0] for x in seen], [shas[i] for i in ids[1:]], "reading order, once each")
            again = c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"ocr_lang": "eng", "from_block": ids[0]}, headers=app).json()
            self.assertEqual((again["total"], again["already_ready"]), (1, 3), "saved pictures are not redone")
            self._wait(sid)
            self.assertEqual(len(seen), 4)
            out = mp.image_ocr(sid, ids[2], "eng")
            self.assertTrue(out["cached"], "narration then uses the prepared result")
            self.assertEqual(len(seen), 4)

    def test_new_place_or_stop_replaces_obsolete_work(self):
        from backend.ocr_service import ocr_service
        c, app, sid, ids = self._chapter(4)
        real, seen = ocr_service.ocr_image_file, []

        def slow(f, *a, **k):
            seen.append(f)
            time.sleep(0.4)
            return real(f, *a, **k)
        with mock.patch.object(ocr_service, "ocr_image_file", side_effect=slow):
            c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"ocr_lang": "eng"}, headers=app)
            time.sleep(0.15)
            c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"stop": True}, headers=app)
            time.sleep(1.2)
            # 20 Dec: PREPARE_WORKERS pictures are read at once; stop lets the
            # pictures already in progress finish and starts no other.
            self.assertEqual(len(seen), mp.PREPARE_WORKERS, "stopped after the pictures in progress")
            self.assertFalse(mp.prepare_pictures_status(sid)["running"])

    @_testenv.needs_tesseract()
    def test_narration_and_preparation_share_one_ocr_run(self):
        from backend.ocr_service import ocr_service
        c, app, sid, ids = self._chapter(1)
        real, runs = ocr_service.ocr_image_file, []

        def slow(f, *a, **k):
            runs.append(f)
            time.sleep(0.5)
            return real(f, *a, **k)
        with mock.patch.object(ocr_service, "ocr_image_file", side_effect=slow):
            c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"ocr_lang": "eng"}, headers=app)
            time.sleep(0.1)
            out = mp.image_ocr(sid, ids[0], "eng")  # narration reaches the same picture meanwhile
            self._wait(sid)
        self.assertEqual(len(runs), 1, "one Tesseract run, not two")
        self.assertTrue(out["cached"])

    def test_only_the_app_page_may_start_it(self):
        c, app, sid, ids = self._chapter(1)
        r = c.post(f"/api/magic/sessions/{sid}/prepare-pictures", json={"ocr_lang": "eng"}, headers={"Origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
