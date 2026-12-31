"""Hindi voice: English loanwords keep their r ("Dancer" was heard as "Danca").

Root cause (measured 20 Dec with the engine's own phonemes): English words inside
Hindi narration go through US-English G2P, which writes the r as an r-coloured
vowel (Dancer -> dˈænsɚ) or drops it (world -> wˈɜːld); the Hindi voices do not
voice that as an r. The same word written in Devanagari (लांसर) gives ɖˈãsəɾ.
These tests check the TEXT->PHONEME step only; how it sounds needs a listener.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import sys
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "vendor_mithi"))

from mithi_tts import frontend as fe  # noqa: E402

from backend import mithi_service  # noqa: E402

MODEL = ROOT / "models" / "mithi-v2-flash"


class MarkedLetters(unittest.TestCase):
    """28 Dec: "Tōru" was said "T, o macron, ru" and "café" "caf, E acute", in both voices and every reader."""

    def test_the_letter_is_kept_and_the_mark_goes(self):
        for a, b in {"Tōru": "Toru", "café": "cafe", "Lǚ Bù": "Lu Bu", "Straße": "Strasse", "Łukasz": "Lukasz", "o\u0304kami": "okami",
                     "ज़िंदगी में Tōru, 5 × 3": "ज़िंदगी में Toru, 5 × 3", "कि\u0301": "कि\u0301"}.items():
            self.assertEqual(fe.plain_letters(a), b)

    @unittest.skipUnless((MODEL / "config.json").is_file(), "Mithi model not installed")
    def test_no_mark_is_said(self):
        fe.configure(str(MODEL))
        for lang, frame in (("hi", "{} आया।"), ("en", "Then {} came.")):
            for a, b in (("Tōru", "Toru"), ("Gojō", "Gojo"), ("café", "cafe"), ("señor", "senor"), ("naïve", "naive")):
                self.assertEqual(fe.phonemes(frame.format(a), lang)[1], fe.phonemes(frame.format(b), lang)[1])

    def test_old_recordings_of_such_words_are_not_played(self):
        key = lambda t: mithi_service._pronunciation_version(t, "hi")  # noqa: SLF001,E731
        self.assertNotEqual(key("Tōru आया"), key("Toru आया"))


class LoanwordR(unittest.TestCase):
    def test_rule_on_phonemes(self):
        # Since 25 Dec the r is part of one accent step (mithi_tts/english.py).
        words = {"Dancer": "əɾ", "officer": "əɾ", "superior": "əɾ", "car": "aːɾ", "world": "əɾlɖ", "Root": "ɾˈuːʈ", "Crow": "kɾˈoː"}
        fe.configure(str(MODEL)) if (MODEL / "config.json").is_file() else self.skipTest("Mithi model not installed")
        for word, part in words.items():
            with self.subTest(word=word):
                said = fe.phonemes(f"वह {word} है", "hi")[1].split(" ")[1]
                self.assertIn(part, said)
                self.assertNotRegex(said, "[ɚɝɹ]")

    @unittest.skipUnless((MODEL / "config.json").is_file(), "Mithi model not installed")
    def test_engine_phonemes_for_dancer(self):
        fe.configure(str(MODEL))
        hi = fe.phonemes("Dancer गुस्से में कहता है।", "hi")[1]
        self.assertTrue(hi.startswith("ɖˈaːnsəɾ "), hi)
        # The Devanagari spelling a reader might add gives the same ending r.
        deva = unicodedata.normalize("NFC", fe.phonemes("डांसर ने कहा", "hi")[1])
        self.assertTrue(deva.startswith(unicodedata.normalize("NFC", "ɖˈãsəɾ")), deva)
        # English narration keeps the American r of its dictionary.
        en = fe.phonemes("Dancer shouts.", "en")[1]
        self.assertTrue(en.startswith("dˈænsəɹ"), en)
        # Hindi words (with their own र) are untouched: they never reach the English rules.
        self.assertEqual(fe.phonemes("सर पर गुस्सा और डर", "hi")[1], fe._espeak_hi("सर पर गुस्सा और डर"))

    def test_only_affected_clips_get_a_new_audio_key(self):
        ver = mithi_service._pronunciation_version  # noqa: SLF001
        new = (mithi_service._english_rules().VERSION,)  # noqa: SLF001
        self.assertEqual(ver("Dancer गुस्से में है", "hi"), new)
        self.assertEqual(ver("प्रोटैगनिस्ट मुस्कुराता है", "hi"), new)   # an English word in Devanagari
        self.assertEqual(ver("पूरी तरह हिंदी", "hi"), ())                # Hindi clips keep their keys
        self.assertEqual(ver("Dancer shouts", "en"), new)
        self.assertEqual(ver("123 ...", "en"), ())
        k = mithi_service.cache_key
        self.assertEqual(k("Shiro मुस्कुराता है", "hi", "satvik", "m", 1),
                         k("Shiro मुस्कुराता है", "hi", "satvik", "m", 1))
        self.assertNotEqual(k("Dancer है", "hi", "satvik", "m", 1), k("Dancer है", "en", "satvik", "m", 1))
