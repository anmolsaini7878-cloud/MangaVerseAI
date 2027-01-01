import { test } from "node:test";
import assert from "node:assert/strict";
import { languagesWithoutData, nothingRead, whyNothingRead } from "./nothingRead.ts";

test("a story without one word is not told as finished", () => {
  assert.equal(nothingRead([{ text: "" }, { text: " " }, { text: null }]), true);
  assert.equal(nothingRead([{ text: "" }, { text: "Land ahead" }]), false);
  assert.equal(nothingRead([]), false);
});

test("it names the languages that cannot be recognised here", () => {
  assert.deepEqual(languagesWithoutData(["eng", "hin"]), ["Japanese", "Korean", "Chinese", "Spanish"]);
  assert.deepEqual(languagesWithoutData(["eng", "hin", "jpn", "kor", "chi_tra", "spa"]), []);
  assert.match(whyNothingRead(["eng", "hin"]), /Korean.*Settings/);
  assert.match(whyNothingRead([]), /Install Tesseract 5/);
  assert.doesNotMatch(whyNothingRead(null), /Settings/);
});
