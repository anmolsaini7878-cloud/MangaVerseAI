import { test } from "node:test";
import assert from "node:assert/strict";
import { paragraphScript } from "./bookScript.ts";

test("narration and dialogue are separated without changing a word", () => {
  const p = "“Brother,” Fang Zhong said, “the elder is waiting.” He bowed.";
  const s = paragraphScript(p);
  assert.deepEqual(s.map((x) => x.kind), ["dialogue", "narration", "dialogue", "narration"]);
  assert.equal(s.map((x) => x.text).join(" ").replace(/\s+/g, " "), p.replace(/\s+/g, " "));
  assert.ok(s.every((x) => x.speaker === null), "no speaker is invented");
});

test("Japanese brackets, plain text and an unclosed quote", () => {
  assert.deepEqual(paragraphScript("「行くぞ」と彼は言った。").map((x) => x.kind), ["dialogue", "narration"]);
  assert.deepEqual(paragraphScript("Just narration.").map((x) => x.kind), ["narration"]);
  assert.deepEqual(paragraphScript("He said “wait and left.").map((x) => x.kind), ["narration"]);
});
