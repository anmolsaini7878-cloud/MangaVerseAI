import { test } from "node:test";
import assert from "node:assert/strict";
import { mergeWarnings, warningNote } from "./narrationWarnings.ts";

test("warnings are merged in order, without repeats or blanks", () => {
  assert.deepEqual(mergeWarnings(["a", "b"], null, ["b", " ", "c", 3 as unknown as string]), ["a", "b", "c"]);
  assert.deepEqual(mergeWarnings(undefined), []);
});

test("a page note names the count and the first warning", () => {
  assert.equal(warningNote(3, []), null);
  assert.equal(warningNote(3, ["Line 6: the source names 王太太"]), "Page 3: ⚠ 1 check - Line 6: the source names 王太太");
  assert.match(warningNote(1, ["x".repeat(300), "y"]) ?? "", /^Page 1: ⚠ 2 checks - x{157}\.\.\.$/);
});
