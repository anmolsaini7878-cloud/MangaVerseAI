"""Regression tests for backend/narration_checks.py (19 Dec, after live round 2).

Fixtures in tests/fixtures/live_20261219/ are REAL gemini-3.6-flash replies from
the owner-approved live run (with the local OCR sent alongside). Replaying them
proves what the checks do on real output; it does NOT prove anything about future
Gemini quality, and nothing here sends a request. ZHT_BY_EYE is a transcription
of the Traditional Chinese page read by eye (the real OCR was unreadable): it
stands in for a reliable OCR and is labelled as such.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import copy
import json
import unittest
from pathlib import Path

from backend import narration_checks as nc
from backend import story_service as ss



def live(name):
    return _testenv.private_json(f"live_20261219/{name}.json")


ZHT_BY_EYE = ("爲什麼我的電燈比李女士少，電費却比李女士多？待我去問她看\n王太太！因我家中用上等老牌燈泡，可以電費省\n"
              "哦！我知道了\n換了上等老牌燈泡果然電費輕省並十分光明，明日須拜謝李女士去！")


def line(text, tr, speaker=None, kind="spoken"):
    return {"speaker": speaker, "text": text, "translation": tr, "type": kind}


class SubjectDoubts(unittest.TestCase):
    def test_real_yukio_reply_isnt_he(self):
        f = live("private_a_p10_en")
        found = nc.subject_doubts(f["reply"], "en")
        self.assertEqual([x["line"] for x in found], [5])
        self.assertIn("Isn't he", found[0]["translation"])
        self.assertTrue(found[0]["message"].startswith("Check the subject"))

    def test_sentence_shapes_anywhere_in_the_line(self):
        for tr in ("...Isn't he just worried about you...?", "Is he just worried?", "Isn't that because he's worried?",
                   "He's just worried about you.", "...They're just worried about you...", "You know he worries."):
            with self.subTest(tr=tr):
                self.assertEqual(len(nc.subject_doubts({"dialogue": [line("…安心してるんじゃないか……", tr)]}, "en")), 1)

    def test_hindi_third_person_anywhere(self):
        for tr in ("क्या वो बस तुम्हारी चिंता नहीं कर रहा?", "उसे तुम्हारी फ़िक्र है।"):
            with self.subTest(tr=tr):
                self.assertEqual(len(nc.subject_doubts({"dialogue": [line("心配してるんだよ", tr)]}, "hi")), 1)

    def test_real_third_person_is_left_alone(self):
        cases = [line("彼は心配してるんだ", "He's worried."),                      # source says 彼
                 line("神父さんが心配してるんだ", "Father is worried; he really is."),  # source names someone
                 line("心配してるんだ", "I'm worried."),                              # already first person
                 line("ドーン", "Boom! He falls.", kind="sfx"),                         # not dialogue
                 line("他很擔心你", "He's worried about you.")]                        # Chinese says 他
        self.assertEqual(nc.subject_doubts({"dialogue": cases}, "en"), [])

    def test_antecedent_in_the_translation(self):
        d = {"dialogue": [line("心配してるんだよ", "Even Father worries, and he says so.")]}
        self.assertEqual(nc.subject_doubts(d, "en"), [])

    def test_levels(self):
        likely = nc.subject_doubts({"dialogue": [line("僕は心配してるんだ", "He's worried.")]}, "en")
        self.assertEqual(likely[0]["level"], "likely")  # the source itself says 僕 (I)
        near = nc.subject_doubts({"dialogue": [line("心配してるんだ", "He's worried."),
                                               line("先生だって心配だよ", "Even the teacher is worried.")]}, "en")
        self.assertEqual(near[0]["level"], "possible")  # a neighbour mentions someone: may be a real reference

    def test_korean_subject_omission(self):
        self.assertEqual(len(nc.subject_doubts({"dialogue": [line("걱정하고 있잖아", "Isn't he worried?")]}, "en")), 1)
        self.assertEqual(nc.subject_doubts({"dialogue": [line("그는 걱정하고 있어", "He's worried.")]}, "en"), [])

    def test_shared_function_and_narrator_use_it(self):
        self.assertEqual(len(ss.pronoun_doubts(live("private_a_p10_en")["reply"], "en")), 1)


class IdentityMismatches(unittest.TestCase):
    def test_real_wang_becomes_mrs_li(self):
        found = nc.identity_mismatches(live("private_c_hi")["reply"])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["source_names"], ["王太太"])
        self.assertIn("मिसेस ली", found[0]["message"])

    def test_same_person_other_spellings_are_fine(self):
        for tr in ("Mrs. Wang!", "Mrs Wong!", "मिसेज़ वांग!", "Wang, listen!"):
            with self.subTest(tr=tr):
                self.assertEqual(nc.identity_mismatches({"dialogue": [line("王太太！", tr)]}), [])

    def test_name_not_in_the_source_line(self):
        found = nc.identity_mismatches({"dialogue": [line("我知道了", "I see, Mrs. Chen.")]})
        self.assertEqual(len(found), 1)
        self.assertIn("not named in this line's source", found[0]["message"])

    def test_bare_character_in_source_counts(self):
        self.assertEqual(nc.identity_mismatches({"dialogue": [line("比李女士多", "more than Miss Li")]}), [])

    def test_confirmed_pairing_is_accepted(self):
        d = {"dialogue": [line("王太太！", "Mrs. Li!")]}
        self.assertEqual(len(nc.identity_mismatches(d)), 1)
        self.assertEqual(nc.identity_mismatches(d, known="王太太 = Mrs. Li (confirmed by the reader)"), [])

    def test_korean_and_japanese(self):
        self.assertEqual(len(nc.identity_mismatches({"dialogue": [line("김 씨!", "Mr. Park!")]})), 1)
        self.assertEqual(nc.identity_mismatches({"dialogue": [line("김 씨!", "Mr. Kim!")]}), [])
        # Japanese kanji names have several readings: not compared.
        self.assertEqual(nc.identity_mismatches({"dialogue": [line("ホラ 斉藤！", "Hey, Wang!")]}), [])


class NameVariants(unittest.TestCase):
    def test_real_miss_and_mrs_li(self):
        found = nc.name_variants(live("private_c_hi")["reply"])
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["kind"], "title")
        self.assertEqual(sorted(found[0]["forms"]), ["मिस ली", "मिसेस ली"])

    def test_spellings(self):
        d = {"narration": "", "dialogue": [line("a", "x", "सैतो"), line("b", "y", "साइटो"), line("c", "z", "Lin Yun"),
                                           line("d", "w", "Lin Yuen")]}
        kinds = sorted(tuple(sorted(x["forms"])) for x in nc.name_variants(d))
        self.assertEqual(kinds, [("Lin Yuen", "Lin Yun"), ("साइटो", "सैतो")])
        keep = nc.name_variants(d, known="सैतो (reader-confirmed)")
        self.assertTrue(any("use \"सैतो\"" in x["message"] for x in keep))

    def test_different_people_and_descriptions_are_not_merged(self):
        d = {"dialogue": [line("a", "x", "the older brother"), line("b", "y", "the younger brother"),
                          line("c", "z", "Ren"), line("d", "w", "Haruto"), line("e", "v", "Haruto Morikawa"),
                          line("f", "u", "Mrs. Wang"), line("g", "t", "Mrs. Li")]}
        self.assertEqual(nc.name_variants(d), [])

    def test_real_replies_without_variants(self):
        self.assertEqual(nc.name_variants(live("private_a_p10_en")["reply"]), [])
        self.assertEqual(nc.name_variants(live("private_b_p8_hi")["reply"]), [])


class ReadingCheck(unittest.TestCase):
    def test_electric_light_misread_is_caught_when_ocr_is_reliable(self):
        # SIMULATED reliable OCR (the page read by eye) vs the REAL Gemini reply.
        reply = live("private_c_hi")["reply"]
        check = nc.reading_check(reply, ZHT_BY_EYE, ocr_withheld=False)
        self.assertEqual(check["status"], "disagreements")
        line2 = next(x for x in check["lines"] if x["line"] == 2)
        self.assertIn({"gemini": "話", "ocr": "燈"}, line2["differences"])
        msgs = nc.reading_messages(check, reply)
        self.assertTrue(any("may be misread" in m and "燈" in m for m in msgs))

    def test_real_unreadable_page_is_image_only_never_confident(self):
        f = live("private_c_hi")
        self.assertTrue(f["ocr_withheld"])
        check = nc.reading_check(f["reply"], f["ocr_text"], ocr_withheld=True)
        self.assertEqual(check["status"], "image_only")
        self.assertTrue(all(x["status"] == "unverified" for x in check["lines"]))
        self.assertTrue(nc.reading_messages(check, f["reply"])[0].startswith("Unverified reading"))

    def test_garbage_ocr_gives_no_confidence(self):
        reply = live("private_c_hi")["reply"]
        check = nc.reading_check(reply, "ーー\nNN\n人\nミ\n|\nいい", ocr_withheld=False)
        self.assertEqual(check["status"], "ocr_too_poor")

    def test_tesseract_kana_slips_are_not_blamed_on_gemini(self):
        for name in ("private_a_p10_en", "private_b_p8_hi"):
            with self.subTest(page=name):
                f = live(name)
                check = nc.reading_check(f["reply"], f["ocr_text"], ocr_withheld=False)
                self.assertIn(check["status"], ("cross_checked", "partly_checked"))
                self.assertFalse(any("may be misread" in m for m in nc.reading_messages(check, f["reply"])))

    def test_other_chinese_script_is_not_a_misreading(self):
        d = {"dialogue": [line("為什麼我的電燈比李女士少", "x"), line("電費却比李女士多", "y")]}
        folded = nc.reading_check(d, "为什么我的电灯比李女士少\n电费却比李女士多", ocr_withheld=False)
        self.assertIn(folded["status"], ("cross_checked", "script_mismatch"))
        self.assertFalse(any("may be misread" in m for m in nc.reading_messages(folded, d)))
        d2 = {"dialogue": [line("這個問題們說", "x"), line("現在開門吧", "y")]}
        mixed = nc.reading_check(d2, "这个问题们说\n现在开门吧", ocr_withheld=False)
        self.assertNotEqual(mixed["status"], "disagreements")

    def test_amount_disagreement(self):
        d = {"dialogue": [line("電費三十元，太貴了", "x"), line("我知道了吧", "y")]}
        self.assertEqual(nc.reading_check(d, "電費三十元太貴了\n我知道了吧", ocr_withheld=False)["status"],
                         "cross_checked")
        d2 = {"dialogue": [line("電費30元太貴了", "x"), line("我知道了吧", "y")]}
        check = nc.reading_check(d2, "電費80元太貴了\n我知道了吧", ocr_withheld=False)
        self.assertEqual(check["status"], "disagreements")


class StrayMarks(unittest.TestCase):
    def test_real_sfx_residue(self):
        reply = copy.deepcopy(live("private_b_p8_hi")["reply"])
        sfx = next(d for d in reply["dialogue"] if d["type"] == "sfx")
        self.assertIn("ー", sfx["translation"])
        self.assertEqual(nc.clean_marks_in(reply, "hi"), 1)
        self.assertEqual(sfx["translation"], "चू")
        self.assertEqual(sfx["text"], "チュー", "the source reading is never changed")

    def test_japanese_text_is_left_alone(self):
        self.assertEqual(nc.clean_spoken_marks("ちゅーちゅー ラーメン"), "ちゅーちゅー ラーメン")
        d = {"narration": "ラーメンだ", "dialogue": []}
        self.assertEqual(nc.clean_marks_in(d, "ja"), 0)
        self.assertEqual(d["narration"], "ラーメンだ")

    def test_stray_mark_in_spoken_hindi_does_not_reject_the_page(self):
        from test_narration_engine import _run_narrator

        reply = {"narration": "सुई से दवा निकलती है, चूー। फिर डॉक्टर कहता है, \"अरे सैतो, ऐसा चेहरा मत बनाओ!\"",
                 "dialogue": [line("ホラ 斉藤！", "अरे सैतो!", "Doctor")]}
        _, res = _run_narrator(reply=reply, lang="hi")
        self.assertNotIn("error", res)
        self.assertNotIn("ー", res["narration"])
        self.assertFalse(res.get("untranslated_lines"))


class WarningsSurvive(unittest.TestCase):
    def test_real_reply_through_the_shared_narrator(self):
        """REPLAY of the real V1 reply through the full shared narrator (mocked call)."""
        from test_narration_engine import _run_narrator

        f = live("private_c_hi")
        _, res = _run_narrator(reply=copy.deepcopy(f["reply"]), ocr_text=f["ocr_text"], lang="hi")
        self.assertNotIn("error", res)
        self.assertTrue(res["identity_mismatches"])
        self.assertTrue(res["name_variants"])
        self.assertEqual(res["reading_check"]["status"], "image_only")
        q = ss.quality_fields(res)
        w = q["warnings"]
        self.assertTrue(w[0].startswith("Line 6: the source names 王太太"), w[0])
        self.assertTrue(any("मिस ली" in m for m in w))
        self.assertTrue(any(m.startswith("Unverified reading") for m in w))

    def test_nothing_is_cut_off_by_the_uncertain_cap(self):
        res = {"uncertain": [f"u{i}" for i in range(30)], "unvoiced_lines": [f"line {i}" for i in range(12)],
               "identity_mismatches": [{"message": "ID"}], "subject_doubts": [{"message": "SUBJ"}],
               "name_variants": [{"message": "NAME"}], "reading_warnings": ["READ"], "unsupported_names": ["SUR"],
               "latin_hindi_words": ["shakal"], "ocr_withheld": True}
        w = ss.quality_fields(res)["warnings"]
        for key in ("ID", "SUBJ", "NAME", "READ", "SUR"):
            self.assertIn(key, w)
        self.assertLess(w.index("ID"), w.index("Not voiced in the narration: line 0"),
                        "a wrong person is listed before missing lines")
        self.assertTrue(any("shakal" in m for m in w))
        self.assertEqual(len([m for m in w if m.startswith("Not voiced")]), 12)

    def test_old_saved_results_keep_their_shape(self):
        self.assertEqual(ss.quality_fields({}), {"unvoiced_lines": []})
        self.assertEqual(ss.quality_fields({"order_check": ["A sentence is repeated in the narration."]})["warnings"],
                         ["A sentence is repeated in the narration."])

    def test_prompt_states_the_new_rules(self):
        t = ss.DIALOGUE_TRANSLATION_INSTRUCTION
        for phrase in ("questions included", "ONE form of address", "太太 = Mrs", "never invent telephones",
                       "\"uncertain\""):
            self.assertIn(phrase, t)

    def test_checks_cost_little(self):
        import time

        replies = [live(n) for n in ("private_c_hi", "private_a_p10_en", "private_b_p8_hi")]
        t = time.perf_counter()
        for _ in range(5):
            for f in replies:
                r = copy.deepcopy(f["reply"])
                nc.subject_doubts(r, f["lang"]), nc.identity_mismatches(r), nc.name_variants(r)
                nc.reading_check(r, f["ocr_text"], ocr_withheld=f["ocr_withheld"])
        per_page = (time.perf_counter() - t) / 15
        self.assertLess(per_page, 0.5, f"{per_page:.3f} s per page")


class OneBecameMany(unittest.TestCase):
    def test_me_that_became_us_is_said_and_never_changed(self):
        """Real answer of 30 Dec: two bubbles, "Bring me with you." -> "हमें अपने साथ ले चलिए।"."""
        for src, tr, lang in (("Bring me with you.", "हमें अपने साथ ले चलिए।", "hi"), ("俺を連れて行ってくれ", "Take us with you.", "en"),
                              ("带我走！", "हमें ले चलो!", "hi"), ("나를 데려가 줘", "Take us along.", "en")):
            with self.subTest(src):
                d = {"dialogue": [line(src, tr)]}
                got = nc.subject_doubts(d, lang)
                self.assertEqual(len(got), 1, got)
                self.assertIn("one person", got[0]["message"])
                self.assertEqual(d["dialogue"][0]["translation"], tr)

    def test_right_translations_are_left_alone(self):
        for src, tr, lang in (("Bring me with you.", "मुझे अपने साथ ले चलिए।", "hi"), ("Bring us with you.", "हमें अपने साथ ले चलिए।", "hi"),
                              ("My friend and I will go.", "हम जाएँगे।", "hi"), ("I think we should go.", "हमें जाना चाहिए।", "hi"),
                              ("Let me go!", "जाने दो!", "hi"), ("俺たちを連れて行け", "Take us with you.", "en"),
                              ("带我们走！", "हमें ले चलो!", "hi"), ("Bring me with you.", "Llévame contigo.", "es")):
            with self.subTest(src):
                self.assertEqual([x for x in nc.subject_doubts({"dialogue": [line(src, tr)]}, lang) if "one person" in x["message"]], [])
