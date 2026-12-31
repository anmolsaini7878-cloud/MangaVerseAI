"""Titles, headings and metadata may stay unchanged; story text may not.
One rule for every reader (Magic Copy-Paste, Books). All names are invented;
Gemini is a stand-in, nothing is sent."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backend import book_translation as bt, books, magic_paste as mp, title_lines as tl
from tests.test_books_epub import make_epub

OWN = {"hi": "वह चुपचाप घर लौट आया।", "ja": "彼は静かに家へ帰った。", "zh": "他安静地回家了。", "ko": "그는 조용히 집으로 돌아갔다.",
       "es": "Volvió a casa en silencio.", "en": "He went home quietly."}
STORY = "He went home quietly and closed the door."
# (line, marked by the page) from different kinds of works
TITLES = [("Garden of Ashes - 006 The Wanderer", True), ("The Long Road Home", True), ("Vol. 3 Chapter 12 - Silver Rain", False),
          ("Episode 41", False), ("Author: Mira Holt", False), ("Torre de Sal - Capítulo 9", True), ("WINTER KING", True), ("What Is Love?", True)]
NOT_TITLES = [(STORY, False), (STORY, True), ("RUN AWAY NOW", False), ("Tom Smith", False), ("Tom, come with me", False), ('"The Return"', True),
              ("I have 3 apples", False), ("Room 12 was empty that night", False), ("He never came back to the village.", True), ("x" * 200, True)]


class Rule(unittest.TestCase):
    def test_what_is_a_title(self):
        for t, marked in TITLES:
            self.assertTrue(tl.is_title(t, marked=marked), t)
        for t, marked in NOT_TITLES:
            self.assertFalse(tl.is_title(t, marked=marked), t)

    def test_known_names_of_any_book(self):
        for book, section in (("Garden of Ashes", "Chapter 5: The Pale Door"), ("灰の庭", "第五章 白い扉"), ("Torre de Sal", "Parte II")):
            self.assertTrue(tl.is_title(book, known=(book, section)))
            self.assertTrue(tl.is_title(section, known=(book, section)))
            self.assertFalse(tl.is_title("Come back here with me", known=(book, section)))
        self.assertTrue(tl.is_title("The Pale Door", known=("Chapter 5: The Pale Door",)))
        self.assertFalse(tl.is_title("Door", known=("Chapter 5: The Pale Door",)), "one word of a title is not the title")

    def test_kept_means_the_same_title(self):
        self.assertTrue(tl.kept_as_title("Garden of Ashes - 006", "Garden of Ashes: 006"))
        self.assertTrue(tl.kept_as_title("灰の庭", "Garden of Ashes"), "a name in Latin letters")
        self.assertFalse(tl.kept_as_title("Garden of Ashes - 006", "Sorry, I cannot translate this"))
        self.assertFalse(tl.kept_as_title("Garden of Ashes - 006", ""))


class Shared(unittest.TestCase):
    """The shared engine, for every narration language."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.calls: list[list[str]] = []
        self.log: list[dict] = []
        s = SimpleNamespace(gemini_api_key="k", gemini_enabled=True, gemini_model="m1")
        self.p = [mock.patch.object(bt, "settings_service", SimpleNamespace(get=lambda: s)), mock.patch.object(bt.ss, "GEMINI_AVAILABLE", True),
                  mock.patch.object(bt.gemini_quota, "status", return_value={"state": "ok"}), mock.patch.object(bt, "_call", side_effect=self.call),
                  mock.patch("backend.narration_log.event", side_effect=lambda name, **f: self.log.append({"event": name, **f}))]
        for p in self.p:
            p.start()

    def tearDown(self):
        for p in reversed(self.p):
            p.stop()
        self.tmp.cleanup()

    def call(self, prompt, key, model):
        texts = [x["text"] for x in json.loads(prompt.split("Paragraphs (JSON):")[1])]
        self.calls.append(texts)
        r = self.reply(texts)
        return {"ok": True, "text": r if isinstance(r, str) else json.dumps({"paragraphs": r}, ensure_ascii=False), "usage": {}}

    def run_it(self, paras, target, headings=(), n=0, **kw):
        self.calls.clear(); self.log.clear()
        return bt.translate_paragraphs(paras, "en", target, store_path=Path(self.tmp.name) / f"{target}{n}.json", lock_key=f"{target}{n}", headings=headings, **kw)

    def test_a_title_alone_is_used_in_every_language_without_a_request(self):
        self.reply = lambda t: t
        for lang in ("hi", "ja", "zh", "ko", "es"):
            for n, (t, marked) in enumerate(TITLES):
                r = self.run_it([t], lang, [0] if marked else [], n)
                self.assertTrue(r["ok"], (lang, t, r)); self.assertEqual((r["paragraphs"], len(self.calls)), ([t], 0), "nothing to translate: no request")
                self.assertTrue(self.run_it([t], lang, [0] if marked else [], n)["cached"]); self.assertEqual(self.calls, [])

    def test_story_text_left_untranslated_is_refused_everywhere(self):
        self.reply = lambda t: t
        for lang in ("hi", "ja", "zh", "ko", "es"):
            for n, (t, marked) in enumerate([(STORY, False), (STORY, True), ("Come with me before the storm gets here", False)]):
                r = self.run_it([t], lang, [0] if marked else [], n)
                self.assertEqual((r["ok"], r.get("error_code"), r.get("reason"), len(self.calls)), (False, "bad_translation", "language", 1), (lang, t))

    def test_a_title_does_not_let_the_story_through(self):
        title = TITLES[0][0]
        self.reply = lambda t: t
        r = self.run_it([title, STORY], "hi", [0])
        self.assertEqual((r["ok"], r["reason"]), (False, "language"))
        self.assertEqual(self.calls, [[title, STORY], [STORY]], "only the sentence is asked for once more")
        self.reply = lambda t: [OWN["hi"] if x == STORY else x for x in t]
        r = self.run_it([title, STORY], "hi", [0], 1)
        self.assertEqual((r["paragraphs"], len(self.calls)), ([title, OWN["hi"]], 1))

    def test_a_title_the_voice_cannot_say_is_still_refused(self):
        self.reply = lambda t: t
        self.assertEqual(self.run_it(["灰の庭と白い扉の物語"], "en", [0])["reason"], "language")
        self.assertEqual(self.run_it(["灰の庭 白い扉の物語"], "hi", [0])["reason"], "language")

    def test_every_paragraph_of_a_group_counts(self):
        for lang, own in OWN.items():
            src = [STORY, "Tom Smith", "Another plain sentence was here."]
            self.assertEqual(bt.bad_lines(src, [own, "Tom Smith", own + "!"], lang, [False] * 3, source="en"), {}, lang)
            if lang != "en":
                self.assertEqual(sorted(bt.bad_lines(src, [own, src[1], src[2]], lang, [False] * 3, source="en")), [2], (lang, "one sentence left over"))
                self.assertIn(0, bt.bad_lines(src, src, lang, [False] * 3, source="en"), lang)

    def test_cut_or_miscounted_answers_are_named_and_refused(self):
        for reply, why in (('{"paragraphs": ["Garden of', "format"), ("", "format"), ("no json", "format"), ('{"paragraphs": ["a", "b"]}', "count"),
                           ('{"paragraphs": []}', "count"), ('{"paragraphs": [""]}', "count")):
            self.reply = lambda t, r=reply: r
            r = self.run_it([STORY], "hi")
            self.assertEqual((r["ok"], r["reason"]), (False, why), reply)
            self.assertEqual(self.log, [{"event": "reply_refused", "reason": why, "paragraphs": 1, "titles": 0, "refused": 1}], "the reason, never the text")

    def test_saved_translations_stay_valid(self):
        self.reply = lambda t: [OWN["hi"]] * len(t)
        self.assertTrue(self.run_it([STORY], "hi")["ok"])
        self.assertTrue(self.run_it([STORY], "hi", title="Another Name")["cached"]); self.assertEqual(self.calls, [])

    def test_books(self):
        with mock.patch.object(books, "BOOKS_DIR", Path(self.tmp.name) / "books"):
            bid = books.store_epub(make_epub(), "t.epub")[0]["book_id"]
            book = books._load(bid)
            for name in ("Garden of Ashes", "The Salt Tower"):
                book["chapters"][1] = {"title": name, "paragraphs": [name]}
                with mock.patch.object(books, "_load", return_value=book):
                    self.reply = lambda t: t
                    r = bt.translate_section(bid, 1, "hi"); self.assertEqual((r["ok"], r.get("paragraphs")), (True, [name]))
                    book["chapters"][1]["paragraphs"] = [STORY]
                    self.assertEqual(bt.translate_section(bid, 1, "hi")["reason"], "language")

    def test_magic_copy_paste(self):
        self.reply = lambda t: t
        for lang_of_page in ("en", "zh", "ko"):
            for kind, ok in (("heading", True), ("text", False)):
                line = "Garden of Ashes - 006 The Wanderer" if ok else STORY
                s = {"id": "a", "title": "", "language": lang_of_page, "blocks": [{"id": "b1", "kind": kind, "text": line}], "reconstruction": {"order": ["b1"]}}
                d = Path(self.tmp.name) / f"{lang_of_page}{kind}"
                with mock.patch.object(mp, "load", return_value=s), mock.patch.object(mp, "_dir", return_value=d), \
                        mock.patch.object(mp, "session_source_language", return_value=(lang_of_page, "")):
                    r = mp.prepare_text("a", "hi", True)
                self.assertEqual((r["ok"], r["units"]["b1"]["spoken"]), (ok, line if ok else None), (lang_of_page, kind))


if __name__ == "__main__":
    unittest.main()
