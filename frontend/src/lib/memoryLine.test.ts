import { test } from "node:test";
import assert from "node:assert/strict";
import { memoryLine } from "./memoryLine.ts";

test("a relationship is told in words, never as raw data", () => {
  assert.equal(memoryLine({ a: "Mira", b: "Kael", relation: "sister and brother", pages: [1, 3], certainty: "confirmed" }), "Mira & Kael — sister and brother (p.1, 3)");
  assert.equal(memoryLine({ a: "Mira", b: "", relation: "keeps the gate", pages: [2] }), "Mira — keeps the gate (p.2)");
});

test("the other kinds of line keep their form", () => {
  assert.equal(memoryLine({ name: "Mira", description: "keeps the gate", pages: [1] }), "Mira — keeps the gate (p.1)");
  assert.equal(memoryLine({ name: "Bell", text: "rings by itself", pages: [4] }), "Bell — rings by itself (p.4)");
  assert.equal(memoryLine({ text: "The bell rings.", page: 5 }), "The bell rings. (p.5)");
});

test("a line with missing or odd fields never shows braces", () => {
  for (const it of [{}, { pages: [2] }, { name: 5 as unknown as string, certainty: "uncertain" }]) assert.doesNotMatch(memoryLine(it), /[{}"]/);
});
