"""Final speed round (23 Dec): the shared OCR runs its Tesseract passes at the
same time, Magic reuses the direction detection's language vote, and a Magic
read-ahead group reads its pictures together. Stand-ins only; no Gemini."""
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
import threading
import time
import unittest
from unittest import mock

from PIL import Image

from backend import magic_paste as mp, ocr_service as osv
from backend.ocr import OcrError, OcrTimeout

W = osv.OcrWord


class ConcurrentOcrPasses(unittest.TestCase):
    def run_ocr(self, rotation=(0, 0.0), text_exc=None, words_exc=None, strict=True):
        img = Image.new("RGB", (60, 80), "white")
        calls = {"text": [], "words": [], "rotation": 0}
        live = {"now": 0, "max": 0}
        lock = threading.Lock()

        def busy():
            with lock:
                live["now"] += 1; live["max"] = max(live["max"], live["now"])
            time.sleep(0.15)
            with lock:
                live["now"] -= 1

        def rot(im):
            calls["rotation"] += 1; busy(); return rotation

        def text(im, lang=None):
            calls["text"].append(im.size); busy()
            if text_exc: raise text_exc
            return ("HELLO THERE", lang, [])

        def words(im, lang, strict=False):
            calls["words"].append((im.size, lang)); busy()
            if words_exc: raise words_exc
            return [W("HELLO", 95, 1, 1, 10, 5, 1, 1), W("THERE", 95, 12, 1, 10, 5, 1, 1)]
        with mock.patch.object(osv, "tesseract_available", return_value=True), \
             mock.patch.object(osv, "available_languages", return_value=("eng",)), \
             mock.patch.object(osv.ocr_service, "detect_rotation", side_effect=rot), \
             mock.patch.object(osv, "ocr_text_and_data", return_value=None), \
             mock.patch.object(osv, "ocr_image", side_effect=text), \
             mock.patch.object(osv.ocr_service, "_extract_words", side_effect=words), \
             mock.patch.object(osv.ocr_service, "_read_bubbles", side_effect=lambda im, l, w: (w, None)):
            r = osv.ocr_service._ocr_pil(img, lang="eng", strict=strict)  # noqa: SLF001
        return r, calls, live["max"]

    def test_page_as_shown_reads_each_pass_once_at_the_same_time(self):
        r, calls, overlap = self.run_ocr()
        self.assertEqual((r.text, [w.text for w in r.words]), ("HELLO THERE", ["HELLO", "THERE"]))
        self.assertEqual((calls["rotation"], len(calls["text"]), len(calls["words"])), (1, 1, 1))
        self.assertEqual(overlap, 2, "the page is read while its rotation is checked")

    def test_rotated_page_reads_the_turned_page_as_before(self):
        r, calls, _ = self.run_ocr(rotation=(90, 99.0))
        # words: as shown (reused, not read twice) + turned; text: read on the page that is finally used
        self.assertEqual(len(calls["words"]), 2)
        self.assertIn((80, 60), [c[0] for c in calls["words"]])

    def test_failures_behave_exactly_as_before(self):
        with self.assertRaises(OcrError):
            self.run_ocr(text_exc=OcrError("crashed"), strict=True)
        r, _, _ = self.run_ocr(text_exc=OcrError("crashed"), strict=False)
        self.assertEqual((r.text, r.source), ("", "none"))
        with self.assertRaises(OcrTimeout):
            self.run_ocr(text_exc=OcrTimeout("stopped"), strict=False)
        with self.assertRaises(OcrError):
            self.run_ocr(words_exc=OcrError("word positions failed"), strict=True)


@unittest.skipUnless(osv.tesseract_available(), "Tesseract not installed")
class OneRunForTextAndWords(unittest.TestCase):
    """Real Tesseract: one run must give exactly what the two passes give."""

    def page(self, mode="RGB"):
        from PIL import ImageDraw, ImageFont
        im = Image.new("RGB", (700, 400), "white"); d = ImageDraw.Draw(im)
        for i, t in enumerate(("The gate stayed shut.", "Nobody came back that night.")):
            d.text((40, 60 + i * 120), t, font=ImageFont.truetype("arial.ttf", 38), fill="black")
        return im.convert(mode)

    def two_passes(self, im):
        with mock.patch.object(osv, "ocr_text_and_data", return_value=None):
            return osv.ocr_service._read_page(im, "eng")  # noqa: SLF001

    def test_same_text_words_and_boxes_as_two_passes(self):
        for mode in ("RGB", "L", "RGBA"):
            im = self.page(mode)
            with self.subTest(mode), mock.patch.object(osv, "ocr_image", side_effect=AssertionError("read twice")):
                one = osv.ocr_service._read_page(im, "eng")  # noqa: SLF001
            self.assertIn("The gate stayed shut", one[0])
            self.assertEqual(one, self.two_passes(im))

    def test_pictures_the_two_passes_flatten_differently_keep_two_passes(self):
        from backend import ocr
        self.assertIsNone(ocr.ocr_text_and_data(self.page().quantize(16), "eng"))
        half = self.page("RGBA"); half.putalpha(Image.linear_gradient("L").resize(half.size))
        flat = ocr._to_tesseract_image(half)  # noqa: SLF001
        from pytesseract import pytesseract as pt
        self.assertEqual(ocr.same_input_for_both(half, flat), pt.prepare(half)[0].tobytes() == flat.tobytes())
        webp = self.page("RGBA"); webp.format = "WEBP"
        self.assertIsNone(ocr.ocr_text_and_data(webp, "eng"), "the word pass would re-encode it")

    def test_a_blank_page_is_an_empty_reading(self):
        text, _lang, _notes, words = osv.ocr_service._read_page(Image.new("RGB", (400, 300), "white"), "eng")  # noqa: SLF001
        self.assertEqual((text.strip(), words), ("", []))


class LanguageVoteReused(unittest.TestCase):
    def images(self, n=4):
        return [{"id": f"b{i}", "image": {"sha": f"{i:064x}", "ext": "png"}} for i in range(n)]

    def test_same_pictures_reuse_the_detection_vote(self):
        imgs = self.images()
        s = {"id": "a" * 32, "direction_detection": {"key": {"images": [b["image"]["sha"] for b in imgs]},
                                                     "info": {"votes": {"ko": 80, "ja": 1, "zh": 0, "en": 3}, "sampled": 3, "language": "ko"}}}
        with mock.patch("backend.ocr.tesseract_call", side_effect=AssertionError("pictures read twice")):
            r = mp._picture_language(s, imgs)  # noqa: SLF001
        self.assertEqual((r["lang"], r["sampled"], r["from"]), ("ko", 3, "direction detection"))

    def test_different_pictures_are_read_as_before(self):
        imgs = self.images()
        s = {"id": "a" * 32, "direction_detection": {"key": {"images": ["x" * 64]},
                                                     "info": {"votes": {"ko": 80, "ja": 0, "zh": 0, "en": 0}, "sampled": 3, "language": "ko"}}}
        with mock.patch("backend.ocr.available_languages", return_value=("eng",)):  # fewer than 2 models: no probe
            self.assertIsNone(mp._picture_language(s, imgs))  # noqa: SLF001 - not taken from the other pictures


class GroupPicturesReadTogether(unittest.TestCase):
    def test_pictures_without_a_reading_are_read_at_once_each_once(self):
        pics = [{"id": f"b{i}", "image": {"sha": f"{i:064x}", "ext": "png"}} for i in range(3)]
        live = {"now": 0, "max": 0}; lock = threading.Lock(); seen = []

        def ocr(sid, bid, lang):
            with lock:
                seen.append(bid); live["now"] += 1; live["max"] = max(live["max"], live["now"])
            time.sleep(0.15)
            with lock:
                live["now"] -= 1
        ready = {"b0"}
        with mock.patch.object(mp, "image_ocr", side_effect=ocr), \
             mock.patch.object(mp, "_ocr_cache", side_effect=lambda sid, b, s, lang: (b["id"], "k")), \
             mock.patch.object(mp, "_ocr_cache_usable", side_effect=lambda c: c in ready):
            mp._ocr_together("s", {}, pics, "eng")  # noqa: SLF001
        self.assertEqual(sorted(seen), ["b1", "b2"], "a picture with a saved reading is not read again")
        self.assertEqual(live["max"], 2)

    def test_a_single_picture_is_left_to_the_normal_path(self):
        with mock.patch.object(mp, "image_ocr", side_effect=AssertionError("read early")), \
             mock.patch.object(mp, "_ocr_cache", return_value=("c", "k")), mock.patch.object(mp, "_ocr_cache_usable", return_value=False):
            mp._ocr_together("s", {}, [{"id": "b1", "image": {"sha": "0" * 64}}], "eng")  # noqa: SLF001


class ForegroundPriority(unittest.TestCase):
    def test_preparation_waits_while_the_reader_waits_and_resumes_at_send(self):
        from backend import gemini_limits as gl
        events = []
        mp._prep["foreground"] = 0
        with mp._foreground_work():  # noqa: SLF001
            self.assertEqual(mp._prep["foreground"], 1)
            hook = gl.BEFORE_SEND.get()
            self.assertIsNotNone(hook)
            hook(); events.append(mp._prep["foreground"])  # request queued: preparation resumes
            hook(); events.append(mp._prep["foreground"])  # never released twice
        self.assertEqual(events, [0, 0])
        self.assertEqual(mp._prep["foreground"], 0)
        self.assertIsNone(gl.BEFORE_SEND.get())

    def test_released_when_no_request_is_sent(self):
        mp._prep["foreground"] = 0
        with self.assertRaises(RuntimeError):
            with mp._foreground_work():  # noqa: SLF001
                raise RuntimeError("narration failed before sending")
        self.assertEqual(mp._prep["foreground"], 0)

    def test_send_hook_failure_never_stops_the_request(self):
        from backend import gemini_limits as gl
        token = gl.BEFORE_SEND.set(lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        try:
            with mock.patch.object(gl, "_send_now", return_value="reply"):
                self.assertEqual(gl._send(object(), model="m", contents=[]), "reply")  # noqa: SLF001
        finally:
            gl.BEFORE_SEND.reset(token)

    def test_preparation_pauses_then_continues_and_the_pause_is_limited(self):
        started = []
        mp._prep["foreground"] = 0
        with mock.patch.object(mp, "image_ocr", side_effect=lambda sid, bid, lang: started.append((bid, time.monotonic()))), \
             mock.patch.object(mp, "FOREGROUND_PAUSE_MAX_S", 0.4), mock.patch.object(mp, "PREPARE_WORKERS", 1):
            with mp._prep_cv:
                mp._prep["foreground"] = 1
                mp._prep["gen"] += 1
                mp._prep["job"] = {"gen": mp._prep["gen"], "ids": ["p1", "p2"], "sid": "s", "lang": "eng"}
                mp._prep["status"] = {"running": True, "done": 0, "failed": 0, "current": None}
            t0 = time.monotonic()
            with mp._prep_cv:  # one worker, as in the app: an idle one left by an earlier test takes the job
                if mp._prep["thread"] is None or not mp._prep["thread"].is_alive():
                    mp._prep["thread"] = threading.Thread(target=mp._prepare_worker, daemon=True)  # noqa: SLF001
                    mp._prep["thread"].start()
                mp._prep_cv.notify_all()
            time.sleep(0.15)
            self.assertEqual(started, [], "nothing new starts while the reader waits")
            with mp._prep_cv:
                mp._prep["foreground"] = 0; mp._prep_cv.notify_all()
            deadline = time.monotonic() + 5
            while len(started) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual([b for b, _ in started], ["p1", "p2"])
            # held forever by mistake: still continues after the limit
            started.clear()
            with mp._prep_cv:
                mp._prep["foreground"] = 1
                mp._prep["gen"] += 1
                mp._prep["job"] = {"gen": mp._prep["gen"], "ids": ["p3"], "sid": "s", "lang": "eng"}
                mp._prep_cv.notify_all()
            t1 = time.monotonic()
            while not started and time.monotonic() < t1 + 5:
                time.sleep(0.02)
            self.assertEqual([b for b, _ in started], ["p3"])
            self.assertGreaterEqual(started[0][1] - t1, 0.3)
        with mp._prep_cv:
            mp._prep["foreground"] = 0; mp._prep["gen"] += 1; mp._prep["job"] = None; mp._prep_cv.notify_all()


class SharedGeminiClient(unittest.TestCase):
    def setUp(self):
        from backend import story_service as ss
        self.ss = ss
        ss._CLIENTS.clear()  # noqa: SLF001

    def test_one_client_per_key_reused(self):
        made = []

        class Stand:
            def __init__(self, api_key):
                made.append(api_key)
        with mock.patch.object(self.ss._genai, "Client", Stand):  # noqa: SLF001
            a = self.ss._client("k1"); b = self.ss._client("k1"); c = self.ss._client("k2")  # noqa: SLF001
        self.assertIs(a, b)
        self.assertIsNot(a, c)
        self.assertEqual(made, ["k1", "k2"])
        self.assertTrue(all("k1" not in k[0] for k in self.ss._CLIENTS), "the key is not kept as a cache key")  # noqa: SLF001

    def test_a_different_client_class_never_gets_an_old_client(self):
        class A:
            def __init__(self, api_key): pass

        class B:
            def __init__(self, api_key): pass
        with mock.patch.object(self.ss._genai, "Client", A):  # noqa: SLF001
            a = self.ss._client("k")  # noqa: SLF001
        with mock.patch.object(self.ss._genai, "Client", B):  # noqa: SLF001
            b = self.ss._client("k")  # noqa: SLF001
        self.assertIsInstance(a, A); self.assertIsInstance(b, B)

    def test_warm_up_sends_nothing(self):
        from backend import gemini_limits as gl
        built = threading.Event()

        class Stand:
            def __init__(self, api_key): built.set()
        with mock.patch.object(self.ss._genai, "Client", Stand), \
             mock.patch.object(gl, "_send_now", side_effect=AssertionError("a request was sent")), \
             mock.patch.object(self.ss.settings_service, "get", return_value=mock.Mock(gemini_api_key="k")):
            self.ss.warm_client()
            self.assertTrue(built.wait(5))


class ReaderOpenWarmsTheClient(unittest.TestCase):
    def test_saved_narration_endpoint_warms_and_still_answers(self):
        from types import SimpleNamespace
        from fastapi.testclient import TestClient
        from backend import main as mm, story_service as ssm
        with mock.patch.object(mm.library_service, "get", return_value=SimpleNamespace(title="t", meta={})), \
             mock.patch.object(mm.story_service, "get_ai_narration", return_value=[]), \
             mock.patch.object(ssm, "warm_client") as warm:
            r = TestClient(mm.app).get("/api/story/ai/narration/" + "f" * 32 + "?lang=hi")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["count"], 0)
        warm.assert_called_once()
