"""Gender and identity only from evidence (20 Dec) - Lantern Harbor King regression.

Root cause, from the owner's saved Magic Copy-Paste data: picture 9 called the
parent in the green coat "an angry man" with nothing on the page saying so; that
summary travelled on as "story so far" and pictures 10-18 kept "man / father".
The page text says "CALM DOWN, LADY" only on picture 23. Nothing in the app stored
or checked gender.

The fixture holds REAL saved narrations + OCR (a private fixture).
The flow tests use STAND-IN Gemini replies (labelled below): they prove what the
app does with a reply - verification, memory, prompt, warnings - not what Gemini
will answer. No request is sent.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import character_memory as cm
from backend import magic_paste as mp
from backend import main as mm
from backend import narration_checks as nc
from backend import story_service as ss
from backend.ocr import tesseract_available

FIX = _testenv.private_json("private_comic_a/pictures_9_18_23.json")
FIX = FIX.get("pictures", FIX)
APP = "http://localhost:5173"
PARENT = "the parent in the green coat"


class SavedNarrations(unittest.TestCase):
    """REAL saved narrations of pictures 9-18 against each picture's own OCR."""

    def flags(self, n):
        p = FIX[str(n)]
        return {x["term"] for x in nc.gender_doubts(p, nc.page_text_of(p, p["ocr_text"]))}

    def test_parent_called_man_or_father_is_flagged(self):
        for n, term in ((9, "आदमी"), (10, "आदमी"), (11, "आदमी"), (12, "आदमी"), (17, "आदमी"), (18, "पिता")):
            with self.subTest(picture=n):
                self.assertIn(term, self.flags(n))

    def test_pictures_without_gendered_guesses_are_quiet(self):
        for n in (15, 16):
            with self.subTest(picture=n):
                self.assertEqual(self.flags(n), set())

    def test_the_page_that_states_it(self):
        ocr = FIX["23"]["ocr_text"]
        self.assertIn("LAD", ocr.upper())
        reply = {"narration": "वो आदमी फिर चिल्लाता है।", "dialogue": []}
        found = nc.gender_doubts(reply, nc.page_text_of(reply, ocr))
        self.assertEqual(found[0]["level"], "contradiction")
        self.assertIn("lady", found[0]["message"].lower())
        ok = {"narration": "वो महिला फिर चिल्लाती है।", "dialogue": []}
        self.assertEqual(nc.gender_doubts(ok, nc.page_text_of(ok, ocr)), [])


class CastVerification(unittest.TestCase):
    def test_a_drawing_is_not_evidence(self):
        d = {"cast": [{"who": PARENT, "gender": "male", "evidence": "visual"},
                      {"who": "the boy in yellow", "gender": "male", "evidence": "text", "quote": "my son"}]}
        notes = nc.verify_cast(d, "THE GATE IS CLOSED", "")
        self.assertEqual([c["gender"] for c in d["cast"]], ["unknown", "unknown"])  # "my son" is not on the page
        self.assertEqual(len(notes), 2)

    def test_quote_on_the_page_that_says_it(self):
        d = {"cast": [{"who": PARENT, "gender": "female", "evidence": "text", "quote": "CALM DOWN, LADY"}]}
        nc.verify_cast(d, "CALM DOWN, LADY. THE FERRY LEAVES IN AN HOUR.", "")
        self.assertEqual((d["cast"][0]["gender"], d["cast"][0]["verified"]), ("female", True))

    def test_quote_that_does_not_state_gender(self):
        d = {"cast": [{"who": PARENT, "gender": "female", "evidence": "text", "quote": "YOU'RE GOING TO BE LATE"}]}
        nc.verify_cast(d, "YOU'D BETTER RUN TO THE FERRY, OR YOU'RE GOING TO BE LATE!", "")
        self.assertEqual(d["cast"][0]["gender"], "unknown")


class Memory(unittest.TestCase):
    def obs(self, *rows):
        return [(p, {"who": w, "gender": g, "evidence": "text" if v else "none", "quote": q, "verified": v})
                for p, w, g, v, q in rows]

    def test_unknown_until_stated_then_stated(self):
        before = cm.gender_facts(self.obs((9, PARENT, "unknown", False, ""), (10, PARENT, "unknown", False, "")))
        self.assertEqual((before[0]["status"], before[0]["gender"]), ("unknown", None))
        after = cm.gender_facts(self.obs((9, PARENT, "unknown", False, ""),
                                         (23, PARENT, "female", True, "CALM DOWN, LADY")))
        self.assertEqual((after[0]["status"], after[0]["gender"], after[0]["stated_on"]), ("stated", "female", 23))
        block = "\n".join(cm.gender_lines(after))
        self.assertIn(f"{PARENT}: female", block)
        self.assertIn("words on this page win over what was only drawn", block)  # 26 Dec: a plain drawing counts, words win

    def test_people_never_share_a_gender(self):
        facts = cm.gender_facts(self.obs((23, PARENT, "female", True, "CALM DOWN, LADY"),
                                         (23, "the boy in yellow", "male", True, "YOUR SON")))
        self.assertEqual({f["who"]: f["gender"] for f in facts}, {PARENT: "female", "the boy in yellow": "male"})

    def test_conflicting_pages_stay_neutral_and_reader_wins(self):
        rows = self.obs((3, "Ren", "female", True, "she"), (5, "Ren", "male", True, "he"))
        self.assertEqual(cm.gender_facts(rows)[0]["status"], "conflict")
        owner = cm.gender_facts(rows, [{"who": "Ren", "gender": "male"}])
        self.assertEqual((owner[0]["status"], owner[0]["gender"]), ("owner", "male"))

    def test_guesses_never_become_facts(self):
        facts = cm.gender_facts([(9, {"who": PARENT, "gender": "male", "evidence": "text", "quote": "x",
                                      "verified": False})])
        self.assertEqual(facts[0]["status"], "unknown")

    def test_story_mode_memory_reads_saved_cast(self):
        d = Path(tempfile.mkdtemp())
        try:
            (d / "m1").mkdir()
            (d / "m1" / "ai_narration_en.json").write_text(json.dumps([
                {"page_number": 4, "narration": "x", "cast": [{"who": "Aoi", "gender": "female", "evidence": "text",
                                                                "quote": "she", "verified": True}]}]), encoding="utf-8")
            block = cm.prompt_block(cm.for_manga("m1", "en", story_dir=d))
            self.assertIn("Aoi: female", block)
            self.assertIn("stated on page 4", block)
        finally:
            shutil.rmtree(d, ignore_errors=True)

    def test_empty_memory_is_still_empty(self):
        self.assertEqual(cm.prompt_block(cm.build([], [])), "")


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class MagicFlow(unittest.TestCase):
    """The real Magic Copy-Paste picture path and the shared narrator, with
    STAND-IN Gemini replies shaped like the real comic pictures."""

    def setUp(self):
        from test_magic_paste import png

        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        files = [(f"p{i}.png", png(t)) for i, t in enumerate(("WAIT", "CALM DOWN, LADY", "LISTEN"), 1)]
        self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 3})},
                    files=[("files", (n, b, "image/png")) for n, b in files], headers={"Origin": APP})
        s = mp.load(self.sid)
        self.pics = [b["id"] for b in mp.reading_order(s) if b["kind"] == "image"]
        self.prompts: list[str] = []

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    def narrate(self, bid, reply):
        def fake(**k):
            self.prompts.append(k["prompt"])
            return dict(reply)

        st = SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash", consent_mode="always")
        with mock.patch.object(ss.settings_service, "get", return_value=st), \
                mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
                mock.patch.object(ss, "_check_consent", return_value=True), \
                mock.patch.object(ss, "_gemini_generate_json", side_effect=fake):
            return mp.narrate_image(self.sid, bid, "hi", ai=True)

    def test_saved_picture_is_told_with_what_a_later_one_says(self):
        who = "हरे कोट वाला व्यक्ति"
        first = self.narrate(self.pics[0], {
            "narration": f"{who} चिल्लाता है, \"रुको!\" (\"रुको!\")", "summary": "Someone shouts.",
            "dialogue": [{"speaker": None, "text": "WAIT", "translation": "रुको!", "type": "spoken"}],
            "cast": [{"who": who, "gender": "unknown", "evidence": "none", "quote": ""}]})
        self.assertEqual(first["spoken"], f"{who} चिल्लाता है, \"रुको!\"")
        self.narrate(self.pics[1], {
            "narration": "एक अधिकारी कहता है, \"शांत हो जाइए, मैडम।\"", "summary": "The officer calms them.",
            "dialogue": [{"speaker": "officer", "text": "CALM DOWN, LADY", "translation": "शांत हो जाइए, मैडम।", "type": "spoken"}],
            "cast": [{"who": who, "gender": "female", "evidence": "text", "quote": "CALM DOWN, LADY"}]})
        files = {f: f.read_bytes() for f in (mp.MAGIC_DIR / self.sid / "cache").glob("narr-*.json")}
        again = self.narrate(self.pics[0], {})
        self.assertTrue(again["cached"])
        self.assertEqual(again["spoken"], "हरे कोट वाली महिला चिल्लाती है, \"रुको!\"")
        self.assertEqual({f: f.read_bytes() for f in files}, files)  # the saved files stay as they are
        self.assertEqual(len(self.prompts), 2)  # and nothing is asked again

    def test_guess_is_flagged_not_remembered_then_text_establishes_her(self):
        r1 = self.narrate(self.pics[0], {
            "narration": "गुस्से में वो आदमी चिल्लाता है, \"रुको!\"", "summary": "An angry man shouts.",
            "dialogue": [{"speaker": None, "text": "WAIT", "translation": "रुको!", "type": "spoken"}],
            "cast": [{"who": PARENT, "gender": "male", "evidence": "none", "quote": ""}]})
        self.assertTrue(any("Check gender" in w and "आदमी" in w for w in r1["warnings"]))
        self.assertIn("NEVER assume male by default. Words win over a drawing", self.prompts[0].replace("\n  ", " "))

        self.narrate(self.pics[1], {
            "narration": "एक अधिकारी कहता है, \"शांत हो जाइए, मैडम।\"", "summary": "The officer calms the parent.",
            "dialogue": [{"speaker": "officer", "text": "CALM DOWN, LADY", "translation": "शांत हो जाइए, मैडम।",
                          "type": "spoken"}],
            "cast": [{"who": PARENT, "gender": "female", "evidence": "text", "quote": "CALM DOWN, LADY"}]})
        self.assertIn(f"{PARENT}: not stated yet - stay neutral", self.prompts[1])
        self.assertIn("earlier one-line summaries - names, roles and genders in them can be guesses", self.prompts[1])

        r3 = self.narrate(self.pics[2], {
            "narration": "पिता फिर चिल्लाता है, \"सुनो!\"", "summary": "The parent shouts again.",
            "dialogue": [{"speaker": None, "text": "LISTEN", "translation": "सुनो!", "type": "spoken"}],
            "cast": [{"who": PARENT, "gender": "male", "evidence": "none", "quote": ""}]})
        self.assertIn(f"{PARENT}: female", self.prompts[2])
        self.assertIn("stated on page 2", self.prompts[2])
        self.assertTrue(any("Check gender" in w and "पिता" in w for w in r3["warnings"]))
