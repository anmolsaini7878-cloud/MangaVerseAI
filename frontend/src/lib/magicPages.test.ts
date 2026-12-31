import { test } from "node:test";
import assert from "node:assert/strict";
import { firstPictureEarly, nextPictureToPrepare, nextSpokenText, notSpokenSummary, pageOf, pageStarts, pageUnits, pictureGroupFor, pictureWidth } from "./magicPages.ts";

test("not-read-aloud summary counts each reason separately", () => {
  const s = notSpokenSummary([{ why: "Korean text was read, needs translation" }, { why: "no text found" },
    { why: "Korean text was read, needs translation" }]);
  assert.equal(s, "2 × Korean text was read, needs translation; 1 × no text found");
});

const U = (spec: string) => spec.split(" ").map((k, i) => ({ id: `u${i}`, kind: k === "I" ? "image" : k === "M" ? "image_ref" : "text" }));

test("pages: one per picture (missing ones keep their place); leading text is page 1", () => {
  const u = U("T I T T I M T");
  assert.deepEqual(pageStarts(u), [0, 4, 5]);
  assert.deepEqual([0, 1, 2, 3, 4, 5, 6].map((i) => pageOf(pageStarts(u), i)), [0, 0, 0, 0, 1, 2, 2]);
});

test("page view: the pages together are the whole chapter, in order, nothing twice, no empty page", () => {
  for (const spec of ["T I I I", "I I I", "T T T", "T", "I", "M", "T I T T I M T", "M I T", "I T T T", "T T M M I I T",
    `T ${"I ".repeat(19).trim()}`, "I ".repeat(400).trim(), "I T ".repeat(300).trim()]) {
    const u = U(spec);
    const starts = pageStarts(u);
    const pages = starts.map((_, p) => pageUnits(u, starts, p));
    assert.deepEqual(pages.flat(), u, spec);
    assert.ok(pages.every((p) => p.length > 0), `no empty page: ${spec}`);
    if (u.some((x) => x.kind !== "text")) {
      assert.ok(pages.every((p) => p.filter((x) => x.kind !== "text").length === 1), `one picture (or its kept place) on every page: ${spec}`);
    }
    u.forEach((x, i) => assert.ok(pages[pageOf(starts, i)].includes(x), "the part being read is on the page shown"));
  }
});

test("page view: a heading before the first picture does not hide that picture", () => {
  const u = U("T I I");
  assert.deepEqual(pageUnits(u, pageStarts(u), 0).map((x) => x.kind), ["text", "image"]);
});

test("picture groups: at most 8, none without AI", () => {
  assert.equal(pictureGroupFor(true, 8), 8);
  assert.equal(pictureGroupFor(true, 3), 3);
  assert.equal(pictureGroupFor(true, 20), 8, "never more than 8");
  assert.equal(pictureGroupFor(true, 0), 1);
  assert.equal(pictureGroupFor(false, 8), 1, "no AI: no request to share");
});

test("pages: a chapter without pictures is one page; a chapter starting with a picture starts there", () => {
  assert.deepEqual(pageStarts(U("T T T")), [0]);
  assert.deepEqual(pageStarts(U("I T I")), [0, 2]);
});

test("background preparation: in order, current picture first, at most `ahead` beyond it", () => {
  const u = U("T I T I I I I");
  const req = new Set<string>();
  const order: string[] = [];
  for (;;) {
    const n = nextPictureToPrepare(u, 0, req, 2);
    if (n === "wait" || n === "done") { order.push(n); break; }
    order.push(n); req.add(n);
  }
  assert.deepEqual(order, ["u1", "u3", "u4", "wait"], "3 pictures (current + 2 ahead), then waits");
  // reading moves on: the window moves with it
  assert.equal(nextPictureToPrepare(u, 3, req, 2), "u5");
  req.add("u5"); req.add("u6");
  assert.equal(nextPictureToPrepare(u, 4, req, 2), "done");
});

test("background preparation: missing pictures and text are never requested", () => {
  assert.equal(nextPictureToPrepare(U("M T M"), 0, new Set(), 2), "done");
});

test("pictures fit the screen like the Manga Reader's single page, keep their shape, zoom", () => {
  const fit = { maxH: "max(360px, calc(100vh - 120px - 1.5rem))", zoom: 1 };
  // 900x1280 page: limited by column, own width, and screen height x its shape.
  assert.equal(pictureWidth(900, 1280, false, fit), "calc(min(100%, 900px, max(360px, calc(100vh - 120px - 1.5rem)) * 0.7031) * 1)");
  assert.equal(pictureWidth(900, 1280, false, { ...fit, zoom: 2 }), "calc(min(100%, 900px, max(360px, calc(100vh - 120px - 1.5rem)) * 0.7031) * 2)");
  // Webtoon strip: full column width (as the Manga Reader's vertical mode).
  assert.equal(pictureWidth(800, 9000, true, fit), "calc(100% * 1)");
  // Unknown size: fit the column and the height budget.
  assert.equal(pictureWidth(null, null, false, fit), "calc(min(100%, max(360px, calc(100vh - 120px - 1.5rem))) * 1)");
});

test("voice ahead: the text right after the one being read is prepared, in reading order", () => {
  const u = U("T I T T");
  const said: Record<string, string | null | undefined> = { u0: "a", u1: "picture one", u2: "b", u3: "c" };
  assert.deepEqual(nextSpokenText(u, 0, (x) => said[x.id]), { id: "u1", text: "picture one" });
  assert.deepEqual(nextSpokenText(u, 1, (x) => said[x.id]), { id: "u2", text: "b" });
  assert.equal(nextSpokenText(u, 3, (x) => said[x.id]), null); // end of the chapter
});

test("voice ahead: a picture still being read is waited for, never skipped or guessed past", () => {
  const u = U("T I T");
  const r = nextSpokenText(u, 0, (x) => (x.id === "u1" ? undefined : "text"));
  assert.deepEqual(r, { wait: "u1" }); // not u2: that would prepare the wrong text first
});

test("voice ahead: silent units and missing pictures are passed over; a stop point is not", () => {
  const u = U("T M I T T");
  assert.deepEqual(nextSpokenText(u, 0, (x) => (x.id === "u2" ? null : x.id === "u3" ? "  " : "next")), { id: "u4", text: "next" });
  // untranslated text where reading will stop (translation failed): nothing beyond it
  assert.deepEqual(nextSpokenText(U("T T T"), 0, (x) => (x.id === "u1" ? undefined : "later")), { wait: "u1" });
});

test("first picture is asked for during the text step only when no text comes before it (20 Dec)", () => {
  assert.equal(firstPictureEarly(U("I I T"), 0), true);   // webtoon: pictures first, text after
  assert.equal(firstPictureEarly(U("I I T"), 1), true);
  assert.equal(firstPictureEarly(U("T I I"), 1), false);  // a heading/text before it: its context comes first
  assert.equal(firstPictureEarly(U("I T I"), 2), false);
  assert.equal(firstPictureEarly(U("T I"), 0), false);    // not a picture
  assert.equal(firstPictureEarly(U("M I"), 0), false);    // a missing picture is never requested
});
