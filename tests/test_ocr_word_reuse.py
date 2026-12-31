"""19 Dec: a page whose rotation check fired read the same image's word boxes
three times (measured 7.7 s of 32.6 s on a Japanese test book p8). The words already read for
the image that is finally used are reused - same call, same result."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import unittest
from unittest import mock

from PIL import Image

from backend import ocr_service as osv


def _w(text, conf):
    return osv.OcrWord(text=text, confidence=conf, left=1, top=2, width=3, height=4)


class WordReuse(unittest.TestCase):
    def _run(self, shown_conf, turned_conf):
        svc = osv.OcrService()
        img = Image.new("RGB", (40, 60), "white")
        calls = []

        def words(image, lang, strict=False):
            calls.append(image.size)
            return [_w("縦", shown_conf if image.size == (40, 60) else turned_conf)]

        with mock.patch.object(osv, "tesseract_available", return_value=True), \
                mock.patch.object(osv, "available_languages", return_value=["jpn"]), \
                mock.patch.object(svc, "detect_rotation", return_value=(90, 99.0)), \
                mock.patch.object(osv, "ocr_text_and_data", return_value=None), \
                mock.patch.object(osv, "ocr_image", return_value=("縦", "jpn", [])), \
                mock.patch.object(svc, "_extract_words", side_effect=words), \
                mock.patch.object(svc, "_read_bubbles", side_effect=lambda im, lang, ws: (ws, None)):
            res = svc._ocr_pil(img, "jpn")  # noqa: SLF001
        return calls, res

    def test_kept_as_shown_two_word_passes_not_three(self):
        calls, res = self._run(80, 40)
        self.assertEqual(calls, [(40, 60), (60, 40)])
        self.assertEqual(res.words[0].confidence, 80)

    def test_turned_page_reuses_the_turned_words(self):
        calls, res = self._run(30, 90)
        self.assertEqual(calls, [(40, 60), (60, 40)])
        self.assertEqual(res.words[0].confidence, 90)
        self.assertTrue(any("turning it 90" in n for n in res.notes))
