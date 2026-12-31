import { test } from "node:test";
import assert from "node:assert/strict";
import { languageName } from "./languageName.ts";

test("a language is shown by its name, never as a code", () => {
  assert.equal(languageName("en"), "English");
  assert.equal(languageName("ja"), "Japanese");
  assert.equal(languageName("zh-Hant"), "Traditional Chinese");
  assert.equal(languageName(null), "an unknown language");
  assert.equal(languageName("not a code"), "not a code");
});
