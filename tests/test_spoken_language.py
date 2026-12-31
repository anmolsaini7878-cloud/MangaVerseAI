"""Whole lines left in another language, and sentences left out (26 Dec).

The shapes are those of real answers of a small Gemini model to a page of a
novel; the texts here are written for the test."""
import copy
import json
import unittest
from types import SimpleNamespace
from unittest import mock

from tests import _testenv  # noqa: F401 - isolation first

from backend import book_language, line_check, prose
from backend import spoken_language as sl
from backend import story_service as ss

S1 = "The gate is still open. If nobody closes it tonight, the river will take the whole village"
S2 = "Then I will close it myself"
N1 = "A cold wind blew over the wall and put out every lamp in the street."
N2 = "Behind the gate, a hundred black boats appeared one after the other."
N3 = "Mira took the old key from her belt and ran down the wet steps."
N4 = "Nobody in the crowd dared to follow her, and nobody called her back."
OCR = "\n".join([f"“{S1}” (Tomas)", N1, f"“{S2}” (Mira)", N2, N3, N4, "somereader 12 | 90"])
HI = {S1: "फाटक अब भी खुला है। अगर आज रात किसी ने उसे बंद नहीं किया, तो नदी पूरे गाँव को ले जाएगी",
      S2: "तो मैं उसे खुद बंद करूँगी", N1: "दीवार के ऊपर से ठंडी हवा चली और गली का हर दीया बुझ गया।",
      N2: "फाटक के पीछे एक के बाद एक सौ काली नावें दिखाई दीं।",
      N3: "Mira ने अपनी पेटी से पुरानी चाबी निकाली और गीली सीढ़ियों से नीचे भागी।",
      N4: "भीड़ में किसी ने उसके पीछे जाने की हिम्मत नहीं की, और किसी ने उसे वापस नहीं बुलाया।"}


def answer(tr=HI, told=(S1, N1, S2, N2, N3, N4), listed=(S1, N1, S2, N2, N3, N4), says=("Tomas कहता है,", "Mira कहती है,")):
    who = {S1: ("Tomas", says[0]), S2: ("Mira", says[1])}
    nar, script, dialogue = [], [], []
    for s in told:
        t = tr.get(s, s)
        nar.append(f'{who[s][1]} "{t}"' if s in who else t)
        script.append({"speaker": who[s][0] if s in who else None, "text": f'"{t}"' if s in who else t,
                       "kind": "dialogue" if s in who else "narration", "tone": "neutral"})
    for s in listed:
        dialogue.append({"speaker": who[s][0] if s in who else None, "text": s, "translation": tr.get(s, s),
                         "type": "spoken" if s in who else "narration", "panel": None})
    return {"seen": [], "sounds": [], "narration": " ".join(nar), "script": script, "dialogue": dialogue,
            "characters": ["Mira", "Tomas"], "cast": [], "summary": "Mira फाटक बंद करने जाती है।", "uncertain": []}


class Asked:
    """Gemini's stand-in: first the page, then the lines it is asked for."""

    def __init__(self, page, lines=lambda x: HI.get(x["text"], "और वह आगे कहता है,"), second=None):
        self.page, self.lines, self.second, self.prompts, self.limits = page, lines, second, [], []

    def __call__(self, **k):
        self.prompts.append(k["prompt"])
        self.limits.append(k.get("max_tokens"))
        if k.get("image_bytes") is not None or k.get("images"):
            return copy.deepcopy(self.page)
        if self.second is not None:
            return copy.deepcopy(self.second)
        rows = [json.loads(r) for r in k["prompt"].splitlines() if r.startswith('{"n"')]
        return {"lines": [{"n": r["n"], "text": self.lines(r)} for r in rows if r["do"] == "translate"], "_model": "m"}


def narrate(asked, ocr=OCR, lang="hi", pictures=None):
    st = SimpleNamespace(gemini_api_key="k", gemini_model="m")
    with mock.patch.object(ss, "_gemini_generate_json", side_effect=asked), mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
            mock.patch.object(ss, "_check_consent", return_value=True), \
            mock.patch.object(ss.settings_service, "get", return_value=st):
        if pictures:
            return ss._gemini_narrate_group([{"number": n, "image": (b"x", "image/jpeg"), "ocr_text": o} for n, o in pictures], lang=lang)
        return ss._gemini_narrate_page("magic-copy-paste", 12, ocr, lang=lang, image_override=(b"x", "image/jpeg"))


class Sentences(unittest.TestCase):
    def test_sentences_in_latin_letters_are_seen(self):
        for t in ('वह कहता है, "I will consider it."', 'वह कहती है, "This time you won\'t stop us?"', "Tomas kehta hai ki gate khula hai",
                  "तब उसने कहा, “To the day your parents never came home.”"):
            self.assertTrue(sl.foreign_sentences(t, "hi", ["Tomas"]), t)
        self.assertEqual(sl.foreign_sentences('Tomas kehta hai, "मैं रुकूँगा।"', "hi", ["Tomas"]), ["Tomas kehta hai"])
        for lang, t in (("ja", "彼は言った。「I will never go back there.」"), ("zh", "他说：“You are not my father.”"),
                        ("ko", "그가 말했다. “We have to leave this place.”")):
            self.assertTrue(sl.foreign_sentences(t, lang), t)

    def test_a_description_is_no_name_even_as_the_speaker(self):
        """31 Dec, real answers: 'The man in the suit asks, "..."' in a Hindi story, excused as a speaker's name."""
        from backend import spoken_language as sl
        names = ["the man in the suit", "Haruka", "the character with the flat cap"]
        for t in ('The man in the suit asks, "क्या तुमने दरवाज़ा बंद किया?"', 'फिर the character with the flat cap कहता है, "चलो।"', 'blonde girl in white dress पूछती है।'):
            self.assertTrue(sl.foreign_sentences(t, "hi", names), t)
        for t in ('Haruka कहती है, "चलो।"', "उसने The Man in the High Castle पढ़ी।", "Spider Man आ गया।"):
            self.assertEqual(sl.foreign_sentences(t, "hi", names), [], t)
        self.assertEqual(sl.foreign_sentences("The man in the suit asks.", "en", names), [])

    def test_english_descriptions_are_translated_everywhere_at_once(self):
        """31 Dec, real answers: "Blonde girl बताती है"; the notes for the next page brought it back in English."""
        from backend import spoken_language as sl
        for yes in ("the person in the hat", "blonde girl", "Man in dark suit"):
            self.assertTrue(sl.is_description(yes), yes)
        self.assertTrue(sl.says_description("द young witch खुशी से कहती है", ["the young witch"]))
        self.assertFalse(sl.says_description("Haruka कहती है", ["Haruka", "the young witch"]))
        for no in ("Haruka", "Keeper of the Lamp", "Kim Ji-hoon", "टोपी वाला man", "", None, "Cobra-dono", "Haruka Tanaka"):
            self.assertFalse(sl.is_description(no), no)
        d = {"narration": 'Blonde girl बताती है, "पुल गिर गया है।" फिर man in dark suit कहता है, "चलो।"', "summary": "blonde girl पुल देखती है।",
             "script": [{"speaker": None, "text": "द blonde girl बताती है,"}, {"speaker": "blonde girl", "text": "पुल गिर गया है।"}, {"speaker": "man in dark suit", "text": "चलो।"}],
             "dialogue": [{"speaker": "blonde girl", "text": "橋", "translation": "पुल गिर गया है।"}, {"speaker": "man in dark suit", "text": "行", "translation": "चलो।"}],
             "who": {"A": "blonde girl", "B": "man in dark suit"}, "people": [{"id": "A", "said": "blonde girl"}], "cast": [{"who": "blonde girl"}], "characters": ["man in dark suit"]}
        self.assertTrue(ss._wrong_lines(d, "hi")); self.assertFalse(ss._wrong_lines(d, "en"))
        words = {"blonde girl": "सुनहरे बालों वाली लड़की", "man in dark suit": "गहरे सूट वाला आदमी"}

        def send(prompt):
            rows = [json.loads(x) for x in prompt.splitlines() if x.startswith('{"n"')]
            return {"lines": [{"n": r["n"], "text": words[r["text"]]} for r in rows if r["do"] == "translate" and r["text"] in words]}
        sl.ask([sl.Repair(d, "hi", ss._names_in(d))], "hi", send=send, where="page 1")
        self.assertEqual(d["narration"], 'सुनहरे बालों वाली लड़की बताती है, "पुल गिर गया है।" फिर गहरे सूट वाला आदमी कहता है, "चलो।"')
        self.assertNotRegex(json.dumps({k: v for k, v in d.items() if k != "x"}, ensure_ascii=False), "blonde|dark suit")
        self.assertFalse(ss._wrong_lines(d, "hi"))

    def test_words_names_titles_and_terms_are_fine(self):
        for t in ("उसका पूरा plan fail हो गया।", "Kuzunoha Company का special effect hero suit", "Chapter 12, Everything without a trace. वह हँसी।",
                  "उसे Keeper of the Lamp कहा जाता है।", "Cobra-dono, Mio-san और Waka-sama आए।", "“OK, sorry!” उसने कहा।",
                  "Sequence 9 का Beyonder", "Mira and Tomas"):
            self.assertEqual(sl.foreign_sentences(t, "hi", ["Mira", "Tomas"]), [], t)
        self.assertEqual(sl.foreign_sentences("He is here and you know it.", "en"), [])


class Page(unittest.TestCase):
    def test_a_good_answer_costs_one_request_and_stays_as_it_is(self):
        a = Asked(answer())
        r = narrate(a)
        self.assertNotIn("error", r)
        self.assertEqual((len(a.prompts), r["narration"]), (1, answer()["narration"]))

    def test_nothing_translated_and_hindi_in_english_letters(self):
        """The page that stopped the reader: every line English, the rest romanised."""
        page = answer(tr={N1: "Deewar ke upar se thandi hawa chali aur har diya bujh gaya."}, says=("Tomas kehta hai,", "Mira kehti hai,"))
        page["summary"] = "Mira gate band karne jaati hai aur koi nahi aata."
        a = Asked(page, lambda x: {"Tomas kehta hai,": "Tomas कहता है,", "Mira kehti hai,": "Mira कहती है,"}.get(
            x["text"], HI.get(x["text"]) or HI.get(x["text"].rstrip(".")) or (HI[N1] if x["text"].startswith("Deewar") else "Mira फाटक बंद करने जाती है।")))
        r = narrate(a)
        self.assertNotIn("error", r)
        self.assertEqual(len(a.prompts), 2)
        self.assertEqual(r["narration"], answer()["narration"])
        self.assertEqual([p["text"].strip('"') for p in r["script"] if p["speaker"]], [HI[S1], HI[S2]])
        self.assertEqual(r["summary"], "Mira फाटक बंद करने जाती है।")

    def test_half_translated_pages_do_not_slip_through(self):
        a = Asked(answer(tr={k: v for k, v in HI.items() if k != S1}))
        r = narrate(a)
        self.assertIn(HI[S1], r["narration"])
        self.assertNotIn("nobody closes", r["narration"])
        self.assertIn(N1 and HI[N1], r["narration"])
        sent = [json.loads(x) for x in a.prompts[1].splitlines() if x.startswith('{"n"')]
        self.assertEqual([x["text"] for x in sent if x["do"] == "translate"], [S1], "good lines are not asked for again")

    def test_a_repeated_speaker_label_is_not_spoken(self):
        a = Asked(answer(tr={k: v for k, v in HI.items() if k != S2}), lambda x: f'Mira: "{HI[x["text"]]}"')
        self.assertEqual(narrate(a)["narration"], answer()["narration"])

    def test_a_second_bad_answer_is_refused_not_saved(self):
        r = narrate(Asked(answer(tr={}), lambda x: x["text"]))
        self.assertEqual(r["error"], "untranslated_dialogue")

    def test_an_outage_at_the_second_request_is_an_outage(self):
        r = narrate(Asked(answer(tr={}), second={"error": "service_unavailable", "detail": "503", "retry_after_s": 4}))
        self.assertEqual((r["error"], r["retry_after_s"]), ("service_unavailable", 4))

    def test_answers_with_wrong_numbers_or_added_text_are_not_used(self):
        bad = {"lines": [{"n": 99, "text": HI[S1]}, {"n": "x", "text": HI[S2]}, "?", {"n": 2, "text": HI[S1] + " और फिर बहुत कुछ हुआ।" * 60}]}
        self.assertEqual(narrate(Asked(answer(tr={}), second=bad))["error"], "untranslated_dialogue")

    def test_one_short_line_that_stays_is_said_and_reported(self):
        page = answer(told=(S1, N1, S2, N2, N3, N4))
        page["narration"] += ' वह बोली, "Nice to meet you!"'
        r = narrate(Asked(page, lambda x: x["text"]))
        self.assertIn("Nice to meet you!", r["narration"])
        self.assertTrue(any("Nice to meet you" in u for u in r["uncertain"]))

    def test_other_languages(self):
        page = {"narration": '彼は言った。「We have to leave this place before morning.」', "script": [], "dialogue": [], "characters": [], "summary": ""}
        r = narrate(Asked(page, lambda x: "彼は言った。「朝になる前にここを出なければならない。"), ocr="", lang="ja")
        self.assertEqual(r["narration"], "彼は言った。「朝になる前にここを出なければならない。」")

    def test_an_answer_has_an_end(self):
        a = Asked(answer())
        narrate(a)
        self.assertTrue(8_000 < a.limits[0] < 25_000)
        self.assertLessEqual(ss.answer_limit(50), 40_000)


class Prose(unittest.TestCase):
    def test_prose_and_drawings_are_told_apart(self):
        self.assertTrue(prose.is_prose(OCR))
        self.assertFalse(prose.is_prose("\n".join(["WAIT FOR ME!", "WHERE ARE YOU", "GOING NOW?"] * 40)))
        self.assertFalse(prose.is_prose("श्री राम ने कहा कि वह कल सुबह आएगा और सबसे मिलेगा।\n" * 20))

    def test_a_forgotten_sentence_is_told_in_its_place(self):
        a = Asked(answer(told=(S1, N1, S2, N3, N4), listed=(S1, N1, S2, N3, N4)))
        r = narrate(a)
        self.assertEqual(r["narration"], answer()["narration"])
        self.assertIn("List EVERY sentence", a.prompts[0])

    def test_a_forgotten_sentence_in_english(self):
        en = {k: k for k in HI}
        r = narrate(Asked(answer(tr=en, says=("Tomas says,", "Mira says,"), told=(S1, N1, S2, N3, N4), listed=(S1, N1, S2, N3, N4))), lang="en")
        self.assertIn(f'"{S2}" {N2} {N3}', r["narration"])

    def test_a_forgotten_sentence_without_translation_is_reported(self):
        a = Asked(answer(told=(S1, N1, S2, N3, N4), listed=(S1, N1, S2, N3, N4)), second={"error": "quota_exhausted", "detail": "429"})
        r = narrate(a)
        self.assertNotIn(N2, r["narration"])
        self.assertTrue(any("hundred black boats" in u for u in r["uncertain"]))

    def test_a_page_told_in_other_words_is_not_told_twice(self):
        page = answer(listed=(S1, S2))
        a = Asked(page)
        r = narrate(a)
        self.assertEqual((len(a.prompts), r["narration"]), (1, page["narration"]))
        self.assertTrue(any("other words" in u for u in r["uncertain"]))


class PrintedGuesses(unittest.TestCase):
    LINE = "As if to confirm what I had guessed, the lamps went out one by one."
    TOLD = "जैसे मेरे अंदाज़े की पुष्टि करते हुए, एक के बाद एक दीये बुझ जाते हैं।"

    def check(self, dialogue):
        from backend import visual_claims

        t = f"वह रुकता है। {self.TOLD}"
        d = {"seen": [{"who": "man", "face": "mouth closed", "body": "stands"}], "narration": t,
             "script": [{"speaker": None, "text": t, "kind": "narration"}], "dialogue": dialogue}
        visual_claims.check(d, "hi")
        return d["narration"]

    def test_a_guess_printed_on_the_page_is_told(self):
        self.assertIn("दीये बुझ", self.check([{"text": self.LINE, "translation": self.TOLD, "type": "narration"}]))

    def test_an_invented_guess_is_still_cut(self):
        self.assertNotIn("अंदाज़े", self.check([{"text": "Run!", "translation": "भागो!", "type": "spoken"}]))

    def test_prose_keeps_its_own_feelings_and_guesses(self):
        page = answer(tr={**HI, N2: "जैसे मेरे अंदाज़े की पुष्टि करते हुए, फाटक के पीछे सौ काली नावें दिखाई दीं।"}, listed=(S1, N1, S2, N3, N4, N2))
        page["dialogue"][-1]["translation"] = "सौ नावें आईं।"
        self.assertIn("अंदाज़े की पुष्टि", narrate(Asked(page))["narration"])


class Group(unittest.TestCase):
    def test_wrong_parts_of_a_group_share_one_request(self):
        good, bad = answer(), answer(tr={})
        a = Asked({"pictures": [{"picture": 1, **good}, {"picture": 2, **bad}, {"picture": 3, **bad}], "_model": "m"},
                  lambda x: {"Tomas कहता है,": "Tomas कहता है,"}.get(x["text"], HI.get(x["text"])))
        r = narrate(a, pictures=[(1, OCR), (2, OCR), (3, OCR)])
        self.assertEqual(len(a.prompts), 2)
        self.assertEqual([p.get("narration") for p in r["pictures"]], [good["narration"]] * 3)


class Around(unittest.TestCase):
    def test_a_summary_in_the_wrong_language_is_not_an_example(self):
        item = {"narration": "वह फाटक तक गई। फिर उसने चाबी घुमाई।"}
        for s in ("Mira runs to the gate and closes it.", "Mira gate tak jaati hai aur use band karti hai."):
            self.assertEqual(sl.usable_summary(item, s, "hi"), item["narration"])
        self.assertEqual(sl.usable_summary(item, "Mira ने gate बंद किया।", "hi"), "Mira ने gate बंद किया।")
        self.assertEqual(sl.usable_summary({}, "", "hi"), "")

    def test_translated_paragraphs_with_english_dialogue_are_refused(self):
        self.assertEqual(line_check.problem(f'"{S1}," he said.', f'उसने कहा, "{S1}."', "hi", source="en"), "language")
        self.assertIsNone(line_check.problem(f'"{S1}," he said.', f'उसने कहा, "{HI[S1]}"', "hi", source="en"))

    def test_one_odd_page_does_not_name_the_books_language(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "story" / "b"
            p.mkdir(parents=True)
            kana = {"dialogue": "主な登場人物はこのとおりです。"}
            (p / "ai_narration_hi.json").write_text(json.dumps([kana, *[{"dialogue": S1}] * 5]), encoding="utf-8")
            self.assertEqual(book_language._evidence("b", 3, Path(d)), (None, ""))
            (p / "ai_narration_hi.json").write_text(json.dumps([kana, kana, {"dialogue": S1}]), encoding="utf-8")
            self.assertEqual(book_language._evidence("b", 3, Path(d))[0], "ja")


def small_page(*lines, tell="कहती है"):
    """A comic page: (who, printed, told)."""
    told, script, dialogue = [], [], []
    for who, src, tr in lines:
        told.append(f'{who} {tell}, "{tr}"')
        script += [{"speaker": None, "text": f"{who} {tell},", "kind": "narration", "tone": "neutral"},
                   {"speaker": who, "text": tr, "kind": "dialogue", "tone": "neutral"}]
        dialogue.append({"speaker": who, "text": src, "translation": tr, "type": "spoken", "panel": 1})
    return {"seen": [], "sounds": [], "narration": " ".join(told), "script": script, "dialogue": dialogue,
            "characters": sorted({w for w, _s, _t in lines}), "cast": [], "summary": "वे गुफा तक पहुँचते हैं।", "uncertain": []}


class ShortLinesOfASmallModel(unittest.TestCase):
    """What gemini-3.1-flash-lite really gave for a fourteen page comic (30 Dec)."""

    OCR = "Follow the fox. Into the cave?"

    def test_a_short_printed_line_is_translated(self):
        # "Follow the fox." has no word that marks an English sentence, and it was spoken in English.
        hi = {"Follow the fox.": "लोमड़ी के पीछे चलो।", "Into the cave?": "गुफा के अंदर?"}
        asked = Asked(small_page(("Mira", "Follow the fox.", "Follow the fox."), ("Mira", "Into the cave?", "Into the cave?")),
                      lines=lambda x: next((v for k, v in hi.items() if k.strip(".?") in x["text"]), "Mira कहती है,"))
        out = narrate(asked, ocr=self.OCR)
        self.assertEqual(len(asked.prompts), 2)
        for v in hi.values():
            self.assertIn(v.strip("।?"), out["narration"])
        self.assertNotIn("fox", out["narration"])

    def test_one_word_and_names_ask_nothing(self):
        asked = Asked(small_page(("Mira", "Okay!", "Okay!"), ("Mira", "Tomas!", "Tomas!")))
        narrate(asked, ocr="Okay! Tomas!")
        self.assertEqual(len(asked.prompts), 1)

    def test_hindi_in_english_letters_is_asked_for_once_more_and_no_more(self):
        good = "पानी बर्फ़ जैसा ठंडा है।"
        for answers, want, n in ((["Paani bilkul barf jaisa thanda hai.", good], "पानी बर्फ़ जैसा ठंडा है", 3),
                                 (["Paani bilkul barf jaisa thanda hai."] * 5, "Paani bilkul", 3), ([good], "पानी बर्फ़", 2)):
            with self.subTest(n=n, want=want):
                left = list(answers)
                asked = Asked(small_page(("Mira", "The water is freezing.", "The water is freezing.")), lines=lambda x: left.pop(0))
                out = narrate(asked, ocr="The water is freezing.")
                self.assertIn(want, out["narration"])
                self.assertEqual(len(asked.prompts), n)

    def test_the_storytellers_words_do_not_come_back_inside_the_quote(self):
        asked = Asked(small_page(("Mira", "I can see a door.", "I can see a door.")),
                      lines=lambda x: 'Mira कहती है, "मुझे एक दरवाज़ा दिख रहा है।"')
        out = narrate(asked, ocr="I can see a door.")
        self.assertEqual(out["narration"].count("कहती है"), 1, out["narration"])
        self.assertIn('Mira कहती है, "मुझे एक दरवाज़ा दिख रहा है', out["narration"])
        # A quote that belongs to the line is no repetition of the words before it.
        self.assertEqual(sl._without_said_by('बोर्ड पर लिखा है, "कमरा 7"', "The board says room 7.", "Mira बताती है,"),  # noqa: SLF001
                         'बोर्ड पर लिखा है, "कमरा 7"')

    def test_a_name_is_said_once(self):
        d = small_page(("Mira", "Run!", "भागो!"))
        d["narration"] = "Mira " + d["narration"]
        d["script"][0]["text"] = "Mira " + d["script"][0]["text"]
        asked = Asked(d)
        out = narrate(asked, ocr="Run!")
        self.assertTrue(out["narration"].startswith("Mira कहती है"), out["narration"])
        called = small_page(("Tomas", "Mira Mira!", "Mira Mira!"))
        called["characters"].append("Mira")
        sl.name_once(called, ["Mira", "Tomas"])
        self.assertIn("Mira Mira!", called["narration"])

    def test_a_name_in_the_letters_of_the_page_is_written_for_the_voice(self):
        # 30 Dec, a real answer: '恵 पूछती है, ... और誠 जवाब देता है'.
        for name, said in (("誠", "माकोतो"), ("민준", "मिनजुन"), ("小明", "शियाओमिंग")):
            for answer, want, gone in ((f"{said} कहती है", said, True), (f"{name} कहती है", name, False)):
                with self.subTest(name=name, answer=answer):
                    asked = Asked(small_page((name, "駅はどこ？", "स्टेशन कहाँ है?")), lines=lambda x: answer)
                    out = narrate(asked, ocr="駅はどこ？")
                    self.assertIn(want, out["narration"])
                    self.assertEqual(name in out["narration"], not gone, out["narration"])
                    self.assertEqual(name in "".join(p["text"] for p in out["script"]), not gone)
                    self.assertEqual(len(asked.prompts), 2, "one small request, whatever comes back")

    def test_letters_a_voice_can_say_ask_nothing(self):
        self.assertFalse(sl.unsayable_letters("誠は笑った。", "ja"))
        self.assertFalse(sl.unsayable_letters("小明笑了。", "zh"))
        self.assertFalse(sl.unsayable_letters("Mira ने कहा, \"Okay!\"", "hi"))
        self.assertTrue(sl.unsayable_letters("Then 誠 smiled.", "en"))
        d = {"narration": "सैतो (斉藤) हँसता है (धीरे से)।", "script": [{"text": "सैतो（斉藤）", "kind": "narration"}]}
        sl.without_asides(d, "hi")
        self.assertEqual((d["narration"], d["script"][0]["text"]), ("सैतो हँसता है (धीरे से)।", "सैतो"))

    @unittest.skipUnless(sl.roman_hindi("Paani bilkul thanda hai."), "misaki dictionary not installed")
    def test_which_lines_are_hindi_in_english_letters(self):
        for t in ("Das tak gino aur kood jao.", "Aath... nau...", "Mujhe wahan jaana hai"):
            self.assertTrue(sl.roman_hindi(t), t)
        for t in ("The water is freezing.", "Mission complete, let's go!", "Kwon Taejin!", "Okay, boss.", "Level up! Strength plus ten.", "लोमड़ी"):
            self.assertFalse(sl.roman_hindi(t), t)


class OneScript(unittest.TestCase):
    """31 Dec, real answer: "\u0906\u0935\u093e\u0a5b" with a Gurmukhi letter; the voice left the letter out."""

    def test_a_stray_letter_is_the_same_letter_in_hindi(self):
        for stray in ("\u0a5b", "\u0a1c\u0a3c"):
            word = "\u0906\u0935\u093e" + stray
            d = {"narration": f"\u092b\u093f\u0930 {word} \u0906\u0924\u0940 \u0939\u0948\u0964", "script": [{"speaker": None, "text": word}],
                 "dialogue": [{"speaker": word, "translation": word, "text": word}]}
            sl.one_script(d, "hi")
            said = (d["narration"], d["script"][0]["text"], d["dialogue"][0]["speaker"], d["dialogue"][0]["translation"])
            self.assertFalse([x for x in said if any("\u0a00" <= c <= "\u0a7f" for c in x)], said)
            self.assertEqual(d["dialogue"][0]["text"], word, "the printed line stays as it was read")

    def test_whole_words_and_other_languages_stay(self):
        whole = "\u0a38\u0a24 \u0a36\u0a4d\u0a30\u0a40"
        d = {"narration": f"\u0935\u0939 \u0915\u0939\u0924\u093e \u0939\u0948, {whole}"}; was = dict(d)
        sl.one_script(d, "hi"); self.assertEqual(d, was)
        d = {"narration": "\u0906\u0935\u093e\u0a5b"}; was = dict(d)
        sl.one_script(d, "en"); self.assertEqual(d, was)

    def test_every_page_reply_goes_through_it(self):
        from backend import story_service as ss
        d = ss._finish_page_reply({"narration": "\u092b\u093f\u0930 \u0906\u0935\u093e\u0a5b \u0906\u0924\u0940 \u0939\u0948\u0964", "dialogue": [], "script": []},
                                  manga_id="0" * 32, page_number=1, lang="hi", raw_ocr_text="", ocr_text="", ocr_withheld=False)
        self.assertNotIn("\u0a5b", d["narration"]); self.assertIn("\u0906\u0935\u093e", d["narration"])


if __name__ == "__main__":
    unittest.main()
