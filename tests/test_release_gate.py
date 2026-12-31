"""The narration release gate (25 Dec), part 1: real saved answers.

The fixture holds what Gemini really answered on 24 Dec for the same pictures in
four rounds (21-28 four times, 68-75 once), as it arrived. Every answer goes
through the checks of today; nothing is sent anywhere.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import copy
import json
import re
import subprocess
import unittest
from pathlib import Path

from backend import narration_checks as nc, story_service as ss, visual_claims as vc
from backend.preparation import described

ROOT = Path(__file__).resolve().parents[1]
REAL = _testenv.private_json("real_answers_20261224.json")
ROUNDS = ("round30", "round30b", "round31", "round32")


def finished(answer, number=1):
    e = copy.deepcopy(answer)
    e.pop("picture", None)
    return ss._finish_page_reply(e, manga_id="x", page_number=int(number), lang="hi", raw_ocr_text="", ocr_text="", ocr_withheld=False)


def raw_text(answer):
    return str(answer.get("narration") or " ".join(p["text"] for p in answer["script"]))


def spoken(texts, voice="hi"):
    """What the voice receives (the function every reader uses)."""
    js = ("import('./src/lib/speechHints.ts').then(m=>{let s='';process.stdin.on('data',c=>s+=c).on('end',()=>{const [v,t]=JSON.parse(s);"
          "console.log(JSON.stringify(t.map(x=>m.prepareSpeech(x,v,[]))))})})")
    r = subprocess.run(["node", "--no-warnings", "-e", js], input=json.dumps([voice, texts]), cwd=ROOT / "frontend", capture_output=True, text=True, encoding="utf-8", check=True)
    return json.loads(r.stdout)


def twice(text):
    """Nouns that stand side by side in both scripts."""
    w = re.findall(r"[\u0900-\u097f]+|[A-Za-z]+", text)
    near = [(a, b) for i, a in enumerate(w) for b in w[i + 1:i + 3] if re.search(rf"{a}\s+(?:(?:के|की|का|को|ने|से|में|पर)\s+)?\(?{b}", text)]
    return [x for x in near if nc.same_noun(*x) and len(nc._skeleton(x[0])) > 2]


class RealAnswers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.done = [(r, k, a, finished(a, k)) for r in ROUNDS for k, a in REAL[r].items()]

    def test_all_are_accepted_and_every_line_is_told_exactly_once_in_order(self):
        self.assertEqual(len(self.done), 40)
        for r, k, a, n in self.done:
            self.assertFalse(n.get("error"), (r, k, n))
            at = 0
            text = re.sub(r"\s+", " ", n["narration"])
            for p in n["script"]:
                if p.get("speaker"):
                    line = " ".join(p["text"].split()).strip(' "')
                    self.assertGreaterEqual(text.count(line), 1, (r, k, line))
                    here = text.find(line, at)
                    self.assertGreaterEqual(here, 0, (r, k, "order", line))
                    at = here + len(line)
            said = lambda e: [(p.get("speaker"), p["text"].strip()) for p in e["script"] if p.get("speaker")]  # noqa: E731
            self.assertEqual(said(a), said(n), (r, k, "speakers and lines are never changed by the checks"))
            lines = [x for x in said(n) if len(x[1]) > 6]
            self.assertEqual(len(lines), len(set(lines)), (r, k, "a line twice"))

    def test_shown_text_and_heard_text_stay_the_same(self):
        flat = lambda t: re.sub(r"[^\w\u0900-\u0963]+", "", t)  # noqa: E731
        for r, k, _a, n in self.done:
            self.assertEqual(flat(n["narration"]), flat("".join(p["text"] for p in n["script"])), (r, k))

    def test_no_claim_is_left_that_the_notes_do_not_support(self):
        for r, k, _a, n in self.done:
            if r in ("round31", "round32"):  # answers that carry notes
                self.assertEqual((n.get("visual_check") or {}).get("unconfirmed", []), [], (r, k))

    def test_a_second_check_changes_nothing(self):
        for r, k, _a, n in self.done:
            again = copy.deepcopy(n)
            vc.check(again, "hi")
            nc.name_the_thinker(again, "hi")
            self.assertEqual(again["narration"], n["narration"], (r, k))

    def test_not_shorter(self):
        for r in ROUNDS:
            a = sum(described({**x, "narration": raw_text(x)}) for rr, _k, x, _n in self.done if rr == r)
            b = sum(described(n) for rr, _k, _x, n in self.done if rr == r)
            self.assertGreater(b, 0.95 * a, (r, a, b))

    def test_nobody_is_named_twice_in_a_row(self):
        for r, k, _a, n in self.done:
            self.assertEqual(twice(n["narration"]), [], (r, k))
        n = finished(REAL["round32"]["21"])["narration"]
        self.assertIn("फिर प्रोटागनिस्ट के मन में खयाल आता है", n)
        self.assertNotIn("Protagonist", n)

    def test_round32_faults_heard_by_the_owner(self):
        n = finished(REAL["round32"]["23"])["narration"]
        self.assertIn("कलाई पकड़े हुए कहता है", n)
        self.assertIn("आंखें तिरछी करके कहता है", n)
        self.assertIn("पकड़े हुए हाथ को देखता है", finished(REAL["round32"]["21"])["narration"])

    def test_what_the_voice_gets_from_the_narration_saved_in_round_32(self):
        saved = [t for r in ROUNDS for t in REAL[r + "_saved"].values()]
        self.assertTrue(any("प्रोटागनिस्ट के Protagonist के" in t for t in saved), "the saved fault is in the fixture")
        for before, now in zip(saved, spoken(saved)):
            self.assertEqual(twice(now), [], now)
            for w in re.findall(r"(?<![A-Za-z-])[A-Z]{3,}(?![A-Za-z-])", before):
                self.assertIn(w.lower(), now, (w, now))
                self.assertNotIn(w, now)
            self.assertNotRegex(now, r"(?:टी डब्ल्यू|डब्ल्यू एच|जी आर|टी एच)")


class WhatIsCutOut(unittest.TestCase):
    """Sentences like those of saved narrations, with notes that support nothing."""

    def cut(self, text, lang="hi"):
        d = {"narration": text, "script": [{"speaker": None, "text": text, "kind": "narration"}], "dialogue": [], "seen": [{"who": "x", "face": "plain face", "body": "stands"}]}
        vc.check(d, lang)
        return d["narration"]

    def test_the_sentence_stays_whole(self):
        for a, b in {
            "Shiro शांत भाव से पूछता है,": "Shiro पूछता है,",
            "अब अपने गंभीर चेहरे के साथ वो नीचे उतरता है,": "अब वो नीचे उतरता है,",
            "अचानक वो माली चौंककर रुकता है,": "अचानक वो माली रुकता है,",
            "दहशत में आकर Hayato तुरंत दरवाज़ा खोलता है,": "Hayato तुरंत दरवाज़ा खोलता है,",
            "Rintaro अपने हाथ में lamp की chain थामे बैठा है, उसके चेहरे पर एक हल्की सी confident smirk है।": "Rintaro अपने हाथ में lamp की chain थामे बैठा है।",
            "वो पुल पर चढ़ता है। उसके चेहरे पर एक शातिर सी confident मुस्कान तैर जाती है।": "वो पुल पर चढ़ता है।",
        }.items():
            self.assertEqual(self.cut(a).strip(), b)
        self.assertEqual(self.cut("The harbour bells ring as a panicked Clarissa exclaims,", "en"), "The harbour bells ring as Clarissa exclaims,")

    def test_ordinary_words_are_no_claims(self):
        for t in ("नीले कोट वाला शख्स छाता ताने तेज़ी से निकलता है।", "ऊपर एक शांत कमरे में दोनों तरफ गमले सजे हैं।", "वह इतनी जल्दी घर लौटने वाली लड़की नहीं थी।",
                  "उसके कंधे पर गंभीर चोट लगी है।"):
            self.assertEqual(self.cut(t), t)
        for t in ("A painted sign shows the harbour.", "An astonishing yearly harvest.", "Glowing red lamps shine through the fog as the ferry turns."):
            self.assertEqual(self.cut(t, "en"), t)

    def test_never_half_a_sentence(self):
        for t in ("Valeria forces a loud laugh and reassures them,", "He answers with a riddle, leaving Bettina shocked by his quick mind.",
                  "She lifts a lantern, a daring smirk playing across her face.", "The gardeners look ahead in solemn silence."):
            now = self.cut(t, "en")
            self.assertNotRegex(now, r"\b(?:a|an|the|loud|daring|ahead)\s+(?:reassures|playing|by|silence|as)\b|Bettina by", now)

    def test_a_hand_is_his_own_unless_the_notes_say_whose_he_holds(self):
        t = "वह अपने हाथ को देखता है।"
        for body, want in (("holding someone's wrist", "वह पकड़े हुए हाथ को देखता है।"), ("looking at his own hand", t), ("arms at the sides", t), ("holding son's wrist, looks at his palm", t)):
            d = {"narration": t, "script": [{"speaker": None, "text": t, "kind": "narration"}], "dialogue": [], "seen": [{"who": "x", "face": "", "body": body}]}
            vc.check(d, "hi")
            self.assertEqual(d["narration"], want, body)


class TheThinker(unittest.TestCase):
    def test_named_once_in_either_script(self):
        for lead, want in (("फिर प्रोटागनिस्ट के मन में खयाल आता है, ",) * 2, ("ताएजिन रुकता है और मन में खयाल आता है, ",) * 2, ("लड़के के मन में खयाल आता है, ",) * 2,
                           ("मन में खयाल आता है, ", "Taejin के मन में खयाल आता है, ")):
            who = "protagonist" if "प्रोटा" in lead else "Taejin"
            d = {"script": [{"speaker": None, "text": lead, "kind": "narration"}, {"speaker": who, "text": "क्यों?", "kind": "thought"}], "narration": lead + '"क्यों?"'}
            nc.name_the_thinker(d, "hi")
            self.assertEqual(d["script"][0]["text"], want)


class SixLanguages(unittest.TestCase):
    """Synthetic answers (marked as such): no real ja/ko/zh/es answers of these pictures exist."""

    TEXT = {
        "hi": ("वह दरवाज़ा खोलता है और कहता है, ", "अंदर आओ!", "GRAB की आवाज़ आती है।"),
        "en": ("He opens the door and says, ", "Come in!", "With a loud GRAB he pulls it shut."),
        "ja": ("彼はドアを開けて言う。", "入ってくれ！", "ドアが閉まる。"),
        "zh-Hans": ("他打开门说：", "进来吧！", "门关上了。"),
        "es": ("Abre la puerta y dice: ", "¡Entra!", "Se oye un GRAB y la puerta se cierra."),
        "ko": ("그는 문을 열고 말한다. ", "들어와!", "문이 닫힌다."),
    }

    def answer(self, lang, line=None):
        a, b, c = self.TEXT[lang]
        b = line or b
        return {"narration": f'{a}"{b}" {c}', "script": [{"speaker": None, "text": a, "kind": "narration"}, {"speaker": "Kael", "text": b, "kind": "dialogue"}, {"speaker": None, "text": c, "kind": "narration"}],
                "dialogue": [{"speaker": "Kael", "text": "COME IN!", "translation": b, "type": "spoken"}, {"speaker": None, "text": "GRAB", "translation": "GRAB", "type": "sfx"}],
                "seen": [{"who": "Kael", "face": "mouth open", "body": "opens the door"}]}

    def test_each_is_accepted_unchanged_and_the_line_told_once(self):
        for lang, (_a, b, _c) in self.TEXT.items():
            n = ss._finish_page_reply(self.answer(lang), manga_id="x", page_number=1, lang=lang, raw_ocr_text="COME IN!", ocr_text="COME IN!", ocr_withheld=False)
            self.assertFalse(n.get("error"), (lang, n))
            self.assertEqual(n["narration"], self.answer(lang)["narration"].strip(), lang)
            self.assertEqual(n["narration"].count(b), 1, lang)

    def test_source_text_in_another_script_is_never_told_as_the_translation(self):
        for lang in ("hi", "en", "es", "ko"):
            n = ss._finish_page_reply(self.answer(lang, "入ってくれ、早く閉めろ！"), manga_id="x", page_number=1, lang=lang, raw_ocr_text="", ocr_text="", ocr_withheld=False)
            self.assertTrue(n.get("error") or "入って" not in n["narration"], (lang, n.get("narration")))

    def test_the_voice_text_changes_only_the_drawn_sound(self):
        for lang, parts in self.TEXT.items():
            said = spoken(["".join(parts)], lang.split("-")[0])[0]
            self.assertEqual(said, "".join(parts).replace("GRAB", "grab"), lang)


if __name__ == "__main__":
    unittest.main()
