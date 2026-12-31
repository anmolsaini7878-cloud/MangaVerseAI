"""English words are pronounced from the dictionary, in both scripts (25 Dec 2026).

"Protagonist" was said "pro-ra-ganist": spaCy is blocked on the owner's PC, so every
English word silently went through bare espeak-ng, whose American flap the Hindi voice
says as र. These tests check TEXT -> PHONEMES of the real front end only; how a clip
sounds needs a listener.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "vendor_mithi"))

from mithi_tts import english, frontend as fe  # noqa: E402

MODEL = ROOT / "models" / "mithi-v2-flash"


@unittest.skipUnless((MODEL / "config.json").is_file() and english.available(), "Mithi model or dictionary not installed")
class EnglishWords(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fe.configure(str(MODEL))

    def hi(self, word):
        return fe.phonemes(f"वह {word} है", "hi")[1].split(" ")[1]

    def test_protagonist_in_every_spelling(self):
        want = "pɾoːʈˈɛːɡənɪsʈ"
        for w in ("Protagonist", "protagonist", "PROTAGONIST", "प्रोटैगनिस्ट", "प्रोटैगोनिस्ट", "प्रोटागोनिस्ट"):
            self.assertEqual(self.hi(w), want, w)
        self.assertEqual(fe.phonemes("The protagonist runs.", "en")[1], "ðə pɹˌOtˈæɡənɪst ɹˈʌnz.")

    def test_romanised_names_have_their_own_vowels(self):
        # "Makoto" was "mack-OH-ro", "Takeshi" "TAKE-shee", "Minami" "min-AM-ee" in English
        # narration: espeak read them by English spelling (30 Dec).
        en = {"Makoto": "mɑkˈOtO", "MAKOTO": "mɑkˈOtO", "Makoto's": "mɑkˈOtOz", "Takeshi": "tɑkˈɛʃi", "Minami": "minˈɑmi",
              "Kaede": "kɑˈɛdA", "Ichika": "iʧˈikɑ", "Megumi": "mɛɡˈumi", "Kenji": "kˈɛnʤi", "Shun'ichi": "ʃunˈiʧi",
              "Mitsunori": "mˌitsunˈOɹi", "Ippo": "ˈipO"}
        for w, want in en.items():
            self.assertEqual(fe.phonemes(w, "en")[1], want, w)
        # The respellings of backend/translit.py are heard as the names they stand for.
        for a, b in (("Sasukeh", "Sasuke"), ("Ryooji", "Ryuuji"), ("Kyohko", "Kyouko"), ("Junpay", "Junpei"), ("Kaidoh", "Kaidou")):
            self.assertEqual(fe.phonemes(a, "en")[1], fe.phonemes(b, "en")[1], a)
        # Inside Hindi, in Latin letters: the same sounds as मा-को-तो, with the soft त.
        self.assertEqual(self.hi("MAKOTO"), self.hi("माकोतो"))

    def test_other_words_are_not_taken_for_names(self):
        for w in ("API", "UI", "goPage", "denoise", "Kane", "Rune", "Blake", "Harry", "Spring", "Strength", "kun", "Kwon"):
            self.assertIsNone(english.romaji_word(w), w)
        # A word the dictionary has keeps its English reading.
        for w in ("Banana", "Tomato", "Potato", "Camera", "Maria", "Piano", "Karate"):
            self.assertFalse(english.has_romaji(w), w)
        self.assertTrue(english.has_romaji("Then Makoto left."))

    def test_the_rule_is_part_of_the_saved_clip_s_name(self):
        # Otherwise the old "mack-OH-ro" clip would be played for ever.
        from backend import mithi_service as ms
        self.assertIn(english.ROMAJI_VERSION, ms._pronunciation_version("Then Makoto left.", "en"))  # noqa: SLF001
        self.assertNotIn(english.ROMAJI_VERSION, ms._pronunciation_version("Then he left.", "en"))  # noqa: SLF001

    def test_no_flap_and_right_stress(self):
        for w, want in {"status": "sʈˈeːʈəs", "city": "sˈɪʈiː", "better": "bˈɛʈəɾ", "water": "ʋˈɔʈəɾ", "university": "jˌuːnɪʋˈəɾsɪʈiː",
                        "system": "sˈɪsʈəm", "doctor": "ɖˈɔkʈəɾ", "ready": "ɾˈɛɖiː", "photo": "fˈoːʈoː", "judge": "ɟˈʌɟ",
                        "strategy": "sʈɾˈɛːʈəɟiː"}.items():
            self.assertEqual(self.hi(w), want, w)

    def test_words_the_dictionary_has_only_in_another_form(self):
        for w, end in {"relics": "s", "levelled": "lɖ", "teleported": "ʈɪɖ", "shadowblade": "eːɖ", "protagonists": "sʈs"}.items():
            self.assertTrue(self.hi(w).endswith(end), (w, self.hi(w)))

    def test_every_flap_is_gone_from_the_whole_dictionary(self):
        espeak = lambda w: self.fail(f"{w} is in the dictionary")  # noqa: E731
        bad, n = [], 0
        for k, w in enumerate(english._data()["us_gold"]):  # noqa: SLF001
            if k % 9 or not (w.isascii() and w.isalpha() and w.islower() and len(w) > 2):
                continue
            n += 1
            ps = english.say_word(w, espeak, True)
            if re.search("[ɹTʔᵊᵻ]", ps) or any(c not in fe.VOCAB for c in ps) or " " in ps or ("r" not in w and "ɾ" in ps and "olonel" not in w):
                bad.append((w, ps))
        self.assertGreater(n, 5000)
        self.assertLess(len(bad), 10, bad[:20])

    def test_unknown_names_still_speak(self):
        for w in ("Kaelthorn", "Xyrquat", "HP", "NPC"):
            self.assertTrue(self.hi(w))
            self.assertNotIn("ɹ", self.hi(w))

    def test_one_sound_group_for_every_written_word(self):
        for t, lang in (("प्रोटैगनिस्ट ने confident होकर system window देखी।", "hi"), ("I read the old record to a friend.", "en"),
                        ("\"Lantern Keeper Basic Skills\" लिखा है।", "hi")):
            norm, ps = fe.phonemes(t, lang)
            self.assertEqual(len(ps.split(" ")), len(fe.words_of(t, norm)), (t, ps))

    def test_hindi_words_are_never_taken_for_english(self):
        for w in ("मुस्कुराता", "संस्थान", "प्रतिशत", "प्रकाशन", "प्रदूषण", "सुरेंद्र", "सिकंदर", "परस्पर", "प्रशासन", "हंसकर", "फुसफुसाते", "झटकते",
                  "लड़खड़ाते", "प्राचीन", "सर्वश्रेष्ठ", "अंतरराष्ट्रीय", "कार्यक्रम", "विद्यार्थी", "स्वतंत्रता", "किंकर्तव्यविमूढ़"):
            self.assertIsNone(english.devanagari_word(w), w)
        for w, en in {"डिटेक्टिव": "detective", "कमांडर": "commander", "रजिस्टर": "register", "ट्रीटमेंट": "treatment", "प्रोफ़ेसर": "professor"}.items():
            self.assertEqual(english.devanagari_word(w), en)

    def test_heteronyms_by_the_word_before(self):
        self.assertIn("ɹəkˈɔɹd", fe.phonemes("I will record it.", "en")[1])
        self.assertIn("ɹˈɛkəɹd", fe.phonemes("This is the record.", "en")[1])

    def test_visible_text_is_not_changed(self):
        t = "Protagonist ने status देखा।"
        self.assertIn("Protagonist", fe.phonemes(t, "hi")[0])


@unittest.skipUnless((MODEL / "config.json").is_file() and english.available(), "Mithi model or dictionary not installed")
class VowelsAsWritten(unittest.TestCase):
    """26 Dec: confident / professor / difficult were the words a local recogniser missed most."""

    @classmethod
    def setUpClass(cls):
        fe.configure(str(MODEL))

    def test_weak_vowels_are_said_as_hindi_speakers_write_them(self):
        want = {"confident": "kˈɔnfɪɖɛnʈ", "department": "ɖɪpˈaːɾʈmɛnʈ", "professor": "pɾoːfˈɛsəɾ", "difficult": "ɖˈɪfɪkəlʈ",
                "possible": "pˈɔsɪbəl", "event": "ɪʋˈɛnʈ", "process": "pɾˈɔsˌɛs", "protagonist": "pɾoːʈˈɛːɡənɪsʈ",
                # not touched: a vowel before it (साइंस, क्लाइंट), no such ending
                "science": "sˈIəns", "client": "klˈIənʈ", "system": "sˈɪsʈəm", "problem": "pɾˈɔbləm", "police": "pəlˈiːs"}
        got = {w: fe.phonemes(f"यह {w} है", "hi")[1].split(" ")[1] for w in want}
        self.assertEqual(got, want)


class NumbersInAStory(unittest.TestCase):
    """26 Dec: every number near "phone", "number" or "code" was read digit by digit."""

    def say(self, text):
        from mithi_tts.text_norm import normalize_text

        return normalize_text(text, "hi")

    def test_a_number_in_a_scene_is_a_number(self):
        for text in ("phone में 3149 chapters हैं", "3148, 3147 नीचे phone दिखता है", "फोन पर 3149 लिखा है", "number 1 वाले hero के 1385 fans हैं",
                     "3149 chapters खत्म हुए", "उसके phone पर chapter 3149 खुला है", "1385 लोगों ने कॉल किया", "phone में 10-20 messages हैं"):
            self.assertNotRegex(self.say(text), r"(एक|दो|तीन|शून्य), (एक|दो|तीन|चार|शून्य), ", text)

    def test_a_real_identifier_is_still_spelled(self):
        for text in ("OTP 4471 है", "phone number 9876543210", "code: 1385", "नंबर 3149 डायल करो", "PIN 4471", "1385 डायल करो", "phone नंबर है 4471"):
            self.assertRegex(self.say(text), r"(एक|चार|नौ|तीन), (एक|चार|आठ|तीन), ", text)


if __name__ == "__main__":
    unittest.main()
