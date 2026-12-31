"""Speaker attribution and sideways pages (audit 2026-12-14, T1/T2).

On a real page the model gave a two-person exchange to "Doctor" and an
invented third person "Colleague" (English), and to "Senior Doctor" /
"Young Doctor" (Hindi), with nothing in ``uncertain``. A sideways-printed
Japanese page was misread and mistranslated. Fixes tested here:
- a line given to a description (not a name) is listed in ``uncertain``
  (the line itself is kept unchanged);
- the shared narration prompt (Story and Magic) states the speaker-evidence
  and orientation rules.
Only the Gemini call is faked; no network; isolated data dir.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import backend.story_service as ss
from backend.config import DATA_DIR
from backend.settings import settings_service

# The shapes the model returned on the real page (texts shortened).
EN = {"dialogue": [{"speaker": "Doctor", "text": "I've been waiting at the harbour since the first ferry left..."},
                   {"speaker": "Colleague", "text": "Me too."},
                   {"speaker": "Saito", "text": "Then I win."}],
      "script": [{"speaker": None, "text": "Inside the boat house..."}, {"speaker": "Saito", "text": "Then I win."}]}
HI = {"dialogue": [{"speaker": "Senior Doctor", "text": "पहली नाव के जाने के बाद से, मैं बंदरगाह पर ही खड़ा हूँ..."},
                   {"speaker": "Young Doctor", "text": "मैं भी... तो फिर साथ चलते हैं!"}],
      "script": [{"speaker": "Senior Doctor", "text": "पहली नाव के जाने के बाद से..."}]}


class Doubts(unittest.TestCase):
    def test_descriptions_are_flagged_names_are_not(self):
        notes = ss.speaker_doubts(EN)
        self.assertEqual(len(notes), 2)
        self.assertTrue(any('"Colleague"' in n and "Me too." in n for n in notes))
        self.assertTrue(any('"Doctor"' in n for n in notes))
        self.assertFalse(any('"Saito"' in n for n in notes))

    def test_hindi_output_is_flagged_too(self):
        notes = ss.speaker_doubts(HI)
        self.assertTrue(any('"Young Doctor"' in n and "मैं भी" in n for n in notes))
        self.assertTrue(any('"Senior Doctor"' in n for n in notes))

    def test_devanagari_descriptions_and_articles(self):
        self.assertTrue(ss.speaker_doubts({"dialogue": [{"speaker": "डॉक्टर", "text": "रुको!"}]}))
        self.assertTrue(ss.speaker_doubts({"dialogue": [{"speaker": "the tall stranger", "text": "Wait."}]}))

    def test_names_placeholders_and_narrator_are_not_flagged(self):
        r = {"dialogue": [{"speaker": "Hayato", "text": "Right."}, {"speaker": "Hiramatsu sensei", "text": "Oi."},
                          {"speaker": None, "text": "The door opens."}, {"speaker": "unknown", "text": "Who?"},
                          {"speaker": "Minami Makoto", "text": "Hm."}]}
        self.assertEqual(ss.speaker_doubts(r), [])

    def test_a_line_that_calls_the_name_it_was_given_to(self):
        """30 Dec, real Gemini: "Haruka, the bell won't ring!" was given to Haruka."""
        for sp, text, tr in (("Haruka", "ハルカ、鐘が鳴らない！", "Haruka, the bell won't ring!"), ("Minsu", "Minsu, look!", ""),
                             ("민수", "민수야, 탑 위에 누가 있어!", ""), ("小雨", "小雨，把灯给我。", ""), ("Ines", "¡Ines! ¡Ven!", ""), ("हारुका", "हारुका, रुको!", "")):
            notes = ss.speaker_doubts({"dialogue": [{"speaker": sp, "text": text, "translation": tr}]})
            self.assertEqual(len(notes), 1, (sp, text)); self.assertIn("said TO", notes[0])
        for sp, text in (("Haruka", "I am Haruka, and I stay."), ("Haruka", "Haruka is my name."), ("Ken", "Kenta, look!"), ("Ken", "Look, Ken!")):
            self.assertEqual(ss.speaker_doubts({"dialogue": [{"speaker": sp, "text": text}]}), [], text)

    def test_a_line_that_speaks_about_the_person_it_was_given_to(self):
        """31 Dec, real Gemini: "I did, Grandfather. Kenta rang the bell." was given to Kenta."""
        for sp, text in (("Kenta", "I did, Grandfather. Kenta rang the bell."), ("Kenta", "मैंने जलाया, दादाजी। Kenta ने घंटी बजाई।"),
                         ("ケンタ", "うん。ケンタは鐘を鳴らした。"), ("केंटा", "केंटा घंटी बजा रहा था।")):
            notes = ss.speaker_doubts({"dialogue": [{"speaker": sp, "text": text}]})
            self.assertEqual(len(notes), 1, (sp, text)); self.assertIn("speaks about that person", notes[0])
        for sp, text in (("Kenta", "I, Kenta, rang the bell."), ("Kenta", "My name is Kenta Mori."), ("Kenta", "मैं Kenta बोल रहा हूँ"), ("ケンタ", "僕はケンタです。"),
                         ("Ken", "Kenta rang the bell."), ("Kenta", "Somebody rang the bell.")):
            self.assertEqual(ss.speaker_doubts({"dialogue": [{"speaker": sp, "text": text}]}), [], text)

    def test_the_shared_instructions_say_who_a_called_name_is(self):
        self.assertIn("is the LISTENER", ss._NARRATION_PROMPT)

    def test_garbage_input_is_ignored(self):
        self.assertEqual(ss.speaker_doubts({"dialogue": "Doctor: hi", "script": [None, 3]}), [])


class Prompt(unittest.TestCase):
    def test_speaker_evidence_rules(self):
        p = ss._NARRATION_PROMPT  # noqa: SLF001
        self.assertIn("NEVER create an extra person to hold a line", p)
        self.assertIn('use null for its speaker and add that line to "uncertain"', p)
        self.assertIn("僕 / 俺 / オレ", p)

    def test_orientation_rule(self):
        p = ss._NARRATION_PROMPT  # noqa: SLF001
        self.assertIn("printed sideways or upside down", p)
        self.assertIn("do\n  NOT guess its words", p)


MID = "cd" * 16


class SavedSegment(unittest.TestCase):
    """The real save path: a fake answer with a description speaker ends up
    flagged in the stored segment; the line is unchanged."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._story = ss.STORY_DIR
        ss.STORY_DIR = Path(self._tmp.name)
        st = settings_service.get()
        self._orig = (st.gemini_api_key, st.consent_mode)
        st.gemini_api_key, st.consent_mode = "fake-key", "session"
        self.base = DATA_DIR / "manga" / MID
        (self.base / "pages").mkdir(parents=True, exist_ok=True)
        (self.base / "pages" / "page-0001.jpg").write_bytes(b"\xff\xd8\xff page \xff\xd9")

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, **_k):
            return {"narration": "They compare how little they slept.", "dialogue": EN["dialogue"],
                    "script": EN["script"], "characters": ["Saito", "Colleague"], "summary": "S",
                    "scene_transition": False, "uncertain": ["the sound effect"], "_model": "m"}

        self._p = [mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake),
                   mock.patch("backend.library.library_service.get", return_value=SimpleNamespace(manga_id=MID, page_count=1)),
                   mock.patch("backend.ocr_service.ocr_service._load_cache", return_value=None)]
        for p in self._p:
            p.start()

    def tearDown(self):
        for p in self._p:
            p.stop()
        ss.STORY_DIR = self._story
        st = settings_service.get()
        st.gemini_api_key, st.consent_mode = self._orig
        shutil.rmtree(self.base, ignore_errors=True)
        self._tmp.cleanup()

    def test_flagged_and_unchanged(self):
        asyncio.run(ss.story_service.generate_chapter_narration(MID))
        seg = ss.story_service.get_ai_narration(MID, "en")[0]
        self.assertEqual(seg["uncertain"][0], "the sound effect", "the model's own notes come first")
        self.assertTrue(any('"Colleague"' in u for u in seg["uncertain"]))
        self.assertIn("Colleague: Me too.", seg["dialogue"], "the line is kept as the model gave it")
        self.assertFalse(seg["invented_content"])



class Rules(unittest.TestCase):
    def test_story_and_magic_are_told_to_keep_people_and_names_apart(self):
        """Real answers of 30 Dec: two bubbles became one quote said together ("me" -> "us"), and a name in
        kana became an ordinary Hindi word that looks like it. Both prompts, one page and several, use this text."""
        p = " ".join(ss._NARRATION_PROMPT.split())
        self.assertIn("never join them into one quote said together", p)
        self.assertIn('never turn one person\'s "I"/"me" into "we"/"us"', p)
        self.assertIn("spelled by exactly those sounds", p)
        src = Path(ss.__file__).read_text(encoding="utf-8")
        self.assertEqual(src.count('f"{_instruction(lang)}'), 2)  # the same text, with the language by its name


if __name__ == "__main__":
    unittest.main()
