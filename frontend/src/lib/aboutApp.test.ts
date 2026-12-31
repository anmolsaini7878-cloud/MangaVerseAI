import { test } from "node:test";
import assert from "node:assert/strict";
import { ALTERNATIVE_NOTE, LIMITS, OCR_NOTE, RECOMMENDED, aboutSeen, rememberAboutSeen, troubleNow, welcomeMayOpen } from "./aboutApp.ts";
import { APP_LANGUAGES } from "./languages.ts";
import { FEATURES } from "./aboutApp.ts";

test("remembered once closed; without storage it is simply shown again", () => {
  const m = new Map<string, string>();
  const store = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
  assert.equal(aboutSeen(store), false); rememberAboutSeen(store); assert.equal(aboutSeen(store), true);
  assert.equal(aboutSeen(null), false); rememberAboutSeen(null);
  const broken = { getItem() { throw new Error("off"); }, setItem() { throw new Error("off"); } };
  rememberAboutSeen(broken); assert.equal(aboutSeen(broken), false);
});
test("opens by itself only once, never over a book or a voice", () => {
  assert.ok(welcomeMayOpen({ seen: false, reading: false, voice: "idle" }));
  for (const o of [{ seen: true, reading: false, voice: "idle" }, { seen: false, reading: true, voice: "idle" }, ...["playing", "loading", "paused"].map((voice) => ({ seen: false, reading: false, voice }))]) assert.ok(!welcomeMayOpen(o));
});
test("limits are kept apart, and only what the app has is named", () => {
  assert.deepEqual(LIMITS.map((g) => g.id), ["google", "app", "device"]);
  assert.ok(!/misread|fault/i.test(JSON.stringify(LIMITS[0])));
  assert.equal(RECOMMENDED.id, "gemini-3.6-flash");
  assert.match(ALTERNATIVE_NOTE, /not compared/);
  assert.equal(APP_LANGUAGES.length, 6); assert.match(FEATURES[2].text, /Hindi and English first; also Japanese, Mandarin, Spanish and Korean/);
});
test("the OCR note promises nothing it cannot keep, the same in both languages", () => {
  assert.equal(OCR_NOTE.en.text.length, OCR_NOTE.hi.text.length);
  assert.match(OCR_NOTE.en.text[0], /cannot guarantee 100% accuracy/); assert.match(OCR_NOTE.hi.text[0], /100% सही परिणाम की गारंटी नहीं/);
  assert.match(OCR_NOTE.en.text[2], /do our best/);
  assert.ok(!/OCR/.test(LIMITS[1].items[0].text.replace("About OCR, see the note below.", "")), "said once");
});
test("a model's trouble is said only while there is one", () => {
  assert.equal(troubleNow(undefined), ""); assert.equal(troubleNow({ state: "ok" }), "");
  assert.match(troubleNow({ state: "overloaded", reason: "busy" }), /Temporarily/); assert.match(troubleNow({ state: "exhausted" }), /limit/i);
  assert.match(troubleNow({ state: "blocked", reason: "invalid_key" }), /key was refused/); assert.match(troubleNow({ state: "overloaded", reason: "network" }), /reached/);
});
