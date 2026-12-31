"""31 Dec 2026: "Hindi" that is English spelled in Devanagari letters. The lines are
real answers of gemini-3.1-flash-lite for pictures made for this test."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import copy
import json
import unittest
from unittest import mock

from backend import spelled_english as se, spoken_language as sl, story_service as ss

MAP = {"narration": 'द पर्सन इन द रेड हुड कहती है, "द मैप इस वेट।" द पर्सन इन द ब्लू हैट जवाब देती है, "आई केप्ट द अदर हाफ ड्राई।"',
       "script": [{"speaker": None, "text": "द पर्सन इन द रेड हुड कहती है,", "kind": "narration"},
                  {"speaker": "the person in the red hood", "text": "द मैप इस वेट।", "kind": "dialogue"},
                  {"speaker": None, "text": "द पर्सन इन द ब्लू हैट जवाब देती है,", "kind": "narration"},
                  {"speaker": "the person in the blue hat", "text": "आई केप्ट द अदर हाफ ड्राई।", "kind": "dialogue"}],
       "dialogue": [{"speaker": "the person in the red hood", "text": "The map is wet.", "translation": "द मैप इस वेट।", "type": "spoken"},
                    {"speaker": "the person in the blue hat", "text": "I kept the other half dry.", "translation": "आई केप्ट द अदर हाफ ड्राई।", "type": "spoken"}],
       "summary": "द मैप इस वेट।"}
GOOD = {"द पर्सन इन द रेड हुड कहती है": "लाल टोपी वाली कहती है", "द मैप इस वेट": "नक्शा गीला है", "द पर्सन इन द ब्लू हैट जवाब देती है": "नीली टोपी वाला जवाब देता है",
        "आई केप्ट द अदर हाफ ड्राई": "मैंने दूसरा आधा सूखा रखा"}


def answer(prompt, table):
    out = []
    for row in prompt.split("\n"):
        if row.startswith('{"n"'):
            r = json.loads(row)
            if r["do"] == "translate":
                key = r["text"].strip(" ,।.")
                out.append({"n": r["n"], "text": r["text"].replace(key, table.get(key, key))})
    return {"lines": out}


class Found(unittest.TestCase):
    def test_real_answers(self):
        self.assertTrue(se.lines_of(MAP))
        for t in ('द पर्सन इन द रेड हुड और द पर्सन इन द ब्लू हैट एक साथ खड़े हैं।',
                  'द पर्सन इन द ग्रे कॉलर कहती है, "देन ड्रिंक टी फर्स्ट।" द पर्सन इन द ब्लू हैट पूछती है, "इज़ द ड्रम योर्स?"'):
            self.assertTrue(se.lines_of({"narration": t}), t)

    def test_hindi_as_it_is_spoken_is_left_alone(self):
        for n, d in (('उसने कहा, "सॉरी, मैं फ़ोन करना भूल गया।" फिर वह बस स्टॉप की ओर भागा।', []),
                     ('वह हँसी, "थैंक यू सो मच!" और चली गई।', []), ('"आई लव यू," उसने धीरे से कहा।', []),
                     ('उसने "द लॉर्ड ऑफ द रिंग्स" खोली और पढ़ने लगी।', []),
                     ('इन दोनों ने इस किले को देखा। आई हुई भीड़ ने ही उसे दे दिया।', []),
                     ('सामने गॉड रीयल्म समिति और द इविल बटलर खड़े हैं।', [{"text": "The Evil Butler", "translation": "द इविल बटलर"}]),
                     ('"प्लान कैंसल!" टॉम बोला।', [{"text": "The plan is cancelled!", "translation": "प्लान कैंसल!"}]),
                     ('हारुका कहती है, "नक्शा गीला है।"', [{"text": "The map is wet.", "translation": "नक्शा गीला है।"}])):
            self.assertEqual(se.lines_of({"narration": n, "dialogue": d}), [], n)

    def test_a_person_called_by_an_english_description(self):
        """31 Dec, real answers while the speakers were repaired: one such phrase in an otherwise Hindi sentence."""
        from backend import spelled_english as se
        for t in ('द पर्सन विद ए हैट चिल्लाते हुए कहता है, "ज्वार आ रहा है!"', "द कैरेक्टर विद द फ्लैट कैप चिल्लाकर कहते हैं।", 'द पर्सन इन ब्लू कहता है, "रुको।"'):
            self.assertTrue(se.lines_of({"narration": t}), t); self.assertTrue(se.wrong_line(t), t)
        for t in ("टोपी वाला व्यक्ति कहता है।", "वह इन लोगों से कहता है।", "द लॉर्ड ऑफ द रिंग्स बहुत अच्छी है।", "द एविल बटलर शुरू होता है।"):
            self.assertEqual(se.lines_of({"narration": t}), [], t)

    def test_books_and_the_studio_use_the_same_check(self):
        from backend import line_check
        self.assertEqual(line_check.problem("You are too small for the ladder.", "यू आर टू स्मॉल फॉर द लैडर।", "hi", source="en"), "language")
        self.assertIsNone(line_check.problem("You are too small for the ladder.", "तुम सीढ़ी के लिए बहुत छोटे हो।", "hi", source="en"))
        self.assertIsNone(line_check.problem("Somebody oiled the hinges.", "किसी ने कब्ज़ों पर oil लगाया है।", "hi", source="en"))

    def test_other_languages_are_not_touched(self):
        self.assertFalse(ss._wrong_lines({"narration": "The map is wet.", "script": [], "dialogue": []}, "en"))


class Repaired(unittest.TestCase):
    def fix(self, table):
        data, sent = copy.deepcopy(MAP), []

        def send(prompt):
            sent.append(prompt)
            return answer(prompt, table)
        self.assertTrue(ss._wrong_lines(data, "hi"))
        sl.ask([sl.Repair(data, "hi", ss._names_in(data))], "hi", send=send, where="page 1")
        return data, sent

    def test_every_line_is_translated_in_one_request(self):
        data, sent = self.fix(GOOD)
        self.assertEqual(len(sent), 1)
        self.assertEqual(data["narration"], 'लाल टोपी वाली कहती है, "नक्शा गीला है।" नीली टोपी वाला जवाब देता है, "मैंने दूसरा आधा सूखा रखा।"')
        self.assertEqual([p["text"].strip("।, ") for p in data["script"]], list(GOOD.values()))
        self.assertEqual(data["dialogue"][0]["translation"].strip("।"), "नक्शा गीला है")
        self.assertFalse(ss._wrong_lines(data, "hi"), "nothing left to ask for")

    def test_the_same_spelling_again_is_no_translation_and_the_page_says_so(self):
        data, sent = self.fix({})
        self.assertEqual(len(sent), 1, "no endless asking")
        self.assertEqual(data["narration"], MAP["narration"])
        with mock.patch.object(ss, "_check_consent", return_value=True):
            res = ss._finish_page_reply(data, manga_id="e" * 32, page_number=1, lang="hi", raw_ocr_text="The map is wet.",
                                        ocr_text="The map is wet.", ocr_withheld=False)
        self.assertNotIn("error", res)
        self.assertTrue(any(str(u).startswith("Heard in English") for u in res["uncertain"]), res["uncertain"])


if __name__ == "__main__":
    unittest.main()
