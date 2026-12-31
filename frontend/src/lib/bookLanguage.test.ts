import { test } from "node:test";
import assert from "node:assert/strict";
import { bookLanguageInstalled, bookLanguageStatus, pageLanguageStatus, type BookLanguageState, type PageLanguageState } from "./bookLanguage.ts";

const opts = [
  { code: "ja", label: "Japanese", ocr_lang: "jpn" },
  { code: "hi", label: "Hindi", ocr_lang: "eng+hin" },
];

test("an option is usable only when all its OCR languages are installed", () => {
  assert.ok(bookLanguageInstalled(opts[0], ["jpn", "eng"]));
  assert.ok(!bookLanguageInstalled(opts[1], ["hin"]));
  assert.ok(bookLanguageInstalled(opts[1], ["eng", "hin"]));
});

test("status names the evidence and never invents a language", () => {
  assert.match(bookLanguageStatus(null), /not set/);
  const none: BookLanguageState = { choice: null, resolved: null, options: opts };
  assert.match(bookLanguageStatus(none), /not set/);
  const mine: BookLanguageState = { choice: "ja", options: opts,
    resolved: { code: "ja", label: "Japanese", ocr_lang: "jpn", source: "you", exact: true, note: "" } };
  assert.equal(bookLanguageStatus(mine), "Book language: Japanese (set by you).");
  const tag: BookLanguageState = { choice: null, options: opts,
    resolved: { code: "ko", label: "Korean", ocr_lang: "kor", source: "book", exact: false, note: "" } };
  assert.match(bookLanguageStatus(tag), /Korean \(from the book's own/);
});

test("page language status: choice, book, evidence, Chinese without script, unknown", () => {
  const options = [...opts, { code: "zh-Hant", label: "Traditional Chinese", ocr_lang: "chi_tra" }];
  const st = (resolved: PageLanguageState["resolved"], choice: string | null = null): PageLanguageState =>
    ({ page: 2, choice, resolved, options });
  assert.equal(pageLanguageStatus(st({ source_language: "zh-Hant", family: "zh", level: "page_choice", evidence: "" }, "zh-Hant")),
    "Page language: Traditional Chinese (set by you for this page).");
  assert.equal(pageLanguageStatus(st({ source_language: "ja", family: "ja", level: "book_choice", evidence: "" })),
    "Page language: Japanese (set by you for this book).");
  assert.equal(pageLanguageStatus(st({ source_language: "ja", family: "ja", level: "evidence", evidence: "this page's OCR language" })),
    "Page language: Japanese (from this page's OCR language).");
  assert.match(pageLanguageStatus(st({ source_language: null, family: "zh", level: "import", evidence: "" })), /script not confirmed/);
  assert.match(pageLanguageStatus(st({ source_language: null, family: null, level: null, evidence: "no evidence" })), /unknown/);
  assert.equal(pageLanguageStatus(null), "");
});
