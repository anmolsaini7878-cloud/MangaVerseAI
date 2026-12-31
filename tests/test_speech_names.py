"""Universal pronunciation: automatic names for Magic Copy-Paste (14 Dec 2026).

Names reach the voice from Gemini's narration in Latin letters inside Hindi
("Taejin Kwon"), and the Mithi engine says every Latin word with ENGLISH
rules. These tests pin the narrow detection: real names only, never English
words, consistent within a chapter, read-only, no AI request.
"""

from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import os
import time
import unittest
from unittest import mock

from fastapi import HTTPException

from backend import magic_paste as mp
from backend import safe_io
from backend import speech_names as sn
from backend.config import DATA_DIR

assert "temp" in str(DATA_DIR).lower() or "tmp" in str(DATA_DIR).lower(), DATA_DIR  # never real data

HAS_LEXICON = bool(sn.english_words())


def said(entries):
    return {e["term"]: e["say_as"] for e in entries}


@unittest.skipUnless(HAS_LEXICON, "misaki English dictionary not installed (Mithi not set up)")
class Detection(unittest.TestCase):
    def test_korean_names_from_real_style_hinglish(self):
        # the shape of the owner's own Magic narration (source tagged "en" by the website)
        t = ["और दूसरा, वो mission असल में उस jerk, Taejin Kwon का बिछाया हुआ एक deathtrap था।"]
        self.assertEqual(said(sn.auto_entries(t, "en", "hi")), {"Taejin": "तेजिन", "Kwon": "क्वोन"})

    def test_english_words_are_never_touched(self):
        t = ["Deep Relics की Glowing light में Man और Sun दिखे। Its असर था।"]
        self.assertEqual(sn.auto_entries(t, "ko", "hi"), [])
        self.assertEqual(sn.auto_entries(t, None, "hi"), [])

    def test_known_source_language_decides(self):
        self.assertEqual(said(sn.auto_entries(["Xiao Yan ने Mei से कहा।"], "zh", "hi")), {"Xiao": "श्याओ", "Yan": "यान", "Mei": "मेई"})
        self.assertEqual(said(sn.auto_entries(["Makoto-kun और Tanaka आए।"], "ja", "hi")), {"Makoto": "माकोतो", "Tanaka": "तानाका"})

    def test_unknown_language_chapter_is_consistent(self):
        # Clear Japanese names decide the chapter; "Yuki" (also valid pinyin) follows them.
        got = said(sn.auto_entries(["Makoto-kun और Tanaka ने कहा।", "Yuki भी आई।"], None, "hi"))
        self.assertEqual(got, {"Makoto": "माकोतो", "Tanaka": "तानाका", "Yuki": "युकी"})

    def test_hindi_voice_ignores_english_sentences(self):
        self.assertEqual(sn.auto_entries(["Taejin Kwon walked in."], "ko", "hi"), [])

    def test_english_voice_gets_english_respellings(self):
        got = said(sn.auto_entries(["Xiao Yan smiled at Mei."], "zh", "en"))
        self.assertEqual(got, {"Xiao": "Shyow", "Yan": "Yen", "Mei": "May"})


class NoLexicon(unittest.TestCase):
    def test_without_the_dictionary_nothing_is_converted(self):
        with mock.patch.object(sn, "english_words", return_value=frozenset()):
            self.assertEqual(sn.auto_entries(["Taejin Kwon आया।"], "ko", "hi"), [])


@unittest.skipUnless(HAS_LEXICON, "misaki English dictionary not installed")
class MagicChapterNames(unittest.TestCase):
    def _chapter(self, language):
        s = mp.new_session("names")
        s["language"] = language
        mp.save(s)
        d = mp._dir(s["id"])  # noqa: SLF001
        safe_io.write_json(d / "cache" / "narr-a.json", {"narration": "Taejin Kwon ने दरवाज़ा खोला।", "script": []})
        safe_io.write_json(d / "translations" / "hi.json", {"batches": {"k": ["Deep अंधेरा था, Kwon रुका।"]}, "totals": {}})
        return s["id"], d

    def test_names_from_saved_narration_and_translations_read_only(self):
        sid, d = self._chapter("en")
        before = {p: p.stat().st_mtime_ns for p in d.rglob("*") if p.is_file()}
        with mock.patch.object(mp, "_gemini_narrate_page", side_effect=AssertionError("no AI"), create=True):
            r = mp.auto_names(sid, "hi")
        self.assertEqual(said(r["entries"]), {"Taejin": "तेजिन", "Kwon": "क्वोन"})
        after = {p: p.stat().st_mtime_ns for p in d.rglob("*") if p.is_file()}
        self.assertEqual(before, after, "reading names must not write anything")

    def test_new_narration_updates_the_names(self):
        sid, d = self._chapter("ko")
        self.assertEqual(len(mp.auto_names(sid, "hi")["entries"]), 2)
        time.sleep(0.02)
        safe_io.write_json(d / "cache" / "narr-b.json", {"narration": "फिर Jinwoo आया।"})
        self.assertIn("Jinwoo", said(mp.auto_names(sid, "hi")["entries"]))

    def test_bad_input(self):
        sid, _ = self._chapter("ko")
        with self.assertRaises(HTTPException):
            mp.auto_names(sid, "fr")
        with self.assertRaises(HTTPException):
            mp.auto_names("../etc", "hi")



class NamesTheEnglishDictionaryHasToo(unittest.TestCase):
    def test_nagano_is_said_the_japanese_way_in_a_japanese_chapter(self):
        from backend import speech_names as sn

        t = ["Kurosawa ने देखा, Kate और China और Mike भी थे। Tanaka आया।"]
        for lang in ("ja", None):   # unknown language: "Tanaka" decides, "Kurosawa" follows
            said = {e["term"]: e["say_as"] for e in sn.auto_entries(t, lang)}
            self.assertEqual(said, {"Kurosawa": "कुरोसावा", "Tanaka": "तानाका"}, lang)
        self.assertEqual(sn.auto_entries(["Kurosawa ने देखा।"], None), [])     # nothing says it is Japanese
        self.assertEqual(sn.auto_entries(["Kurosawa saw it."], "ja", "en"), [])  # the English voice knows it

    def test_a_japanese_name_in_a_korean_chapter(self):
        from backend import speech_names as sn

        said = {e["term"]: e["say_as"] for e in sn.auto_entries(["Tanaka और Taejin और Seoa मिले।"], "ko")}
        self.assertEqual(said["Tanaka"], "तानाका")          # not तानआकआ
        self.assertTrue(said["Taejin"].startswith("ते"), said)
        self.assertIn("Seoa", said)                          # a Korean name keeps its Korean reading


if __name__ == "__main__":
    unittest.main()
