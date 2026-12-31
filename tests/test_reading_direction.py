"""CBZ/ZIP reading direction from the pages themselves (22 Dec). Stand-ins
for Tesseract and the page statistics; no network, no Gemini."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image

from backend import content_classifier as cc, main as appmain, direction_jobs as dj, reading_direction as rd, universal_import as ui
from backend import ocr_service as osv
from backend.progress import progress_service

H = {"Origin": "http://127.0.0.1:5173"}


def stats(vert=0, horiz=0, aspect=1.4):
    return cc.PageStats(aspect=aspect, panels=4, text_regions=vert + horiz, vertical_text=vert, horizontal_text=horiz,
                        text_page=False, midtone=0.3, colour=0.0, single_column=False)


def ocr(words):
    """image_to_data output: words = [(text, width, height)], all confident."""
    return {"text": [w for w, _, _ in words], "conf": ["95"] * len(words),
            "width": [bw for _, bw, _ in words], "height": [bh for _, _, bh in words]}


ENGLISH = [("WHERE", 120, 30), ("ARE", 70, 30), ("YOU", 70, 30), ("GOING", 120, 30), ("NOW", 80, 30)] * 4
KOREAN = [("그런일이", 160, 30), ("있었군요", 160, 30), ("괜찮아요", 160, 30)] * 6
JAPANESE = [("こんにちは", 160, 30), ("ありがとう", 160, 30)] * 3  # few words, as on real manga pages
MIXED = [("WHERE", 120, 30), ("ARE", 70, 30), ("こんにちは", 160, 30), ("ありがとう", 160, 30)] * 3


class Detect(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pages = []
        for i in range(6):
            p = self.tmp / f"{i}.png"
            Image.new("RGB", (900, 1280), "white").save(p)
            self.pages.append(p)

    def run_detect(self, words, page=None, comicinfo=None, fail=False):
        def call(fn, img, **k):
            if fail:
                raise RuntimeError("tesseract missing")
            return ocr(words)
        with mock.patch("backend.ocr.available_languages", return_value=("kor", "jpn", "chi_sim", "eng")), \
             mock.patch("backend.ocr.tesseract_call", side_effect=call), \
             mock.patch.object(cc, "page_stats", return_value=page or stats()):
            return rd.detect(self.pages, comicinfo)

    def test_english_comic_with_horizontal_text_reads_left_to_right(self):
        r = self.run_detect(ENGLISH, stats(horiz=3))
        self.assertEqual((r["direction"], r["detected"], r["language"]), ("ltr", True, "en"))

    def test_korean_lettering_in_horizontal_lines_reads_left_to_right(self):
        # Page regions show no orientation (as on the real manhwa sample); the
        # lettering shape is the independent second signal.
        r = self.run_detect(KOREAN, stats())
        self.assertEqual((r["direction"], r["detected"], r["language"], r["kind"]), ("ltr", True, "ko", "manhwa"))

    def test_japanese_with_vertical_text_reads_right_to_left(self):
        r = self.run_detect(JAPANESE, stats(vert=6, horiz=1))
        self.assertEqual((r["direction"], r["detected"], r["language"]), ("rtl", True, "ja"))

    def test_language_alone_never_decides(self):
        square = lambda ws: [(w.capitalize(), 40, 40) for w, _, _ in ws]  # noqa: E731 - no shape, no capitals
        for words in (square(ENGLISH), JAPANESE, square(KOREAN)):  # clear language, no layout signal
            r = self.run_detect(words, stats())
            self.assertFalse(r["detected"], words[0])
            self.assertEqual(r["direction"], "rtl")  # the old default, unchanged

    def test_mixed_language_pages_keep_the_old_default(self):
        r = self.run_detect(MIXED, stats(horiz=1, vert=1))
        self.assertEqual((r["language"], r["detected"], r["direction"]), (None, False, "rtl"))

    def test_book_with_english_pages_and_japanese_pages_keeps_the_old_default(self):
        for p in self.pages[3:]:  # told apart by their colour
            Image.new("RGB", (900, 1280), (250, 250, 250)).save(p)

        def call(fn, img, **k):
            return ocr(ENGLISH if img.getpixel((0, 0)) == (255, 255, 255) else JAPANESE * 4)
        with mock.patch("backend.ocr.available_languages", return_value=("kor", "jpn", "chi_sim", "eng")), \
             mock.patch("backend.ocr.tesseract_call", side_effect=call), mock.patch.object(cc, "page_stats", return_value=stats()), \
             mock.patch.object(rd, "_comicinfo", return_value={}):
            r = rd.detect(self.pages)
        self.assertEqual((r["mixed_languages"], r["language"], r["detected"], r["direction"]), (["en", "ja"], None, False, "rtl"))

    def test_blank_or_textless_pages_keep_the_old_default(self):
        r = self.run_detect([], stats())
        self.assertEqual((r["detected"], r["direction"]), (False, "rtl"))

    def test_comicinfo_right_to_left_wins_over_english_lettering(self):
        ci = b"<ComicInfo><Manga>YesAndRightToLeft</Manga></ComicInfo>"
        r = self.run_detect(ENGLISH, stats(horiz=3), comicinfo=ci)
        self.assertEqual((r["direction"], r["detected"]), ("rtl", True))

    def test_ocr_failure_never_fails_the_import(self):
        r = self.run_detect(ENGLISH, stats(horiz=3), fail=True)
        self.assertEqual(r["direction"] in ("rtl", "ltr"), True)
        self.assertIsNone(r["language"])

    def test_vertical_scroll_webtoon_turns_pages_left_to_right(self):
        r = self.run_detect(KOREAN, stats(aspect=3.0))
        self.assertEqual((r["direction"], r["detected"]), ("ltr", True))


class Import(unittest.TestCase):
    def cbz(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            for i in range(3):
                b = io.BytesIO(); Image.new("RGB", (60, 80), (i * 40, 0, 0)).save(b, "PNG"); z.writestr(f"{i:03d}.png", b.getvalue())
        return buf.getvalue()

    def test_both_import_paths_store_the_detected_direction_and_manual_choice_wins(self):
        c = TestClient(appmain.app)
        det = {"version": 1, "direction": "ltr", "detected": True, "reason": "western comic", "evidence": []}
        with mock.patch.object(rd, "detect", return_value=det) as d:
            a = c.post("/api/import?allow_duplicate=true", files={"files": ("a.cbz", self.cbz(), "application/zip")}, headers=H).json()
            b = c.post("/api/library/import?allow_duplicate=true", files={"files": ("b.cbz", self.cbz(), "application/zip")}, headers=H).json()
            for mid in (a["id"], b["manga_id"]):  # checked in the background (direction_jobs)
                done = dj.ensure(mid)
                self.assertTrue(done is None or done.wait(10))
        self.assertEqual(d.call_count, 2)  # once per import, not twice for the import dialog
        for mid in (a["id"], b["manga_id"]):
            self.assertEqual(appmain.library_service.get(mid).meta["reading_direction"], "ltr")
        self.assertTrue(a["classification"]["direction_pending"])
        # The universal file-level guess (e.g. vertical text -> rtl) never replaces the page-based decision.
        ui._apply_to_manga(a["id"], {"direction": "rtl"})
        self.assertEqual(appmain.library_service.get(a["id"]).meta["reading_direction"], "ltr")
        # The reader's RTL/LTR button is saved with the position and wins.
        r = c.put(f"/api/userdata/{a['id']}/position", json={"page": 1, "direction": "rtl", "client_ts": 1}, headers=H)
        self.assertTrue(r.json()["accepted"])
        self.assertEqual(progress_service.get(a["id"]).reading_direction, "rtl")
        self.assertEqual(c.get(f"/api/userdata/{a['id']}/position").json()["position"]["direction"], "rtl")


class SameOrderInBothReaders(unittest.TestCase):
    def test_same_direction_gives_the_same_order_in_reader_and_magic(self):
        W = osv.OcrWord
        words = [W("TWO", 95, 420, 40, 70, 20, 1, 1), W("THREE", 95, 40, 400, 70, 20, 2, 1),
                 W("ONE", 95, 40, 40, 70, 20, 3, 1), W("FOUR", 95, 420, 400, 70, 20, 4, 1)]
        raw = "TWO\nTHREE\nONE\nFOUR"
        tmp = Path(tempfile.mkdtemp()); img = tmp / "p.png"; Image.new("RGB", (700, 600), "white").save(img)
        from backend import magic_paste as mp
        for direction in ("ltr", "rtl"):
            res = lambda: osv.OcrPageResult(page_number=1, text=raw, lang="eng", words=list(words))  # noqa: E731
            with mock.patch.object(osv.ocr_service, "ocr_image_file", side_effect=lambda *a, **k: res()), \
                 mock.patch.object(osv, "page_layout", return_value=None), mock.patch.object(osv.ocr_service, "_save_cache"):
                reader = osv.ocr_service.ocr_page("c" * 32, 1, img, lang="eng", use_cache=False, reading_direction=direction).text
            s = {"id": "e" * 32, "blocks": [{"id": "b1", "kind": "image", "image": {"sha": "f" * 64}}],
                 "reconstruction": {"layout": {"direction": direction}}}
            with mock.patch.object(mp, "load", return_value=s), mock.patch.object(mp, "_image_file", return_value=img), \
                 mock.patch.object(osv.ocr_service, "ocr_image_file", side_effect=lambda *a, **k: res()), \
                 mock.patch.object(osv, "page_layout", return_value=None), mock.patch.object(mp, "_note_layout"), \
                 mock.patch.object(mp.safe_io, "write_json"):
                magic = mp._image_ocr_now(s["id"], "b1", "eng", force=True)["text"]  # noqa: SLF001
            self.assertEqual(reader, magic, direction)


class LetteringShapeNeedsConsistency(unittest.TestCase):
    def facts(self, wide, tall, samples, lang):
        f = cc.Facts(fmt="cbz", total_pages=6, page_images=[Image.new("RGB", (900, 1280), "white")] * 3)
        f.picture_language, f.picture_words_horizontal, f.picture_words_vertical, f.picture_samples = lang, wide, tall, samples
        return f

    def test_a_few_wide_words_spread_over_many_pictures_are_not_enough(self):
        # Measured on the real Japanese raw: 8 wide, 1 tall over 6 pictures.
        with mock.patch.object(cc, "page_stats", return_value=stats()):
            self.assertIsNone(cc.classify(self.facts(16, 1, 6, "zh"))["direction"])
            self.assertEqual(cc.classify(self.facts(36, 0, 3, "ko"))["direction"], "ltr")  # real manhwa rate


class MagicSharesTheReaderDecision(unittest.TestCase):
    def test_webtoon_strip_is_left_to_right_and_unclear_uses_the_shared_fallback(self):
        from backend import magic_reconstruct as mr
        self.assertEqual(mr.decide_direction({"direction": "ttb", "confidence": 0.8, "evidence": []}, None, None, {})[0], "ltr")
        d, conf, _ = mr.decide_direction({"direction": None, "evidence": []}, None, None, {})
        self.assertEqual((d, conf), (rd.FALLBACK_DIRECTION, 0.4))

    def test_chapter_analysis_is_saved_and_redone_only_when_pictures_change(self):
        from backend import magic_paste as mp
        tmp = Path(tempfile.mkdtemp())
        imgs = []
        for i in range(2):
            (tmp / "images").mkdir(exist_ok=True)
            Image.new("RGB", (40, 60), "white").save(tmp / "images" / f"{i:064x}.png")
            imgs.append({"image": {"sha": f"{i:064x}", "ext": "png"}})
        s = {"id": "a" * 32}
        cls = {"direction": "ltr", "kind": "western_comic"}
        with mock.patch.object(mp, "_dir", return_value=tmp), \
             mock.patch.object(rd, "classify_pages", return_value=(cls, {"direction": "ltr", "detected": True})) as cp:
            self.assertEqual(mp._classify_images(s["id"], imgs, s), cls)  # noqa: SLF001
            self.assertEqual(mp._classify_images(s["id"], imgs, s), cls)  # noqa: SLF001
            self.assertEqual(cp.call_count, 1, "a correction or reopening does not read the pictures again")
            mp._classify_images(s["id"], imgs[:1], s)  # noqa: SLF001
            self.assertEqual(cp.call_count, 2, "a different picture list is analysed again")

    def test_manual_direction_wins_over_detection_and_fallback(self):
        from backend import magic_paste as mp
        s = {"id": "b" * 32, "title": "", "corrections": {"moves": [], "skipped": [], "direction": "ltr"},
             "blocks": [{"id": f"b{i}", "kind": "image", "image": {"sha": f"{i:064x}", "ext": "png", "w": 900, "h": 1280}} for i in range(3)]}
        with mock.patch.object(mp, "_classify_images", return_value={"direction": None, "evidence": [], "kind": "comic",
                                                                     "reading_mode": "paged", "confidence": 0.5}), \
             mock.patch.object(mp, "picture_layouts", return_value={}), mock.patch.object(mp, "strip_joins", return_value=None), \
             mock.patch.object(mp, "_same_picture", return_value=False), mock.patch.object(mp, "_picture_language", return_value=None):
            mp.rebuild(s)
        lay = s["reconstruction"]["layout"]
        self.assertEqual((lay["direction"], lay["direction_set_by_user"]), ("ltr", True))
