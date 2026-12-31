"""Round 35, last part (25 Dec): the local look is made ahead, a third request
only when Gemini is slow, and lines Gemini read but did not tell are said."""
from __future__ import annotations

import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _testenv  # noqa: E402,F401  (first: isolated data)

from backend import gemini_limits, preparation as p, story_service as ss  # noqa: E402
from backend.spoken_text import make_whole, voice_left_out  # noqa: E402


def pic(name):
    return name, (lambda: name)


class TheLookIsMadeOnce(unittest.TestCase):
    def setUp(self):
        p._scans.clear()  # noqa: SLF001
        self.calls = []

    def scan(self, chain):
        def fake(img, following, lang, read=True):
            self.calls.append((img, tuple(following)))
            return {"cut": 1, "joined": bool(chain), "chain": min(chain, len(following)), "blocks": []}
        return mock.patch.object(p.lettering_check, "scan", side_effect=fake)

    def test_a_look_made_with_more_pictures_serves_the_end_of_a_group(self):
        with self.scan(0):
            p._scan(pic("a"), [pic("b"), pic("c"), pic("d")], "eng")  # noqa: SLF001
            p._scan(pic("a"), [pic("b")], "eng")  # noqa: SLF001
            p._scan(pic("a"), [], "eng")  # noqa: SLF001
        self.assertEqual(len(self.calls), 1)

    def test_another_picture_after_it_or_a_longer_run_is_looked_at_again(self):
        with self.scan(2):
            p._scan(pic("a"), [pic("b"), pic("c"), pic("d")], "eng")  # noqa: SLF001
            p._scan(pic("a"), [pic("b")], "eng")  # runs on into two  # noqa: SLF001
            p._scan(pic("a"), [pic("x"), pic("c")], "eng")  # noqa: SLF001
            p._scan(pic("a"), [pic("b"), pic("c"), pic("d")], "jpn")  # noqa: SLF001
        self.assertEqual(len(self.calls), 4)

    def test_a_look_on_its_way_is_joined(self):
        gate = threading.Event()

        def slow(img, following, lang, read=True):
            self.calls.append(img)
            gate.wait(5)
            return {"cut": 1, "joined": False, "chain": 0, "blocks": []}
        with mock.patch.object(p.lettering_check, "scan", side_effect=slow):
            ts = [threading.Thread(target=p._scan, args=(pic("a"), [pic("b")], "eng")) for _ in range(2)]  # noqa: SLF001
            [t.start() for t in ts]
            time.sleep(0.2)
            gate.set()
            [t.join(5) for t in ts]
        self.assertEqual(self.calls, ["a"])

    def test_made_ahead_in_order_and_replaced_by_a_newer_list(self):
        def wait(n):
            end = time.time() + 5
            while len(self.calls) < n and time.time() < end:
                time.sleep(0.01)
        with self.scan(0):
            p.look_ahead("magic:1", [(pic("a"), [pic("b")], "eng"), (pic("b"), [], "eng")])
            wait(2)
            p.look_ahead("magic:other", [])  # somebody else leaves: nothing to do with it
            p.look_ahead("magic:1", [(pic("c"), [], "eng")])
            wait(3)
        self.assertEqual([c[0] for c in self.calls], ["a", "b", "c"])

    def test_a_request_being_got_ready_goes_first(self):
        with self.scan(0), p.Lane("magic:1") as lane:
            p.look_ahead("magic:1", [(pic("a"), [], "eng")])
            time.sleep(0.3)
            self.assertEqual(self.calls, [])
            lane.asked()
            end = time.time() + 5
            while not self.calls and time.time() < end:
                time.sleep(0.01)
        self.assertEqual(len(self.calls), 1)


class TheThirdRequest(unittest.TestCase):
    def test_only_when_told_that_gemini_is_slow(self):
        with p.Lane("b") as one, p.Lane("b") as two:
            one.planned()
            two.planned()
            self.assertFalse(p.beside("b"))
            self.assertTrue(p.beside("b", third=True))
            with p.Lane("b") as three:
                three.planned()
                self.assertFalse(p.beside("b", third=True))

    def test_the_gate_lets_one_third_through_and_never_a_fourth(self):
        def room(running, level):
            rows = [{"scope": "x", "ahead": a, "abandoned": False, "beside": b} for a, b in running]
            tok = gemini_limits.BESIDE.set(level)
            try:
                with mock.patch.object(gemini_limits, "_running", rows), mock.patch.object(gemini_limits, "_active", len(rows)), \
                        mock.patch.object(gemini_limits, "_waiting_now", 0):
                    return gemini_limits._room(True)  # noqa: SLF001
            finally:
                gemini_limits.BESIDE.reset(tok)
        self.assertTrue(room([(False, 0), (True, 1)], 2))
        self.assertFalse(room([(False, 0), (True, 1)], 1))
        self.assertFalse(room([(False, 0), (True, 1), (True, 2)], 2))
        self.assertFalse(room([(False, 0), (True, 2)], 2))


def line(text, translation, speaker="Kim", kind="spoken"):
    return {"speaker": speaker, "text": text, "translation": translation, "type": kind}

    def test_a_group_beside_does_not_wait_for_the_one_beside_the_request_before(self):
        from backend import gemini_limits as g

        row = lambda level: {"scope": None, "ahead": True, "abandoned": False, "beside": level}
        def room(level, running):
            tok = g.BESIDE.set(level)
            keep = (g._active, list(g._running))
            try:
                with g._gate:
                    g._active, g._running[:] = len(running), [row(x) for x in running]
                    return g._room(True)
            finally:
                g._active, g._running[:] = keep[0], keep[1]
                g.BESIDE.reset(tok)
        self.assertTrue(room(1, [1]))
        self.assertFalse(room(1, [1, 1]), "one slot stays free")
        self.assertFalse(room(0, [0]), "ordinary read-ahead: one at a time")


class LinesLeftOut(unittest.TestCase):
    def test_the_owners_page_same_speaker(self):
        """A saved page: the first of two thoughts was in neither spoken text."""
        d = {"narration": 'उसे देखकर प्रोटैगनिस्ट ने मन में सोचा, "अरे वाह, यह चलता है।"',
             "script": [{"speaker": None, "text": "उसे देखकर प्रोटैगनिस्ट ने मन में सोचा,"}, {"speaker": "p", "text": "अरे वाह, यह चलता है।"}],
             "dialogue": [line("so noisy, though...", "इतना शोर मचाने वाला...", "p", "thought"), line("OH, IT WORKS.", "अरे वाह, यह चलता है।", "p", "thought")],
             "uncertain": ["Not voiced in the narration: इतना शोर मचाने वाला..."]}
        self.assertEqual(voice_left_out(d), ["इतना शोर मचाने वाला..."])
        self.assertEqual(d["narration"], 'उसे देखकर प्रोटैगनिस्ट ने मन में सोचा, "इतना शोर मचाने वाला..." "अरे वाह, यह चलता है।"')
        self.assertEqual([x["text"] for x in d["script"]], ["उसे देखकर प्रोटैगनिस्ट ने मन में सोचा,", '"इतना शोर मचाने वाला..."', "अरे वाह, यह चलता है।"])
        self.assertEqual(voice_left_out(d), [])  # once

    def test_somebody_else_is_named(self):
        d = {"narration": 'Kim asks, "Who is there?" The door opens.', "script": [],
             "dialogue": [line("誰だ", "Who is there?"), line("私だ", "It is only me.", "Lee")]}
        self.assertEqual(voice_left_out(d), ["It is only me."])
        self.assertEqual(d["narration"], 'Kim asks, "Who is there?" Lee: "It is only me." The door opens.')

    def test_before_the_words_that_lead_to_another_speaker(self):
        d = {"narration": 'It rains. Kim asks, "Who is there?"',
             "script": [{"speaker": None, "text": "It rains. Kim asks,"}, {"speaker": "Kim", "text": '"Who is there?"'}],
             "dialogue": [line("X", "Open the door now.", "Lee"), line("Y", "Who is there?")]}
        voice_left_out(d)
        self.assertEqual(d["narration"], 'Lee: "Open the door now." It rains. Kim asks, "Who is there?"')
        self.assertEqual("".join(x["text"] for x in d["script"]).count("Open the door now"), 1)

    def test_a_saved_line_without_translation_is_never_said_in_a_foreign_script(self):
        from backend import story_service as ss
        from backend.spoken_text import complete_saved

        for raw in ("え…", "行くぞ"):
            d = {"narration": 'Kim: "Go."', "script": [{"speaker": "Kim", "text": 'Kim: "Go."'}], "unvoiced_lines": [raw],
                 "dialogue": [line("行け", "Go."), {"speaker": "Kim", "text": raw, "type": "spoken"}]}
            complete_saved(d, ss.foreign_line("hi", d))
            self.assertEqual((d["narration"], d["unvoiced_lines"]), ('Kim: "Go."', [raw]))
        name = {"narration": "x", "dialogue": [{"speaker": "斉藤", "text": "a"}]}
        self.assertFalse(ss.foreign_line("hi", name)("斉藤 आओ!"))

    def test_what_is_not_added(self):
        base = {"narration": 'Kim asks, "Who is there?"', "script": []}
        first = line("誰だ", "Who is there?")
        for extra, more in ((line("BAM", "Bam!", None, "sfx"), {}),  # a sound may be described
                            (line("…ない", "...could not do it", None, "narration"), {"uncertain": ["…ない (cut off at the top)"]}),
                            (line("Y", "Go home at once."), {"cut_before": True}),
                            (line("Z", "Who's there?"), {})):  # told in other words
            d = {**base, **more, "dialogue": [first, extra]}
            self.assertEqual(voice_left_out(d), [], extra)
            self.assertEqual(d["narration"], base["narration"])
        d = {"narration": 'It says, "Count everything in three rooms."', "script": [],
             "dialogue": [line("COUNT EVERYTHING IN THREE ROOMS.", "तीन कमरों में सब कुछ count करें।", None, "narration")]}
        self.assertEqual(voice_left_out(d), [])  # spoken in its own wording
        d = {**base, "dialogue": [first, line("帰れ", "帰れ帰れ帰れ")]}
        self.assertEqual(voice_left_out(d, lambda t: ss.foreign_runs(t, "en")), [])

    def test_through_all_checks_and_said_to_the_listener(self):
        d = {"narration": 'Kim looks up. "Who is there?"', "script": [],
             "dialogue": [line("WHO IS THERE?", "Who is there?"), line("NOBODY ANSWERS ME.", "Nobody answers me.", kind="thought")]}
        out = ss._finish_page_reply(d, manga_id="", page_number=1, lang="en", ocr_text="", raw_ocr_text="", ocr_withheld=False)  # noqa: SLF001
        self.assertIn("Nobody answers me.", out["narration"])
        self.assertFalse(out.get("unvoiced_lines"))
        self.assertTrue(any("left it out: Nobody answers me." in u for u in out["uncertain"]))

    def test_the_real_answer_of_25_dec(self):
        """gemini-3.8-flash, picture 21: narration held one of three lines, script all."""
        L = ["OH, I BLOCKED IT?", "HUH...?", "DID I RETAIN THE SKILLS?"]
        T = ["Oh, मैंने इसे रोक लिया?", "Huh...?", "क्या मेरे skills अभी भी मेरे पास हैं?"]
        d = {"narration": f'Protagonist सोचता है, "{T[0]}"', "dialogue": [line(a, b, "Protagonist", "thought") for a, b in zip(L, T)],
             "script": [{"speaker": None, "text": "Protagonist सोचता है,"}, *({"speaker": "Protagonist", "text": f'"{t}"'} for t in T)]}
        make_whole(d)
        for t in T:
            self.assertEqual(d["narration"].count(t), 1)
        self.assertEqual(voice_left_out(d), [])


if __name__ == "__main__":
    unittest.main()
