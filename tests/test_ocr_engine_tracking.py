"""OCR engine tracking and the PP-OCR gate (stage 2, 2026-12-14).

Every new OCR result records its engine; results saved before that keep
loading (engine None = not recorded) and are never rewritten by reading;
a saved reading is served whichever reader the app had chosen for it; a book
re-run never resumes with a different engine; PP-OCR is off in the app and
refuses every language except Japanese and Simplified Chinese.
Isolated data dir; Tesseract is mocked except where marked.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import book_language, main as mm, ocr, ocr_rerun, ppocr_engine
from backend.ocr import OcrError
from backend.ocr_service import OcrPageResult, OcrWord, ocr_service

ORIGIN = {"Origin": "http://127.0.0.1:5173"}


def png() -> bytes:
    # A picture no other test imports (the library refuses duplicate imports).
    b = io.BytesIO()
    im = Image.new("RGB", (310, 410), "white")
    ImageDraw.Draw(im).rectangle((20, 20, 60, 90), fill=(12, 34, 56))
    im.save(b, "PNG")
    return b.getvalue()


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = TestClient(mm.app)
        r = cls.c.post("/api/library/import", files=[("files", ("engine_test.png", png(), "image/png"))], headers=ORIGIN)
        r.raise_for_status()
        cls.mid = r.json()["manga_id"]
        cls.img = mm._ensure_page_image(mm.library_service.get(cls.mid), 1)  # noqa: SLF001

    def save(self, engine=None, text="old text"):
        ocr_service._save_cache(OcrPageResult(page_number=1, text=text, lang="jpn", engine=engine,  # noqa: SLF001
                                              engine_info={"engine": engine} if engine else None), self.mid)


class Gate(unittest.TestCase):
    def test_only_japanese_and_simplified_chinese(self):
        for lang in ("jpn", "chi_sim"):
            self.assertTrue(ppocr_engine.supports(lang), lang)
        for lang in ("chi_tra", "kor", "eng", "hin", "eng+hin", "jpn+eng", "jpn_vert", "", None):
            self.assertFalse(ppocr_engine.supports(lang), lang)
            with self.assertRaises(ppocr_engine.PpocrUnavailable):
                ppocr_engine.engine_for(lang)

    def test_disabled_in_the_app(self):
        self.assertFalse(ppocr_engine.ENABLED)

    def test_a_changed_model_file_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            for rel in ("det/inference.onnx", "rec/inference.onnx"):
                (Path(d) / rel).parent.mkdir(parents=True, exist_ok=True)
                (Path(d) / rel).write_bytes(b"x")
            (Path(d) / "SHA256SUMS").write_text("0" * 64 + " *det/inference.onnx\n" + "0" * 64 + " *rec/inference.onnx\n")
            with mock.patch.object(ppocr_engine, "MODEL_DIR", Path(d)):
                with self.assertRaises(ppocr_engine.PpocrUnavailable):
                    ppocr_engine.PPOCR("rec")


class Tracking(Base):
    def test_old_results_load_and_are_not_rewritten_by_reading(self):
        p = ocr_service._cache_path(self.mid, 1)  # noqa: SLF001
        p.write_text(json.dumps({"page_number": 1, "text": "from before", "lang": "eng"}), encoding="utf-8")
        before = p.read_bytes()
        r = self.c.get(f"/api/library/{self.mid}/pages/1/ocr").json()
        self.assertEqual(r["text"], "from before")
        self.assertIsNone(r["engine"])
        self.assertEqual(p.read_bytes(), before)
        d = self.c.get(f"/api/library/{self.mid}/ocr/engines").json()
        self.assertEqual(d["engines"], {"not recorded": 1})
        self.assertFalse(d["mixed"])

    def test_engine_round_trips_through_the_cache_and_api(self):
        self.save("tesseract")
        r = self.c.get(f"/api/library/{self.mid}/pages/1/ocr").json()
        self.assertEqual((r["engine"], r["engine_info"]), ("tesseract", {"engine": "tesseract"}))

    def test_a_correction_keeps_the_engine_of_the_reading(self):
        self.save("tesseract")
        r = self.c.post(f"/api/library/{self.mid}/pages/1/ocr/correct", json={"corrected_text": "fixed"},
                        headers=ORIGIN).json()
        self.assertEqual(r["engine"], "tesseract")
        self.assertEqual(ocr_service._load_cache(self.mid, 1).engine, "tesseract")  # noqa: SLF001

    def test_a_correction_is_replaced_only_when_asked_to(self):
        """28 Dec: "Re-OCR" of one page wrote over the reader's own text without a word."""
        self.save("tesseract")
        url = f"/api/library/{self.mid}/pages/1/ocr"
        self.c.post(f"{url}/correct", json={"corrected_text": "mine"}, headers=ORIGIN)
        new = OcrPageResult(page_number=1, text="new", source="ocr", lang="eng")
        with mock.patch.object(ocr_service, "tesseract_available", return_value=True), \
             mock.patch.object(ocr_service, "ocr_page", return_value=new) as run:
            r = self.c.post(f"{url}?lang=eng&force=true", headers=ORIGIN)
            self.assertEqual((r.status_code, run.called), (409, False))
            self.assertEqual(self.c.get(url).json()["text"], "mine")
            r = self.c.post(f"{url}?lang=eng&force=true&replace_correction=true", headers=ORIGIN)
            self.assertEqual((r.status_code, r.json()["text"]), (200, "new"))

    def test_a_saved_reading_is_served_whichever_reader_made_it(self):
        """Since 28 Dec the app itself chooses the reader page by page (line_ocr or
        Tesseract): a page is not read again because the other one made it."""
        for engine in ("ppocr", "tesseract"):
            self.save(engine, text=f"{engine} text")
            with mock.patch.object(ocr_service, "ocr_image_file") as run:
                r = ocr_service.ocr_page(self.mid, 1, self.img, lang="jpn", use_cache=True)
            self.assertFalse(run.called)
            self.assertEqual((r.text, r.engine), (f"{engine} text", engine))

    def test_ppocr_page_ocr_is_refused_while_disabled_and_for_other_languages(self):
        with self.assertRaises(OcrError):
            ocr_service.ocr_page(self.mid, 1, self.img, lang="jpn", force=True, engine="ppocr")
        with mock.patch.object(ppocr_engine, "ENABLED", True):
            for lang in ("kor", "chi_tra", "eng", "eng+hin"):
                with self.assertRaises(OcrError):
                    ocr_service.ocr_page(self.mid, 1, self.img, lang=lang, force=True, engine="ppocr")
        with self.assertRaises(OcrError):
            ocr_service.ocr_page(self.mid, 1, self.img, lang="jpn", force=True, engine="other")

    def test_mixed_engines_are_reported(self):
        self.save("tesseract")
        with mock.patch.object(mm, "_total_page_count", return_value=2):
            ocr_service._save_cache(OcrPageResult(page_number=2, text="x", engine="ppocr"), self.mid)  # noqa: SLF001
            d = self.c.get(f"/api/library/{self.mid}/ocr/engines").json()
        self.assertTrue(d["mixed"])
        self.assertEqual(d["pages"], {"tesseract": [1], "ppocr": [2]})
        ocr_service._cache_path(self.mid, 2).unlink()  # noqa: SLF001

    def test_rerun_plan_shows_the_book_language(self):
        book_language.set_choice(self.mid, "ko")
        try:
            plan = self.c.get(f"/api/library/{self.mid}/ocr/rerun").json()["plan"]
            self.assertEqual(plan["lang"], "kor")
        finally:
            book_language.set_choice(self.mid, None)


class Rerun(unittest.TestCase):
    # Ids no other test uses; job files removed afterwards (shared test data dir).
    def tearDown(self):
        for mid in ("7" * 32, "8" * 32):
            ocr_rerun._path(mid).unlink(missing_ok=True)  # noqa: SLF001

    def test_resume_never_mixes_engines(self):
        mid = "7" * 32
        ocr_rerun._write(mid, {"state": "cancelled", "engine": "ppocr", "done_pages": [1]})  # noqa: SLF001
        with self.assertRaises(RuntimeError):
            ocr_rerun.start(mid, 3, resume=True, lang="jpn", direction="rtl", page_image=lambda n: Path("x"),
                            ocr_page=lambda *a, **k: None, load_cache=lambda *a: None)

    def test_old_job_without_engine_counts_as_tesseract(self):
        mid = "8" * 32
        ocr_rerun._write(mid, {"state": "cancelled", "done_pages": [1, 2, 3]})  # noqa: SLF001
        job = ocr_rerun.start(mid, 3, resume=True, lang="eng", direction="ltr", page_image=lambda n: Path("x"),
                              ocr_page=lambda *a, **k: None, load_cache=lambda *a: None)
        self.assertEqual(job["engine"], "tesseract")


@unittest.skipUnless(ocr.tesseract_available(), "Tesseract not installed")
class RealTesseract(unittest.TestCase):
    def test_a_real_reading_records_tesseract_and_its_version(self):
        im = Image.new("RGB", (600, 120), "white")
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 40)
        except OSError:
            font = ImageFont.load_default()
        ImageDraw.Draw(im).text((20, 30), "Hello reader", fill="black", font=font)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "t.png"
            im.save(p)
            with mock.patch.dict(_os.environ, {"MANGAVERSE_LINE_OCR": "0"}):
                r = ocr_service.ocr_image_file(p, "eng")
        self.assertEqual(r.engine, "tesseract")
        self.assertIn("tesseract", (r.engine_info or {}).get("version", "").lower())


if __name__ == "__main__":
    unittest.main()
