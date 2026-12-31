"""Spoken form of OCR'd English comic lettering (audit 2026-12-14, O1/O2).

Measured misreads from 49 real webtoon readings: "?!" read as "P/", a final
"!" read as "/", and art-noise lines. The saved OCR is never changed; only
what Magic's local (non-AI) narration speaks.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from unittest import mock

from backend import magic_paste as mp
from backend.lettering import clean_for_speech


class Clean(unittest.TestCase):
    def test_measured_misreads(self):
        self.assertEqual(clean_for_speech("ARE YOU LISTENING TO ME?P/"), "ARE YOU LISTENING TO ME?!")
        self.assertEqual(clean_for_speech("youP/"), "you?!")
        self.assertEqual(clean_for_speech("BASTARD/"), "BASTARD!")
        self.assertEqual(clean_for_speech('"HURTS/"'), '"HURTS!"')

    def test_noise_lines_dropped_real_lines_kept(self):
        self.assertEqual(clean_for_speech("|\nWAIT.\n~\\ =\n4, .\nI...\nOK"), "WAIT.\nI...\nOK")

    def test_text_that_is_not_a_misread_is_untouched(self):
        for t in ("and/or", "24/7 SHOP", "http://a.b/c", "STOP", "Is it P?", "UP/DOWN", "Ah... I see."):
            self.assertEqual(clean_for_speech(t), t, t)

    def test_letter_swaps_are_not_guessed(self):
        self.assertEqual(clean_for_speech("OON'T GO"), "OON'T GO")


class MagicLocalNarration(unittest.TestCase):
    """_narrate_image without AI speaks the cleaned text, for English only;
    the OCR reading itself is not changed."""

    def run_it(self, text, lang):
        s = {"blocks": [{"id": "b1", "kind": "image"}], "reconstruction": {}}
        ocr = {"ok": True, "text": text}
        with mock.patch.object(mp, "load", return_value=s), \
             mock.patch.object(mp, "_block", return_value=s["blocks"][0]), \
             mock.patch.object(mp, "image_ocr", return_value=ocr):
            r = mp._narrate_image("sid", "b1", lang, ai=False)  # noqa: SLF001
        self.assertEqual(ocr["text"], text, "the reading is not altered")
        return r

    def test_english_spoken_text_is_cleaned(self):
        r = self.run_it("TO ME?P/\n|\nBASTARD/", "en")
        self.assertTrue(r["ok"])
        self.assertEqual(r["spoken"], "TO ME?!\nBASTARD!")

    def test_only_noise_is_spoken_as_read_not_as_nothing(self):
        # Nothing would remain: the old behaviour (speak what was read) stays.
        self.assertEqual(self.run_it("|", "en").get("spoken", "|"), "|")


if __name__ == "__main__":
    unittest.main()
