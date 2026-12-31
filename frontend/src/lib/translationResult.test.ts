import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { translationProblem } from "./translationResult.ts";
import { prepareSpeech } from "./speechHints.ts";

const ok = { available: true, error: null, translated_text: "Where is this?", source_text: "ここはどこですか" };

test("a failed translation is a problem even though the provider is set up", () => {
  assert.equal(translationProblem(ok), null);
  // What the backend sends when the request to Gemini failed (29 Dec: the page said "Translated via gemini.").
  assert.equal(translationProblem({ ...ok, translated_text: "", error: "Translation failed: 503 UNAVAILABLE" }), "Translation failed: 503 UNAVAILABLE");
  assert.match(translationProblem({ ...ok, translated_text: "  " })!, /empty/i);
  assert.equal(translationProblem({ available: false, error: "No key", translated_text: "" }), "No key");
  assert.match(translationProblem({ available: false, error: null, translated_text: "" })!, /not available/i);
});

test("both pages that translate ask the shared rule, not only `available`", () => {
  for (const f of ["TranslationStudio", "ReadingAssistant"])
    assert.match(readFileSync(new URL(`../pages/${f}.tsx`, import.meta.url), "utf8"), /translationProblem\(/, f);
});

test("a shouted line inside normal text: IT and US are words; real abbreviations stay", () => {
  const en = (t: string) => prepareSpeech(t, "en", []);
  assert.equal(en("She shouts, SOMEONE TOOK IT!"), "She shouts, someone took it!");
  assert.equal(en("He begs: TAKE US HOME."), "He begs: take us home.");
  assert.equal(en("He works in IT in the US."), "He works in IT in the US.");
  assert.equal(en("The US, UK, EU agreed."), "The US, UK, EU agreed.");
  assert.equal(en("SOMEONE TOOK IT"), "someone took it");
});
