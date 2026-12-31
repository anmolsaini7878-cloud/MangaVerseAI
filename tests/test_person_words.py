"""People by their own words, lines once, picture numbers (26 Dec).

The Hindi sentences are shortened from REAL saved answers of 26 Dec; the
replies themselves are given here (stand-ins): no request is sent.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import copy
import unittest
from types import SimpleNamespace
from unittest import mock

from backend import book_translation as bt
from backend import character_memory as cm
from backend import gemini_limits as gl
from backend import narration_checks as nc
from backend import person_words as pw
from backend import story_service as ss

BLOND, DARK = "सुनहरे बालों वाला व्यक्ति", "काले बालों वाला व्यक्ति"


def facts(*rows):
    return cm.gender_facts([(n, {"who": w, "gender": g, "evidence": e, "quote": q, "verified": True}) for n, w, g, e, q in rows])


KNOWN = facts((3, BLOND, "female", "text", "贵族少女"), (4, DARK, "male", "text", "男子"))


def told(text, dialogue=(), known=KNOWN, lang="hi", **more):
    d = {"narration": text, "dialogue": [dict(x) for x in dialogue], **more}
    pw.once(d, lang)
    pw.call_them(d, known, lang)
    return d["narration"]


class CalledWhatTheyAre(unittest.TestCase):
    def test_a_known_girl_is_not_a_person(self):
        self.assertEqual(told('सुनहरे बालों वाला व्यक्ति एक तरफ देखते हुए कहता है, "रुको।"'),
                         'सुनहरे बालों वाली लड़की एक तरफ देखते हुए कहती है, "रुको।"')

    def test_each_case_keeps_its_form(self):
        self.assertEqual(told("नीचे काले बालों वाले इंसान का सर दिखाई दे रहा है।"),
                         "नीचे काले बालों वाले आदमी का सर दिखाई दे रहा है।")
        self.assertEqual(told("सुनहरे बालों वाले व्यक्ति के मन में खयाल आता है।"),
                         "सुनहरे बालों वाली लड़की के मन में खयाल आता है।")

    def test_other_people_and_things_keep_their_verbs(self):
        self.assertEqual(told("सुनहरे बालों वाला व्यक्ति देखता है। काले बालों वाला व्यक्ति चुपचाप खड़ा रहता है।"),
                         "सुनहरे बालों वाली लड़की देखती है। काले बालों वाला आदमी चुपचाप खड़ा रहता है।")
        self.assertIn("उसका हाथ गले के पास रुका है", told("सुनहरे बालों वाला व्यक्ति रुकता है। उसका हाथ गले के पास रुका है।"))
        self.assertIn("मुख्य किरदार सोचता है", told("उसकी बात सुनकर सुनहरे बालों वाला व्यक्ति चुप है और मुख्य किरदार सोचता है।"))

    def test_two_people_together_and_named_people_keep_their_verbs(self):
        self.assertEqual(told("काले बालों वाला व्यक्ति और सुनहरे बालों वाला व्यक्ति देखते हैं।"),
                         "काले बालों वाला आदमी और सुनहरे बालों वाली लड़की देखते हैं।")
        named = facts((1, "Hikari", "female", "text", "she"), (1, "Shiro", "male", "text", "he"))
        for t in ("Shiro Hikari और बाकी लोगों की तरफ बढ़ता है।", "Brenna और Hikari प्रतिक्रिया देते हैं।",  # real, 26 Dec
                  "जो मंज़र Hikari और बाकी सब देख रहे हैं"):
            self.assertEqual(told(t, known=named), t)

    def test_unknown_or_disputed_stays_neutral(self):
        text = 'सुनहरे बालों वाला व्यक्ति कहता है, "रुको।"'
        self.assertEqual(told(text, known=facts((1, BLOND, "unknown", "none", ""))), text)
        self.assertEqual(told(text, known=facts((1, BLOND, "female", "text", "she"), (2, BLOND, "male", "text", "he"))), text)
        self.assertEqual(told("कोई व्यक्ति आता है।"), "कोई व्यक्ति आता है।")  # it can be anybody

    def test_own_words_agree_with_the_speaker(self):
        line = "मैं हमेशा से इंतज़ार कर रहा था, मैं अब जाऊँगा।"
        d = {"narration": f'सुनहरे बालों वाला व्यक्ति कहता है, "{line}"',
             "script": [{"speaker": None, "text": "सुनहरे बालों वाला व्यक्ति कहता है,"}, {"speaker": BLOND, "text": line}],
             "dialogue": [{"speaker": BLOND, "text": "x", "translation": line}]}
        pw.call_them(d, KNOWN, "hi")
        self.assertIn("मैं हमेशा से इंतज़ार कर रही थी, मैं अब जाऊँगी।", d["narration"])
        self.assertEqual((d["script"][1]["text"], d["script"][1]["speaker"]),
                         ("मैं हमेशा से इंतज़ार कर रही थी, मैं अब जाऊँगी।", "सुनहरे बालों वाली लड़की"))
        other = {"narration": 'वह कहता है, "मैं जाऊँगा।"', "dialogue": [{"speaker": None, "text": "x", "translation": "मैं जाऊँगा।"}]}
        self.assertFalse(pw.call_them(other, KNOWN, "hi"))

    def test_somebody_else_inside_her_words(self):
        self.assertEqual(pw.own_words("मैंने देखा कि वह जा रहा था।", "female"), "मैंने देखा कि वह जा रहा था।")
        self.assertEqual(pw.own_words("मैं जानती हूँ कि तुम आते हो।", "female"), "मैं जानती हूँ कि तुम आते हो।")

    def test_english(self):
        known = facts((1, "the person in the green dress", "female", "drawn", "young woman, long hair, dress"))
        self.assertEqual(told("The person in the green dress steps back.", known=known, lang="en"),
                         "The young woman in the green dress steps back.")


    def test_english_pronoun_of_one_known_person(self):
        known = facts((1, "the main character", "male", "text", "he"))
        self.assertEqual(told('The main character thinks to themselves, "They hurt themselves."', known=known, lang="en"),
                         'The main character thinks to himself, "They hurt themselves."')
        for t in ("The main character and Mia hurt themselves.", "The guests keep to themselves."):
            self.assertEqual(told(t, known=known, lang="en"), t)
        self.assertEqual(told("The main character thinks to themselves.", known=[], lang="en"), "The main character thinks to themselves.")


class RealAnswersOf26Dec(unittest.TestCase):
    def test_a_line_about_someone_else_is_no_proof(self):
        from backend import narration_checks as nc

        def gender(line, who="Tanaka", speaker="Tanaka", g="male"):
            d = {"dialogue": [{"speaker": speaker, "text": line, "type": "spoken"}],
                 "cast": [{"who": who, "gender": g, "evidence": "text", "quote": line}]}
            nc.verify_cast(d, line, "")
            return d["cast"][0]["gender"]

        self.assertEqual(gender("先生の弟さんも犬を飼ってるの？"), "unknown")
        self.assertEqual(gender("Does your brother have a dog?"), "unknown")
        self.assertEqual(gender("I'm his brother."), "male")
        self.assertEqual(gender("我是她的姐姐", g="female"), "female")
        self.assertEqual(gender("He's my brother.", speaker="Mia"), "male")  # said by another

    def test_no_script_part_without_a_sound(self):
        from backend import story_service as ss

        say = lambda *p: [(x["speaker"], x["text"]) for x in ss._clean_script([{"speaker": s, "text": t} for s, t in p])]
        self.assertEqual(say((None, 'The teacher asks, "'), ("Teacher", "Did you do it?"), (None, '" Tanaka replies, "'), ("Tanaka", "No."), (None, '"')),
                         [(None, "The teacher asks,"), ("Teacher", "Did you do it?"), (None, "Tanaka replies,"), ("Tanaka", "No.")])
        self.assertEqual(say((None, "वो रुका।"), ("Mia", '"?!"'), ("Mia", '"रुको!"')), [(None, "वो रुका।"), ("Mia", '"रुको!"')])
        kept = (None, 'He reads "Stop" and "Go"'), ("Mia", '"Go?"'), (None, '"Stop" is what it says.')
        self.assertEqual(say(*kept), list(kept))
        self.assertEqual(say((None, "...")), [(None, "...")])


class WhoIsWho(unittest.TestCase):
    def test_one_person_in_the_english_answers(self):
        # Real labels of 26 Dec: with and without "the", "girl" beside "young woman".
        f = facts((8, "the young woman in the green dress", "female", "text", "少女"), (9, "main character", "unknown", "none", ""),
                  (10, "the main character", "unknown", "none", ""), (21, "the girl in the green dress", "unknown", "none", ""))
        self.assertEqual(sorted((x["who"], x["gender"]) for x in f), [("main character", None), ("the girl in the green dress", "female")])
        f = facts((1, "the woman in black", "female", "text", "she"), (2, "the girl in black", "unknown", "none", ""))
        self.assertEqual(len(f), 2)  # mother and daughter

    def test_drawn_counts_until_words_say_otherwise(self):
        self.assertEqual(facts((1, BLOND, "female", "drawn", "young woman, gown"))[0]["status"], "shown")
        f = facts((1, BLOND, "female", "drawn", "young woman, gown"), (5, BLOND, "male", "text", "he"))[0]
        self.assertEqual((f["status"], f["gender"]), ("stated", "male"))
        self.assertEqual(facts((1, BLOND, "female", "drawn", "a woman"), (2, BLOND, "male", "drawn", "a man"))[0]["status"], "conflict")

    def test_new_word_same_person(self):
        f = facts((1, BLOND, "unknown", "none", ""), (3, BLOND, "female", "text", "少女"),
                  (7, "सुनहरे बालों वाली लड़की", "female", "notes", ""))
        self.assertEqual([(x["who"], x["gender"], x["also"]) for x in f], [("सुनहरे बालों वाली लड़की", "female", [BLOND])])

    def test_two_people_with_the_same_hair_are_not_one(self):
        f = facts((1, DARK, "unknown", "none", ""), (2, "काले बालों वाली लड़की", "female", "text", "少女"),
                  (3, "काले बालों वाला लड़का", "male", "text", "少年"))
        self.assertEqual(len(f), 3)
        self.assertIsNone(next(x for x in f if x["who"] == DARK)["gender"])

    def test_the_next_request_is_told(self):
        block = "\n".join(cm.gender_lines(KNOWN))
        self.assertIn(f'सुनहरे बालों वाली लड़की (called "{BLOND}" before: the same person): female', block)

    def test_a_drawing_has_to_say_what_is_drawn(self):
        def one(notes="", **c):
            d = {"cast": [{"who": BLOND, "gender": "female", **c}]}
            nc.verify_cast(d, "WAIT", notes)
            return d["cast"][0]["gender"]
        self.assertEqual(one(evidence="drawn", quote="young woman, long hair, corset dress"), "female")
        for bad in ({"evidence": "drawn", "quote": ""}, {"evidence": "drawn", "quote": "long hair"},
                    {"evidence": "drawn", "quote": "a man or a woman"}, {"evidence": "visual", "quote": "young woman"}):
            self.assertEqual(one(**bad), "unknown", bad)
        self.assertEqual(one(f"- {BLOND}: male (he/him) (stated on page 2: \"he\")", evidence="drawn", quote="young woman, dress"), "unknown")
        self.assertEqual(one("- somebody else: female (she/her) (stated on page 2)", evidence="notes"), "unknown")

    def test_known_from_the_notes_is_no_doubt(self):
        d = {"narration": "वह लड़की रुकती है।", "dialogue": []}
        self.assertEqual(nc.gender_doubts(dict(d), "WAIT", "\n".join(cm.gender_lines(KNOWN))), [])
        self.assertTrue(nc.gender_doubts(dict(d), "WAIT", ""))


class SaidOnce(unittest.TestCase):
    PAIR = [{"speaker": None, "text": "真是太神奇了", "translation": "सच में कितना अद्भुत है..."}]

    def test_same_line_twice(self):
        self.assertEqual(told('वह कहता है, "सच में कितना अद्भुत है..." ("सच में कितना अद्भुत है...") फिर रुकता है।', self.PAIR, []),
                         'वह कहता है, "सच में कितना अद्भुत है..." फिर रुकता है।')

    def test_source_then_translation_through_the_real_check(self):
        d = {"narration": 'वह कहता है, "真是太神奇了" ("सच में कितना अद्भुत है...") फिर रुकता है।', "dialogue": copy.deepcopy(self.PAIR),
             "script": [{"speaker": None, "text": "वह कहता है,", "kind": "narration"},
                        {"speaker": None, "text": '"真是太神奇了" ("सच में कितना अद्भुत है...")', "kind": "dialogue"}]}
        r = ss._finish_page_reply(d, manga_id="m", page_number=1, lang="hi", raw_ocr_text="", ocr_text="", ocr_withheld=False)
        self.assertNotIn("error", r)
        self.assertEqual(r["narration"].count("अद्भुत"), 1)
        self.assertEqual(" ".join(p["text"] for p in r["script"]).count("अद्भुत"), 1)

    def test_what_a_repair_left_over(self):
        pair = [{"text": "s", "translation": "सच में बहुत अद्भुत है..."}]
        self.assertEqual(told('खयाल आता है, ， me …" ("सच में बहुत अद्भुत है...") तभी', pair, []), 'खयाल आता है, "सच में बहुत अद्भुत है..." तभी')

    def test_real_brackets_and_repeated_words_stay(self):
        for t in ('वह चिल्लाता है, "रुको!" (और पीछे हटता है) फिर भागता है।', '"नहीं!" "नहीं!"', 'उसने phone (पुराना वाला) उठाया।'):
            self.assertEqual(told(t, [], []), t)


class PictureNumbers(unittest.TestCase):
    def test_places(self):
        p = ss.picture_places
        self.assertEqual(p([1, 2, 3, 4], [6, 7, 8, 9]), [0, 1, 2, 3])
        self.assertEqual(p([6, 7, 8, 9], [6, 7, 8, 9]), [0, 1, 2, 3])  # the answer thrown away on 26 Dec
        self.assertEqual(p(["6", "picture 7"], [6, 7, 8, 9]), [0, 1])
        self.assertEqual(p([1, 0, 2, 3], [6, 7, 8, 9], whole=True), [1, 0, 2, 3])  # counted from 0
        self.assertIsNone(p([0, 1], [6, 7, 8, 9]))  # not proved before the answer has ended
        self.assertIsNone(p([0, 1, 2], [6, 7, 8, 9], whole=True))
        self.assertEqual(p([2, 3, 4, 5], [2, 3, 4, 5], whole=True), [0, 1, 2, 3])
        self.assertIsNone(p([2], [2, 3, 4, 5]))  # of the request or of the chapter? not known yet
        self.assertIsNone(p([2, 3, 4], [2, 3, 4, 5], whole=True))
        for bad in ([1, 1], [True, 2], [None, 2], [1, 9], []):
            self.assertIsNone(p(bad, [1, 2]), bad)

    def group(self, reply, first=6, stream=None):
        got = []

        def answer(**_k):
            if stream:
                for t in stream:
                    gl.ON_TEXT.get()(t)
            return reply
        st = SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash", consent_mode="always")
        with mock.patch.object(ss.settings_service, "get", return_value=st), mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
                mock.patch.object(ss, "_check_consent", return_value=True), \
                mock.patch.object(ss, "_gemini_generate_json", side_effect=answer), \
                mock.patch("backend.narration_log.event") as log:
            r = ss._gemini_narrate_group([{"number": first + i, "image": (b"x", "image/png"), "ocr_text": ""} for i in range(2)],
                                         lang="en", on_picture=lambda i, res: got.append((i, res.get("narration"))))
        return r, got, [c for c in log.call_args_list if c.args and c.args[0] == "reply_refused"]

    @staticmethod
    def part(k, text):
        return {"picture": k, "narration": text, "dialogue": [], "summary": text}

    def test_chapter_numbers_are_used_also_while_arriving(self):
        import json

        reply = {"pictures": [self.part(6, "One waits."), self.part(7, "Two runs.")]}
        whole = json.dumps(reply)
        r, got, refused = self.group(reply, stream=[whole[:whole.index("}") + 1], whole])
        self.assertEqual(([p["narration"] for p in r["pictures"]], got, refused),
                         (["One waits.", "Two runs."], [(0, "One waits."), (1, "Two runs.")], []))

    def test_what_cannot_be_told_is_refused_and_the_reason_kept(self):
        r, got, refused = self.group({"pictures": [self.part(3, "One."), self.part(9, "Two.")]})
        self.assertEqual((r["error"], got), ("group_reply_mismatch", []))
        self.assertEqual((refused[0].kwargs["reason"], refused[0].kwargs["numbers"]), ("picture_numbers", [3, 9]))


class SavedPages(unittest.TestCase):
    def test_a_book_is_told_with_what_later_pages_say_and_the_file_stays(self):
        items = [{"page_number": 1, "language": "hi", "narration": "सुनहरे बालों वाला व्यक्ति आता है।", "script": [], "dialogue": "",
                  "cast": [{"who": BLOND, "gender": "unknown"}]},
                 {"page_number": 2, "language": "hi", "narration": "वह रुकती है।", "script": [], "dialogue": "",
                  "cast": [{"who": BLOND, "gender": "female", "evidence": "text", "quote": "少女", "verified": True}]}]
        before = copy.deepcopy(items)
        self.assertEqual(ss.present_segments(items)[0]["narration"], "सुनहरे बालों वाली लड़की आती है।")
        self.assertEqual(ss.present_segments(items[:1], among=items)[0]["narration"], "सुनहरे बालों वाली लड़की आती है।")
        self.assertEqual(items, before)

    def test_cast_kept_in_the_generation_config(self):
        items = [{"page_number": 1, "language": "hi", "narration": "सुनहरे बालों वाला व्यक्ति आता है।", "script": [{"speaker": None, "text": "सुनहरे बालों वाला व्यक्ति आता है।"}],
                  "generation_config": {"cast": [{"who": BLOND, "gender": "female", "evidence": "text", "quote": "少女", "verified": True}]}}]
        got = ss.present_segments(items)[0]
        self.assertEqual((got["narration"], got["script"][0]["text"]), ("सुनहरे बालों वाली लड़की आती है।",) * 2)
        self.assertNotIn("cast", got)


class WaitingForAStream(unittest.TestCase):
    def test_silence_and_the_whole_answer_have_their_own_limits(self):
        seen = {}
        models = SimpleNamespace(generate_content_stream=lambda **k: seen.update(s=k["config"]) or iter([SimpleNamespace(text="x")]),
                                 generate_content=lambda **k: seen.update(w=k["config"]))
        client = SimpleNamespace(models=models)
        gl._send_now(client, model="m", contents="c")
        tok = gl.ON_TEXT.set(lambda _t: None)
        try:
            gl._send_now(client, model="m", contents="c")
        finally:
            gl.ON_TEXT.reset(tok)
        self.assertEqual((seen["w"].http_options.timeout, seen["s"].http_options.timeout), (150_000, 150_000))
        self.assertEqual(seen["s"].http_options.headers["X-Server-Timeout"], "225", "Google may finish an answer that is arriving")


class BookContext(unittest.TestCase):
    def test_who_came_before_is_told_but_not_translated_again(self):
        text = bt._before(["A girl waits.", "She runs.", "Third."], 2, ["एक लड़की रुकती है।", None, None])
        self.assertIn('"translated": "एक लड़की रुकती है।"', text)
        self.assertIn("She runs.", text)
        self.assertNotIn("Third.", text)
        self.assertEqual(bt._before(["A"], 0, [None]), "")
        self.assertEqual(bt.PROMPT_VERSION, 1)  # translations saved before stay valid


if __name__ == "__main__":
    unittest.main()
