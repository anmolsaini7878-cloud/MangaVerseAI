import { test } from "node:test";
import assert from "node:assert/strict";
import { CHINESE_AUTO, chapterOcrLang, needsAi, ocrLangFor, pictureOcrLang, sourceLanguages } from "./magicOcrLang.ts";

const script = (variant: "simplified" | "traditional") => ({ variant, source: "text", detail: "" });

test("Chinese: each script on evidence; without evidence both are read, neither is assumed (Round 34)", () => {
  assert.equal(ocrLangFor("zh", script("traditional")), "chi_tra");
  assert.equal(ocrLangFor("zh", script("simplified")), "chi_sim");
  assert.equal(ocrLangFor("zh-TW"), "chi_tra");
  assert.equal(ocrLangFor("zh-Hant"), "chi_tra");
  assert.equal(ocrLangFor("zh_HK"), "chi_tra");
  assert.equal(ocrLangFor("zh-CN"), "chi_sim");
  assert.equal(ocrLangFor("zh"), CHINESE_AUTO);
});

test("other languages unchanged", () => {
  assert.deepEqual(["ja", "ko", "hi", "en", null, "xx"].map((l) => ocrLangFor(l)), ["jpn", "kor", "hin", "eng", "eng", "eng"]);
});

test("Spanish, and pages in several languages", () => {
  assert.equal(ocrLangFor("es"), "spa");
  assert.equal(ocrLangFor(null, null, ["en", "ja"]), "eng+jpn");
  assert.deepEqual(sourceLanguages("chi_sim+chi_tra"), ["zh"]);
  assert.deepEqual(sourceLanguages("eng+jpn"), ["en", "ja"]);
});

test("a saved choice is kept; the old assumption 'Simplified' is not a choice", () => {
  assert.equal(chapterOcrLang({ language: "ja", analysis: { ocr_lang: "eng" } }), "eng");
  assert.equal(chapterOcrLang({ language: "zh", chinese_script: script("traditional"), analysis: { ocr_lang: "chi_sim" } }), "chi_tra");
  assert.equal(chapterOcrLang({ language: "zh", chinese_script: script("traditional"), analysis: { ocr_lang: "chi_sim", script: "traditional" } }), "chi_sim");
  assert.equal(chapterOcrLang({ language: "zh", chinese_script: script("simplified"), analysis: { ocr_lang: "chi_tra" } }), "chi_tra");
});

test("AI is needed only when the chapter is not in the narration language", () => {
  assert.equal(needsAi("hi", "chi_sim", null, true), true);
  assert.equal(needsAi("en", "eng", null, true), false);
  assert.equal(needsAi("hi", "eng", null, true), true);
  assert.equal(needsAi("en", "eng+jpn", null, true), true);
  assert.equal(needsAi("ko", "kor", "ko", true), false);
  assert.equal(needsAi("en", "eng", "ko", false), true);
  assert.equal(needsAi("en", "eng", null, false), false);
});

test("pictures are read automatically, each on its own, unless a language was chosen", () => {
  assert.equal(pictureOcrLang({ language: "ko" }), "auto");
  assert.equal(pictureOcrLang({ language: "ko", analysis: { ocr_lang: "auto" } }), "auto");
  assert.equal(pictureOcrLang({ language: "ko", analysis: { ocr_lang: "kor" } }), "auto"); // the app's own finding
  assert.equal(pictureOcrLang({ language: "ko", analysis: { ocr_lang: "jpn" } }), "jpn"); // a choice
  assert.equal(pictureOcrLang({ language: null, mixed_languages: ["en", "ja"] }), "auto");
  assert.equal(chapterOcrLang({ language: "ko", analysis: { ocr_lang: "auto" } }), "kor"); // still says if AI is needed
});
