"""Drawn sounds (28 Dec): known as sounds also when they are read clearly, spoken
or not as the reader chose, and never taken out of the stored text."""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import unittest
import uuid
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

from backend import line_ocr as lo
from backend import page_order as po
from backend.ocr_service import OcrPageResult, ocr_service
from backend.settings import Settings, settings_service
from backend.story_service import story_service

ART = np.zeros((200, 200), bool)  # nothing light: open artwork


def kind(text, high, light=ART, conf=98.0):
    return po._kind({"text": text, "l": 40, "t": 40, "r": 160, "b": 40 + high, "confidence": conf, "glyph": high}, light, 1.0, light.size, 10)[0]


class Kinds(unittest.TestCase):
    def test_a_sound_read_clearly_is_a_sound(self):
        for t in ("BZZZIIOO", "छप छप", "짝짝", "パチパチ"):
            self.assertEqual(kind(t, 30), "sfx", t)

    def test_what_is_no_sound(self):
        self.assertNotEqual(kind("NO!", 11), "sfx", "as small as the dialogue")
        self.assertNotEqual(kind("!…\n돌아와..", 30), "sfx", "real page: 'come back' is said")
        self.assertNotEqual(kind("What?", 30), "sfx")
        self.assertNotEqual(kind("I will never give up on you", 30), "sfx", "a sentence")
        bubble = ART.copy()
        bubble[30:82, 30:172] = True
        self.assertNotEqual(kind("SORRY!", 30, bubble), "sfx", "a shout in a bubble is dialogue")


class Spoken(unittest.TestCase):
    TEXT = "Look out!\n\nBOOM\n\nAre you\nall right?"
    LAYOUT = {"blocks": [{"text": "Look out!", "kind": "dialogue"}, {"text": "BOOM", "kind": "sfx"},
                         {"text": "Are you\nall right?", "kind": "dialogue"}]}

    def without(self, text, layout=None):
        page = OcrPageResult(page_number=1, text=text, source="ocr", layout=layout or self.LAYOUT)
        with mock.patch.object(ocr_service, "_load_cache", return_value=page):
            got = story_service._without_sounds("x", 1, text)
        self.assertEqual(page.text, text, "the stored text stays")
        return got

    def test_only_the_sound_goes(self):
        self.assertEqual(self.without(self.TEXT), "Look out!\n\nAre you\nall right?")

    def test_a_corrected_line_and_a_page_without_layout_stay(self):
        self.assertEqual(self.without("Look out!\n\nBOOM, he said"), "Look out!\n\nBOOM, he said")
        self.assertEqual(self.without(self.TEXT, {"blocks": []}), self.TEXT)

    def test_a_sound_not_read_clearly_is_shown_and_not_said(self):
        lay = {"blocks": [{"text": "大大だ", "kind": "sfx", "confidence": 59}, {"text": "パチパチ", "kind": "sfx", "confidence": 99},
                          {"text": "Eh", "kind": "dialogue", "confidence": 55}]}
        page = OcrPageResult(page_number=1, text="", source="ocr", layout=lay)
        with mock.patch.object(ocr_service, "_load_cache", return_value=page):
            self.assertEqual(story_service._without_sounds("x", 1, "大大だ\nパチパチ\nEh", unclear_only=True), "パチパチ\nEh")

    def test_a_word_inside_dialogue_is_never_cut_out(self):
        self.assertEqual(self.without("The BOOM was loud"), "The BOOM was loud")

    def test_spoken_unless_the_reader_says_no(self):
        self.assertTrue(Settings().narrate_sound_effects)
        self.assertTrue(Settings.from_dict({}).narrate_sound_effects, "settings saved before: as always")
        mid = uuid.uuid4().hex
        page = OcrPageResult(page_number=1, text=self.TEXT, source="ocr", layout=self.LAYOUT)
        entry = SimpleNamespace(page_count=1)
        clean = {1: SimpleNamespace(clean_text=self.TEXT)}
        with mock.patch("backend.library.library_service.get", return_value=entry), \
                mock.patch("backend.content_filter.clean_manga_pages", return_value=clean), \
                mock.patch.object(ocr_service, "_load_cache", return_value=page), \
                mock.patch("backend.book_language.resolve_source", return_value={"family": "en"}), \
                mock.patch("backend.book_language.page_detected", return_value=None):
            for on, want in ((True, self.TEXT), (False, "Look out!\n\nAre you\nall right?")):
                with mock.patch.object(settings_service, "get", return_value=Settings(narrate_sound_effects=on)):
                    self.assertEqual([s.text for s in story_service.generate_segments_from_ocr(mid)], [want])


class LanguageOfThePage(unittest.TestCase):
    """What the readers say line by line -> the page's languages."""

    def found(self, lines):
        page = SimpleNamespace(boxes=[lo.Box((10, 40 * i, 200, 40 * i + 30)) for i in range(len(lines))])
        page.line = lambda which, b: lines[b[1] // 40].get(which, ("", 0.0))
        page.best = lambda which, b, more=None: (*page.line(which, b), lines[b[1] // 40].get("agree", True))
        with mock.patch.object(lo, "_page", return_value=page), mock.patch("backend.ocr.available_languages", return_value=["eng", "kor", "jpn"]):
            r = lo._languages(Image.new("RGB", (10, 10)), None)
        return r and r["languages"]

    KO = {"korean": ("나는 절대 포기하지 않아", .99)}

    def test_drawn_korean_claps_are_not_japanese(self):
        self.assertEqual(self.found([self.KO, {"cjk": ("ストストスト", .97)}, {"cjk": ("ススストスト", .95)}]), ["ko"])

    def test_real_japanese_beside_korean_stays(self):
        self.assertEqual(set(self.found([self.KO, {"cjk": ("ここで何をしているの", .99)}])), {"ko", "ja"})

    def test_hangul_seen_in_artwork_does_not_make_a_korean_page(self):
        """A real English page (two scraps of art, 87 and 88 %, another word in every cut)."""
        self.assertIsNone(self.found([{"korean": ("다람브", .88), "agree": False}, {"korean": ("람초", .87), "agree": False}]))
        self.assertEqual(self.found([{"korean": ("어디 가세요", .88), "agree": True}]), ["ko"])


class LookedAtFromNear(unittest.TestCase):
    """Only what is read clearly comes out of a region nobody could read."""

    def look(self, found, spelled, own=lo.EAST):
        p = lo.Page.__new__(lo.Page)
        p.rgb = Image.new("RGB", (400, 400), "white")
        with mock.patch.object(lo, "_find", return_value=[lo.Box(b) for b in found]), \
                mock.patch.object(lo, "_spell", side_effect=[[(c, s) for c in t] for t, s in spelled]):
            return [(tuple(b), t) for b, t, _c in p.look_inside("cjk", lo.Box((100, 50, 300, 250)), own)]

    def test_clear_words_at_their_place(self):
        got = self.look([(10, 10, 60, 40), (80, 10, 130, 40), (10, 80, 60, 110)], [("パチパチ", 1.0), ("パチパチ", .99), ("ル", 1.0), ("パチは", .7)])
        self.assertEqual(got, [((110, 60, 160, 90), "パチパチ")])

    def test_two_cuts_must_say_the_same(self):
        self.assertEqual(self.look([(10, 10, 60, 40)], [("짝짱", .95), ("짝짝", .95)], lo.HANGUL), [])

    def test_only_the_pages_own_script(self):
        """A real Korean page: drawn claps came back as Japanese ones."""
        self.assertEqual(self.look([(10, 10, 60, 40)], [("スト", .99), ("スト", .99)], lo.HANGUL), [])

    def test_nothing_clear_nothing_said(self):
        self.assertEqual(self.look([(10, 10, 60, 40)], [("자정여", .4)]), [])


if __name__ == "__main__":
    unittest.main()
