"""Japanese manga OCR (owner-approved, Japanese only).

The fixture `fixtures/synthetic_japanese_page.png` is a SYNTHETIC page drawn
with a Windows font (two vertical speech bubbles read right to left, a vertical
line with furigana, a large sound effect, a horizontal narration box). It is
not a scanned manga page: it proves the layout handling, not real-world
accuracy.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from pathlib import Path

from PIL import Image  # noqa: E402

from backend.ocr import available_languages, japanese_ocr_settings, tesseract_available  # noqa: E402
from backend.ocr_service import OcrService, OcrWord, japanese_reading_order  # noqa: E402

FIXTURE = Path(__file__).parent / "fixtures" / "synthetic_japanese_page.png"


def W(text, left, top, w=40, h=40, conf=95.0):
    return OcrWord(text=text, confidence=conf, left=left, top=top, width=w, height=h, block=1, line=1)


class TestJapaneseSettings(unittest.TestCase):
    def test_other_languages_unchanged(self):
        for lang in ("eng", "hin", "eng+hin", "spa"):
            self.assertEqual(japanese_ocr_settings(lang, ("eng", "hin", "chi_sim", "spa", "jpn", "jpn_vert")), (lang, ""))
        # Chinese (R3, 2026-12-13) intentionally uses the same sparse mode with
        # its vertical model; asserted in tests/test_chinese_ocr.py.
        self.assertEqual(japanese_ocr_settings("chi_sim", ("chi_sim",)), ("chi_sim", "--psm 12"))

    def test_japanese_uses_both_models_and_sparse_layout(self):
        self.assertEqual(japanese_ocr_settings("jpn", ("jpn", "jpn_vert")), ("jpn+jpn_vert", "--psm 12"))
        self.assertEqual(japanese_ocr_settings("jpn_vert", ("jpn", "jpn_vert")), ("jpn_vert+jpn", "--psm 12"))
        # Only installed models are added.
        self.assertEqual(japanese_ocr_settings("jpn", ("jpn",)), ("jpn", "--psm 12"))


class TestJapaneseReadingOrder(unittest.TestCase):
    def test_bubbles_right_to_left_columns_right_to_left(self):
        words = [
            # left bubble (read second): one column
            W("何", 100, 100), W("だ", 100, 142), W("と", 100, 184),
            # right bubble (read first): two columns, right column first
            W("お", 560, 100), W("い", 560, 142), W("待", 515, 100), W("て", 515, 142), W("よ", 515, 184),
        ]
        self.assertEqual(japanese_reading_order(words), "おい待てよ\n何だと")

    def test_furigana_dropped_and_sfx_noise_ignored(self):
        words = [
            W("学", 300, 300, 50, 50), W("校", 300, 352, 50, 50), W("へ", 300, 404, 50, 50),
            W("が", 352, 300, 18, 18), W("っ", 352, 320, 18, 18),  # furigana, right of the kanji
            W("t(", 50, 600, 60, 60, conf=10.0),  # sound-effect artwork misread
        ]
        self.assertEqual(japanese_reading_order(words), "学校へ")

    def test_horizontal_box_reads_left_to_right(self):
        words = [W("その", 100, 900, 80, 40), W("夜、", 185, 900, 80, 40), W("町", 270, 900, 40, 40)]
        self.assertEqual(japanese_reading_order(words), "その夜、町")

    @staticmethod
    def column(block, left, *parts, top=100, size=50, conf=95.0):
        """One column as Tesseract gives it: its own block, characters in reading order."""
        out, y = [], top
        for p in parts:
            out.append(OcrWord(text=p, confidence=conf, left=left, top=y, width=size, height=size * len(p), block=block, line=1001))
            y += size * len(p)
        return out

    def test_a_bubble_of_many_short_columns_is_read_down_not_across(self):
        """(28 Dec, real pages: six short columns are as wide as they are tall.)"""
        words = [*self.column(1, 400, "そこ", "で"), *self.column(2, 340, "医師", "免許", "を"),
                 *self.column(3, 280, "取得", "した"), *self.column(4, 220, "者", "の"), *self.column(5, 160, "大半", "は")]
        self.assertEqual(japanese_reading_order(words), "そこで医師免許を取得した者の大半は")

    def test_dialogue_beside_big_artwork_is_not_taken_for_furigana(self):
        words = [*self.column(1, 300, "尿量", "を", "確保", "して"), *self.column(2, 240, "おいて", "くれ"),
                 OcrWord(text="ーーシン", confidence=30.0, left=40, top=80, width=180, height=130, block=3, line=1001)]
        text = japanese_reading_order(words)
        self.assertIn("尿量を確保しておいてくれ", text)

    def test_a_reading_aid_beside_its_column_is_left_out(self):
        words = [*self.column(1, 300, "学校", "へ"), *self.column(2, 354, "がっ", "こう", size=20)]
        self.assertEqual(japanese_reading_order(words), "学校へ")


@unittest.skipUnless(tesseract_available() and {"jpn", "jpn_vert"} <= set(available_languages()),
                     "Tesseract with jpn + jpn_vert not installed")
class TestSyntheticJapanesePage(unittest.TestCase):
    def test_dialogue_and_narration_found_in_reading_order(self):
        r = OcrService()._ocr_pil(Image.open(FIXTURE).convert("RGB"), "jpn")
        text = japanese_reading_order(r.words) or ""
        for part in ("待てよ", "何だと", "学校へ行く", "その夜、町は静かだった。"):
            self.assertIn(part, text, text)
        self.assertLess(text.index("待てよ"), text.index("何だと"))  # right bubble first
        self.assertNotIn("がっこう", text)  # furigana left out
        self.assertNotIn("t(", text)  # sound-effect noise left out


class TwoLatinLines(unittest.TestCase):
    """A Latin bubble on a Japanese page: "WAIT FOR" above "ME" was read "WAIT FORME" (1 Jan)."""

    def text(self, *lines: str) -> str:
        from backend.ocr_service import OcrWord, cjk_bubble_boxes

        words = [OcrWord(text=t, confidence=95.0, left=100, top=100 + 60 * i, width=30 * len(t), height=44, block=1, line=i + 1)
                 for i, t in enumerate(lines)]
        both = {"|".join(b["text"] for b in cjk_bubble_boxes(words, line_boxes=line_reader) or []) for line_reader in (True, False)}
        self.assertEqual(len(both), 1, both)  # the line reader and Tesseract alone
        return both.pop()

    def test_latin_lines_get_a_space(self) -> None:
        self.assertEqual(self.text("PLEASE WAIT FOR", "ME AT THE STATION."), "PLEASE WAIT FOR ME AT THE STATION.")
        self.assertEqual(self.text("WAIT, TOM.", "IT'S ME!"), "WAIT, TOM. IT'S ME!")

    def test_japanese_lines_and_a_hyphen_do_not(self) -> None:
        self.assertEqual(self.text("どうして黙って", "いたんですか"), "どうして黙っていたんですか")
        self.assertEqual(self.text("彼はOK", "と言った"), "彼はOKと言った")
        self.assertEqual(self.text("UNDER-", "GROUND"), "UNDER-GROUND")


if __name__ == "__main__":
    unittest.main()
