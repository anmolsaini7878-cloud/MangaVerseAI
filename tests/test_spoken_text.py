"""Narration and script say the same, whatever voice speaks (25 Dec)."""
import unittest

from backend import spoken_text as st
from backend import story_service as ss


def part(text, speaker=None, kind="narration"):
    return {"speaker": speaker, "text": text, "kind": kind, "tone": "neutral"}


def letters(parts):
    return "".join(st._index(p["text"])[0] for p in parts)  # noqa: SLF001


class Whole(unittest.TestCase):
    def test_script_with_dialogue_only_gets_the_narrator_back(self):
        n = 'बंदरगाह पर नावें लौट रही हैं। बूढ़ा माली सोचता है, "...मगर रस्सी अब भी गीली है।" वह आगे सोचता है, "अब दीया जलाना चाहिए।"'
        s = [part("...मगर रस्सी अब भी गीली है।", "Mali", "thought"), part("अब दीया जलाना चाहिए।", "Mali", "thought")]
        n2, s2 = st.whole(n, s)
        self.assertEqual(n2, n)
        self.assertEqual([p["text"] for p in s2],
                         ["बंदरगाह पर नावें लौट रही हैं। बूढ़ा माली सोचता है,", s[0]["text"], "वह आगे सोचता है,", s[1]["text"]])
        self.assertEqual([p["speaker"] for p in s2], [None, "Mali", None, "Mali"])
        self.assertEqual(letters(s2), st._index(n)[0])  # noqa: SLF001 - everything once, nothing new

    def test_narration_with_a_part_of_the_script_is_completed(self):
        # The form of a real answer (25 Dec, gemini-3.8-flash).
        s = [part("वह अपनी कलाई देखता है, और सोचता है,"), part('"Oh, मैंने इसे रोक लिया?"', "P", "thought"),
             part("वो बुदबुदाता है,"), part('"Huh...?"', "P", "thought")]
        n, s2 = st.whole('वह अपनी कलाई देखता है, और सोचता है, "Oh, मैंने इसे रोक लिया?"', s)
        self.assertEqual(n, " ".join(p["text"] for p in s))
        self.assertEqual(s2, s)

    def test_the_same_text_stays_as_it_is(self):
        s = [part("He runs."), part("Stop!", "A", "dialogue")]
        self.assertEqual(st.whole('He runs. "Stop!"', s), ('He runs. "Stop!"', s))
        self.assertEqual(st.whole("Only text.", []), ("Only text.", []))
        self.assertEqual(st.whole("Only text.", None), ("Only text.", []))

    def test_a_short_line_is_not_looked_for_inside_a_word(self):
        n = 'She cannot sleep. "Can?" he asks.'
        got = st.whole(n, [part("Can?", "He", "dialogue")])[1]
        self.assertEqual([p["text"] for p in got], ["She cannot sleep.", "Can?", "he asks."])

        n = 'किम रुककर पूछते हैं, "हं?" फिर वह चलता है।'
        got = st.whole(n, [part("हं?", "Kim", "dialogue")])[1]
        self.assertEqual([p["text"] for p in got], ["किम रुककर पूछते हैं,", "हं?", "फिर वह चलता है।"])

    def test_a_line_said_twice_keeps_its_places(self):
        n = '"No." He looks away. "No." He leaves.'
        got = st.whole(n, [part("No.", "A", "dialogue"), part("No.", "A", "dialogue")])[1]
        self.assertEqual([p["text"] for p in got], ["No.", "He looks away.", "No.", "He leaves."])

    def test_not_word_for_word_the_whole_narration_is_read_by_one_voice(self):
        n = "The old man walks slowly through the market and says that he will never come back to this town."
        got = st.whole(n, [part("that he will never come back to this town", "Old man", "dialogue"),
                           part("The old man walks slowly", None)])
        self.assertEqual(got, (n, []))

    def test_different_texts_are_left_alone(self):
        s = [part("Completely different words here, and quite a few more of them.")]
        self.assertEqual(st.whole("The rain falls on the roof.", s), ("The rain falls on the roof.", s))

    def test_a_saved_page_is_completed_for_speaking_only(self):
        saved = {"page_number": 1, "language": "en", "narration": 'Rain falls. "Run!"', "dialogue": "",
                 "script": [part("Run!", "A", "dialogue")]}
        shown = ss.present_segments([saved])[0]
        self.assertEqual([p["text"] for p in shown["script"]], ["Rain falls.", "Run!"])
        self.assertEqual(len(saved["script"]), 1)


class SamePath(unittest.TestCase):
    def test_a_whole_answer_goes_through_all_checks(self):
        """Through the real checks of a page: the lines only the script had are voiced, nothing is reported missing."""
        data = {"narration": 'Kim looks up. "Who is there?"',
                "script": [part("Kim looks up."), part("Who is there?", "Kim", "dialogue"), part("Nobody answers me.", "Kim", "thought")],
                "dialogue": [{"speaker": "Kim", "text": "WHO IS THERE?", "translation": "Who is there?", "type": "spoken", "panel": 1},
                             {"speaker": "Kim", "text": "NOBODY ANSWERS ME.", "translation": "Nobody answers me.", "type": "thought", "panel": 1}]}
        out = ss._finish_page_reply(data, manga_id="", page_number=1, lang="en", ocr_text="", raw_ocr_text="",  # noqa: SLF001
                                    ocr_withheld=False, known_characters=[])
        self.assertNotIn("error", out)
        self.assertIn("Nobody answers me.", out["narration"])
        self.assertFalse(out.get("unvoiced_lines"))


if __name__ == "__main__":
    unittest.main()
