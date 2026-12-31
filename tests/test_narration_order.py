"""Ordered OCR as a reading-order reference for Gemini narration (mocked; no API call)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from backend import ocr_service as o
from backend import story_service as s

MID = "a" * 32
OCR = "Caption: Tokyo, 1999\n\n\"Wait for me!\"\n\n(I can't stop now)\n\nBOOM"


def _cached(conf, ordered=True):
    notes = ["Text blocks put in right-to-left manga reading order."] + ([o.ORDER_NOTE] if ordered else [])
    return o.OcrPageResult(page_number=3, text=OCR, lang="eng", confidence=conf, notes=notes)


class PromptReference(unittest.TestCase):
    def _prompt(self, cached, ocr_text=OCR, lang="hi"):
        captured = {}

        def fake_json(**kw):
            captured["prompt"] = kw["prompt"]
            captured["image"] = kw["image_bytes"]
            told = "Rain falls. \"Wait for me!\" she cries." if lang == "en" else "बारिश हो रही है। \"मेरे लिए रुको!\" वो चिल्लाई।"
            return {"narration": told, "dialogue": [{"text": "Wait for me!"}]}

        settings = SimpleNamespace(gemini_api_key="x", gemini_model="gemini-3.6-flash")
        with mock.patch.object(s.settings_service, "get", return_value=settings), \
                mock.patch.object(s, "GEMINI_AVAILABLE", True), \
                mock.patch.object(s, "_check_consent", return_value=True), \
                mock.patch.object(s, "_get_page_image_bytes", return_value=(b"IMG", "image/jpeg", 800, 1200)), \
                mock.patch.object(s, "_gemini_generate_json", side_effect=fake_json), \
                mock.patch.object(o.ocr_service, "_load_cache", return_value=cached):
            res = s._gemini_narrate_page(MID, 3, ocr_text, lang=lang, total_pages=10)
        return captured, res

    def test_reliable_ordered_ocr_is_sent_as_reference_with_the_image(self):
        cap, res = self._prompt(_cached(88.0))
        self.assertIn("already arranged in the page's reading order", cap["prompt"])
        self.assertIn("(average OCR confidence 88%)", cap["prompt"])
        self.assertIn("follow the image", cap["prompt"])
        self.assertIn(OCR, cap["prompt"])
        self.assertEqual(cap["image"], b"IMG")  # the page image is still sent
        self.assertEqual(res["order_check"], [])

    def test_low_confidence_keeps_the_original_prompt(self):
        cap, _ = self._prompt(_cached(55.0))
        self.assertIn(s.OCR_HEADING, cap["prompt"])
        self.assertNotIn("already arranged", cap["prompt"])

    def test_old_cache_without_layout_order_keeps_the_original_prompt(self):
        cap, _ = self._prompt(_cached(95.0, ordered=False))
        self.assertIn(s.OCR_HEADING, cap["prompt"])

    def test_no_ocr_keeps_the_original_prompt(self):
        cap, _ = self._prompt(None, ocr_text="")
        self.assertIn(s.OCR_HEADING + "\n(none)", cap["prompt"])

    def test_english_and_hindi_requests_have_the_same_shape(self):
        for lang in ("en", "hi"):
            cap, res = self._prompt(_cached(88.0), lang=lang)
            self.assertIn("narration", res)
            self.assertIn("OCR text for this page", cap["prompt"])


class OrderCheck(unittest.TestCase):
    def test_repeated_sentence_and_dialogue(self):
        w = s.order_check("The rain keeps falling on the town. The rain keeps falling on the town.",
                          [{"text": "Run!"}, {"text": "Run!"}], "", reliable=False)
        self.assertIn("A sentence is repeated in the narration.", w)
        self.assertIn("A dialogue line is listed twice.", w)

    def test_missing_dialogue_only_flagged_with_reliable_ocr(self):
        self.assertTrue(any("may be missing" in x for x in s.order_check("A quiet page.", [], OCR, reliable=True)))
        self.assertEqual(s.order_check("A quiet page.", [], OCR, reliable=False), [])

    def test_reordered_dialogue_in_the_same_language(self):
        w = s.order_check("x", [{"text": "BOOM"}, {"text": "Wait for me!"}], OCR, reliable=True)
        self.assertIn("Dialogue order differs from the OCR reading order.", w)
        self.assertEqual(s.order_check("x", [{"text": "Wait for me!"}, {"text": "BOOM"}], OCR, reliable=True), [])

    def test_translation_is_never_flagged(self):
        jp = "待って！\n\n止まれない\n\nドーン"
        hi = [{"text": "रुको!"}, {"text": "मैं अब रुक नहीं सकता"}]
        self.assertEqual(s.order_check("वह चिल्लाती है, \"रुको!\"", hi, jp, reliable=True), [])


class OcrMarker(unittest.TestCase):
    def test_rtl_layout_ordering_marks_the_cache(self):
        words = [o.OcrWord("A", 90, 600, 160, 200, 100, 1, 1), o.OcrWord("B", 90, 150, 100, 200, 100, 2, 1)]
        fake = o.OcrPageResult(page_number=0, text="B A", lang="eng", confidence=90.0, words=words)
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "p.png"
            img.write_bytes(b"x")
            with mock.patch.object(o.ocr_service, "ocr_image_file", return_value=fake), \
                    mock.patch.object(o.ocr_service, "_save_cache"):
                res = o.ocr_service.ocr_page(MID, 1, img, use_cache=False, reading_direction="rtl")
        self.assertEqual(res.text.split("\n\n"), ["A", "B"])
        self.assertIn(o.ORDER_NOTE, res.notes)

    def test_ltr_page_is_not_marked(self):
        fake = o.OcrPageResult(page_number=0, text="hello", lang="eng", confidence=90.0)
        with tempfile.TemporaryDirectory() as tmp:
            img = Path(tmp) / "p.png"
            img.write_bytes(b"x")
            with mock.patch.object(o.ocr_service, "ocr_image_file", return_value=fake), \
                    mock.patch.object(o.ocr_service, "_save_cache"):
                res = o.ocr_service.ocr_page(MID, 1, img, use_cache=False, reading_direction="ltr")
        self.assertNotIn(o.ORDER_NOTE, res.notes)


if __name__ == "__main__":
    unittest.main()
