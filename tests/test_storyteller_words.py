"""People are called the way a storyteller calls them, not by the notes' labels (25 Dec 2026)."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest

from backend import narration_checks as nc, story_service as ss
from backend.character_memory import usable_name


def reply(text, narration=None):
    q = '"मैं यह कर सकता हूँ।"'
    return {"narration": narration or f"{text}{q}", "script": [{"speaker": None, "text": text, "kind": "narration"},
                                                             {"speaker": "protagonist", "text": q, "kind": "thought"}]}


class Words(unittest.TestCase):
    def test_the_prompt_does_not_teach_the_label(self):
        p = ss._NARRATION_PROMPT  # noqa: SLF001
        self.assertNotIn("Protagonist के", p)
        self.assertIn('never the word "protagonist"', p)
        self.assertIn("मुख्य किरदार", p)
        self.assertIn("never leave the listener\n  unsure who speaks".casefold(), p.casefold())
        self.assertIn("never spelled in Devanagari", ss.HINGLISH_INSTRUCTION)

    def test_the_lead_is_named_in_the_narration_language(self):
        d = reply("मन में खयाल आता है, ")
        nc.name_the_thinker(d, "hi")
        self.assertTrue(d["narration"].startswith("मुख्य किरदार के मन में खयाल आता है"), d["narration"])
        d = {"narration": 'A thought comes to mind: "Why?"', "script": [{"speaker": None, "text": "A thought comes to mind:"},
                                                                       {"speaker": "protagonist", "text": '"Why?"', "kind": "thought"}]}
        nc.name_the_thinker(d, "en")
        self.assertIn("crosses the main character's mind", d["narration"])

    def test_the_word_the_page_already_uses_is_kept(self):
        d = reply("मन में खयाल आता है, ", 'मुख्य पात्र रुकता है। मन में खयाल आता है, "मैं यह कर सकता हूँ।"')
        nc.name_the_thinker(d, "hi")
        self.assertIn("मुख्य पात्र के मन में", d["narration"])
        d = reply("मुख्य किरदार रुकता है और मन में खयाल आता है, ")
        self.assertEqual(nc.name_the_thinker(d, "hi"), [])

    def test_a_label_is_never_a_character_name(self):
        for w in ("Protagonist", "मुख्य किरदार", "मुख्य पात्र", "प्रोटैगनिस्ट", "प्रोटैगोनिस्ट"):
            self.assertIsNone(usable_name(w), w)
        self.assertEqual(usable_name("Taejin"), "Taejin")


class ListsOnAScreen(unittest.TestCase):
    """The real answer of 25 Dec (Korean chapter, pictures 3 and 4)."""

    ROWS = "\n".join(f"Chapter {n} comments: 1 views: 1" for n in (1389, 1388, 1387, 1386))

    def page(self, told, rows, kind="narration", speaker=None):
        title = "ऐसा एक novel था।"
        return {"narration": f"{title} {told}", "script": [], "dialogue": [
            {"speaker": None, "text": "소설이 있었다.", "translation": title, "type": "narration"},
            {"speaker": speaker, "text": "열람", "translation": rows, "type": kind}]}

    def test_a_list_told_in_own_words_is_not_read_again(self):
        from backend import spoken_text as sp

        for told, rows in (("Chapter 1389, 1388, 1387, 1386... हर एक chapter पर सिर्फ एक view है।", self.ROWS),
                           ("कुल 3,149 chapters हैं, average views 1.9 और comments महज़ 1.08।", "Total episodes: 3149\nAverage views: 1.9\nAverage comments: 1.08")):
            d = self.page(told, rows)
            before = d["narration"]
            self.assertEqual(sp.voice_left_out(d), [])
            self.assertEqual(d["narration"], before)
            self.assertEqual(ss.unvoiced_lines(d), [])

    def test_a_number_that_was_not_told_brings_the_line_back(self):
        from backend import spoken_text as sp

        d = self.page("Chapter 1389 और 1388 पर एक view है।", self.ROWS)
        self.assertEqual(sp.voice_left_out(d), [self.ROWS])
        self.assertIn('"Chapter 1389, 1388, 1387, 1386: comments: 1, views: 1"', d["narration"])  # said once, every number kept
        self.assertEqual(ss.unvoiced_lines(d), [])
        before = d["narration"]
        self.assertEqual((sp.voice_left_out(d), d["narration"]), ([], before))  # not put in a second time

    def test_rows_that_are_not_alike_keep_all_their_words(self):
        from backend import spoken_text as sp

        for rows, said in (("Latest | From Ep 1\nUnread Ep 3149\nRead Ep 3148\nRead Ep 3147", "Latest, From Ep 1, Unread Ep 3149, Read Ep 3148, 3147"),
                           ("HP 1200\nMP 300\nLevel: 45", "HP 1200, MP 300, Level: 45"),
                           ("Kim 12 wins\nLee 12 wins\nKim 13 wins", "Kim 12 wins, Lee 12 wins, Kim 13 wins")):
            self.assertEqual(sp._rows(rows), said)  # noqa: SLF001
            d = self.page("phone की screen दिखती है।", rows)
            sp.voice_left_out(d)
            self.assertIn(f'"{said}"', d["narration"])

    def test_speech_with_numbers_is_always_said(self):
        from backend import spoken_text as sp

        d = self.page("1389 और 1388 दिखते हैं।", "मुझे 1389 दो, 1388 नहीं!", "spoken", "Taejin")
        self.assertEqual(len(sp.voice_left_out(d)), 1)


if __name__ == "__main__":
    unittest.main()
