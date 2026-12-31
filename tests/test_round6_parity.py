"""Round 6 (21 Dec): Magic Copy-Paste uses the Manga Reader's own rules, and
the fixes approved that day. Stand-ins only; no Gemini request."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PIL import Image

from backend import api_usage, gemini_limits as gl, magic_paste as mp, ocr_service as osv, story_service as ss
from backend.config import DATA_DIR
from backend.ocr import OcrError

W = osv.OcrWord
MID = "d" * 32


def words():
    # Four bubbles on a 2x2 comic grid, listed in Tesseract's scrambled raw
    # order (top-right, bottom-left, top-left, bottom-right).
    def blk(text, l, t, b):
        return [W(text, 95, l, t, 70, 20, b, 1)]
    return (blk("TWO", 420, 40, 1) + blk("THREE", 40, 400, 2) + blk("ONE", 40, 40, 3) + blk("FOUR", 420, 400, 4))


RAW = "TWO\nTHREE\nONE\nFOUR"


class SameReadingOrder(unittest.TestCase):
    def test_magic_and_reader_use_the_same_order_rules(self):
        res = osv.OcrPageResult(page_number=1, text=RAW, lang="eng", words=words())
        expected, notes = osv.reader_text_order(res.text, res.words, "eng", None, "ltr", False)
        self.assertEqual(expected.split(), ["ONE", "TWO", "THREE", "FOUR"])  # the rules really reorder
        tmp = Path(tempfile.mkdtemp()); img = tmp / "p.png"; Image.new("RGB", (700, 300), "white").save(img)
        # Reader
        with mock.patch.object(osv.ocr_service, "ocr_image_file", return_value=osv.OcrPageResult(**{**res.__dict__})), \
             mock.patch.object(osv, "page_layout", return_value=None), \
             mock.patch.object(osv.ocr_service, "_save_cache"):
            reader = osv.ocr_service.ocr_page(MID, 1, img, lang="eng", use_cache=False, reading_direction="ltr")
        self.assertEqual(reader.text, expected)
        # Magic (same OCR words, no panels found)
        s = {"id": "e" * 32, "blocks": [{"id": "b1", "kind": "image", "image": {"sha": "f" * 64}}],
             "reconstruction": {"layout": {"direction": "ltr"}}}
        with mock.patch.object(mp, "load", return_value=s), mock.patch.object(mp, "_image_file", return_value=img), \
             mock.patch.object(osv.ocr_service, "ocr_image_file", return_value=osv.OcrPageResult(**{**res.__dict__})), \
             mock.patch.object(osv, "page_layout", return_value=None), mock.patch.object(mp, "_note_layout"), \
             mock.patch.object(mp.safe_io, "write_json"):
            magic = mp._image_ocr_now(s["id"], "b1", "eng", force=True)  # noqa: SLF001
        self.assertEqual(magic["text"], expected)
        for n in notes:
            self.assertIn(n, magic["notes"])


class MagicUsesReaderNoiseFilter(unittest.TestCase):
    def job(self, text):
        s = {"id": "e" * 32, "blocks": [], "reconstruction": {}}
        with mock.patch.object(mp, "image_ocr", return_value={"text": text, "lang": "eng"}):
            return mp._picture_job(s["id"], s, {"id": "b1"}, "hi", "natural", "eng")  # noqa: SLF001

    def test_watermark_inside_the_picture_is_left_out_and_kept_for_review(self):
        j = self.job("WHERE ARE YOU GOING?\nRead the latest chapters at www.mangasite.com")
        self.assertEqual(j["text"], "WHERE ARE YOU GOING?")
        self.assertTrue(any("mangasite" in x["text"] for x in j["removed"]))

    def test_text_without_noise_is_used_exactly_as_read(self):
        raw = "WHERE ARE YOU GOING?\n\nI DON'T KNOW..."
        j = self.job(raw)
        self.assertEqual((j["text"], j["removed"]), (raw, []))  # same saved-result key as before


class ReaderEmptyReading(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()); self.img = self.tmp / "p.png"
        Image.new("RGB", (100, 100), "white").save(self.img)
        self.ocr_dir = DATA_DIR / "manga" / MID / "ocr"
        for f in self.ocr_dir.glob("*"):
            f.unlink()

    def run_ocr(self, strict_result=None, strict_error=None, force=False):
        def fake(path, lang=None, *, strict=False):
            if strict and strict_error:
                raise strict_error
            return osv.OcrPageResult(page_number=0, text="", lang="eng") if strict_result is None else strict_result
        with mock.patch.object(osv.ocr_service, "ocr_image_file", side_effect=fake), \
             mock.patch.object(osv, "page_layout", return_value=None):
            return osv.ocr_service.ocr_page(MID, 3, self.img, lang="eng", force=force)

    def test_page_without_text_is_saved_once_and_not_read_again(self):
        self.run_ocr()
        self.assertIsNotNone(osv.ocr_service._load_cache(MID, 3))  # noqa: SLF001
        with mock.patch.object(osv.ocr_service, "ocr_image_file", side_effect=AssertionError("read again")):
            self.assertTrue(osv.ocr_service.ocr_page(MID, 3, self.img, lang="eng").cached)

    def test_failed_run_is_never_saved_as_no_text(self):
        self.run_ocr(strict_error=OcrError("Tesseract failed while finding the words' positions"))
        self.assertIsNone(osv.ocr_service._load_cache(MID, 3))  # noqa: SLF001

    def test_empty_rerun_never_replaces_an_existing_reading(self):
        self.run_ocr(strict_result=osv.OcrPageResult(page_number=0, text="HELLO THERE", lang="eng"))
        self.run_ocr(force=True)  # e.g. Re-run OCR with a worse language finds nothing
        self.assertEqual(osv.ocr_service._load_cache(MID, 3).text, "HELLO THERE")  # noqa: SLF001

    def test_empty_reading_leaves_narration_fingerprint_unchanged(self):
        pages = DATA_DIR / "manga" / MID / "pages"; pages.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (10, 10), "white").save(pages / "page-0003.png")
        before = ss.page_inputs_fingerprint(MID, 3)
        self.run_ocr()
        self.assertEqual(ss.page_inputs_fingerprint(MID, 3), before)  # saved narrations stay valid


class PictureCountInLog(unittest.TestCase):
    def test_rate_limited_picture_request_counts_its_pictures(self):
        tmp = Path(tempfile.mkdtemp())
        part = SimpleNamespace(inline_data=b"x")

        def boom(*a, **k):
            raise RuntimeError("429 RESOURCE_EXHAUSTED quota")

        with mock.patch.object(api_usage, "JOURNAL_FILE", tmp / "j.jsonl"), mock.patch.object(api_usage, "USAGE_FILE", tmp / "u.json"), \
             mock.patch.object(gl, "_send_now", side_effect=boom), mock.patch.object(ss, "_is_retryable_error", return_value=False), \
             mock.patch.object(ss, "_quota_failure", return_value={"ok": False}):
            ss._gemini_call_with_retry(lambda: gl._send(None, model="m", contents=["prompt", part, part]), op="json_vision", model="m")  # noqa: SLF001
        row = json.loads((tmp / "j.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual((row["outcome"], row["images"]), ("rate_limited", 2))


class LanguageCheckSameDecision(unittest.TestCase):
    def run_probe(self, workers, per_pic):
        shas = [f"{i:064x}" for i in range(20)]
        s = {"id": "e" * 32}
        images = [{"image": {"sha": x}} for x in shas]
        calls = []

        def fake_call(fn, img, **k):
            sha = img.info["sha"]; calls.append(sha); time.sleep(0.01)
            return per_pic(shas.index(sha))

        class Img:
            def __init__(self, sha): self.info = {"sha": sha}
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def convert(self, m): return self
        with mock.patch.object(mp, "PROBE_WORKERS", workers), mock.patch.object(mp, "_image_file", side_effect=lambda sid, sha: sha), \
             mock.patch("PIL.Image.open", side_effect=lambda f: Img(f)), \
             mock.patch("backend.ocr.available_languages", return_value=("kor", "eng", "jpn", "chi_sim")), \
             mock.patch("backend.ocr.tesseract_call", side_effect=fake_call):
            r = mp._picture_language(s, images)  # noqa: SLF001
        return {k: r[k] for k in ("sampled", "votes", "lang")}

    def test_parallel_reads_give_the_one_by_one_decision(self):
        cases = [lambda i: {"text": ["그런일이있었군요"] * 3, "conf": ["95"] * 3},              # clear early stop
                 lambda i: {"text": ["안녕", "hello"], "conf": ["90", "90"]},                    # never clear
                 lambda i: {"text": [] if i < 8 else ["こんにちは"] * 9, "conf": [] if i < 8 else ["99"] * 9}]
        for per_pic in cases:
            self.assertEqual(self.run_probe(3, per_pic), self.run_probe(1, per_pic))


class StyleReturned(unittest.TestCase):
    def test_saved_picture_narration_reports_its_style(self):
        tmp = Path(tempfile.mkdtemp()); f = tmp / "n.json"
        f.write_text(json.dumps({"narration": "वह रुका।", "script": [], "summary": "s"}), encoding="utf-8")
        b = {"id": "b1", "kind": "image", "image": {"sha": "a" * 64}}
        s = {"id": "x", "blocks": [b], "reconstruction": {"order": ["b1"], "skipped": []}}
        with mock.patch.object(mp, "load", return_value=s), \
             mock.patch.object(mp, "_picture_job", return_value={"text": "HI", "scope": ""}), \
             mock.patch.object(mp, "_narr_cache_file", return_value=f), mock.patch.object(api_usage, "note_cache_hit"):
            r = mp._narrate_image("x", "b1", "hi", ai=True, style="natural", ocr_lang="eng")  # noqa: SLF001
        self.assertEqual(r["style"], "natural")
