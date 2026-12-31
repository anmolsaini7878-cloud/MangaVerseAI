import { test } from "node:test";
import assert from "node:assert/strict";
import { lastAnswerText, modelState, originText, seconds } from "./modelStatus.ts";
import { readAutoAdvance, writeAutoAdvance } from "./autoAdvance.ts";
import { readerRules } from "./readerDefaults.ts";

test("a passing problem never hides an earlier verification, and never makes one", () => {
  const busy = { state: "overloaded" as const, reason: "timeout" as const };
  const was = modelState({ text_verified: true, status: "timeout" }, busy);
  assert.equal(was.label, "Text verified — vision unconfirmed · temporarily unavailable");
  assert.equal(was.tone, "warn");
  assert.equal(modelState({ text_verified: false, status: "timeout" }, busy).label, "Not verified yet · temporarily unavailable");
});

test("an old failure is history, not a problem now", () => {
  const s = modelState({ text_verified: false, status: "service_unavailable", error: "503" }, undefined);
  assert.equal(s.problem, false);
  assert.equal(s.label, "Not verified — the last test got no result");
  assert.equal(modelState({ vision_verified: true, status: "timeout" }, undefined).tone, "good");
  assert.equal(modelState(undefined, undefined).label, "Not verified");
  // Erased by one 504 before 23 Dec, but the journal has the real answer.
  assert.equal(modelState({ text_verified: false, status: "timeout" }, undefined, true).label, "Worked before — the last test got no result");
});

test("a refused key or missing model is said as such", () => {
  assert.equal(modelState({ text_verified: true }, { state: "blocked", reason: "invalid_key" }).label, "Key refused by Google");
  assert.equal(modelState({}, { state: "blocked", reason: "model_unavailable" }).tone, "bad");
});

test("the origin of a failure: Google, own limit, connection, not sent", () => {
  assert.match(originText("google", 504), /came from Google \(HTTP 504\), not from MangaVerse or your internet/);
  assert.match(originText("no_answer"), /own time limit/);
  assert.match(originText("network"), /connection problem/);
  assert.match(originText("app"), /did not send/);
  assert.equal(originText(undefined), "");
});

test("times", () => {
  assert.deepEqual([seconds(1609), seconds(65594), seconds(9990), seconds(null), seconds(NaN)], ["1.6 s", "66 s", "10 s", "", ""]);
  assert.equal(lastAnswerText({ at: "2026-12-22T19:58:14+00:00", ms: 65594 }, "en-GB", "Asia/Kolkata"), "Last real answer: 23 Dec 2026, 01:28 (took 66 s)");
  assert.equal(lastAnswerText(undefined), "");
  assert.equal(lastAnswerText({ at: "nonsense", ms: 1 }), "");
});

test("Auto in Settings is the choice Story Mode and Books keep", () => {
  const m = new Map<string, string>();
  const store = { getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) };
  assert.equal(readAutoAdvance(store), true); // nothing chosen: both start with Auto
  writeAutoAdvance(false, store);
  assert.deepEqual([...m.entries()], [["mv-story-mode", "manual"], ["mv.books.progression", "manual"]]);
  assert.equal(readAutoAdvance(store), false);
  writeAutoAdvance(true, store);
  assert.equal(readAutoAdvance(store), true);
});

test("reader rules: only an explicit off changes anything", () => {
  assert.deepEqual(readerRules(null), { keys: true, autosave: true, fit: true });
  assert.deepEqual(readerRules({ keyboard_nav: false, autosave_progress: true }), { keys: false, autosave: true, fit: true });
});
