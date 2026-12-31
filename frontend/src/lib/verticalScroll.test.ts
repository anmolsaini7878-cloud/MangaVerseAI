import test from "node:test";
import assert from "node:assert/strict";
import { pageAtLine, ScrollHold } from "./verticalScroll.ts";

const strip = (heights: number[], scrolled: number) => {
  let y = -scrolled;
  return heights.map((h, i) => { const b = { page: i + 1, top: y, bottom: y + h }; y += h + 16; return b; });
};

test("the page under the reading line is the page being read", () => {
  assert.equal(pageAtLine(strip([1000, 1000, 1000], 0), 270), 1);
  assert.equal(pageAtLine(strip([1000, 1000, 1000], 800), 270), 2);
  assert.equal(pageAtLine(strip([1000, 1000, 1000], 2032), 270), 3);
});

test("a very tall webtoon strip counts too (10 % of it was never visible at once)", () => {
  const boxes = strip([800, 14000, 900], 5000);
  assert.equal(pageAtLine(boxes, 270), 2);
});

test("above the first page and in a gap: a real page, never nothing", () => {
  assert.equal(pageAtLine(strip([1000, 1000], -400), 270), 1);
  assert.equal(pageAtLine([{ page: 1, top: -900, bottom: 100 }, { page: 2, top: 300, bottom: 900 }], 200), 1);
  assert.equal(pageAtLine([], 200), null);
});

test("the saved page is kept while pictures load, until the reader scrolls", () => {
  const h = new ScrollHold();
  assert.equal(h.allows(0), true);
  h.hold(50, 1000);
  assert.equal(h.allows(1100), false); // the scroll our own jump causes
  h.moved(2500);                       // a picture above loaded: put back
  assert.equal(h.allows(2600), false);
  assert.equal(h.page, 50);
  h.release();                         // the wheel
  assert.equal(h.allows(2610), true);
  assert.equal(h.page, null);
});

test("a scroll nobody announced (search in page, screen reader) is accepted after a quiet moment", () => {
  const h = new ScrollHold();
  h.hold(50, 1000);
  assert.equal(h.allows(1500), false);
  assert.equal(h.allows(2300), true);
  assert.equal(h.page, null);
});
