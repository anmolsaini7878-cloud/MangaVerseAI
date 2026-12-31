"""Faces, feelings and motives are told only when the picture shows them (24 Dec).

``RealAnswers`` uses the saved real Gemini answers and the original pictures 21-28
in backups/ (never sent anywhere); it is skipped where they are not present."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import copy
import hashlib
import io
import json
import re
import unittest
from pathlib import Path
from unittest import mock

from backend import story_service as ss, visual_claims as vc

BACKUPS = Path(_testenv.OWNER_ROOT) / "backups"
EIGHT, FOUR = BACKUPS / "experiment_20261224_round30b_8", BACKUPS / "experiment_20261224_round30"
TRUTH = _testenv.private_json("visual_truth_21_28.json")


def entry(before, line="चलो।", after="", *, face="plain", body="stands", text="LET'S GO.", kind="spoken", lang="hi", seen=True):
    parts = [{"speaker": None, "text": before, "kind": "narration", "tone": "neutral"}]
    if line:
        parts.append({"speaker": "A", "text": line, "kind": "dialogue", "tone": "neutral"})
    if after:
        parts.append({"speaker": None, "text": after, "kind": "narration", "tone": "neutral"})
    d = {"narration": before + (f'"{line}"' if line else "") + after, "script": parts,
         "dialogue": [{"speaker": "A", "text": text, "translation": line, "type": kind}] if line else []}
    if seen:
        d["seen"] = [{"who": "A", "face": face, "body": body}]
    vc.check(d, lang)
    return d


class Rules(unittest.TestCase):
    def told(self, *a, **k):
        d = entry(*a, **k)
        for p in d["script"]:  # what is heard and what is shown stay the same words
            self.assertIn(p["text"].strip(), d["narration"])
        return d["script"][0]["text"].strip()

    def test_a_smile_needs_a_smile(self):
        self.assertEqual(self.told("वो चेहरे पर एक बेपरवाह मुस्कान के साथ जोड़ता है, ", face="mouth wide open, speaking"), "वो जोड़ता है,")
        self.assertIn("मुस्कान", self.told("वो चेहरे पर एक मुस्कान के साथ जोड़ता है, ", face="one corner of the mouth up, smirking"))
        self.assertEqual(self.told("He adds with a careless smile, ", lang="en", face="mouth open"), "He adds,")

    def test_no_smile_is_not_a_smile(self):
        self.assertNotIn("मुस्कुराते", self.told("वो मुस्कुराते हुए कहता है, ", face="not smiling, mouth closed"))

    def test_nobody_can_see_a_motive(self):
        self.assertEqual(self.told("वो खड़ा रहता है, जैसे उसे पहले से अंदाज़ा था।", ""), "वो खड़ा रहता है।")
        self.assertEqual(self.told("He stands there, as if he had expected it.", "", lang="en"), "He stands there.")
        self.assertIn("जैसे ही", self.told("जैसे ही वो मुड़ता है, उसे दरवाज़ा दिखता है। ", ""))

    def test_what_is_drawn_stays(self):
        for text, face in (("वो गुस्से में कहता है, ", "brows drawn together, teeth showing"), ("वो हैरान होकर देखता है, ", "eyes wide open"),
                           ("उसकी आँखों में आँसू हैं, वो कहता है, ", "tears on the cheeks"), ("वो शांत खड़ा रहता है और कहता है, ", "mouth closed, relaxed")):
            self.assertEqual(self.told(text, face=face), text.strip())

    def test_a_feeling_the_page_puts_into_words_stays(self):
        t = "वो राहत के साथ बैठ जाता है और सोचता है, "
        self.assertEqual(self.told(t, "मुझे बहुत राहत मिली।", text="WHAT A RELIEF.", kind="thought"), t.strip())
        self.assertNotIn("राहत", self.told(t, "मुझे बहुत राहत मिली।", text="WHAT A RELIEF.", kind="spoken"))

    def test_sentences_stay_whole(self):
        self.assertEqual(self.told("वो हाथ थामे रहता है और शांति से कहता है, ", face="mouth open"), "वो हाथ थामे रहता है और कहता है,")
        self.assertEqual(self.told("उसका चेहरा डर और हैरानी से भर जाता है। वो गिरता है। ", "", face="eyes wide"), "उसका चेहरा हैरानी से भर जाता है। वो गिरता है।")
        self.assertEqual(self.told("एक चालाक मुस्कान के साथ वो आदमी सामने आता है।", ""), "वो आदमी सामने आता है।")
        self.assertEqual(self.told("वो शांत चेहरे से एक तरफ देखता है।", "", face="eyes narrowed"), "वो एक तरफ देखता है।")

    def test_ordinary_words_are_not_feelings(self):
        for t in ("उसका pendant जलने लगता है।", "एक ख़ौफ़नाक राक्षस सामने आता है।", "ड्रामा शुरू होता है।"):
            self.assertEqual(self.told(t, ""), t)

    def test_a_quoted_line_is_never_touched(self):
        d = entry("वो कहता है, ", "मैं डर गया, पर मुस्कुराते हुए चला।", text="I WAS SCARED")
        self.assertEqual(d["script"][1]["text"], "मैं डर गया, पर मुस्कुराते हुए चला।")

    def test_what_cannot_be_cut_is_marked(self):
        d = entry("उसकी मुस्कान पूरे कमरे को रोशन कर देती है और सब उसे देखते हैं।", "", face="mouth closed")
        self.assertIn("मुस्कान", d["narration"])
        self.assertIn("Not confirmed", vc.message(d["visual_check"]))

    def test_without_notes_only_what_no_picture_shows_is_cut(self):
        self.assertEqual(self.told("वो संतोष से सोचता है, ", seen=False), "वो सोचता है,")
        d = entry("वो गुस्से में मुस्कुराते हुए कहता है, ", seen=False)
        self.assertEqual(d["visual_check"]["unconfirmed"], ["मुस्कुराते"])

    def test_the_voice_does_not_smile_either(self):
        d = {"narration": '"चलो।"', "script": [{"speaker": "A", "text": "चलो।", "kind": "dialogue", "tone": "playful"}], "dialogue": [],
             "seen": [{"who": "A", "face": "brows lowered", "body": ""}]}
        vc.check(d, "hi")
        self.assertEqual(d["script"][0]["tone"], "neutral")

    def test_other_languages_are_left_alone(self):
        d = {"narration": "彼は笑う。", "script": [{"speaker": None, "text": "彼は笑う。"}], "seen": [{"face": "mouth closed"}]}
        self.assertEqual(vc.check(d, "ja"), {"removed": [], "unconfirmed": []})


class Instructions(unittest.TestCase):
    def prompt(self):
        sent = {}

        def fake(**k):
            sent.update(k)
            return {"error": "stop"}
        st = mock.Mock(gemini_api_key="x", gemini_model="m")
        with mock.patch.object(ss, "_gemini_generate_json", side_effect=fake), mock.patch.object(ss.settings_service, "get", return_value=st), \
                mock.patch.object(ss, "_check_consent", return_value=True), mock.patch.object(ss, "GEMINI_AVAILABLE", True):
            ss._gemini_narrate_group([{"number": n, "image": (b"x", "image/jpeg"), "ocr_text": ""} for n in (1, 2)], lang="hi", story_so_far="He smirks.")
        return sent["prompt"]

    def test_nothing_asks_for_a_feeling_any_more(self):
        p = " ".join(self.prompt().split())
        for old in ("say how they are said", "shows how they feel", "their expressions and actions", "वो बिल्कुल shock में था"):
            self.assertNotIn(old, p)
        for new in ('"seen" before you write', "never carry one over to this part", "never guess the part that is missing", "two to four sentences"):
            self.assertIn(new, p)

    def test_notes_come_before_the_story(self):
        p = self.prompt()
        self.assertLess(p.index('"seen": ['), p.index('"narration": "natural'))


@unittest.skipUnless((EIGHT / "real_result.json").is_file() and (FOUR / "real_result.json").is_file(), "the saved real answers are not here")
class RealAnswers(unittest.TestCase):
    """The notes (tests/fixtures) were written by looking at the original pictures: this proves
    the comparison, NOT that Gemini itself writes honest notes."""

    def saved(self, where):
        return json.loads((where / "real_result.json").read_text(encoding="utf-8"))

    def checked(self, where):
        for bid, d in self.saved(where)["saved"].items():
            e = copy.deepcopy(d)
            e["seen"] = TRUTH[bid[-2:]]
            vc.check(e, "hi")
            yield bid[-2:], d, e

    def test_the_three_reported_faults_are_gone(self):
        after = {n: e["narration"] for n, _d, e in self.checked(EIGHT)}
        self.assertNotIn("मुस्कान", after["24"])
        self.assertIn("वो जोड़ता है, \"यह सच ही", after["24"])
        self.assertNotIn("संतोष", after["22"])
        self.assertNotIn("अंदाज़ा", after["25"])
        self.assertTrue(after["25"].endswith("साया छाया हुआ है।"))

    def test_no_claim_without_proof_is_left(self):
        for where in (EIGHT, FOUR):
            for n, _d, e in self.checked(where):
                self.assertEqual((e.get("visual_check") or {}).get("unconfirmed", []), [], n)

    def test_lines_speakers_order_and_effects_are_untouched(self):
        for where in (EIGHT, FOUR):
            for n, d, e in self.checked(where):
                self.assertEqual(e["dialogue"], d["dialogue"], n)
                said = lambda x: [(p["speaker"], p["text"]) for p in x["script"] if p.get("speaker")]  # noqa: E731
                self.assertEqual(said(e), said(d), n)
                self.assertEqual(re.findall(r'"([^"]*)"', e["narration"]), re.findall(r'"([^"]*)"', d["narration"]), n)

    def test_descriptions_stay_full(self):
        from backend.preparation import THIN_WORDS, described
        for where in (EIGHT, FOUR):
            rows = [(described(d), described(e)) for _n, d, e in self.checked(where)]
            self.assertGreaterEqual(sum(b for _a, b in rows), 0.88 * sum(a for a, _b in rows))
            self.assertGreater(sum(b for _a, b in rows) / 8, THIN_WORDS)

    def test_whole_path_with_the_original_pictures(self):
        """Original pictures in, the real answer (with notes) back through the app's own parser and checks."""
        raw = json.loads(self.saved(EIGHT)["requests"][0]["raw"])
        for e in raw["pictures"]:
            e["seen"] = TRUTH[str(20 + e["picture"])]
        images = [(EIGHT / f"real_request1_image{i}.jpg").read_bytes() for i in range(1, 9)]
        from PIL import Image
        self.assertEqual({Image.open(io.BytesIO(x)).size for x in images}, {(900, 1280)})
        self.assertEqual(len({hashlib.sha256(x).hexdigest() for x in images}), 8)
        got = {}

        def fake(**k):
            got.update(k)
            return {**raw, "_model": "saved"}
        st = mock.Mock(gemini_api_key="x", gemini_model="m")
        with mock.patch.object(ss, "_gemini_generate_json", side_effect=fake), mock.patch.object(ss.settings_service, "get", return_value=st), \
                mock.patch.object(ss, "_check_consent", return_value=True), mock.patch.object(ss, "GEMINI_AVAILABLE", True):
            res = ss._gemini_narrate_group([{"number": 20 + i, "image": (x, "image/jpeg"), "ocr_text": ""} for i, x in enumerate(images, 1)], lang="hi")
        self.assertEqual([x[0] for x in got["images"]], images)
        parts = res["pictures"]
        self.assertFalse([p for p in parts if "error" in p])
        self.assertNotIn("मुस्कान", parts[3]["narration"])
        self.assertEqual(sum("तूने क्या कहा" in p["narration"] for p in parts), 1)
        self.assertEqual([p["tone"] for p in parts[3]["script"] if p["speaker"] == "protagonist"], ["neutral", "neutral"])
        self.assertEqual(ss.quality_fields(parts[3])["visual_check"]["removed"], ["मुस्कान"])


if __name__ == "__main__":
    unittest.main()
