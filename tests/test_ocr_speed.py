"""Faster reading of a page without another result (28 Dec 2026): the reading runs
beside the language check, bubbles are read side by side, quick model copies."""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import random
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image, ImageDraw

import pytesseract
from backend import main as mm, page_language as pl
from backend.library import library_service
from backend import book_language, bubble_ocr, ocr, ocr_service as module, quick_models
from backend.ocr_service import OcrPageResult, OcrWord, ocr_service
from test_page_language import Library, page, ready, words

FOUND = lambda lang, model: {"languages": [lang], "ocr_lang": model, "confidence": "high", "note": "n", "version": 1}  # noqa: E731


def setUpModule():
    """These tests are about Tesseract's own runs: the line reader (line_ocr,
    tests/test_line_ocr.py) is switched off, as on a computer without its models."""
    p = mock.patch.dict("os.environ", {"MANGAVERSE_LINE_OCR": "0"})
    p.start()
    unittest.addModuleCleanup(p.stop)


class QuickModels(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "tessdata"
        self.src.mkdir()
        (self.src / "eng.traineddata").write_bytes(b"x" * 50)
        self.quick = quick_models.folder(self.src)
        self.quick.mkdir()
        (self.quick / "eng.traineddata").write_bytes(b"y" * 9)
        self.record({"eng.traineddata": {"source_size": 50, "size": 9}})

    def record(self, d):
        (self.quick / quick_models.RECORD).write_text(json.dumps(d), encoding="utf-8")

    def test_used_only_while_they_match_the_models(self):
        self.assertEqual(quick_models.usable(self.src), self.quick)
        (self.src / "kor.traineddata").write_bytes(b"new")
        self.assertIsNone(quick_models.usable(self.src), "a model was added")
        (self.src / "kor.traineddata").unlink()
        (self.src / "eng.traineddata").write_bytes(b"x" * 51)
        self.assertIsNone(quick_models.usable(self.src), "a model was replaced")

    def test_damaged_or_missing_copies_are_not_used(self):
        (self.quick / "eng.traineddata").write_bytes(b"y")
        self.assertIsNone(quick_models.usable(self.src))
        (self.quick / "eng.traineddata").write_bytes(b"y" * 9)
        for bad in ({}, {"eng.traineddata": {}}, [1]):
            self.record(bad)
            self.assertIsNone(quick_models.usable(self.src), bad)
        (self.quick / quick_models.RECORD).unlink()
        self.assertIsNone(quick_models.usable(self.src))


class QuickRun(unittest.TestCase):
    def test_chinese_is_read_with_the_original_models(self):
        with mock.patch.object(ocr, "QUICK_MODELS", frozenset({"jpn", "jpn_vert", "kor", "chi_sim", "chi_sim_vert", "chi_tra"})):
            for lang in ("chi_sim+chi_sim_vert", "chi_tra", "eng", "jpn+chi_sim"):
                self.assertEqual(ocr.quick_run(lang, "--psm 6"), (lang, "--psm 6"))
            self.assertIn("_int/kor", ocr.quick_run("kor")[0])
            self.assertIn("tessedit_load_sublangs=", ocr.quick_run("jpn+jpn_vert")[1])


class Beside(Library):
    """The page before says the likely language; the check still decides."""

    def two(self, before: str, model: str) -> str:
        # (1300 px wide: the check looks at a smaller copy, so its run is not the reading.)
        mid = self.book(Image.new("RGB", (300, 400), "white"), Image.new("RGB", (1300, 1700), "white"))
        ocr_service._save_cache(OcrPageResult(page_number=1, text="x", lang=model, words=words("x"), engine="tesseract",
                                              language=FOUND(before, model)), mid)
        return mid

    def run_page(self, mid, found, reader):
        with mock.patch.object(ocr_service, "page_language", return_value=found) as check, \
                mock.patch.object(ocr_service, "ocr_image_file", side_effect=reader) as run:
            d = self.read(mid, 2)
        return d, check.call_count, [c.args[1] if len(c.args) > 1 else c.kwargs.get("lang") for c in run.call_args_list]

    @staticmethod
    def reader(_path, lang=None, *, strict=False):
        return OcrPageResult(page_number=0, text=f"read as {lang}", lang=lang, words=words(f"read as {lang}"), engine="tesseract")

    @_testenv.needs_tesseract()
    def test_the_same_language_is_read_once(self):
        d, checks, runs = self.run_page(self.two("ja", "jpn"), FOUND("ja", "jpn"), self.reader)
        self.assertEqual((d["lang"], checks, runs), ("jpn", 1, ["jpn"]))

    @_testenv.needs_tesseract()
    def test_another_language_is_read_in_that_language(self):
        d, checks, runs = self.run_page(self.two("ja", "jpn"), FOUND("ko", "kor"), self.reader)
        self.assertEqual((d["lang"], d["language"]["languages"], checks, runs[-1]), ("kor", ["ko"], 1, "kor"))
        self.assertNotIn("jpn", d["text"])

    @_testenv.needs_tesseract()
    def test_a_failed_early_run_does_not_lose_the_page(self):
        seen = []

        def reader(path, lang=None, *, strict=False):
            seen.append(strict)
            if strict:
                raise ocr.OcrError("failed")
            return self.reader(path, lang)
        d, _checks, _runs = self.run_page(self.two("ja", "jpn"), FOUND("ja", "jpn"), reader)
        self.assertEqual((d["lang"], d["cached"], seen), ("jpn", False, [True, False]))

    @_testenv.needs_tesseract()
    def test_a_stopped_run_is_an_error_not_an_empty_page(self):
        mid = self.two("ja", "jpn")
        with mock.patch.object(ocr_service, "page_language", return_value=FOUND("ja", "jpn")), \
                mock.patch.object(ocr_service, "ocr_image_file", side_effect=ocr.OcrTimeout("stopped")):
            r = self.c.post(f"/api/library/{mid}/pages/2/ocr?lang=auto", headers={"origin": "http://127.0.0.1:5173"})
        self.assertEqual(r.status_code, 422)
        self.assertIsNone(ocr_service._load_cache(mid, 2))

    @_testenv.needs_tesseract()
    def test_letters_nobody_is_sure_of_are_not_shown_as_text(self):
        none = {"languages": [], "ocr_lang": None, "confidence": "none", "note": "No language.", "version": 1, "empty": False}
        for conf, text in ((45, ""), (95, "read as eng+hin")):
            mid = self.book(Image.new("RGB", (300, 400), "white"))

            def reader(_path, lang=None, *, strict=False, ready=None):
                return OcrPageResult(page_number=0, text=f"read as {lang}", lang=lang, words=words(f"read as {lang}", conf), engine="tesseract", source="ocr")
            with mock.patch.object(ocr_service, "page_language", return_value=none), \
                    mock.patch.object(ocr_service, "ocr_image_file", side_effect=reader) as run:
                d = self.read(mid, 1)
                again = self.read(mid, 1)
            self.assertEqual((d["text"], again["text"], run.call_count, again["cached"]), (text, text, 1, True))
            self.assertEqual("choose its language" in " ".join(d["notes"]), not text)

    @_testenv.needs_tesseract()
    def test_the_owners_choice_starts_no_other_reading(self):
        mid = self.two("ja", "jpn")
        book_language.set_page_choice(mid, 2, "ko")
        d, checks, runs = self.run_page(mid, FOUND("ja", "jpn"), self.reader)
        self.assertEqual((d["lang"], checks, runs), ("kor", 0, ["kor"]))


for name in dir(Library):  # only its helpers are wanted here
    if name.startswith("test_"):
        setattr(Beside, name, None)


class Bubbles(unittest.TestCase):
    def test_side_by_side_gives_the_same_words_in_the_same_order(self):
        im = Image.new("RGB", (600, 900), (120, 120, 120))
        d = ImageDraw.Draw(im)
        for i in range(6):
            d.ellipse((60, 20 + i * 145, 540, 150 + i * 145), fill="white", outline="black", width=4)

        def read(slow):
            def call(_fn, crop, **_k):
                if slow:
                    time.sleep(random.random() / 20)
                return {"text": [f"w{crop.size[1]}", "end"], "conf": [90, 80], "left": [5, 60], "top": [5, 5], "width": [9, 9], "height": [9, 9],
                        "par_num": [1, 1], "line_num": [1, 1]}
            found = [{"box": (60, 20 + i * 145, 540, 150 + i * 145 - i), "mask": None} for i in range(6)]
            before = [OcrWord(text="kept", confidence=95, left=100, top=60, width=20, height=10), OcrWord(text="poor", confidence=20, left=100, top=200, width=20, height=10)]
            with mock.patch.object(module, "tesseract_call", call), mock.patch.object(bubble_ocr, "find_bubbles", return_value=found), \
                    mock.patch.object(bubble_ocr, "bubble_crop", lambda im_, b: Image.new("L", (10, b["box"][3] - b["box"][1]))):
                got, note = ocr_service._read_bubbles(im, "eng", list(before))
            return [(w.text, w.top, w.block) for w in got], note
        first = read(False)
        self.assertEqual([t for t, _y, _b in first[0]][0], "kept")
        self.assertNotIn("poor", [t for t, _y, _b in first[0]])
        self.assertIn("5 speech bubble", first[1])
        for _ in range(5):
            self.assertEqual(read(True), first)


@unittest.skipUnless(ready("ja"), "OCR models or fonts not on this machine")
class Real(Library):
    def test_the_japanese_model_runs_once_per_page_and_the_reading_is_the_same(self):
        big = page("ja", "ja", "ja", "ja").resize((2700, 3600), Image.LANCZOS)
        mid = self.book(page("ja", "ja", "ja", "ja"), big)
        runs: list[str] = []
        real = pytesseract.pytesseract.run_tesseract
        with mock.patch.object(pytesseract.pytesseract, "run_tesseract", side_effect=lambda *a, **k: runs.append(k["lang"]) or real(*a, **k)):
            got = [self.read(mid, n) for n in (1, 2, 1, 2)]
        self.assertEqual([d["lang"] for d in got], ["jpn"] * 4)
        self.assertEqual(sum("jpn" in (x or "") for x in runs), 2, runs)
        # What an ordinary run with the same model finds (boxes on the page as it is).
        with mock.patch.object(ocr, "QUICK_MODELS", frozenset()):
            alone = ocr_service.ocr_image_file(mm._ensure_page_image(library_service.get(mid), 2), "jpn")
        saved = ocr_service._load_cache(mid, 2)
        self.assertEqual([(w.text, w.left, w.top) for w in saved.words], [(w.text, w.left, w.top) for w in alone.words])
        self.assertGreater(max(w.top for w in saved.words), 2000)

    def test_only_large_japanese_pages_are_read_smaller(self):
        for size, lang, k in (((2828, 4000), "jpn", 1200 / 2828), ((1300, 1700), "jpn", 1.0), ((5656, 4000), "jpn", 1200 / 2828),
                              ((2828, 4000), "eng", 1.0), ((2828, 4000), "chi_sim", 1.0), ((800, 12000), "jpn", 1.0)):
            self.assertAlmostEqual(pl.reading_scale(size, lang), k, msg=(size, lang))
        self.assertEqual([pl.check_reads(s, "jpn") for s in ((900, 1200), (2828, 4000), (1300, 1700), (5656, 4000), (800, 12000))],
                         [True, True, False, False, False])


for name in dir(Library):
    if name.startswith("test_"):
        setattr(Real, name, None)
del Library


if __name__ == "__main__":
    unittest.main()
