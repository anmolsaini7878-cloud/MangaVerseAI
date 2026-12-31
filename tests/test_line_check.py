"""Every paragraph of a translation is checked by itself; good ones are used at
once and kept, bad ones are asked for once more. Invented texts, all source and
narration languages; Gemini is a stand-in, nothing is sent."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import unittest
from pathlib import Path
from unittest import mock

from backend import book_translation as bt, line_check as lc, magic_paste as mp, story_service as ss, translation as studio
from tests import test_title_check as base

SRC = {"en": "He closed the door and walked away.", "ja": "彼は扉を閉めて静かに歩き去った", "zh": "他关上门然后安静地离开了", "ko": "그는 문을 닫고 조용히 걸어갔다.",
       "es": "Cerró la puerta y se fue por la calle."}
GOOD = {"hi": "उसने दरवाज़ा बंद किया और चुपचाप चला गया।", "en": "He closed the door and walked away quietly.", "ja": "彼は扉を閉めて静かに歩き去った。", "zh": "他关上门，安静地离开了。",
        "ko": "그는 문을 닫고 조용히 걸어갔다.", "es": "Cerró la puerta y se fue por la calle."}


class OneLine(unittest.TestCase):
    def test_every_source_in_every_language(self):
        for src, line in SRC.items():
            for target, good in GOOD.items():
                if src == target:
                    continue
                self.assertIsNone(lc.problem(line, good, target, source=src), (src, target))
                self.assertEqual(lc.problem(line, line, target, source=src), "language", (src, target, "left as it was"))
                self.assertEqual(lc.problem(line, line, target, source=src, alone=True), "language", (src, target, "alone"))

    def test_a_whole_page_left_in_its_own_language(self):
        """Pictures (Manga Reader, Story Mode, Magic): no source passes for another language."""
        for target, good in GOOD.items():
            self.assertFalse(lc.wrong_language(good * 2, target), target)
            for src, line in SRC.items():
                if src != target:
                    d = {"narration": (line + " ") * 3, "dialogue": [{"text": line, "type": "spoken"}], "script": []}
                    left = ss.enforce_narration_language(d, target)
                    self.assertTrue(ss.isolate_untranslated(d, target, left) or lc.wrong_language(d["narration"], target), (src, target))

    def test_text_without_spaces_is_not_one_word(self):
        for line in ("彼は扉を閉めた", "他关上了那扇门", "그는떠났다그리고돌아오지않았다"):
            self.assertEqual(lc.problem(line, line, "hi", alone=True), "language", line)

    def test_names_and_short_cries_may_stay(self):
        for s in ("Mira", "Tom Smith", "Oh!", "Sorry, sir!"):
            self.assertIsNone(lc.problem(s, s, "hi"), s)

    def test_menus_of_a_website_are_not_story_text(self):
        for s in ("Next", "Sign Up", "Action · 2.4M", "The Knight Who Lost His Way", "New Trade: I'm Now the Slowest Baker?!", "The quiet world"):
            self.assertIsNone(lc.problem(s, s, "hi", strict=False), s)
        self.assertEqual(lc.problem(SRC["en"], SRC["en"], "hi", strict=False), "language")

    def test_part_of_a_paragraph_left_out(self):
        long = " ".join([SRC["en"]] * 12)
        self.assertEqual(lc.problem(long, GOOD["hi"], "hi"), "incomplete")
        self.assertIsNone(lc.problem(long, " ".join([GOOD["hi"]] * 12), "hi"))
        self.assertEqual(lc.problem(SRC["ja"] * 8, GOOD["en"], "en", source="ja"), "incomplete")
        self.assertIsNone(lc.problem(SRC["ja"] * 8, " ".join([GOOD["en"]] * 8), "en", source="ja"))

    def test_whole_page_in_the_wrong_language(self):
        self.assertTrue(lc.wrong_language(SRC["en"] * 2, "hi"))
        self.assertFalse(lc.wrong_language("उसका पूरा plan fail हो गया।", "hi"))
        self.assertTrue(lc.wrong_language(SRC["es"] + " " + SRC["es"], "en")); self.assertFalse(lc.wrong_language(SRC["en"] * 2, "en"))
        self.assertFalse(lc.page_left_untranslated("ドドドドド\n" + SRC["ja"], "ドドドドド\n" + GOOD["en"] * 2, "en", "ja"), "a sound word may stay")
        self.assertTrue(lc.page_left_untranslated(SRC["ja"], SRC["ja"], "hi", "ja"))


class Asked(base.Shared):  # its own tests and the title tests once more
    """The shared engine: requests, what is kept, what is ready early."""

    def lines(self, n):
        return [f"Line {i}: he closed the door and walked away." for i in range(n)]

    def hi(self, t):
        return [f"{GOOD['hi']} {x.split(':')[0][5:]}" for x in t]

    def test_only_the_bad_lines_are_asked_again(self):
        src = self.lines(5)
        self.reply = lambda t: [x if len(t) == 5 and i in (1, 3) else y for i, (x, y) in enumerate(zip(t, self.hi(t)))]
        r = self.run_it(src, "hi")
        self.assertEqual((r["ok"], r["paragraphs"]), (True, self.hi(src))); self.assertEqual(self.calls, [src, [src[1], src[3]]])
        self.assertTrue(self.run_it(src, "hi")["cached"]); self.assertEqual(self.calls, [])

    def test_a_retry_asks_only_for_what_is_missing(self):
        src = self.lines(4)
        self.reply = lambda t: [x if x == src[2] else y for x, y in zip(t, self.hi(t))]
        r = self.run_it(src, "hi")
        self.assertEqual((r["ok"], r["reason"], len(self.calls)), (False, "language", 2), "bounded: two requests")
        self.reply = self.hi
        r = self.run_it(src, "hi")
        self.assertEqual((r["paragraphs"], self.calls), (self.hi(src), [[src[2]]]))

    def test_a_paragraph_said_twice_is_not_passed_on(self):
        src = self.lines(3)
        self.reply = lambda t: self.hi([t[0], t[0], t[2]]) if len(t) == 3 else self.hi(t)
        self.assertEqual(self.run_it(src, "hi")["paragraphs"], self.hi(src)); self.assertEqual(self.calls[1], [src[1]])

    def test_paragraphs_are_ready_while_the_answer_arrives(self):
        src, seen = self.lines(4), []

        def call(prompt, key, model):
            out = self.hi(src); out[1] = src[1]
            full = json.dumps({"paragraphs": out}, ensure_ascii=False)
            if len(self.calls) == 0:
                use = bt._Arriving()
                for cut in (len(full) // 2, len(full) * 9 // 10):
                    use(full[:cut]); seen.append(bt.arrived("hi0"))
            texts = [x["text"] for x in json.loads(prompt.split("Paragraphs (JSON):")[1])]; self.calls.append(texts)
            return {"ok": True, "text": full if len(texts) == 4 else json.dumps({"paragraphs": self.hi(texts)}, ensure_ascii=False), "usage": {}}
        with mock.patch.object(bt, "_call", side_effect=call):
            r = self.run_it(src, "hi")
        self.assertEqual(seen[0][0], self.hi(src)[0]); self.assertIsNone(seen[1][1], "an untranslated line is never handed out early")
        self.assertEqual(seen[1][2], self.hi(src)[2]); self.assertEqual(r["paragraphs"], self.hi(src)); self.assertEqual(bt.arrived("hi0"), [], "nothing is left behind")

    def test_a_broken_off_answer_keeps_good_paragraphs_only(self):
        src = self.lines(4); half = json.dumps({"paragraphs": [self.hi(src)[0], src[1], self.hi(src)[2]]}, ensure_ascii=False)[:-2]
        with mock.patch.object(bt, "_call", return_value={"ok": False, "error": "timeout", "message": "no answer", "partial_text": half}):
            self.assertEqual(self.run_it(src, "hi")["error_code"], "timeout")
        self.reply = self.hi
        self.assertEqual(self.run_it(src, "hi")["paragraphs"], self.hi(src)); self.assertEqual(self.calls, [src[1:]])

    def test_magic_gives_out_what_is_ready(self):
        s = {"id": "a", "title": "", "language": "en", "reconstruction": {"order": ["b1", "b2", "b3"]},
             "blocks": [{"id": "b1", "kind": "text", "text": GOOD["hi"]}, *({"id": f"b{i}", "kind": "text", "text": SRC["en"]} for i in (2, 3))]}
        with mock.patch.object(mp, "load", return_value=s), mock.patch.dict(bt._arrived, {"magic:a:hi": [GOOD["hi"], None]}):
            u = mp.arrived_text("a", "hi")["units"]
        self.assertEqual((sorted(u), u["b1"]["source"], u["b2"]["source"]), (["b1", "b2"], "original", "translation"))


class OtherPlaces(unittest.TestCase):
    def test_a_picture_told_in_the_wrong_language_is_refused(self):
        self.assertIn("line_check.wrong_language(", Path(ss.__file__).read_text(encoding="utf-8"))

    def test_translation_studio(self):
        p = next(x for x in vars(studio).values() if isinstance(x, type) and getattr(x, "id", "") == "gemini")()
        s = mock.Mock(gemini_api_key="k", gemini_enabled=True, gemini_model="m")
        with mock.patch("backend.settings.settings_service.get", return_value=s), mock.patch.object(ss, "_gemini_generate_text") as g:
            g.return_value = {"ok": True, "text": SRC["ja"]}
            with self.assertRaisesRegex(RuntimeError, "untranslated"):
                p.translate(SRC["ja"], "ja", "hi")
            g.return_value = {"ok": True, "text": GOOD["hi"]}
            self.assertEqual(p.translate(SRC["ja"], "ja", "hi"), GOOD["hi"])


if __name__ == "__main__":
    unittest.main()
