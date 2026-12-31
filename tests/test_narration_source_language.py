"""Stage 1 + 2 (15 Dec 2026): one source-language resolver, and the page's
source language told to the shared narrator (Story Mode and Magic Copy-Paste).

Simulated Gemini only: no network, no API key, no quota. These tests prove the
plumbing and the prompt wording, NOT the quality of real Gemini narration.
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
from backend import magic_paste as mp
from backend import main as mm
from backend import name_pronunciation as npn
from backend import ocr_service as o
from backend import story_service as ss
from backend.settings import settings_service

MID = "b" * 32
SIX = ("ja", "ko", "zh-Hans", "zh-Hant", "en", "hi")


class Canonical(unittest.TestCase):
    def test_tags_map_to_the_six_values(self):
        cases = {
            "ja": "ja", "ja-JP": "ja", "jpn": "ja", "jpn+jpn_vert": "ja",
            "ko": "ko", "ko-KR": "ko", "kor": "ko",
            "zh-Hans": "zh-Hans", "zh-CN": "zh-Hans", "zh-SG": "zh-Hans", "chi_sim": "zh-Hans",
            "zh-Hant": "zh-Hant", "zh-TW": "zh-Hant", "zh-HK": "zh-Hant", "zh-MO": "zh-Hant", "chi_tra": "zh-Hant",
            "en": "en", "en-US": "en", "eng": "en",
            "hi": "hi", "hi-IN": "hi", "hin": "hi",
        }
        for tag, want in cases.items():
            self.assertEqual(bl.canonical(tag), want, tag)

    def test_chinese_without_script_evidence_is_unknown(self):
        for tag in ("zh", "chi", "cmn"):
            self.assertIsNone(bl.canonical(tag), tag)
        self.assertEqual(bl.canonical("zh", "traditional"), "zh-Hant")
        self.assertEqual(bl.canonical("zh", "simplified"), "zh-Hans")
        self.assertEqual(bl.canonical("zh-TW", "simplified"), "zh-Hant", "an explicit tag beats weaker evidence")

    def test_unknown_values(self):
        for tag in (None, "", "fr", "manga", "manhwa", "auto"):
            self.assertIsNone(bl.canonical(tag), tag)

    def test_family(self):
        self.assertEqual([bl.family(c) for c in SIX], ["ja", "ko", "zh", "zh", "en", "hi"])
        self.assertIsNone(bl.family(None))


class Resolver(unittest.TestCase):
    """Precedence: page choice > book choice > import > local evidence > None."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name)
        self.doc: dict = {}
        self._p = mock.patch.object(bl.user_data, "get_book", side_effect=lambda _mid: self.doc)
        self._p.start()

    def tearDown(self):
        self._p.stop()
        self._tmp.cleanup()

    def r(self, page=None, classification=None):
        return bl.resolve_source(MID, page, classification if classification is not None else {}, data_dir=self.data)

    def ocr(self, page, lang, text=""):
        d = self.data / "manga" / MID / "ocr"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"page-{page:04d}.json").write_text(json.dumps({"lang": lang, "text": text}), encoding="utf-8")

    def narration(self, dialogue):
        d = self.data / "story" / MID
        d.mkdir(parents=True, exist_ok=True)
        (d / "ai_narration_hi.json").write_text(json.dumps([{"page_number": 1, "dialogue": dialogue}],
                                                           ensure_ascii=False), encoding="utf-8")

    def test_all_six_book_choices(self):
        for code in SIX:
            self.doc = {"source_language": code}
            r = self.r()
            self.assertEqual((r["source_language"], r["level"]), (code, "book_choice"), code)

    def test_page_choice_beats_book_choice(self):
        self.doc = {"source_language": "ja", "page_source_language": {"4": "ko"}}
        self.assertEqual(self.r(page=4)["source_language"], "ko")
        self.assertEqual(self.r(page=4)["level"], "page_choice")
        self.assertEqual(self.r(page=5)["source_language"], "ja", "other pages keep the book choice")

    def test_book_choice_beats_import_and_evidence(self):
        self.ocr(1, "jpn+jpn_vert")
        self.doc = {"source_language": "zh-Hant"}
        r = self.r(page=1, classification={"language": "ja"})
        self.assertEqual((r["source_language"], r["level"]), ("zh-Hant", "book_choice"))

    def test_import_beats_evidence(self):
        self.ocr(1, "jpn")
        r = self.r(page=1, classification={"language": "ko"})
        self.assertEqual((r["source_language"], r["level"]), ("ko", "import"))

    def test_import_keeps_the_chinese_script(self):
        r = self.r(classification={"language": "zh", "chinese_script": {"variant": "traditional"}})
        self.assertEqual(r["source_language"], "zh-Hant")
        r = self.r(classification={"language": "zh", "chinese_script": {"variant": "simplified"}})
        self.assertEqual(r["source_language"], "zh-Hans")
        r = self.r(classification={"language": "zh"})
        self.assertEqual((r["source_language"], r["family"]), (None, "zh"), "script not confirmed: never guessed")

    def test_import_format_is_never_evidence(self):
        for kind in ("manga", "manhwa", "manhua", "webtoon", "comic"):
            r = self.r(classification={"kind": kind})
            self.assertEqual((r["source_language"], r["family"]), (None, None), kind)

    def test_korean_book_imported_as_manga_is_not_japanese(self):
        self.narration("Jinwoo: 일어나.")
        r = self.r(classification={"kind": "manga"})
        self.assertEqual(r["source_language"], "ko")

    def test_page_ocr_language_is_evidence(self):
        self.ocr(2, "jpn+jpn_vert")
        r = self.r(page=2)
        self.assertEqual((r["source_language"], r["level"]), ("ja", "evidence"))
        self.assertIn("this page", r["evidence"])

    def test_chinese_ocr_never_decides_the_script(self):
        self.ocr(1, "chi_tra", "這是說話")
        r = self.r(page=1)
        self.assertEqual((r["source_language"], r["family"]), (None, "zh"))

    def test_default_ocr_languages_are_not_evidence(self):
        self.ocr(1, "eng+hin", "Hello")
        self.assertEqual(self.r(page=1)["source_language"], None)

    def test_nothing_known(self):
        r = self.r()
        self.assertEqual((r["source_language"], r["family"], r["level"]), (None, None, None))

    def test_invalid_saved_values_are_ignored(self):
        self.doc = {"source_language": "fr", "page_source_language": {"1": "xx"}}
        self.assertIsNone(self.r(page=1)["source_language"])

    def test_old_resolve_is_unchanged(self):
        """OCR keeps using resolve(): same answers as before for choice and import."""
        self.doc = {"source_language": "zh-Hant"}
        self.assertEqual(bl.resolve(MID, {})["code"], "zh-Hant")
        self.doc = {}
        self.assertEqual(bl.resolve(MID, {"language": "zh"})["code"], "zh")
        self.assertIsNone(bl.resolve(MID, {"kind": "manga"}))


class NamePronunciation(unittest.TestCase):
    """name_pronunciation.source_language now follows the shared resolver."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.data = Path(self._tmp.name)
        self.doc: dict = {}
        self._ps = [mock.patch.object(npn, "DATA_DIR", self.data),
                    mock.patch.object(bl.user_data, "get_book", side_effect=lambda _mid: self.doc),
                    mock.patch("backend.library.library_service.get", return_value=None)]
        for p in self._ps:
            p.start()

    def tearDown(self):
        for p in self._ps:
            p.stop()
        self._tmp.cleanup()

    def test_owner_choice_beats_ocr_evidence(self):
        d = self.data / "manga" / MID / "ocr"
        d.mkdir(parents=True)
        (d / "page-0001.json").write_text(json.dumps({"lang": "jpn"}), encoding="utf-8")
        self.assertEqual(npn.source_language(MID), "ja")
        self.doc = {"source_language": "ko"}
        self.assertEqual(npn.source_language(MID), "ko")

    def test_chinese_scripts_kept_in_detail(self):
        self.doc = {"source_language": "zh-Hant"}
        self.assertEqual(npn.source_language(MID), "zh", "names are transliterated per family")
        self.assertEqual(npn.source_language_detail(MID)["source_language"], "zh-Hant")
        self.doc = {"source_language": "zh-Hans"}
        self.assertEqual(npn.source_language_detail(MID)["source_language"], "zh-Hans")

    def test_english_or_hindi_books_get_no_cjk_names(self):
        for code in ("en", "hi"):
            self.doc = {"source_language": code}
            self.assertIsNone(npn.source_language(MID), code)

    def test_format_alone_gives_nothing(self):
        with mock.patch("backend.library.library_service.get",
                        return_value=SimpleNamespace(meta={"classification": {"kind": "manga"}})):
            self.assertIsNone(npn.source_language(MID), "the old code said 'ja' from the format alone")


def _settings():
    return SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash")


class NarratorPrompt(unittest.TestCase):
    def run_narrator(self, lang="hi", reply=None, **kw):
        captured = {}

        def fake_json(**k):
            captured["prompt"] = k["prompt"]
            return reply or {"narration": "बारिश हो रही है।", "dialogue": []}

        with mock.patch.object(ss.settings_service, "get", return_value=_settings()), \
                mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
                mock.patch.object(ss, "_check_consent", return_value=True), \
                mock.patch.object(ss, "_get_page_image_bytes", return_value=(b"IMG", "image/jpeg", 800, 1200)), \
                mock.patch.object(ss, "_gemini_generate_json", side_effect=fake_json), \
                mock.patch.object(o.ocr_service, "_load_cache", return_value=None):
            res = ss._gemini_narrate_page(MID, 3, "", lang=lang, total_pages=10, **kw)
        return captured["prompt"], res

    def test_unknown_source_leaves_the_prompt_unchanged(self):
        for lang in ("hi", "en", "hinglish", "hindi"):
            base, _ = self.run_narrator(lang)
            self.assertNotIn("Source language of the page text", base)
            for unknown in (None, "", "zh", "fr", "manga"):
                p, _ = self.run_narrator(lang, source_language=unknown, source_evidence="anything")
                self.assertEqual(p, base, f"{lang}/{unknown!r}")

    def test_each_language_is_named_and_narration_language_kept(self):
        for code in SIX:
            for lang in ("hi", "en"):
                p, _ = self.run_narrator(lang, source_language=code, source_evidence="set by the reader for this book")
                self.assertIn(ss.SOURCE_LANGUAGE_DESCRIPTIONS[code], p, code)
                self.assertIn("(set by the reader for this book)", p)
                self.assertIn(ss.language_instruction(lang), p, "the narration language instruction stays")
                self.assertIn(ss.DIALOGUE_TRANSLATION_INSTRUCTION, p)
                self.assertIn("the narration language stated above does not change", p)
                self.assertNotIn(ss.JAPANESE_INSTRUCTION, p, "the source never becomes the narration language")

    def test_simplified_and_traditional_are_distinct(self):
        hant, _ = self.run_narrator("hi", source_language="zh-Hant")
        hans, _ = self.run_narrator("hi", source_language="zh-Hans")
        self.assertIn("Traditional Chinese characters (zh-Hant)", hant)
        self.assertNotIn("zh-Hans", hant)
        self.assertIn("Simplified Chinese characters (zh-Hans)", hans)
        self.assertNotIn("zh-Hant", hans)
        self.assertNotEqual(hant, hans)

    def test_the_only_change_is_one_added_line(self):
        base, _ = self.run_narrator("en")
        p, _ = self.run_narrator("en", source_language="ko")
        note = ss.source_language_note("ko", "en")
        self.assertEqual(p.replace("\n" + note, "", 1), base)

    def test_copied_source_script_is_still_repaired(self):
        reply = {"narration": '彼は言う、「大丈夫だよ、行こう」', "script": [], "characters": [],
                 "dialogue": [{"speaker": None, "text": "大丈夫だよ、行こう", "translation": "It's fine, let's go"}]}
        _, res = self.run_narrator("en", reply=reply, source_language="ja")
        self.assertNotIn("大丈夫", res.get("narration", ""))
        reply = {"narration": '他说："我们走吧，快点"', "script": [], "characters": [],
                 "dialogue": [{"speaker": None, "text": "我们走吧，快点", "translation": None}]}
        _, res = self.run_narrator("hi", reply=reply, source_language="zh-Hans")
        self.assertIn("error", res, "a page without translations is still rejected")


class StoryMode(unittest.TestCase):
    """The chapter narrator receives the resolved source language and records it."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._orig_story_dir = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)
        self._orig = (settings_service.get().gemini_api_key, settings_service.get().consent_mode)
        settings_service.get().gemini_api_key = "fake-key"
        settings_service.get().consent_mode = "session"
        self.doc: dict = {}
        self.calls: list[dict] = []

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, **kw):
            self.calls.append({"page": page_number, "lang": lang, **kw})
            return {"narration": f"Page {page_number}.", "dialogue": [], "characters": [],
                    "summary": f"S{page_number}.", "_model": "test-model"}

        self._ps = [mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake),
                    mock.patch("backend.library.library_service.get",
                               return_value=SimpleNamespace(manga_id=MID, page_count=2, meta={})),
                    mock.patch("backend.ocr_service.ocr_service._load_cache", return_value=None),
                    mock.patch.object(bl.user_data, "get_book", side_effect=lambda _mid: self.doc)]
        for p in self._ps:
            p.start()

    def tearDown(self):
        for p in self._ps:
            p.stop()
        ss.STORY_DIR = self._orig_story_dir
        settings_service.get().gemini_api_key, settings_service.get().consent_mode = self._orig
        self._tmp.cleanup()

    def narrate(self, lang="hi"):
        return asyncio.run(ss.story_service.generate_chapter_narration(MID, lang=lang))

    def test_book_choice_reaches_the_narrator_and_is_saved(self):
        self.doc = {"source_language": "zh-Hant"}
        res = self.narrate("hi")
        self.assertTrue(res["ok"], res)
        self.assertEqual([c["source_language"] for c in self.calls], ["zh-Hant", "zh-Hant"])
        self.assertEqual([c["lang"] for c in self.calls], ["hi", "hi"], "narration language is never replaced")
        self.assertEqual(self.calls[0]["source_evidence"], "set by the reader for this book")
        saved = ss.story_service.get_ai_narration(MID, "hi")
        self.assertEqual([x["source_language"] for x in saved], ["zh-Hant", "zh-Hant"])

    def test_page_choice_applies_to_that_page_only(self):
        self.doc = {"source_language": "ja", "page_source_language": {"2": "ko"}}
        self.narrate("en")
        self.assertEqual([c["source_language"] for c in self.calls], ["ja", "ko"])

    def test_unknown_language_calls_the_narrator_exactly_as_before(self):
        self.narrate("en")
        self.assertEqual(len(self.calls), 2)
        for c in self.calls:
            self.assertNotIn("source_language", c)
            self.assertNotIn("source_evidence", c)
        self.assertEqual([x["source_language"] for x in ss.story_service.get_ai_narration(MID, "en")], [None, None])

    def test_old_saved_narration_is_reused_not_resent(self):
        old = [{"segment_id": f"s{p}", "manga_id": MID, "page_number": p, "order": p - 1, "narration": f"Old {p}.",
                "dialogue": "", "characters": [], "source": "ai", "language": "hi", "style": "natural",
                "generation_config": {"summary": f"Old summary {p}."}} for p in (1, 2)]
        path = ss._ai_narration_path(MID, "hi")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(old), encoding="utf-8")
        self.doc = {"source_language": "ja"}  # a source language is known now; the old saves lack it
        res = self.narrate("hi")
        self.assertTrue(res["ok"], res)
        self.assertEqual(self.calls, [], "no page is sent to Gemini again just because of the new metadata")
        saved = ss.story_service.get_ai_narration(MID, "hi")
        self.assertEqual([x["narration"] for x in saved], ["Old 1.", "Old 2."])
        self.assertTrue(all("source_language" not in x for x in saved), "old saves are kept as they were")


    def test_single_page_segment_gets_and_records_the_source_language(self):
        self.doc = {"source_language": "ko"}
        seg = asyncio.run(ss.story_service.generate_segment_from_ai(MID, None, 1, "", lang="en"))
        self.assertEqual((self.calls[0]["source_language"], self.calls[0]["lang"]), ("ko", "en"))
        self.assertEqual(seg.language, "en")
        self.assertEqual(seg.generation_config["source_language"], "ko")
        self.calls.clear()
        self.doc = {}
        seg = asyncio.run(ss.story_service.generate_segment_from_ai(MID, None, 1, "", lang="en"))
        self.assertNotIn("source_language", self.calls[0])
        self.assertIsNone(seg.generation_config["source_language"])


class MagicSession(unittest.TestCase):
    def test_session_language_to_canonical(self):
        cases = [
            ({"language": "ja"}, "ja"),
            ({"language": "ko", "page_lang": "ko"}, "ko"),
            ({"language": "zh-TW", "page_lang": "zh-TW"}, "zh-Hant"),
            ({"language": "zh", "chinese_script": {"variant": "simplified", "source": "text"}}, "zh-Hans"),
            ({"language": "zh", "chinese_script": {"variant": "traditional", "source": "language tag"}}, "zh-Hant"),
            ({"language": "zh", "chinese_script": None}, None),
            ({"language": "en"}, "en"),
            ({"language": "hi"}, "hi"),
            ({}, None),
        ]
        for session, want in cases:
            self.assertEqual(mp.session_source_language(session)[0], want, session)
        self.assertIn("declared", mp.session_source_language({"language": "ko", "page_lang": "ko"})[1])


def _tesseract() -> bool:
    try:
        from test_magic_paste import tesseract_available

        return tesseract_available()
    except Exception:  # noqa: BLE001
        return False


@unittest.skipUnless(_tesseract(), "Tesseract not installed")
class MagicNarration(unittest.TestCase):
    """A captured picture chapter: its declared page language reaches the shared narrator."""

    def setUp(self):
        from test_magic_paste import APP

        self.app = APP
        self.c = TestClient(mm.app)
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    def _narrate(self, page_lang):
        from test_magic_paste import png

        manifest = {"file_count": 1, **({"page_lang": page_lang} if page_lang else {})}
        r = self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps(manifest)},
                        files=[("files", ("p.png", png("RUN NOW"), "image/png"))], headers={"Origin": self.app}).json()
        bid = next(b["id"] for b in r["session"]["blocks"] if b["kind"] == "image")
        seen = []

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, style=None,
                 image_override=None, **kw):
            seen.append({"lang": lang, **kw})
            return {"narration": "वह भागा।", "summary": "He ran.", "script": [], "_model": "fake"}

        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake):
            res = mp.narrate_image(self.sid, bid, "hi", ai=True)
        return res, seen

    def test_declared_traditional_chinese_page(self):
        res, seen = self._narrate("zh-TW")
        self.assertTrue(res["ok"], res)
        self.assertEqual((seen[0]["source_language"], seen[0]["lang"]), ("zh-Hant", "hi"))

    def test_declared_japanese_page(self):
        _, seen = self._narrate("ja")
        self.assertEqual(seen[0]["source_language"], "ja")

    def test_no_declared_language_calls_as_before(self):
        _, seen = self._narrate(None)
        self.assertNotIn("source_language", seen[0])


if __name__ == "__main__":
    unittest.main()
