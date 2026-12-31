"""Universal chapter capture (extension -> Magic Copy-Paste), server side:
reason codes for pictures that are not captured, detailed counts, re-encoded
pictures, continuing an earlier capture (multi-page chapters / Resume /
pictures allowed later), interrupted captures, rate limiting of new captures
only, the app address told to the extension, and the hint for a text-only
copy of a picture chapter."""
from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import io
import json
import shutil
import unittest

from fastapi.testclient import TestClient
from PIL import Image

from backend import capture as cap
from backend import magic_paste as mp
from backend import main as mm

APP = "http://127.0.0.1:5173"
EXT = "chrome-extension://" + "c" * 32


def png(seed: int, size=(400, 600)) -> bytes:
    im = Image.new("RGB", size, (seed * 37 % 255, seed * 91 % 255, seed * 53 % 255))
    for x in range(0, size[0], 20 + seed):
        for y in range(size[1]):
            im.putpixel((x, y), (0, 0, 0))
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


class _Base(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)
        self.sids: list[str] = []
        tok = self.c.post("/api/capture/pairing", headers={"Origin": APP}).json()["token"]
        self.h = {"Origin": EXT, "Authorization": f"Bearer {tok}"}
        cap._recent.clear()  # noqa: SLF001 - a fresh rate window per test

    def tearDown(self):
        for sid in self.sids:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def send(self, manifest, files=(), status=201, index=None):
        idx = index if index is not None else list(range(len(files)))
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps(manifest), "file_index": json.dumps(idx)},
                        files=[("files", (n, b, "application/octet-stream")) for n, b in files], headers=self.h)
        self.assertEqual(r.status_code, status, r.text)
        if status == 201:
            if r.json()["session_id"] not in self.sids:
                self.sids.append(r.json()["session_id"])
        return r.json()

    def full(self, sid):
        return self.c.get(f"/api/magic/sessions/{sid}").json()


class ExtensionCapture(_Base):

    def test_hello_tells_the_app_address(self):
        r = self.c.post("/api/capture/hello", headers=self.h).json()
        self.assertTrue(r["web_url"].startswith("http://"))
        self.assertNotIn("gemini", json.dumps(r).lower(), "nothing about AI keys or providers")

    def test_reason_codes_counts_and_reencoded(self):
        m = {"source_url": "https://site.example/ch-1", "title": "Ch 1", "file_count": 2, "capture": {"furniture": 3, "icons": 2, "scrolled": True, "evil": "x"},
             "blocks": [
                 {"kind": "image", "file": 0, "url": "https://site.example/p1.jpg", "source": "img"},
                 {"kind": "image", "file": 1, "url": "", "source": "canvas", "reencoded": True},
                 {"kind": "image", "url": "https://cdn.other/p3.jpg", "error_code": "blocked_cross_site", "error": "blocked"},
                 {"kind": "image", "url": "https://site.example/p4.jpg", "error_code": "not_loaded", "error": "had not loaded"},
                 {"kind": "image", "url": "", "source": "canvas", "error_code": "canvas_protected", "error": "protected"},
                 {"kind": "image", "url": "https://site.example/p6.jpg", "error_code": "made-up", "error": "?"},
                 {"kind": "image", "url": "https://site.example/p7.jpg", "source": "javascript:"},
                 {"kind": "text", "text": "The end."}]}
        sid = self.send(m, [("p1.jpg", png(1)), ("image-2.png", png(2))])["session_id"]
        s = self.full(sid)
        c = s["counts"]
        self.assertEqual(c["images_detected"], 7)
        self.assertEqual(c["images_as_data"], 2)
        self.assertEqual(c["images_reencoded"], 1)
        self.assertEqual(c["images_missing_by_reason"], {"blocked_cross_site": 1, "not_loaded": 1, "canvas_protected": 1,
                                                          "other": 1, "reference_only": 1})
        by_src = {b.get("source") for b in s["blocks"]}
        self.assertNotIn("javascript:", by_src, "unknown sources are dropped")
        self.assertEqual(s["ops"][0]["capture"], {"furniture": 3, "icons": 2, "scrolled": True}, "only known numbers kept")
        self.assertEqual(s["completeness"]["status"], "incomplete", "never reported complete with pictures missing")

    def test_continue_session_adds_the_next_page_and_fills_allowed_pictures(self):
        m1 = {"source_url": "https://site.example/ch-2/page-1", "title": "Ch 2", "file_count": 1, "blocks": [
            {"kind": "image", "file": 0, "url": "https://site.example/a.jpg"},
            {"kind": "image", "url": "https://img.other/b.jpg", "error_code": "blocked_cross_site", "error": "blocked"}]}
        sid = self.send(m1, [("a.jpg", png(3))])["session_id"]
        # next page of the chapter, different address, added on purpose
        m2 = {"source_url": "https://site.example/ch-2/page-2", "continue_session": sid, "file_count": 1,
              "blocks": [{"kind": "image", "file": 0, "url": "https://site.example/c.jpg"}]}
        self.assertEqual(self.send(m2, [("c.jpg", png(4))])["session_id"], sid)
        # the user allowed img.other: the blocked picture arrives and fills its place
        m3 = {"continue_session": sid, "file_count": 1, "blocks": [{"kind": "image", "file": 0, "url": "https://img.other/b.jpg"}]}
        self.send(m3, [("b.jpg", png(5))])
        s = self.full(sid)
        names = [s_["image"]["name"] for s_ in (next(b for b in s["blocks"] if b["id"] == i) for i in s["reconstruction"]["order"])
                 if s_.get("image")]
        self.assertEqual(names, ["a.jpg", "b.jpg", "c.jpg"], "page 1 pictures, then page 2; the allowed picture in its own place")
        self.assertEqual(s["counts"]["images_as_data"], 3)
        self.assertEqual(s["counts"]["images_missing_by_reason"], {})
        self.assertEqual(s["completeness"]["status"], "complete_as_far_as_known")
        # unknown / malformed sessions are refused
        self.send({"continue_session": "f" * 32, "blocks": [{"kind": "text", "text": "x"}]}, status=404)
        self.send({"continue_session": "../../etc", "blocks": [{"kind": "text", "text": "x"}]}, status=422)

    def test_interrupted_capture_is_reported_and_resume_completes_it(self):
        m = {"source_url": "https://site.example/ch-3", "file_count": 2, "part": {"final": False}, "blocks": [
            {"kind": "image", "file": 0, "url": "https://site.example/1.jpg"}, {"kind": "image", "file": 1, "url": "https://site.example/2.jpg"}]}
        r = self.send(m, [("1.jpg", png(6))])
        sid = r["session_id"]
        s = self.full(sid)
        self.assertTrue(s["receiving"], "the capture is shown as still arriving / interrupted")
        self.assertEqual(s["ops"][0]["parts"], 1)
        # Stop from the extension: an empty final part closes it honestly
        self.send({"part": {"session": sid, "op": r["op"], "final": True}})
        s = self.full(sid)
        self.assertFalse(s["receiving"])
        self.assertIn("never arrived", json.dumps(s["blocks"]))
        # Resume: the same page captured again into the same session
        self.send({"source_url": "https://site.example/ch-3", "continue_session": sid, "file_count": 2, "blocks": [
            {"kind": "image", "file": 0, "url": "https://site.example/1.jpg"}, {"kind": "image", "file": 1, "url": "https://site.example/2.jpg"}]},
            [("1.jpg", png(6)), ("2.jpg", png(7))])
        s = self.full(sid)
        self.assertEqual(s["counts"]["images_as_data"], 2, "picture 1 not added twice, picture 2 filled in")
        self.assertEqual(s["completeness"]["status"], "complete_as_far_as_known")

    def test_only_new_captures_are_rate_limited(self):
        first = self.send({"source_url": "https://site.example/long", "file_count": 25, "part": {"final": False},
                           "blocks": [{"kind": "image", "file": i, "url": f"https://site.example/{i}.png"} for i in range(25)]},
                          [("0.png", png(0))])
        sid, op = first["session_id"], first["op"]
        from unittest import mock
        with mock.patch.object(cap, "_rate_limit", side_effect=AssertionError("follow-up parts must not be rate limited")):
            for i in range(1, 24):
                self.send({"part": {"session": sid, "op": op, "final": False}}, [(f"{i}.png", png(i))], index=[i])
            self.send({"part": {"session": sid, "op": op, "final": True}}, [("24.png", png(24))], index=[24])
        self.assertEqual(self.full(sid)["counts"]["images_as_data"], 25)
        self.assertEqual(self.full(sid)["ops"][0]["parts"], 25)

    def test_website_origin_and_missing_code_refused(self):
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps({"blocks": [{"kind": "text", "text": "x"}]})},
                        headers={"Origin": "https://evil.example", "Authorization": self.h["Authorization"]})
        self.assertEqual(r.status_code, 403)
        r = self.c.post("/api/capture/chapter", data={"manifest": json.dumps({"blocks": [{"kind": "text", "text": "x"}]})},
                        headers={"Origin": EXT})
        self.assertIn(r.status_code, (401, 403))


class ClipboardTextOnly(unittest.TestCase):
    def setUp(self):
        self.c = TestClient(mm.app)

    def test_text_only_copy_of_a_picture_chapter_says_pictures_are_missing(self):
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        try:
            r = self.c.post(f"/api/magic/sessions/{sid}/capture", headers={"Origin": APP},
                            data={"manifest": json.dumps({"text": "Home  Manga  Chapter 12  Next chapter  Comments (34)"})})
            s = r.json()["session"]
            self.assertIn("little_content", [f["type"] for f in s["reconstruction"]["flags"]])
            self.assertIn("extension", next(f["why"] for f in s["reconstruction"]["flags"] if f["type"] == "little_content"))
            self.assertEqual(s["completeness"]["status"], "possibly_incomplete")
            # the same text with an HTML copy that has image links: links flagged, not called captured
            r = self.c.post(f"/api/magic/sessions/{sid}/capture", headers={"Origin": APP}, data={"manifest": json.dumps(
                {"html": '<img src="https://cdn.site/ch12/01.jpg"><img src="https://cdn.site/ch12/02.jpg">'})})
            s = r.json()["session"]
            self.assertEqual(s["counts"]["images_as_data"], 0)
            self.assertEqual(s["counts"]["images_reference_only"], 2)
            self.assertEqual(s["completeness"]["status"], "incomplete")
        finally:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)

    def test_a_real_text_chapter_gets_no_hint(self):
        sid = self.c.post("/api/magic/sessions", json={}, headers={"Origin": APP}).json()["id"]
        try:
            s = self.c.post(f"/api/magic/sessions/{sid}/capture", headers={"Origin": APP},
                            data={"manifest": json.dumps({"text": "The river ran fast that spring. " * 30})}).json()["session"]
            self.assertNotIn("little_content", [f["type"] for f in s["reconstruction"]["flags"]])
        finally:
            shutil.rmtree(mp.MAGIC_DIR / sid, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()


class CompatibilityAndRetry(_Base):
    """Security/compatibility report, missing positions, retrying only the
    missing pictures (they fill their own places), and the update check."""

    def chapter(self):
        m = {"source_url": "https://site.example/ch-9", "title": "Ch 9", "file_count": 2,
             "blocks": [{"kind": "heading", "text": "Chapter 9"},
                        {"kind": "image", "file": 0, "url": "https://site.example/1.png", "ordinal": 0},
                        {"kind": "image", "url": "https://cdn.other/2.png", "ordinal": 1, "error_code": "http_error", "error": "refused (HTTP 403)"},
                        {"kind": "image", "url": "https://site.example/3.png", "ordinal": 2, "error_code": "not_loaded", "error": "x"},
                        {"kind": "image", "file": 1, "url": "https://site.example/4.png", "ordinal": 3},
                        {"kind": "image", "url": "", "source": "canvas", "ordinal": 4, "error_code": "unknown", "error": "x"}]}
        return self.send(m, [("1.png", png(1)), ("4.png", png(4))])

    def test_report_statuses_reasons_and_suggestions(self):
        r = self.chapter()
        rep = r["report"]
        self.assertEqual(rep["site"], "partially_compatible")
        self.assertEqual(rep["chapter"], "incomplete")
        self.assertEqual((rep["images_detected"], rep["images_captured"], rep["images_missing"], rep["images_restricted"]), (5, 2, 3, 1))
        self.assertEqual(rep["missing_positions"], [2, 3, 5])
        self.assertEqual(rep["headline"], "Some chapter images could not be captured because this website restricted access to them.")
        codes = [p["code"] for p in rep["problems"]]
        self.assertEqual(codes[0], "http_error", "restrictions first")
        self.assertEqual(set(codes), {"http_error", "not_loaded", "unknown"})
        for p in rep["problems"]:
            self.assertTrue(p["why"] and p["suggestion"], p)
        unk = next(p for p in rep["problems"] if p["code"] == "unknown")
        self.assertEqual(unk["why"], "The exact reason could not be determined.", "no guessed security reason")
        self.assertIn("not a security audit", rep["note"])
        self.assertEqual(self.full(r["session_id"])["compatibility"]["site"], "partially_compatible", "Magic page gets the same report")

    def test_all_captured_is_compatible_and_complete(self):
        r = self.send({"source_url": "https://site.example/ok", "file_count": 1,
                       "blocks": [{"kind": "image", "file": 0, "url": "https://site.example/a.png"}, {"kind": "text", "text": "Fine."}]},
                      [("a.png", png(3))])
        self.assertEqual((r["report"]["site"], r["report"]["chapter"], r["report"]["problems"]), ("compatible", "complete", []))
        self.assertIsNone(r["report"]["headline"])

    def test_nothing_captured_because_of_restrictions_is_restricted(self):
        r = self.send({"source_url": "https://site.example/r", "blocks": [
            {"kind": "image", "url": "https://cdn.other/a.png", "error_code": "blocked_cross_site", "error": "x"},
            {"kind": "image", "url": "", "source": "canvas", "error_code": "canvas_protected", "error": "x"}]})
        self.assertEqual((r["report"]["site"], r["report"]["chapter"]), ("restricted", "incomplete"))

    def test_retry_fills_only_missing_places_and_keeps_everything_else(self):
        sid = self.chapter()["session_id"]
        before = self.full(sid)
        miss = self.c.post(f"/api/capture/chapter/{sid}/missing", headers=self.h).json()
        self.assertEqual([(i["position"], i["reason"]) for i in miss["items"]], [(2, "http_error"), (3, "not_loaded"), (5, "unknown")])
        self.assertEqual(miss["items"][2]["ordinal"], 4)
        self.assertEqual(miss["source_urls"], ["https://site.example/ch-9"])
        ids = [i["id"] for i in miss["items"]]
        # Retry: #2 copied from the screen, #3 now loaded (original), #5 still failing (new reason).
        r = self.send({"continue_session": sid, "source_url": "https://site.example/ch-9", "file_count": 2, "blocks": [
            {"kind": "image", "file": 0, "url": "https://cdn.other/2.png", "fills": ids[0], "reencoded": True, "method": "screen"},
            {"kind": "image", "file": 1, "url": "https://site.example/3.png", "fills": ids[1], "method": "original"},
            {"kind": "image", "url": "", "fills": ids[2], "error_code": "canvas_protected", "error": "protected canvas"}]},
            [("2.png", png(2)), ("3.png", png(3))])
        self.assertEqual(r["session_id"], sid)
        s = self.full(sid)
        order = s["reconstruction"]["order"]
        pics = [b for b in (next(x for x in s["blocks"] if x["id"] == i) for i in order) if b["kind"] in ("image", "image_ref")]
        self.assertEqual(len(pics), 5, "no picture added twice, none lost")
        self.assertEqual([b["id"] for b in pics], [b["id"] for b in before["blocks"] if b["kind"] in ("image", "image_ref")], "places unchanged")
        self.assertEqual([b["kind"] for b in pics], ["image", "image", "image", "image", "image_ref"])
        self.assertEqual(pics[1]["capture_method"], "screen")
        self.assertTrue(pics[1]["reencoded"])
        self.assertEqual(pics[1]["recovered_from"], "http_error")
        self.assertEqual(pics[4]["missing_reason"], "canvas_protected", "newest reason kept")
        self.assertEqual(pics[0]["image"]["sha"], before["blocks"][1]["image"]["sha"], "already captured data kept")
        rep = s["compatibility"]
        self.assertEqual((rep["images_captured"], rep["images_missing"], rep["images_screen"], rep["missing_positions"]), (4, 1, 1, [5]))
        self.assertEqual(s["counts"]["images_recovered"], 2)
        miss2 = self.c.post(f"/api/capture/chapter/{sid}/missing", headers=self.h).json()
        self.assertEqual([i["position"] for i in miss2["items"]], [5])

    def test_retry_cannot_touch_captured_pictures_or_other_ids(self):
        sid = self.chapter()["session_id"]
        captured = next(b for b in self.full(sid)["blocks"] if b["kind"] == "image")
        self.send({"continue_session": sid, "file_count": 1, "blocks": [
            {"kind": "image", "file": 0, "url": "", "fills": captured["id"]},
            {"kind": "image", "url": "", "fills": "../../etc", "error_code": "unknown", "error": "x"}]}, [("x.png", png(7))])
        s = self.full(sid)
        same = next(b for b in s["blocks"] if b["id"] == captured["id"])
        self.assertEqual(same["image"]["sha"], captured["image"]["sha"], "a captured picture is never replaced")

    def test_missing_list_needs_the_pairing(self):
        sid = self.chapter()["session_id"]
        self.assertEqual(self.c.post(f"/api/capture/chapter/{sid}/missing", headers={"Origin": APP}).status_code, 403)
        self.assertEqual(self.c.post(f"/api/capture/chapter/{sid}/missing", headers={"Origin": EXT}).status_code, 401)
        self.assertEqual(self.c.post("/api/capture/chapter/zzz/missing", headers=self.h).status_code, 422)

    def test_new_reason_codes_are_kept(self):
        r = self.send({"source_url": "https://site.example/n", "blocks": [
            {"kind": "image", "url": "https://site.example/a.png", "error_code": c, "error": "x"}
            for c in ("timeout", "network", "needs_interaction", "no_permission", "unknown")]})
        self.assertEqual(set(self.full(r["session_id"])["counts"]["images_missing_by_reason"]),
                         {"timeout", "network", "needs_interaction", "no_permission", "unknown"})

    def test_hello_reports_extension_version_on_disk(self):
        import tempfile
        from backend.config import PROJECT_ROOT
        r = self.c.post("/api/capture/hello", headers=self.h).json()
        self.assertEqual(r["extension_version"], json.loads((PROJECT_ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))["version"])
        with tempfile.TemporaryDirectory() as d:
            open(_os.path.join(d, "manifest.json"), "w").write('{"version": "9.9.9"}')
            _os.environ["MV_EXTENSION_DIR"] = d
            try:
                self.assertEqual(self.c.post("/api/capture/hello", headers=self.h).json()["extension_version"], "9.9.9")
                open(_os.path.join(d, "manifest.json"), "w").write('{"version": "<script>"}')
                self.assertIsNone(self.c.post("/api/capture/hello", headers=self.h).json()["extension_version"])
            finally:
                del _os.environ["MV_EXTENSION_DIR"]


class DuplicatesAndUserAction(_Base):
    """Accidental duplicate records never appear (retry results for filled or
    repeated places, malformed ids); intentional repeats are kept and counted;
    a "Load more" button makes the chapter possibly incomplete, with a step."""

    def test_retry_records_never_duplicate_a_place(self):
        m = {"source_url": "https://site.example/d", "file_count": 1, "blocks": [
            {"kind": "image", "file": 0, "url": "https://site.example/1.png"},
            {"kind": "image", "url": "https://site.example/2.png", "error_code": "timeout", "error": "x"}]}
        sid = self.send(m, [("1.png", png(1))])["session_id"]
        ref = next(b for b in self.full(sid)["blocks"] if b["kind"] == "image_ref")["id"]
        # The same place twice in one retry, plus a malformed place id.
        self.send({"continue_session": sid, "file_count": 2, "blocks": [
            {"kind": "image", "file": 0, "url": "https://site.example/2.png", "fills": ref},
            {"kind": "image", "file": 1, "url": "https://site.example/2.png", "fills": ref},
            {"kind": "image", "url": "", "fills": "../x", "error_code": "unknown", "error": "x"}]}, [("2.png", png(2)), ("2b.png", png(3))])
        # A late duplicate retry for the place that is now filled.
        self.send({"continue_session": sid, "file_count": 1, "blocks": [
            {"kind": "image", "file": 0, "url": "https://site.example/2.png", "fills": ref}]}, [("2.png", png(4))])
        s = self.full(sid)
        pics = [b for b in s["blocks"] if b["kind"] in ("image", "image_ref")]
        self.assertEqual(len(pics), 2, [b["id"] for b in pics])
        self.assertEqual(next(b for b in pics if b["id"] == ref)["image"]["sha"],
                         __import__("hashlib").sha256(png(2)).hexdigest(), "the first result fills the place; later ones are ignored")
        self.assertEqual(s["compatibility"]["chapter"], "complete")

    def test_report_counts_unique_repeats_and_accidental_records(self):
        m = {"source_url": "https://site.example/r", "file_count": 2,
             "capture": {"accidental_removed": 3, "screen": 1},
             "blocks": [{"kind": "image", "file": 0, "url": "https://site.example/cover.png"},
                        {"kind": "image", "file": 1, "url": "https://site.example/p1.png", "method": "screen", "reencoded": True},
                        {"kind": "text", "text": "Previously:"},
                        {"kind": "image", "file": 0, "url": "https://site.example/cover.png"}]}
        r = self.send(m, [("cover.png", png(5)), ("p1.png", png(6))])["report"]
        self.assertEqual((r["images_detected"], r["images_captured"], r["images_unique"], r["repeats_kept"], r["accidental_removed"]),
                         (3, 3, 2, 1, 3))
        self.assertEqual(r["images_screen"], 1)
        self.assertEqual(r["chapter"], "complete")

    def test_load_more_button_makes_the_chapter_possibly_incomplete(self):
        m = {"source_url": "https://site.example/lm", "file_count": 1, "load_more": "Load   more pages",
             "capture": {"images": 1, "as_data": 1},
             "blocks": [{"kind": "image", "file": 0, "url": "https://site.example/1.png"}]}
        r = self.send(m, [("1.png", png(7))])["report"]
        self.assertEqual((r["site"], r["chapter"], r["needs_user_action"]), ("compatible", "possibly_incomplete", 1))
        p = r["problems"][0]
        self.assertEqual(p["code"], "load_more")
        self.assertIn("“Load more pages”", p["title"])
        self.assertIn("never clicks", p["why"])
        self.assertIn("Add to the chapter I captured last", p["suggestion"])
        self.assertEqual(r["headline"], "The website may have more of this chapter behind a button.")
        sid = self.send({"source_url": "https://site.example/lm", "continue_session": self.sids[-1], "file_count": 1,
                         "capture": {"images": 1, "as_data": 1},
                         "blocks": [{"kind": "image", "file": 0, "url": "https://site.example/2.png"}]}, [("2.png", png(8))])
        self.assertEqual(sid["report"]["chapter"], "complete", "after the rest was added, the latest capture has no button")


class LayersPlaceholdersDiagnostics(_Base):
    """Empty placeholders are never captured pages; diagnostics are numbers
    only; the server says which capture version it understands."""

    def test_blank_pictures_are_shown_but_never_counted_as_captured(self):
        m = {"source_url": "https://site.example/b", "file_count": 2,
             "blocks": [{"kind": "image", "file": 0, "url": "", "blank": True},
                        {"kind": "image", "file": 1, "url": "https://site.example/p1.png"},
                        {"kind": "image", "file": 0, "url": "", "blank": True}]}
        r = self.send(m, [("blank.png", png(1)), ("p1.png", png(2))])["report"]
        self.assertEqual((r["images_captured"], r["images_blank"], r["images_unique"], r["repeats_kept"]), (1, 2, 1, 0))
        self.assertEqual(r["chapter"], "possibly_incomplete")
        self.assertEqual(r["problems"][0]["code"], "blank")
        s = self.full(self.sids[-1])
        self.assertFalse([f for f in s["reconstruction"]["flags"] if f["type"] == "duplicate_exact"],
                         "empty placeholders are not reported as repeats")

    def test_placeholder_reason_has_guidance_and_retry_fills_it(self):
        m = {"source_url": "https://site.example/ph", "file_count": 0,
             "blocks": [{"kind": "image", "url": "https://cdn.example/x/1.jpeg", "error_code": "placeholder", "error": "x"}]}
        r = self.send(m, [])["report"]
        p = r["problems"][0]
        self.assertEqual((p["code"], p["group"]), ("placeholder", "loading"))
        self.assertIn("never counted as a captured page", p["why"])
        sid = self.sids[-1]
        ref = next(b for b in self.full(sid)["blocks"] if b["kind"] == "image_ref")["id"]
        r2 = self.send({"continue_session": sid, "file_count": 1, "blocks": [
            {"kind": "image", "file": 0, "url": "https://cdn.example/x/1.jpeg", "fills": ref, "method": "screen", "reencoded": True,
             "diag": {"el": 3, "doc": [0, 2250, 720, 2250], "layers": 2, "shot": {"slices": 3, "scale": 1.25, "top": 0}}}]},
            [("1.png", png(3))])["report"]
        self.assertEqual((r2["chapter"], r2["images_captured"], r2["images_screen"]), ("complete", 1, 1))
        b = next(b for b in self.full(sid)["blocks"] if b["id"] == ref)
        self.assertEqual(b["capture_diag"]["shot"], {"slices": 3, "top": 0, "scale": 1.25})

    def test_diagnostics_keep_numbers_only_and_extension_version_is_recorded(self):
        m = {"source_url": "https://site.example/d", "file_count": 1, "extension_version": "1.4.0",
             "blocks": [{"kind": "image", "file": 0, "url": "https://site.example/p.png",
                         "diag": {"el": 7, "doc": [0, 100, 720, 2250], "vanished": True, "w": 720, "h": 2250,
                                  "cookie": "secret", "html": "<b>x</b>", "shot": {"slices": "x", "scale": 99}}}]}
        self.send(m, [("p.png", png(4))])
        s = self.full(self.sids[-1])
        d = next(b for b in s["blocks"] if b["kind"] == "image")["capture_diag"]
        self.assertEqual(d, {"el": 7, "w": 720, "h": 2250, "doc": [0, 100, 720, 2250], "vanished": True, "shot": {}})
        self.assertEqual(s["ops"][-1]["extension_version"], "1.4.0")
        self.send({**m, "extension_version": "<script>"}, [("p.png", png(4))])
        self.assertIsNone(self.full(self.sids[-1])["ops"][-1]["extension_version"])

    def test_hello_says_which_capture_version_the_server_understands(self):
        self.assertEqual(self.c.post("/api/capture/hello", headers=self.h).json()["capture_api"], 4)


class CoverageEvidence(_Base):
    """'Capture finished' is not 'every page captured': gaps in the pictures'
    own numbering, empty stretches of the reader, scrolling that stopped early,
    or a reader with empty space that was not scrolled make the chapter
    'possibly incomplete'. A recapture never adds a second copy of a page."""

    def _pages(self, nums, step=1024, extra=()):
        blocks = [{"kind": "image", "file": k, "url": f"https://cdn.example/x/{n}.jpeg",
                   "diag": {"doc": [0, (n - 1) * step, 720, step]}} for k, n in enumerate(nums)]
        return blocks + list(extra), [(f"{n}.jpeg", png(100 + n)) for n in nums]

    def test_gap_in_numbered_file_names_with_a_credit_picture_among_them(self):
        blocks, files = self._pages([1, 2, 3, 4, 5, 15, 16, 17, 18, 19])
        blocks.append({"kind": "image", "file": len(files), "url": "https://cdn.example/copyright_light.png"})
        files.append(("copyright_light.png", png(99)))
        r = self.send({"source_url": "https://site.example/n", "file_count": len(files), "blocks": blocks}, files)["report"]
        self.assertEqual(r["chapter"], "possibly_incomplete")
        p = next(p for p in r["problems"] if p["code"] == "missing_numbers")
        self.assertIn("6, 7, 8, 9, 10, 11, 12, 13, 14", p["why"])
        self.assertEqual(p["count"], 9)

    def test_random_file_names_are_not_page_numbers(self):
        names = ["0f1e2d3c-4b5a-4c6d-8e9f-a0b1c2d3e4f5", "9f2a-77", "x7y", "a1b2c3"]
        blocks = [{"kind": "image", "file": k, "url": f"https://cdn.example/{n}.jpg"} for k, n in enumerate(names)]
        r = self.send({"source_url": "https://site.example/rn", "file_count": 4, "blocks": blocks},
                      [(f"{n}.jpg", png(200 + k)) for k, n in enumerate(names)])["report"]
        self.assertFalse([p for p in r["problems"] if p["code"] == "missing_numbers"], r["problems"])

    def test_empty_stretches_of_the_reader_are_measured_not_guessed(self):
        blocks, files = self._pages([1, 2, 3, 4, 5, 15, 16, 17, 18, 19])
        for b in blocks:
            b["url"] = b["url"].replace(".jpeg", "-p.jpeg").replace("/x/", "/x/u")  # no usable numbers
        blocks.append({"kind": "image", "file": len(files), "url": "https://cdn.example/credit.png",
                       "diag": {"doc": [180, 77 * 1024, 390, 260]}})
        files.append(("credit.png", png(98)))
        r = self.send({"source_url": "https://site.example/g", "file_count": len(files), "blocks": blocks}, files)["report"]
        p = next(p for p in r["problems"] if p["code"] == "page_gaps")
        self.assertIn("about 9 page(s) (after picture 5)", p["why"])
        self.assertIn("about 58 page(s) (after picture 10)", p["why"])
        self.assertEqual(r["chapter"], "possibly_incomplete")
        # Without positions nothing is claimed.
        blocks2 = [{k: v for k, v in b.items() if k != "diag"} for b in blocks]
        r2 = self.send({"source_url": "https://site.example/g2", "file_count": len(files), "blocks": blocks2}, files)["report"]
        self.assertFalse([p for p in r2["problems"] if p["code"] == "page_gaps"])

    def test_scroll_stopped_early_and_unscrolled_empty_reader_are_reported(self):
        blocks, files = self._pages([1, 2, 3])
        r = self.send({"source_url": "https://site.example/s1", "file_count": 3, "blocks": blocks,
                       "capture": {"scrolled": True, "scroll_incomplete": True}}, files)["report"]
        self.assertEqual((r["chapter"], r["problems"][0]["code"]), ("possibly_incomplete", "scroll_incomplete"))
        r = self.send({"source_url": "https://site.example/s2", "file_count": 3, "blocks": blocks,
                       "capture": {"scrolled": False, "unfilled": True, "site_extras": 6}}, files)["report"]
        self.assertEqual((r["chapter"], r["problems"][0]["code"]), ("possibly_incomplete", "unfilled"))
        self.assertIn("Always scroll", r["problems"][0]["suggestion"])
        self.assertEqual(self.full(self.sids[-1])["ops"][-1]["capture"]["site_extras"], 6)
        # Scrolled through it: the same empty space at the start is no longer a problem.
        r = self.send({"source_url": "https://site.example/s3", "file_count": 3, "blocks": blocks,
                       "capture": {"scrolled": True, "unfilled": True}}, files)["report"]
        self.assertEqual((r["chapter"], r["problems"]), ("complete", []))

    def test_recapture_never_adds_a_second_copy_of_a_page(self):
        url = "https://site.example/re"
        m = {"source_url": url, "file_count": 2, "blocks": [
            {"kind": "image", "file": 0, "url": "https://cdn.example/1.jpeg", "method": "screen", "reencoded": True},
            {"kind": "image", "file": 1, "url": "https://cdn.example/2.jpeg"},
            {"kind": "image", "url": "https://cdn.example/3.jpeg", "error_code": "http_error", "error": "HTTP 403"}]}
        sid = self.send(m, [("1.png", png(11)), ("2.jpeg", png(12))])["session_id"]
        # Again (same page, a few minutes later): new screen copy bytes for page 1,
        # page 3 now captured.
        m2 = {"source_url": url, "file_count": 3, "blocks": [
            {"kind": "image", "file": 0, "url": "https://cdn.example/1.jpeg", "method": "screen", "reencoded": True},
            {"kind": "image", "file": 1, "url": "https://cdn.example/2.jpeg"},
            {"kind": "image", "file": 2, "url": "https://cdn.example/3.jpeg", "method": "screen", "reencoded": True}]}
        self.assertEqual(self.send(m2, [("1.png", png(21)), ("2.jpeg", png(12)), ("3.png", png(13))])["session_id"], sid)
        s = self.full(sid)
        pics = [b for b in s["blocks"] if b["kind"] in ("image", "image_ref")]
        self.assertEqual([b.get("url") for b in pics], [f"https://cdn.example/{n}.jpeg" for n in (1, 2, 3)])
        self.assertTrue(all(b["kind"] == "image" for b in pics), "page 3 filled in its own place")
        self.assertEqual(s["compatibility"]["chapter"], "complete")
