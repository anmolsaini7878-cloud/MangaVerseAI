"""Magic Copy-Paste: an OCR run that FAILED is never saved as an empty reading.

A failed run (Tesseract crashed, could not start, missing, or failed while
finding word positions) is an explicit, retryable error; nothing is saved, the
picture's lock is released and Retry reads it again. A picture that Tesseract
read without finding any text is still a normal, saved, empty reading.

The "process crash" checks run a REAL process that exits with an error: the
app's Tesseract command is pointed at a program that fails on the picture
(python.exe cannot run a PNG), through pytesseract's real code path; it is
then pointed back at the real Tesseract ("available again"). Other failures
are raised at the pytesseract call. No network. Isolated data dir (_testenv).
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import sys
import time
import unittest
from contextlib import contextmanager
from unittest import mock

import pytesseract
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import magic_paste as mp
from backend import main as mm
from backend import ocr
from backend import ocr_service as ocr_service_module
from backend.ocr_service import ocr_service

HAVE_TESSERACT = ocr.tesseract_available()
APP = "http://127.0.0.1:5173"
CRASH_SIZE = (910, 1300)  # the picture that fails, where a test fails only one


def setUpModule():
    """These tests are about Tesseract's own runs: the line reader (line_ocr,
    tests/test_line_ocr.py) is switched off, as on a computer without its models."""
    p = mock.patch.dict("os.environ", {"MANGAVERSE_LINE_OCR": "0"})
    p.start()
    unittest.addModuleCleanup(p.stop)


def text_picture(label: str, size=(900, 1300)) -> bytes:
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("arial.ttf", 34)
    except OSError:
        f = ImageFont.load_default()
    for i in range(8):
        d.text((40, 60 + i * 80), f"{label} line {i + 1}: the gate stayed shut.", font=f, fill="black")
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def blank_picture(size=(900, 1300)) -> bytes:
    b = io.BytesIO()
    Image.new("RGB", size, "white").save(b, "PNG")
    return b.getvalue()


@contextmanager
def tesseract_is_a_failing_program():
    """The app's Tesseract command runs a program that exits with an error."""
    def failing() -> str:
        pytesseract.pytesseract.tesseract_cmd = sys.executable
        return sys.executable

    try:
        with mock.patch.object(ocr, "tesseract_cmd", failing):
            yield
    finally:
        ocr.tesseract_cmd()  # Tesseract "available again": pytesseract points at the real one


@contextmanager
def fails(fn_name: str, exc: BaseException, when=lambda image: True):
    real = getattr(pytesseract, fn_name)

    def fake(image, *a, **k):
        if when(image):
            raise exc
        return real(image, *a, **k)

    # The page is read in one run first; when that run fails, the two separate
    # passes run and report the failure - so the one run fails here as well.
    one = ocr.image_to_text_and_data

    def one_run(image, *a, **k):
        if when(image):
            raise exc
        return one(image, *a, **k)

    with mock.patch.object(pytesseract, fn_name, fake), mock.patch.object(ocr, "image_to_text_and_data", one_run):
        yield


@unittest.skipUnless(HAVE_TESSERACT, "Tesseract not installed")
class MagicOcrFailures(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.addCleanup(shutil.rmtree, mp.MAGIC_DIR / self.sid, True)
        pics = [text_picture("PIC1"), text_picture("PIC2", CRASH_SIZE), text_picture("PIC3"), blank_picture((920, 1300))]
        files = [("files", (f"p{i}.png", data, "image/png")) for i, data in enumerate(pics, 1)]
        self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": len(pics)})},
                    files=files, headers={"Origin": APP})
        self.bids = [b["id"] for b in mp.reading_order(mp.load(self.sid)) if b["kind"] == "image"]
        self.assertEqual(len(self.bids), 4)
        self.crashing = lambda image: image.size == CRASH_SIZE

    def cache(self, bid):
        s = mp.load(self.sid)
        return mp._ocr_cache(self.sid, mp._block(s, bid), s, "eng")  # noqa: SLF001

    def lock_free(self, bid):
        return not mp._lock(f"{self.sid}:ocr:{self.cache(bid)[1]}").locked()  # noqa: SLF001

    def assert_failed_then_retry_works(self, bid, label):
        self.assertFalse(self.cache(bid)[0].exists(), "nothing saved for the failed run (no empty reading)")
        self.assertTrue(self.lock_free(bid), "the picture's OCR lock was released")
        r = mp.image_ocr(self.sid, bid, "eng")  # Retry, OCR working again
        self.assertFalse(r["cached"])
        self.assertIn(f"{label} line 1", r["text"])
        self.assertTrue(self.cache(bid)[0].exists())

    # -- the bug ------------------------------------------------------------
    def test_real_process_crash_is_an_error_not_an_empty_reading_and_retry_recovers(self):
        bid = self.bids[1]
        with tesseract_is_a_failing_program(), self.assertLogs("mangaverse.ocr", "WARNING") as logs:
            with self.assertRaises(ocr.OcrError) as cm:
                mp.image_ocr(self.sid, bid, "eng")
        self.assertNotIsInstance(cm.exception, ocr.OcrTimeout)
        self.assertIn("Tesseract failed", str(cm.exception), "the real process exited with an error")
        self.assertIn(f"block={bid}", "\n".join(logs.output))
        self.assert_failed_then_retry_works(bid, "PIC2")

    def test_other_non_timeout_failures(self):
        cases = {
            "crash exit code (text pass)": ("image_to_string", pytesseract.TesseractError(3221225477, "crashed")),
            "could not start": ("image_to_string", OSError("cannot start tesseract.exe")),
            "not found": ("image_to_string", pytesseract.TesseractNotFoundError()),
            "failure finding word positions": ("image_to_data", pytesseract.TesseractError(1, "crashed")),
            "unexpected error": ("image_to_string", RuntimeError("something else broke")),
        }
        for name, (fn, exc) in cases.items():
            with self.subTest(name), fails(fn, exc, self.crashing), self.assertLogs("mangaverse.ocr", "WARNING"):
                with self.assertRaises(ocr.OcrError):
                    mp.image_ocr(self.sid, self.bids[1], "eng")
                self.assertFalse(self.cache(self.bids[1])[0].exists(), name)
                self.assertTrue(self.lock_free(self.bids[1]), name)
        self.assert_failed_then_retry_works(self.bids[1], "PIC2")

    def test_tesseract_not_available_is_an_error_not_an_empty_reading(self):
        with mock.patch.object(ocr_service_module, "tesseract_available", return_value=False), \
                self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrError):
                mp.image_ocr(self.sid, self.bids[1], "eng")
        self.assert_failed_then_retry_works(self.bids[1], "PIC2")

    # -- a real blank picture stays a normal reading ---------------------------
    def test_blank_picture_is_a_saved_empty_reading(self):
        bid = self.bids[3]
        with self.assertNoLogs("mangaverse.ocr", "WARNING"):
            r = mp.image_ocr(self.sid, bid, "eng")
        self.assertEqual((r["text"].strip(), r["cached"]), ("", False))
        self.assertTrue(self.cache(bid)[0].exists(), "a picture without text is a valid, saved reading")
        self.assertTrue(mp.image_ocr(self.sid, bid, "eng")["cached"], "and is not read again")
        n = mp.narrate_image(self.sid, bid, "en", False)
        self.assertEqual((n["ok"], n["error_code"]), (False, "needs_ai"), "unchanged: no text -> needs AI")
        # 20 Dec: the reason is named - no text found, not "unreadable".
        self.assertEqual(n["reason"], "no_text")
        self.assertIn("no text found by the English text recognition", n["error"])

    def test_empty_reading_from_older_rules_is_read_once_more(self):
        # An empty reading saved before the single-bubble rule (no "rules")
        # is read again once; afterwards it is a normal saved reading.
        bid = self.bids[3]
        mp.image_ocr(self.sid, bid, "eng")
        f = self.cache(bid)[0]
        d = json.loads(f.read_text(encoding="utf-8"))
        d.pop("rules", None)
        f.write_text(json.dumps(d), encoding="utf-8")
        self.assertFalse(mp.image_ocr(self.sid, bid, "eng")["cached"])
        self.assertTrue(mp.image_ocr(self.sid, bid, "eng")["cached"])

    # -- narration, endpoint, saved results -----------------------------------
    def test_narration_reports_ocr_failed_and_retry_narrates(self):
        bid = self.bids[1]
        with fails("image_to_string", pytesseract.TesseractError(1, "crashed"), self.crashing), \
                self.assertLogs("mangaverse.ocr", "WARNING"):
            r = mp.narrate_image(self.sid, bid, "en", False)
        self.assertEqual((r["ok"], r["error_code"]), (False, "ocr_failed"))
        self.assertIn("press Retry", r["error"])
        again = mp.narrate_image(self.sid, bid, "en", False)
        self.assertTrue(again["ok"], again)
        self.assertIn("PIC2", again["spoken"])

    def test_http_endpoint_answers_with_an_explicit_retryable_error(self):
        with fails("image_to_string", pytesseract.TesseractError(1, "crashed"), self.crashing), \
                self.assertLogs("mangaverse.ocr", "WARNING"):
            resp = self.c.post(f"/api/magic/sessions/{self.sid}/blocks/{self.bids[1]}/ocr?lang=eng",
                               headers={"Origin": APP})
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(resp.json()["error_code"], "ocr_failed")
        self.assertIn("press retry", resp.json()["detail"].lower())

    def test_failed_reread_keeps_the_saved_reading_and_its_ai_order(self):
        bid = self.bids[1]
        mp.image_ocr(self.sid, bid, "eng")
        path = self.cache(bid)[0]
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["ai_order"] = {"order": [1], "accepted": True}  # stored next to the reading by the AI order check
        path.write_text(json.dumps(saved), encoding="utf-8")
        before = path.read_bytes()
        with tesseract_is_a_failing_program(), self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrError):
                mp.image_ocr(self.sid, bid, "eng", force=True)
        self.assertEqual(path.read_bytes(), before, "the valid saved reading is untouched")
        self.assertTrue(mp.image_ocr(self.sid, bid, "eng")["cached"])

    # -- readings saved by the old bug ---------------------------------------------
    def test_failure_saved_by_the_old_code_is_read_again_but_a_real_blank_is_kept(self):
        bad_bid, blank_bid = self.bids[1], self.bids[3]
        old = {"text": "", "lang": "eng", "confidence": None, "layout": None,
               "notes": ["Tesseract failed: (1, 'crashed')"]}
        bad = self.cache(bad_bid)[0]
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text(json.dumps(old), encoding="utf-8")
        mp.image_ocr(self.sid, blank_bid, "eng")  # a real empty reading
        r = mp.image_ocr(self.sid, bad_bid, "eng")
        self.assertFalse(r["cached"], "the saved failure was not used")
        self.assertIn("PIC2 line 1", r["text"])
        self.assertIn("PIC2", json.loads(bad.read_text(encoding="utf-8"))["text"], "replaced by the real reading")
        self.assertTrue(mp.image_ocr(self.sid, blank_bid, "eng")["cached"], "a real blank reading is kept")
        self.assertTrue(mp._ocr_cache_usable(self.cache(blank_bid)[0]))  # noqa: SLF001
        bad.write_text(json.dumps(old), encoding="utf-8")
        self.assertFalse(mp._ocr_cache_usable(bad), "background preparation reads it again")  # noqa: SLF001
        for note in ("Tesseract invocation failed: x", "Tesseract is not available on this machine",
                     "Tesseract executable not found. Install Tesseract 5.x locally"):
            self.assertTrue(mp._failed_reading({"text": "", "notes": [note]}), note)  # noqa: SLF001
        self.assertFalse(mp._failed_reading({"text": "", "notes": ["Page looked rotated"],  # noqa: SLF001
                                             "rules": mp.EMPTY_READING_RULES}))
        # 20 Dec: an empty reading saved before the single-bubble rule is read once more.
        self.assertTrue(mp._failed_reading({"text": "", "notes": ["Page looked rotated"]}))  # noqa: SLF001
        self.assertFalse(mp._failed_reading({"text": "words", "notes": ["Tesseract failed: x"]}))  # noqa: SLF001

    # -- background preparation -----------------------------------------------------
    def wait_prep(self):
        for _ in range(900):
            st = dict(mp._prep["status"] or {})  # noqa: SLF001
            if not st.get("running"):
                return st
            time.sleep(0.1)
        self.fail(f"background preparation did not end: {st}")

    def test_background_preparation_continues_after_a_failed_picture_and_recovers(self):
        mp.image_ocr(self.sid, self.bids[0], "eng")
        before = self.cache(self.bids[0])[0].read_bytes()
        with fails("image_to_string", pytesseract.TesseractError(1, "crashed"), self.crashing), \
                self.assertLogs("mangaverse.ocr", "WARNING"):
            mp.prepare_pictures_in_background(self.sid, "eng", None)
            st = self.wait_prep()
        self.assertEqual((st["total"], st["done"], st["failed"]), (3, 2, 1), st)
        self.assertFalse(self.cache(self.bids[1])[0].exists(), "nothing saved for the failed picture")
        self.assertTrue(self.cache(self.bids[2])[0].exists(), "the picture after it was read")
        self.assertTrue(self.cache(self.bids[3])[0].exists(), "the blank picture is a normal reading")
        self.assertEqual(self.cache(self.bids[0])[0].read_bytes(), before, "an earlier reading is untouched")
        st2 = mp.prepare_pictures_in_background(self.sid, "eng", None)  # OCR working again
        self.assertEqual(st2["total"], 1, "only the failed picture is left to prepare")
        self.wait_prep()
        self.assertIn("PIC2", json.loads(self.cache(self.bids[1])[0].read_text(encoding="utf-8"))["text"])


@unittest.skipUnless(HAVE_TESSERACT, "Tesseract not installed")
class OtherReadersUnchanged(unittest.TestCase):
    def test_non_strict_reading_keeps_its_existing_empty_result_with_a_note(self):
        img = Image.open(io.BytesIO(text_picture("X"))).convert("RGB")
        with tesseract_is_a_failing_program():
            r = ocr_service._ocr_pil(img, lang="eng")  # noqa: SLF001 - Manga Reader / Story path
        self.assertEqual((r.text, r.source), ("", "none"))
        self.assertTrue(r.notes and r.notes[0].startswith("Tesseract failed"))
        r2 = ocr_service._ocr_pil(img, lang="eng")  # noqa: SLF001
        self.assertIn("X line 1", r2.text)


if __name__ == "__main__":
    unittest.main()
