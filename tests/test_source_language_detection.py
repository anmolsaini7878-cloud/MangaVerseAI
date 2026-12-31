"""Round 34: the source language is found automatically, in every reader.

Real Tesseract on drawn pages. The letters are drawn in fonts the script check
does not compare with (HP Simplified Hans, Microsoft JhengHei)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import book_language, books, chinese_script as cs, magic_paste as mp, main as mm
from backend import reading_direction as rd, story_service as ss
from backend.content_classifier import is_spanish
from backend.ocr import available_languages, tesseract_available

F = "C:/Windows/Fonts/"
FONT = {"zh-Hans": F + "hpsimplifiedhans-regular.ttf", "zh-Hant": F + "msjhbd.ttc", "ja": F + "YuGothB.ttc",
        "ko": F + "malgunbd.ttf", "en": F + "arialbd.ttf", "es": F + "arialbd.ttf"}
SAY = {
    "zh-Hans": ["我们该走了，时间不多", "你为什么还没说话", "这个问题让我来处理", "他们从东边进来", "请听我说，别动手"],
    "zh-Hant": ["我們該走了，時間不多", "你為什麼還沒說話", "這個問題讓我來處理", "他們從東邊進來", "請聽我說，別動手"],
    "ja": ["今日は学校に行きますか", "君の名前は何ですか", "これは大切な本です", "早く逃げてください", "明日また会いましょう"],
    "ko": ["지금 어디로 가는 거야", "나는 너를 믿고 있어", "오늘은 정말 춥구나", "빨리 여기서 나가자", "그 사람은 누구였지"],
    "en": ["WHERE ARE YOU GOING NOW", "I DO NOT BELIEVE YOU", "THE DOOR WAS OPEN", "WE MUST LEAVE HERE", "WHO WAS THAT MAN"],
    "es": ["QUE ESTA PASANDO AQUI", "NO ME LO PUEDO CREER", "LA PUERTA ESTABA ABIERTA", "TENGO QUE IR CON ELLA", "PERO ESTE NO ES EL"],
}
HAVE = tesseract_available() and {"chi_sim", "chi_tra", "jpn", "kor", "eng", "spa"} <= set(available_languages())
FONTS_OK = all(Path(f).is_file() for f in FONT.values()) and bool(cs._fonts())  # noqa: SLF001
APP = "http://localhost:5173"


def page(lang: str | None, lines: list[str], seed: int = 0) -> bytes:
    im = Image.new("RGB", (900, 1200), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((40 + seed, 620, 860, 1150), outline="black", width=4)
    d.ellipse((200, 700, 420 + 5 * seed, 1000), fill=(120, 140, 160 + seed))
    for i, ln in enumerate(lines):
        d.text((60, 80 + 110 * i), ln, font=ImageFont.truetype(FONT[lang or "en"], 58), fill="black")
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def chapter(lang: str, n: int = 4) -> list[bytes]:
    return [page(lang, [SAY[lang][(i + k) % 5] for k in range(4)], i) for i in range(n)]


class Words(unittest.TestCase):
    def test_spanish_is_told_from_english_only_on_clear_evidence(self):
        self.assertTrue(is_spanish("Pero no sé qué quieres. La casa está en el valle, y ella vive con su madre."))
        self.assertTrue(is_spanish("QUE ESTA PASANDO AQUI PERO COMO ES QUE LA PUERTA ESTABA CON EL"), "capitals without accents")
        for t in ("Where are you going? The door was open and he left.", "", None, "NO!", "Maria and Jose went to La Paz to see the sea.",
                  "Je ne sais pas ce que tu veux dire avec cette histoire. Il est dans la maison en ville, et elle le sait.",
                  "Eu não sei o que você quer com a minha casa. Ela está em um lugar que ele não conhece, para mim."):
            self.assertFalse(is_spanish(t), t)

    def test_books_and_pasted_text(self):
        self.assertEqual(books.guess_language("La puerta estaba abierta, pero no había nadie en la casa. Ella no sabía qué hacer."), "es")
        self.assertEqual(books.guess_language("The door was open, but there was nobody in the house."), "en")
        self.assertFalse(ss.spoken_script_fits("La puerta estaba abierta", "en", "es"), "never the English voice")

    def test_page_text_says_its_own_language(self):
        for text, src, want in (("我们该走了", None, "zh"), ("今日は学校", None, "ja"), ("学校", "ja", "ja"), ("지금 어디", None, "ko"),
                                ("Where", None, "en"), ("La casa", "es", "es"), ("वह गया", None, "hi"), ("12 !?", None, None)):
            self.assertEqual(ss.text_language(text, src), want, text)

    def test_votes(self):
        v = lambda **k: {"ko": 0, "ja": 0, "zh": 0, "en": 0, **k}  # noqa: E731
        self.assertEqual(rd.source_language(v(ja=30, zh=45)), "ja", "kanji do not make Japanese Chinese")
        self.assertEqual(rd.source_language(v(ja=1, zh=37)), "zh", "the owner's chapter: one misread kana")
        self.assertEqual(rd.source_language(v(ko=40, zh=6)), "ko")
        self.assertIsNone(rd.source_language(v(zh=4)), "too little: not guessed")
        self.assertIsNone(rd.source_language(v()), "no text at all: not a language")
        self.assertIsNone(rd.source_language(v(ja=30, en=30)), "half and half")


class Script(unittest.TestCase):
    def test_uncertain_is_not_simplified(self):
        self.assertIsNone(cs.decide([])["variant"])
        self.assertIsNone(cs.decide([{"说說": [3, 0]}])["variant"], "one character, however often")
        self.assertIsNone(cs.decide([{"说說": [1, 0], "们們": [1, 0], "这這": [0, 1], "来來": [0, 1]}])["variant"])

    def test_evidence_adds_up_over_the_pages(self):
        pages = [{"说說": [0, 1]}, {}, {"们們": [0, 2]}, {"这這": [0, 1]}]
        self.assertIsNone(cs.decide(pages[:3])["variant"])
        self.assertEqual(cs.decide(pages)["variant"], "traditional")

    def test_unknown_chinese_is_read_with_both_models(self):
        r = book_language.resolve("0" * 32, {"language": "zh"})
        self.assertEqual(r["ocr_lang"], "chi_sim+chi_tra")
        self.assertEqual(mp.ocr_choice_language("chi_sim+chi_tra"), (None, ""))
        self.assertEqual(mp.ocr_choice_language("jpn+eng")[0], "ja")
        self.assertEqual(mp.ocr_choice_language("spa")[0], "es")


@unittest.skipUnless(HAVE and FONTS_OK, "OCR languages or fonts missing")
class Pictures(unittest.TestCase):
    """Chapters that are only pictures, without any language tag."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def info(self, pages: list[bytes]) -> dict:
        d = Path(self.tmp.name) / uuid.uuid4().hex
        d.mkdir()
        files = []
        for i, b in enumerate(pages):
            files.append(d / f"page-{i:04d}.png")
            files[-1].write_bytes(b)
        info = rd.detect(files)
        if info["source_language"] == "zh" and not info["chinese_script"]["variant"]:
            info["chinese_script"] = cs.from_pictures(files)
        return info

    def test_every_language(self):
        for lang in SAY:
            with self.subTest(lang):
                i = self.info(chapter(lang))
                self.assertEqual(i["source_language"], lang[:2], i["votes"])
                got = book_language.resolve("0" * 32, book_language.facts({"direction_detection": i}))
                if lang == "en":
                    self.assertIsNone(got, "Latin letters: as before")
                else:
                    self.assertEqual(got["code"], lang)

    def test_empty_pages_do_not_hide_the_language(self):
        blank = page(None, [])
        i = self.info([blank, blank, *chapter("zh-Hant", 4), blank])
        self.assertEqual((i["source_language"], i["chinese_script"]["variant"]), ("zh", "traditional"))

    def test_only_drawings_is_no_language(self):
        i = self.info([page(None, [], k) for k in range(4)])
        self.assertIsNone(i["source_language"])

    def test_a_few_foreign_pages_do_not_change_it(self):
        i = self.info([*chapter("ko", 5), page("en", ["TRANSLATED BY FANS"])])
        self.assertEqual(i["source_language"], "ko")

    def test_a_broken_picture_is_only_a_picture_less(self):
        i = self.info([b"broken", *chapter("zh-Hans", 4)])
        self.assertEqual((i["source_language"], i["chinese_script"]["variant"]), ("zh", "simplified"))


@unittest.skipUnless(HAVE and FONTS_OK, "OCR languages or fonts missing")
class Magic(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids: list[str] = []

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def send(self, pages: list[bytes], **more) -> dict:
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.sids.append(sid)
        man = {"file_count": len(pages), "blocks": [{"kind": "image", "file": i} for i in range(len(pages))], **more}
        r = self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps(man)}, headers={"Origin": APP},
                        files=[("files", (f"{i}.png", b, "image/png")) for i, b in enumerate(pages)])
        self.assertIn(r.status_code, (200, 201), r.text)
        return r.json()["session"]

    def test_script_found_without_any_tag_and_told_to_the_narrator(self):
        for lang, variant in (("zh-Hans", "simplified"), ("zh-Hant", "traditional")):
            with self.subTest(lang):
                s = self.send(chapter(lang), page_lang="en")
                self.assertEqual((s["language"], s["chinese_script"]["variant"], s["chinese_script"]["source"]), ("zh", variant, "pictures"))
                self.assertEqual(mp.session_source_language(mp.load(s["id"]))[0], lang)

    def test_the_pictures_win_over_a_wrong_website_tag(self):
        s = self.send(chapter("zh-Hant"), page_lang="zh-CN")
        self.assertEqual(s["chinese_script"]["variant"], "traditional")

    def test_an_older_chapter_is_completed_when_opened_once(self):
        s = self.send(chapter("zh-Hant"), page_lang="en")
        sid = s["id"]
        old = mp.load(sid)
        for k in ("chinese_script", "chinese_script_check"):
            old.pop(k, None)
        old["direction_detection"]["info"].pop("chinese_script")
        old["chinese_script"] = None
        old["analysis"] = {"ocr_lang": "chi_sim", "at": "2026-12-24T00:00:00Z"}
        old["progress"] = {"block": "b3", "lang": "hi", "ai": False, "mode": "auto"}
        mp.save(old)
        with mock.patch.object(cs, "from_pictures", wraps=cs.from_pictures) as look:
            for _ in range(2):
                got = self.c.get(f"/api/magic/sessions/{sid}").json()
        self.assertEqual(got["chinese_script"]["variant"], "traditional")
        self.assertEqual(look.call_count, 1, "found out once, then remembered")
        self.assertEqual((got["progress"]["block"], got["progress"]["ai"]), ("b3", False), "place and choice kept")
        self.assertEqual(got["reconstruction"]["order"], s["reconstruction"]["order"], "page order kept")

    def test_undecided_is_asked_once_and_never_called_simplified(self):
        with mock.patch.object(cs, "from_pictures", return_value=cs.decide([])) as look, mock.patch.object(cs, "look", return_value={}):
            s = self.send(chapter("zh-Hans"), page_lang="en")
            self.c.get(f"/api/magic/sessions/{s['id']}")
        self.assertIsNone(s["chinese_script"])
        self.assertEqual(look.call_count, 1)
        self.assertIsNone(mp.session_source_language(mp.load(s["id"]))[0])

    def test_one_or_two_pictures_and_spanish(self):
        self.assertEqual(self.send(chapter("ja", 2))["language"], "ja")
        self.assertEqual(self.send(chapter("es", 4), page_lang="en")["language"], "es")

    def test_own_choice_is_told_apart_from_the_default(self):
        s = self.send(chapter("en", 1))
        put = lambda **k: self.c.put(f"/api/magic/sessions/{s['id']}/progress", json={"block": None, "lang": "hi", "ai": False, **k},  # noqa: E731
                                     headers={"Origin": APP}).json()
        self.assertFalse(put(ai_chosen=False)["ai_chosen"])
        self.assertTrue(put()["ai_chosen"], "an older page of the app: its value counts as the choice")


@unittest.skipUnless(HAVE and FONTS_OK, "OCR languages or fonts missing")
class Reader(unittest.TestCase):
    """A new CBZ in the Manga Reader / Story Mode."""

    def test_the_first_page_waits_for_the_language(self):
        import zipfile

        c = TestClient(mm.app)
        for lang, want in (("zh-Hant", "chi_tra"), ("ja", "jpn"), ("es", "spa")):
            with self.subTest(lang):
                buf = io.BytesIO()
                with zipfile.ZipFile(buf, "w") as z:
                    for i, b in enumerate(chapter(lang, 4)):
                        z.writestr(f"p{i}.png", b)
                r = c.post("/api/library/import", files=[("files", (f"{lang}.cbz", buf.getvalue(), "application/zip"))], headers={"Origin": APP})
                self.assertIn(r.status_code, (200, 201), r.text)
                body = r.json()
                mid = body.get("manga_id") or body.get("id") or body["manga"]["id"]
                o = c.post(f"/api/library/{mid}/pages/1/ocr?lang=auto", headers={"Origin": APP}).json()
                self.assertEqual(o["lang"], want, o["notes"])
                self.assertEqual(book_language.resolve_source(mid, 1)["source_language"], lang)
                c.delete(f"/api/library/{mid}", headers={"Origin": APP})


class StoryPageText(unittest.TestCase):
    """Page text is labelled with the language it is in, not the one asked for."""

    def test_labels(self):
        from backend.library import library_service
        from backend.ocr_service import OcrPageResult, ocr_service

        mid = uuid.uuid4().hex
        library_service.create_entry("L", "images", "t.png", manga_id=mid, page_count=3)
        self.addCleanup(library_service.delete_entry, mid) if hasattr(library_service, "delete_entry") else None
        for n, (t, lang) in enumerate((("我们该走了时间不多", "chi_sim"), ("他们从东边进来", "chi_sim"), ("Hello there", "eng")), 1):
            ocr_service._save_cache(OcrPageResult(page_number=n, text=t, source="ocr", lang=lang), mid)  # noqa: SLF001
        self.assertEqual([x.language for x in ss.story_service.generate_segments_from_ocr(mid, lang="hi")], ["zh", "zh", "en"])


if __name__ == "__main__":
    unittest.main()
