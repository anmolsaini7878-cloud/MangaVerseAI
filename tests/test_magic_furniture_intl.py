"""Website text in Korean/Japanese/Chinese around a picture chapter (20 Dec).

Real report: a Naver Webtoon chapter (종이 등불 이야기 156) opened with "이전",
"종이 등불 이야기", "156. Ep. 27 …", "관심", "이전화", "목록", "다음화" - the page's
navigation - read as the chapter's first lines. The fixture is the text of the
owner's real capture (80 pictures collapsed to a count); no picture bytes."""
import json
import unittest
from pathlib import Path

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401
from backend import magic_reconstruct as mr
from backend.magic_series import parse_series



def blocks_from_fixture():
    d = _testenv.private_json("naver_webtoon_page_text.json")
    blocks, n = [], 0
    for item in d["blocks"]:
        if "images" in item:
            for _ in range(item["images"]):
                n += 1
                blocks.append({"id": f"i{n}", "kind": "image", "image": {"sha": f"s{n}", "w": 863, "h": 2000}})
        else:
            n += 1
            blocks.append({"id": f"t{n}", "kind": item["kind"], "text": item["text"]})
    return d, blocks


class NaverPage(unittest.TestCase):
    def setUp(self):
        self.d, self.blocks = blocks_from_fixture()
        self.by = {b["id"]: b for b in self.blocks}
        order = [b["id"] for b in self.blocks]
        self.out = mr.page_furniture(order, self.by, self.d["title"])

    def test_the_seven_opening_items_are_left_out(self):
        first = [b for b in self.blocks[:7]]
        self.assertEqual([b["text"] for b in first],
                         ["이전", "종이 등불 이야기", "156. Ep. 27 돌아온 편지 (4)", "관심", "이전화", "목록", "다음화"])
        self.assertTrue(all(b["id"] in self.out for b in first), {b["text"]: self.out.get(b["id"]) for b in first})

    def test_footer_is_left_out(self):
        texts = [b for b in self.blocks if b["kind"] != "image"][7:]
        left = [b["text"] for b in texts if b["id"] not in self.out]
        self.assertLessEqual(len(left), 2, left)  # a title that ends in "!" is kept on purpose

    def test_known_story_lines_are_never_furniture(self):
        for line in ("비가 그쳤네. 그럼 이제 배를 띄울까?", "고맙습니다!", "끝", "to be continued"):
            self.assertIsNone(mr._furniture_reason(line, self.d["title"]), line)  # noqa: SLF001

    def test_text_between_pictures_is_never_touched(self):
        blocks = [{"id": "i1", "kind": "image"}, {"id": "t1", "kind": "text", "text": "다음화"},
                  {"id": "i2", "kind": "image"}]
        self.assertEqual(mr.page_furniture([b["id"] for b in blocks], {b["id"]: b for b in blocks}, ""), {})

    def test_japanese_and_chinese_navigation(self):
        for t in ("次の話", "前へ", "一覧", "第12話", "上一章", "下一章", "目录", "第3章", "#異世界", "1 / 2"):
            self.assertIsNotNone(mr._furniture_reason(t, ""), t)  # noqa: SLF001


class NaverTitle(unittest.TestCase):
    def test_series_and_episode(self):
        r = parse_series("종이 등불 이야기 - 156. Ep. 27 돌아온 편지 (4) : 네이버웹툰", None,
                         "https://comic.naver.com/webtoon/detail?titleId=1&no=157")
        self.assertEqual((r["series"], r["chapter_number"], r["chapter_title"]),
                         ("종이 등불 이야기", "156", "Ep. 27 돌아온 편지 (4)"))

    def test_other_titles_unchanged(self):
        self.assertEqual(parse_series("Iron Harbor Chapter 1100 : The Beginning")["series"], "Iron Harbor")
        r = parse_series("Read Episode 2 - Lantern Harbor King | Tappytoon", None, "https://www.tappytoon.com/x")
        self.assertEqual((r["series"], r["chapter_number"]), ("Lantern Harbor King", "2"))


class OldSessionsAreCheckedOnce(unittest.TestCase):
    def test_outdated_reconstruction_is_rebuilt_when_opened(self):
        from unittest import mock

        from backend import magic_paste as mp

        s = {"id": "x", "blocks": [{"id": "a"}], "reconstruction": {"version": mr.RECONSTRUCT_VERSION - 1}}
        with mock.patch.object(mp, "load", return_value=s), mock.patch.object(mp, "_lock"), \
             mock.patch.object(mp, "rebuild") as rb, mock.patch.object(mp, "save") as sv, \
             mock.patch.object(mp, "summary", return_value={}):
            mp.get_session("x")
            self.assertEqual((rb.call_count, sv.call_count), (1, 1))
            s["reconstruction"]["version"] = mr.RECONSTRUCT_VERSION
            mp.get_session("x")
            self.assertEqual(rb.call_count, 1)  # current: not rebuilt again


if __name__ == "__main__":
    unittest.main()


class StoryInsidePictures(unittest.TestCase):
    """Structure, not word lists (20 Dec): the owner's browser-translated
    capture ("Latest Updated Webtoon", "Best Challenge", "Related Products",
    "Other works by the author", "Fan cafe", "99,999+", "Dog reaction",
    "Episode 25 Free" were read as story)."""

    def load(self, name):
        d = _testenv.private_json(name)
        blocks, n = [], 0
        for item in d["blocks"]:
            for _ in range(item.get("images", 0)):
                n += 1
                blocks.append({"id": f"i{n}", "kind": "image"})
            if "images" not in item:
                n += 1
                blocks.append({"id": f"t{n}", "kind": item["kind"], "text": item["text"]})
        return d, blocks

    def test_english_capture_all_website_text_left_out(self):
        d, blocks = self.load("naver_webtoon_page_text_en.json")
        by = {b["id"]: b for b in blocks}
        out = mr.page_furniture([b["id"] for b in blocks], by, d["title"])
        texts = [b for b in blocks if b["kind"] != "image"]
        self.assertEqual([b["text"] for b in texts if b["id"] not in out], [])
        for example in ("Latest Updated Webtoon", "Best Challenge", "Related Products", "Other works by the author",
                        "Fan cafe", "99,999+", "Dog reaction", "Episode 25 Free"):
            self.assertTrue(any(b["text"] == example and b["id"] in out for b in texts), example)

    def test_story_ending_kept_and_user_keeps_respected(self):
        footer = ["Fan cafe", "Hello", "Alter Ego", "Best Challenge", "Baby Boy Brother", "Related Products",
                  "Cheongdam", "See more"]  # a long footer (8+ texts)
        blocks = [{"id": "i1", "kind": "image"}, {"id": "i2", "kind": "image"}, {"id": "i3", "kind": "image"},
                  {"id": "t0", "kind": "text", "text": "To be continued..."}] + \
                 [{"id": f"f{k}", "kind": "text", "text": t} for k, t in enumerate(footer)]
        by = {b["id"]: b for b in blocks}
        out = mr.page_furniture([b["id"] for b in blocks], by, "", kept={"f1"})
        self.assertNotIn("t0", out)       # a story ending is kept
        self.assertNotIn("f1", out)       # the owner's "keep" wins
        self.assertEqual(len(out), len(footer) - 1)

    def test_a_short_epilogue_after_the_pictures_is_kept(self):
        blocks = [{"id": "i1", "kind": "image"}, {"id": "i2", "kind": "image"}, {"id": "i3", "kind": "image"},
                  {"id": "t1", "kind": "text", "text": "And so the long night finally ended."},
                  {"id": "t2", "kind": "text", "text": "Next"}]
        by = {b["id"]: b for b in blocks}
        self.assertEqual(set(mr.page_furniture([b["id"] for b in blocks], by, "")), {"t2"})

    def test_text_between_pictures_switches_to_careful_rules(self):
        # Story text between pictures: the chapter is not pictures-only, so
        # the edges get only the careful word rules (a real line is kept).
        blocks = [{"id": "t0", "kind": "text", "text": "The night was cold when Mira woke up."},
                  {"id": "i1", "kind": "image"}, {"id": "t1", "kind": "text", "text": "She ran."},
                  {"id": "i2", "kind": "image"}, {"id": "i3", "kind": "image"}]
        by = {b["id"]: b for b in blocks}
        self.assertNotIn("t0", mr.page_furniture([b["id"] for b in blocks], by, ""))


class ReaderWebsiteLines(unittest.TestCase):
    """Manga Reader: website/app interface lines in OCR of a page screenshot."""

    def test_interface_lines_are_classified(self):
        from backend.content_filter import classify_line

        for line in ("Previous episode", "Next episode", "Latest Updated Webtoon", "Best Challenge", "Related Products",
                     "Other works by the author", "Fan cafe", "Dog reaction", "Episode 25 Free", "First volume free",
                     "#Fantasy #Apocalypse", "002. Ep.01 Start of Paid Service (1)", "40,027 views", "이전화", "다음화",
                     "목록", "베스트도전", "次の話", "上一章", "下一话", "See more related works"):
            self.assertEqual(classify_line(line)[0], "website_ui", line)

    def test_dialogue_is_kept(self):
        from backend.content_filter import classify_line

        for line in ("Next!", "Help", "Close the door!", "Previous", "I'll read the next chapter tomorrow.",
                     "We have no episode list here.", "Fan cafe? What's that?", "목록을 보여줘!", "次の話をしよう。",
                     "That was the best challenge of my life!", "...", "?!"):
            self.assertIsNone(classify_line(line)[0], line)


class ListedEpisodeTitle(unittest.TestCase):
    def test_numbered_episode_without_marker(self):
        r = parse_series("Lantern Keeper's Notebook - 000. Prologue: Naver Webtoon", None,
                         "https://comic.naver.com/webtoon/detail")
        self.assertEqual((r["series"], r["chapter_number"], r["chapter_title"]),
                         ("Lantern Keeper's Notebook", "0", "Prologue"))
