"""Panel cutting on real-scan features (2026-12-14 audit, R1/R2).

Measured on a real Japanese raw: gutters ~8 lines wide at analysis size were
interrupted by 1-2 noisy lines, a column gutter was only ~5 px wide, and
line-art panels (little filled area) or bleed panels were discarded, so the
page fell back to one panel and 「オレもさ」 was read out of order. Each
feature is rebuilt here synthetically. The owner's real page is used only if
it is present on this machine (it is private and never copied into tests).
"""
from __future__ import annotations

import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import random
import unittest
from pathlib import Path

from PIL import Image, ImageDraw

from backend import page_order

W, H = 1200, 1700


def grid(gutter=40, noise_rows=0, fill="white", frame=5, bleed=False, seed=3):
    """2x2 panels; ``noise_rows`` lines of speckle across the middle of each
    gutter (scan noise); ``bleed``: the top-left panel runs off the page."""
    rnd = random.Random(seed)
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    m, cw, ch = 30, (W - 60 - gutter) // 2, (H - 60 - gutter) // 2
    cells = [(m, m, m + cw, m + ch), (m + cw + gutter, m, W - m, m + ch),
             (m, m + ch + gutter, m + cw, H - m), (m + cw + gutter, m + ch + gutter, W - m, H - m)]
    if bleed:
        cells[0] = (0, 0, m + cw, m + ch)
    for c in cells:
        d.rectangle(c, outline="black", width=frame, fill=fill)
        for _ in range(25):  # sparse line art only: little filled area
            x, y = rnd.randrange(c[0] + 20, c[2] - 20), rnd.randrange(c[1] + 20, c[3] - 20)
            d.line((x, y, min(c[2] - 20, x + 60), min(c[3] - 20, y + 40)), fill="black", width=2)
    for k in range(noise_rows):
        y = m + ch + gutter // 2 + k
        for x in range(0, W, 3):
            if rnd.random() < 0.25:
                d.point((x, y), fill=(90, 90, 90))
        x = m + cw + gutter // 2 + k
        for y in range(0, H, 3):
            if rnd.random() < 0.25:
                d.point((x, y), fill=(90, 90, 90))
    return im, cells


def centre_order(found, cells):
    """Index of the drawn cell each found panel matches, in found order."""
    out = []
    for p in found:
        cx, cy = (p[0] + p[2]) / 2, (p[1] + p[3]) / 2
        out.append(next((i for i, c in enumerate(cells) if c[0] <= cx <= c[2] and c[1] <= cy <= c[3]), None))
    return out


class Gutters(unittest.TestCase):
    def test_clean_line_art_grid_gives_four_panels_in_reading_order(self):
        im, cells = grid()
        self.assertEqual(centre_order(page_order.panels(im, False), cells), [0, 1, 2, 3])
        self.assertEqual(centre_order(page_order.panels(im, True), cells), [1, 0, 3, 2])

    def test_noisy_gutter_lines_do_not_hide_the_gutter(self):
        im, cells = grid(gutter=24, noise_rows=2)
        self.assertEqual(centre_order(page_order.panels(im, True), cells), [1, 0, 3, 2])

    def test_thin_column_gutter_is_found(self):
        im, cells = grid(gutter=6)  # ~3 lines at analysis width, under the old 4-line minimum
        self.assertEqual(centre_order(page_order.panels(im, True), cells), [1, 0, 3, 2])

    def test_bleed_panel_is_kept(self):
        im, cells = grid(bleed=True)
        self.assertEqual(centre_order(page_order.panels(im, True), cells), [1, 0, 3, 2])

    def test_noise_inside_a_panel_is_not_a_gutter(self):
        # a panel with a broken horizontal band of speckle and blank space but a frame all round stays whole
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        d.rectangle((30, 30, W - 30, H - 30), outline="black", width=5)
        d.ellipse((300, 300, 900, 700), fill=(60, 60, 60))
        self.assertEqual(len(page_order.panels(im, False)), 1)

    def test_text_page_is_not_cut_into_panels(self):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        for i in range(30):
            d.text((100, 100 + i * 48), "A line of novel text that runs across the page " * 2, fill="black")
        self.assertEqual(page_order.panels(im, False), [(0, 0, W, H)])


class TallPanelDialogueOrder(unittest.TestCase):
    """The real page-7 layout: a tall right panel (two speakers), two stacked
    left panels, a wide bottom panel; right-to-left."""

    def page(self):
        im = Image.new("RGB", (W, H), "white")
        d = ImageDraw.Draw(im)
        right, tl, ml, bottom = (640, 30, 1170, 900), (30, 30, 630, 440), (30, 450, 630, 900), (30, 920, 1170, 1670)
        for c in (right, tl, ml, bottom):
            d.rectangle(c, outline="black", width=5)
            for k in range(6):
                d.line((c[0] + 30, c[1] + 40 + k * 30, c[0] + 200, c[1] + 60 + k * 30), fill="black", width=2)
        boxes = [  # (text, box) in a deliberately scrambled list order
            ("じゃあ僕の勝ちだ", (300, 600, 360, 800)),       # middle-left
            ("きのうの朝から", (1050, 60, 1110, 400)),          # right, top
            ("2時間しか寝てない！", (1000, 1000, 1080, 1400)),  # bottom
            ("3時間しか寝てねぇ", (100, 100, 160, 380)),        # top-left, left bubble
            ("オレもさ", (700, 450, 760, 640)),                 # right, lower (second speaker)
            ("教授の実験の手伝いでさ", (420, 60, 480, 400)),    # top-left, right bubble
        ]
        return im, [{"l": b[0], "t": b[1], "r": b[2], "b": b[3], "text": t, "vertical": True} for t, b in boxes]

    def test_second_speaker_in_the_tall_panel_is_read_before_the_left_panels(self):
        im, boxes = self.page()
        out = page_order.analyze(im, boxes, rtl=True)
        self.assertEqual(out["method"], "panels")
        self.assertEqual([b["text"] for b in out["blocks"]],
                         ["きのうの朝から", "オレもさ", "教授の実験の手伝いでさ", "3時間しか寝てねぇ", "じゃあ僕の勝ちだ",
                          "2時間しか寝てない！"])


def lined(tilt=0, post=False):
    """A real page's shape (28 Dec): on top two panels with ONE drawn line and no
    gutter between them; in the middle a light panel whose border a caption
    crosses; below, one wide panel. ``post``: a door post instead of the line."""
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    rows = [(30, 30, W - 30, 540), (30, 580, W - 30, 1000), (30, 1040, W - 30, H - 30)]
    for r in rows:
        d.rectangle(r, outline="black", width=5)
    d.line((600, 130 if post else 30, 600 + tilt, 540), fill="black", width=5)
    for a, b in ((60, 200), (900, 1100)):
        d.rectangle((a, 300, b, 500), fill=(120, 120, 120))
    d.rectangle((60, 1300, 900, 1600), fill=(120, 120, 120))
    d.rectangle((60, 640, 330, 1012), fill="white", outline="black", width=4)
    return im


class SharedLine(unittest.TestCase):
    def test_two_panels_with_one_line_between_them_are_two(self):
        for tilt in (0, 3):
            p = page_order.panels(lined(tilt), rtl=True)
            self.assertEqual(len(p), 4, p)
            self.assertGreater(p[0][0], 500)  # the right one first
            self.assertLess(p[1][2], 700)
        self.assertLess(page_order.panels(lined(), rtl=False)[0][2], 700)

    def test_a_line_that_does_not_reach_the_border_is_artwork(self):
        self.assertEqual(len(page_order.panels(lined(post=True), rtl=True)), 3)

    def test_the_words_follow_the_panels(self):
        def b(t, x, y):
            return {"l": x, "t": y, "r": x + 120, "b": y + 160, "text": t}
        said = [b("right 1", 1000, 60), b("left 1", 440, 60), b("right 2", 640, 330), b("left 2", 230, 330),
                b("caption", 100, 700), b("end", 950, 1100)]
        got = page_order.analyze(lined(), said, rtl=True)
        self.assertEqual([x["text"] for x in got["blocks"]], ["right 1", "right 2", "left 1", "left 2", "caption", "end"])


REAL = Path(_testenv.OWNER_ROOT) / "data/manga/a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1a1/pages"


@unittest.skipUnless((REAL / "page-0007.jpg").is_file(), "owner's real Japanese raw not on this machine")
class OwnersRealPages(unittest.TestCase):
    """Read-only: the owner's local page; nothing is written."""

    def test_page7_tall_right_panel_then_left_column_then_bottom(self):
        with Image.open(REAL / "page-0007.jpg") as im:
            found = page_order.panels(im.convert("RGB"), True)
        self.assertEqual(len(found), 4)
        right, tl, ml, bottom = found
        self.assertGreater(right[0], tl[2] - 20, "tall right panel first")
        self.assertLess(tl[1], ml[1], "then top-left, then middle-left")
        self.assertGreater(bottom[1], ml[3] - 20, "bottom panel last")

    def test_page9_three_rows(self):
        with Image.open(REAL / "page-0009.jpg") as im:
            p = page_order.panels(im.convert("RGB"), True)
        rows = sorted({round(x[1] / im.height, 1) for x in p})
        self.assertEqual(len(rows), 3, p)
        # Seen on the page: two, one and three panels, parted by drawn lines
        # (until 28 Dec every row counted as one panel).
        self.assertEqual([sum(round(x[1] / im.height, 1) == r for x in p) for r in rows], [2, 1, 3])


if __name__ == "__main__":
    unittest.main()
