"""Every page and picture is read in the language found IN it (27 Dec 2026).

Nobody sets OCR languages: backend/page_language.py decides per page from the
lettering; the Manga Reader, Re-run OCR and Magic Copy-Paste use it. Pages here
are drawn with installed fonts and read by the real Tesseract; the owner's real
pages (RealPages) are only opened and are skipped elsewhere. No network, no Gemini.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import pytesseract
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import book_language, magic_paste as mp, main as mm, ocr, page_language as pl
from backend.library import library_service
from backend.ocr_service import OcrPageResult, OcrWord, USER_CORRECTED, ocr_service
from backend.settings import settings_service

ORIGIN = {"origin": "http://127.0.0.1:5173"}
F = Path("C:/Windows/Fonts")
FONTS = {"hi": "Nirmala.ttc", "en": "comic.ttf", "ja": "YuGothB.ttc", "ko": "malgunbd.ttf", "zh-Hans": "msyhbd.ttc",
         "zh-Hant": "msjhbd.ttc", "es": "comic.ttf", "ru": "arial.ttf"}
TEXT = {
    "hi": ["तुम यहाँ क्या कर रहे हो", "मुझे तुम्हारी मदद चाहिए", "चलो जल्दी चलते हैं", "यह रास्ता सही नहीं है"],
    "en": ["What are you doing here", "I need your help right now", "Come on, we must hurry", "This is not the right way"],
    "ja": ["ここで何をしているの", "今すぐ助けが必要なんだ", "さあ、急いで行こう", "この道は違うと思う"],
    "ko": ["여기서 뭐 하고 있어", "지금 네 도움이 필요해", "자 빨리 가자", "이 길은 아닌 것 같아"],
    "zh-Hans": ["你们在这里做什么", "我现在需要你的帮助", "来吧我们快点走", "这条路好像不对"],
    "zh-Hant": ["你們在這裡做什麼", "我現在需要你的幫助", "來吧我們快點走", "這條路好像不對"],
    "es": ["¿Qué estás haciendo aquí con la espada?", "Necesito que me ayudes a buscar el camino", "No sé por qué los otros no están aquí", "Pero este no es el camino de la casa"],
    "ru": ["Что ты здесь делаешь", "Мне нужна твоя помощь", "Пойдём скорее отсюда", "Это не та дорога"]}
HAVE = ocr.tesseract_available() and {"eng", "hin", "jpn", "kor", "chi_sim", "chi_tra"} <= set(ocr.available_languages())


def page(*parts: str, size=(900, 1200)) -> Image.Image:
    """A page of speech bubbles; ``parts``: the language of each, top to bottom."""
    im = Image.new("RGB", size, (205, 205, 205))
    d = ImageDraw.Draw(im)
    used: dict[str, int] = {}
    for i, lang in enumerate(parts):
        k = used[lang] = used.get(lang, -1) + 1
        y = 40 + i * (size[1] - 60) // len(parts)
        d.rounded_rectangle((50, y, size[0] - 50, y + 130), 50, fill="white", outline="black", width=4)
        d.text((size[0] / 2, y + 65), TEXT[lang][k % 4], font=ImageFont.truetype(str(F / FONTS[lang]), 34), fill="black", anchor="mm")
    return im


def png(im: Image.Image) -> bytes:
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def ready(*langs: str) -> bool:
    return HAVE and all((F / FONTS[x]).is_file() for x in langs)


def words(text: str, conf: float = 95.0) -> list[OcrWord]:
    return [OcrWord(text=t, confidence=conf, left=0, top=i * 20, width=50, height=18) for i, t in enumerate(text.split())]


@unittest.skipUnless(ready(*FONTS), "OCR models or fonts not on this machine")
class OnePicture(unittest.TestCase):
    def test_each_language_alone(self):
        for lang, model in (("ja", "jpn"), ("ko", "kor"), ("zh-Hans", "chi_sim"), ("zh-Hant", "chi_tra"), ("en", "eng"),
                            ("hi", "hin"), ("es", "spa")):
            with self.subTest(lang):
                d = pl.detect(page(lang, lang, lang, lang))
                self.assertEqual((d["languages"], d["ocr_lang"], d["confidence"]), ([lang], model, "high"), d)

    def test_mixed_pages_keep_both_languages_and_only_those(self):
        for a, b in (("ja", "en"), ("ko", "en"), ("zh-Hans", "en"), ("hi", "en"), ("ja", "ko")):
            with self.subTest(f"{a}+{b}"):
                d = pl.detect(page(a, b, a, b, a))
                self.assertEqual(d["languages"], [a, b], d)  # the page's main language first
                self.assertEqual(set(d["ocr_lang"].split("+")), {pl.MODELS[a], pl.MODELS[b]})

    def test_empty_and_art_only_pictures_claim_nothing(self):
        art = Image.effect_noise((900, 1200), 70).convert("RGB")
        for name, im in (("white", Image.new("RGB", (900, 1200), "white")), ("black", Image.new("RGB", (900, 1200))), ("art", art)):
            with self.subTest(name):
                d = pl.detect(im)
                self.assertEqual((d["languages"], d["ocr_lang"], d["confidence"]), ([], None, "none"), d)
        self.assertTrue(pl.detect(Image.new("RGB", (900, 1200), "white"))["empty"])

    def test_a_writing_system_without_a_model_is_not_given_a_wrong_name_with_certainty(self):
        d = pl.detect(page("ru", "ru", "ru", "ru"))
        self.assertNotEqual(d["confidence"], "high", d)

    def test_kanji_alone_the_book_decides(self):
        im = Image.new("RGB", (900, 500), "white")
        ImageDraw.Draw(im).text((450, 250), "東京大学病院", font=ImageFont.truetype(str(F / FONTS["ja"]), 90), fill="black", anchor="mm")
        self.assertEqual(pl.detect(im, "ja")["languages"], ["ja"])
        self.assertEqual(pl.detect(im, "ja")["confidence"], "medium")
        self.assertTrue(pl.detect(im)["languages"][0].startswith("zh"))

    def test_a_long_strip_that_changes_language_half_way(self):
        d = pl.detect(page("ko", "ko", "ko", "ko", "en", "en", "en", "en", size=(800, 3600)))
        self.assertEqual(set(d["languages"]), {"ko", "en"}, d)


class Rules(unittest.TestCase):
    """No Tesseract: the readings are given."""

    def detect(self, readings: dict[str, str], book=None, sure=95.0, have=("eng", "hin", "jpn", "kor", "chi_sim", "chi_tra")):
        def probe(_im, model, _psm=0):
            t = readings.get(model)
            if isinstance(t, Exception) or t is None and model in readings:
                return None
            t = (t or "").split()
            return {"text": t, "conf": [sure] * len(t), "left": [0] * len(t), "top": [0] * len(t), "width": [9] * len(t), "height": [9] * len(t)}
        im = Image.new("RGB", (400, 400), "white")
        im.paste("black", (0, 0, 40, 40))
        with mock.patch.object(pl, "_probe", probe), mock.patch("backend.ocr.available_languages", lambda: tuple(have)):
            return pl.detect(im, book)

    def test_weak_signs_do_not_overrule_the_book(self):
        self.assertEqual(self.detect({"jpn": "のよう"}, "ko")["languages"], [])
        self.assertEqual(self.detect({"jpn": "のよう"}, "ja")["languages"], ["ja"])

    def test_strong_lettering_overrules_the_book(self):
        self.assertEqual(self.detect({"eng": "This page is English"}, "ja")["languages"], ["en"])

    def test_unsure_readings_count_for_nothing(self):
        self.assertEqual(self.detect({"jpn": "のようなものがある", "eng": "abc def ghi"}, sure=40.0)["languages"], [])

    def test_a_page_full_of_english_waits_for_no_other_model(self):
        en = "We must hurry to the old bridge before the night comes and the river takes the road away "
        self.assertEqual(self.detect({"eng": en * 12, "jpn": "ここで何をしているの今すぐ助けが"})["languages"], ["en"])
        self.assertCountEqual(self.detect({"eng": en * 3, "jpn": "ここで何をしているの今すぐ助けが"})["languages"], ["ja", "en"])

    def test_empty_boxes_are_no_language(self):
        self.assertEqual(self.detect({"jpn": "ロロ ロロロ ロロ", "kor": "디 디 디 디", "chi_sim": "口口 回 口口口"})["languages"], [])
        self.assertEqual(self.detect({"jpn": "ロボット ロロ"})["languages"], ["ja"])

    def test_a_missing_model_is_named(self):
        d = self.detect({"eng": ""}, have=("eng", "hin", "kor"))
        self.assertIn("jpn", d["missing_models"])
        self.assertIn("not available: jpn", d["note"])

    def test_a_failed_check_is_an_error_not_an_empty_page(self):
        with self.assertRaises(ocr.OcrError):
            self.detect({m: None for m in ("eng", "hin", "jpn", "kor", "chi_sim")})
        self.assertEqual(self.detect({"hin": None, "eng": ""}).get("incomplete"), ["hin"])

    def test_reads_well(self):
        self.assertTrue(pl.reads_well(words("This is one clean English sentence"), "eng"))
        self.assertFalse(pl.reads_well(words("This is one clean English sentence"), "kor"))
        self.assertFalse(pl.reads_well(words("This is one clean", 95) + words("zxqwv plmnb ytre", 30), "eng"))
        self.assertFalse(pl.reads_well(words("東京大学病院東京大学病院東京"), "jpn"), "kanji alone may be Chinese")

    def test_languages_of(self):
        self.assertEqual(pl.languages_of("jpn+jpn_vert+eng"), ["ja", "en"])
        self.assertEqual(pl.languages_of("chi_sim+chi_tra"), ["zh"])
        self.assertEqual(pl.languages_of("chi_tra_vert"), ["zh-Hant"])

    def test_a_damaged_model_is_reported_not_used(self):
        def call(fn, im, **k):
            if k["lang"] == "kor":
                raise pytesseract.TesseractError(1, "Failed loading language 'kor' Tesseract couldn't load any languages!")
            return {"text": [], "conf": []}
        pl._opened.clear()
        try:
            with mock.patch.object(ocr, "tesseract_call", call), mock.patch.object(ocr, "available_languages", lambda: ("eng", "kor")):
                s = pl.model_status()
            self.assertEqual((s["installed"], s["unusable"]), (["eng"], ["kor"]))
            self.assertIn("jpn", s["missing"])
        finally:
            pl._opened.clear()
            pl._broken.clear()


class Library(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)

    def book(self, *pages: Image.Image, name="Untitled scans") -> str:
        b = io.BytesIO()
        with zipfile.ZipFile(b, "w") as z:
            for i, im in enumerate(pages):
                z.writestr(f"{i + 1:03d}.png", png(im))
        r = self.c.post("/api/import?allow_duplicate=true", files={"files": (f"{name}.cbz", b.getvalue(), "application/zip")}, headers=ORIGIN)
        r.raise_for_status()
        mid = r.json()["id"]
        self.addCleanup(library_service.delete_manga, mid)
        done = mm.direction_jobs.ensure(mid)
        if done:
            done.wait(60)
        return mid

    def read(self, mid: str, n: int, q: str = "lang=auto") -> dict:
        r = self.c.post(f"/api/library/{mid}/pages/{n}/ocr?{q}", headers=ORIGIN)
        r.raise_for_status()
        return r.json()

    @unittest.skipUnless(ready("ja", "en", "ko"), "OCR models or fonts not on this machine")
    def test_a_chapter_with_pages_in_different_languages(self):
        """The title says nothing (and even lies); Settings still hold eng+hin."""
        self.assertEqual(settings_service.get().ocr_language, "eng+hin")
        ja, en, ko = page("ja", "ja", "ja", "ja"), page("en", "en", "en", "en"), page("ko", "ko", "ko", "ko")
        mid = self.book(ja, en, ja, ko, name="English Hindi Collection")
        for n, lang, ocr_lang in ((1, "ja", "jpn"), (2, "en", "eng"), (3, "ja", "jpn"), (4, "ko", "kor")):
            with self.subTest(n):
                d = self.read(mid, n)
                self.assertEqual((d["lang"], d["language"]["languages"]), (ocr_lang, [lang]))
                self.assertEqual(book_language.resolve_source(mid, n)["source_language"], lang)
        self.assertIn("ここで", self.read(mid, 1)["text"].replace(" ", ""))
        # Opened again: the saved reading and its language, no OCR.
        with mock.patch.object(ocr_service, "ocr_image_file", side_effect=AssertionError("read again")), \
                mock.patch.object(ocr_service, "page_language", side_effect=AssertionError("language checked again")):
            asked = self.read(mid, 4)
            self.assertEqual((asked["cached"], asked["lang"], asked["language"]["languages"]), (True, "kor", ["ko"]))
            again = self.c.get(f"/api/library/{mid}/pages/4/ocr").json()
            self.assertEqual((again["lang"], again["language"]["languages"]), ("kor", ["ko"]))
            self.assertFalse(mm._ocr_if_missing(mid, 4))
        # Spoken without AI: every page says its own language.
        segs = {s.page_number: s.language for s in mm.story_service.generate_segments_from_ocr(mid, chapter_id=None, lang="hi")}
        self.assertEqual(segs, {1: "ja", 2: "en", 3: "ja", 4: "ko"})
        # The owner's choice for a page wins over what was found.
        book_language.set_page_choice(mid, 2, "ko")
        self.assertEqual(self.read(mid, 2, "lang=auto&force=true")["lang"], "kor")

    @mock.patch.dict("os.environ", {"MANGAVERSE_LINE_OCR": "0"})  # (Tesseract's way of saving a check)
    @unittest.skipUnless(ready("ja", "en", "ko"), "OCR models or fonts not on this machine")
    def test_after_an_english_page_only_a_surely_english_page_skips_the_check(self):
        en = page("en", "en", "en", "en")
        mid = self.book(en, en, page("en", "ja", "en", "ja", "en"), en, page("ko", "ko", "ko", "ko"))
        checks: list[int] = []
        real = ocr_service.page_language
        want = {1: ["en"], 2: ["en"], 3: ["en", "ja"], 4: ["en"], 5: ["ko"]}
        for n, langs in want.items():
            with mock.patch.object(ocr_service, "page_language", side_effect=lambda *a, n=n: checks.append(n) or real(*a)):
                self.assertEqual(sorted(self.read(mid, n)["language"]["languages"]), langs, n)
        self.assertEqual(checks, [1, 3, 4, 5])  # 2 follows an English page and is one

    def entry(self, saved: OcrPageResult | None = None) -> str:
        mid = self.book(Image.new("RGB", (300, 400), "white"))
        if saved:
            ocr_service._save_cache(saved, mid)
        return mid

    @_testenv.needs_tesseract()
    def test_old_unsure_default_reading_is_read_once_more_and_replaced_only_by_a_better_one(self):
        old = OcrPageResult(page_number=1, text="x qv", lang="eng+hin", words=words("x qv", 20), engine="tesseract")
        found = {"languages": ["ko"], "ocr_lang": "kor", "confidence": "high", "note": "n", "version": 1}
        for new, kept in (("여기서 뭐 하고 있어 지금", False), ("뭐", False)):
            mid = self.entry(old)
            good = OcrPageResult(page_number=0, text=new, lang="kor", words=words(new), engine="tesseract")
            with mock.patch.object(ocr_service, "page_language", return_value=found), \
                    mock.patch.object(ocr_service, "ocr_image_file", return_value=good) as run:
                self.assertTrue(mm._ocr_if_missing(mid, 1))
                self.assertFalse(mm._ocr_if_missing(mid, 1), "only once")
            self.assertEqual(run.call_count, 1)
            self.assertEqual(ocr_service._load_cache(mid, 1).text, new)

    def test_good_corrected_and_chosen_readings_are_never_read_again(self):
        good = OcrPageResult(page_number=1, text="We must hurry", lang="eng+hin", words=words("We must hurry"), engine="tesseract")
        corrected = OcrPageResult(page_number=1, text="mine", lang="eng+hin", words=words("x", 10), notes=[USER_CORRECTED])
        chosen = OcrPageResult(page_number=1, text="x", lang="jpn", words=words("x", 10))
        for saved in (good, corrected, chosen):
            mid = self.entry(saved)
            with mock.patch.object(ocr_service, "ocr_image_file", side_effect=AssertionError("read again")):
                self.assertFalse(mm._ocr_if_missing(mid, 1))
            self.assertEqual(ocr_service._load_cache(mid, 1).text, saved.text)

    def test_a_refresh_never_replaces_a_better_reading(self):
        good = OcrPageResult(page_number=1, text="We must hurry now", lang="eng", words=words("We must hurry now"), engine="tesseract")
        mid = self.entry(good)
        worse = OcrPageResult(page_number=0, text="Wx", lang="eng", words=words("Wx"), engine="tesseract")
        img = mm._ensure_page_image(library_service.get(mid), 1)
        with mock.patch.object(ocr_service, "ocr_image_file", return_value=worse):
            r = ocr_service.ocr_page(mid, 1, img, lang="eng", force=True, keep_better=True)
        self.assertEqual((r.text, ocr_service._load_cache(mid, 1).text), (good.text, good.text))

    def test_a_correction_made_while_the_page_is_read_stays(self):
        mid = self.entry()
        img = mm._ensure_page_image(library_service.get(mid), 1)

        def slow(*_a, **_k):
            self.c.post(f"/api/library/{mid}/pages/1/ocr/correct", json={"corrected_text": "my text"}, headers=ORIGIN).raise_for_status()
            return OcrPageResult(page_number=0, text="machine", lang="eng", words=words("machine"), engine="tesseract")
        for force in (False, True):
            ocr_service.clear_cache(mid, 1)
            with mock.patch.object(ocr_service, "ocr_image_file", slow):
                self.assertEqual(ocr_service.ocr_page(mid, 1, img, lang="eng", force=force).text, "my text")
            self.assertEqual(ocr_service._load_cache(mid, 1).text, "my text")

    def test_a_correction_keeps_the_page_language(self):
        found = {"languages": ["ko"], "ocr_lang": "kor", "confidence": "high", "version": 1}
        mid = self.entry(OcrPageResult(page_number=1, text="a", lang="kor", language=found))
        self.c.post(f"/api/library/{mid}/pages/1/ocr/correct", json={"corrected_text": "b"}, headers=ORIGIN).raise_for_status()
        self.assertEqual(ocr_service._load_cache(mid, 1).language, found)

    def test_rerun_is_automatic_with_the_old_default_and_manual_only_when_chosen(self):
        mid = self.entry()
        s = settings_service.get()
        old = s.ocr_language
        try:
            for setting, auto in (("eng+hin", True), ("auto", True), ("hin+eng", False), ("kor", False)):
                s.ocr_language = setting
                plan = self.c.get(f"/api/library/{mid}/ocr/rerun").json()["plan"]
                self.assertEqual(plan["automatic"], auto, setting)
                self.assertEqual(plan["lang"], "eng+hin" if auto else setting)
        finally:
            s.ocr_language = old
        book_language.set_choice(mid, "ja")
        self.assertFalse(mm._ocr_is_automatic(mid))

    def test_rerun_reads_a_page_in_its_own_language(self):
        mid = self.entry()
        found = {"languages": ["zh-Hant"], "ocr_lang": "chi_tra", "confidence": "high", "note": "n"}
        img = mm._ensure_page_image(library_service.get(mid), 1)
        with mock.patch.object(ocr_service, "page_language", return_value=found), \
                mock.patch.object(ocr_service, "ocr_page", return_value=None) as run:
            mm._ocr_page_in_its_language(mid, 1, img, lang="eng+hin", automatic=True)
            self.assertEqual((run.call_args.kwargs["lang"], run.call_args.kwargs["language"]), ("chi_tra", found))
            mm._ocr_page_in_its_language(mid, 1, img, lang="eng+hin")
            self.assertEqual(run.call_args.kwargs["lang"], "eng+hin")

    def test_clean_reading_counts_every_character(self):
        hi = "तुम यहाँ क्या कर रहे हो मुझे तुम्हारी मदद चाहिए"
        self.assertTrue(pl.reads_well(words(hi), "hin"))
        self.assertFalse(pl.reads_well(words(hi) + words(hi, 20), "hin"), "half of it was a guess")
        en = "We must hurry to the old bridge before the night comes and the river takes the road away"
        page = Image.new("RGB", (400, 600), "white")
        self.assertEqual(pl.same_again(page, words(en), "en")["ocr_lang"], "eng")
        for other in (words(en[:20]), words(en) + words(en, 30), words(en) + words("ここで何をしているの今すぐ助けが"),
                      words("Pero este no es el camino de la casa y no sé por qué los otros no están aquí con nosotros en la noche")):
            self.assertIsNone(pl.same_again(page, other, "en"))

    def test_a_short_page_counts_only_when_every_bubble_was_read(self):
        page, short = Image.new("RGB", (400, 600), "white"), words("We must hurry to the old bridge now")
        ko = words("우리는 지금 가야 한다")
        with mock.patch("backend.bubble_ocr.find_bubbles", return_value=[{"box": (300, 500, 390, 590)}]):
            self.assertIsNone(pl.same_again(page, short, "en"))
            self.assertIsNone(pl.same_again(page, ko, "ko"))
        with mock.patch("backend.bubble_ocr.find_bubbles", return_value=[]):
            self.assertEqual(pl.same_again(page, short, "en")["languages"], ["en"])
            self.assertEqual(pl.same_again(page, ko, "ko")["ocr_lang"], "kor")
            self.assertIsNone(pl.same_again(page, words("こんにちは"), "ja"), "Japanese is always checked")

    def test_unsure_page_language_is_not_told_to_anyone(self):
        for conf, langs, want in (("medium", ["ja"], None), ("high", ["zh"], None), ("none", [], None), ("high", ["ja", "en"], "ja")):
            mid = self.entry(OcrPageResult(page_number=1, text="a", lang="eng", language={"languages": langs, "confidence": conf}))
            self.assertEqual(book_language.page_detected(mid, 1), want)

    @unittest.skipUnless(ready("ko"), "OCR models or fonts not on this machine")
    def test_the_plain_picture_endpoint_is_automatic_too(self):
        r = self.c.post("/api/ocr", files={"file": ("p.png", png(page("ko", "ko", "ko")), "image/png")}, headers=ORIGIN).json()
        self.assertEqual(r["lang"], "kor")
        self.assertIn("여기서", r["text"].replace(" ", ""))


@unittest.skipUnless(ready("ko", "en", "ja"), "OCR models or fonts not on this machine")
class Magic(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)

    def capture(self, *pages: Image.Image) -> tuple[str, list[str]]:
        sid = self.c.post("/api/magic/sessions", json={}, headers=ORIGIN).json()["id"]
        self.addCleanup(shutil.rmtree, mp.MAGIC_DIR / sid, True)
        self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps({"file_count": len(pages)})},
                    files=[("files", (f"{i}.png", png(im), "image/png")) for i, im in enumerate(pages)],
                    headers=ORIGIN).raise_for_status()
        ids = [b["id"] for b in mp.reading_order(mp.load(sid)) if b["kind"] == "image"]
        self.assertEqual(len(ids), len(pages))
        return sid, ids

    def test_every_picture_in_its_own_language_once(self):
        ko, en, ja = page("ko", "ko", "ko", "ko"), page("en", "en", "en", "en"), page("ja", "ja", "ja", "ja")
        sid, ids = self.capture(ko, en, ja)
        with mock.patch.object(mp, "chapter_ocr_lang", return_value="kor"):
            got = [mp.image_ocr(sid, b, "auto") for b in ids]
            self.assertEqual([g["read_as"] for g in got], ["kor", "eng", "jpn"])
            self.assertIn("여기서", got[0]["text"].replace(" ", ""))
            self.assertIn("help right now", got[1]["text"])
            self.assertIn("ここで", got[2]["text"].replace(" ", ""))
            with mock.patch.object(ocr_service, "ocr_image_file", side_effect=AssertionError("read again")), \
                    mock.patch.object(ocr_service, "page_language", side_effect=AssertionError("looked again")):
                self.assertEqual([mp.image_ocr(sid, b, "auto")["cached"] for b in ids], [True] * 3)
            s = mp.load(sid)
            blocks = [mp._block(s, b) for b in ids]
            self.assertTrue(all(mp._ocr_cache_usable(mp._ocr_cache(sid, b, s, "auto")[0]) for b in blocks))
            # What narration is told, and what can be spoken without AI.
            self.assertTrue(mp.narrate_image(sid, ids[1], "en", False, ocr_lang="auto")["ok"])
            no = mp.narrate_image(sid, ids[0], "en", False, ocr_lang="auto")
            self.assertEqual(no["reason"], "translation_required")
            self.assertIn("Korean", no["error"])
            job = mp._picture_job(sid, s, blocks[2], "hi", "natural", "auto")
            self.assertEqual((job["read_as"], job["language"], job["model_missing"]), ("jpn", "ja", None))
            # A language chosen by hand is used as it is.
            self.assertEqual(mp.image_ocr(sid, ids[0], "eng")["lang"], "eng")

    def test_english_bubbles_in_a_korean_chapter_are_not_lost(self):
        """The Korean model leaves them out while its own reading looks perfect."""
        sid, ids = self.capture(page("ko", "en", "ko", "en", "ko"), page("ko", "ko", "ko", "ko"))
        with mock.patch.object(mp, "chapter_ocr_lang", return_value="kor"):
            got = mp.image_ocr(sid, ids[0], "auto")
            self.assertEqual(set(got["read_as"].split("+")), {"kor", "eng"})
            self.assertIn("here", got["text"])
            self.assertIn("여기서", got["text"].replace(" ", ""))
            self.assertEqual(mp.image_ocr(sid, ids[1], "auto")["read_as"], "kor")

    def test_readings_saved_before_are_kept(self):
        sid, ids = self.capture(page("ko", "ko", "ko", "ko"))
        mp.image_ocr(sid, ids[0], "kor")  # as the app did before 27 Dec
        with mock.patch.object(mp, "chapter_ocr_lang", return_value="kor"), \
                mock.patch.object(ocr_service, "ocr_image_file", side_effect=AssertionError("read again")), \
                mock.patch.object(ocr_service, "page_language", side_effect=AssertionError("looked again")):
            self.assertEqual(mp.image_ocr(sid, ids[0], "auto")["read_as"], "kor")

    def test_a_failed_check_saves_nothing(self):
        sid, ids = self.capture(page("ko", "ko"))
        with mock.patch.object(mp, "chapter_ocr_lang", return_value="chi_sim"), \
                mock.patch.object(ocr_service, "page_language", return_value=None):
            with self.assertRaises(ocr.OcrError):
                mp.image_ocr(sid, ids[0], "auto")
        s = mp.load(sid)
        self.assertIsNone(mp.picture_language(sid, mp._block(s, ids[0])))

    def test_chapter_language_is_the_same_rule_as_the_page(self):
        for s, want in (({"language": "ko"}, "kor"), ({"language": "zh"}, "chi_sim+chi_tra"), ({"language": "zh-TW"}, "chi_tra"),
                        ({"language": "zh", "chinese_script": {"variant": "simplified"}}, "chi_sim"), ({}, "eng"),
                        ({"mixed_languages": ["en", "ja"]}, "eng+jpn"), ({"language": "es"}, "spa")):
            self.assertEqual(mp.chapter_ocr_lang(s), want)


class BasicInstall(unittest.TestCase):
    """A computer with English and Hindi text recognition only, as a new user has it:
    Magic Copy-Paste never reads out the wrong letters of another writing (31 Dec)."""

    def setUp(self):
        missing = {"eng", "hin"} - set(ocr.available_languages())  # asked before it is replaced below
        if missing:
            self.skipTest(f"Tesseract, or its data for {', '.join(sorted(missing))}, is not installed")
        self.c = TestClient(mm.app)
        for where in ("backend.ocr.available_languages", "backend.ocr_service.available_languages"):
            p = mock.patch(where, lambda: ("eng", "hin", "osd"))
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict("os.environ", {"MANGAVERSE_LINE_OCR": "0"})
        p.start()
        self.addCleanup(p.stop)

    def capture(self, lang: str) -> tuple[str, str]:
        if not (F / FONTS[lang]).is_file():
            self.skipTest(f"the font {FONTS[lang]} is not on this machine")
        sid, ids = Magic.capture(self, page(lang, lang, lang, lang))
        return sid, ids[0]

    def test_writing_that_cannot_be_read_is_never_spoken(self):
        for lang in ("ja", "ko", "zh-Hans", "zh-Hant"):
            with self.subTest(lang):
                sid, bid = self.capture(lang)
                got = mp.image_ocr(sid, bid, "auto")
                self.assertEqual(got["text"], "")
                self.assertIn("Japanese", got["unsure"])
                for ask in ("en", "hi"):
                    r = mp.narrate_image(sid, bid, ask, False, ocr_lang="auto")
                    self.assertEqual((r["ok"], r["error_code"], r["reason"]), (False, "needs_ai", "not_sure"))
                    self.assertIn("not installed", r["error"])
                self.assertEqual(mp._picture_job(sid, mp.load(sid), mp._block(mp.load(sid), bid), "en", "natural", "auto")["text"], "",
                                 "Gemini is not told wrong letters either")

    def test_english_and_hindi_are_read_as_before(self):
        for lang, part in (("en", "help right now"), ("hi", "मदद")):
            with self.subTest(lang):
                sid, bid = self.capture(lang)
                got = mp.image_ocr(sid, bid, "auto")
                self.assertIn(part, got["text"])
                self.assertNotIn("unsure", got)
                self.assertTrue(mp.narrate_image(sid, bid, lang, False, ocr_lang="auto")["ok"])

    def test_a_short_word_that_is_read_surely_is_kept(self):
        if not (F / "arialbd.ttf").is_file():
            self.skipTest("the font arialbd.ttf is not on this machine")
        im = Image.new("RGB", (700, 1000), "white")
        ImageDraw.Draw(im).text((40, 160), "NO", font=ImageFont.truetype(str(F / "arialbd.ttf"), 64), fill="black")
        sid, ids = Magic.capture(self, im)
        got = mp.image_ocr(sid, ids[0], "auto")
        self.assertEqual(got["text"].strip(), "NO")
        self.assertTrue(mp.narrate_image(sid, ids[0], "en", False, ocr_lang="auto")["ok"])

    def test_spanish_is_not_spoken_as_english(self):
        # Capitals without accents: the English model is sure of every letter.
        plain = ["QUE ESTA PASANDO AQUI", "NO ME LO PUEDO CREER", "LA PUERTA ESTABA ABIERTA", "TENGO QUE IR CON ELLA"]
        with mock.patch.dict(TEXT, {"es": plain}):
            sid, bid = self.capture("es")
        self.assertEqual(mp.image_ocr(sid, bid, "auto")["language"]["languages"], ["es"])
        self.assertEqual(mp.narrate_image(sid, bid, "en", False, ocr_lang="auto")["reason"], "translation_required")

    def test_looked_at_again_when_the_data_was_added(self):
        sid, bid = self.capture("ja")
        mp.image_ocr(sid, bid, "auto")
        b = mp._block(mp.load(sid), bid)
        self.assertTrue(mp.picture_language(sid, b)["unsure"])
        with mock.patch("backend.ocr.available_languages", lambda: ("eng", "hin", "jpn")):
            self.assertIsNone(mp.picture_language(sid, b))


M = Path(_testenv.OWNER_ROOT)
REAL = {"data/manga/a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1/pages/page-0009.jpg": "ja",
        "data/manga/b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2b2/pages/page-0007.jpg": "en",
        "data/manga/c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3c3/pages/page-0006.jpg": "ja",  # lies on its side
        "test_samples/multilingual/korean_manhwa/ko_peppercarrot_e26_p01.png": "ko",
        "test_samples/multilingual/chinese_simplified_horizontal/zh-hans_peppercarrot_e26_p01.png": "zh"}


@unittest.skipUnless(HAVE and all((M / p).is_file() for p in REAL), "real pages not on this machine")
class RealPages(unittest.TestCase):
    """Read-only: real pages are only opened."""

    def test_real_pages(self):
        for p, lang in REAL.items():
            with self.subTest(p[-30:]), Image.open(M / p) as im:
                self.assertEqual(pl.family(pl.detect(im)["languages"][0]), lang)


if __name__ == "__main__":
    unittest.main()
