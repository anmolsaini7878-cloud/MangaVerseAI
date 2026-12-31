"""Magic Copy-Paste — reconstruction engine + session API.

Real images (rendered with PIL), real HTML parsing, real Tesseract OCR and the
real content classifier. Only the Gemini network calls are mocked (they never
leave this process). Isolated data dir (_testenv)."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import asyncio
import base64
import io
import zlib
import json
import shutil
import unittest
from unittest import mock

from fastapi import HTTPException, Request
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from backend import magic_paste as mp
from backend import magic_reconstruct as mr
from backend import main as mm
from backend.ocr import tesseract_available

from fixtures_reading import comic_page, cut_strip, webtoon_strip  # noqa: E402

APP = "http://127.0.0.1:5173"
FONT = r"C:\Windows\Fonts\arialbd.ttf"


def png(label: str, size=(600, 900), colour=(255, 255, 255)) -> bytes:
    im = Image.new("RGB", size, colour)
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype(FONT, 54)
    except OSError:
        f = ImageFont.load_default()
    d.text((40, 120), label, font=f, fill=(0, 0, 0))
    for i in range(0, size[0], 37):  # some structure so images differ in their hash
        # zlib.crc32, not hash(): Python's str hash changes every run, which made
        # these pictures (and the test) different from run to run.
        d.line([(i, 400 + (zlib.crc32(label.encode()) % 200)), (size[0] - i, size[1] - 50)], fill=(80, 80, 80), width=2)
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def data_uri(data: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(data).decode()


def jpg(im: Image.Image) -> bytes:
    b = io.BytesIO()
    im.convert("RGB").save(b, "JPEG", quality=90)
    return b.getvalue()


class Engine(unittest.TestCase):
    def test_html_order_text_and_images_interleaved(self):
        html = ("<nav>Home</nav><script>alert(1)</script><h1>Chapter 12: The Gate</h1>"
                "<p>The rain fell.</p><img src='data:image/png;base64,AAAA' alt='a'>"
                "<p>“Open it!” she said.</p><p>BOOM!</p><figure><img src='https://x.example/p/002.jpg'>"
                "<figcaption>The gate opens</figcaption></figure><p>(I must hurry)</p>"
                "<p>[Skill acquired: Swift Step]</p><p>KAEL: Run!</p><form><button>Subscribe</button></form>")
        got = [(b["kind"], b.get("text") or b.get("src")) for b in mr.parse_html(html)]
        self.assertEqual(got, [("heading", "Chapter 12: The Gate"), ("text", "The rain fell."),
                               ("image", "data:image/png;base64,AAAA"), ("text", "“Open it!” she said."),
                               ("text", "BOOM!"), ("image", "https://x.example/p/002.jpg"),
                               ("text", "The gate opens"), ("text", "(I must hurry)"),
                               ("text", "[Skill acquired: Swift Step]"), ("text", "KAEL: Run!")])
        self.assertNotIn("alert", json.dumps(got))
        self.assertNotIn("Subscribe", json.dumps(got))

    def test_roles_from_the_text_itself(self):
        r = {t: mr.classify_text(t)["role"] for t in ("“Open it!” she said.", "BOOM!", "(I must hurry)",
                                                     "[Skill acquired]", "KAEL: Run!", "The rain fell on the town.")}
        self.assertEqual(r, {"“Open it!” she said.": "dialogue", "BOOM!": "sfx", "(I must hurry)": "thought",
                             "[Skill acquired]": "caption", "KAEL: Run!": "dialogue",
                             "The rain fell on the town.": "narration"})
        self.assertEqual(mr.classify_text("KAEL: Run!")["speaker_in_text"], "KAEL")
        self.assertNotIn("speaker_in_text", mr.classify_text("“Open it!” she said."), "no speaker invented")

    def test_br_lines_and_plain_text(self):
        self.assertEqual([b["text"] for b in mr.parse_html("<p>“Hi.”<br>“Bye.”</p>")], ["“Hi.”", "“Bye.”"])
        self.assertEqual([b["text"] for b in mr.parse_text("One.\n\nTwo\nlines.")], ["One.", "Two lines."])

    def test_chapter_info_only_from_content(self):
        i = mr.chapter_info("", "Paper Mountain Chapter 12: The Gate", "https://reader.example/x")
        self.assertEqual((i["series"], i["chapter_number"], i["site"]), ("Paper Mountain", "12", "reader.example"))
        self.assertIsNone(mr.chapter_info("Untitled", None, None)["chapter_number"])
        self.assertEqual(mr.chapter_info("", "第45話", None)["chapter_number"], "45")


class Api(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids: list[str] = []

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def new(self) -> str:
        r = self.c.post("/api/magic/sessions", json={"title": ""}, headers={"Origin": APP})
        self.assertEqual(r.status_code, 201, r.text)
        self.sids.append(r.json()["id"])
        return r.json()["id"]

    def paste(self, sid, manifest, files=(), file_index=None, origin=APP):
        data = {"manifest": json.dumps(manifest)}
        if file_index is not None:
            data["file_index"] = json.dumps(file_index)
        return self.c.post(f"/api/magic/sessions/{sid}/capture", data=data,
                           files=[("files", (n, b, "application/octet-stream")) for n, b in files],
                           headers={"Origin": origin})

    def kinds(self, ses):
        by = {b["id"]: b for b in ses["blocks"]}
        return [(by[i]["kind"], by[i].get("text") or (by[i].get("image") or {}).get("name") or by[i].get("url"))
                for i in ses["reconstruction"]["order"]]

    def test_mixed_chapter_keeps_relationships_and_bytes(self):
        sid = self.new()
        a, b = png("PAGE ONE"), png("PAGE TWO")
        html = (f"<h2>Chapter 3</h2><img src='{data_uri(a)}'><p>“Who goes there?” the guard asked.</p>"
                f"<p>The night was quiet.</p><img src='{data_uri(b)}'><p>BANG!</p>")
        r = self.paste(sid, {"html": html, "text": "ignored when html is usable", "title": "Copied tab"})
        self.assertEqual(r.status_code, 200, r.text)
        ses = r.json()["session"]
        k = [x[0] for x in self.kinds(ses)]
        self.assertEqual(k, ["heading", "image", "text", "text", "image", "text"])
        roles = [b.get("role") for b in ses["blocks"] if b["kind"] == "text"]
        self.assertEqual(roles, ["dialogue", "narration", "sfx"])
        img = next(b for b in ses["blocks"] if b["kind"] == "image")
        served = self.c.get(f"/api/magic/sessions/{sid}/images/{img['image']['sha']}")
        self.assertEqual(served.content, a, "image stored byte-for-byte")
        self.assertEqual(served.headers["x-content-type-options"], "nosniff")
        self.assertEqual(ses["info"]["chapter_number"], "3")

    def test_clipboard_files_matched_to_links_in_order(self):
        sid = self.new()
        html = "<p>Intro text here.</p><img src='https://cdn.example/c/1.jpg'><img src='https://cdn.example/c/2.jpg'>"
        r = self.paste(sid, {"html": html, "file_count": 2}, [("image.png", png("A")), ("image (1).png", png("B"))])
        ses = r.json()["session"]
        imgs = [b for b in ses["blocks"] if b["kind"] == "image"]
        self.assertEqual([i["image"]["url"] for i in imgs], ["https://cdn.example/c/1.jpg", "https://cdn.example/c/2.jpg"])
        self.assertFalse(any(f["type"] == "position_unknown" for f in ses["reconstruction"]["flags"]))

    def test_unmatched_files_are_kept_and_flagged(self):
        sid = self.new()
        html = "<p>Text.</p><img src='https://cdn.example/1.jpg'>"
        ses = self.paste(sid, {"html": html, "file_count": 2}, [("a.png", png("A")), ("b.png", png("B"))]).json()["session"]
        types = [f["type"] for f in ses["reconstruction"]["flags"]]
        self.assertEqual(types.count("position_unknown"), 2)
        self.assertIn("link_only", types, "the link the browser gave stays as a visible placeholder")
        self.assertEqual(ses["completeness"]["status"], "incomplete")

    def test_link_only_then_filled_by_a_later_paste(self):
        sid = self.new()
        self.paste(sid, {"html": "<p>Before the picture.</p><img src='https://cdn.example/ch/007.jpg'><p>After it.</p>"})
        ses = self.paste(sid, {"html": "<img src='https://cdn.example/ch/007.jpg'>", "file_count": 1},
                         [("007.jpg", png("SEVEN"))]).json()["session"]
        self.assertEqual([x[0] for x in self.kinds(ses)], ["text", "image", "text"], "filled in its original place")
        self.assertEqual(ses["completeness"]["status"], "complete_as_far_as_known")

    def test_second_paste_overlap_not_duplicated(self):
        sid = self.new()
        p = [f"Paragraph number {i} of the chapter goes here." for i in range(1, 7)]
        self.paste(sid, {"html": "".join(f"<p>{x}</p>" for x in p[:4])})
        ses = self.paste(sid, {"html": "".join(f"<p>{x}</p>" for x in p[2:])}).json()["session"]
        self.assertEqual([x[1] for x in self.kinds(ses)], p)
        self.assertEqual(ses["ops"][1]["counts"]["already_captured"], 2)

    def test_numbered_images_reordered_gap_and_duplicates_flagged(self):
        sid = self.new()
        imgs = {n: png(f"P{n}") for n in (1, 2, 4, 5)}
        files = [("page_05.png", imgs[5]), ("page_01.png", imgs[1]), ("page_02.png", imgs[2]),
                 ("page_04.png", imgs[4]), ("copy.png", imgs[2])]
        ses = self.paste(sid, {"file_count": 5}, files).json()["session"]
        names = [x[1] for x in self.kinds(ses)]
        types = {f["type"]: f for f in ses["reconstruction"]["flags"]}
        # "copy.png" has no number, so this run is NOT reordered by numbers
        self.assertEqual(names, ["page_05.png", "page_01.png", "page_02.png", "page_04.png", "copy.png"])
        self.assertIn("duplicate_exact", types)
        ses2 = self.paste(self.new(), {"file_count": 4}, files[:4]).json()["session"]
        self.assertEqual([x[1] for x in self.kinds(ses2)], ["page_01.png", "page_02.png", "page_04.png", "page_05.png"])
        f2 = {f["type"]: f for f in ses2["reconstruction"]["flags"]}
        self.assertIn("reordered_by_numbers", f2)
        self.assertEqual(f2["missing_numbers"]["numbers"], [3])
        self.assertEqual(ses2["completeness"]["status"], "possibly_incomplete")

    def test_near_duplicate_signals_measured(self):
        def page(label):
            im = Image.new("RGB", (700, 1000), "white")
            d = ImageDraw.Draw(im)
            d.text((40, 160), label, font=ImageFont.truetype(FONT, 64), fill="black")
            d.rectangle((40, 418, 340, 458), fill="black")
            return im
        info = lambda im: mr.inspect_image(jpg(im) if im.mode == "RGB" else jpg(im))  # noqa: E731
        p3 = page("P3")
        same = [info(p3), info(p3.resize((350, 500))), info(p3.resize((900, 1286)))]
        self.assertTrue(all(mr.looks_same(same[0], x) for x in same[1:]), "resized / re-encoded copy")
        for other in ("P5", "P6", "P8", "P1"):
            self.assertFalse(mr.looks_same(same[0], info(page(other))), f"P3 vs {other}: one digit differs")

    def test_near_duplicate_flagged_not_removed(self):
        a = png("SAME PICTURE")
        re_encoded = jpg(Image.open(io.BytesIO(a)))
        ses = self.paste(self.new(), {"file_count": 3}, [("x.png", a), ("y.jpg", re_encoded), ("z.png", png("OTHER ONE"))]).json()["session"]
        types = [f["type"] for f in ses["reconstruction"]["flags"]]
        self.assertIn("duplicate_similar", types)
        self.assertNotIn("duplicate_exact", types)
        plain = [png(f"P{n}") for n in (1, 2, 3, 5, 6, 8)]
        ses2 = self.paste(self.new(), {"file_count": 3}, [(f"{i}.png", d) for i, d in enumerate(plain)]).json()["session"]
        self.assertNotIn("duplicate_similar", [f["type"] for f in ses2["reconstruction"]["flags"]],
                         "different pages that differ only in a small label are not called duplicates")
        self.assertNotIn("thumb", json.dumps(ses2["blocks"]), "internal fingerprints are not sent to the page")
        self.assertEqual(sum(1 for b in ses["blocks"] if b["kind"] == "image"), 3)

    def test_near_duplicate_rule_across_many_pictures(self):
        """Every line position (the old test drew a random one per run): a
        re-saved copy is always recognised, pages differing in one label never."""
        def page(label, off):
            im = Image.new("RGB", (600, 900), "white")
            d = ImageDraw.Draw(im)
            d.text((40, 120), label, font=ImageFont.truetype(FONT, 54), fill=(0, 0, 0))
            for i in range(0, 600, 37):
                d.line([(i, 400 + off), (600 - i, 850)], fill=(80, 80, 80), width=2)
            return im

        def save(im, fmt="PNG", **kw):
            b = io.BytesIO()
            im.convert("RGB").save(b, fmt, **kw)
            return b.getvalue()

        for off in range(0, 200, 9):
            a = save(page("SAME PICTURE", off))
            for copy in (save(Image.open(io.BytesIO(a)), "JPEG", quality=90),
                         save(Image.open(io.BytesIO(a)).resize((300, 450)), "JPEG", quality=60)):
                self.assertTrue(mr.maybe_same(mr.inspect_image(a), mr.inspect_image(copy)) and mr.same_picture(a, copy), off)
            p1, p2 = save(page("P1", off)), save(page("P2", off))
            self.assertFalse(mr.same_picture(p1, p2), off)

    def test_cut_off_image_kept_and_flagged(self):
        sid = self.new()
        d = png("CUT")
        ses = self.paste(sid, {"file_count": 2}, [("a.png", png("OK")), ("b.png", d[: len(d) // 2])]).json()["session"]
        self.assertIn("incomplete_image", [f["type"] for f in ses["reconstruction"]["flags"]])
        self.assertEqual(sum(1 for b in ses["blocks"] if b["kind"] == "image"), 2)

    def test_large_paste_in_parts_and_interrupted_part(self):
        sid = self.new()
        html = "<p>Start.</p>" + "".join(f"<img src='https://c.example/{i}.jpg'>" for i in range(1, 5))
        r = self.paste(sid, {"html": html, "file_count": 4, "part": {"final": False}},
                       [("1.png", png("1")), ("2.png", png("2"))], file_index=[0, 1]).json()
        self.assertFalse(r["final"])
        self.assertTrue(r["session"]["receiving"])
        ses = self.paste(sid, {"part": {"op": r["op"], "final": True}}, [("3.png", png("3"))], file_index=[2]).json()["session"]
        self.assertEqual(sum(1 for b in ses["blocks"] if b["kind"] == "image"), 3)
        missing = [b for b in ses["blocks"] if b["kind"] == "image_ref"]
        self.assertEqual(len(missing), 1)
        self.assertIn("never arrived", missing[0]["note"])

    def test_corrections_skip_move_direction_persist(self):
        sid = self.new()
        ses = self.paste(sid, {"html": "<p>Alpha paragraph one.</p><p>Beta paragraph two.</p><p>Gamma three.</p>"}).json()["session"]
        ids = ses["reconstruction"]["order"]
        ses = self.c.post(f"/api/magic/sessions/{sid}/corrections", json={"action": "move", "id": ids[2], "before": ids[0]},
                          headers={"Origin": APP}).json()
        self.assertEqual(ses["reconstruction"]["order"], [ids[2], ids[0], ids[1]])
        ses = self.c.post(f"/api/magic/sessions/{sid}/corrections", json={"action": "skip", "id": ids[1]},
                          headers={"Origin": APP}).json()
        self.assertEqual(ses["reconstruction"]["skipped"], [ids[1]])
        # a later paste re-reconstructs: corrections survive
        ses = self.paste(sid, {"html": "<p>Delta four, pasted later.</p>"}).json()["session"]
        self.assertEqual(ses["reconstruction"]["order"][:3], [ids[2], ids[0], ids[1]])
        self.assertEqual(ses["reconstruction"]["skipped"], [ids[1]])

    def test_progress_saved_and_listed(self):
        sid = self.new()
        self.paste(sid, {"text": "A short chapter.\n\nSecond paragraph."})
        self.c.put(f"/api/magic/sessions/{sid}/progress", json={"block": "b1-2", "lang": "hi", "mode": "manual"},
                   headers={"Origin": APP})
        lst = self.c.get("/api/magic/sessions").json()["sessions"]
        me = next(x for x in lst if x["id"] == sid)
        self.assertEqual((me["progress"]["block"], me["progress"]["lang"], me["progress"]["mode"]), ("b1-2", "hi", "manual"))

    @staticmethod
    def large(i: int, side: int) -> bytes:
        """A simple picture stored uncompressed: a known size, different for every i."""
        im = Image.new("RGB", (side, side), (255, 255, 255))
        ImageDraw.Draw(im).rectangle([side * i // 12, side // 4, side * (i + 3) // 12, side * (i + 4) // 12], fill=(40 * i, 30, 90))
        buf = io.BytesIO()
        im.save(buf, "PNG", compress_level=0)
        return buf.getvalue()

    def test_pictures_inside_the_copied_html_small_and_over_1_mb(self):
        for side, count, least in ((120, 3, 0), (520, 3, 3 * 2**20), (1100, 6, 27 * 2**20)):
            with self.subTest(side=side):
                pics = [self.large(i, side) for i in range(count)]
                html = "<h2>Chapter 3</h2>" + "".join(f"<p>Line number {i} of the story.</p><img src='{data_uri(p)}'>" for i, p in enumerate(pics))
                self.assertGreater(len(html), least)
                r = self.paste(self.new(), {"html": html, "file_count": 0, "part": {"final": True}})
                self.assertEqual(r.status_code, 200, r.text[:300])
                ses = r.json()["session"]
                self.assertEqual([b["kind"] for b in ses["blocks"]], ["heading"] + ["text", "image"] * count, "order kept")
                for b, p in zip((b for b in ses["blocks"] if b["kind"] == "image"), pics):
                    got = self.c.get(f"/api/magic/sessions/{ses['id']}/images/{b['image']['sha']}")
                    self.assertEqual(got.content, p, "the picture is stored unchanged")

    def test_pasted_html_limit_still_holds(self):
        sid = self.new()
        with mock.patch.object(mp, "MAX_HTML_BYTES", 2 * 2**20):
            r = self.paste(sid, {"html": "<p>" + "x" * (2 * 2**20) + "</p>"})
        self.assertEqual(r.status_code, 413)
        self.assertIn("larger than 2 MB of HTML", r.json()["detail"])
        r = self.c.post(f"/api/magic/sessions/{sid}/capture", headers={"Origin": APP},
                        data={"manifest": "{}", **{f"f{i}": "x" for i in range(5)}})
        self.assertEqual(r.status_code, 422, "only a few fields are read")
        self.assertEqual(self.c.get(f"/api/magic/sessions/{sid}").json()["blocks"], [], "nothing was stored")
        fake = "data:image/png;base64," + base64.b64encode(b"<script>alert(1)</script>" * 60000).decode()
        ses = self.paste(sid, {"html": f"<img src='{fake}'>", "text": "x"}).json()["session"]
        self.assertFalse(any(b["kind"] == "image" for b in ses["blocks"]), "a large file that is no picture is refused too")

    def test_refused_large_paste_is_read_to_its_end(self):
        """An answer before the browser has sent everything is lost on the way."""
        body = (b'--x\r\nContent-Disposition: form-data; name="manifest"\r\n\r\n' + b"a" * 5000 + b"\r\n--x--\r\n")
        parts = [body[i:i + 500] for i in range(0, len(body), 500)]
        left = list(parts)

        async def receive():
            return {"type": "http.request", "body": left.pop(0), "more_body": bool(left)}

        def ask():
            return Request({"type": "http", "method": "POST", "path": "/", "query_string": b"",
                            "headers": [(b"content-type", b"multipart/form-data; boundary=x")]}, receive)
        with mock.patch.object(mp, "MAX_HTML_BYTES", 1000):
            with self.assertRaises(HTTPException) as e:
                asyncio.run(mp._form(ask(), pasted=True))
            self.assertEqual((e.exception.status_code, left), (413, []))
            left[:] = parts
            with mock.patch.object(mp, "MAX_REQUEST_BYTES", 1200), self.assertRaises(HTTPException):
                asyncio.run(mp._form(ask(), pasted=True))
            self.assertTrue(left, "never more than the request limit")

    def test_extension_upload_limit_unchanged(self):
        tok = self.c.post("/api/capture/pairing", headers={"Origin": APP}).json()["token"]
        h = {"Origin": "chrome-extension://" + "a" * 32, "Authorization": f"Bearer {tok}"}
        m = {"blocks": [{"kind": "text", "text": "x" * (2**20 + 10)}], "source_url": "https://site.example/c/9"}
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m)}, headers=h)
        self.assertEqual(r.status_code, 422)

    def test_security_origin_size_and_input(self):
        sid = self.new()
        self.assertEqual(self.paste(sid, {"text": "x"}, origin="https://evil.example").status_code, 403)
        self.assertEqual(self.c.post(f"/api/magic/sessions/{sid}/capture", data={"manifest": "{x"},
                                     headers={"Origin": APP}).status_code, 422)
        self.assertEqual(self.paste(sid, {}).status_code, 422, "empty paste is not a success")
        evil = {"Origin": "https://evil.example"}
        self.assertEqual(self.c.post(f"/api/magic/sessions/{sid}/narration/text", json={"lang": "en", "ai": True}, headers=evil).status_code, 403)
        self.assertEqual(self.c.post(f"/api/magic/sessions/{sid}/blocks/b1-1/narration", json={"lang": "en", "ai": True}, headers=evil).status_code, 403)
        self.assertEqual(self.c.post(f"/api/magic/sessions/{sid}/blocks/b1-1/ocr", headers=evil).status_code, 403)
        self.assertEqual(self.c.post(f"/api/magic/sessions/{sid}/narration/text", json={"lang": "en"}, headers={"Origin": APP}).status_code, 200)
        self.assertEqual(self.c.get("/api/magic/sessions/../../etc").status_code, 404)
        self.assertIn(self.c.get(f"/api/magic/sessions/{sid}/images/..%2F..%2Fsession.json").status_code, (404, 422))
        self.assertEqual(self.c.get(f"/api/magic/sessions/{sid}/images/{'0' * 64}").status_code, 404)
        with mock.patch.object(mp, "MAX_REQUEST_BYTES", 1000):
            r = self.paste(sid, {"file_count": 1}, [("a.png", png("BIG"))])
            self.assertEqual(r.status_code, 413)
            self.assertIn("Paste fewer images", r.json()["detail"])
        # not an image: refused, never stored as one
        ses = self.paste(sid, {"file_count": 1}, [("evil.png", b"<script>alert(1)</script>")]).json()["session"]
        self.assertFalse(any(b["kind"] == "image" for b in ses["blocks"]))
        self.assertFalse((mp.MAGIC_DIR / sid / "images").exists() and any(
            p.read_bytes().startswith(b"<script") for p in (mp.MAGIC_DIR / sid / "images").iterdir()))

    def test_extension_endpoint_needs_pairing_and_extension_origin(self):
        ext = "chrome-extension://" + "a" * 32
        m = {"blocks": [{"kind": "text", "text": "Captured paragraph."}], "source_url": "https://site.example/c/1"}
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m)}, headers={"Origin": APP})
        self.assertEqual(r.status_code, 403)
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m)}, headers={"Origin": ext})
        self.assertEqual(r.status_code, 401)
        tok = self.c.post("/api/capture/pairing", headers={"Origin": APP}).json()["token"]
        h = {"Origin": ext, "Authorization": f"Bearer {tok}"}
        files = [("files", ("p1.png", png("EXT ONE"), "image/png"))]
        m2 = {**m, "blocks": m["blocks"] + [{"kind": "image", "file": 0, "url": "https://site.example/i/1.png"},
                                              {"kind": "image", "url": "https://site.example/i/2.png",
                                               "error": "the site does not allow this image to be read"}]}
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m2)}, files=files, headers=h)
        self.assertEqual(r.status_code, 201, r.text)
        sid = r.json()["session_id"]
        self.sids.append(sid)
        ses = self.c.get(f"/api/magic/sessions/{sid}").json()
        self.assertEqual([b["kind"] for b in ses["blocks"]], ["text", "image", "image_ref"])
        self.assertIn("does not allow", next(b for b in ses["blocks"] if b["kind"] == "image_ref")["note"])
        ev = self.c.get("/api/capture/events", headers={"Origin": APP}).json()["events"]
        self.assertTrue(any(e["kind"] == "magic" and e["id"] == sid for e in ev))
        # the same page captured again shortly after: added to the same session
        r2 = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m2)},
                         files=[("files", ("p1.png", png("EXT ONE"), "image/png"))], headers=h)
        self.assertEqual(r2.json()["session_id"], sid)
        ses = self.c.get(f"/api/magic/sessions/{sid}").json()
        self.assertEqual(sum(1 for b in ses["blocks"] if b["kind"] == "image"), 1, "overlap not duplicated")

    def test_extension_chapter_in_parts(self):
        ext = "chrome-extension://" + "a" * 32
        tok = self.c.post("/api/capture/pairing", headers={"Origin": APP}).json()["token"]
        h = {"Origin": ext, "Authorization": f"Bearer {tok}"}
        m = {"blocks": [{"kind": "heading", "text": "Episode 9"}, {"kind": "image", "file": 0, "url": "https://w.example/9/01.jpg"},
                        {"kind": "text", "text": "Meanwhile, at the tower."}, {"kind": "image", "file": 1, "url": "https://w.example/9/02.jpg"}],
             "source_url": "https://w.example/9", "file_count": 2, "part": {"final": False}}
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(m), "file_index": "[0]"},
                        files=[("files", ("01.jpg", png("ONE"), "image/png"))], headers=h)
        self.assertEqual(r.status_code, 201, r.text)
        sid = r.json()["session_id"]
        self.sids.append(sid)
        self.assertFalse(r.json()["final"])
        r2 = self.c.post("/api/capture/chapter", data={"manifest": json.dumps({"part": {"session": sid, "op": r.json()["op"], "final": True}}),
                                                       "file_index": "[1]"}, files=[("files", ("02.jpg", png("TWO"), "image/png"))], headers=h)
        self.assertEqual(r2.status_code, 201, r2.text)
        ses = self.c.get(f"/api/magic/sessions/{sid}").json()
        self.assertEqual([b["kind"] for b in ses["blocks"]], ["heading", "image", "text", "image"])
        self.assertEqual(ses["info"]["chapter_number"], "9")
        bad = self.c.post("/api/capture/chapter", data={"manifest": json.dumps({"part": {"op": 1}})}, headers=h)
        self.assertEqual(bad.status_code, 422)

    def test_layout_detection_webtoon_and_manga(self):
        pieces = cut_strip(webtoon_strip("ko", colour=True, seed=40, panels=10))
        ses = self.paste(self.new(), {"file_count": 3}, [(f"{i}.jpg", jpg(p)) for i, p in enumerate(pieces)]).json()["session"]
        self.assertEqual(ses["layout"]["view"], "strip", ses["layout"])
        pages = [comic_page("ja", vertical_text=True, colour=False, seed=s) for s in range(3)]
        ses = self.paste(self.new(), {"file_count": 3}, [(f"{i}.jpg", jpg(p)) for i, p in enumerate(pages)]).json()["session"]
        self.assertEqual((ses["layout"]["view"], ses["layout"]["direction"]), ("pages", "rtl"), ses["layout"])
        novel = "".join(f"<p>{'The long road wound through the hills. ' * 8}</p>" for _ in range(6))
        ses = self.paste(self.new(), {"html": novel + f"<img src='{data_uri(png('MAP'))}'>"}).json()["session"]
        self.assertEqual((ses["layout"]["kind"], ses["layout"]["view"]), ("illustrated", "flow"))


class Narration(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        r = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP})
        self.sid = r.json()["id"]

    def tearDown(self):
        shutil.rmtree(mp.MAGIC_DIR / self.sid, ignore_errors=True)

    def paste(self, manifest, files=()):
        return self.c.post(f"/api/magic/sessions/{self.sid}/capture", data={"manifest": json.dumps(manifest)},
                           files=[("files", (n, b, "image/png")) for n, b in files], headers={"Origin": APP}).json()

    def test_text_spoken_as_written_or_translated_never_raw(self):
        self.paste({"html": "<p>The rain fell all night.</p><p>दरवाज़ा खुला।</p>"})
        en = mp.prepare_text(self.sid, "en", ai=False)
        units = list(en["units"].values())
        self.assertEqual(units[0], {"spoken": "The rain fell all night.", "source": "original"})
        self.assertEqual(units[1]["spoken"], None, "Hindi text is not read by the English voice untranslated")
        calls = []

        def fake_call(prompt, api_key, model):
            calls.append(prompt)
            items = json.loads(prompt.split("Paragraphs (JSON):", 1)[1].strip())
            return {"ok": True, "usage": {}, "text": json.dumps({"paragraphs": ["The door opened." for _ in items]})}

        from backend import book_translation as bt
        with mock.patch.object(bt, "_call", side_effect=fake_call), \
                mock.patch.object(bt, "_availability", return_value=None), \
                mock.patch.object(bt, "quota_blocked", return_value=None):
            r = mp.prepare_text(self.sid, "en", ai=True)
            self.assertTrue(r["ok"])
            self.assertEqual([u["spoken"] for u in r["units"].values()], ["The rain fell all night.", "The door opened."])
            mp.prepare_text(self.sid, "en", ai=True)
        self.assertEqual(len(calls), 1, "one batched request, then the cache")

    @unittest.skipUnless(tesseract_available(), "Tesseract not installed")
    def test_image_without_ai_reads_its_own_text_only_in_that_language(self):
        ses = self.paste({"file_count": 1}, [("p.png", png("THE GATE IS OPEN"))])["session"]
        bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")
        r = mp.narrate_image(self.sid, bid, "en", ai=False)
        self.assertTrue(r["ok"], r)
        self.assertIn("GATE", r["spoken"].upper())
        r = mp.narrate_image(self.sid, bid, "hi", ai=False)
        self.assertFalse(r["ok"])
        self.assertEqual(r["error_code"], "needs_ai")

    @unittest.skipUnless(tesseract_available(), "Tesseract not installed")
    def test_image_ai_uses_shared_narrator_with_this_image_and_caches(self):
        data = png("RUN NOW")
        ses = self.paste({"file_count": 1}, [("p.png", data)])["session"]
        bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")
        from backend import story_service as ss
        seen = []

        def fake(manga_id, page_number, ocr_text, story_so_far="", lang="en", total_pages=None, style=None,
                 image_override=None, **_k):
            seen.append({"image": image_override[0], "ocr": ocr_text, "lang": lang})
            return {"narration": "वह भागा।", "summary": "He ran.", "script": [], "_model": "fake"}

        with mock.patch.object(ss, "_gemini_narrate_page", side_effect=fake):
            r1 = mp.narrate_image(self.sid, bid, "hi", ai=True)
            r2 = mp.narrate_image(self.sid, bid, "hi", ai=True)
        self.assertEqual((r1["spoken"], r1["source"]), ("वह भागा।", "ai"))
        self.assertTrue(r2["cached"])
        self.assertEqual(len(seen), 1, "same image + OCR + language: no second request")
        self.assertEqual(seen[0]["image"], data, "the captured image itself is sent (small enough: unchanged)")
        self.assertIn("RUN", seen[0]["ocr"].upper())

    @unittest.skipUnless(tesseract_available(), "Tesseract not installed")
    def test_image_checks_survive_fresh_and_cached(self):
        ses = self.paste({"file_count": 1}, [("p.png", png("WAIT HERE"))])["session"]
        bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")
        from backend import story_service as ss
        found = {"narration": "मिसेस ली मुस्कुराती है।", "script": [], "_model": "fake",
                 "uncertain": [f"u{i}" for i in range(12)],
                 "identity_mismatches": [{"line": 1, "message": "Line 1: the source names 王太太 but the "
                                                               "translation says \"मिसेस ली\""}],
                 "reading_warnings": ["Unverified reading: OCR could not read this page"]}
        with mock.patch.object(ss, "_gemini_narrate_page", return_value=found):
            fresh = mp.narrate_image(self.sid, bid, "hi", ai=True)
            cached = mp.narrate_image(self.sid, bid, "hi", ai=True)
        self.assertTrue(cached["cached"])
        for r in (fresh, cached):
            self.assertTrue(r["warnings"][0].startswith("Line 1: the source names 王太太"))
            self.assertIn("Unverified reading: OCR could not read this page", r["warnings"])

    @unittest.skipUnless(tesseract_available(), "Tesseract not installed")
    def test_quota_error_is_reported_and_nothing_cached(self):
        ses = self.paste({"file_count": 1}, [("p.png", png("WAIT"))])["session"]
        bid = next(b["id"] for b in ses["blocks"] if b["kind"] == "image")
        from backend import story_service as ss
        with mock.patch.object(ss, "_gemini_narrate_page", return_value={"error": "quota_exhausted", "detail": "daily"}):
            r = mp.narrate_image(self.sid, bid, "en", ai=True)
        self.assertEqual((r["ok"], r["error_code"]), (False, "quota_exhausted"))
        self.assertFalse(list((mp.MAGIC_DIR / self.sid / "cache").glob("narr-*.json")))


if __name__ == "__main__":
    unittest.main()


class SeriesGrouping(unittest.TestCase):
    """19 Dec: Series -> Chapter grouping from what the capture states."""

    def test_owner_capture_title(self):
        # The owner's real capture was stored with series "Read" before this fix.
        from backend.magic_series import parse_series
        r = parse_series("Read Episode 2 - Lantern Harbor King | Tappytoon", None,
                         "https://www.tappytoon.com/en/chapters/1001")
        self.assertEqual((r["series"], r["chapter_number"]), ("Lantern Harbor King", "2"))
        i = mr.chapter_info("Read Episode 2 - Lantern Harbor King | Tappytoon", None, "https://www.tappytoon.com/en/chapters/1")
        self.assertEqual(i["series"], "Lantern Harbor King")

    def test_formats_and_unknown(self):
        from backend.magic_series import parse_series
        cases = {("Paper Mountain Chapter 12: The Gate", None): ("Paper Mountain", "12"),
                 ("Iron Harbor - Chapter 1100 - Read Manga Online", None): ("Iron Harbor", "1100"),
                 ("Chapter 5 | Paper Mountain", None): ("Paper Mountain", "5"),
                 ("Chapter 3", "https://x.example/manga/iron-harbor/chapter-3"): ("Iron Harbor", "3"),
                 ("Episode 4 - Foo - Bar", None): (None, "4"),  # two candidates: unknown, not a guess
                 ("第12話 鬼滅の刃", None): (None, "12"),
                 ("Untitled", None): (None, None)}
        for (title, url), want in cases.items():
            r = parse_series(title, None, url)
            self.assertEqual((r["series"], r["chapter_number"]), want, title)
            self.assertTrue(r["why"])

    def test_grouping_orders_chapters_and_reports_gaps_and_repeats(self):
        from backend.magic_series import UNKNOWN, group_sessions

        def it(i, series, ch, created="2026-12-01"):
            return {"id": i, "created_at": created, "grouping": {"series": series, "chapter_number": ch}}
        groups = group_sessions([it("c", "Lantern Harbor King", "3"), it("a", "lantern harbor  king", "1"),
                                 it("x", None, None), it("d", "Lantern Harbor King", "3", "2026-12-02"),
                                 it("e", "Lantern Harbor King", "5"), it("f", "Lantern Harbor King", None)])
        self.assertEqual([g["series"] for g in groups], ["Lantern Harbor King", UNKNOWN])
        self.assertEqual(groups[0]["chapters"], ["a", "c", "d", "e", "f"])  # by number; repeats by capture time
        notes = " ".join(groups[0]["notes"])
        self.assertIn("chapter 3 was captured more than once", notes)
        self.assertIn("chapter 2, 4 not captured", notes)
        self.assertIn("1 chapter without a number", notes)
        self.assertEqual(groups[1]["chapters"], ["x"])  # nothing is dropped

    def test_owner_choice_wins(self):
        from backend.magic_series import grouping_for
        s = {"title": "Episode 4 - Foo - Bar", "grouping": {"series": "My Series", "chapter_number": None}}
        g = grouping_for(s)
        self.assertEqual((g["series"], g["chapter_number"], g["by"]), ("My Series", "4", "owner"))
        self.assertEqual(grouping_for({"title": "Episode 4 - Foo - Bar"})["series"], None)


class SeriesGroupingApi(unittest.TestCase):
    setUp, tearDown, new = Api.setUp, Api.tearDown, Api.new

    def test_list_groups_and_owner_override(self):
        sid = self.new()
        r = self.c.put(f"/api/magic/sessions/{sid}/grouping", json={"series": " My  Series ", "chapter_number": "7"},
                       headers={"Origin": APP})
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.json()["grouping"]["series"], r.json()["grouping"]["by"]), ("My Series", "owner"))
        listed = self.c.get("/api/magic/sessions").json()
        grp = [g for g in listed["series"] if sid in g["chapters"]]
        self.assertEqual(grp[0]["series"], "My Series")
        self.assertEqual(self.c.put(f"/api/magic/sessions/{sid}/grouping", json={"chapter_number": "seven"},
                                    headers={"Origin": APP}).status_code, 422)
        r = self.c.put(f"/api/magic/sessions/{sid}/grouping", json={"series": "", "chapter_number": ""}, headers={"Origin": APP})
        self.assertEqual(r.json()["grouping"]["by"], "capture")  # cleared: back to what the capture says
        self.assertEqual(self.c.put(f"/api/magic/sessions/{sid}/grouping", json={"series": "x"},
                                    headers={"Origin": "https://evil.example"}).status_code, 403)


class MagicSourceLanguage(unittest.TestCase):
    """19 Dec dry run: Magic sent no source language for a picture-only chapter
    although the reader had chosen "image text: Japanese" (Book Reader sends it)."""

    def test_chosen_image_language_is_the_fallback(self):
        self.assertEqual(mp.ocr_choice_language("jpn")[0], "ja")
        self.assertEqual(mp.ocr_choice_language("chi_tra_vert")[0], "zh-Hant")
        self.assertEqual(mp.ocr_choice_language("kor+eng")[0], "ko")
        self.assertEqual(mp.ocr_choice_language("eng"), (None, ""))  # the default is no evidence
        self.assertEqual(mp.ocr_choice_language(None), (None, ""))
