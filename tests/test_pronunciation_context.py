"""Universal pronunciation dictionary: context- and voice-specific entries
(14 Dec 2026). A sentence-specific entry lives beside the general one for the
same word; nothing existing is replaced or lost."""

from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest

from backend import user_data
from backend.config import DATA_DIR

assert "temp" in str(DATA_DIR).lower() or "tmp" in str(DATA_DIR).lower(), DATA_DIR  # never real data


class ContextEntries(unittest.TestCase):
    def setUp(self):
        for p in user_data.pronunciations_for(None):
            user_data.delete_global_pronunciation(p["id"])

    def test_plain_and_context_entries_coexist(self):
        user_data.add_pronunciation(None, "Lead", "leed")
        user_data.add_pronunciation(None, "Lead", "led", context="metal")
        got = {(p["term"], p.get("context", "")): p["say_as"] for p in user_data.pronunciations_for(None)}
        self.assertEqual(got, {("Lead", ""): "leed", ("Lead", "metal"): "led"})

    def test_same_word_context_and_voice_replaces_only_that_entry(self):
        user_data.add_pronunciation(None, "Kwon", "क्वोन", voice="hi")
        user_data.add_pronunciation(None, "Kwon", "Gwon", voice="en")
        user_data.add_pronunciation(None, "Kwon", "ग्वॉन", voice="hi")  # the owner corrects the Hindi one
        got = {p.get("voice"): p["say_as"] for p in user_data.pronunciations_for(None)}
        self.assertEqual(got, {"hi": "ग्वॉन", "en": "Gwon"})

    def test_book_entry_beats_global_even_with_different_voice(self):
        # Review finding (audit 2026-12-14): global "Kael" for the Hindi voice
        # only came AFTER this book's "Kael" (both voices) and won in the reader.
        mid = "0123456789abcdef0123456789abcdef"
        user_data.add_pronunciation(None, "Kael", "कैल", voice="hi")
        user_data.add_pronunciation(mid, "Kael", "Kay-ell")
        hindi = [p for p in user_data.pronunciations_for(mid) if p.get("voice") in (None, "hi")]
        self.assertEqual([p["scope"] for p in hindi], ["global", "book"], "the reader keeps the LAST entry")
        self.assertEqual(hindi[-1]["say_as"], "Kay-ell")

    def test_old_entries_without_context_or_voice_still_load(self):
        user_data.add_pronunciation(None, "Kael", "Kayl")
        [p] = user_data.pronunciations_for(None)
        self.assertNotIn("context", p)
        self.assertNotIn("voice", p)

    def test_bad_voice_is_refused(self):
        with self.assertRaises(user_data.UserDataError):
            user_data.add_pronunciation(None, "Kwon", "x", voice="fr")


if __name__ == "__main__":
    unittest.main()
