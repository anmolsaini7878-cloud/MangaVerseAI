"""Who says a line (31 Dec): the picture decides, not the order of turns.

A real Gemini answer gave 4 of 12 lines of a drawn Japanese comic to the wrong one
of two people. The request held no word about where a bubble's tail ends and
nothing compared the answer with it. Tested here: the cut-outs are aimed by the
tail and go out with every kind of request, and an answer that contradicts itself
about a speaker never keeps that speaker. Gemini is faked; no network.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import unittest
from unittest import mock

from PIL import Image, ImageDraw

import backend.story_service as ss
from backend import narration_checks as nc, preparation, speaker_sheet as sp

LEFT, RIGHT = (150, 620), (650, 620)


def page(tails=((LEFT, 1), (RIGHT, 0)), size=(800, 900)):
    """Two people; each bubble stands over one of them, its tail leads where ``tails`` says."""
    im = Image.new("RGB", size, (190, 215, 235))
    d = ImageDraw.Draw(im)
    for (x, y), colour in ((LEFT, (200, 40, 40)), (RIGHT, (30, 60, 160))):
        d.ellipse([x - 45, y - 45, x + 45, y + 45], fill=(245, 215, 195), outline="black", width=4)
        d.rectangle([x - 50, y + 45, x + 50, y + 180], fill=colour, outline="black", width=4)
    places = []
    for (end, side), text in zip(tails, ("Where is the key?", "Under the tree.")):
        cx, cy = 230 + 340 * side, 170
        ex, ey = end[0], end[1] - 60
        d.ellipse([cx - 130, cy - 85, cx + 130, cy + 85], fill="white", outline="black", width=4)
        d.polygon([(cx - 22, cy + 70), (cx + 22, cy + 70), (ex, ey)], fill="white", outline="black")
        d.line([(cx - 19, cy + 72), (cx + 19, cy + 72)], fill="white", width=8)
        for i, w in enumerate((90, 60)):
            d.rectangle([cx - w, cy - 24 + 34 * i, cx + w, cy - 10 + 34 * i], fill="black")
        places.append({"box": [cx - 90, cy - 24, cx + 90, cy + 24], "text": text, "kind": "dialogue"})
    return im, places


def answer(**over):
    d = {"people": [{"id": "A", "look": "red coat"}, {"id": "B", "look": "blue coat"}],
         "bubbles": [{"n": 1, "line": "Haruka, the tide", "there": "blue coat", "by": "B"}, {"n": 2, "line": "I can swim", "there": "red coat", "by": "A"},
                     {"n": 3, "line": "Is it broken", "there": "blue coat", "by": "B"}],
         "called": [{"n": 1, "name": "Haruka", "is": "A"}], "who": {"A": "Haruka", "B": "the person in the blue coat"},
         "narration": "“Haruka, the tide is coming!” “I can swim.” “Is it broken?”",
         "dialogue": [{"speaker": "the person in the blue coat", "text": "Haruka, the tide is coming!", "type": "spoken"},
                      {"speaker": "Haruka", "text": "I can swim.", "type": "spoken"},
                      {"speaker": "the person in the blue coat", "text": "Is it broken?", "type": "spoken"}],
         "script": [{"speaker": "Haruka", "text": "I can swim."}, {"speaker": "the person in the blue coat", "text": "Is it broken?"}]}
    d.update(over)
    return json.loads(json.dumps(d))


class CutOuts(unittest.TestCase):
    def test_the_crossed_tails_decide_not_the_nearest_person(self):
        im, places = page()
        first, second = sp.cut_outs(im, places)
        self.assertLess(abs(second["tail"][0] - RIGHT[0]), 60)
        self.assertIsNone(first["tail"])  # covered by the other tail: no end is claimed, the cut-out follows its direction
        for cut, (own, _), (other, _) in ((first, LEFT, RIGHT), (second, RIGHT, LEFT)):
            l, _t, r, _b = cut["window"]
            self.assertTrue(l < own < r, cut); self.assertFalse(l < other < r, cut)

    def test_every_line_has_its_number_in_reading_order(self):
        im, places = page()
        self.assertEqual(sp.sheet(im, places)["count"], 2)
        # the number is said together with its words: Gemini counted in another order (31 Dec)
        self.assertEqual(sp.sheet(im, places)["lines"], "47 = \u201cWhere is the key?\u201d; 12 = \u201cUnder the tree.\u201d")
        self.assertEqual([c["letters"] for c in sp.cut_outs(im, places[::-1])], [tuple(map(float, p["box"])) for p in places[::-1]])

    def test_a_wrong_guess_of_the_kind_leaves_no_bubble_out(self):
        """31 Dec: on a coloured strip 6 of 9 bubbles were taken for "background" and had no cut-out."""
        im, places = page()
        for kind in ("background", "narration", "caption", "unknown"):
            self.assertEqual(sp.sheet(im, [{**p, "kind": kind} for p in places])["count"], 2, kind)

    def test_sounds_and_noise_get_no_number(self):
        im, places = page()
        extra = [{"box": [0, 0, 90, 30], "text": "BANG", "kind": "sfx"},
                 {"box": [0, 0, 9, 9], "text": "|.", "kind": "unknown"}, {"box": None, "text": "x y", "kind": "dialogue"}]
        self.assertEqual(sp.sheet(im, places + extra)["count"], 2)

    def test_a_bubble_without_a_tail_shows_its_surroundings(self):
        im, places = page()
        ImageDraw.Draw(im).rectangle([0, 0, 800, 420], fill=(190, 215, 235))
        for c in sp.cut_outs(im, places):
            self.assertIsNone(c["tail"]); self.assertGreater(c["window"][3], c["letters"][3] + 60)

    def test_a_damaged_page_or_a_page_without_lettering_never_fails(self):
        self.assertIsNone(sp.of_page(b"no picture", []))
        self.assertIsNone(sp.of_page(lambda: Image.new("RGB", (300, 400), "white"), []))
        im, _ = page()
        self.assertLessEqual((sp.of_page(lambda: im, [{"box": [5000, 5000, 5100, 5100], "text": "other scale", "kind": "dialogue"}]) or {"count": 0})["count"], 2)


class Settle(unittest.TestCase):
    def test_a_right_answer_keeps_its_speakers_and_has_no_warning(self):
        d = answer(); self.assertEqual(sp.settle(d), [])
        self.assertTrue(all(x["speaker_seen"] for x in d["dialogue"]))
        self.assertEqual(ss.speaker_doubts(d), [])  # a description confirmed by the picture is no doubt

    def test_a_speaker_against_the_tail_is_withdrawn_and_reported_once(self):
        """The original failure: "Is it broken?" of the boy given to Haruka."""
        d = answer(); d["dialogue"][2]["speaker"] = d["script"][1]["speaker"] = "Haruka"
        notes = sp.settle(d)
        self.assertEqual(len(notes), 1); self.assertIn("Is it broken?", notes[0]); self.assertIn("blue coat", notes[0])
        self.assertIsNone(d["dialogue"][2]["speaker"]); self.assertIsNone(d["script"][1]["speaker"])
        self.assertEqual(d["dialogue"][1]["speaker"], "Haruka")
        self.assertEqual([x["text"] for x in d["dialogue"]], [x["text"] for x in answer()["dialogue"]])  # nothing lost or moved

    def test_a_voice_from_outside_is_nobody(self):
        d = answer(); d["bubbles"][2].update(by=None, there="nobody")
        self.assertEqual(len(sp.settle(d)), 1); self.assertIsNone(d["dialogue"][2]["speaker"])
        d = answer(); d["bubbles"][2].update(by=None, there="nobody"); d["dialogue"][2]["speaker"] = None
        self.assertEqual(sp.settle(d), [])  # honestly unknown already: no warning

    def test_nobody_calls_himself(self):
        d = answer(who={"A": "the person in the red coat", "B": "Haruka"}, called=[{"n": 1, "name": "Haruka", "is": "B"}])
        d["dialogue"][0]["speaker"] = d["dialogue"][2]["speaker"] = "Haruka"; d["dialogue"][1]["speaker"] = "the person in the red coat"
        notes = sp.settle(d)
        self.assertEqual(len(notes), 1); self.assertIn("calls that very person", notes[0]); self.assertEqual([x["speaker"] for x in d["dialogue"]], [None, "the person in the red coat", None])

    def test_a_name_that_is_no_call_is_no_mistake(self):
        d = answer(called=[{"line": "I can swim", "said_by": "A", "name": "Haruka", "how": "own name", "is": "A"}])
        self.assertEqual(sp.settle(d), [])

    def test_a_boy_and_a_girl_in_hindi_are_two_people(self):
        d = answer(who={"A": "लड़की", "B": "लड़का"}, called=[])
        for x, who in zip(d["dialogue"], ("लड़का", "लड़की", "लड़का")):
            x["speaker"] = who
        self.assertEqual(sp.settle(d), []); self.assertTrue(all(x["speaker_seen"] for x in d["dialogue"]))

    def test_a_letter_read_differently_is_still_the_same_line(self):
        d = answer(); d["bubbles"][2]["line"] = "ls it brokan"; d["dialogue"][2]["speaker"] = "Haruka"
        self.assertEqual(len(sp.settle(d)), 1); self.assertIsNone(d["dialogue"][2]["speaker"])

    def test_names_in_another_language_are_the_same_people(self):
        d = answer()
        for x in d["dialogue"]:
            x["speaker"] = {"Haruka": "हारुका"}.get(x["speaker"], "नीले कोट वाला")
        self.assertEqual(sp.settle(d), [])

    def test_letters_are_never_heard_or_shown(self):
        d = answer(); d["dialogue"][1]["speaker"] = d["script"][0]["speaker"] = "A"
        self.assertEqual(sp.settle(d), [])
        self.assertEqual((d["dialogue"][1]["speaker"], d["script"][0]["speaker"]), ("Haruka", "Haruka"))

    def test_a_number_with_the_words_of_another_place_is_a_doubt(self):
        """31 Dec, real answer: the cut-out of one bubble was read for its neighbour."""
        said = {"said": {47: "Haruka, the tide", 12: "Is it broken?", 83: "I can swim."}}
        d = answer(); d["bubbles"][0]["n"], d["bubbles"][1]["n"], d["bubbles"][2]["n"] = 47, "12", 83
        notes = sp.settle(d, said)
        self.assertEqual(len(notes), 2); self.assertEqual([x["speaker"] for x in d["dialogue"]], ["the person in the blue coat", None, None])
        d = answer(); d["bubbles"][0]["n"], d["bubbles"][1]["n"], d["bubbles"][2]["n"] = 47, "83", None
        self.assertEqual(sp.settle(d, said), [])
        self.assertEqual(sp.settle(answer(), {"said": {1: "Hanuka, tne", 2: "", 3: "15 it"}}), [])  # letters read wrongly are no doubt

    def test_a_tail_into_the_edge_of_the_panel_is_a_voice_from_outside(self):
        """31 Dec, real answer: "Come in" from outside the panel was given to the girl of the panel before."""
        def one(end, line=None, person=None):
            im = Image.new("RGB", (800, 900), (225, 238, 228)); d = ImageDraw.Draw(im)
            d.rectangle([40, 40, 760, 860], outline="black", width=6)
            if person:
                d.ellipse([person[0] - 45, person[1] - 45, person[0] + 45, person[1] + 45], fill=(245, 215, 195), outline="black", width=4)
                d.rectangle([person[0] - 50, person[1] + 45, person[0] + 50, person[1] + 180], fill=(200, 40, 40), outline="black", width=4)
            d.ellipse([270, 85, 530, 255], fill="white", outline="black", width=4)
            d.polygon([(378, 240), (422, 240), end], fill="white", outline="black"); d.line([(381, 242), (419, 242)], fill="white", width=8)
            for i, w in enumerate((90, 60)):
                d.rectangle([400 - w, 146 + 34 * i, 400 + w, 160 + 34 * i], fill="black")
            return sp.sheet(im, [{"box": [310, 146, 490, 194], "text": "Come in", "kind": "dialogue"}])
        s = one((52, 420))
        self.assertEqual(s["outside"], [47]); self.assertIn("leads out of the panel", s["lines"])
        self.assertEqual(one((300, 420), person=(280, 480))["outside"], [])   # somebody is there
        self.assertEqual(one((400, 420))["outside"], [])                      # an empty place, but no edge: not certain
        d = answer(); d["bubbles"][2]["n"] = 47
        self.assertEqual(len(sp.settle(d, {"outside": [47]})), 1); self.assertIsNone(d["dialogue"][2]["speaker"])
        d = answer(); d["bubbles"][2].update(n=47, by=None); d["dialogue"][2]["speaker"] = None
        self.assertEqual(sp.settle(d, {"outside": [47]}), [])

    def test_crossing_tails_are_said_once_for_both_lines(self):
        im, places = page()
        s = sp.sheet(im, places)
        self.assertEqual(s["crossed"], [("Where is the key?", "Under the tree.")])
        # The two places are shown without words, under numbers of their own.
        self.assertEqual((s["count"], s["pairs"], s["places"]), (2, [(47, 12)], {52: 47, 64: 12}))
        self.assertIn("words of 47 are said by whoever is drawn in 52", s["places_note"])
        # Besides, not instead: an answer of 31 Dec left "places" out, and without the scene next to the words four lines went wrong.
        picture = Image.open(io.BytesIO(s["image"][0])).convert("RGB")
        self.assertEqual(picture.width, 4 * (sp.CELL + sp.GAP) + sp.GAP)  # two with words, two without
        for i, blue in enumerate((False, True, False, True)):  # 47 and 52 lead to the red coat, 12 and 64 to the blue one
            x = sp.GAP + i * (sp.CELL + sp.GAP)
            cell = list(picture.crop((x, sp.GAP + sp.HEAD, x + sp.CELL, picture.height)).getdata())
            red, dark_blue = (sum(abs(p[0] - c[0]) + abs(p[1] - c[1]) + abs(p[2] - c[2]) < 40 for p in cell) for c in ((200, 40, 40), (30, 60, 160)))
            self.assertGreater(dark_blue if blue else red, 2000, i); self.assertLess(red if blue else dark_blue, 200, i)
        for told in (ss._extra_notes([{"number": 1, "speakers": s}])[0][0],):
            self.assertTrue(told[-1].endswith(s["places_note"]))
        im, places = page(tails=(((230, 420), 0), ((570, 420), 1)))
        self.assertEqual([sp.sheet(im, places)[k] for k in ("crossed", "places", "pairs", "places_note")], [[], {}, [], ""])
        d = answer(); notes = sp.settle(d, {"crossed": [("Haruka, the tide is coming!", "Is it broken?")]})
        self.assertEqual(len(notes), 1); self.assertIn("cross here", notes[0]); self.assertIn("Is it broken?", notes[0])
        # Until 31 Dec both kept their names next to the note. A real run then told two wrong names aloud.
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [None, "Haruka", None])

    SENT = {"said": {21: "手を貸して！", 68: "わかった。"}, "crossed": [("手を貸して！", "わかった。")], "pairs": [(21, 68)], "places": {52: 68, 64: 21}}

    def crossing(self, told, places=({"n": 52, "who": "A"}, {"n": "64", "who": "C"}), a="नारंगी टोपी वाला व्यक्ति", c="काले बालों वाला व्यक्ति", script=()):
        """Real answers of 31 Dec: both lines given to whoever stands below the bubble - 17 answers of 17, two models."""
        return {"people": [{"id": "A", "look": a}, {"id": "C", "look": c}], "who": {"A": a, "C": c}, "places": list(places), "called": [],
                "bubbles": [{"n": 21, "line": "手を貸して！", "there": a, "by": "A"}, {"n": 68, "line": "わかった。", "there": c, "by": "C"}],
                "narration": told, "script": list(script),
                "dialogue": [{"speaker": "A", "text": "手を貸して！", "translation": "मेरा हाथ पकड़ो!", "type": "spoken"},
                             {"speaker": "C", "text": "わかった。", "translation": "ठीक है।", "type": "spoken"}]}

    def test_who_is_drawn_in_the_place_says_the_line_of_a_crossing_tail(self):
        a, c = "नारंगी टोपी वाला व्यक्ति", "काले बालों वाला व्यक्ति"
        d = self.crossing(f'हवा तेज़ है। {a} कहता है, "मेरा हाथ पकड़ो!" {c} कहता है, "ठीक है।" {a} हँसता है।', script=[
            {"speaker": None, "text": f"{a} कहता है,"}, {"speaker": "A", "text": "मेरा हाथ पकड़ो!"}, {"speaker": "C", "text": "ठीक है।"}])
        self.assertEqual(sp.settle(d, self.SENT, "hi"), [])  # certain now: no note
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [c, a])
        self.assertEqual(d["narration"], f'हवा तेज़ है। {c} कहता है, "मेरा हाथ पकड़ो!" {a} कहता है, "ठीक है।" {a} हँसता है।')
        self.assertEqual([(p["speaker"], p["text"]) for p in d["script"]], [(None, f"{c} कहता है,"), (c, "मेरा हाथ पकड़ो!"), (a, "ठीक है।")])
        # English, the words behind the line, and "द person" for "the person"
        x, y = "the person in the orange hat", "the person with dark hair"
        d = self.crossing('The person in the orange hat asks, "मेरा हाथ पकड़ो!" "ठीक है।" says the person with dark hair.', a=x, c=y)
        self.assertEqual(sp.settle(d, self.SENT, "en"), [])
        self.assertEqual(d["narration"], 'The person with dark hair asks, "मेरा हाथ पकड़ो!" "ठीक है।" says the person in the orange hat.')
        d = self.crossing('द person in the orange hat कहता है, "मेरा हाथ पकड़ो!" द person with dark hair कहता है, "ठीक है।"', a=x, c=y)
        self.assertEqual(sp.settle(d, self.SENT, "hi"), []); self.assertTrue(d["narration"].startswith(y))

    def test_a_tail_that_leads_under_another_bubble_is_shown_without_words_too(self):
        im, places = page(tails=(((640, 420), 0), ((680, 420), 1)))  # both lines are said by the person on the right
        s = sp.sheet(im, places)
        self.assertEqual((s["crossed"], s["pairs"], s["places"]), ([], [], {52: 47}))
        # The real mistake (two people drawn alike): the first line went to whoever stands below its bubble, without a note.
        a, c = "the person with round eyes", "the person with a yellow collar"
        for who, told, notes in (("C", c, 0), ("A", a, 0), (None, a, 0)):
            d = {"people": [{"id": "A", "look": a}, {"id": "C", "look": c}], "who": {"A": a, "C": c}, "called": [], "places": [{"n": 52, "who": who}],
                 "bubbles": [{"n": 47, "line": "Where is the key?", "there": a, "by": "A"}, {"n": 12, "line": "Under the tree.", "there": c, "by": "C"}],
                 "narration": f'The person with round eyes asks, "Where is the key?" {c} says, "Under the tree."',
                 "dialogue": [{"speaker": "A", "text": "Where is the key?"}, {"speaker": "C", "text": "Under the tree."}]}
            self.assertEqual(len(sp.settle(d, s, "en")), notes)
            self.assertEqual([x["speaker"] for x in d["dialogue"]], [told, c])
            self.assertTrue(d["narration"].startswith(told[:1].upper() + told[1:] + " asks"), d["narration"])

    def test_one_person_for_two_people_is_not_believed(self):
        """A real answer of 31 Dec: one person seen where two stood, "हरुका" for every line, also for ハルカ、潮が来る！"""
        im, places = page(tails=((LEFT, 0), (RIGHT, 1)))
        s = sp.sheet(im, [{**p, "panel": 0} for p in places])
        self.assertEqual(s["two"], [(47, 12)]); self.assertIn("two different people: 47 and 12", s["places_note"])
        self.assertEqual(sp.sheet(im, [{**places[0], "panel": 0}, {**places[1], "panel": 1}])["two"], [])  # two panels: may be one person
        close = page(tails=(((330, 420), 0), ((400, 420), 1)))
        self.assertEqual(sp.sheet(close[0], [{**p, "panel": 0} for p in close[1]])["two"], [])
        look = "गहरी टोपी वाला व्यक्ति"
        d = {"people": [{"id": "A", "look": look, "said": look}], "who": {"A": "हरुका"},
             "called": [{"line": "ハルカ丶潮が来る！", "said_by": "A", "name": "ハルカ", "how": "calls", "is": "A"}],
             "bubbles": [{"n": "47", "line": "ハルカ丶潮が来る！", "there": look, "by": "A"}, {"n": "12", "line": "私は泳げる。", "there": look, "by": "A"},
                         {"n": "83", "line": "でも荷物が重い。", "there": look, "by": "A"}],
             "narration": 'हरुका कहती है, "हरुका, ज्वार आ रहा है!" हरुका कहती है, "मैं तैर सकती हूँ।" हरुका कहती है, "सामान भारी है।"',
             "dialogue": [{"speaker": "हरुका", "text": "ハルカ丶潮が来る！", "translation": "हरुका, ज्वार आ रहा है!"}, {"speaker": "हरुका", "text": "私は泳げる。", "translation": "मैं तैर सकती हूँ।"},
                          {"speaker": "हरुका", "text": "でも荷物が重い。", "translation": "सामान भारी है।"}]}
        alone, next_page, other = (json.loads(json.dumps(d)) for _ in range(3))
        self.assertEqual(len(sp.settle(d, s, "hi")), 1)
        # Another page of the same answer, where a short tail proves nothing: the same "one person" is not believed either.
        self.assertEqual(d["one_for_two"], look)
        self.assertEqual(len(sp.settle(next_page, {**s, "two": [], "one_for_two": look}, "hi")), 1)
        self.assertEqual([x["speaker"] for x in next_page["dialogue"]], [None] * 3)
        sp.settle(other, {**s, "two": [], "one_for_two": "नीले कोट वाला व्यक्ति"}, "hi"); self.assertNotIn(None, [x["speaker"] for x in other["dialogue"]])
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [None] * 3)
        self.assertEqual(d["narration"], 'कोई कहती है, "हरुका, ज्वार आ रहा है!" कोई कहती है, "मैं तैर सकती हूँ।" कोई कहती है, "सामान भारी है।"')
        # Without the picture's help: the name still goes off the one who calls it, in another script too.
        sp.settle(alone, None, "hi")
        self.assertEqual({x["speaker"] for x in alone["dialogue"]}, {look}); self.assertIn('"हरुका, ज्वार आ रहा है!"', alone["narration"])

    def test_a_right_answer_about_crossing_tails_is_left_as_it_is(self):
        d = self.crossing("x", places=({"n": 52, "who": "C"}, {"n": 64, "who": "A"})); told = d["narration"]
        self.assertEqual(sp.settle(d, self.SENT, "hi"), []); self.assertEqual(d["narration"], told)
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [d["who"]["A"], d["who"]["C"]])

    def test_places_that_were_not_seen_clearly_change_nothing_and_are_said(self):
        for places in ((), ({"n": 52, "who": "A"},), ({"n": 52, "who": "A"}, {"n": 64, "who": "A"}), ({"n": 52, "who": None}, {"n": 64, "who": "C"}), ({"n": 52, "who": "Z"}, None, {"n": "x"})):
            d = self.crossing("x", places=places); notes = sp.settle(d, self.SENT, "hi")
            self.assertEqual(len(notes), 1); self.assertIn("cross here", notes[0])

    def test_what_cannot_be_put_right_is_told_without_a_name(self):
        a, c = "नारंगी टोपी वाला व्यक्ति", "काले बालों वाली लड़की"
        d = self.crossing(f'{a} कहता है, "मेरा हाथ पकड़ो!" {c} कहती है, "ठीक है।"', c=c)  # "कहता" does not fit her
        self.assertEqual(sp.settle(d, self.SENT, "hi"), [])
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [c, a]); self.assertEqual(d["narration"], 'कोई कहता है, "मेरा हाथ पकड़ो!" कोई कहती है, "ठीक है।"')
        d = self.crossing(f'दोनों बात करते हैं। {a} कहता है, "मेरा हाथ पकड़ो!"')                    # one line is not told at all
        self.assertEqual(len(sp.settle(d, self.SENT, "hi")), 2)
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [None, None]); self.assertEqual(d["narration"], 'दोनों बात करते हैं। कोई कहता है, "मेरा हाथ पकड़ो!"')

    def test_an_uncertain_speaker_is_not_told_as_a_fact(self):
        d = answer(narration='Haruka says, "I can swim." The person in the blue coat asks, "Is it broken?"'); d["bubbles"][2]["by"] = None
        self.assertEqual(len(sp.settle(d)), 1); self.assertEqual(d["narration"], 'Haruka says, "I can swim." Someone asks, "Is it broken?"')

    # A real answer of 31 Dec (own drawn page): the boy says "Haruka, the tide is coming!" and was named Haruka.
    MIXED = {"people": [{"id": "A", "look": "person with a square hat"}, {"id": "B", "look": "person with a rounded hat"}],
             "bubbles": [{"n": 47, "line": "ハルカ丶潮が来る！", "there": "square hat", "by": "A"}, {"n": 12, "line": "私は泳げる。", "there": "rounded hat", "by": "B"}],
             "called": [{"line": "ハルカ丶潮が来る！", "name": "Haruka", "is": "A"}], "who": {"A": "Haruka", "B": "गोल टोपी वाला व्यक्ति"},
             "narration": 'Haruka कहता है, "Haruka, ज्वार आ रहा है!" गोल टोपी वाला व्यक्ति जवाब देता है, "मैं तैर सकता हूँ।"',
             "script": [{"speaker": "Haruka", "text": 'Haruka कहता है, "Haruka, ज्वार आ रहा है!"'}, {"speaker": "गोल टोपी वाला व्यक्ति", "text": 'गोल टोपी वाला व्यक्ति जवाब देता है, "मैं तैर सकता हूँ।"'}],
             "dialogue": [{"speaker": "Haruka", "text": "ハルカ、潮が来る！", "translation": "Haruka, ज्वार आ रहा है!", "type": "spoken"},
                          {"speaker": "गोल टोपी वाला व्यक्ति", "text": "私は泳げる。", "translation": "मैं तैर सकता हूँ।", "type": "spoken"}],
             "cast": [{"who": "Haruka", "gender": "male"}], "summary": "Haruka चेतावनी देता है।"}
    SAID = ("चौकोर टोपी वाला व्यक्ति", "गोल टोपी वाला व्यक्ति")

    def mixed(self, said=SAID, **over):
        d = json.loads(json.dumps({**self.MIXED, **over}))
        for person, words in zip(d["people"], said):
            person["said"] = words
        return d

    def test_a_name_on_the_one_who_calls_it_is_put_right_without_another_request(self):
        d = self.mixed()
        self.assertEqual(sp.settle(d, None, "hi"), [])  # who says what was right: no warning
        self.assertEqual(d["narration"], 'चौकोर टोपी वाला व्यक्ति कहता है, "Haruka, ज्वार आ रहा है!" गोल टोपी वाला व्यक्ति जवाब देता है, "मैं तैर सकता हूँ।"')
        self.assertEqual([x["speaker"] for x in d["dialogue"]], list(self.SAID)); self.assertEqual([x["speaker"] for x in d["script"]], list(self.SAID))
        self.assertTrue(d["script"][0]["text"].startswith("चौकोर टोपी वाला व्यक्ति कहता है, \"Haruka, "))
        self.assertEqual(d["summary"], "चौकोर टोपी वाला व्यक्ति चेतावनी देता है।")
        self.assertEqual({c["who"]: c["look"] for c in d["cast"]}, {self.SAID[0]: "person with a square hat", self.SAID[1]: "person with a rounded hat"})

    def test_the_one_who_is_called_gets_the_name_when_the_answer_says_who(self):
        """The second kind of real answer: "called" was right (B), "who" was not."""
        d = self.mixed(called=[{"line": "ハルカ丶潮が来る！", "said_by": "A", "name": "Haruka", "how": "calls", "is": "B"}])
        self.assertEqual(sp.settle(d, None, "hi"), [])
        self.assertEqual([x["speaker"] for x in d["dialogue"]], [self.SAID[0], "Haruka"])
        self.assertIn('Haruka जवाब देता है, "मैं तैर', d["narration"]); self.assertTrue(d["narration"].startswith(self.SAID[0] + " कहता है"))
        self.assertEqual(d["who"], {"A": self.SAID[0], "B": "Haruka"})
        d = self.mixed(called=d["called"], who={"A": "Haruka", "B": "Kenta"})  # B has a name of their own: nothing is guessed
        d["dialogue"][1]["speaker"] = "Kenta"
        sp.settle(d, None, "hi"); self.assertEqual([x["speaker"] for x in d["dialogue"]], [self.SAID[0], "Kenta"])

    def test_described_by_the_wrong_name_the_look_is_used(self):
        """31 Dec, real answer: "said" was "Haruka" for the one who calls Haruka."""
        def walk(second, lang="hi"):
            asked, first = [], self.mixed(("Haruka", self.SAID[1]))

            def gemini(**k):
                asked.append(k)
                if len(asked) == 1:
                    return first
                rows = [json.loads(x) for x in k["prompt"].splitlines() if x.startswith('{"n"')]
                self.assertEqual([r["text"] for r in rows if r["do"] == "translate"], ["the person with a square hat"])
                return {"lines": [{"n": r["n"], "text": second} for r in rows if r["do"] == "translate"]} if second else {"error": "service_unavailable"}
            with mock.patch.object(ss, "_gemini_generate_json", side_effect=gemini), mock.patch.object(ss, "_check_consent", return_value=True), \
                    mock.patch.object(ss.settings_service.get(), "gemini_api_key", "stand-in"), mock.patch.object(ss, "GEMINI_AVAILABLE", True):
                return ss._gemini_narrate_page("m", 1, "", lang=lang, image_override=(b"x", "image/jpeg")), asked
        r, asked = walk(self.SAID[0])
        self.assertEqual(len(asked), 2); self.assertNotIn("images", asked[1])  # a small request of text
        self.assertEqual([d["speaker"] for d in r["dialogue"]], list(self.SAID)); self.assertTrue(r["narration"].startswith(self.SAID[0] + " कहता है"))
        self.assertNotIn("speaker_warnings", r)
        for bad in (None, "the person with a square hat"):  # no translation: nobody is named, and it is said
            r, _asked = walk(bad)
            self.assertIsNone(r["dialogue"][0]["speaker"]); self.assertTrue(r["narration"].startswith("कोई कहता है")); self.assertEqual(len(r["speaker_warnings"]), 1)

    def test_without_a_usable_description_nobody_is_named(self):
        for said in ((), ("", "x"), ("Haruka", ""), (self.SAID[1], self.SAID[1])):
            with self.subTest(said):
                r = ss._finish_page_reply(self.mixed(said), manga_id="m", page_number=1, lang="hi", raw_ocr_text="", ocr_text="", ocr_withheld=False)
                self.assertIsNone(r["dialogue"][0]["speaker"])
                self.assertEqual(sum("calls that very person" in w for w in ss.quality_fields(r)["warnings"]), 1)
                self.assertEqual([d["text"] for d in r["dialogue"]], [d["text"] for d in self.MIXED["dialogue"]])
                self.assertNotIn("Haruka", [c.get("who") for c in r["cast"]])
                self.assertEqual(r["narration"], 'कोई कहता है, "Haruka, ज्वार आ रहा है!" गोल टोपी वाला व्यक्ति जवाब देता है, "मैं तैर सकता हूँ।"')
                self.assertNotIn("Haruka कहता", json.dumps(r["script"], ensure_ascii=False)); self.assertEqual(r["summary"], "कोई चेतावनी देता है।")

    def test_only_the_narrators_words_lose_a_name(self):
        f = lambda t, *said: sp._not_by_name(t, ["Haruka", "हरुका"], list(said), "someone")  # noqa: E731, SLF001
        self.assertEqual(f('Haruka says, "Haruka is here." Then “Haruka!”'), 'Someone says, "Haruka is here." Then “Haruka!”')
        self.assertEqual(f("Haruka, run! Haruka says.", "Haruka, run!"), "Haruka, run! someone says.")
        self.assertEqual(f("हरुका कहता है। Harukako waits."), "someone कहता है। Harukako waits.".replace("someone", "Someone", 1))

    def test_the_next_page_is_told_what_each_person_looks_like(self):
        """31 Dec, real answers: page 2 was told "Haruka" without a look, and gave the name to the boy."""
        from backend import character_memory as cm
        r = ss._finish_page_reply(answer(cast=[{"who": "Haruka", "gender": "unknown"}]), manga_id="m", page_number=1, lang="en",
                                  raw_ocr_text="", ocr_text="", ocr_withheld=False)
        notes = "\n".join(cm.gender_lines(cm.gender_facts(cm.cast_from_items([{"page_number": 1, "cast": r["cast"]}]))))
        self.assertRegex(notes, "- Haruka: .*looks like: red coat"); self.assertRegex(notes, "blue coat: .*looks like: blue coat")
        d = answer(called=[{"line": "Haruka, the tide", "name": "Haruka", "is": "B"}], who={"A": "the person in the red coat", "B": "Haruka"})
        for x in (0, 2):
            d["dialogue"][x]["speaker"] = "Haruka"
        sp.settle(d); self.assertNotIn("Haruka", [c["who"] for c in d["cast"]])  # a doubtful name is not handed on

    def test_looks_are_asked_for_in_the_language_of_the_story(self):
        """31 Dec, installed app: "look ... plain English" made a small model go on in English, and every page cost a second request."""
        for lang, label in (("hi", "Hindi"), ("hinglish", "Hindi"), ("en", "English"), ("ja", "Japanese"), ("ko", "Korean"), ("es", "Spanish")):
            told = ss._instruction(lang)
            self.assertRegex(told, rf'"look": "[^"]*in {label}", "said": "[^"]*in {label}"'); self.assertNotIn("in the narration's language", told)
        self.assertIn('("चपटी टोपी वाला व्यक्ति", never', ss._instruction("hi")); self.assertNotIn("चपटी", ss._instruction("ja"))
        self.assertIn('"look"', ss._language_reminder("hi"))
        d = answer(called=[{"line": "Haruka, the tide", "said_by": "B", "name": "Haruka", "how": "calls", "is": "A"}], who={"A": "Haruka", "B": "Haruka"})
        d["people"][1].update(look="लाल कोट वाला व्यक्ति, काले बाल", said="Haruka")
        sp.look_for_name(d)
        self.assertEqual(d["people"][1]["said"], "लाल कोट वाला व्यक्ति"); self.assertNotIn("said_from_look", d["people"][1])

    def test_a_sentence_right_behind_a_quotation_is_set_apart(self):
        d = answer(); d["narration"] = 'She says, "Wait."Then he asks, "Why?"He runs.'
        r = ss._finish_page_reply(d, manga_id="m", page_number=1, lang="en", raw_ocr_text="", ocr_text="", ocr_withheld=False)
        self.assertEqual(r["narration"], 'She says, "Wait." Then he asks, "Why?" He runs.')

    def test_two_people_with_one_name_are_reported(self):
        self.assertTrue(any("same name" in n for n in sp.settle(answer(who={"A": "Haruka", "B": "Haruka"}))))

    def test_an_answer_without_the_working_out_is_left_alone(self):
        for over in ({"bubbles": []}, {"bubbles": "x", "who": 3}, {"bubbles": [None, {"n": 1}], "called": [1]}):
            d = answer(**over); before = json.dumps(d["dialogue"])
            self.assertEqual(sp.settle(d), []); self.assertEqual(json.dumps(d["dialogue"]), before)

    def test_the_warning_reaches_the_reader_and_the_listener_hears_no_wrong_name(self):
        d = answer(); d["dialogue"][2]["speaker"] = d["script"][1]["speaker"] = "Haruka"
        r = ss._finish_page_reply(d, manga_id="m", page_number=1, lang="en", raw_ocr_text="", ocr_text="", ocr_withheld=False)
        shown = ss.quality_fields(r)["warnings"]
        self.assertEqual(sum("Speaker not certain" in w for w in shown), 1, shown)
        self.assertEqual(ss.quality_fields(ss._finish_page_reply(answer(), manga_id="m", page_number=1, lang="en", raw_ocr_text="",
                         ocr_text="", ocr_withheld=False)).get("speaker_warnings"), None)


class Requests(unittest.TestCase):
    def test_a_group_carries_each_pictures_cut_outs_after_the_pictures(self):
        im, places = page()
        s = sp.sheet(im, places)
        got = {}

        def fake(**k):
            got.update(k)
            return {"error": "stopped"}

        with mock.patch.object(ss, "_gemini_generate_json", side_effect=fake), mock.patch.object(ss, "_gemini_generate_json_stream", side_effect=fake, create=True):
            notes, extra = ss._extra_notes([{"image": (b"1", "image/jpeg"), "speakers": s}, {"image": (b"2", "image/jpeg")}])
        self.assertEqual(extra, [s["image"]])
        self.assertIn("Image 3 is not a page", notes[0][0])

    def test_a_prepared_picture_brings_its_cut_outs(self):
        im, places = page()
        u = preparation.Unit(id="x", number=1, image=(b"", "image/png"), ocr_text="", open=lambda: im, save=lambda *a: None,
                             free=lambda: None, places=places)
        self.assertEqual(preparation._speakers(u)["count"], 2)
        broken = preparation.Unit(id="x", number=1, image=(b"", "image/png"), ocr_text="", open=lambda: 1 / 0, save=lambda *a: None, free=lambda: None)
        self.assertIsNone(preparation._speakers(broken))

    def test_the_order_of_the_working_out(self):
        p = ss._NARRATION_PROMPT
        at = [p.index(k) for k in ('"people":', '"bubbles":', '"called":', '"who": {{"A"' if '"who": {{"A"' in p else '"who": {"A"', '"narration":')]
        self.assertEqual(at, sorted(at))


if __name__ == "__main__":
    unittest.main()
