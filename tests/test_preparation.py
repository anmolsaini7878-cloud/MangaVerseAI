"""The shared preparation (24 Dec): groups of up to 8 pictures, streamed.

Real here: request gate, retries, stream reading, JSON, every check, local text
recognition, locks, files. A stand-in: Google's client object (its stream is
played from the test). Nothing leaves the machine.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import io
import json
import re
import shutil
import threading
import time
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import gemini_health, gemini_limits, preparation
from backend import magic_paste as mp
from backend import main as mm
from backend import story_service as ss
from backend.ocr import tesseract_available

APP = "http://localhost:5173"
W, H = 900, 1000


def font(size):
    from PIL import ImageFont

    return ImageFont.truetype("arialbd.ttf", size)


def scroll(texts, height, bubble_at=None):
    """One long picture; ``texts``: [(y, line)] on white, with some artwork."""
    from PIL import Image, ImageDraw

    im = Image.new("RGB", (W, height), "white")
    d = ImageDraw.Draw(im)
    for y in range(150, height, 1000):
        d.rectangle((60, y, 330, y + 260), fill=(90, 110, 150))
        d.ellipse((120, y + 40, 240, y + 160), fill=(230, 190, 160))
    if bubble_at:
        d.ellipse(bubble_at, fill="white", outline="black", width=5)
    for y, line in texts:
        d.text((W // 2 + 60, y), line, fill="black", font=font(34), anchor="mm")
    return im


def cut(im, h=H):
    out = []
    for y in range(0, im.height, h):
        buf = io.BytesIO()
        im.crop((0, y, W, min(im.height, y + h))).save(buf, "PNG")
        out.append(buf.getvalue())
    return out


def entry(n, *lines, **extra):
    said = " ".join(f'"{x}"' for x in lines) or "Nobody speaks."
    return {"picture": n, "narration": f"Part {n}. {said}", "summary": f"Summary {n}.",
            "dialogue": [{"speaker": None, "text": x, "translation": x, "type": "spoken"} for x in lines],
            "script": [], "characters": [], "cast": [], "uncertain": [], **extra}


class Client:
    """Google's client: plays the next prepared answer as a stream. An answer is
    {"entries": [...], "break_after": n or None, "gap": seconds per part}."""

    def __init__(self):
        self.answers, self.sent, self.models = [], [], self
        self.part_at = []

    def generate_content(self, **k):
        parts = list(self.generate_content_stream(**k))
        return SimpleNamespace(text="".join(c.text or "" for c in parts),
                               prompt_feedback=getattr(parts[-1], "prompt_feedback", None))

    def generate_content_stream(self, *, model, contents, config):  # noqa: ARG002
        prompt = contents[0].text if hasattr(contents[0], "text") else contents
        # "images": pictures of the story and cut places. The cut-outs that show who speaks
        # (31 Dec, speaker_sheet.py; tests/test_speaker_sheet.py) come with the SAME request.
        helps = str(prompt).count("is not a page of the story: it is a help")
        self.sent.append({"images": sum(getattr(p, "inline_data", None) is not None for p in contents) - helps, "prompt": prompt})
        a = self.answers.pop(0)
        if isinstance(a, dict) and a.get("refused"):
            return iter([SimpleNamespace(text="", prompt_feedback=SimpleNamespace(block_reason="PROHIBITED_CONTENT"))])
        if isinstance(a, Exception):
            raise a
        return self._play(a)

    def _play(self, a):
        if "raw" in a:  # the answer's very letters
            yield from (SimpleNamespace(text=a["raw"][i:i + 300]) for i in range(0, len(a["raw"]), 300))
            return
        if "alone" in a:
            yield SimpleNamespace(text=json.dumps(a["alone"]))
            return
        yield SimpleNamespace(text='{"pictures": [')
        for i, e in enumerate(a["entries"]):
            if a.get("break_after") == i:
                yield SimpleNamespace(text=json.dumps(e)[:40])  # the next part had begun
                raise RuntimeError("503 UNAVAILABLE. The model is overloaded. Please try again later.")
            time.sleep(a.get("gap", 0))
            text = json.dumps(e)
            yield SimpleNamespace(text=(", " if i else "") + text[:30])
            yield SimpleNamespace(text=text[30:])
            self.part_at.append(time.monotonic())
        time.sleep(a.get("tail", 0))
        yield SimpleNamespace(text="]}")


class Base(unittest.TestCase):
    def setUp(self):
        gemini_health.reset()
        preparation._sizes.clear()  # noqa: SLF001
        preparation._most.clear()  # noqa: SLF001
        preparation._too_slow.clear()  # noqa: SLF001
        self.g = Client()
        st = SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash", consent_mode="persistent",
                             gemini_enabled=True)
        self.stack = ExitStack()
        for p in (mock.patch.object(preparation, "START_GROUP", 8), mock.patch.object(preparation, "THIN_WORDS", 0.0),
                  mock.patch.object(ss.settings_service, "get", return_value=st),
                  mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_client", lambda _k: self.g),
                  mock.patch.object(gemini_health, "DELAYS", (0.05,) * 7),
                  mock.patch.object(gemini_limits.pacing if hasattr(gemini_limits, "pacing") else ss.pacing, "delay", lambda: 0.0)):
            self.stack.enter_context(p)
        self.addCleanup(self.stack.close)
        self.addCleanup(lambda: preparation.wait_idle(20))


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class Magic(Base):
    def chapter(self, files):
        c = TestClient(mm.app)
        self.sid = c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.addCleanup(lambda: shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True))
        c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": len(files)})},
               files=[("files", (f"p{i}.png", b, "image/png")) for i, b in enumerate(files)], headers={"Origin": APP})
        self.pics = [b["id"] for b in mp.reading_order(mp.load(self.sid)) if b["kind"] == "image"]
        self.assertEqual(len(self.pics), len(files))

    def ask(self, i, group=8):
        return mp.narrate_image(self.sid, self.pics[i], "en", ai=True, group=group)

    def saved(self):
        preparation.wait_idle()
        s = mp.load(self.sid)
        out = []
        for b in self.pics:
            f = mp._narr_cache_file(self.sid, mp._block(s, b), "en", "natural", None)  # noqa: SLF001
            out.append(json.loads(f.read_text(encoding="utf-8")) if f and f.is_file() else None)
        return out

    WORDS = ["OPEN THE GATE", "RUN AWAY NOW", "WHERE ARE THEY", "STAY BEHIND ME", "THE DOOR IS LOCKED", "BRING THE LANTERN",
             "SOMEONE IS COMING", "HIDE UNDER THERE"]

    def eight(self):
        return cut(scroll([(500 + 1000 * i, t) for i, t in enumerate(self.WORDS)], 8000))

    def test_a_good_answer_in_another_wrapping_is_used_at_the_first_try(self):
        """26 Dec, chapter of 32: a good answer for pictures 6 to 9 was asked for a
        second time, that one got no answer, and the listener waited 100 s."""
        def parts(numbers):
            out = []
            for i, n in zip(range(4, 8), numbers):
                out.append({**entry(n, self.WORDS[i]), "narration": f'Told {i + 1}. "{self.WORDS[i]}"'})
            return out
        good = parts([1, 2, 3, 4])
        whole = json.dumps({"pictures": good})
        shapes = {"counted from 0": json.dumps({"pictures": parts([0, 1, 2, 3])}),
                  "numbers of the chapter": json.dumps({"pictures": parts([5, 6, 7, 8])}),
                  "one object per picture": json.dumps({str(k): {**e, "picture": k} for k, e in enumerate(good, 1)}),
                  "another name": json.dumps({"entries": good}),
                  "a raw line break": whole.replace("Told 6. ", "Told 6.\n")}
        self.chapter(self.eight())
        for name, raw in shapes.items():
            with self.subTest(name):
                for f in (mp.MAGIC_DIR / self.sid).rglob("*narr*"):
                    if f.is_file():
                        f.unlink()
                self.g.sent.clear()
                self.g.answers = [{"raw": raw}]
                self.assertTrue(self.ask(4, group=4)["ok"])
                saved = self.saved()
                self.assertEqual([f"Told {i + 1}." in (saved[i] or {}).get("narration", "") for i in range(4, 8)], [True] * 4)
                self.assertEqual(len(self.g.sent), 1)

    def test_a_chapter_of_32_pictures_goes_through_without_a_second_request(self):
        """The owner's chapter of 26 Dec, picture by picture as the listener asks:
        some answers are counted 1..n, others with the chapter's numbers."""
        many = [f"{a} {b}" for a in ("OPEN", "CLOSE", "WATCH", "BRING") for b in
                ("THE GATE", "THE WINDOW", "THE LANTERN", "THE GARDEN", "THE BRIDGE", "THE TOWER", "THE RIVER", "THE MARKET")]
        self.chapter(cut(scroll([(300 + 600 * i, t) for i, t in enumerate(many)], 600 * 32), 600))
        sent = []

        def answer(*, contents, **_k):
            numbers = [int(x) for x in re.findall(r"--- Picture \d+ \(picture (\d+) of the chapter\) ---", contents[0].text)]
            sent.append(numbers)
            own = len(sent) % 2 == 0  # every second answer has the chapter's numbers
            parts = [{**entry(n if own else i, many[n - 1]), "narration": f'Told {n}. "{many[n - 1]}"'}
                     for i, n in enumerate(numbers, 1)]
            raw = json.dumps({"pictures": parts})
            return iter([SimpleNamespace(text=raw[i:i + 300]) for i in range(0, len(raw), 300)])
        self.g.generate_content_stream = answer
        for i in range(32):
            r = self.ask(i, group=4)
            self.assertTrue(r["ok"], (i + 1, r))
            self.assertIn(f"Told {i + 1}.", r["spoken"])
        preparation.wait_idle()
        self.assertEqual(sorted(n for g in sent for n in g), list(range(1, 33)), "each picture is sent once")
        self.assertTrue(any(g[0] == 5 for g in sent[1:2]), sent)

    # -- cut bubbles
    def split_chapter(self):
        # The owner's real case: the cut leaves "YOU" on the picture before.
        return cut(scroll([(500, "THIS IS TOO MUCH"), (970, "YOU"), (1020, "BASTARD!"), (1070, "WHAT DID YOU SAY"),
                           (1600, "TAKE IT BACK")], 2000, bubble_at=(300, 900, 760, 1140)))

    def test_a_cut_bubble_is_handed_over_whole_and_told_once(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [entry(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY"), entry(2, "TAKE IT BACK")]}]
        r = self.ask(0)
        self.assertTrue(r["ok"], r)
        self.assertIn("YOU BASTARD! WHAT DID YOU SAY", r["spoken"])
        one, two = self.saved()
        self.assertEqual((len(self.g.sent), self.g.sent[0]["images"]), (1, 3), "two pictures and the cut place")
        self.assertIn("The end of picture 1 seems to cut lettering in two", self.g.sent[0]["prompt"])
        self.assertTrue(one["cut_after"])
        self.assertNotIn("missing_lettering", one)
        self.assertNotIn("missing_lettering", two, "the lower half is not missed in picture 2")

    def test_the_real_lost_word_is_noticed_and_asked_for_once(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [entry(1, "THIS IS TOO MUCH"), entry(2, "BASTARD! WHAT DID YOU SAY", "TAKE IT BACK")]},
                          {"entries": [entry(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY")]}]
        r = self.ask(0)
        self.assertIn("YOU BASTARD!", r["spoken"])
        self.assertEqual(len(self.g.sent), 2)
        self.assertIn("read these words there", self.g.sent[1]["prompt"])
        self.assertIn("YOU", self.g.sent[1]["prompt"].split("(it can be wrong):")[1][:40])

    def test_a_bubble_at_the_end_of_a_request_is_not_told_twice(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [entry(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY")]},
                          {"entries": [entry(1, "TAKE IT BACK")]}]
        with mock.patch.object(preparation, "group_size", return_value=1):
            self.assertTrue(self.ask(0)["ok"])
            self.assertTrue(self.ask(1)["ok"])
        self.assertIn("which is not attached", self.g.sent[0]["prompt"])
        self.assertIn("do not repeat it", self.g.sent[1]["prompt"])
        self.assertEqual(len(self.g.sent), 2)

    def test_a_picture_already_narrated_tells_its_own_half(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"alone": {k: v for k, v in entry(2, "BASTARD! WHAT DID YOU SAY", "TAKE IT BACK").items() if k != "picture"}},
                          {"alone": {k: v for k, v in entry(1, "THIS IS TOO MUCH", "YOU").items() if k != "picture"}}]
        self.assertTrue(self.ask(1)["ok"])
        self.assertTrue(self.ask(0)["ok"])
        self.assertNotIn("cut lettering in two", self.g.sent[1]["prompt"])

    def reply(self, *a, **k):
        """An entry whose lines are script parts, as in every real answer."""
        e = entry(*a, **k)
        lines = [d["text"] for d in e["dialogue"]]
        e["script"] = [{"speaker": None, "text": "He shouts,"}] + [{"speaker": "man", "text": x} for x in lines]
        e["narration"] = "He shouts, " + " ".join(f'"{x}"' for x in lines)
        for d in e["dialogue"]:
            d["speaker"] = "man"
        return e

    def all_spoken(self):
        return " ".join(x["narration"] for x in self.saved())

    def test_a_whole_line_and_its_half_again_is_heard_once_without_a_request(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [self.reply(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY"),
                                       self.reply(2, "BASTARD! WHAT DID YOU SAY", "TAKE IT BACK")]}]
        self.assertTrue(self.ask(0)["ok"])
        said = self.all_spoken()
        self.assertEqual((said.count("WHAT DID YOU SAY"), said.count("TAKE IT BACK"), len(self.g.sent)), (1, 1, 1), said)
        two = self.saved()[1]
        self.assertEqual([p["text"] for p in two["script"]], ["He shouts,", "TAKE IT BACK"])

    def test_the_lost_first_half_is_recovered_and_the_second_is_not_heard_again(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [self.reply(1, "THIS IS TOO MUCH"), self.reply(2, "BASTARD! WHAT DID YOU SAY", "TAKE IT BACK")]},
                          {"entries": [self.reply(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY")]}]
        self.assertTrue(self.ask(0)["ok"])
        said = self.all_spoken()
        self.assertEqual((said.count("WHAT DID YOU SAY"), said.count("YOU BASTARD"), len(self.g.sent)), (1, 1, 2), said)

    def test_no_second_look_the_half_that_is_there_stays_and_the_doubt_is_shown(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [self.reply(1, "THIS IS TOO MUCH"), self.reply(2, "BASTARD! WHAT DID YOU SAY", "TAKE IT BACK")]},
                          RuntimeError("503 UNAVAILABLE")]
        self.assertTrue(self.ask(0)["ok"])
        one, two = self.saved()
        self.assertIn("WHAT DID YOU SAY", two["narration"], "never taken out when it was not told before")
        self.assertEqual(one["missing_lettering"], ["you"])

    def test_the_lost_second_half_is_asked_for_and_told_where_the_line_begins(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [self.reply(1, "THIS IS TOO MUCH", "YOU"), self.reply(2, "TAKE IT BACK")]},
                          {"entries": [self.reply(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY")]}]
        self.assertTrue(self.ask(0)["ok"])
        self.assertIn("YOU BASTARD! WHAT DID YOU SAY", self.saved()[0]["narration"])
        self.assertEqual(self.all_spoken().count("WHAT DID YOU SAY"), 1)

    def test_the_half_told_again_by_the_next_request_is_taken_out(self):
        self.chapter(self.split_chapter())
        self.g.answers = [{"entries": [self.reply(1, "THIS IS TOO MUCH", "YOU BASTARD! WHAT DID YOU SAY")]},
                          {"entries": [self.reply(1, "BASTARD! WHAT DID YOU SAY", "TAKE IT BACK")]}]
        with mock.patch.object(preparation, "group_size", return_value=1):
            self.ask(0)
            self.ask(1)
        self.assertEqual(self.all_spoken().count("WHAT DID YOU SAY"), 1)

    def test_a_bubble_over_three_short_pictures_is_read_whole_and_told_once(self):
        whole = scroll([(130, "WAIT FOR ME"), (560, "NEVER COME"), (610, "BACK TO THIS"), (660, "OLD HOUSE"), (710, "AT NIGHT"),
                        (760, "MY FRIEND"), (1000, "GOODBYE")], 1200, bubble_at=(330, 500, 730, 810))
        tiles = [whole.crop((0, a, W, z)) for a, z in ((0, 585), (585, 735), (735, 1200))]
        files = []
        for t in tiles:
            buf = io.BytesIO()
            t.save(buf, "PNG")
            files.append(buf.getvalue())
        self.chapter(files)
        line = "NEVER COME BACK TO THIS OLD HOUSE AT NIGHT MY FRIEND"
        self.g.answers = [{"entries": [self.reply(1, "WAIT FOR ME", line), self.reply(2), self.reply(3, "MY FRIEND", "GOODBYE")]}]
        self.assertTrue(self.ask(0)["ok"])
        said = self.all_spoken()
        self.assertEqual((said.count("MY FRIEND"), said.count("GOODBYE"), len(self.g.sent)), (1, 1, 1), said)
        self.assertTrue(all("missing_lettering" not in x for x in self.saved()))

    def test_two_bubbles_cut_at_the_same_edge_are_each_told_once(self):
        im = scroll([(500, "LOOK AT THAT")], 2000)
        from PIL import ImageDraw

        d = ImageDraw.Draw(im)
        for x, words in ((230, ("WHO", "ARE THEY")), (670, ("LEAVE", "ME ALONE"))):
            d.ellipse((x - 190, 890, x + 190, 1110), fill="white", outline="black", width=5)
            d.text((x, 970), words[0], fill="black", font=font(34), anchor="mm")
            d.text((x, 1030), words[1], fill="black", font=font(34), anchor="mm")
        self.chapter(cut(im))
        self.g.answers = [{"entries": [self.reply(1, "LOOK AT THAT", "WHO ARE THEY", "LEAVE ME ALONE"),
                                       self.reply(2, "ARE THEY", "ME ALONE")]}]
        self.assertTrue(self.ask(0)["ok"])
        said = self.all_spoken()
        self.assertEqual((said.count("ARE THEY"), said.count("ME ALONE")), (1, 1), said)
        self.assertLess(said.index("WHO ARE THEY"), said.index("LEAVE ME ALONE"))

    def test_the_same_words_said_again_in_the_next_picture_stay(self):
        im = scroll([(970, "HELP ME"), (1030, "PLEASE"), (1500, "PLEASE")], 2000, bubble_at=(330, 890, 730, 1110))
        self.chapter(cut(im))
        self.g.answers = [{"entries": [self.reply(1, "HELP ME PLEASE"), self.reply(2, "PLEASE")]}]
        self.ask(0)
        self.assertEqual(self.all_spoken().count("PLEASE"), 2)

    # -- how much goes together
    def test_thin_descriptions_make_the_next_groups_smaller_for_good(self):
        with mock.patch.object(preparation, "START_GROUP", 4), mock.patch.object(preparation, "THIN_WORDS", 17.0):
            self.assertEqual(preparation.group_size("t", 8), 4)
            for _ in range(2):
                preparation.note_quality("t", 4, 0, 25.0)
            self.assertEqual(preparation.group_size("t", 8), 8, "rich answers: more together")
            preparation.note_quality("t", 8, 0, 14.0)  # the real 8-picture answers: 14.1 and 15.3
            self.assertEqual(preparation.group_size("t", 8), 4)
            for _ in range(6):
                preparation.note_quality("t", 4, 0, 25.0)
            self.assertEqual(preparation.group_size("t", 8), 4, "8 is not tried again")

    def test_description_is_what_is_not_spoken(self):
        said = {"narration": 'He turns pale and shouts, "Run away now!" Then he falls.',
                "script": [{"speaker": None, "text": "He turns pale and shouts,"}, {"speaker": "man", "text": "Run away now!"}]}
        self.assertEqual(preparation.described(said), 8.0)

    # -- missing dialogue
    def test_a_deliberately_removed_line_is_recovered(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        parts[4] = entry(5)  # "THE DOOR IS LOCKED" left out
        self.g.answers = [{"entries": parts}, {"entries": [entry(1, self.WORDS[4])]}]
        self.assertTrue(self.ask(0)["ok"])
        got = self.saved()
        self.assertIn("THE DOOR IS LOCKED", got[4]["narration"])
        self.assertEqual([s["images"] for s in self.g.sent], [8, 2], "one request more, with only that picture and its place")

    def test_words_nobody_can_confirm_are_never_added_and_the_story_goes_on(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        parts[0] = entry(1)
        self.g.answers = [{"entries": parts}, RuntimeError("503 UNAVAILABLE. The model is overloaded.")]
        r = self.ask(0)
        self.assertTrue(r["ok"], r)
        self.assertNotIn("OPEN", r["spoken"])
        self.assertTrue(any("May be incomplete" in w and "OPEN" in w for w in r["warnings"]), r["warnings"])
        self.assertEqual(len(self.g.sent), 2, "asked once more, not again and again")

    def test_dialogue_on_the_wrong_picture_is_noticed(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        parts[2], parts[3] = entry(3, self.WORDS[3]), entry(4, self.WORDS[2])
        self.g.answers = [{"entries": parts}, {"entries": [entry(1, self.WORDS[2]), entry(2, self.WORDS[3])]}]
        self.ask(0)
        got = self.saved()
        self.assertIn(self.WORDS[2], got[2]["narration"])
        self.assertIn(self.WORDS[3], got[3]["narration"])

    def test_most_parts_doubtful_costs_no_second_request(self):
        self.chapter(self.eight())
        self.g.answers = [{"entries": [entry(i + 1) for i in range(8)]}]
        r = self.ask(0)
        self.assertTrue(r["ok"] and any("May be incomplete" in w for w in r["warnings"]), r)
        self.assertEqual(sum(bool(x["missing_lettering"]) for x in self.saved()), 8)
        self.assertEqual(len(self.g.sent), 1)

    def test_a_page_of_prose_is_not_judged_by_its_lines(self):
        from backend import lettering_check as lc

        words = [(w, 95.0) for w in "the old captain walked along the quiet harbour and".split()]
        block = {"box": [50, 50, 800, 900], "letters": 300, "size": 20, "split": False}
        page = {"cut": 1200, "joined": False, "blocks": [{**block, "words": words * 6}]}
        bubble = {"cut": 1200, "joined": False, "blocks": [{**block, "words": words}]}
        self.assertEqual(lc.check_reply([page], [[]])[0]["lost"], [])
        self.assertTrue(lc.check_reply([bubble], [[]])[0]["lost"])

    def test_two_incomplete_parts_make_the_next_groups_smaller(self):
        preparation.note_quality("b", 8, 2)
        self.assertEqual(preparation.group_size("b", 8), 4)
        preparation.note_quality("b", 4, 3)
        self.assertEqual(preparation.group_size("b", 8), 3)
        for _ in range(4):
            preparation.note_quality("b", 3, 0)
        self.assertEqual(preparation.group_size("b", 8), 8)

    # -- the stream
    def test_each_picture_is_ready_as_soon_as_its_part_arrived(self):
        self.chapter(self.eight())
        self.g.answers = [{"entries": [entry(i + 1, t) for i, t in enumerate(self.WORDS)], "gap": 0.4}]
        done = {}

        def ask(i):
            done[i] = (self.ask(i), time.monotonic())

        first = threading.Thread(target=ask, args=(0,))
        first.start()
        while not self.g.sent:
            time.sleep(0.01)
        rest = [threading.Thread(target=ask, args=(i,)) for i in (3, 6)]
        for t in rest:
            t.start()
        for t in [first, *rest]:
            t.join(30)
        self.assertEqual(len(self.g.sent), 1, "nobody asks for a picture that is on its way")
        for i, (r, at) in done.items():
            self.assertTrue(r["ok"], r)
            self.assertIn(self.WORDS[i], r["spoken"])
            self.assertLess(at - self.g.part_at[i], 0.9)
        self.assertLess(done[0][1], self.g.part_at[4], "the first voice does not wait for the whole answer")

    def test_a_broken_answer_keeps_what_was_finished_and_only_the_rest_is_asked_again(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        self.g.answers = [{"entries": parts, "break_after": 3},
                          {"entries": [entry(i + 1, t) for i, t in enumerate(self.WORDS[3:])]}]
        self.assertTrue(self.ask(0)["ok"])
        self.assertEqual([x is not None for x in self.saved()], [True] * 3 + [False] * 5)
        self.assertEqual(len(self.g.sent), 1, "no quick repeat of the whole group")
        time.sleep(0.2)
        r = self.ask(3)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.g.sent[1]["images"], 5)
        got = self.saved()
        for w, g in zip(self.WORDS, got):
            self.assertIn(w, g["narration"])

    def test_an_answer_broken_in_its_first_part_saves_nothing_and_says_why(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        self.g.answers = [{"entries": parts, "break_after": 0}, {"entries": parts, "break_after": 0}]
        r = self.ask(0)
        self.assertEqual((r["ok"], r["error_code"]), (False, "service_unavailable"))
        self.assertEqual([x for x in self.saved() if x], [])
        self.assertFalse(any(mp._narr_lock(self.sid, b, "en", "natural", "eng").locked() for b in self.pics))  # noqa: SLF001

    def test_wrong_picture_numbers_are_never_used(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        parts[0]["picture"], parts[1]["picture"] = 2, 2
        self.g.answers = [{"entries": parts}]
        self.assertEqual(self.ask(0)["error_code"], "group_reply_mismatch")
        self.assertEqual([x for x in self.saved() if x], [])

    def test_an_answer_that_never_ends_is_stopped_and_its_parts_kept(self):
        self.chapter(self.eight())
        parts = [entry(i + 1, t) for i, t in enumerate(self.WORDS)]
        self.g.answers = [{"entries": parts, "gap": 0.5}]
        with mock.patch.dict(_os.environ, {gemini_limits.TIMEOUT_ENV: "1"}):
            self.assertTrue(self.ask(0)["ok"])
            got = [x is not None for x in self.saved()]
        self.assertTrue(got[0] and not got[7], got)


class Reader(Base):
    MID = "0f" * 16

    def setUp(self):
        super().setUp()
        self.stack.enter_context(mock.patch.object(ss, "_get_page_image_bytes", side_effect=self.page))
        entry_ = SimpleNamespace(page_count=8)
        from backend.library import library_service

        self.stack.enter_context(mock.patch.object(library_service, "get", return_value=entry_))
        self.addCleanup(lambda: shutil.rmtree(ss._ai_narration_path(self.MID, "en", None).parent, ignore_errors=True))  # noqa: SLF001

    def page(self, _mid, n):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (300, 420), (n * 20, 90, 120)).save(buf, "PNG")
        return buf.getvalue(), "image/png", 300, 420

    def ask(self, page, group=8):
        return asyncio.run(ss.story_service.generate_chapter_narration(self.MID, start_page=page, end_page=page, group=group))

    def pages(self):
        preparation.wait_idle()
        return [x["page_number"] for x in ss.story_service.get_ai_narration(self.MID, "en")]

    def test_full_pages_go_in_smaller_groups_and_are_all_saved(self):
        self.g.answers = [{"entries": [entry(i, f"LINE {i}") for i in range(1, 5)]}]
        r = self.ask(1)
        self.assertTrue(r["ok"], r)
        self.assertEqual([x["page_number"] for x in r["segments"]], [1])
        self.assertEqual(self.pages(), [1, 2, 3, 4])
        self.assertEqual(self.g.sent[0]["images"], 4)
        self.assertTrue(self.ask(3)["ok"])
        self.assertEqual(len(self.g.sent), 1, "saved pages cost no request")

    def test_a_page_not_read_yet_does_not_end_the_group(self):
        """27 Dec: page 1's language was found on the page itself, the pages after it
        were not read yet - every page became a request of its own."""
        from backend import book_language

        def known(langs):
            return mock.patch.object(book_language, "page_detected", side_effect=lambda _m, p, *_a: langs.get(p))
        note = "Source language of the page text"
        self.assertIn(note, ss.source_language_note("ko", "en"))
        self.g.answers = [{"entries": [entry(i, f"LINE {i}") for i in range(1, 5)]}] * 2
        with known({1: "ko"}):
            self.assertTrue(self.ask(1)["ok"])
        self.assertEqual([s["images"] for s in self.g.sent], [4])
        self.assertNotIn(note, self.g.sent[0]["prompt"], "nothing is claimed about pages nobody has read")
        with known({5: "ko", 6: "ko", 7: "en", 8: "en"}):
            self.assertTrue(self.ask(5)["ok"])
        self.assertEqual(self.g.sent[1]["images"], 2, "a page known to be in another language begins a new request")
        self.assertIn(note, self.g.sent[1]["prompt"])

    def test_a_refused_group_is_never_blamed_on_its_first_page(self):
        no = {"refused": True}
        one = {k: v for k, v in entry(1, "LINE 1").items() if k != "picture"}
        self.g.answers = [no, {"alone": one}]
        r = self.ask(1)
        self.assertTrue(r["ok"], r)
        self.assertEqual([s["images"] for s in self.g.sent], [4, 1], "the group, then only the page that is waited for")
        self.assertEqual(self.pages(), [1])
        # Page 2 is the refused one: found with smaller groups, said for page 2 itself.
        self.g.answers = [no, no]
        r = self.ask(2)
        self.assertFalse(r["ok"], r)
        self.assertIn("content_blocked", json.dumps(r))
        self.assertEqual(r["failed_page"], 2)
        self.assertEqual([s["images"] for s in self.g.sent][2:], [2, 1])
        self.g.answers = [{"alone": one}]
        self.assertTrue(self.ask(3)["ok"], "the pages after it are free and go on")

    def test_a_page_on_its_way_is_waited_for_not_asked_again(self):
        self.g.answers = [{"entries": [entry(i, f"LINE {i}") for i in range(1, 5)], "gap": 0.3}]
        out = {}

        async def both():
            async def one(p):
                out[p] = await ss.story_service.generate_chapter_narration(self.MID, start_page=p, end_page=p, group=8)

            a = asyncio.create_task(one(1))
            while not self.g.sent:
                await asyncio.sleep(0.01)
            await asyncio.gather(a, one(4))

        asyncio.run(both())
        self.assertTrue(out[1]["ok"] and out[4]["ok"], out)
        self.assertEqual(len(self.g.sent), 1)
        self.assertEqual(self.pages(), [1, 2, 3, 4], "saving at the same time loses no page")

    def test_a_broken_answer_keeps_its_pages(self):
        parts = [entry(i, f"LINE {i}") for i in range(1, 5)]
        self.g.answers = [{"entries": parts, "break_after": 2}, {"entries": [entry(i - 2, f"LINE {i}") for i in range(3, 7)]}]
        self.assertTrue(self.ask(1)["ok"])
        self.assertEqual(self.pages(), [1, 2])
        time.sleep(0.2)
        self.assertTrue(self.ask(3)["ok"])
        self.assertEqual(self.pages(), [1, 2, 3, 4, 5, 6])

    def test_one_page_asked_alone_is_the_request_it_always_was(self):
        self.g.answers = [{"alone": {k: v for k, v in entry(1, "LINE 1").items() if k != "picture"}}]
        self.assertTrue(self.ask(1, group=1)["ok"])
        self.assertNotIn("THIS REQUEST HAS", self.g.sent[0]["prompt"])


class Books(Base):
    def test_paragraphs_that_arrived_whole_are_kept(self):
        from backend import book_translation as bt

        texts = [f"The quiet river number {i} ran past the old mill." for i in range(6)]
        sent = []

        def play(prompt, stop):
            items = json.loads(prompt.split("Paragraphs (JSON):", 1)[1].strip())
            sent.append([x["text"] for x in items])
            full = json.dumps({"paragraphs": [f"शांत नदी {x['text'].split('number ')[1][0]}" for x in items]}, ensure_ascii=False)
            yield SimpleNamespace(text=full[: full.index("शांत नदी 4") + 3] if stop else full)
            if stop:
                raise RuntimeError("503 UNAVAILABLE. The model is overloaded. Please try again later.")

        calls = iter([True, False])
        self.g.generate_content_stream = lambda *, model, contents, config: play(contents, next(calls))
        path = _testenv.DATA / "prep_tr.json" if hasattr(_testenv, "DATA") else mp.MAGIC_DIR.parent / "prep_tr.json"
        self.addCleanup(lambda: path.unlink(missing_ok=True))
        with mock.patch.object(bt, "quota_blocked", return_value=None):
            a = bt.translate_paragraphs(texts, "en", "hi", store_path=path, lock_key="t")
            self.assertFalse(a["ok"])
            time.sleep(0.2)
            b = bt.translate_paragraphs(texts, "en", "hi", store_path=path, lock_key="t")
            c = bt.translate_paragraphs(texts, "en", "hi", store_path=path, lock_key="t")
        self.assertTrue(b["ok"], b)
        self.assertEqual(sent, [texts, texts[4:]])
        self.assertEqual([p[-1] for p in b["paragraphs"]], list("012345"))
        self.assertTrue(c["cached"])


if __name__ == "__main__":
    unittest.main()
