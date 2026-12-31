"""Narration engine (15 Dec 2026): shared character memory, ordered page
segments, OCR layout reference, per-page language and Chinese script in
translation.

Simulated Gemini only (no network, no key, no quota). These tests prove the
engine's rules and wiring, NOT the quality of real narration.
"""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401 -- data isolation; must precede backend imports

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from backend import book_language as bl
from backend import book_translation as bt
from backend import character_memory as cm
from backend import magic_paste as mp
from backend import main as mm
from backend import ocr_service as o
from backend import story_intel as si
from backend import story_service as ss
from backend import translation as tr
from backend import user_data
from backend.settings import settings_service

MID = "c" * 32


# ---------------------------------------------------------------------------
# Character memory rules
# ---------------------------------------------------------------------------

class CharacterRules(unittest.TestCase):
    def names(self, mem):
        return {v["name"]: v["level"] for v in mem["names"]}

    def test_two_distinct_pages_make_an_established_candidate(self):
        mem = cm.build([], [(1, "Lin Yun"), (3, "Lin Yun")])
        self.assertEqual(self.names(mem), {"Lin Yun": "established"})
        self.assertEqual(mem["names"][0]["pages"], [1, 3])

    def test_repeats_on_one_page_do_not_count(self):
        self.assertEqual(cm.build([], [(2, "Mira"), (2, "Mira"), (2, "mira")])["names"], [])

    def test_one_page_names_descriptions_and_placeholders_are_not_used(self):
        obs = [(1, "Kael"), (1, "the girl"), (2, "the girl"), (1, "Senior Doctor"), (2, "Senior Doctor"),
               (1, "unknown"), (2, "Unknown"), (1, "boy with lamp (Makoto)"), (2, "boy with lamp (Makoto)")]
        self.assertEqual(cm.build([], obs)["names"], [])

    def test_lower_case_descriptions_are_not_names(self):
        """Measured on a real saved narration: "Medical graduates" was given as a speaker."""
        obs = [(p, n) for p in (1, 2) for n in ("Medical graduates", "Hiramatsu sensei", "Anne de Winter", "old man")]
        self.assertEqual(sorted(self.names(cm.build([], obs))), ["Anne de Winter", "Hiramatsu sensei"])

    def test_same_words_in_another_order_are_one_name(self):
        """Measured on a real saved narration: Hayato Takigawa / Takigawa Hayato."""
        obs = [(3, "Hayato Takigawa"), (5, "Hayato Takigawa"), (6, "Hayato Takigawa"),
               (9, "Takigawa Hayato"), (10, "Takigawa Hayato")]
        mem = cm.build([], obs)
        self.assertEqual([(v["name"], v.get("aliases")) for v in mem["names"]],
                         [("Hayato Takigawa", ["Takigawa Hayato"])])
        self.assertIn("also written Takigawa Hayato: use Hayato Takigawa", cm.prompt_block(mem))
        trusted = cm.build([{"name": "Takigawa Hayato", "level": "owner"}], obs)
        self.assertEqual([v["name"] for v in trusted["names"]], ["Takigawa Hayato"], "the reader's order wins")

    def test_trust_order_owner_then_confirmed_then_established(self):
        trusted = [{"name": "Saito", "level": "confirmed", "pages": [1]},
                   {"name": "Saito", "level": "owner"}, {"name": "Aoi", "level": "confirmed", "pages": [2]}]
        mem = cm.build(trusted, [(4, "Ren"), (5, "Ren")])
        self.assertEqual([(v["name"], v["level"]) for v in mem["names"]],
                         [("Saito", "owner"), ("Aoi", "confirmed"), ("Ren", "established")])

    def test_a_guess_never_overrides_a_trusted_spelling(self):
        mem = cm.build([{"name": "Lin Yun", "level": "owner"}], [(1, "Lin Yuen"), (2, "Lin Yuen"), (3, "Lin Yuen")])
        self.assertEqual(self.names(mem), {"Lin Yun": "owner"})

    def test_conflicting_candidates_stay_unresolved(self):
        mem = cm.build([], [(1, "Lin Yun"), (2, "Lin Yun"), (3, "Lin Yuen"), (4, "Lin Yuen"), (5, "Hana"), (6, "Hana")])
        self.assertEqual(self.names(mem), {"Hana": "established"})
        self.assertEqual(mem["unresolved"], [["Lin Yuen", "Lin Yun"]])
        block = cm.prompt_block(mem)
        self.assertIn("Unresolved", block)
        self.assertIn("Lin Yuen / Lin Yun", block)
        # Clearly different names are not a conflict.
        self.assertEqual(cm.build([], [(1, "Jiwoo"), (2, "Jiwoo"), (3, "Hana"), (4, "Hana")])["unresolved"], [])

    def test_only_confirmed_relationships_between_known_names(self):
        rel = [{"a": "Aoi", "b": "Ren", "relation": "sisters", "certainty": "confirmed"},
               {"a": "Aoi", "b": "Ren", "relation": "rivals", "certainty": "uncertain"},
               {"a": "Aoi", "b": "Zed", "relation": "friends", "certainty": "confirmed"}]
        mem = cm.build([{"name": "Aoi", "level": "confirmed"}, {"name": "Ren", "level": "owner"}], [], rel)
        self.assertEqual(mem["relations"], [{"a": "Aoi", "b": "Ren", "relation": "sisters"}])

    def test_devanagari_and_cjk_names_work(self):
        mem = cm.build([], [(1, "सैतो"), (2, "सैतो"), (1, "林云"), (4, "林云")])
        self.assertEqual(set(self.names(mem)), {"सैतो", "林云"})

    def test_empty_memory_gives_no_block(self):
        self.assertEqual(cm.prompt_block(cm.build([], [])), "")
        self.assertEqual(cm.prompt_block(None), "")

    def test_block_says_never_add_and_needs_page_evidence(self):
        block = cm.prompt_block(cm.build([{"name": "Aoi", "level": "owner"}], []))
        self.assertIn("never add a character because it is listed", block)
        self.assertIn("only with evidence on this page", block)
        self.assertIn("- Aoi (confirmed by the reader)", block)

    def test_cap(self):
        obs = [(p, f"Name{chr(65 + i)}{chr(65 + i)}x") for i in range(26) for p in (1, 2)]
        self.assertLessEqual(len(cm.build([], obs)["names"]), cm.MAX_NAMES)


class CharacterSourcesForABook(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.story = Path(self._tmp.name)
        self.doc: dict = {}
        self.mem = {"characters": [], "relationships": []}
        self._ps = [mock.patch.object(user_data, "get_book", side_effect=lambda _m: self.doc),
                    mock.patch.object(si, "get_memory", side_effect=lambda _m: self.mem)]
        for p in self._ps:
            p.start()

    def tearDown(self):
        for p in self._ps:
            p.stop()
        self._tmp.cleanup()

    def save(self, lang, items, style=""):
        d = self.story / MID
        d.mkdir(parents=True, exist_ok=True)
        (d / f"ai_narration_{lang}{'_' + style if style else ''}.json").write_text(
            json.dumps(items, ensure_ascii=False), encoding="utf-8")

    def test_names_come_from_the_same_narration_language_only(self):
        self.save("en", [{"page_number": 1, "script": [{"speaker": "Saito", "text": "Hi"}]},
                         {"page_number": 2, "characters": ["Saito"]}])
        self.save("hi", [{"page_number": 1, "script": [{"speaker": "सैतो", "text": "नमस्ते"}]},
                         {"page_number": 3, "script": [{"speaker": "सैतो", "text": "चलो"}]}])
        en = cm.for_manga(MID, "en", story_dir=self.story)
        hi = cm.for_manga(MID, "hi", story_dir=self.story)
        self.assertEqual([v["name"] for v in en["names"]], ["Saito"])
        self.assertEqual([v["name"] for v in hi["names"]], ["सैतो"])

    def test_styles_of_one_language_count_together(self):
        self.save("en", [{"page_number": 1, "characters": ["Mira"]}])
        self.save("en", [{"page_number": 2, "characters": ["Mira"]}], style="horror")
        self.assertEqual([v["name"] for v in cm.for_manga(MID, "en", story_dir=self.story)["names"]], ["Mira"])

    def test_reader_entries_and_story_memory_are_trusted(self):
        self.doc = {"pronunciations": [{"term": "Kael", "say_as": "Kay-el"}]}
        self.mem = {"characters": [{"name": "Aoi", "certainty": "confirmed", "pages": [2]},
                                   {"name": "Ren", "certainty": "uncertain", "pages": [3]},
                                   {"name": "Hiro", "certainty": "uncertain", "pages": [4], "edited_by_user": True}],
                    "relationships": []}
        mem = cm.for_manga(MID, "en", story_dir=self.story)
        self.assertEqual({v["name"]: v["level"] for v in mem["names"]},
                         {"Kael": "owner", "Hiro": "owner", "Aoi": "confirmed"},
                         "an uncertain AI memory entry is not trusted")


class ReaderEditsAreKept(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._p = mock.patch.object(si, "_story_dir", return_value=Path(self._tmp.name))
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def test_edits_are_marked_and_unchanged_items_are_not(self):
        si._save_memory(MID, {**si.get_memory(MID), "characters": [
            {"name": "Aoi", "pages": [1], "certainty": "confirmed"}]}, backup=False)
        mem = si.edit_memory(MID, {"characters": [{"name": "Aoi", "pages": [1], "certainty": "confirmed"},
                                                  {"name": "Ren", "pages": [2], "certainty": "confirmed"}]})
        flags = {c["name"]: bool(c.get("edited_by_user")) for c in mem["characters"]}
        self.assertEqual(flags, {"Aoi": False, "Ren": True})
        # A later edit that sends Ren back unchanged (without the flag) keeps it trusted.
        mem = si.edit_memory(MID, {"characters": [{"name": "Aoi", "pages": [1], "certainty": "confirmed"},
                                                  {"name": "Ren", "pages": [2], "certainty": "confirmed"}]})
        self.assertTrue(next(c for c in mem["characters"] if c["name"] == "Ren").get("edited_by_user"))

    def test_ai_update_cannot_rename_or_drop_a_reader_name(self):
        old = {"characters": [{"name": "Lin Yun", "pages": [1], "certainty": "confirmed", "edited_by_user": True}]}
        new = {"characters": [{"name": "Lin Yuen", "pages": [3], "certainty": "uncertain"},
                              {"name": "lin yun", "pages": [2], "certainty": "uncertain", "description": "AI"}]}
        out = si._keep_user_characters(old, new)
        mine = out["characters"][0]
        self.assertEqual((mine["name"], mine["certainty"], mine["pages"], mine["edited_by_user"]),
                         ("Lin Yun", "confirmed", [1, 2], True))
        self.assertEqual([c["name"] for c in out["characters"]], ["Lin Yun", "Lin Yuen"],
                         "the AI's other spelling stays only as an untrusted, uncertain entry")


# ---------------------------------------------------------------------------
# Narrator prompt: character block, OCR layout reference
# ---------------------------------------------------------------------------

def _run_narrator(reply=None, cached=None, ocr_text="", lang="en", **kw):
    captured = {}

    def fake_json(**k):
        captured["prompt"] = k["prompt"]
        return reply or {"narration": "Rain falls.", "dialogue": []}

    st = SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash")
    with mock.patch.object(ss.settings_service, "get", return_value=st), \
            mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
            mock.patch.object(ss, "_check_consent", return_value=True), \
            mock.patch.object(ss, "_get_page_image_bytes", return_value=(b"IMG", "image/jpeg", 800, 1200)), \
            mock.patch.object(ss, "_gemini_generate_json", side_effect=fake_json), \
            mock.patch.object(o.ocr_service, "_load_cache", return_value=cached):
        res = ss._gemini_narrate_page(MID, 3, ocr_text, lang=lang, total_pages=10, **kw)
    return captured["prompt"], res


OCR = "東京、1999\n\n待って！\n\n行くぞ"


def _layout_cache(conf=88.0, ordered=True):
    layout = {"direction": "rtl", "panels": 2, "blocks": [
        {"order": 1, "text": "東京、1999", "panel": 0, "kind": "caption"},
        {"order": 2, "text": "待って！", "panel": 0, "kind": "dialogue"},
        {"order": 3, "text": "行くぞ", "panel": 1, "kind": "dialogue"}],
        "uncertain": [{"blocks": [2, 3], "why": "this text crosses a panel border; read with the nearest panel"}]}
    notes = [o.ORDER_NOTE] if ordered else []
    return o.OcrPageResult(page_number=3, text=OCR, lang="jpn", confidence=conf, notes=notes, layout=layout)


class NarratorInputs(unittest.TestCase):
    def test_character_block_is_added_only_when_given(self):
        base, _ = _run_narrator()
        same, _ = _run_narrator(known_characters="")
        self.assertEqual(base, same)
        block = cm.prompt_block(cm.build([{"name": "Aoi", "level": "owner"}], []))
        p, _ = _run_narrator(known_characters=block)
        self.assertIn(block, p)
        self.assertLess(p.index(block), p.index("Story so far"))
        self.assertEqual(p.replace(block + "\n\n", "", 1), base)

    def test_reliable_layout_is_sent_as_structure(self):
        p, _ = _run_narrator(cached=_layout_cache(), ocr_text=OCR)
        self.assertIn("Page structure found by the local layout analysis (panels read right to left; 2 panels)", p)
        self.assertIn("1. panel 1, caption: 東京、1999", p)
        self.assertIn("3. panel 2, speech: 行くぞ", p)
        self.assertIn("Uncertain: blocks 2, 3", p)
        self.assertIn("the image stays authoritative", p)

    def test_unreliable_or_missing_layout_adds_nothing(self):
        for cached in (_layout_cache(conf=50.0), _layout_cache(ordered=False), None):
            p, _ = _run_narrator(cached=cached, ocr_text=OCR)
            self.assertNotIn("Page structure found", p)

    def test_layout_is_not_used_for_a_cropped_or_captured_image(self):
        p, _ = _run_narrator(cached=_layout_cache(), ocr_text=OCR, image_override=(b"CROP", "image/jpeg"))
        self.assertNotIn("Page structure found", p)

    def test_prompt_asks_for_ordered_lines_with_panels(self):
        self.assertIn('"panel": 1', ss._NARRATION_PROMPT)
        self.assertIn('"reading_order"', ss._NARRATION_PROMPT)
        self.assertIn("in this page's reading order", ss._NARRATION_PROMPT)


class EveryLineVoiced(unittest.TestCase):
    """Live test 15 Dec: Gemini dropped 5 of 13 lines (zh->hi) and wrote an English
    narration with no dialogue at all; the prompt asked for "2 to 5 sentences"."""

    def test_prompt_asks_for_every_line_and_no_fixed_length(self):
        self.assertNotIn("2 to 5 flowing sentences", ss._NARRATION_PROMPT)
        self.assertIn("VOICE EVERY readable line", ss._NARRATION_PROMPT)
        self.assertIn('("Eh...", "Ouch!")', ss._NARRATION_PROMPT)

    def _reply(self, narration, script=None):
        return {"narration": narration, "script": script or [], "dialogue": [
            {"text": "兄さんはどこへ行くの？", "translation": "Where will you go now, Brother?", "type": "spoken", "panel": 1},
            {"text": "え…", "translation": "Eh...", "type": "spoken", "panel": 2},
            {"text": "いたいた", "translation": "Ouch, ouch!", "type": "spoken", "panel": 2},
            {"text": "砰", "translation": "Thud", "type": "sfx", "panel": 2}]}

    def test_missing_lines_are_found_in_narration_or_script(self):
        full = 'Haruto asks, "Where will you go now, Brother?" Ren only says, "Eh..." then "Ouch, ouch!"'
        self.assertEqual(ss.unvoiced_lines(self._reply(full)), [], "sound effects are not required")
        self.assertEqual(ss.unvoiced_lines(self._reply('Haruto asks, "Where will ya go now, brother?" "Eh..." "Ouch ouch!"')),
                         [], "small wording changes still count as voiced")
        short = 'Haruto asks, "Where will you go now, Brother?"'
        self.assertEqual(ss.unvoiced_lines(self._reply(short)), ["Eh...", "Ouch, ouch!"])
        script = [{"speaker": None, "text": "Haruto worries about his brother."}]
        self.assertEqual(ss.unvoiced_lines(self._reply(full, script)),
                         ["Where will you go now, Brother?", "Eh...", "Ouch, ouch!"],
                         "a line must be in the script too: some voices speak the script")

    def test_the_narrator_voices_lines_it_was_given_and_says_so(self):
        # Until 25 Dec such a line was only listed; now it is heard, in Gemini's own words.
        reply = self._reply('Haruto asks, "Where will you go now, Brother?"')
        _p, res = _run_narrator(reply=reply)
        self.assertNotIn("unvoiced_lines", res)
        for line in ("Eh...", "Ouch, ouch!"):
            self.assertIn(f"{LEFT_OUT_NOTE}: {line}", res["uncertain"], "never in silence")
        self.assertEqual(res["narration"], 'Haruto asks, "Where will you go now, Brother?" "Eh..." "Ouch, ouch!"', "in order, nothing else")
        unsure = {**self._reply('Haruto asks, "Where will you go now, Brother?"'), "uncertain": ["いたいた", "え…"]}
        _p, res = _run_narrator(reply=unsure)
        self.assertEqual(res["unvoiced_lines"], ["Eh...", "Ouch, ouch!"], "what Gemini could not read well is only listed")
        self.assertIn("Not voiced in the narration: Ouch, ouch!", res["uncertain"])
        self.assertEqual(res["narration"], 'Haruto asks, "Where will you go now, Brother?"', "nothing is added")
        _p, ok = _run_narrator(reply=self._reply('"Where will you go now, Brother?" "Eh..." "Ouch, ouch!"'))
        self.assertNotIn("unvoiced_lines", ok)


# ---------------------------------------------------------------------------
# Ordered segments
# ---------------------------------------------------------------------------

class Sequence(unittest.TestCase):
    def test_lines_become_ordered_segments(self):
        data = {"dialogue": [{"speaker": "Aoi", "text": "待って！", "translation": "Wait!", "type": "spoken", "panel": 1},
                             {"speaker": None, "text": "ドン", "translation": "Boom", "type": "sfx", "panel": 2},
                             {"speaker": "unknown", "text": "行くぞ", "translation": "Let's go", "panel": 2}],
                "reading_order": {"panels": 2, "confidence": "high"}}
        seq, order, notes = ss.reading_sequence(data)
        self.assertEqual([(x["order"], x["panel"], x["type"], x["speaker"]) for x in seq],
                         [(1, 1, "spoken", "Aoi"), (2, 2, "sfx", None), (3, 2, "spoken", None)])
        self.assertEqual(order, {"panels": 2, "confidence": "high", "note": None})
        self.assertEqual(notes, [])

    def test_backwards_panels_and_low_confidence_are_reported(self):
        data = {"dialogue": [{"text": "A", "panel": 2}, {"text": "B", "panel": 1}],
                "reading_order": {"panels": 2, "confidence": "high"}}
        _, order, notes = ss.reading_sequence(data)
        self.assertEqual(order["confidence"], "low")
        self.assertTrue(any("earlier panel" in n for n in notes))
        _, order, notes = ss.reading_sequence({"dialogue": [{"text": "A"}],
                                               "reading_order": {"confidence": "low", "note": "two bubbles overlap"}})
        self.assertEqual(notes, ["Reading order uncertain: two bubbles overlap"])

    def test_bad_values_are_dropped_not_trusted(self):
        data = {"dialogue": [{"text": "A", "panel": "first"}, {"text": "B", "panel": 9}, {"text": "C", "panel": True},
                             {"text": "   "}, "junk"],
                "reading_order": {"panels": 3, "confidence": "certainly"}}
        seq, order, _ = ss.reading_sequence(data)
        self.assertEqual([x["panel"] for x in seq], [None, None, None])
        self.assertEqual(len(seq), 3)
        self.assertIsNone(order["confidence"])

    def test_no_structure_from_an_old_style_reply(self):
        seq, order, notes = ss.reading_sequence({"narration": "x"})
        self.assertEqual((seq, notes), ([], []))
        self.assertEqual(order, {"panels": None, "confidence": None, "note": None})

    def test_narrator_adds_sequence_and_uncertain_note(self):
        reply = {"narration": "She shouts, \"Wait!\"", "dialogue": [
            {"speaker": None, "text": "待って！", "translation": "Wait!", "panel": 2},
            {"speaker": None, "text": "行くぞ", "translation": "Let's go", "panel": 1}],
            "reading_order": {"panels": 2, "confidence": "medium"}, "uncertain": ["blurred sign"]}
        _, res = _run_narrator(reply=reply)
        self.assertEqual([x["panel"] for x in res["sequence"]], [2, 1])
        self.assertEqual(res["uncertain"][0], "blurred sign")
        self.assertTrue(any("earlier panel" in u for u in res["uncertain"]))


# ---------------------------------------------------------------------------
# Story Mode: memory grows across pages; sequence saved
# ---------------------------------------------------------------------------

class StoryChapter(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_story_dir = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)
        self._orig = (settings_service.get().gemini_api_key, settings_service.get().consent_mode)
        settings_service.get().gemini_api_key = "fake-key"
        settings_service.get().consent_mode = "session"
        self.calls: list[dict] = []

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, **kw):
            self.calls.append({"page": page_number, **kw})
            return {"narration": f"Page {page_number}.", "characters": ["Mira"],
                    "script": [{"speaker": "Mira", "text": f"Line {page_number}", "kind": "dialogue"}],
                    "dialogue": [{"speaker": "Mira", "text": f"Line {page_number}", "panel": 1}],
                    "sequence": [{"order": 1, "panel": 1, "type": "spoken", "speaker": "Mira",
                                  "text": f"Line {page_number}", "translation": None}],
                    "reading_order": {"panels": 1, "confidence": "high", "note": None},
                    "summary": f"S{page_number}.", "_model": "m"}

        self._ps = [mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake),
                    mock.patch("backend.library.library_service.get",
                               return_value=SimpleNamespace(manga_id=MID, page_count=3, meta={})),
                    mock.patch("backend.ocr_service.ocr_service._load_cache", return_value=None),
                    mock.patch.object(user_data, "get_book", return_value={}),
                    mock.patch.object(si, "get_memory", return_value={"characters": [], "relationships": []})]
        for p in self._ps:
            p.start()

    def tearDown(self):
        for p in self._ps:
            p.stop()
        ss.STORY_DIR = self._orig_story_dir
        settings_service.get().gemini_api_key, settings_service.get().consent_mode = self._orig
        self._tmp.cleanup()

    def test_a_name_seen_on_two_pages_reaches_the_next_page(self):
        res = asyncio.run(ss.story_service.generate_chapter_narration(MID, lang="en"))
        self.assertTrue(res["ok"], res)
        self.assertNotIn("known_characters", self.calls[0], "page 1: nothing known yet")
        self.assertNotIn("known_characters", self.calls[1], "page 2: Mira seen on one page only")
        self.assertIn("- Mira (same name on earlier pages; pages 1, 2)", self.calls[2]["known_characters"])
        saved = ss.story_service.get_ai_narration(MID, "en")
        self.assertEqual(saved[0]["sequence"][0]["speaker"], "Mira")
        self.assertEqual(saved[0]["reading_order"]["confidence"], "high")


# ---------------------------------------------------------------------------
# Per-page language
# ---------------------------------------------------------------------------

class PageLanguage(unittest.TestCase):
    def setUp(self):
        self.mid = "d" * 32
        self.c = TestClient(mm.app)
        self._p = mock.patch("backend.library.library_service.get",
                             return_value=SimpleNamespace(manga_id=self.mid, page_count=5, meta={}))
        self._p.start()

    def tearDown(self):
        bl.set_page_choice(self.mid, 2, None)
        bl.set_choice(self.mid, None)
        self._p.stop()

    def test_api_sets_and_clears_one_page(self):
        bl.set_choice(self.mid, "ja")
        r = self.c.put(f"/api/library/{self.mid}/pages/2/language", json={"language": "ko"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["choice"], r.json()["resolved"]["source_language"]), ("ko", "ko"))
        other = self.c.get(f"/api/library/{self.mid}/pages/3/language").json()
        self.assertEqual((other["choice"], other["resolved"]["source_language"]), (None, "ja"))
        self.assertEqual(bl.resolve(self.mid, {}, 2)["ocr_lang"], "kor")
        self.assertEqual(bl.resolve(self.mid, {}, 3)["ocr_lang"], "jpn")
        r = self.c.put(f"/api/library/{self.mid}/pages/2/language", json={"language": None})
        self.assertEqual(r.json()["resolved"]["source_language"], "ja")

    def test_bad_values_rejected(self):
        self.assertEqual(self.c.put(f"/api/library/{self.mid}/pages/2/language", json={"language": "fr"}).status_code, 400)
        self.assertEqual(self.c.get(f"/api/library/{self.mid}/pages/0/language").status_code, 422)

    def test_rerun_reads_a_marked_page_in_its_own_language(self):
        bl.set_page_choice(self.mid, 2, "zh-Hant")
        seen = []
        with mock.patch.object(mm.ocr_service, "ocr_page", side_effect=lambda m, n, img, lang=None, **k: seen.append((n, lang))):
            mm._ocr_page_in_its_language(self.mid, 2, Path("x.png"), lang="jpn", use_cache=False)
            mm._ocr_page_in_its_language(self.mid, 3, Path("x.png"), lang="jpn", use_cache=False)
        self.assertEqual(seen, [(2, "chi_tra"), (3, "jpn")])


# ---------------------------------------------------------------------------
# Chinese script in translation
# ---------------------------------------------------------------------------

class TranslationScript(unittest.TestCase):
    def test_source_codes_keep_the_script(self):
        cases = {"zh-TW": "zh-Hant", "zh-HK": "zh-Hant", "zh-Hant": "zh-Hant", "chi_tra": "zh-Hant",
                 "zh-CN": "zh-Hans", "zh-Hans": "zh-Hans", "chi_sim": "zh-Hans", "zh": "zh",
                 "ja": "ja", "ko-KR": "ko", "en": "en", "hi": "hi", "auto": "auto", "fr": "auto"}
        for code, want in cases.items():
            self.assertEqual(tr._normalize_source(code), want, code)
        self.assertEqual(tr._normalize_lang("zh-TW"), "zh", "target normalisation is unchanged")

    def test_prompt_names_the_script(self):
        captured = {}

        def fake_gen(key, model, prompt):
            captured["p"] = prompt
            return {"ok": True, "text": "अनुवाद"}

        st = mock.Mock(gemini_api_key="k", gemini_enabled=True, gemini_model="m")
        with mock.patch("backend.settings.settings_service.get", return_value=st), \
                mock.patch("backend.story_service._gemini_generate_text", side_effect=fake_gen):
            tr.GeminiTranslationProvider().translate("這是說話", "zh-Hant", "hi")
            hant = captured["p"]
            tr.GeminiTranslationProvider().translate("这是说话", "zh-Hans", "hi")
            hans = captured["p"]
            tr.GeminiTranslationProvider().translate("话", "zh", "hi")
            plain = captured["p"]
        self.assertIn("Traditional Chinese characters (zh-Hant)", hant)
        self.assertNotIn("zh-Hans", hant)
        self.assertIn("Simplified Chinese characters (zh-Hans)", hans)
        self.assertIn("Chinese (Simplified or Traditional script)", plain)

    def test_simplified_and_traditional_never_share_a_cache_entry(self):
        tmp = Path(tempfile.mkdtemp(prefix="mv-test-tr-"))
        paths = (tr.TRANSLATION_DIR, tr.HISTORY_PATH, tr.CACHE_PATH)
        tr.TRANSLATION_DIR, tr.HISTORY_PATH, tr.CACHE_PATH = tmp, tmp / "h.json", tmp / "c.json"
        try:
            svc = tr.TranslationService()
            calls = []
            fake = SimpleNamespace(id="fake", name="Fake", available=True, supported_languages=lambda: ["hi"],
                                   translate=lambda text, s, t: calls.append(s) or f"[{s}] {text}")
            svc.register(fake)
            svc.set_active("fake")
            a = svc.translate("說", "zh-TW", "hi")
            b = svc.translate("說", "zh-CN", "hi")
            c = svc.translate("說", "zh-Hant", "hi")
            self.assertEqual(calls, ["zh-Hant", "zh-Hans"], "the third request is the cached Traditional one")
            self.assertEqual((a["source_lang"], b["source_lang"], c["cached"]), ("zh-Hant", "zh-Hans", True))
            self.assertEqual(sorted(h["source_lang"] for h in svc.history()), ["zh-Hans", "zh-Hant"],
                             "history keeps the script (a cache hit adds no entry)")
        finally:
            tr.TRANSLATION_DIR, tr.HISTORY_PATH, tr.CACHE_PATH = paths
            shutil.rmtree(tmp, ignore_errors=True)

    def test_page_translation_uses_the_page_source_language(self):
        mid = "e" * 32
        seen = {}

        def fake_translate(text, source_lang="auto", target_lang="en", manga_id=None, page_number=None):
            seen["source"] = source_lang
            return {"id": "1", "translated_text": "x", "source_text": text, "source_lang": source_lang,
                    "target_lang": target_lang, "provider_id": "fake", "available": True, "cached": False}

        cached = o.OcrPageResult(page_number=1, text="這是說話", lang="chi_tra")
        with mock.patch.object(mm.library_service, "get", return_value=SimpleNamespace(manga_id=mid, meta={})), \
                mock.patch.object(mm.ocr_service, "_load_cache", return_value=cached), \
                mock.patch.object(mm.translation_service, "translate", side_effect=fake_translate), \
                mock.patch.object(user_data, "get_book", return_value={"source_language": "zh-Hant"}):
            r = TestClient(mm.app).post("/api/translate", json={"manga_id": mid, "page_number": 1, "target_lang": "hi"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(seen["source"], "zh-Hant")

    def test_books_and_magic_name_the_script(self):
        self.assertEqual(bt._source_name("zh-TW"), "Chinese")
        self.assertEqual(bt._script_note("zh-TW"), bt._SCRIPT_NOTE["zh-Hant"])
        self.assertEqual(bt._script_note("zh-Hans"), bt._SCRIPT_NOTE["zh-Hans"])
        self.assertEqual(bt._script_note("zh"), "", "script not stated: no claim")
        self.assertEqual(bt._script_note("ja"), "")
        self.assertIn("never as Simplified", bt._SCRIPT_NOTE["zh-Hant"])
        self.assertEqual(bt._source_name("ja"), "Japanese")
        self.assertEqual(bt._source_name(""), "the book's original language")


# ---------------------------------------------------------------------------
# Magic Copy-Paste: the same character memory across captured pictures
# ---------------------------------------------------------------------------

def _tesseract() -> bool:
    try:
        from test_magic_paste import tesseract_available

        return tesseract_available()
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_tesseract(), "Tesseract not installed")
class MagicCharacters(unittest.TestCase):
    def setUp(self):
        from test_magic_paste import APP

        self.app = APP
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    def test_name_from_two_earlier_pictures_reaches_the_third(self):
        from test_magic_paste import png

        files = [(f"p{i}.png", png(f"PAGE {i} TEXT"), "image/png") for i in range(1, 4)]
        r = self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 3})},
                        files=[("files", f) for f in files], headers={"Origin": self.app}).json()
        order = [b["id"] for b in mp.reading_order(mp.get_session(self.sid)) if b["kind"] == "image"]
        self.assertEqual(len(order), 3, r)
        seen = []

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, style=None,
                 image_override=None, **kw):
            seen.append(kw.get("known_characters", ""))
            return {"narration": "Mira runs.", "summary": "Mira ran.", "characters": ["Mira"],
                    "script": [{"speaker": "Mira", "text": "Run!", "kind": "dialogue"}], "_model": "fake"}

        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake):
            for bid in order:
                self.assertTrue(mp.narrate_image(self.sid, bid, "en", ai=True)["ok"])
        self.assertEqual(seen[0], "")
        self.assertEqual(seen[1], "")
        self.assertIn("- Mira (same name on earlier pages; pages 1, 2)", seen[2])


# ---------------------------------------------------------------------------
# The unvoiced-line warning reaches every workflow; nothing is added to speech
# ---------------------------------------------------------------------------

def _jpeg(w=400, h=600):
    import io as _io

    from PIL import Image

    buf = _io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "JPEG")
    return buf.getvalue()


from backend.spoken_text import NOTE as LEFT_OUT_NOTE  # noqa: E402

HEARD = 'Haruto asks, "Where will you go now, Brother?" Ren: "Ouch, ouch!"'  # the line left out, where it belongs, by its speaker
SHORT_REPLY = {  # a real failure shape from the 15 Dec live test: a line left out of what is spoken
    "narration": 'Haruto asks, "Where will you go now, Brother?"',
    "script": [{"speaker": None, "text": "Haruto asks,"},
               {"speaker": "Haruto", "text": "Where will you go now, Brother?", "kind": "dialogue"}],
    "dialogue": [{"speaker": "Haruto", "text": "兄さんはどこへ行くの？", "translation": "Where will you go now, Brother?",
                  "type": "spoken", "panel": 1},
                 {"speaker": "Ren", "text": "いたいた", "translation": "Ouch, ouch!", "type": "spoken", "panel": 2}],
    "characters": ["Haruto", "Ren"], "summary": "Haruto asks Ren.",
    "reading_order": {"panels": 2, "confidence": "high", "note": None}, "_model": "m"}


class WarningsReachEveryWorkflow(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_story_dir = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)
        st = settings_service.get()
        self._orig = (st.gemini_api_key, st.consent_mode, st.gemini_enabled)
        st.gemini_api_key, st.consent_mode, st.gemini_enabled = "fake-key", "session", True
        self.sent = []

        def fake_json(**k):
            self.sent.append(k["prompt"])
            return json.loads(json.dumps(SHORT_REPLY))

        self._ps = [mock.patch.object(ss, "_gemini_generate_json", side_effect=fake_json),
                    mock.patch.object(ss, "GEMINI_AVAILABLE", True),
                    mock.patch.object(ss, "_get_page_image_bytes", return_value=(_jpeg(), "image/jpeg", 400, 600)),
                    mock.patch("backend.library.library_service.get",
                               return_value=SimpleNamespace(manga_id=MID, page_count=1, meta={})),
                    mock.patch("backend.ocr_service.ocr_service._load_cache", return_value=None),
                    mock.patch.object(user_data, "get_book", return_value={}),
                    mock.patch.object(si, "get_memory", return_value={"characters": [], "relationships": []})]
        for p in self._ps:
            p.start()

    def tearDown(self):
        for p in self._ps:
            p.stop()
        ss.STORY_DIR = self._orig_story_dir
        st = settings_service.get()
        st.gemini_api_key, st.consent_mode, st.gemini_enabled = self._orig
        self._tmp.cleanup()

    def test_chapter_saves_the_warning_and_speaks_only_what_gemini_wrote(self):
        res = asyncio.run(ss.story_service.generate_chapter_narration(MID, lang="en"))
        self.assertTrue(res["ok"], res)
        item = ss.story_service.get_ai_narration(MID, "en")[0]
        self.assertEqual(item["unvoiced_lines"], [])
        self.assertIn(f"{LEFT_OUT_NOTE}: Ouch, ouch!", item["uncertain"])
        self.assertEqual(item["narration"], HEARD, "only words Gemini gave")
        self.assertEqual([(p["speaker"], p["text"]) for p in item["script"]][-1], ("Ren", 'Ren: "Ouch, ouch!"'))
        self.assertIn("VOICE EVERY readable line", self.sent[0])
        self.assertIn("Point of view:", self.sent[0])

    def test_single_page_keeps_the_warning(self):
        seg = asyncio.run(ss.story_service.generate_segment_from_ai(MID, None, 1, "", lang="en"))
        self.assertEqual(seg.generation_config["unvoiced_lines"], [])
        self.assertIn(f"{LEFT_OUT_NOTE}: Ouch, ouch!", seg.generation_config["uncertain"])
        self.assertEqual(seg.narration, HEARD)

    def test_selected_area_returns_the_warning(self):
        out = asyncio.run(si.narrate_region(MID, 1, {"x": 0.0, "y": 0.0, "w": 0.5, "h": 0.5}))
        self.assertEqual(out["source"], "ai", out)
        self.assertEqual(out["unvoiced_lines"], [])
        self.assertIn(f"{LEFT_OUT_NOTE}: Ouch, ouch!", out["uncertain"])
        self.assertEqual(out["narration"], HEARD)

    def test_old_saves_without_the_field_still_load(self):
        path = ss._ai_narration_path(MID, "hi")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps([{"segment_id": "s1", "manga_id": MID, "page_number": 1, "order": 0,
                                     "narration": "पुराना।", "dialogue": "Speaker: 古い", "characters": [],
                                     "source": "ai", "language": "hi", "style": "natural"}]), encoding="utf-8")
        saved = ss.story_service.get_ai_narration(MID, "hi")
        self.assertEqual(saved[0]["narration"], "पुराना।")
        self.assertNotIn("unvoiced_lines", saved[0])


class StripImageSize(unittest.TestCase):
    """A webtoon episode stored as one tall image used to reach Gemini ~120 px wide."""

    def _size(self, w, h):
        import io as _io

        from PIL import Image

        out, mime = ss._shrink_for_narration(_jpeg(w, h), "image/jpeg", w, h)
        with Image.open(_io.BytesIO(out)) as im:
            return im.size

    def test_tall_strip_keeps_a_readable_width(self):
        self.assertEqual(self._size(800, 12000), (533, 8000))
        self.assertEqual(self._size(1600, 6000), (900, 3375))
        self.assertEqual(self._size(720, 4000), (720, 4000), "already readable: sent unchanged")

    def test_ordinary_pages_are_sized_as_before(self):
        self.assertEqual(self._size(2400, 3600), (1200, 1800))
        self.assertEqual(self._size(3000, 2000), (1800, 1200))
        self.assertEqual(self._size(1191, 1684), (1191, 1684))


class MagicWarnings(unittest.TestCase):
    def setUp(self):
        from test_magic_paste import APP

        self.app = APP
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    @_testenv.needs_tesseract()
    def test_magic_returns_and_caches_the_warning(self):
        from test_magic_paste import png

        self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 1})},
                    files=[("files", ("p1.png", png("PAGE TEXT"), "image/png"))], headers={"Origin": self.app})
        bid = [b["id"] for b in mp.reading_order(mp.get_session(self.sid)) if b["kind"] == "image"][0]
        reply = {**SHORT_REPLY, "unvoiced_lines": ["Ouch, ouch!"], "uncertain": ["Not voiced in the narration: Ouch, ouch!"]}
        with mock.patch.object(ss, "_gemini_narrate_page", return_value=reply) as nar:
            first = mp.narrate_image(self.sid, bid, "en", ai=True)
            again = mp.narrate_image(self.sid, bid, "en", ai=True)
        self.assertEqual(nar.call_count, 1, "the second call is served from the cache")
        for r in (first, again):
            self.assertTrue(r["ok"], r)
         # The narrator itself is replaced here, so the first is its answer as it is...
        self.assertEqual((first["spoken"], first["unvoiced_lines"]), (SHORT_REPLY["narration"], ["Ouch, ouch!"]))
        # ...and the saved one is like those saved before 25 Dec: the line is heard, its old warning gone.
        self.assertEqual((again["spoken"], again["unvoiced_lines"]), (HEARD, []))
        self.assertIn(f"{LEFT_OUT_NOTE}: Ouch, ouch!", again["uncertain"])
        self.assertNotIn("Not voiced in the narration: Ouch, ouch!", again["uncertain"])
        self.assertTrue(again["cached"])


if __name__ == "__main__":
    unittest.main()


# --- 19 Dec: root-cause fixes from the live tests (zh-Hant noise, Japanese
# point of view, Hindi words in English letters). Real OCR and replies from the
# 15 Dec live run are used as fixtures (shortened, not invented).
ZH_HANT_NOISE_OCR = ("2\n7【)\n還\n4 多才\n0\n綁\n人\n和\n還\n二\n有 多\n0 字\n時\n有\nN\n上\n用\n人\n多\n叔\n/\n8\n"
                     "ss\n和\n本\n人\n加 還 生\n則\nNN\n品\n人\n》\n點\n以 一\n&&\nNN\n人 N\n二\n人\nN\n看 全\n才")
ZH_HANS_SPACED_OCR = ("然后 用 帽子\n\n” 书 里 其 至\n\n“从 一 层 的 阳台\n\n盖 上 它 …\n\n还 建议 把 帽子\n\n|\n\n"
                      "直接 跳 下 去 。”\n\n人\n\n二\n\n这 些 光 感 和 蛛 只 吃 光 线 不 吃 人 。”\n\n一\n\nWY\n\n上")


class NoiseOcrIsWithheld(unittest.TestCase):
    def test_rule(self):
        self.assertTrue(ss.ocr_is_noise(ZH_HANT_NOISE_OCR))
        self.assertFalse(ss.ocr_is_noise(ZH_HANS_SPACED_OCR))  # spaced-out but real Chinese
        self.assertFalse(ss.ocr_is_noise(OCR))  # a few short real lines ("待って！")
        self.assertFalse(ss.ocr_is_noise(""))

    def test_noise_is_not_sent_and_reply_is_marked(self):
        p, res = _run_narrator(ocr_text=ZH_HANT_NOISE_OCR, reply={"narration": "A girl.", "dialogue": [],
                                                                   "uncertain": ["x"]})
        self.assertNotIn("多才", p)
        self.assertNotIn(ss.OCR_HEADING, p)
        self.assertIn(ss.OCR_WITHHELD_NOTE, p)
        self.assertTrue(res["ocr_withheld"])
        self.assertEqual(res["uncertain"][0], ss.OCR_WITHHELD_UNCERTAIN)  # first: never cut by a list limit
        self.assertIn("x", res["uncertain"])

    def test_real_text_is_still_sent(self):
        p, res = _run_narrator(ocr_text=ZH_HANS_SPACED_OCR)
        self.assertIn("这 些 光 感", p)
        self.assertNotIn(ss.OCR_WITHHELD_NOTE, p)
        self.assertNotIn("ocr_withheld", res)


class HindiScript(unittest.TestCase):
    def test_prompt_example_has_no_roman_hindi(self):
        self.assertNotIn("कुछ तो gadbad है", ss.HINGLISH_INSTRUCTION)  # the 15 Dec example taught Roman Hindi
        self.assertIn("कुछ तो गड़बड़ है", ss.HINGLISH_INSTRUCTION)
        self.assertIn("not gadbad", ss.HINGLISH_INSTRUCTION)  # named only as what not to write

    @unittest.skipUnless(__import__("backend.hindi_script", fromlist=["x"]).available(), "misaki lexicon missing")
    def test_roman_hindi_is_reported_not_changed(self):
        text = "उसकी shakal पर ghabraahat है, उसका plan fail हुआ और वो shocked था। Haruto ने phone उठाया।"
        reply = {"narration": text, "dialogue": [], "script": [{"speaker": None, "text": "इसमें बड़ा maza है।"}]}
        _, res = _run_narrator(reply=reply, lang="hi")
        self.assertEqual(res["narration"], text)  # spoken text untouched
        self.assertEqual(res["latin_hindi_words"], ["shakal", "ghabraahat", "maza"])
        self.assertTrue(any("ghabraahat" in u for u in res["uncertain"]))

    def test_english_narration_is_not_checked(self):
        _, res = _run_narrator(reply={"narration": "He feels ghabraahat.", "dialogue": []}, lang="en")
        self.assertNotIn("latin_hindi_words", res)


class JapanesePointOfView(unittest.TestCase):
    HARUTO = {"speaker": "Haruto", "text": "…安心してるんじゃないか……", "type": "spoken"}

    def test_live_slip_is_flagged_never_rewritten(self):
        line = dict(self.HARUTO, translation="...He's just worried about you...")
        _, res = _run_narrator(reply={"narration": "Haruto speaks.", "dialogue": [line]})
        self.assertEqual(res["dialogue"][0]["translation"], "...He's just worried about you...")
        self.assertEqual(len(res["pronoun_doubts"]), 1)
        self.assertTrue(any("Check the subject" in u for u in res["uncertain"]))

    def test_first_person_and_named_third_person_pass(self):
        ok = [dict(self.HARUTO, translation="...I'm just worried about you..."),
              {"speaker": "Ren", "text": "春人さんは心配してる", "translation": "Haruto is worried", "type": "spoken"},
              {"speaker": "Ren", "text": "彼は来ない", "translation": "He isn't coming", "type": "spoken"},
              {"speaker": None, "text": "ドン", "translation": "He falls", "type": "sfx"}]
        self.assertEqual(ss.pronoun_doubts({"dialogue": ok}, "en"), [])

    def test_hindi_third_person_start(self):
        line = dict(self.HARUTO, translation="वो बस तुम्हारी फ़िक्र कर रहा है...")
        self.assertEqual(len(ss.pronoun_doubts({"dialogue": [line]}, "hi")), 1)

    def test_prompt_forbids_names_from_outside_knowledge(self):
        self.assertIn("Never add a surname, full name or\n  identity from outside knowledge", ss._NARRATION_PROMPT)


# --- 19 Dec (2): the live zh-Hant failure. The three runs below are the REAL
# rejected text of the 19 Dec 22:02 live reply; the full dialogue lines are the
# page's text read by eye from zh-hant_v_comic_02 (the reply itself was not
# kept). Gemini's quote used other character forms (為甚麼) and only half of
# the first bubble, so the old exact-match repair could not find it.
ZHT_LINES = [
    ("爲什麼我的電燈比李女士少，電費却比李女士多？待我去問她看", "मेरी बत्तियाँ मिसेज़ ली से कम हैं, फिर भी बिजली का बिल ज़्यादा क्यों? मैं जाकर उनसे पूछती हूँ।"),
    ("王太太！因我家中用上等老牌燈泡，可以電費省", "मिसेज़ वांग! मेरे घर में अच्छे पुराने ब्रांड के बल्ब हैं, इसलिए बिजली का बिल कम आता है।"),
    ("哦！我知道了", "ओह! अब मैं समझ गई।"),
    ("換了上等老牌燈泡果然電費輕省並十分光明，明日須拜謝李女士去！", "अच्छे ब्रांड के बल्ब लगाए तो सच में बिल कम हुआ और रोशनी भी बढ़ी; कल मिसेज़ ली को धन्यवाद कहने जाऊँगी!"),
]


def _zht_reply(narration, translated=(True, True, True, True)):
    return {"narration": narration, "script": [{"speaker": None, "text": narration, "kind": "narration"}],
            "dialogue": [{"speaker": None, "text": src, "translation": tr if ok else "", "type": "spoken"}
                         for (src, tr), ok in zip(ZHT_LINES, translated)]}


class ZhHantLeakRepair(unittest.TestCase):
    LEAK = ("एक औरत सोचती है, \"為甚麼我的電燈比李女士的\" फिर कहती है \"叫我去問她看\"। बाद में वो कहती है, "
            "\"我知道了\"। अगले दिन वो नए बल्ब लगाती है और बहुत खुश होती है, क्योंकि बिल कम आता है।")

    def test_old_exact_repair_missed_it_new_repair_uses_each_lines_own_translation(self):
        data = _zht_reply(self.LEAK)
        left = ss.enforce_narration_language(data, "hi")
        self.assertEqual(left, [], data["narration"])
        n = data["narration"]
        self.assertIn(ZHT_LINES[0][1], n)
        self.assertEqual(n.count(ZHT_LINES[0][1]), 1, "the line split over two quotes is translated once")
        self.assertIn(ZHT_LINES[2][1], n)
        self.assertFalse(ss.foreign_runs(n, "hi", []))
        self.assertEqual([d["text"] for d in data["dialogue"]], [x[0] for x in ZHT_LINES], "source record unchanged")
        self.assertFalse(ss.foreign_runs(data["script"][0]["text"], "hi", []))

    def test_one_untranslated_line_is_isolated_not_the_whole_page(self):
        text = ("वो पूछती है कि बिल ज़्यादा क्यों है, फिर समझ जाती है। \"換了上等老牌燈泡果然電費輕省\" अगले दिन "
                "वो मिसेज़ ली को धन्यवाद कहने की सोचती है।")
        data = _zht_reply(text, (True, True, True, False))
        left = ss.enforce_narration_language(data, "hi")
        self.assertEqual(len(left), 1)
        self.assertIsNone(ss.isolate_untranslated(data, "hi", left))
        self.assertFalse(ss.foreign_runs(data["narration"], "hi", []), "nothing untranslated is spoken")
        self.assertNotIn('""', data["narration"])
        self.assertEqual(data["untranslated_lines"][0]["text"], left[0])
        self.assertTrue(any(u.startswith("Not voiced (left untranslated by Gemini)") for u in data["uncertain"]))

    def test_substantial_leak_is_still_refused_with_the_reply_kept_for_diagnosis(self):
        leak = " ".join(f"\"{src}\"" for src, _ in ZHT_LINES) + " यह कहानी है।"
        data = _zht_reply(leak, (False, False, False, False))
        left = ss.enforce_narration_language(data, "hi")
        self.assertTrue(ss.isolate_untranslated(data, "hi", left))
        _, res = _run_narrator(reply=_zht_reply(leak, (False, False, False, False)), lang="hi")
        self.assertEqual(res["error"], "untranslated_dialogue")
        self.assertIn("too much to keep the page", res["detail"])
        self.assertEqual(res["rejected_reply"]["dialogue"][0]["text"], ZHT_LINES[0][0])

    def test_unrelated_foreign_text_is_never_matched_to_a_line(self):
        self.assertIsNone(ss._match_line("今日は雨が降っています", ZHT_LINES))  # noqa: SLF001

    def test_prompt_keeps_source_translation_spoken_uncertain_apart(self):
        rule = ss.DIALOGUE_TRANSLATION_INSTRUCTION
        for must in ("(A) SOURCE", "(B) TRANSLATION", "(C) SPOKEN", "(D) UNCERTAIN", "never replaces translating"):
            self.assertIn(must, rule)
        self.assertIn("still translated", ss.OCR_WITHHELD_NOTE)
        self.assertNotIn("transcribe", ss.OCR_WITHHELD_NOTE)
        for mode in (ss.HINGLISH_INSTRUCTION,):
            self.assertNotIn("Keep character names as written", mode)  # conflicted with "names in the narration script"
        p, _ = _run_narrator(ocr_text=ZH_HANT_NOISE_OCR, lang="hi")
        self.assertLess(p.index(ss.DIALOGUE_TRANSLATION_INSTRUCTION), p.index(ss.OCR_WITHHELD_NOTE))


class ProseOrderWarnings(unittest.TestCase):
    """Novel pages must not get panel-order warnings; real doubts are kept."""

    def _notes(self, ro, panel=None):
        _, _, notes = ss.reading_sequence({"dialogue": [{"text": "line", "panel": panel}], "reading_order": ro})
        return notes

    def test_no_panel_text_page_gets_no_warning(self):
        for note in ("This is a text page with no panels.", "Prose page of a novel", "Not a comic: plain text"):
            self.assertEqual(self._notes({"panels": 0, "confidence": "low", "note": note}), [], note)

    def test_real_doubts_on_prose_and_comics_are_kept(self):
        self.assertTrue(self._notes({"panels": 0, "confidence": "low", "note": "two columns of prose, unclear which first"}))
        self.assertTrue(self._notes({"panels": 4, "confidence": "low", "note": "no panels border here"}, panel=2))
        self.assertTrue(self._notes({"panels": None, "confidence": "low", "note": "bubbles overlap"}))

    def test_prompt_tells_text_pages_apart(self):
        self.assertIn('"panels": 0 and is judged only on the order of', ss._NARRATION_PROMPT)


class QualityFieldsReachEveryWorkflow(unittest.TestCase):
    def test_fields_survive_a_full_uncertain_list(self):
        res = {"uncertain": [f"u{i}" for i in range(15)], "unvoiced_lines": ["a"],
               "untranslated_lines": [{"text": "我知道了", "reason": "r"}], "pronoun_doubts": ["p"],
               "latin_hindi_words": ["shakal"], "ocr_withheld": True}
        q = ss.quality_fields(res)
        self.assertEqual(q["untranslated_lines"][0]["text"], "我知道了")
        self.assertEqual((q["pronoun_doubts"], q["latin_hindi_words"], q["ocr_withheld"]), (["p"], ["shakal"], True))
        self.assertEqual(ss.quality_fields({}), {"unvoiced_lines": []})  # old saved items: unchanged shape

    def test_every_workflow_uses_the_shared_fields(self):
        import inspect
        from backend import magic_paste, story_intel
        for src in (inspect.getsource(ss.StoryService) if hasattr(ss, "StoryService") else inspect.getsource(ss),
                    inspect.getsource(story_intel.narrate_region), inspect.getsource(magic_paste._narrate_image)):
            self.assertIn("quality_fields(", src)


class UnsupportedNames(unittest.TestCase):
    """15 Dec live ja->en reply: speakers "Haruto Morikawa" / "Ren Morikawa", no Morikawa on the page."""

    def test_outside_surname_is_flagged_titles_and_supported_names_are_not(self):
        data = {"narration": "Haruto sighs.", "dialogue": [
            {"speaker": "Haruto Morikawa", "text": "…安心してるんじゃないか……", "translation": "...I'm just worried..."},
            {"speaker": "Mrs. Wang", "text": "王太太！", "translation": "Mrs. Wang!"},
            {"speaker": "Senior Doctor", "text": "斉藤", "translation": "Saito"}]}
        out = ss.unsupported_name_parts(data)
        self.assertEqual(len(out), 1)
        self.assertIn('"Morikawa"', out[0])
        self.assertEqual(ss.unsupported_name_parts(data, known="Haruto Morikawa (owner)"), [])
        self.assertEqual(ss.unsupported_name_parts(data, story_so_far="Ren and Haruto Morikawa argue."), [])

    def test_narrator_reports_it_and_keeps_the_text(self):
        reply = {"narration": "Haruto sighs.", "dialogue": [
            {"speaker": "Haruto Morikawa", "text": "心配してる", "translation": "I'm worried", "type": "spoken"}]}
        _, res = _run_narrator(reply=reply)
        self.assertEqual(res["dialogue"][0]["speaker"], "Haruto Morikawa")
        self.assertTrue(res["unsupported_names"])
        self.assertIn("unsupported_names", ss.quality_fields(res))
