import { test } from "node:test";
import assert from "node:assert/strict";
import { alignPage, clampPage, keyAction, stepFor, swipeAction, toRegion, turnedTo } from "./readerNav.ts";

test("double mode steps by two pages", () => {
  assert.equal(stepFor("double"), 2);
  assert.equal(stepFor("single"), 1);
  assert.equal(stepFor("vertical"), 1);
});

test("arrow keys follow reading direction", () => {
  assert.equal(keyAction("ArrowRight", "ltr"), "next");
  assert.equal(keyAction("ArrowLeft", "ltr"), "prev");
  assert.equal(keyAction("ArrowLeft", "rtl"), "next");
  assert.equal(keyAction("ArrowRight", "rtl"), "prev");
  assert.equal(keyAction(" ", "rtl"), "next");
  assert.equal(keyAction("x", "ltr"), null);
});

test("swipe respects direction and ignores scrolling", () => {
  assert.equal(swipeAction(-120, 10, "ltr"), "next");
  assert.equal(swipeAction(120, 10, "ltr"), "prev");
  assert.equal(swipeAction(120, 10, "rtl"), "next");
  assert.equal(swipeAction(-30, 0, "ltr"), null); // too short
  assert.equal(swipeAction(-80, 200, "ltr"), null); // vertical scroll
});

test("clampPage keeps spreads aligned", () => {
  assert.equal(clampPage(0, 10), 1);
  assert.equal(clampPage(99, 10), 10);
  assert.equal(clampPage(4, 10, "double"), 3);
  assert.equal(clampPage(5, 10, "double"), 5);
});

test("toRegion normalizes a drag in any direction and rejects taps", () => {
  const box = { left: 100, top: 50, width: 400, height: 600 };
  assert.deepEqual(toRegion({ x: 300, y: 350 }, { x: 100, y: 50 }, box), { x: 0, y: 0, w: 0.5, h: 0.5 });
  assert.deepEqual(toRegion({ x: 0, y: 0 }, { x: 900, y: 900 }, box), { x: 0, y: 0, w: 1, h: 1 });
  assert.equal(toRegion({ x: 200, y: 200 }, { x: 202, y: 203 }, box), null);
});

test("two pages and back: the page that was read stays the place", () => {
  const pair = alignPage(2, 8, "double", null);
  assert.deepEqual(pair, { page: 1, from: 2 });
  assert.deepEqual(alignPage(pair.page, 8, "double", pair.from), pair); // the number of pages arrives later
  assert.deepEqual(alignPage(pair.page, 8, "single", pair.from), { page: 2, from: null }); // was 1 until 31 Dec
  assert.deepEqual(alignPage(pair.page, 8, "vertical", pair.from), { page: 2, from: null });
  assert.deepEqual(alignPage(3, 8, "single", 2), { page: 3, from: null }, "pages were turned in between");
  assert.deepEqual(alignPage(3, 8, "double", null), { page: 3, from: null });
  assert.deepEqual(alignPage(3, 8, "single", null), { page: 3, from: null });
});

test("narration goes on: a pair stays whole, a single page turns", () => {
  assert.equal(turnedTo(1, 2, 8, "double"), 1);
  assert.equal(turnedTo(1, 3, 8, "double"), 3);
  assert.equal(turnedTo(2, 3, 8, "double"), 3); // from one page: pairs start on odd pages
  assert.equal(turnedTo(3, 4, 8, "double"), 3);
  assert.equal(turnedTo(3, 4, 8, "single"), 4);
  assert.equal(turnedTo(7, 9, 8, "vertical"), 8);
});
