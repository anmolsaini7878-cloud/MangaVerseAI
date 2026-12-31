import { test } from "node:test";
import assert from "node:assert/strict";
import { around, nearby, pieces } from "./marks.ts";

test("marked words are cut out, the text itself never changes", () => {
  const t = "He kicked the bucket at dawn.";
  const p = pieces(t, [{ id: "a", quote: "kicked the bucket" }, { id: "b", quote: "bucket at" }, { id: "c", quote: "not here" }, { id: "d", quote: "" }]);
  assert.equal(p.map((x) => x.text).join(""), t);
  assert.deepEqual(p.find((x) => x.text === "bucket")?.marks, ["a", "b"]);
  assert.deepEqual(pieces("राजा आया", []), [{ text: "राजा आया", marks: [] }]);
});

test("context stays near the place and within its size", () => {
  const l = ["a", "b", "c", "d", "e", "f", "g"];
  assert.equal(around(l, 3), "a\nb\nc\nd\ne\nf");
  assert.equal(around(l, 0), "a\nb\nc");
  assert.equal(around(["x".repeat(50), "y", "z".repeat(50)], 1, 3, 2, 60), `${"x".repeat(50)}\ny`);
  assert.equal(around([], 0), "");
});

test("the box never leaves the window", () => {
  assert.deepEqual(nearby({ left: 100, top: 100, bottom: 120 }, { w: 200, h: 50 }, { w: 800, h: 600 }), { left: 100, top: 128 });
  assert.deepEqual(nearby({ left: 700, top: 560, bottom: 590 }, { w: 200, h: 50 }, { w: 800, h: 600 }), { left: 592, top: 502 });
  const r = nearby({ left: -20, top: 5, bottom: 595 }, { w: 300, h: 400 }, { w: 320, h: 600 });
  assert.ok(r.left >= 8 && r.top >= 8);
});
