"""Magic Copy-Paste picture groups (20 Dec): one Gemini request reads up to 3
consecutive pictures; each picture is checked and saved on its own.

Only the network call (gemini_limits.generate_content) is a STAND-IN here: the
real request builder, JSON parsing, usage counting (api_usage), per-picture
checks, caching and locks all run. Counts below are the app's own counters.
No request leaves the machine.
"""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import shutil
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import api_usage
from backend import magic_paste as mp
from backend import main as mm
from backend import preparation
from backend import story_service as ss
from backend.ocr import tesseract_available

APP = "http://localhost:5173"


def entry(n, line, **extra):
    return {"picture": n, "narration": f"Picture {n}: \"{line}\"", "summary": f"Summary {n}.",
            "dialogue": [{"speaker": None, "text": line, "translation": line, "type": "spoken"}],
            "script": [{"speaker": None, "text": f"Picture {n}: \"{line}\"", "kind": "narration"}],
            "characters": [], "cast": [], "uncertain": [], **extra}


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class Groups(unittest.TestCase):
    LINES = ("WAIT HERE", "OPEN THE GATE", "RUN NOW", "STOP IT", "LOOK UP")

    def setUp(self):
        from test_magic_paste import png

        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        files = [(f"p{i}.png", png(t)) for i, t in enumerate(self.LINES, 1)]
        self.c.post(f"/api/magic/sessions/{self.sid}/capture",
                    data={"manifest": json.dumps({"file_count": len(files)})},
                    files=[("files", (n, b, "image/png")) for n, b in files], headers={"Origin": APP})
        self.pics = [b["id"] for b in mp.reading_order(mp.load(self.sid)) if b["kind"] == "image"]
        self.sent: list[dict] = []
        self.replies: list = []

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)
        # Guard: nothing patched here may outlive the test.
        self.assertNotIsInstance(ss.settings_service.get(), SimpleNamespace)

    def fake_generate(self, client, *, model, contents, config_fields):  # noqa: ARG002 - SDK shape
        images = [p for p in contents if getattr(p, "inline_data", None) is not None]
        prompt = contents[0].text
        # The story's own pictures. The cut-outs of who says what (31 Dec, speaker_sheet.py) are one more
        # image of the SAME request and are counted in tests/test_speaker_sheet.py.
        images = images[:len(images) - prompt.count("place(s) that hold lettering")]
        self.sent.append({"images": len(images), "prompt": prompt})
        reply = self.replies.pop(0)
        return SimpleNamespace(text=json.dumps(reply), usage_metadata=SimpleNamespace(
            prompt_token_count=1000 + 300 * len(images), candidates_token_count=400 * len(images)))

    def stand_in(self):
        """Patches for the stand-in network call. Entered ONCE per test on the
        main thread: patching the same attribute from two threads at once
        would restore the wrong value and leak the stand-in into later tests."""
        from contextlib import ExitStack

        st = SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash", consent_mode="always")
        stack = ExitStack()
        stack.enter_context(mock.patch.object(ss.settings_service, "get", return_value=st))
        stack.enter_context(mock.patch.object(ss, "GEMINI_AVAILABLE", True))
        stack.enter_context(mock.patch.object(ss, "_check_consent", return_value=True))
        stack.enter_context(mock.patch.object(ss, "_genai", SimpleNamespace(Client=lambda api_key: None)))
        stack.enter_context(mock.patch.object(ss.gemini_limits, "generate_content",
                                              side_effect=lambda *a, **k: self.fake_generate(*a, **k)))
        return stack

    def run_narration(self, bid, group, patched=True):
        if not patched:
            return mp.narrate_image(self.sid, bid, "en", ai=True, group=group)
        with self.stand_in():
            return mp.narrate_image(self.sid, bid, "en", ai=True, group=group)

    def counters(self):
        row = api_usage._load()["days"].get(api_usage._today(), {}).get("story_narration", {})  # noqa: SLF001
        return {k: row.get(k, 0) for k in ("requests", "images", "cache_hits")}

    def test_three_pictures_one_request_then_cache_hits(self):
        before = self.counters()
        self.replies = [{"pictures": [entry(1, "WAIT HERE"), entry(2, "OPEN THE GATE"), entry(3, "RUN NOW")]}]
        r1 = self.run_narration(self.pics[0], 3)
        self.assertTrue(r1["ok"], r1)
        self.assertEqual((r1["group"], len(self.sent), self.sent[0]["images"]), (3, 1, 3))
        self.assertIn("THIS REQUEST HAS 3 PICTURES", self.sent[0]["prompt"])
        r2, r3 = self.run_narration(self.pics[1], 3), self.run_narration(self.pics[2], 3)
        self.assertEqual(len(self.sent), 1, "pictures 2 and 3 must come from the saved group answer")
        self.assertTrue(r2["cached"] and r3["cached"])
        self.assertIn("OPEN THE GATE", r2["spoken"])
        self.assertIn("RUN NOW", r3["spoken"])
        after = self.counters()
        self.assertEqual(after["requests"] - before["requests"], 1)
        # What was really sent: 3 story pictures and, since 31 Dec, their 3 sheets of cut-outs.
        self.assertEqual(after["images"] - before["images"], 6)
        self.assertEqual(after["cache_hits"] - before["cache_hits"], 2)

    def test_single_picture_request_is_unchanged(self):
        self.replies = [{k: v for k, v in entry(1, "WAIT HERE").items() if k != "picture"}]
        r = self.run_narration(self.pics[0], 1)
        self.assertTrue(r["ok"], r)
        self.assertEqual((r["group"], self.sent[0]["images"]), (1, 1))
        self.assertNotIn("PICTURES", self.sent[0]["prompt"].split("Return ONLY")[0][-300:])

    def test_group_stops_at_a_picture_already_narrated(self):
        self.replies = [{k: v for k, v in entry(2, "OPEN THE GATE").items() if k != "picture"}]
        self.run_narration(self.pics[1], 1)
        self.replies = [{k: v for k, v in entry(1, "WAIT HERE").items() if k != "picture"}]
        r = self.run_narration(self.pics[0], 3)
        self.assertEqual((r["group"], self.sent[1]["images"]), (1, 1))

    def test_picture_being_read_elsewhere_is_not_taken(self):
        busy = mp._narr_lock(self.sid, self.pics[1], "en", "natural", "eng")  # noqa: SLF001
        busy.acquire()
        try:
            self.replies = [{k: v for k, v in entry(1, "WAIT HERE").items() if k != "picture"}]
            r = self.run_narration(self.pics[0], 3)
        finally:
            busy.release()
        self.assertEqual((r["group"], self.sent[0]["images"]), (1, 1))

    def test_mismatched_reply_saves_nothing(self):
        two = [{k: v for k, v in entry(n, t).items() if k != "picture"} for n, t in ((1, "WAIT HERE"), (2, "OPEN THE GATE"))]
        self.replies = [{"pictures": two}]  # 2 parts for 3 pictures, and nothing says which
        r = self.run_narration(self.pics[0], 3)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "group_reply_mismatch")
        for bid in self.pics[:3]:
            b = mp._block(mp.load(self.sid), bid)  # noqa: SLF001
            self.assertIsNone(mp._narr_cache_file(self.sid, b, "en", "natural", None))  # noqa: SLF001

    def test_a_missing_part_costs_one_request_not_three(self):
        # 22 Dec: two good parts, each naming its picture, used to be thrown
        # away and all three pictures asked for again.
        self.replies = [{"pictures": [entry(1, "WAIT HERE"), entry(3, "RUN NOW")]}]
        self.assertTrue(self.run_narration(self.pics[0], 3)["ok"])
        preparation.wait_idle()  # the others are saved while the first is already read (24 Dec)
        s = mp.load(self.sid)
        saved = [mp._narr_cache_file(self.sid, mp._block(s, b), "en", "natural", None) for b in self.pics[:3]]  # noqa: SLF001
        self.assertEqual([x is not None and x.is_file() for x in saved], [True, False, True])

    def test_a_failed_part_is_not_saved_the_others_are(self):
        bad = entry(2, "OPEN THE GATE", narration="")  # empty: fails the shared check
        self.replies = [{"pictures": [entry(1, "WAIT HERE"), bad, entry(3, "RUN NOW")]}]
        self.assertTrue(self.run_narration(self.pics[0], 3)["ok"])
        preparation.wait_idle()  # the others are saved while the first is already read (24 Dec)
        s = mp.load(self.sid)
        saved = [mp._narr_cache_file(self.sid, mp._block(s, b), "en", "natural", None) for b in self.pics[:3]]  # noqa: SLF001
        self.assertEqual([x is not None and x.is_file() for x in saved], [True, False, True])
        # Picture 2 is then read on its own (a new request), never guessed.
        self.replies = [{k: v for k, v in entry(2, "OPEN THE GATE").items() if k != "picture"}]
        r2 = self.run_narration(self.pics[1], 3)
        self.assertTrue(r2["ok"] and not r2["cached"])
        self.assertEqual(self.sent[1]["images"], 1)  # picture 3 is saved, so it does not join

    def test_gemini_is_told_how_the_page_is_read_as_in_story_mode(self):
        """31 Dec, real answer: on two manga pages of five the reply was told before the question. The app knew the
        order (right to left, its own reading was right) and Story Mode sent it, Magic Copy-Paste did not."""
        from backend.ocr_service import ORDER_NOTE

        words = ("TIDE IS COMING", "I CAN SWIM", "IT IS HEAVY", "NOT WITHOUT IT")
        blocks = [{"order": i, "text": t, "kind": "dialogue", "panel": (i - 1) // 2, "box": [10, 10 * i, 90, 10 * i + 8]} for i, t in enumerate(words, 1)]
        read = {"text": "\n".join(words), "lang": "eng", "read_as": "eng", "confidence": 95.0, "notes": [ORDER_NOTE],
                "layout": {"blocks": blocks, "direction": "rtl", "panels": 2}}
        swapped = entry(1, "x", dialogue=[{"speaker": None, "text": words[i], "translation": words[i], "type": "spoken"} for i in (1, 0, 3, 2)],
                        narration=" ".join(f"\"{words[i]}\"" for i in (1, 0, 3, 2)), script=[])
        for group in (1, 2):
            with self.subTest(group=group), mock.patch.object(mp, "image_ocr", return_value=read):
                shutil.rmtree(mp.MAGIC_DIR / self.sid / "cache", ignore_errors=True); self.sent.clear()
                self.replies = [{k: v for k, v in swapped.items() if k != "picture"}] if group == 1 else [{"pictures": [swapped, {**swapped, "picture": 2}]}]
                r = self.run_narration(self.pics[0], group)
                self.assertEqual(self.sent[0]["prompt"].count("panels read right to left"), group)
                self.assertRegex(self.sent[0]["prompt"], r"1\. panel 1, speech: TIDE IS COMING\n2\. panel 1, speech: I CAN SWIM")
                self.assertTrue(any("order differs" in w for w in r.get("warnings") or []), r)  # and it is seen when the answer has it otherwise
        # A reading whose order is not certain: only how the chapter is read, when that is known.
        s, b = mp.load(self.sid), next(x for x in mp.load(self.sid)["blocks"] if x["id"] == self.pics[0])
        for direction, sure, says in (("rtl", 0.87, "RIGHT comes first"), ("ltr", 0.9, "LEFT comes first"), ("rtl", 0.3, "")):
            s["reconstruction"]["layout"].update(direction=direction, direction_confidence=sure, view="pages")
            with mock.patch.object(mp, "image_ocr", return_value={**read, "confidence": 40.0}):
                job = mp._picture_job(self.sid, s, b, "en", "natural", "eng")  # noqa: SLF001
            self.assertEqual((says in job["way"], bool(job["way"]), job["ordered"]), (True, bool(says), False), direction)
            self.assertEqual(job["scope"], "")  # what a saved narration is found by does not change

    def test_each_part_gets_the_same_checks_as_a_page(self):
        guess = entry(2, "OPEN THE GATE", narration="The angry man shouts, \"OPEN THE GATE\"")
        self.replies = [{"pictures": [entry(1, "WAIT HERE"), guess, entry(3, "RUN NOW")]}]
        self.run_narration(self.pics[0], 3)
        r2 = self.run_narration(self.pics[1], 1)
        self.assertTrue(any("Check gender" in w for w in r2.get("warnings") or []), r2)

    def test_two_requests_never_wait_on_each_other(self):
        # Picture 1's group takes picture 2; a request for picture 2 at the same
        # time waits for it and then reads the saved part (one Gemini request).
        gate = threading.Event()
        orig = self.fake_generate

        def slow(*a, **k):
            gate.wait(5)
            return orig(*a, **k)

        self.fake_generate = slow  # type: ignore[method-assign]
        self.replies = [{"pictures": [entry(1, "WAIT HERE"), entry(2, "OPEN THE GATE"), entry(3, "RUN NOW")]}]
        res = {}
        with self.stand_in():
            t = threading.Thread(target=lambda: res.setdefault("a", self.run_narration(self.pics[0], 3, False)))
            t.start()
            for _ in range(100):
                if self.sent or mp._narr_lock(self.sid, self.pics[1], "en", "natural", "eng").locked():  # noqa: SLF001
                    break
                threading.Event().wait(0.05)
            t2 = threading.Thread(target=lambda: res.setdefault("b", self.run_narration(self.pics[1], 3, False)))
            t2.start()
            gate.set()
            t.join(30)
            t2.join(30)
        self.assertTrue(res["a"]["ok"] and res["b"]["ok"])
        self.assertTrue(res["b"]["cached"])
        self.assertEqual(len(self.sent), 1)

    def test_api_rejects_bad_group(self):
        r = self.c.post(f"/api/magic/sessions/{self.sid}/blocks/{self.pics[0]}/narration",
                        json={"lang": "en", "ai": False, "group": 9}, headers={"Origin": APP})
        self.assertEqual(r.status_code, 422)
