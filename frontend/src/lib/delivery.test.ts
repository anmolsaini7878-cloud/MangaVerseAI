import { test } from "node:test";
import assert from "node:assert/strict";
import { planDelivery, speakerPitchOffset, type ScriptPart } from "./delivery.ts";

const base = { baseRate: 1, basePitch: 1, baseVolume: 1, pitchSupported: true };
const parts: ScriptPart[] = [
  { speaker: null, text: "The door creaks open...", tone: "tense" },
  { speaker: "Kael", text: "Who's there?", kind: "dialogue", tone: "fearful" },
  { speaker: "Mira", text: "It's only me.", kind: "dialogue", tone: "gentle" },
  { speaker: "Mira", text: "Come on.", kind: "dialogue" },
];

test("words are never changed; empty parts dropped", () => {
  const steps = planDelivery([...parts, { speaker: null, text: "  " }], base);
  assert.deepEqual(steps.map((s) => s.text), parts.map((p) => p.text));
});

test("first part has no pause; speaker switches pause longer than same-speaker", () => {
  const s = planDelivery(parts, base);
  assert.equal(s[0].pauseMs, 0);
  assert.ok(s[1].pauseMs > s[3].pauseMs, "narration->dialogue after trailing off is longer");
  assert.ok(s[2].pauseMs > s[3].pauseMs, "speaker switch longer than same speaker");
});

test("dialogue speakers are distinguishable by pitch; narrator is base pitch * tone", () => {
  const s = planDelivery(parts, base);
  assert.notEqual(s[1].pitch, s[2].pitch);
  assert.equal(speakerPitchOffset(null), 0);
  assert.equal(speakerPitchOffset("Kael"), speakerPitchOffset(" kael ")); // stable
});

test("no pitch changes when the engine does not support pitch (Mithi)", () => {
  const s = planDelivery(parts, { ...base, pitchSupported: false });
  assert.ok(s.every((x) => x.pitch === 1));
});

test("tones shade delivery and values stay in safe ranges", () => {
  const sad = planDelivery([{ speaker: null, text: "x", tone: "sad" }], base)[0];
  const exc = planDelivery([{ speaker: null, text: "x", tone: "excited" }], base)[0];
  const wsp = planDelivery([{ speaker: "A", text: "x", tone: "whisper" }], base)[0];
  assert.ok(sad.rate < 1 && exc.rate > 1 && wsp.volume < 0.7);
  const extreme = planDelivery([{ speaker: null, text: "x", tone: "excited" }], { ...base, baseRate: 4, baseVolume: 2 })[0];
  assert.ok(extreme.rate <= 2 && extreme.volume <= 1);
  assert.equal(planDelivery([{ speaker: null, text: "x", tone: "bogus" }], base)[0].tone, "neutral");
});

test("story style changes overall pace only", () => {
  const horror = planDelivery([{ speaker: null, text: "x" }], { ...base, style: "horror" })[0];
  const action = planDelivery([{ speaker: null, text: "x" }], { ...base, style: "action" })[0];
  assert.ok(horror.rate < 1 && action.rate > 1);
  assert.equal(horror.text, "x");
});
