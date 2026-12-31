"""Narration prompt asks for dialogue in the narration language (Gemini mocked)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from types import SimpleNamespace
from unittest import mock

from backend import story_service as ss

JA_OCR = "寒そうだな 斉藤……\nうん さっきまで外を見てたから"
REPLY = {"narration": "तभी कोई कहता है, \"सैतो, नींद आ रही है?\"", "script": [], "dialogue": [
    {"speaker": None, "text": "寒そうだな 斉藤……"}], "characters": [], "summary": "s"}


class DialogueTranslationPrompt(unittest.TestCase):
    def _prompt(self, lang: str) -> tuple[str, dict]:
        sent: dict = {}

        def fake_json(**kw):
            sent.update(kw if not sent else {})  # the page itself is asked for first
            return dict(REPLY)
        with mock.patch.object(ss, "settings_service", SimpleNamespace(get=lambda: SimpleNamespace(
                gemini_api_key="k", gemini_model="m"))), \
             mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
             mock.patch.object(ss, "_check_consent", return_value=True), \
             mock.patch.object(ss, "_gemini_generate_json", side_effect=fake_json) as call:
            out = ss._gemini_narrate_page("m1", 6, JA_OCR, lang=lang, image_override=(b"x", "image/png"))
        self.assertLessEqual(call.call_count, 2, "the page, and at most one request for lines left untranslated")
        return sent["prompt"], out

    def test_every_narration_language_gets_the_translation_rule(self):
        for lang in ("hi", "hindi", "hinglish", "en", "ja", "zh", "es", "ko"):
            prompt, _ = self._prompt(lang)
            self.assertIn(ss.DIALOGUE_TRANSLATION_INSTRUCTION, prompt, lang)
            self.assertIn(ss.language_instruction(lang), prompt, lang)  # existing language rule kept
            self.assertIn(JA_OCR, prompt, "the original Japanese is still given as the source")

    def test_rule_keeps_source_lines_and_forbids_copying_or_dropping(self):
        rule = ss.DIALOGUE_TRANSLATION_INSTRUCTION
        for must in ("translate it faithfully", "never copy the original script", "never drop a line",
                     "same speaker", "\"dialogue\" field keeps each line exactly"):
            self.assertIn(must, rule)

    def test_reply_is_used_unchanged(self):
        _, out = self._prompt("hi")
        self.assertEqual(out["narration"], REPLY["narration"])


# --- Deterministic language check, using the real saved Page 6 (Hindi) ---
import copy
import json as _json
from pathlib import Path as _Path

_P6 = _Path(__file__).resolve().parents[1] / "data" / "story" / "a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1" / "ai_narration_hi.json"
L1, L2 = "寒そうだな 斉藤……", "うん さっきまで外を見てたから"
T1, T2 = "नींद आ रही है क्या, सैतो……", "हाँ, अभी तक night duty पर था"
KANA = __import__("re").compile(r"[぀-ヿ]")


def _page6_reply(with_translation: bool) -> dict:
    """Gemini's real Page 6 reply shape (the saved narration as it came back)."""
    # Fixed copy of the ORIGINAL failing Page 6 reply (2026-12-07), not the
    # live file: the live page has since been regenerated correctly in Hindi.
    narration = (
        "फिर कहानी Eiroku University के hospital की तरफ बढ़ती है। बाहर university hospital का sign board "
        "दिखता है, और अंदर corridors और एक hallway भी नजर आता है जहाँ busts रखे हैं। तभी कोई कहता है, "
        f'"{L1}", और जवाब मिलता है, "{L2}".')
    script = [{"speaker": None, "text": "तभी कोई कहता है,", "kind": "narration"},
              {"speaker": None, "text": L1, "kind": "dialogue"},
              {"speaker": None, "text": ", और जवाब मिलता है,", "kind": "narration"},
              {"speaker": None, "text": L2, "kind": "dialogue"}]
    self_check = L1 in narration and L2 in narration
    assert self_check, "regression data must contain the copied Japanese lines"
    d1 = {"speaker": None, "text": L1, "type": "spoken"}
    d2 = {"speaker": None, "text": L2, "type": "spoken"}
    if with_translation:
        d1["translation"], d2["translation"] = T1, T2
    return {"narration": narration, "script": script, "dialogue": [d1, d2],
            "characters": ["斋藤 (implied)"], "summary": "s"}


class Page6LanguageCheck(unittest.TestCase):
    def _narrate(self, reply: dict, lang: str = "hi") -> dict:
        with mock.patch.object(ss, "settings_service", SimpleNamespace(get=lambda: SimpleNamespace(
                gemini_api_key="k", gemini_model="m"))), \
             mock.patch.object(ss, "GEMINI_AVAILABLE", True), \
             mock.patch.object(ss, "_check_consent", return_value=True), \
             mock.patch.object(ss, "_gemini_generate_json", return_value=reply) as call:
            out = ss._gemini_narrate_page("a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1", 6, JA_OCR, lang=lang,
                                          image_override=(b"x", "image/png"))
        self.assertLessEqual(call.call_count, 2, "at most the page and one small request for its untranslated lines")
        return out

    def test_page6_copied_japanese_is_replaced_by_the_replys_own_hindi(self):
        out = self._narrate(_page6_reply(True))
        tts = [out["narration"]] + [p["text"] for p in out["script"]]
        self.assertFalse(any(KANA.search(t) for t in tts), "no Japanese reaches Hindi TTS")
        self.assertIn(T1, out["narration"])
        self.assertIn(T2, out["narration"])
        self.assertEqual([p["text"] for p in out["script"] if p["kind"] == "dialogue"], [T1, T2],
                         "both lines kept, same order")
        self.assertEqual([d["text"] for d in out["dialogue"]], [L1, L2], "Japanese kept as source reference")

    def test_page6_without_translations_is_rejected_not_saved(self):
        out = self._narrate(_page6_reply(False))
        self.assertEqual(out["error"], "untranslated_dialogue")
        self.assertIn("Page 6", out["detail"])
        self.assertIn("untranslated_dialogue", ss.GEMINI_ERROR_GUIDANCE)

    def test_english_narration_gets_the_same_repair(self):
        reply = _page6_reply(True)
        reply["dialogue"][0]["translation"], reply["dialogue"][1]["translation"] = "Cold, Saito…", "Yeah, I was looking outside until just now"
        out = self._narrate(reply, lang="en")
        self.assertFalse(KANA.search(out["narration"]))
        self.assertIn("Cold, Saito…", out["narration"])
        self.assertTrue(out["narration"].startswith(reply["narration"].split('"')[0][:10]))

    def test_non_japanese_sources(self):
        ko = {"narration": 'He shouts, "어디 가는 거야!"', "script": [], "characters": [],
              "dialogue": [{"speaker": "Min", "text": "어디 가는 거야!", "translation": "Where are you going!"}]}
        out = self._narrate(ko, lang="en")
        self.assertEqual(out["narration"], 'He shouts, "Where are you going!"')
        zh = {"narration": '他说："我们走吧"', "script": [], "characters": [],
              "dialogue": [{"speaker": None, "text": "我们走吧", "translation": "चलो चलते हैं"}]}
        # The copied line is repaired; a 2-letter remnant (他说) is below the
        # line threshold, like a short name, and is not treated as dialogue.
        self.assertEqual(self._narrate(zh, lang="hi")["narration"], '他说："चलो चलते हैं"')

    def test_names_and_matching_languages_are_left_alone(self):
        ok = {"narration": "सैतो (斉藤) थककर कहता है, \"मैं ठीक हूँ\" और もりかわハルト मुस्कुराता है।", "script": [],
              "characters": ["もりかわハルト"], "dialogue": [{"speaker": "Saito", "text": "大丈夫", "translation": "मैं ठीक हूँ"}]}
        out = self._narrate(copy.deepcopy(ok))
        # The page is never refused for a name. A copy of it in brackets is not spoken (no voice can say it).
        self.assertEqual(out["narration"], ok["narration"].replace(" (斉藤)", ""), "short names and listed names refuse nothing")
        ja = _page6_reply(False)
        out = self._narrate(ja, lang="ja")
        self.assertIn(L1, out["narration"], "Japanese narration keeps Japanese dialogue")

    def test_prompt_asks_for_a_translation_per_line(self):
        self.assertIn('"translation": "the same line in the narration language"', ss._NARRATION_PROMPT)

    def test_old_saved_page_is_flagged_for_display_only(self):
        saved = [{"page_number": 6, "language": "hi", "narration": _page6_reply(False)["narration"], "script": []},
                 {"page_number": 7, "language": "hi", "narration": "सब ठीक है।", "script": []}]
        before = _json.dumps(saved, ensure_ascii=False)
        shown = ss.present_segments(saved)
        self.assertTrue(any("Regenerate This Page" in c for c in shown[0]["order_check"]))
        self.assertFalse(shown[1].get("order_check"))
        self.assertEqual(_json.dumps(saved, ensure_ascii=False), before, "saved data not modified")


if __name__ == "__main__":
    unittest.main()
