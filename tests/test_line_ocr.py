"""The line reader (28 Dec): bubbles from whole lines, agreement of two readers,
languages from the lines, and the way back to Tesseract. The model runs are
skipped where the model files are not installed."""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import importlib.util
import math
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from backend import line_groups as lg
from backend import line_ocr as lo
from backend.ocr_service import OcrPageResult, OcrWord, ocr_service, reader_text_order

FONTS = Path("C:/Windows/Fonts")


def w(text, l, t, r, b, conf=99.0):
    return OcrWord(text=text, confidence=conf, left=l, top=t, width=r - l, height=b - t)


def texts(words):
    return {b["text"] for b in lg.bubbles(words)}


class Bubbles(unittest.TestCase):
    def test_columns_right_to_left_and_a_drawn_sound_beside_stays_apart(self):
        """Real boxes (a Japanese test book page 7): the sound under the bubble was joined to it and turned it sideways."""
        got = texts([w("3時間しか", 335, 350, 414, 672), w("寝てねえ……", 260, 355, 333, 724), w("ゴシ", 245, 760, 455, 858)])
        self.assertEqual(got, {"3時間しか寝てねえ……", "ゴシ"})

    def test_bubbles_that_only_come_near_with_their_corners(self):
        """Real boxes: two bubbles one above the other were read as one sentence."""
        got = texts([w("普段の俺は", 345, 758, 367, 846), w("蝶が集まるくらい", 318, 757, 343, 892), w("緩みっ放し", 294, 757, 318, 847),
                     w("だぜ", 274, 757, 296, 797), w("最後の尋問と", 352, 954, 373, 1057), w("やらで", 333, 956, 351, 1007),
                     w("朝どころか昨晩も", 306, 954, 329, 1090), w("喰ってねえ", 281, 954, 303, 1043)])
        self.assertEqual(got, {"普段の俺は蝶が集まるくらい緩みっ放しだぜ", "最後の尋問とやらで朝どころか昨晩も喰ってねえ"})

    def test_furigana_goes_and_small_kana_dialogue_stays(self):
        got = texts([w("職安行って", 648, 921, 671, 1016), w("しょくあん", 672, 923, 682, 961), w("朝帰りたぁ", 619, 920, 644, 1017)])
        self.assertEqual(got, {"職安行って朝帰りたぁ"})
        self.assertEqual(texts([w("ふう", 100, 100, 110, 130)]), {"ふう"}, "small letters alone are dialogue")

    def test_lines_across(self):
        got = texts([w("ごめんなさい", 208, 41, 346, 66), w("4個だけで", 221, 71, 331, 95), w("いいです…", 214, 98, 336, 130),
                     w("うむむ…", 897, 66, 990, 110)])
        self.assertEqual(got, {"ごめんなさい4個だけでいいです…", "うむむ…"})

    def test_unsure_readings_are_left_out(self):
        self.assertEqual(texts([w("嘉", 455, 510, 622, 754, 28), w("オイ", 475, 291, 521, 372)]), {"オイ"})

    def test_nothing(self):
        self.assertEqual(lg.bubbles([]), [])
        text, _n = reader_text_order("", [], "jpn", None, None, False, "ppocr")
        self.assertEqual(text, "")


def said(text, sure):
    """A reading with one certainty, or one for every letter."""
    return [(c, sure[i] if isinstance(sure, (list, tuple)) else sure) for i, c in enumerate(text)]


def vote(*readings, own=None):
    return lo._vote([said(t, c) for t, c in readings], own)[0]


class SeveralReaders(unittest.TestCase):
    def test_korean_letters_of_all_and_gaps_of_the_korean_reader(self):
        """Tesseract puts a gap after every syllable."""
        self.assertEqual(vote(("어서 준비헤, 같이", .75), ("어서 준비해, 같이", .8), ("어 서 준 비 해, 같 이", .96), own=2), "어서 준비해, 같이")
        self.assertEqual(vote(("그3H,", .7), ("그래,", .9), ("그 래,", .95), own=2), "그래,")
        self.assertEqual(vote(("후추잖아", .84), ("", 0), own=1), "후추잖아", "nothing read is no better reading")

    def test_one_wrong_letter_is_outvoted(self):
        self.assertEqual(vote(("안명하세요", .9), ("안녕하세요", .85), ("안녕하세요", .8)), "안녕하세요")
        self.assertEqual(vote(("यह रास्ता सहीं नहीं है।", .97), ("यह रास्ता सही नहीं है।", .93), ("यह रास्ता सही नहीं है।", .9)), "यह रास्ता सही नहीं है।")

    def test_no_letter_nobody_read(self):
        for x in ((("갑못만", .5), ("갑옷만", .6), ("갇옷만", .4)), (("चतावनी", .6), ("चेतावनी", .8), ("चेतावन", .7))):
            got = vote(*x)
            self.assertTrue(set(got) <= set("".join(t for t, _c in x)), got)
        self.assertEqual(vote(("चतावनी", .6), ("चेतावनी", .9), ("चेतावन", .9)), "चेतावनी", "a sign one cut lost comes back")

    def test_a_quite_different_reading_never_replaces(self):
        """However sure it is, and also when it is the longest."""
        self.assertEqual(vote(("… 내일 있어?", .84), ("… 내일 있어?", .8), ("비보 짐 박 하 하 하 하 하 하", .99), own=2), "… 내일 있어?")

    def test_one_letter_too_many_needs_most_of_them(self):
        self.assertEqual(vote(("आग", .9), ("आग", .9), ("आगक", .9)), "आग")
        self.assertEqual(vote(("आग", .8), ("आगे", .9), ("आगे", .9)), "आगे")

    def test_nothing_read(self):
        self.assertEqual(lo._vote([[], []]), ("", 0.0))

    def test_spanish_accents(self):
        self.assertEqual(lo._agree("spa", "senorita Azafran.", 98, "señorita Azafrán.", 91)[0], "señorita Azafrán.")
        self.assertEqual(lo._agree("eng", "What a day!", 84, "[I] xX", 95)[0], "What a day!")


class Slanted(unittest.TestCase):
    def test_a_slanted_line_is_set_straight(self):
        a = math.radians(12)
        pts = np.array([(200 + x * math.cos(a) - y * math.sin(a), 200 + x * math.sin(a) + y * math.cos(a)) for x in range(-90, 91, 6) for y in (-10, 0, 10)], np.float32)
        t = lo._slant(pts)
        self.assertIsNotNone(t)
        self.assertAlmostEqual(abs(t[4]), 12, delta=1.5)
        self.assertAlmostEqual(max(t[2], t[3]), 180, delta=8)
        box = lo.Box((100, 160, 300, 240))
        box.turn = t
        self.assertLess(min(lo.cut_out(Image.new("RGB", (400, 400), "white"), box).size), 40, "only the line, not the corners")

    def test_a_straight_line_stays(self):
        pts = np.array([(x, y) for x in range(0, 200, 5) for y in range(0, 20, 4)], np.float32)
        self.assertIsNone(lo._slant(pts))

    def test_room_above_moves_only_the_top(self):
        im = Image.new("RGB", (400, 400), "white")
        self.assertEqual(tuple(lo._wider(lo.Box((50, 50, 150, 80)), 0, 6, im)), (50, 44, 150, 80))
        b = lo.Box((50, 50, 150, 80))
        b.turn = (100.0, 65.0, 90.0, 20.0, 0.0)
        self.assertEqual(lo._wider(b, 0, 6, im).turn, (100.0, 62.0, 90.0, 26.0, 0.0))


class Pieces(unittest.TestCase):
    def test_a_page_whole_a_strip_in_pieces_without_gaps(self):
        self.assertEqual(lo._pieces(1500, 1000), [(0, 1500)])
        for h in (2100, 15000, 90000):
            p = lo._pieces(h, 800)
            self.assertEqual((p[0][0], p[-1][1]), (0, h))
            self.assertTrue(all(b[0] < a[1] for a, b in zip(p, p[1:])), h)
            self.assertLessEqual(len(p), lo.MAX_PIECES + 1)


class WayBack(unittest.TestCase):
    """Tesseract reads the page whenever the line reader cannot."""

    def setUp(self):
        lo.forget()
        self.addCleanup(lo.forget)

    def test_switched_off_or_not_installed(self):
        im = Image.new("RGB", (200, 200), "white")
        with mock.patch.dict(os.environ, {"MANGAVERSE_LINE_OCR": "0"}):
            self.assertIsNone(lo.read(im, "jpn"))
            self.assertIsNone(lo.languages(im))
        with tempfile.TemporaryDirectory() as d, mock.patch.object(lo, "MODEL_DIR", Path(d)):
            self.assertFalse(lo.available())
            self.assertIsNone(lo.read(im, "jpn"))

    @unittest.skipUnless(importlib.util.find_spec("onnxruntime"), "optional package onnxruntime is not installed (backend/requirements-tts.txt)")
    def test_a_changed_model_file_is_never_run(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(lo, "MODEL_DIR", Path(d)):
            for fs in lo.FILES.values():
                for f in fs:
                    (Path(d) / f).write_bytes(b"x")
            (Path(d) / "SHA256SUMS").write_text("0" * 64 + " *find.onnx\n", encoding="utf-8")
            self.assertTrue(lo.available())
            self.assertIsNone(lo.read(Image.new("RGB", (200, 200), "white"), "jpn"))
            self.assertFalse(lo.available(), "not tried again with every page")

    @_testenv.needs_tesseract()
    def test_other_languages_and_the_page_result(self):
        self.assertFalse(lo.supports("fra"))
        self.assertFalse(lo.supports("jpn+fra"))
        self.assertTrue(lo.supports("jpn+jpn_vert+eng"))
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.png"
            Image.new("RGB", (300, 300), "white").save(f)
            with mock.patch.object(lo, "read", return_value=None), \
                    mock.patch.object(ocr_service, "_ocr_pil", return_value=OcrPageResult(page_number=0, text="T", source="ocr")) as old:
                self.assertEqual(ocr_service.ocr_image_file(f, "eng").text, "T")
            old.assert_called_once()


class SideBySide(unittest.TestCase):
    """28 Dec: of two bubbles standing close together one sentence was made."""

    @staticmethod
    def w(text, l, t, r, b):
        return OcrWord(text=text, confidence=95, left=l, top=t, width=r - l, height=b - t)

    def test_a_line_across_two_bubbles_is_cut_between_them(self):
        rows = [self.w("Never go there", 100, 20, 300, 46), self.w("He was the", 360, 20, 500, 46),
                self.w("alone, my friend, last one we saw", 98, 50, 540, 76),
                self.w("do you hear?", 120, 80, 290, 106), self.w("in the forest.", 350, 80, 520, 106)]
        got = [w.text for w in lg.cut_apart(rows)]
        self.assertEqual(got[2:4], ["alone, my friend,", "last one we saw"])
        self.assertEqual(len(got), 6)

    def test_ordinary_lines_stay_whole(self):
        one = [self.w("Never go there", 100, 20, 300, 46), self.w("alone, my dear old friend, never", 40, 50, 480, 76),
               self.w("do you hear me?", 120, 80, 290, 106)]
        self.assertEqual(lg.cut_apart(one), one)
        broken = [self.w("Wait ...", 40, 20, 160, 46), self.w("... here", 230, 20, 380, 46), self.w("until the sun comes up again", 40, 50, 400, 76)]
        self.assertEqual(lg.cut_apart(broken), broken)  # one broken row is no second bubble

    def test_japanese_bubbles_that_touch(self):
        rows = [self.w("絶対に行くなと", 400, 20, 590, 45), self.w("最後に見たのは", 596, 22, 800, 47),
                self.w("言ったでしょう", 410, 50, 580, 75), self.w("森の中でした", 630, 52, 790, 77)]
        self.assertEqual(sorted(b["text"] for b in lg.bubbles(rows)), sorted(["絶対に行くなと言ったでしょう", "最後に見たのは森の中でした"]))

    def test_one_japanese_line_in_two_pieces_stays_one(self):
        rows = [self.w("絶対に行く", 400, 20, 500, 45), self.w("なと言った", 508, 20, 600, 45), self.w("でしょうねあなたは", 400, 50, 600, 75)]
        self.assertEqual([b["text"] for b in lg.bubbles(rows)], ["絶対に行くなと言ったでしょうねあなたは"])



@unittest.skipUnless(lo.available(), "the line reader's models are not installed")
class Models(unittest.TestCase):
    LINES = {"jpn": ("msgothic.ttc", ["今日はどこへ行くの？", "早く来てください"], "ja"),
             "chi_sim": ("msyh.ttc", ["你们是谁，这是哪里", "我们快走吧"], "zh-Hans"),
             "chi_tra": ("msjh.ttc", ["這裡發生什麼事了", "我們快點離開這裡"], "zh-Hant"),
             "kor": ("malgun.ttf", ["여기서 뭐 하고 있어?", "나는 절대 포기하지 않아"], "ko"),
             "eng": ("arial.ttf", ["Where are we going today?", "Please come quickly"], "en")}

    def page(self, font, lines):
        im = Image.new("RGB", (900, 1200), "white")
        d = ImageDraw.Draw(im)
        for i, t in enumerate(lines):
            d.text((90, 200 + 400 * i), t, fill="black", font=ImageFont.truetype(str(FONTS / font), 44))
        return im

    def test_every_language_is_known_and_read(self):
        for code, (font, lines, lang) in self.LINES.items():
            if not (FONTS / font).is_file():
                continue
            with self.subTest(code):
                im = self.page(font, lines)
                found = lo.languages(im)
                self.assertEqual(found["languages"], [lang])
                got = "".join(x["text"] for x in lo.read(im, found["ocr_lang"])["lines"]).replace(" ", "")
                for t in lines:
                    self.assertIn(lo._spaced(t, t).replace(" ", ""), got)

    def test_a_column_longer_than_a_piece_of_a_strip_is_read_whole(self):
        """28 Dec: such a column was cut in every piece and left out in all of them."""
        if not (FONTS / "msgothic.ttc").is_file():
            self.skipTest("no Japanese font")
        im = Image.new("RGB", (330, 1500), "white")
        d, f = ImageDraw.Draw(im), ImageFont.truetype(str(FONTS / "msgothic.ttc"), 60)
        columns = ("私は学校へ行きますからここで待っていて", "今日は良い天気ですね")
        for x, col in zip((210, 90), columns):
            for i, ch in enumerate(col):
                d.text((x, 60 + 70 * i), ch, font=f, fill="black")
        lines = lo.read(im, "jpn")["lines"]
        self.assertEqual(sorted(x["text"] for x in lines), sorted(columns))

    def test_a_failed_second_reading_never_loses_the_page(self):
        if not (FONTS / "malgun.ttf").is_file():
            self.skipTest("no Korean font")
        im = self.page("malgun.ttf", ["나는 절대 포기하지 않아"])
        with mock.patch.object(lo, "SURE", 1.01), \
                mock.patch.object(lo, "_tesseract_line", side_effect=RuntimeError("stopped")), self.assertLogs("backend.line_ocr", "WARNING"):
            self.assertIn("포기하지", lo.read(im, "kor")["lines"][0]["text"])

    def test_no_text_and_the_same_page_twice(self):
        self.assertIsNone(lo.languages(Image.new("RGB", (600, 800), "white")))
        im = self.page("arial.ttf", ["Hello there my friend"])
        lo.languages(im)
        with mock.patch.object(lo, "find_lines", side_effect=AssertionError("looked at twice")):
            self.assertTrue(lo.read(im, "eng")["lines"])

    def test_a_long_strip_is_read_to_its_end(self):
        im = Image.new("RGB", (700, 9000), "white")
        d = ImageDraw.Draw(im)
        f = ImageFont.truetype(str(FONTS / "arial.ttf"), 36)
        said = [f"Sentence number {i} stands here" for i in range(18)]
        for i, t in enumerate(said):
            d.text((60, 120 + 490 * i), t, fill="black", font=f)
        got = [x["text"] for x in lo.read(im, "eng")["lines"]]
        self.assertEqual(sorted(got), sorted(said), "every line once")


if __name__ == "__main__":
    unittest.main()
