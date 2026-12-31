"""Faults found by reading two real Gemini answers against the pictures (24 Dec,
pictures 21-28 and 68-75), and the second request beside a running one."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import asyncio
import json
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from backend import gemini_health, gemini_limits, lettering_check as lc, magic_paste as mp, narration_checks as nc, preparation
from backend import story_service as ss, visual_claims as vc
from tests import test_preparation as tp

REAL = Path(_testenv.OWNER_ROOT) / "backups/experiment_20261224_round31"


def two_panels(texts, cut_at=1000, height=2000, panel=(120, 760), dark=60):
    """A scroll cut exactly where a dark panel begins; the bubble with ``texts``
    lies over the panel's edge."""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (900, height), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((panel[0], cut_at, panel[1], cut_at + 700), fill=(dark,) * 3, outline="black", width=4)
    d.ellipse((500, cut_at - 150, 890, cut_at + 150), fill="white", outline="black", width=5)
    for y, t in texts:
        d.text((695, y), t, fill="black", font=tp.font(34), anchor="mm")
    return im.crop((0, 0, 900, cut_at)), im.crop((0, cut_at, 900, height))


class CutWhereAPanelBegins(unittest.TestCase):
    def split(self, a, b):
        return any(x["split"] for x in lc.scan(a, [b], "eng", read=False)["blocks"])

    def test_a_line_cut_through_its_letters(self):
        a, b = two_panels([(955, "THESE"), (1000, "BASTARDS"), (1045, "ARE...")])
        self.assertFalse(lc.is_one_scroll(a, b), "most of the row changes: the old rule gave up here")
        self.assertTrue(self.split(a, b))

    def test_a_bubble_cut_between_two_lines(self):
        a, b = two_panels([(975, "NOW I AM"), (1027, "SEEING THINGS")])
        self.assertTrue(self.split(a, b))

    def test_two_texts_that_only_stand_near_the_cut_are_not_one(self):
        from PIL import Image, ImageDraw

        a, _ = two_panels([(900, "THE DOOR")])
        b = Image.new("RGB", (900, 800), (70, 70, 70))
        ImageDraw.Draw(b).text((400, 90), "MEANWHILE", fill="white", font=tp.font(34), anchor="mm")
        self.assertFalse(self.split(a, b))

    @unittest.skipUnless((REAL / "real_request2_image7.jpg").is_file(), "the real pictures are not on this computer")
    def test_the_real_pictures_73_and_74(self):
        from PIL import Image

        a, b, c = (Image.open(REAL / f"real_request2_image{i}.jpg") for i in (6, 7, 5))
        self.assertTrue(self.split(a, b))
        self.assertFalse(self.split(c, b), "72 is not followed by 74")


def reply(*parts, dialogue=(), **extra):
    script = [{"speaker": s, "text": t, "kind": k} for s, t, k in parts]
    text = "".join(p["text"] if p["speaker"] is None else f'"{p["text"]}" ' for p in script)
    return {"narration": text, "script": script, "dialogue": list(dialogue), **extra}


class WhoAndHow(unittest.TestCase):
    def test_a_thought_says_whose_it_is(self):
        d = reply((None, "मन में खयाल आता है, ", "narration"), ("protagonist", "मैं यह कर सकता हूँ।", "thought"))
        nc.name_the_thinker(d, "hi")
        self.assertEqual(d["script"][0]["text"], "मुख्य किरदार के मन में खयाल आता है, ")
        self.assertIn("मुख्य किरदार के मन में", d["narration"])
        d = reply((None, "फिर मन ही मन एक सवाल उठता है, ", "narration"), ("Jihoon Kang", "क्यों?", "thought"))
        nc.name_the_thinker(d, "hi")
        self.assertIn("फिर Jihoon Kang के मन में एक सवाल", d["narration"])

    def test_nobody_is_guessed_or_named_twice(self):
        for text, who in (("उसके मन में खयाल आता है, ", "protagonist"), ("मन में खयाल आता है, ", None),
                          ("मन में खयाल आता है, ", "the girl"), ("Protagonist रुकता है और मन में खयाल आता है, ", "protagonist"),
                          ("वो मन लगाकर पढ़ता है, ", "protagonist")):
            d = reply((None, text, "narration"), (who, "क्यों?", "thought"))
            nc.name_the_thinker(d, "hi")
            self.assertEqual(d["script"][0]["text"], text, who)

    def test_other_languages_are_left_alone(self):
        d = reply((None, "心の中で思う。", "narration"), ("protagonist", "なぜ？", "thought"))
        before = json.dumps(d)
        for lang in ("ja", "zh", "ko", "es"):
            self.assertEqual(nc.name_the_thinker(d, lang), [])
            vc.check(d, lang)
        self.assertEqual(json.dumps(d), before)

    def how(self, text, line, face, body="stands", lang="hi"):
        d = reply((None, text, "narration"), ("A", line, "dialogue"),
                  dialogue=[{"speaker": "A", "text": line, "translation": line, "type": "spoken"}],
                  seen=[{"who": "A", "face": face, "body": body}])
        vc.check(d, lang)
        self.assertIn(d["script"][0]["text"].strip(), d["narration"])
        self.assertIn(line, d["narration"], "the line itself is never touched")
        return d["script"][0]["text"].strip()

    def test_a_line_is_shouted_only_when_it_shows(self):
        self.assertEqual(self.how("वो आदमी चिल्लाता है, ", "क्या कर रहे हो?", "smiling, narrow eyes"), "वो आदमी कहता है,")
        self.assertEqual(self.how("वो लड़की चिल्ला उठती है, ", "रुको।", "plain"), "वो लड़की कह उठती है,")
        self.assertEqual(self.how("वो चिल्लाता है, ", "मेरी बात वापस लो!", "plain"), "वो चिल्लाता है,")
        self.assertEqual(self.how("वो चिल्लाता है, ", "रुको।", "mouth wide open"), "वो चिल्लाता है,")
        self.assertEqual(self.how("He shouts, ", "Stop.", "plain", lang="en"), "He says,")

    def test_ease_taunts_and_directions_need_proof(self):
        self.assertEqual(self.how("वो बड़ी आसानी से पीछे हटता है और कहता है, ", "रुको।", "eyes in shadow"), "वो पीछे हटता है और कहता है,")
        self.assertEqual(self.how("तंज कसती हुई आवाज़ आती है, ", "काम करो।", "not visible"), "आवाज़ आती है,")
        self.assertIn("तंज", self.how("तंज कसती हुई आवाज़ आती है, ", "काम करो।", "smirking"))
        self.assertEqual(self.how("तभी पीछे से एक आवाज़ आती है, ", "अरे!", "plain"), "तभी एक आवाज़ आती है,")
        self.assertIn("पीछे से", self.how("तभी पीछे से एक हाथ उसे पकड़ता है, ", "अरे!", "plain"))


class TheGate(unittest.TestCase):
    def room(self, running, beside, waiting=0):
        rows = [{"scope": "magic:x", "ahead": a, "abandoned": False, "beside": b} for a, b in running]
        tok = gemini_limits.BESIDE.set(beside)
        try:
            with mock.patch.multiple(gemini_limits, _running=rows, _active=len(rows), _active_ahead=sum(a for a, _ in running),
                                     _waiting_now=waiting, _limited_until_successes=0):
                return gemini_limits._room(True)  # noqa: SLF001
        finally:
            gemini_limits.BESIDE.reset(tok)

    def test_one_read_ahead_and_one_beside_it_never_more(self):
        gemini_health.reset()
        plain, beside, now = (True, False), (True, True), (False, False)
        self.assertTrue(self.room([plain], True), "the second group goes beside a read-ahead (it waited for it before)")
        self.assertTrue(self.room([beside], False), "and the ordinary one beside it")
        self.assertFalse(self.room([plain], False))
        # 25 Dec: the one still running was beside the request BEFORE and is now waited for itself.
        self.assertTrue(self.room([beside], True))
        self.assertFalse(self.room([beside, beside], True), "never a third this way")
        self.assertFalse(self.room([plain, beside], True), "one place stays free for a picture somebody waits for")
        self.assertFalse(self.room([plain, now], True))
        self.assertFalse(self.room([plain], True, waiting=1))
        with mock.patch.object(gemini_health, "failures", return_value=1):
            self.assertFalse(self.room([plain], True), "one at a time while Gemini fails")


class Sounds(unittest.TestCase):
    def test_a_noted_sound_is_a_line(self):
        d = reply((None, "x", "narration"), dialogue=[{"speaker": None, "text": "TP TP", "type": "sfx"}], sounds=["TP", "TWIST", "WHOOSH", "WHOOSH"])
        self.assertEqual(nc.sounds_as_lines(d), ["TWIST", "WHOOSH"])
        self.assertEqual([x["text"] for x in d["dialogue"]], ["TP TP", "TWIST", "WHOOSH"])
        self.assertEqual(d["narration"], "x", "listed only: nothing is spoken that was not told")

    def test_a_sentence_or_nothing_is_no_sound(self):
        d = reply((None, "x", "narration"), dialogue=[], sounds=["the boy falls down very hard on the floor", "", None])
        self.assertEqual(nc.sounds_as_lines(d), [])
        self.assertEqual(nc.sounds_as_lines({"dialogue": []}), [])


class Completeness(unittest.TestCase):
    def test_what_was_noted_and_not_told(self):
        d = {"seen": [{"who": "A", "face": "mouth wide open, sweat drop, brows not visible", "body": "one hand raised"}],
             "narration": "वो हाथ उठाता है।"}
        self.assertEqual(nc.untold_notes(d), ["open mouth", "sweat"])
        d["narration"] = "पसीना छलकता है, मुँह खुला है और हाथ उठा है।"
        self.assertEqual(nc.untold_notes(d), [])


class Slow(tp.Client):
    """Answers wait until they are let go; which came first does not matter."""

    def __init__(self):
        super().__init__()
        self.go = [threading.Event() for _ in range(4)]

    def generate_content_stream(self, **k):
        n = len(self.sent)
        it = super().generate_content_stream(**k)

        def play():
            self.go[n].wait(20)
            yield from it
        return play()

    def wait_sent(self, n):
        end = time.monotonic() + 15
        while len(self.sent) < n and time.monotonic() < end:
            time.sleep(0.02)
        return len(self.sent)


@unittest.skipUnless(tp.tesseract_available(), "Tesseract not installed")
class MagicSideBySide(tp.Magic):
    # (the inherited tests run in test_preparation)
    for _n in [x for x in dir(tp.Magic) if x.startswith("test_")]:
        locals()[_n] = None

    def setUp(self):
        super().setUp()
        self.g = Slow()
        self.stack.enter_context(mock.patch.object(preparation, "START_GROUP", 4))

    def first(self):
        out = {}
        t = threading.Thread(target=lambda: out.update(self.ask(0)))
        t.start()
        self.assertEqual(self.g.wait_sent(1), 1)
        return t, out

    def beside(self):
        claim = mp._claim_beyond(self.sid, self.pics[0], "en", "natural", "eng")  # noqa: SLF001
        if claim is None:
            return None
        out = {}
        t = threading.Thread(target=lambda: out.update(mp.narrate_beyond(self.sid, claim, "en", "natural", "eng", 8)))
        t.start()
        return t, out

    def answers(self, words):
        return [{"entries": [tp.entry(i + 1, t) for i, t in enumerate(words[k:k + 4])]} for k in (0, 4)]

    def test_the_next_group_is_told_beside_and_no_picture_twice(self):
        self.chapter(self.eight())
        self.g.answers = self.answers(self.WORDS)
        t, one = self.first()
        t2, two = self.beside()
        self.assertEqual(self.g.wait_sent(2), 2, "both are on their way together")
        self.assertIsNone(self.beside(), "never a third")
        self.g.go[1].set()  # the LATER group answers first
        t2.join(20)
        self.assertEqual((two["ok"], two["picture"]), (True, self.pics[4]))
        self.g.go[0].set()
        t.join(20)
        got = self.saved()
        self.assertTrue(all(w in x["narration"] for w, x in zip(self.WORDS, got)), "each picture has its own words")
        self.assertEqual(len(self.g.sent), 2, "no request more than one after the other would need")
        self.assertIn("being narrated at this moment", self.g.sent[1]["prompt"])
        self.assertNotIn("being narrated at this moment", self.g.sent[0]["prompt"])
        self.assertTrue(self.ask(5)["cached"])

    def test_a_bubble_cut_between_the_two_groups_is_told_once(self):
        rows = [(500 + 1000 * i, t) for i, t in enumerate(self.WORDS)]
        rows[3:4] = [(3300, "STAY BEHIND ME"), (3970, "YOU"), (4020, "BASTARD!"), (4070, "WHAT DID YOU SAY")]
        self.chapter(tp.cut(tp.scroll(rows, 8000, bubble_at=(300, 3900, 760, 4140))))
        a, b = self.answers(self.WORDS)
        a["entries"][3] = tp.entry(4, "STAY BEHIND ME", "YOU BASTARD! WHAT DID YOU SAY")
        b["entries"][0] = tp.entry(1, "BASTARD! WHAT DID YOU SAY", "THE DOOR IS LOCKED")  # Gemini repeats it all the same
        self.g.answers = [a, b]
        t, _ = self.first()
        t2, _ = self.beside()
        self.g.go[1].set()
        t2.join(20)
        self.g.go[0].set()
        t.join(20)
        got = self.saved()
        self.assertEqual([x["narration"].count("BASTARD") for x in got], [0, 0, 0, 1, 0, 0, 0, 0])
        self.assertTrue(got[4]["begun_before"])
        self.assertIn("already told", self.g.sent[1]["prompt"])

    def test_nothing_goes_beside_a_failing_gemini_or_without_a_running_request(self):
        self.chapter(self.eight())
        self.assertIsNone(self.beside(), "nothing is running")
        self.g.answers = self.answers(self.WORDS)
        t, _ = self.first()
        with mock.patch.object(gemini_health, "failures", return_value=1):
            self.assertIsNone(self.beside())
        self.g.go[0].set()
        t.join(20)
        preparation.wait_idle()
        self.assertEqual((len(self.g.sent), preparation._lanes), (1, {}), "and nothing is left behind")  # noqa: SLF001


class ReaderSideBySide(tp.Reader):
    for _n in [x for x in dir(tp.Reader) if x.startswith("test_")]:
        locals()[_n] = None

    def test_pages_of_a_book_the_same(self):
        self.g = Slow()
        self.g.answers = [{"entries": [tp.entry(i + 1, f"LINE {k + i}") for i in range(4)]} for k in (1, 5)]
        out = {}

        async def run():
            async def one(p, **k):
                return await ss.story_service.generate_chapter_narration(self.MID, start_page=p, end_page=p, group=8, **k)

            a = asyncio.create_task(one(1))
            await asyncio.to_thread(self.g.wait_sent, 1)
            page, let_go = await asyncio.to_thread(ss.story_service.claim_beyond, self.MID, 1, "en", None)
            out["page"] = page
            b = asyncio.create_task(one(page, beside=True))
            await asyncio.to_thread(self.g.wait_sent, 2)
            joined = asyncio.create_task(one(5))  # narration arrives there meanwhile: it waits, it does not ask
            await asyncio.sleep(0.1)
            self.g.go[1].set()
            out["b"] = await b
            let_go()
            self.g.go[0].set()
            out["a"], out["joined"] = await a, await joined

        asyncio.run(run())
        self.assertEqual(out["page"], 5)
        self.assertTrue(out["a"]["ok"] and out["b"]["ok"] and out["joined"]["ok"], out)
        self.assertEqual(self.pages(), list(range(1, 9)))
        items = ss.story_service.get_ai_narration(self.MID, "en")
        self.assertTrue(all(f"LINE {x['page_number']}" in x["narration"] for x in items))
        self.assertEqual(len(self.g.sent), 2)


if __name__ == "__main__":
    unittest.main()
