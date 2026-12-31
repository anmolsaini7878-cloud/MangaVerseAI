"""31 Dec 2026, real answer: a Hindi recap in English letters ("Takeshi kite ke
peeche bhaag raha tha"). Recaps and summaries are checked like narration."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import asyncio
import json
import unittest
from unittest import mock

from backend import story_intel as si

ROMAN = ("Takeshi kite ke peeche bhaag raha tha aur tabhi woh gir gaya. Shukar hai ki woh hay ke dher mein gira, toh use chot nahi aayi. "
         "Phir unhone kite ko dhoondh liya.")
HINDI = "Takeshi पतंग के पीछे भाग रहा था और तभी वह गिर गया। शुक्र है कि वह घास के ढेर में गिरा, इसलिए उसे चोट नहीं आई। फिर उन्होंने पतंग ढूँढ ली।"


class RecapLanguage(unittest.TestCase):
    def ask(self, texts, reply, lang="hi"):
        sent = []

        def gen(prompt, temperature=0.2):
            sent.append(prompt)
            rows = [json.loads(x) for x in prompt.split("\n") if x.startswith('{"n"')]
            return {"lines": [{"n": r["n"], "text": reply} for r in rows if r["do"] == "translate"]}
        with mock.patch.object(si, "_gen_json", gen):
            return asyncio.run(si._in_language(texts, lang, ["Takeshi"])), sent

    def test_hindi_in_english_letters_is_put_right_in_one_request(self):
        out, sent = self.ask([ROMAN], HINDI)
        self.assertEqual((out, len(sent)), ([HINDI], 1))

    def test_a_good_answer_costs_nothing_more(self):
        out, sent = self.ask([HINDI, "पतंग", ""], "x")
        self.assertEqual((out, sent), ([HINDI, "पतंग", ""], []))
        out, sent = self.ask(["Takeshi fell into the hay."], "x", lang="en")
        self.assertEqual((out, sent), (["Takeshi fell into the hay."], []))

    def test_only_the_wrong_part_changes(self):
        out, sent = self.ask(["पतंग की कहानी", ROMAN], HINDI)
        self.assertEqual((out, len(sent)), (["पतंग की कहानी", HINDI], 1))

    def test_a_failed_repair_keeps_the_answer(self):
        with mock.patch.object(si, "_gen_json", lambda *a, **k: {"error": "service_unavailable"}):
            self.assertEqual(asyncio.run(si._in_language([ROMAN], "hi")), [ROMAN])


class RecapPrompt(unittest.TestCase):
    def test_feelings_and_importance_are_not_added(self):
        """31 Dec, real answer: "a desperate plea ... a strange discovery that changes everything"; the page only had a message."""
        self.assertIn("unless the text says so", si._RECAP_PROMPT)


if __name__ == "__main__":
    unittest.main()
