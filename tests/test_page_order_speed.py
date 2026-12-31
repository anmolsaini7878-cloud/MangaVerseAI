"""The faster bubble flood fill (page_order._enclosure) gives exactly the
original results (13 Dec 2026). The original is kept here as the reference."""

from __future__ import annotations
import os as _os, sys as _sys; _sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__))); import _testenv  # noqa: E401,E402,F401

import random
import time
import unittest
from collections import deque

import numpy as np
from PIL import Image, ImageDraw

from backend import page_order


def reference_enclosure(light, box, limit):
    """The original implementation (before 13 Dec 2026), unchanged."""
    h, w = light.shape
    l, t, r, b = box
    m = light.copy()
    m[max(0, t):min(h, b), max(0, l):min(w, r)] = True
    sy, sx = min(h - 1, max(0, (t + b) // 2)), min(w - 1, max(0, (l + r) // 2))
    if not m[sy, sx]:
        return False, 0.0
    seen = np.zeros_like(m)
    q = deque([(sy, sx)])
    seen[sy, sx] = True
    n = 0
    y0, y1, x0, x1 = sy, sy, sx, sx
    while q:
        y, x = q.popleft()
        n += 1
        if n > limit:
            return False, 0.0
        if y in (0, h - 1) or x in (0, w - 1):
            return False, 0.0
        y0, y1, x0, x1 = min(y0, y), max(y1, y), min(x0, x), max(x1, x)
        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            ny, nx = y + dy, x + dx
            if m[ny, nx] and not seen[ny, nx]:
                seen[ny, nx] = True
                q.append((ny, nx))
    bbox = (y1 - y0 + 1) * (x1 - x0 + 1)
    return True, n / max(1, bbox)


def bubble_page(seed: int) -> np.ndarray:
    rnd = random.Random(seed)
    im = Image.new("L", (300, 420), 255)
    g = ImageDraw.Draw(im)
    for _ in range(rnd.randint(1, 4)):
        x, y = rnd.randint(5, 220), rnd.randint(5, 330)
        g.rectangle([x, y, x + rnd.randint(30, 80), y + rnd.randint(30, 80)], outline=0, width=2)
    for _ in range(rnd.randint(2, 6)):
        x, y = rnd.randint(0, 250), rnd.randint(0, 370)
        g.ellipse([x, y, x + rnd.randint(20, 90), y + rnd.randint(15, 60)], outline=0, width=rnd.choice([1, 2, 3]))
    for _ in range(rnd.randint(0, 40)):
        x, y = rnd.randint(0, 299), rnd.randint(0, 419)
        g.line([x, y, x + rnd.randint(-30, 30), y + rnd.randint(-30, 30)], fill=0, width=1)
    return np.array(im) > 128


class SameResultsAsOriginal(unittest.TestCase):
    def test_random_grids_boxes_and_limits(self):
        rnd = random.Random(7)
        checked = 0
        for seed in range(250):
            light = bubble_page(seed) if seed % 2 else (np.random.default_rng(seed).random((60, 80)) > rnd.choice([0.2, 0.35, 0.5]))
            h, w = light.shape
            for _ in range(8):
                l, t = rnd.randint(-5, w), rnd.randint(-5, h)
                box = (l, t, l + rnd.randint(0, 40), t + rnd.randint(0, 30))
                limit = rnd.choice([0, 1, 5, 50, 500, 5000, h * w])
                self.assertEqual(page_order._enclosure(light, box, limit), reference_enclosure(light, box, limit),
                                 f"seed {seed} box {box} limit {limit}")
                checked += 1
        self.assertEqual(checked, 2000)

    def test_edges_and_enclosed_shapes(self):
        light = np.ones((50, 50), dtype=bool)
        light[10, 10:40] = light[39, 10:40] = light[10:40, 10] = light[10:40, 39] = False  # a closed box
        for box, limit in [((20, 20, 25, 25), 10_000), ((20, 20, 25, 25), 100), ((0, 0, 3, 3), 10_000),
                           ((45, 45, 60, 60), 10_000), ((10, 10, 11, 11), 10_000)]:
            self.assertEqual(page_order._enclosure(light, box, limit), reference_enclosure(light, box, limit), box)
        self.assertEqual(page_order._enclosure(light, (20, 20, 25, 25), 10_000)[0], True)
        self.assertEqual(page_order._enclosure(light, (2, 2, 4, 4), 10_000)[0], False, "open area reaches the edge")

    def test_faster(self):
        light = bubble_page(3)
        box, limit = (140, 200, 150, 210), 300 * 420
        t = time.perf_counter()
        for _ in range(5):
            reference_enclosure(light, box, limit)
        old = time.perf_counter() - t
        t = time.perf_counter()
        for _ in range(5):
            page_order._enclosure(light, box, limit)
        new = time.perf_counter() - t
        self.assertLess(new, old, f"new {new:.3f}s vs original {old:.3f}s")


if __name__ == "__main__":
    unittest.main()
