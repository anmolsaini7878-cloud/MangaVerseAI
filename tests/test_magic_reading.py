"""Magic Copy-Paste — reading order, structure, direction, text/picture links,
in-picture order (local + targeted AI) and narration, on rendered fixtures:
Japanese manga (vertical lettering), Korean manhwa / webtoon, Chinese manhua,
English comics and an illustrated novel.

Real Tesseract, real classifier, real HTML parsing. The Gemini calls are
replaced by mocks inside this process (no network, no quota)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import unittest
from unittest import mock

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import magic_paste as mp
from backend import magic_reconstruct as mr
from backend import main as mm
from backend.ocr import available_languages, tesseract_available

import fixtures_reading as fx  # noqa: E402

APP = "http://127.0.0.1:5173"


def jpg(im: Image.Image) -> bytes:
    b = io.BytesIO()
    im.convert("RGB").save(b, "JPEG", quality=92)
    return b.getvalue()


def png(im: Image.Image) -> bytes:
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def content_cuts(strip: Image.Image) -> list[Image.Image]:
    """A strip cut through its artwork (how cut webtoons arrive): one cut
    inside every panel."""
    cuts = [0] + [k * 700 + 350 for k in range(1, strip.height // 700)] + [strip.height]
    return [strip.crop((0, a, strip.width, b)) for a, b in zip(cuts, cuts[1:]) if b > a]


class Structure(unittest.TestCase):
    """Roles and sequence from the page's own structure, not only punctuation."""

    def test_markup_hints_are_used(self):
        html = ('<div class="chapter"><p class="dialogue">We leave at dawn</p><p><em>Why does it hurt?</em></p>'
                '<div class="system-window">Level up</div><span class="sfx">KRAK</span>'
                '<figure><img src="https://x/1.jpg"><figcaption>The old gate</figcaption></figure>'
                '<p>He <i>really</i> meant it.</p></div>')
        roles = [(b["text"], mr.classify_text(b["text"], b.get("hints"))["role"]) for b in mr.parse_html(html) if b["kind"] == "text"]
        self.assertEqual(roles, [("We leave at dawn", "dialogue"), ("Why does it hurt?", "thought"), ("Level up", "caption"),
                                 ("KRAK", "sfx"), ("The old gate", "caption"), ("He really meant it.", "narration")])

    def test_conflicting_signals_lower_confidence_and_are_explained(self):
        r = mr.classify_text("“I can't,” he thought.", ["thought"])
        self.assertEqual(r["role"], "thought")
        self.assertLess(r["role_confidence"], 0.6)
        self.assertIn("but also", r["role_reason"])
        both = mr.classify_text("“Go!”", ["dialogue"])
        self.assertGreater(both["role_confidence"], mr.classify_text("“Go!”")["role_confidence"], "agreeing signals add up")
        self.assertEqual(mr.classify_text("Plain words here.")["role"], "narration")
        self.assertNotIn("speaker_in_text", mr.classify_text("“Go,” said Mira."), "speakers only when named as a label")

    def test_sequence_metadata(self):
        self.assertEqual(mr.image_sequence({"data-index": "7"}), 7)
        self.assertEqual(mr.image_sequence({"id": "page-12"}), 12)
        self.assertEqual(mr.image_sequence({"alt": "Chapter 3 page 4"}), 4)
        self.assertIsNone(mr.image_sequence({"alt": "a cat", "id": "hero"}))


def _blk(i, **k):
    return {"id": f"b{i}", "op": 1, "pos": i, **k}


def _img(i, name=None, seq=None, w=800, h=1200):
    return _blk(i, kind="image", seq=seq, image={"sha": f"{i:064x}", "ext": "png", "w": w, "h": h, "complete": True,
                                                  "name": name, "url": None})


class Ordering(unittest.TestCase):
    def test_page_numbering_wins_and_confirms(self):
        blocks = [_img(1, seq=3), _img(2, seq=1), _img(3, seq=2)]
        r = mr.reconstruct(blocks)
        self.assertEqual(r["order"], ["b2", "b3", "b1"])
        self.assertEqual(r["order_evidence"][0]["basis"], "the page's own image numbering")
        r2 = mr.reconstruct([_img(1, seq=1), _img(2, seq=2)])
        self.assertEqual(r2["order_evidence"][0]["confidence"], 0.95, "numbering that confirms the order")

    def test_conflicting_numbers_keep_source_order(self):
        blocks = [_img(1, name="p02.jpg", seq=1), _img(2, name="p01.jpg", seq=2)]
        r = mr.reconstruct(blocks)
        self.assertEqual(r["order"], ["b1", "b2"])
        self.assertIn("order_conflict", [f["type"] for f in r["flags"]])
        self.assertLess(r["order_confidence"], 0.5)

    def test_repeated_numbers_are_not_a_sequence(self):
        # "Page 1", "Page 3", "Page 1 again": the repeat makes the numbering untrustworthy chapter-wide.
        blocks = [_img(1, seq=1), _blk(2, kind="text", text="Between."), _img(3, seq=3), _img(4, seq=1)]
        r = mr.reconstruct(blocks)
        self.assertEqual(r["order"], ["b1", "b2", "b3", "b4"])
        self.assertTrue(any(e["basis"] == "numbering not used" for e in r["order_evidence"]))
        self.assertNotIn("reordered_by_numbers", [f["type"] for f in r["flags"]])
        self.assertGreater(r["order_confidence"], 0.0, "notes do not count as low-confidence orders")

    def test_no_evidence_keeps_source_order_with_moderate_confidence(self):
        r = mr.reconstruct([_img(1), _img(2), _img(3)])
        self.assertEqual(r["order"], ["b1", "b2", "b3"])
        self.assertEqual(r["order_evidence"][0]["basis"], "captured order")
        self.assertEqual(r["order_confidence"], 0.6)

    def test_chain_from_joins(self):
        T, F = True, False
        # true order 0 -> 2 -> 1
        self.assertEqual(mr.chain_from_joins([[F, F, T], [F, F, F], [F, T, F]]), [0, 2, 1])
        self.assertIsNone(mr.chain_from_joins([[F, T, T], [F, F, F], [F, F, F]]), "ambiguous: two continuations")
        self.assertIsNone(mr.chain_from_joins([[F, T, F], [F, F, F], [F, F, F]]), "not every piece connected")

    def test_text_language_alone_never_decides_direction(self):
        d, conf, ev = mr.decide_direction({"direction": None, "evidence": []}, "ja", None, {})
        # Undecided (0.4) -> the fallback shared with the Manga Reader (22 Dec: right to left).
        self.assertEqual((d, conf), ("rtl", 0.4))
        d, conf, _ = mr.decide_direction({"direction": None, "evidence": []}, "ko", None, {})
        self.assertEqual((d, conf), ("rtl", 0.4), "Korean alone does not decide left to right either")
        self.assertTrue(any(e["source"] == "text language" for e in ev))
        vertical_pics = {"p1": {"blocks": [{}] * 3, "vertical_text_blocks": 3}, "p2": {"blocks": [{}] * 2, "vertical_text_blocks": 2}}
        d, conf, _ = mr.decide_direction({"direction": None, "evidence": []}, "ja", None, vertical_pics)
        self.assertEqual(d, "rtl", "two different kinds of evidence agree")
        self.assertGreaterEqual(conf, 0.6)
        d, conf, _ = mr.decide_direction({"direction": None, "evidence": []}, None, "https://site/manga/x", {})
        self.assertEqual((d, conf), ("rtl", 0.4), "a site word alone does not decide (the shared fallback is used)")
        d, conf, _ = mr.decide_direction({"direction": None, "evidence": []}, None, "https://site/webtoon/x", {})
        self.assertEqual(conf, 0.4, "a site word alone does not decide")

    def test_text_belongs_to_the_picture_above_it(self):
        blocks = [_img(1), _blk(2, kind="text", text="“Run!”"), _blk(3, kind="text", text="KRAK"), _img(4),
                  _blk(5, kind="text", text="The end of the chapter.")]
        r = mr.reconstruct(blocks)
        self.assertEqual(r["associations"], {"b2": "b1", "b3": "b1", "b5": "b4"})
        prose = "The long road wound through the hills for many days. " * 10
        novel = [_blk(1, kind="text", text=prose), _img(2), _blk(3, kind="text", text=prose), _blk(4, kind="text", text=prose)]
        self.assertEqual(mr.reconstruct(novel)["associations"], {}, "prose in an illustrated novel is not tied to a picture")


class Api(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids: list[str] = []

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def new(self) -> str:
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.sids.append(sid)
        return sid

    def paste(self, sid, manifest, files=()):
        r = self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": json.dumps(manifest)},
                        files=[("files", (n, b, "application/octet-stream")) for n, b in files], headers={"Origin": APP})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["session"]

    def test_strip_pieces_reordered_by_continuity(self):
        pieces = content_cuts(fx.webtoon_strip("ko", colour=True, seed=40, panels=8))
        self.assertEqual(len(pieces), 8)
        shuffled = [3, 0, 2, 1, 4, 7, 5, 6]
        files = [(f"piece-{'abcdefgh'[n]}.png", png(pieces[k])) for n, k in enumerate(shuffled)]  # names carry no numbers
        ses = self.paste(self.new(), {"file_count": len(files)}, files)
        by = {b["id"]: b for b in ses["blocks"]}
        got = [by[i]["image"]["name"] for i in ses["reconstruction"]["order"]]
        want = [f"piece-{'abcdefgh'[shuffled.index(k)]}.png" for k in range(len(pieces))]
        self.assertEqual(got, want)
        self.assertIn("reordered_by_continuity", [f["type"] for f in ses["reconstruction"]["flags"]])
        # A strip cut only at blank gutters gives no evidence: the captured order is kept.
        blank = fx.cut_strip(fx.webtoon_strip("ko", colour=True, seed=40, panels=10))
        mix = [2, 0, 1] + list(range(3, len(blank)))
        ses3 = self.paste(self.new(), {"file_count": len(blank)}, [(f"q-{'abcdefgh'[n]}.png", png(blank[k])) for n, k in enumerate(mix)])
        self.assertEqual(ses3["reconstruction"]["order"], [b["id"] for b in ses3["blocks"]])
        self.assertEqual(ses3["reconstruction"]["order_evidence"][0]["basis"], "captured order")
        # Two different strips mixed together never form a chain.
        other = content_cuts(fx.webtoon_strip("ko", colour=True, seed=77, panels=4))
        mixed = [pieces[0], other[0], pieces[1], other[1]]
        ses4 = self.paste(self.new(), {"file_count": 4}, [(f"r-{'abcd'[n]}.png", png(x)) for n, x in enumerate(mixed)])
        self.assertEqual(ses4["reconstruction"]["order"], [b["id"] for b in ses4["blocks"]])
        ses2 = self.paste(self.new(), {"file_count": len(pieces)}, [(f"piece-{'abcdefgh'[k]}.png", png(p)) for k, p in enumerate(pieces)])
        self.assertEqual(ses2["reconstruction"]["order_evidence"][0]["basis"], "strip continuity")
        self.assertGreaterEqual(ses2["reconstruction"]["order_evidence"][0]["confidence"], 0.9)

    def test_html_sequence_and_hints_through_the_api(self):
        html = ('<img src="https://cdn.x/a.jpg" data-index="2"><img src="https://cdn.x/b.jpg" data-index="1">'
                '<p class="speech">Hold on</p><p><em>Not again...</em></p>')
        ses = self.paste(self.new(), {"html": html})
        by = {b["id"]: b for b in ses["blocks"]}
        order = ses["reconstruction"]["order"]
        self.assertEqual([by[i].get("url") for i in order[:2]], ["https://cdn.x/b.jpg", "https://cdn.x/a.jpg"])
        self.assertEqual([by[i]["role"] for i in order[2:]], ["dialogue", "thought"])

    def test_extension_context_and_attributes(self):
        tok = self.c.post("/api/capture/pairing", headers={"Origin": APP}).json()["token"]
        h = {"Origin": "chrome-extension://" + "b" * 32, "Authorization": f"Bearer {tok}"}
        m = {"source_url": "https://w.example/ep-3", "blocks": [
            {"kind": "image", "url": "https://w.example/i/x.jpg", "attrs": {"data-page": "2"}, "error": "HTTP 403"},
            {"kind": "image", "url": "https://w.example/i/y.jpg", "attrs": {"id": "page-1"}, "error": "HTTP 403"},
            {"kind": "text", "text": "Wake up", "ctx": "line bubble-dialogue reader-content"},
            {"kind": "text", "text": "So cold...", "ctx": "", "italic": True},
            {"kind": "text", "text": "x", "ctx": "<script>", "hints": ["evil", "dialogue"]}]}
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m)}, headers=h)
        self.assertEqual(r.status_code, 201, r.text)
        sid = r.json()["session_id"]
        self.sids.append(sid)
        ses = self.c.get(f"/api/magic/sessions/{sid}").json()
        by = {b["id"]: b for b in ses["blocks"]}
        order = ses["reconstruction"]["order"]
        self.assertEqual([by[i].get("url") for i in order[:2]], ["https://w.example/i/y.jpg", "https://w.example/i/x.jpg"])
        self.assertEqual([by[i]["role"] for i in order[2:4]], ["dialogue", "thought"])
        self.assertEqual(by[order[4]].get("hints"), ["dialogue"], "unknown hint words are dropped")


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class Fixtures(unittest.TestCase):
    """Per comic kind and language: layout, in-picture order, honest narration."""

    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids: list[str] = []

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def chapter(self, images, html=None, names=None):
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        self.sids.append(sid)
        r = self.c.post(f"/api/magic/sessions/{sid}/capture",
                        data={"manifest": json.dumps({"file_count": len(images), **({"html": html} if html else {})})},
                        files=[("files", ((names or [f"page{k + 1:02d}.jpg" for k in range(len(images))])[k], jpg(im), "image/jpeg"))
                               for k, im in enumerate(images)],
                        headers={"Origin": APP})
        self.assertEqual(r.status_code, 200, r.text)
        return sid, r.json()["session"]

    def analyse(self, sid, lang):
        ses = self.c.get(f"/api/magic/sessions/{sid}").json()
        for b in ses["blocks"]:
            if b["kind"] == "image":
                self.assertEqual(self.c.post(f"/api/magic/sessions/{sid}/blocks/{b['id']}/ocr?lang={lang}", headers={"Origin": APP}).status_code, 200)
        return self.c.post(f"/api/magic/sessions/{sid}/analysis", json={"ocr_lang": lang}, headers={"Origin": APP}).json()

    def first_image(self, ses):
        return next(b["id"] for b in ses["blocks"] if b["kind"] == "image")

    @unittest.skipUnless("jpn" in available_languages(), "Tesseract has no Japanese data here")
    def test_japanese_manga_vertical_rtl(self):
        sid, ses = self.chapter([fx.comic_page("ja", vertical_text=True, colour=False, seed=k) for k in range(3)])
        self.assertEqual((ses["layout"]["view"], ses["layout"]["direction"]), ("pages", "rtl"), ses["layout"])
        ses = self.analyse(sid, "jpn")
        lay = mp.image_ocr(sid, self.first_image(ses), "jpn")["layout"]
        self.assertEqual(lay["direction"], "rtl")
        self.assertGreater(lay["vertical_text_blocks"], 0)
        for lang in ("en", "hi"):
            r = mp.narrate_image(sid, self.first_image(ses), lang, ai=False, ocr_lang="jpn")
            self.assertFalse(r["ok"], "Japanese text is never spoken by an English/Hindi voice untranslated")

    @unittest.skipUnless("kor" in available_languages(), "Tesseract has no Korean data here")
    def test_korean_manhwa_webtoon_strip(self):
        pieces = content_cuts(fx.webtoon_strip("ko", colour=True, seed=40, panels=8))
        sid, ses = self.chapter(pieces, names=[f"ep3-{c}.jpg" for c in "abcdefgh"])
        self.assertEqual(ses["layout"]["view"], "strip", ses["layout"])
        ev = ses["reconstruction"]["order_evidence"]
        self.assertEqual([e["basis"] for e in ev if e["blocks"]], ["strip continuity"], ev)
        self.assertTrue(any(e["basis"] == "numbering not used" for e in ev), "'ep3' in every name is not a page number")
        ses = self.analyse(sid, "kor")
        for lang in ("en", "hi"):
            self.assertFalse(mp.narrate_image(sid, self.first_image(ses), lang, ai=False, ocr_lang="kor")["ok"])

    def test_chinese_manhua_not_assumed_rtl_from_language(self):
        # 22 Dec: these synthetic pages have horizontal lettering, but OCR reads
        # too few confident characters (6) to know the language, so the chapter
        # is genuinely unclear. Language never decides; the chapter is left
        # undecided and gets the fallback SHARED with the Manga Reader's import
        # (before: Magic fell back to left to right, the Reader to right to left).
        from backend import reading_direction as rd
        sid, ses = self.chapter([fx.comic_page("zh", vertical_text=False, colour=True, seed=k) for k in range(3)])
        self.assertEqual(ses["layout"]["direction_confidence"], 0.4, ses["layout"])
        self.assertFalse(any(e.get("source") == "text language" and e.get("says") == "rtl"
                             for e in ses["layout"].get("direction_evidence") or []))
        s = mp.load(sid)
        files = [mp._dir(sid) / "images" / f"{b['image']['sha']}.{b['image']['ext']}" for b in s["blocks"] if b["kind"] == "image"]
        self.assertEqual(ses["layout"]["direction"], rd.detect(files)["direction"], "Magic and the Reader import agree")

    def test_english_comic_spoken_in_panel_order(self):
        sid, ses = self.chapter([fx.comic_page("en", vertical_text=False, colour=True, seed=k) for k in range(2)])
        ses = self.analyse(sid, "eng")
        bid = self.first_image(ses)
        d = mp.image_ocr(sid, bid, "eng")
        texts = [b["text"].upper() for b in d["layout"]["blocks"]]
        self.assertTrue(any("WHO" in t for t in texts), texts)
        r = mp.narrate_image(sid, bid, "en", ai=False, ocr_lang="eng")
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["source"], "ocr")
        self.assertLess(r["spoken"].upper().find("WHO"), r["spoken"].upper().find("RUN"), "top panel before the next row")
        self.assertFalse(mp.narrate_image(sid, bid, "hi", ai=False, ocr_lang="eng")["ok"], "English not spoken by the Hindi voice")

    def test_illustrated_novel_with_ai_translation_and_picture_context(self):
        prose = ["The caravan reached the river at dusk, and the travellers set up camp under the old bridge. " * 12,
                 "Lin Feng watched the water for a long time before he spoke to anyone about the letter. " * 12]
        pic = fx.comic_page("en", vertical_text=False, colour=True, seed=9)
        html = f"<h2>Chapter 4</h2><p>{prose[0]}</p><img src='https://n.example/i/1.jpg'><p>{prose[1]}</p>"
        sid, ses = self.chapter([pic], html=html)
        self.assertEqual((ses["layout"]["kind"], ses["layout"]["view"]), ("illustrated", "flow"))
        from backend import book_translation as bt
        from backend import story_service as ss
        sent = []

        def fake_call(prompt, api_key, model):
            items = json.loads(prompt.split("Paragraphs (JSON):", 1)[1].strip())
            sent.append(len(items))
            return {"ok": True, "usage": {}, "text": json.dumps({"paragraphs": ["हिंदी: " + ("कहानी ", "रास्ता ", "पुराना ")[i % 3] * len(x["text"].split()) for i, x in enumerate(items)]})}

        seen = {}

        def fake_narrate(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, style=None,
                         image_override=None, scope_note="", **_k):
            seen.update(scope=scope_note, story=story_so_far, image=image_override[0])
            return {"narration": "चित्र में दो लोग हैं।", "summary": "two people", "script": [], "_model": "fake"}

        with mock.patch.object(bt, "_call", side_effect=fake_call), mock.patch.object(bt, "_availability", return_value=None), \
                mock.patch.object(bt, "quota_blocked", return_value=None), mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake_narrate):
            t = mp.prepare_text(sid, "hi", ai=True)
            self.assertTrue(t["ok"], t)
            self.assertTrue(all(u["spoken"].startswith("हिंदी: ") for u in t["units"].values()), "every English line translated")
            self.assertEqual(sent, [3], "one batched request")
            r = mp.narrate_image(sid, self.first_image(ses), "hi", ai=True, ocr_lang="eng")
        self.assertTrue(r["ok"])
        self.assertIn("caravan", seen["story"], "story so far carries the text before the picture")
        # Since 31 Dec the page's own reading order stands there (as in Story Mode) - and nothing else.
        self.assertTrue(seen["scope"].startswith("Page structure found by the local layout"), seen["scope"])
        for words in ("Text printed next to", "caravan", "Lin Feng", "river", "letter."):
            self.assertNotIn(words, seen["scope"], "long prose is not tied to the picture")
        self.assertEqual(seen["image"], jpg(pic), "the captured picture itself")

    def test_comic_lines_pasted_under_a_picture_are_its_context(self):
        pic = fx.comic_page("en", vertical_text=False, colour=True, seed=3)
        html = "<img src='https://c.example/1.jpg'><p>“Who are you?”</p><p>“Run, now!”</p>"
        sid, ses = self.chapter([pic], html=html)
        from backend import story_service as ss
        seen = {}

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, style=None,
                 image_override=None, scope_note="", **_k):
            seen["scope"] = scope_note
            return {"narration": "n", "summary": "s", "script": [], "_model": "fake"}

        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake):
            mp.narrate_image(sid, self.first_image(ses), "en", ai=True, ocr_lang="eng")
        self.assertIn("“Who are you?”", seen["scope"])
        self.assertIn("do not repeat it", seen["scope"])


@unittest.skipUnless(tesseract_available(), "Tesseract not installed")
class PictureOrderAI(unittest.TestCase):
    """Targeted AI check of one uncertain picture (mocked Gemini)."""

    def setUp(self):
        self.c = TestClient(mm.app)
        im = Image.new("RGB", (900, 600), "white")
        d = ImageDraw.Draw(im)
        f = ImageFont.truetype(r"C:\Windows\Fonts\arialbd.ttf", 48)
        d.text((60, 80), "FIRST LINE", font=f, fill="black")
        d.text((480, 420), "SECOND LINE", font=f, fill="black")
        self.sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        ses = self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps({"file_count": 1})},
                          files=[("files", ("p.png", png(im), "image/png"))], headers={"Origin": APP}).json()["session"]
        self.bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")
        d0 = mp.image_ocr(self.sid, self.bid, "eng")
        self.assertGreaterEqual(len(d0["layout"]["blocks"]), 2, d0)

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    def _set_local_confidence(self, conf):
        s = mp.load(self.sid)
        cache, _ = mp._ocr_cache(self.sid, mp._block(s, self.bid), s, "eng")
        d = json.loads(cache.read_text(encoding="utf-8"))
        d["layout"]["order_confidence"] = conf
        d["layout"]["uncertain"] = [] if conf >= 0.6 else [{"blocks": [1, 2], "why": "controlled fixture: unsure"}]
        cache.write_text(json.dumps(d), encoding="utf-8")

    def _gates(self):
        from backend import book_translation as bt
        from backend import story_service as ss
        return (mock.patch.object(bt, "_availability", return_value=None), mock.patch.object(bt, "quota_blocked", return_value=None),
                mock.patch.object(ss, "_check_consent", return_value=True))

    def test_confident_picture_is_never_sent(self):
        self._set_local_confidence(0.9)
        from backend import story_service as ss
        with mock.patch.object(ss, "_gemini_generate_json") as g:
            r = mp.ai_picture_order(self.sid, self.bid, "eng")
        self.assertEqual(r["error_code"], "not_uncertain")
        g.assert_not_called()

    def test_uncertain_picture_reordered_by_a_valid_answer_and_cached(self):
        self._set_local_confidence(0.4)
        from backend import story_service as ss
        a, b, c = self._gates()
        with a, b, c, mock.patch.object(ss, "_gemini_generate_json",
                                       return_value={"order": [2, 1], "confidence": 0.8, "direction": "rtl", "why": "tail points right"}) as g:
            r = mp.ai_picture_order(self.sid, self.bid, "eng")
            r2 = mp.ai_picture_order(self.sid, self.bid, "eng")
        self.assertTrue(r["ok"] and r["accepted"] and r["changed"])
        self.assertTrue(r2["cached"])
        self.assertEqual(g.call_count, 1)
        self.assertIsNotNone(g.call_args.kwargs["image_bytes"], "the picture itself is sent")
        d = mp.image_ocr(self.sid, self.bid, "eng")
        self.assertEqual(d["order_source"], "ai")
        self.assertLess(d["text"].find("SECOND"), d["text"].find("FIRST"), "narration text follows the accepted order")
        self.assertEqual(sorted(d["text"].split()), sorted(mp.image_ocr(self.sid, self.bid, "eng")["text"].split()), "no text changed")

    def test_invalid_or_low_confidence_answers_are_not_used(self):
        self._set_local_confidence(0.4)
        from backend import story_service as ss
        a, b, c = self._gates()
        with a, b, c, mock.patch.object(ss, "_gemini_generate_json", return_value={"order": [1, 1, 3], "confidence": 0.9}):
            r = mp.ai_picture_order(self.sid, self.bid, "eng")
        self.assertEqual(r["error_code"], "bad_answer")
        self.assertEqual(mp.image_ocr(self.sid, self.bid, "eng")["order_source"], "local")
        with a, b, c, mock.patch.object(ss, "_gemini_generate_json", return_value={"order": [2, 1], "confidence": 0.3, "why": "?"}):
            r = mp.ai_picture_order(self.sid, self.bid, "eng")
        self.assertTrue(r["ok"])
        self.assertFalse(r["accepted"])
        self.assertEqual(mp.image_ocr(self.sid, self.bid, "eng")["order_source"], "local")

    def test_no_request_without_key_consent_or_quota(self):
        self._set_local_confidence(0.4)
        from backend import book_translation as bt
        from backend import story_service as ss
        with mock.patch.object(ss, "_gemini_generate_json") as g:
            with mock.patch.object(bt, "_availability", return_value="No Gemini API key is configured."):
                self.assertEqual(mp.ai_picture_order(self.sid, self.bid, "eng")["error_code"], "unavailable")
            with mock.patch.object(bt, "_availability", return_value=None), mock.patch.object(ss, "_check_consent", return_value=False):
                self.assertEqual(mp.ai_picture_order(self.sid, self.bid, "eng")["error_code"], "no_consent")
            with mock.patch.object(bt, "_availability", return_value=None), mock.patch.object(ss, "_check_consent", return_value=True), \
                    mock.patch.object(bt, "quota_blocked", return_value={"reset": "x"}):
                self.assertEqual(mp.ai_picture_order(self.sid, self.bid, "eng")["error_code"], "quota_exhausted")
        g.assert_not_called()
        self.assertEqual(self.c.post(f"/api/magic/sessions/{self.sid}/blocks/{self.bid}/ai-order", json={"lang": "eng"},
                                     headers={"Origin": "https://evil.example"}).status_code, 403)


class ReaderUnchanged(unittest.TestCase):
    def test_manga_reader_layout_default_unchanged(self):
        """page_layout's default (used by the Manga Reader) still treats Japanese
        OCR as right-to-left; only Magic Copy-Paste opts out."""
        import inspect
        from backend.ocr_service import page_layout
        self.assertIs(inspect.signature(page_layout).parameters["lang_implies_rtl"].default, True)


if __name__ == "__main__":
    unittest.main()
