"""Name transliteration for the Hindi voice (Chinese pinyin, Korean RR, Japanese
romaji). Non-names / other languages must be left alone (None), never guessed."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest

from backend.translit import (
    korean_to_devanagari, korean_to_english, pinyin_to_devanagari, pinyin_to_english, romaji_to_english,
    to_devanagari, to_english,
)


class Pinyin(unittest.TestCase):
    def test_names(self):
        cases = {"Fang Yue": "फ़ांग युए", "Fang Zhong": "फ़ांग झोंग", "Xiao Mei": "श्याओ मेई",
                 "Zhang": "झांग", "Shi": "शी", "Chen": "चेन", "Zhou": "झोउ", "Li": "ली", "Wu": "वू", "Qing": "चिंग"}
        for name, want in cases.items():
            self.assertEqual(pinyin_to_devanagari(name), want, name)

    def test_english_words_are_not_pinyin(self):
        for w in ("Spring", "Master", "Hello", "Lord", "Harry", "Gu Yuan Clan"):
            self.assertIsNone(pinyin_to_devanagari(w), w)


class Korean(unittest.TestCase):
    def test_names(self):
        cases = {"Sung Jinwoo": "सुंग जिनवू", "Cha Hae-in": "चा हेइन", "Park": "पार्क", "Lee": "ली",
                 "Yoo Jinho": "यू जिनहो", "Kim": "किम", "Minji": "मिनजी",
                 # 20 Dec "-young" is one syllable (영)
                 "Han Boyoung": "हान बोयंग", "Jaeyoung": "जेयंग", "Kim Okja": "किम ओकजा",
                 "Yoo Joonghyuk": "यू जूंगह्यूक"}
        for name, want in cases.items():
            self.assertEqual(korean_to_devanagari(name), want, name)

    def test_non_romanization_refused(self):
        for w in ("Master", "Hunter's", "S-rank"):
            self.assertIsNone(korean_to_devanagari(w), w)


class Dispatch(unittest.TestCase):
    def test_by_source_language_only(self):
        self.assertEqual(to_devanagari("Makoto", "ja"), "माकोतो")
        self.assertEqual(to_devanagari("Fang Yue", "zh"), "फ़ांग युए")
        self.assertEqual(to_devanagari("Jinwoo", "ko"), "जिनवू")
        self.assertIsNone(to_devanagari("Harry", "en"), "English names are left to the voice")
        self.assertIsNone(to_devanagari("Fang Yue", "hi"))



class EnglishVoice(unittest.TestCase):
    """Respellings for the ENGLISH voice: plain English letters, only where
    English spelling rules would misread the name; None = leave it alone."""

    def test_pinyin(self):
        cases = {"Fang Yue": "Fahng Yoo-eh", "Xiao Mei": "Shyow May", "Qin": "Chin", "Zhang Wei": "Jahng Way",
                 "Gu Yuan": "Goo Yoo-en", "Bai Ning": "Bye Ning", "Li": "Lee", "Cai": "Tsye", "Xu": "Shyoo",
                 "Zhi": "Jr", "Si": "Suh"}
        for name, want in cases.items():
            self.assertEqual(pinyin_to_english(name), want, name)

    def test_pinyin_needs_no_hint(self):
        for name in ("Ning", "Lin", "Ming"):
            self.assertIsNone(pinyin_to_english(name), name)

    def test_korean_only_misread_vowels(self):
        cases = {"Seo-yeon": "Suh-yuhn", "Cha Hae-in": "Cha Heh-in", "Song Eun-ji": "Song Un-ji", "Seo": "Suh"}
        for name, want in cases.items():
            self.assertEqual(korean_to_english(name), want, name)
        for name in ("Sung Jinwoo", "Min-ji", "Park", "Kim"):
            self.assertIsNone(korean_to_english(name), name)

    def test_japanese_long_vowels_and_final_e(self):
        cases = {"Sasuke": "Sasukeh", "Ryuu": "Ryoo", "Kyouko": "Kyohko", "Kyōko": "Kyohko", "Rei": "Ray",
                 "Yuuki": "Yooki"}
        for name, want in cases.items():
            self.assertEqual(romaji_to_english(name), want, name)
        for name in ("Sakura", "Makoto", "Hinata", "Haruto", "Shun'ichi"):
            self.assertIsNone(romaji_to_english(name), name)

    def test_ordinary_english_untouched(self):
        for w in ("Spring", "Master", "Cicada", "Chinese", "Awakening", "Hunter", "Lord"):
            for lang in ("zh", "ko", "ja"):
                self.assertIsNone(to_english(w, lang), (w, lang))
        self.assertIsNone(to_english("Harry", "en"))

    def test_final_e_only_with_name_evidence(self):
        self.assertEqual(to_english("Sasuke", "ja"), "Sasukeh")
        self.assertIsNone(to_english("Sasuke", "ja", sure_name=False))
        self.assertIsNone(to_english("Same", "ja", sure_name=False), "English word that is also valid romaji")
        self.assertEqual(to_english("Ryuu", "ja", sure_name=False), "Ryoo", "long vowels are never English")


if __name__ == "__main__":
    unittest.main()
