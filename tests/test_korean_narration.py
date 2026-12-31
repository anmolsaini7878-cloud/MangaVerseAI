"""Korean as a narration (output) language, added at the owner's request 22 Dec.
Offline: replies are stand-ins, so this proves the app's rules, not Gemini's Korean."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import unittest
from types import SimpleNamespace
from unittest import mock

from backend import story_service as ss

KO = "문이 천천히 열린다. 지훈은 숨을 죽인 채 한 걸음 물러섰다."
JA_LINE = "寒そうだな今日はもう帰れ"


def narrate(reply, lang="ko", ocr=JA_LINE):
    sent = {}

    def fake(**kw):
        sent.update(kw)
        return dict(reply)
    with mock.patch.object(ss, "settings_service", SimpleNamespace(get=lambda: SimpleNamespace(gemini_api_key="k", gemini_model="m"))), \
         mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
         mock.patch.object(ss, "_gemini_generate_json", side_effect=fake):
        out = ss._gemini_narrate_page("m1", 1, ocr, lang=lang, image_override=(b"x", "image/png"))  # noqa: SLF001
    return sent["prompt"], out


class KoreanNarration(unittest.TestCase):
    def test_korean_reply_is_accepted_unchanged(self):
        prompt, out = narrate({"narration": KO, "script": [{"speaker": None, "text": KO}], "dialogue": []})
        self.assertIn("natural spoken Korean", prompt)
        self.assertEqual(out.get("narration"), KO)
        self.assertNotIn("error", out)

    def test_copied_japanese_line_is_replaced_by_its_translation(self):
        d = [{"speaker": None, "text": JA_LINE, "translation": "졸려 보이네. 오늘은 이만 돌아가."}]
        _, out = narrate({"narration": f"그가 말했다. {JA_LINE}", "script": [], "dialogue": d})
        self.assertIn("졸려 보이네", out["narration"])
        self.assertNotIn(JA_LINE, out["narration"])
        self.assertEqual(out["dialogue"][0]["text"], JA_LINE, "the page's own words are kept as the source")

    def test_untranslated_source_is_rejected_not_spoken(self):
        _, out = narrate({"narration": f"그가 말했다. {JA_LINE}", "script": [], "dialogue": []})
        self.assertEqual(out.get("error"), "untranslated_dialogue", out)

    def test_other_languages_still_refuse_korean_lines(self):
        self.assertTrue(ss.foreign_runs("He said 오늘은 이만 돌아가", "en"))
        self.assertEqual(ss.foreign_runs(KO, "ko"), [])

    def test_saved_separately_from_other_languages(self):
        self.assertTrue(ss._ai_narration_path("m", "ko").name.endswith("ai_narration_ko.json"))  # noqa: SLF001


JA = "寒そうだな。今日はもう帰れ。"
ZH = "今天的天气很好，我们走吧。"
EN = "The door opened and she walked slowly into the dark room."
ES = "La puerta se abrió y ella entró despacio en la habitación oscura."


class AllLanguagesInBooksAndMagic(unittest.TestCase):
    """Books and Magic Copy-Paste used to narrate in Hindi and English only."""

    def test_only_text_in_the_narration_language_is_spoken_as_it_is(self):
        texts = {"ko": KO, "ja": JA, "zh": ZH, "en": EN, "hi": "दरवाज़ा धीरे से खुला।"}
        for lang in ss.SUPPORTED_LANGUAGES:
            for own, text in texts.items():
                self.assertEqual(ss.spoken_script_fits(text, lang), own == lang, (own, lang))

    def test_shared_scripts_are_decided_by_the_source_language(self):
        self.assertFalse(ss.spoken_script_fits(EN, "es", "en"), "English text would be read by a Spanish voice")
        self.assertTrue(ss.spoken_script_fits(ES, "es", "es"))
        self.assertFalse(ss.spoken_script_fits(ES, "en", "es-MX"))
        self.assertFalse(ss.spoken_script_fits("斉藤先生", "zh", "ja"), "kanji-only Japanese is not Chinese")
        self.assertTrue(ss.spoken_script_fits("斉藤先生", "ja", "ja"))
        self.assertTrue(ss.spoken_script_fits("今天天氣很好", "zh", "zh-Hant"))

    def test_an_untranslated_reply_is_refused_in_every_language(self):
        from backend import book_translation as bt
        good = {"ko": KO, "ja": JA, "zh": ZH, "es": ES, "hi": "दरवाज़ा खुला और वह अंदर आई।"}
        for lang, text in good.items():
            self.assertTrue(bt.in_target_language([EN], [text], lang), lang)
            self.assertFalse(bt.in_target_language([EN], [EN], lang), lang)
        self.assertTrue(bt.in_target_language(["Tom"], ["Tom"], "ko"), "a single name may stay as it is")

    def test_book_section_is_translated_to_korean_with_one_shared_client(self):
        import tempfile
        from pathlib import Path
        from backend import book_translation as bt
        made, prompts = [], []

        def client(api_key):
            made.append(1)
            return object()

        def send(c, *, model, contents, **kw):
            prompts.append(contents)
            n = contents.count('"i":')
            return SimpleNamespace(text=__import__("json").dumps({"paragraphs": [KO] * n}, ensure_ascii=False), usage_metadata=None)
        settings = SimpleNamespace(gemini_api_key="k-ko", gemini_model="m", gemini_enabled=True)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(bt, "settings_service", SimpleNamespace(get=lambda: settings)), \
             mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(bt, "quota_blocked", return_value=None), \
             mock.patch.object(ss, "_genai", SimpleNamespace(Client=client)), mock.patch.object(bt.gemini_limits, "generate_content", side_effect=send):
            run = lambda paras: bt.translate_paragraphs(paras, "en", "ko", store_path=Path(d) / "ko.json", lock_key="t")  # noqa: E731
            a, b, again = run([EN, EN + " Again."]), run([EN + " Later."]), run([EN + " Later."])
        self.assertEqual((a["ok"], a["paragraphs"], b["ok"], again["cached"]), (True, [KO, KO], True, True))
        self.assertEqual((len(prompts), len(made)), (2, 1))
        self.assertIn("into Korean", prompts[0])
        self.assertIn("natural spoken Korean", prompts[0])

    def test_magic_endpoints_accept_the_apps_languages_only(self):
        from fastapi import HTTPException
        from backend import magic_paste as mp
        for lang in ("hi", "en", "ja", "zh", "es", "ko"):
            mp._check_narration_language(lang)  # noqa: SLF001
        with self.assertRaises(HTTPException):
            mp._check_narration_language("fr")  # noqa: SLF001


class DrawingsReadAsText(unittest.TestCase):
    """Lines with the kinds of mistakes Tesseract makes on a scanned page."""

    REAL = ["斉藤先生", "君にはこの花壇の受け持ちをお願いする", "クロマツ(五年目)は水を控えて作業記録を書いておいてくれ",
            "やる事るそれだけだ", "僕と一緒じないんです", "何言ってるん", "このくらい見習い一人でやるのは下るの庭園でも"]
    NOISE = ["\\\\N", "ーー一一", "のwwザーうぅ\\N", "がテテベベミミNs\\メ>", "ミ", "/", "V", "N", "NNN", "・", "、ググ\\\\"]

    def test_noise_goes_and_every_dialogue_line_stays_in_order(self):
        from backend.lettering import drop_drawing_lines
        mixed = [x for pair in zip(self.REAL, self.NOISE) for x in pair] + self.NOISE[len(self.REAL):]
        self.assertEqual(drop_drawing_lines("\n".join(mixed)).split("\n"), self.REAL)

    def test_short_real_lines_and_other_languages_are_untouched(self):
        from backend.lettering import drop_drawing_lines
        short = "待って！\nえ……？\n！？\n……\nドン\nはい\nOK\nCT\nあ\nうん"
        self.assertEqual(drop_drawing_lines(short), short)
        for text in (KO + "\n\\\\N", ZH + "\n一一\nN", EN + "\n|\n/", "", None):
            self.assertEqual(drop_drawing_lines(text), text)

    def test_the_narrator_is_sent_the_dialogue_without_the_noise(self):
        sent = []
        settings = SimpleNamespace(gemini_api_key="k", gemini_model="m", gemini_enabled=True, consent_mode="always",
                                   external_consent=True)
        with mock.patch.object(ss, "settings_service", SimpleNamespace(get=lambda: settings)), \
             mock.patch.object(ss, "GEMINI_AVAILABLE", True), mock.patch.object(ss, "_check_consent", return_value=True), \
             mock.patch.object(ss, "_gemini_generate_json", side_effect=lambda **kw: sent.append(kw["prompt"]) or {"error": "stop"}):
            ss._gemini_narrate_page("0" * 32, 1, "\n".join(self.REAL + self.NOISE), story_so_far="", lang="en",  # noqa: SLF001
                                    total_pages=3, image_override=(b"x", "image/png"))
        self.assertEqual(len(sent), 1)
        for line in self.REAL:
            self.assertIn(line, sent[0])
        self.assertNotIn("テテベベ", sent[0])
        self.assertNotIn("ザーうぅ", sent[0])


if __name__ == "__main__":
    unittest.main()
