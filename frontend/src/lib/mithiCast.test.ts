import { test } from "node:test";
import assert from "node:assert/strict";
import { castParts, speakersIn, MITHI_VOICE_IDS } from "./mithiCast.ts";
import type { ScriptPart } from "./delivery.ts";

const page: ScriptPart[] = [
  { speaker: null, text: "The wind was cold.", kind: "narration" },
  { speaker: "Kael", text: "We leave at dawn.", kind: "dialogue" },
  { speaker: "Mira", text: "And if they get there first?", kind: "dialogue" },
  { speaker: "kael ", text: "Then we run.", kind: "dialogue" },
  { speaker: null, text: "BOOM", kind: "sfx" },
  { speaker: "Mira", text: "   ", kind: "dialogue" },
];

test("narration and sfx keep the narrator voice; empty parts dropped", () => {
  const c = castParts(page, "charvi");
  assert.equal(c.length, 5);
  assert.equal(c[0].voice, "charvi");
  assert.equal(c[4].voice, "charvi");
  assert.equal(c[4].speaker, null);
});

test("each character gets one consistent voice, distinct from narrator and each other", () => {
  const c = castParts(page, "charvi");
  assert.equal(c[1].voice, c[3].voice); // "Kael" and "kael " are the same person
  assert.notEqual(c[1].voice, c[2].voice);
  assert.notEqual(c[1].voice, "charvi");
  assert.notEqual(c[2].voice, "charvi");
  assert.ok(MITHI_VOICE_IDS.includes(c[1].voice as never));
});

test("automatic voices are stable across pages", () => {
  const a = castParts(page, "charvi")[1].voice;
  const b = castParts([{ speaker: "Kael", text: "Again.", kind: "dialogue" }], "charvi")[0].voice;
  assert.equal(a, b);
});

test("user choices win; invalid choices are ignored", () => {
  const c = castParts(page, "charvi", { KAEL: "satvik", Mira: "not-a-voice" });
  assert.equal(c[1].voice, "satvik");
  assert.notEqual(c[2].voice, "satvik");
  assert.notEqual(c[2].voice, "charvi");
  assert.equal(castParts(page, "bogus")[0].voice, "charvi");
});

test("more characters than voices still works (voices may repeat only then)", () => {
  const many = Array.from({ length: 12 }, (_, i) => ({ speaker: `P${i}`, text: "Hi.", kind: "dialogue" as const }));
  const c = castParts(many, "charvi");
  assert.equal(c.length, 12);
  assert.equal(new Set(c.slice(0, 9).map((l) => l.voice)).size, 9);
});

test("speakersIn lists characters once, in order", () => {
  assert.deepEqual(speakersIn(page), ["Kael", "Mira"]);
});
