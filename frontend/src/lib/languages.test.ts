import { test } from "node:test";
import assert from "node:assert/strict";
import { APP_LANGUAGES, isAppLanguage, voiceMatches } from "./languages.ts";

test("scope is exactly the agreed languages", () => {
  assert.deepEqual([...APP_LANGUAGES], ["hi", "en", "ja", "zh", "es", "ko"]);
  assert.equal(isAppLanguage("fr"), false);
  assert.equal(isAppLanguage("ja"), true);
});

test("voice matching per language", () => {
  assert.equal(voiceMatches("hi", "hi-IN"), true);
  assert.equal(voiceMatches("en", "en_GB"), true);
  assert.equal(voiceMatches("es", "es-US"), true);
  assert.equal(voiceMatches("ja", "ja-JP"), true);
  assert.equal(voiceMatches("ko", "ko-KR"), true);
  assert.equal(voiceMatches("ko", "kok-IN"), false); // Konkani is another language
  assert.equal(voiceMatches("en", "es-ES"), false);
});

test("Mandarin never matches Cantonese voices", () => {
  assert.equal(voiceMatches("zh", "zh-CN"), true);
  assert.equal(voiceMatches("zh", "zh-TW"), true);
  assert.equal(voiceMatches("zh", "zh-HK"), false);
  assert.equal(voiceMatches("zh", "yue-HK"), false);
});
