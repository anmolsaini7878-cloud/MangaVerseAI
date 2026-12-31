"""Magic Copy-Paste: website text is left out of the reading (audit 2026-12-14, N1).

A real capture kept 27 interface blocks after the last picture ("Next",
"Episode 3", recommended titles with "Action · 253.4K", "Sign Up", the page
title) in the reading order and sent them for translation. Detection is
conservative: only text before the first / after the last picture of a
picture chapter; never text with sentence punctuation or > 12 words (unless
it is a listed title followed by its counter); story-closing lines are kept;
everything left out is flagged and can be restored by the user.
No network; isolated data dir.
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import json
import unittest
from pathlib import Path

from backend import magic_paste as mp
from backend import magic_reconstruct as mr

TITLE = "Read Chapter 11 - The Lantern Road | ExampleComics"


def blocks(texts_before, n_pics, texts_after, between=()):
    out, k = [], 0

    def add(kind, text=None):
        nonlocal k
        k += 1
        b = {"id": f"b{k}", "kind": kind, "pos": k}
        if kind == "image":
            b["image"] = {"sha": f"{k:064x}", "w": 900, "h": 1300, "ext": "png"}
        else:
            b["text"] = text
        out.append(b)

    for t in texts_before:
        add("text", t)
    for i in range(n_pics):
        add("image")
        if i == 0:
            for t in between:
                add("text", t)
    for t in texts_after:
        add("text", t)
    return out


def comic_layout(imgs):
    return {"kind": "comic", "kind_label": "Comic", "confidence": 0.9, "reason": "test", "reading_mode": "paged"}


def run(bl, kept=None, title=TITLE):
    return mr.reconstruct(bl, classify_images=comic_layout, page_title=title, kept=kept)


def texts(rec, bl):
    by = {b["id"]: b for b in bl}
    skip = set(rec["skipped"])
    return [by[i]["text"] for i in rec["order"] if by[i]["kind"] == "text" and i not in skip]


class Furniture(unittest.TestCase):
    def test_another_sites_trailing_interface_is_left_out_and_flagged(self):
        after = ["Next Chapter", "Ch. 12", "You may also like", "Moonlit Blades", "Fantasy · 1.2M",
                 "Heroes of Ash!", "Action · 88K", "Comments", "Login", "The Lantern Road", TITLE]
        bl = blocks(["Menu", "Chapter 11"], 4, after)
        rec = run(bl)
        self.assertEqual(texts(rec, bl), [])
        self.assertEqual(len(rec["auto_skipped"]), 13)
        flag = next(f for f in rec["flags"] if f["type"] == "page_furniture")
        self.assertEqual(len(flag["blocks"]), 13)
        self.assertIn("Unskip", flag["why"])

    def test_story_text_between_pictures_is_never_touched(self):
        bl = blocks([], 3, [], between=["Next", "Sign Up", "Episode 3"])
        self.assertEqual(texts(run(bl), bl), ["Next", "Sign Up", "Episode 3"])

    def test_story_lines_after_the_last_picture_are_kept(self):
        after = ["And so the long night finally ended.", "THE END", "To be continued", "Next", "Comments"]
        bl = blocks([], 3, after)
        self.assertEqual(texts(run(bl), bl), ["And so the long night finally ended.", "THE END", "To be continued"])

    def test_a_run_that_is_mostly_story_keeps_its_short_lines(self):
        after = ["Kael looked back once", "The gate closed", "Next"]
        bl = blocks([], 3, after)
        self.assertEqual(texts(run(bl), bl), ["Kael looked back once", "The gate closed"])

    def test_text_chapters_are_never_filtered(self):
        bl = [{"id": "t1", "kind": "text", "text": "Next", "pos": 1},
              {"id": "t2", "kind": "text", "text": "Sign Up", "pos": 2}]
        self.assertEqual(texts(mr.reconstruct(bl, page_title=TITLE), bl), ["Next", "Sign Up"])

    def test_one_picture_is_not_a_picture_chapter(self):
        bl = blocks([], 1, ["Next", "Sign Up"])
        self.assertEqual(texts(run(bl), bl), ["Next", "Sign Up"])

    def test_the_users_restore_wins(self):
        bl = blocks([], 3, ["Next", "Sign Up", "Comments"])
        keep = next(b["id"] for b in bl if b.get("text") == "Sign Up")
        self.assertEqual(texts(run(bl, kept={keep}), bl), ["Sign Up"])

    def test_reading_order_and_translation_input_exclude_it(self):
        bl = blocks([], 3, ["Next", "Sign Up", "Previous"])
        s = {"blocks": bl, "reconstruction": run(bl)}
        self.assertEqual([b for b in mp.reading_order(s) if b["kind"] == "text"], [])


REAL = Path(_testenv.OWNER_ROOT) / "data/magic_paste/d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4d4/session.json"


@unittest.skipUnless(REAL.is_file(), "owner's real capture not on this machine")
class OwnersRealCapture(unittest.TestCase):
    """Read-only: the stored session is read in memory and never written."""

    def test_all_27_interface_blocks_are_found_and_no_picture_is_touched(self):
        s = json.loads(REAL.read_text(encoding="utf-8"))
        by = {b["id"]: b for b in s["blocks"]}
        f = mr.page_furniture(s["reconstruction"]["order"], by, s.get("title"))
        self.assertEqual(len(f), 27)
        self.assertTrue(all(by[i]["kind"] == "text" for i in f))


if __name__ == "__main__":
    unittest.main()
