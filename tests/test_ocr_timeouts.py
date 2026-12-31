"""P2: every Tesseract run has a time limit; a run that reaches it is an
explicit failure that is never saved, and the picture can be read again.

Two kinds of checks:
- the REAL tesseract.exe with a deliberately tiny limit (test-only override
  of the minimum): the process is stopped, nothing is left running, its temp
  files are gone, and the next run works;
- one chosen picture's Tesseract call raising exactly what pytesseract raises
  at its limit (RuntimeError("Tesseract process timeout")), to check caches,
  locks, Retry and the background worker deterministically.
No network. Isolated data dir (_testenv).
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import glob
import json
import os
import shutil
import tempfile
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import psutil
import pytesseract
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import magic_paste as mp
from backend import main as mm
from backend import ocr
from backend import ocr_rerun
from backend.ocr_service import ocr_service

HAVE_TESSERACT = ocr.tesseract_available()
APP = "http://127.0.0.1:5173"
TIMEOUT = "Tesseract process timeout"  # what pytesseract raises at its limit


def setUpModule():
    """These tests are about Tesseract's own runs: the line reader (line_ocr,
    tests/test_line_ocr.py) is switched off, as on a computer without its models."""
    p = mock.patch.dict("os.environ", {"MANGAVERSE_LINE_OCR": "0"})
    p.start()
    unittest.addModuleCleanup(p.stop)


def text_page(label: str, size=(900, 1300), lines=12) -> Image.Image:
    im = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("arial.ttf", 34)
    except OSError:
        f = ImageFont.load_default()
    for i in range(lines):
        d.text((40, 60 + i * 80), f"{label} line {i + 1}: the gate stayed shut all night.", font=f, fill="black")
    return im


def png_bytes(im: Image.Image) -> bytes:
    import io

    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


class TimeoutFor:
    """Patch the Tesseract functions the app uses (the one-run page reading
    and pytesseract's three): calls for which
    ``when(function_name, image)`` is true raise pytesseract's timeout error;
    others run for real.
    Every call is recorded with the limit the app passed."""

    def __init__(self, when):
        self.when = when
        self.calls: list[dict] = []
        self._patches = []

    def __enter__(self):
        for owner, name in ((ocr, "image_to_text_and_data"), (pytesseract, "image_to_string"),
                            (pytesseract, "image_to_data"), (pytesseract, "image_to_osd")):
            real = getattr(owner, name)

            def fake(image, *a, _real=real, _name=name, **k):
                hit = self.when(_name, image)
                self.calls.append({"fn": _name, "size": image.size, "timeout": k.get("timeout"), "stopped": hit})
                if hit:
                    raise RuntimeError(TIMEOUT)
                return _real(image, *a, **k)

            fake.__name__ = name
            p = mock.patch.object(owner, name, fake)
            p.start()
            self._patches.append(p)
        return self

    def __exit__(self, *exc):
        for p in reversed(self._patches):
            p.stop()


# ---------------------------------------------------------------------------
class Settings(unittest.TestCase):
    def test_defaults_and_validation(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ocr.OCR_TIMEOUT_ENV, None)
            os.environ.pop(ocr.OCR_BUBBLE_TIMEOUT_ENV, None)
            self.assertEqual((ocr.ocr_timeout_s(), ocr.ocr_timeout_s("bubble")), (60.0, 20.0))
        for raw, want in {"90": 90.0, "abc": 60.0, "0": 60.0, "1": 60.0, "-3": 60.0, "nan": 60.0, "99999": 60.0}.items():
            with self.subTest(page=raw), mock.patch.dict(os.environ, {ocr.OCR_TIMEOUT_ENV: raw}):
                self.assertEqual(ocr.ocr_timeout_s(), want)
        for raw, want in {"5": 5.0, "0.5": 20.0, "x": 20.0, "1000": 20.0}.items():
            with self.subTest(bubble=raw), mock.patch.dict(os.environ, {ocr.OCR_BUBBLE_TIMEOUT_ENV: raw}):
                self.assertEqual(ocr.ocr_timeout_s("bubble"), want)

    def test_only_pytesseracts_timeout_becomes_ocr_timeout(self):
        def boom(image, **k):
            raise RuntimeError("something else")

        with self.assertRaises(RuntimeError) as cm:
            ocr.tesseract_call(boom, Image.new("RGB", (10, 10)))
        self.assertNotIsInstance(cm.exception, ocr.OcrTimeout)
        self.assertTrue(issubclass(ocr.OcrTimeout, ocr.OcrError), "existing OcrError handlers report it explicitly")


@unittest.skipUnless(HAVE_TESSERACT, "Tesseract not installed")
class RealTesseractIsStopped(unittest.TestCase):
    def test_process_stopped_nothing_left_and_next_run_works(self):
        big = text_page("BIG", size=(2480, 3508), lines=40)
        tmp = tempfile.gettempdir()
        before = set(glob.glob(os.path.join(tmp, "tess_*")))
        with mock.patch.object(ocr, "MIN_OCR_TIMEOUT_S", 0.01), mock.patch.dict(os.environ, {ocr.OCR_TIMEOUT_ENV: "0.2"}), \
                self.assertLogs("mangaverse.ocr", "WARNING") as logs:
            t0 = time.monotonic()
            with self.assertRaises(ocr.OcrTimeout) as cm:
                ocr.ocr_image(big, "eng")
            secs = time.monotonic() - t0
        self.assertLess(secs, 3.0, "stopped right after the limit")
        self.assertIn("did not finish within 0.2 s", str(cm.exception))
        self.assertIn("call=image_to_string kind=page image=2480x3508 lang=eng limit=0.2s", "\n".join(logs.output))
        time.sleep(0.3)
        mine = [p for p in psutil.Process().children(recursive=True) if "tesseract" in p.name().lower()]
        self.assertEqual(mine, [], "no Tesseract process left running")
        self.assertEqual(set(glob.glob(os.path.join(tmp, "tess_*"))) - before, set(), "its temp files were removed")
        text, _lang, _notes = ocr.ocr_image(text_page("OK", lines=3), "eng")
        self.assertIn("OK line 1", text, "the next run (normal limit) reads normally")

    def test_every_tesseract_call_gets_the_limit(self):
        with mock.patch.dict(os.environ, {ocr.OCR_TIMEOUT_ENV: "77", ocr.OCR_BUBBLE_TIMEOUT_ENV: "11"}), \
                TimeoutFor(lambda fn, im: False) as t:
            from tests.fixtures_reading import comic_page

            ocr_service._ocr_pil(comic_page("en", vertical_text=False, colour=True, seed=1), lang="eng")  # noqa: SLF001
        kinds = {(c["fn"], c["timeout"]) for c in t.calls}
        self.assertIn(("image_to_osd", 77.0), kinds)
        self.assertIn(("image_to_text_and_data", 77.0), kinds)
        self.assertNotIn(("image_to_string", 77.0), kinds, "the page is not recognised a second time")
        self.assertNotIn(("image_to_data", 77.0), kinds, "the page is not recognised a second time")
        self.assertIn(("image_to_data", 11.0), kinds, "speech-bubble crops use the bubble limit")
        self.assertTrue(all(c["timeout"] for c in t.calls), "no Tesseract run without a limit")


# ---------------------------------------------------------------------------
@unittest.skipUnless(HAVE_TESSERACT, "Tesseract not installed")
class EveryPathFailsExplicitly(unittest.TestCase):
    """Before P2 each of these ended as a reading with missing or no text."""

    def page(self):
        from tests.fixtures_reading import comic_page

        return comic_page("en", vertical_text=False, colour=True, seed=1)  # has speech bubbles

    def check(self, fn_name, when, two_passes=False):
        im = self.page()
        if two_passes:  # a picture whose two passes read different input keeps them
            im = im.quantize(32)
        with TimeoutFor(lambda fn, x: fn == fn_name and when(x, im)) as t, \
                self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrTimeout):
                ocr_service._ocr_pil(im, lang="eng")  # noqa: SLF001
        self.assertEqual([c["fn"] for c in t.calls if c["stopped"]], [fn_name], "stopped once, then failed")

    def test_rotation_check(self):
        self.check("image_to_osd", lambda x, im: x.size == im.size)

    def test_page_text_and_words_in_one_run(self):
        self.check("image_to_text_and_data", lambda x, im: x.size == im.size)

    def test_page_text(self):
        self.check("image_to_string", lambda x, im: x.size == im.size, two_passes=True)

    def test_page_word_boxes(self):
        self.check("image_to_data", lambda x, im: x.size == im.size, two_passes=True)

    def test_speech_bubble_crop(self):
        """Bubbles are read side by side (28 Dec): each is stopped at most once, none is tried again."""
        im, seen = self.page(), []

        def crop(fn, x):
            if fn != "image_to_data" or x.size == im.size:
                return False
            seen.append(x.tobytes())
            return True
        with TimeoutFor(crop) as t, self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrTimeout):
                ocr_service._ocr_pil(im, lang="eng")  # noqa: SLF001
            time.sleep(0.3)
        self.assertEqual({c["fn"] for c in t.calls if c["stopped"]}, {"image_to_data"})
        self.assertEqual(len(seen), len(set(seen)), "a stopped bubble was read again")

    def test_other_errors_keep_their_existing_behaviour(self):
        im = self.page()
        real = pytesseract.image_to_osd

        def osd_fails(image, *a, **k):
            raise pytesseract.TesseractError(1, "Too few characters")

        with mock.patch.object(pytesseract, "image_to_osd", osd_fails):
            r = ocr_service._ocr_pil(im, lang="eng")  # noqa: SLF001
        self.assertTrue(r.text.strip(), "a failed rotation check still means 'leave the page as it is'")
        del real


# ---------------------------------------------------------------------------
@unittest.skipUnless(HAVE_TESSERACT, "Tesseract not installed")
class MangaReaderPages(unittest.TestCase):
    def setUp(self):
        self.manga_id = uuid.uuid4().hex
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.addCleanup(shutil.rmtree, ocr_service._cache_path(self.manga_id, 1).parent, True)  # noqa: SLF001
        self.img = self.dir / "p1.png"
        text_page("PAGE").save(self.img)

    def test_timeout_saves_nothing_then_retry_reads_and_saves(self):
        with TimeoutFor(lambda fn, x: True), self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrTimeout):
                ocr_service.ocr_page(self.manga_id, 1, self.img, lang="eng")
        self.assertFalse(ocr_service._cache_path(self.manga_id, 1).exists(), "no (empty) reading saved")  # noqa: SLF001
        r = ocr_service.ocr_page(self.manga_id, 1, self.img, lang="eng")
        self.assertIn("PAGE line 1", r.text)
        self.assertTrue(ocr_service._cache_path(self.manga_id, 1).exists())  # noqa: SLF001

    def test_forced_reread_that_times_out_keeps_the_saved_and_corrected_reading(self):
        ocr_service.ocr_page(self.manga_id, 1, self.img, lang="eng")
        path = ocr_service._cache_path(self.manga_id, 1)  # noqa: SLF001
        saved = json.loads(path.read_text(encoding="utf-8"))
        saved["text"] = "Corrected by the reader."
        saved["notes"] = list(saved.get("notes") or []) + [ocr_rerun.CORRECTED_NOTE]
        path.write_text(json.dumps(saved), encoding="utf-8")
        before = path.read_bytes()
        with TimeoutFor(lambda fn, x: True), self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrTimeout):
                ocr_service.ocr_page(self.manga_id, 1, self.img, lang="eng", use_cache=False, force=True)
        self.assertEqual(path.read_bytes(), before, "the corrected reading is untouched")

    def test_rerun_job_records_the_page_and_continues_with_the_next(self):
        imgs = {1: self.img, 2: self.dir / "p2.png", 3: self.dir / "p3.png"}
        text_page("SECOND", size=(910, 1300)).save(imgs[2])  # its own size: only this page times out
        text_page("THIRD").save(imgs[3])
        with TimeoutFor(lambda fn, x: x.size == (910, 1300)), self.assertLogs("mangaverse.ocr", "WARNING"):
            ocr_rerun.start(self.manga_id, 3, resume=False, lang="eng", direction="ltr", page_image=imgs.__getitem__,
                            ocr_page=ocr_service.ocr_page, load_cache=ocr_service._load_cache)  # noqa: SLF001
            for _ in range(300):
                st = ocr_rerun.status(self.manga_id)
                if st.get("state") not in ("running", None):
                    break
                time.sleep(0.2)
        self.assertEqual(st["state"], "completed_with_errors", st)
        self.assertEqual(sorted(st["done_pages"]), [1, 3], "pages after the failed one were still read")
        self.assertIn("did not finish within", st["failed"]["2"])
        self.assertFalse(ocr_service._cache_path(self.manga_id, 2).exists())  # noqa: SLF001


# ---------------------------------------------------------------------------
@unittest.skipUnless(HAVE_TESSERACT, "Tesseract not installed")
class MagicPictures(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.addCleanup(shutil.rmtree, mp.MAGIC_DIR / self.sid, True)
        sizes = [(900, 1300), (910, 1300), (900, 1300)]  # the 2nd picture has its own size: it times out
        files = [("files", (f"p{i}.png", png_bytes(text_page(f"PIC{i}", size=sz)), "image/png"))
                 for i, sz in enumerate(sizes, 1)]
        ses = self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 3})},
                          files=files, headers={"Origin": APP}).json()["session"]
        self.bids = [b["id"] for b in mp.reading_order(mp.load(self.sid)) if b["kind"] == "image"]
        self.assertEqual(len(self.bids), 3, ses.get("blocks"))
        self.slow = lambda fn, x: x.size == (910, 1300)

    def ocr_cache(self, bid):
        s = mp.load(self.sid)
        return mp._ocr_cache(self.sid, mp._block(s, bid), s, "eng")[0]  # noqa: SLF001

    def test_timeout_saves_nothing_releases_the_lock_and_retry_works(self):
        bid = self.bids[1]
        with TimeoutFor(self.slow), self.assertLogs("mangaverse.ocr", "WARNING"):
            with self.assertRaises(ocr.OcrTimeout):
                mp.image_ocr(self.sid, bid, "eng")
        self.assertFalse(self.ocr_cache(bid).exists(), "no (empty) reading saved")
        s = mp.load(self.sid)
        key = mp._ocr_cache(self.sid, mp._block(s, bid), s, "eng")[1]  # noqa: SLF001
        self.assertFalse(mp._lock(f"{self.sid}:ocr:{key}").locked(), "the picture's OCR lock was released")  # noqa: SLF001
        r = mp.image_ocr(self.sid, bid, "eng")  # Retry, normal limits
        self.assertIn("PIC2 line 1", r["text"])
        self.assertTrue(self.ocr_cache(bid).exists())

    def test_narration_reports_the_timeout_instead_of_reading_nothing(self):
        bid = self.bids[1]
        with TimeoutFor(self.slow), self.assertLogs("mangaverse.ocr", "WARNING"):
            r = mp.narrate_image(self.sid, bid, "en", False)
        self.assertEqual((r["ok"], r["error_code"]), (False, "ocr_timeout"))
        self.assertIn("did not finish within", r["error"])
        again = mp.narrate_image(self.sid, bid, "en", False)  # Retry
        self.assertTrue(again["ok"], again)
        self.assertIn("PIC2", again["spoken"])

    def test_http_endpoint_answers_with_an_explicit_error(self):
        with TimeoutFor(self.slow), self.assertLogs("mangaverse.ocr", "WARNING"):
            resp = self.c.post(f"/api/magic/sessions/{self.sid}/blocks/{self.bids[1]}/ocr?lang=eng",
                               headers={"Origin": APP})
        self.assertEqual(resp.status_code, 504)
        self.assertEqual(resp.json()["error_code"], "ocr_timeout")

    def test_background_worker_continues_after_a_failed_picture(self):
        first = mp.image_ocr(self.sid, self.bids[0], "eng")  # already read: must stay as it is
        before = self.ocr_cache(self.bids[0]).read_bytes()
        with TimeoutFor(self.slow), self.assertLogs("mangaverse.ocr", "WARNING"):
            mp.prepare_pictures_in_background(self.sid, "eng", None)
            for _ in range(600):
                st = dict(mp._prep["status"] or {})  # noqa: SLF001
                if not st.get("running"):
                    break
                time.sleep(0.1)
        self.assertFalse(st.get("running"), st)
        self.assertEqual((st["done"], st["failed"]), (1, 1), st)
        self.assertTrue(self.ocr_cache(self.bids[2]).exists(), "the picture after the failed one was read")
        self.assertFalse(self.ocr_cache(self.bids[1]).exists(), "nothing saved for the failed picture")
        self.assertEqual(self.ocr_cache(self.bids[0]).read_bytes(), before, "an earlier reading is untouched")
        self.assertIn("PIC1", first["text"])
        # The worker is free again: a new request prepares the failed picture.
        mp.prepare_pictures_in_background(self.sid, "eng", self.bids[1])
        for _ in range(600):
            st = dict(mp._prep["status"] or {})  # noqa: SLF001
            if not st.get("running"):
                break
            time.sleep(0.1)
        self.assertTrue(self.ocr_cache(self.bids[1]).exists(), st)


class EmbeddedPdfImages(unittest.TestCase):
    def test_a_stopped_image_fails_the_page_instead_of_being_skipped(self):
        def stopped(data, lang):
            raise ocr.OcrTimeout("Text recognition (OCR) did not finish within 60 s, so it was stopped.")

        with mock.patch.object(mm, "ocr_image_bytes", stopped):
            with self.assertRaises(ocr.OcrTimeout):
                mm._ocr_embedded_page_images([b"img"], "eng")  # noqa: SLF001

    def test_unreadable_images_are_still_skipped_with_a_note(self):
        def bad(data, lang):
            raise ocr.OcrError("Cannot decode image")

        with mock.patch.object(mm, "ocr_image_bytes", bad):
            text, _lang, notes = mm._ocr_embedded_page_images([b"img"], "eng")  # noqa: SLF001
        self.assertEqual(text, "")
        self.assertIn("Skipping undecodable/un-OCR-able image", notes[0])


if __name__ == "__main__":
    unittest.main()
