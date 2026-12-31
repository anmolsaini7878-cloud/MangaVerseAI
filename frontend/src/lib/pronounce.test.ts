import { test } from "node:test";
import assert from "node:assert/strict";
import { applyPronunciations } from "./pronounce.ts";

test("replaces whole words case-insensitively", () => {
  assert.equal(applyPronunciations("Kael ran. KAEL fell.", [{ term: "Kael", say_as: "Kay-ell" }]), "Kay-ell ran. Kay-ell fell.");
});

test("does not touch words that merely contain the term", () => {
  assert.equal(applyPronunciations("Kaelith and Kael", [{ term: "Kael", say_as: "Kay-ell" }]), "Kaelith and Kay-ell");
});

test("longest term wins", () => {
  const e = [{ term: "Kael", say_as: "A" }, { term: "Kael Ren", say_as: "B" }];
  assert.equal(applyPronunciations("Kael Ren met Kael", e), "B met A");
});

test("works for Hindi (Devanagari) words", () => {
  assert.equal(applyPronunciations("राहुल आया, राहुलजी नहीं", [{ term: "राहुल", say_as: "राहुल्" }]), "राहुल् आया, राहुलजी नहीं");
});

test("regex characters in terms are literal; empty list is a no-op", () => {
  assert.equal(applyPronunciations("C++ rocks", [{ term: "C++", say_as: "C plus plus" }]), "C plus plus rocks");
  assert.equal(applyPronunciations("same", []), "same");
});

test("automatic Hindi names: Makoto spoken in Devanagari, user entry wins, honorific kept", () => {
  const auto = [{ term: "Makoto", say_as: "माकोतो" }, { term: "Minami", say_as: "मिनामी" }];
  const text = "एक तरफ़ Minami Makoto और \"वैसे Makoto-kun असल में human नहीं\"";
  assert.equal(applyPronunciations(text, [...auto]), "एक तरफ़ मिनामी माकोतो और \"वैसे माकोतो-kun असल में human नहीं\"");
  const user = [{ term: "makoto", say_as: "मकोतो" }];
  assert.equal(applyPronunciations("Makoto", [...auto, ...user]), "मकोतो", "user's own entry overrides the automatic one");
});

test("context entries apply only in sentences that contain their context", () => {
  const e = [
    { term: "Lead", say_as: "led", context: "metal" },
    { term: "Lead", say_as: "leed" },
  ];
  assert.equal(applyPronunciations("The metal was Lead. Lead the way!", e), "The metal was led. leed the way!");
  // a context entry alone never touches other sentences
  assert.equal(applyPronunciations("Lead the way.", [e[0]]), "Lead the way.");
});
