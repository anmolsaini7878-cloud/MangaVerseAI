import test from "node:test";
import assert from "node:assert/strict";
import { DEFAULT_LOOK, hasTitle, lookCss, pageCount, pageOf, percentAt, pictureWidth, placeAt, readLook, tocHere, withMarks, GAP, type BookChild } from "./bookView.ts";

const flat = (ns: BookChild[]): string => ns.map((n) => (typeof n === "string" ? n : n.t === "mark" ? `[${flat(n.c ?? [])}]` : flat(n.c ?? []))).join("");

test("a mark runs over formatting, line breaks and note numbers", () => {
  const nodes: BookChild[] = [{ t: "p", p: 0, c: ["The gate ", { t: "em", c: ["creaked"] }, "\n   and ", { t: "strong", c: ["groaned"] }, "."] }, { t: "p", p: 1, c: ["The gate creaked"] }];
  assert.equal(flat(withMarks(nodes, [{ id: "a", quote: "gate creaked and groaned", p: 0 }])), "The [gate ][creaked][\n   and ][groaned].The gate creaked");
  assert.equal(withMarks(nodes, [{ id: "a", quote: "not there", p: 0 }]), nodes);
});
test("marks over marks, and words outside the basic plane", () => {
  const out = withMarks([{ t: "p", p: 3, c: ["𠮟る人 abc def"] }], [{ id: "a", quote: "人 abc", p: 3 }, { id: "b", quote: "abc def", p: 3 }]);
  assert.equal(flat(out), "𠮟る[人 ][abc][ def]");
  const ms: string[][] = []; const walk = (ns: BookChild[]) => ns.forEach((n) => { if (typeof n !== "string") { if (n.m) ms.push(n.m); walk(n.c ?? []); } }); walk(out);
  assert.deepEqual(ms.map((m) => m.join("+")), ["a", "a+b", "b"]);
});
test("a paragraph in several pieces is one paragraph", () => {
  const nodes: BookChild[] = [{ t: "div", c: [{ t: "span", p: 0, c: ["one two"] }, { t: "img" }, { t: "span", p: 0, c: [" three"] }] }];
  assert.equal(flat(withMarks(nodes, [{ id: "a", quote: "two three", p: 0 }])), "one [two][ three]");
});
test("saved look: unknown values fall back one by one", () => {
  assert.deepEqual(readLook(null), DEFAULT_LOOK);
  assert.deepEqual(readLook("nonsense"), DEFAULT_LOOK);
  assert.deepEqual(readLook(`{"size":5000,"theme":"light","font":"evil;}","line":3}`), { ...DEFAULT_LOOK, size: 220, theme: "light" });
});
test("the book's own look needs no rule; each choice is one", () => {
  assert.equal(lookCss(DEFAULT_LOOK), "");
  assert.match(lookCss({ ...DEFAULT_LOOK, align: "justify" }), /text-align: justify/);
});
test("percent and place agree", () => {
  const s = [{ chars: 100, paragraph_count: 10 }, { chars: 300, paragraph_count: 30 }, { chars: 0, paragraph_count: 1 }];
  assert.equal(percentAt(s, 0, Array(10).fill("0123456789"), 0), 0);
  assert.equal(percentAt(s, 1, Array(30).fill("0123456789"), 10), 50);
  assert.equal(percentAt(s, 2, ["x"], 0), 100);
  assert.deepEqual(placeAt(s, 50), { chapter: 1, paragraph: 10 });
  assert.deepEqual(placeAt(s, 0), { chapter: 0, paragraph: 0 });
  assert.equal(placeAt(s, 100).chapter, 2);
});
test("pages of columns", () => {
  assert.equal(pageCount(3 * 600 + 2 * GAP, 600), 3);
  assert.equal(pageCount(600, 600), 1);
  assert.equal(pageOf(0, 600), 0);
  assert.equal(pageOf(600 + GAP, 600), 1);
  assert.equal(pageOf(600 + GAP - 0.5, 600), 1);
});
test("where the reader is in the contents", () => {
  const toc = [{ title: "a", depth: 0, chapter: 0 }, { title: "a.1", depth: 1, chapter: 0, id: "b-x" }, { title: "b", depth: 0, chapter: 2 }];
  assert.equal(tocHere(toc, 0, 0), 0);
  assert.equal(tocHere(toc, 1, 0), 1);
  assert.equal(tocHere(toc, 2, 5), 2);
  assert.equal(tocHere([], 0, 0), -1);
});
test("titles and picture sizes", () => {
  assert.ok(hasTitle([{ t: "div", c: [{ t: "h2", h: 1, c: ["x"] }] }]));
  assert.ok(!hasTitle([{ t: "p", p: 0, c: ["x"] }]));
  assert.equal(pictureWidth(700, 1), 800);
  assert.equal(pictureWidth(1100, 2), 2400);
  assert.equal(pictureWidth(5000, 3), 3200);
});
