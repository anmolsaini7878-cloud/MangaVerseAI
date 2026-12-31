import { test } from "node:test";
import assert from "node:assert/strict";
import { countHtmlImages, planParts, summarizeClipboard, summaryLine } from "./magicCapture.ts";

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3]);
const JPG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 9, 9]);
const f = (name: string, bytes: Uint8Array, type = "image/png") => ({ name, type, bytes });

test("plain text paste", () => {
  const s = summarizeClipboard({ files: [], html: "", text: "Chapter 1\n\nIt rained." });
  assert.equal(s.kind, "text");
  assert.match(summaryLine(s), /^Text only: 21 characters/);
});

test("rich HTML with text, embedded and linked images", () => {
  const html = `<p>Hello there</p><img src="data:image/png;base64,iVBOR"><img data-src="https://x/2.jpg"><script>alert(1)</script>`;
  const s = summarizeClipboard({ files: [], html, text: "Hello there" });
  assert.deepEqual([s.kind, s.embeddedImages, s.imageLinks], ["mixed", 1, 1]);
  assert.equal(s.textChars, "Hello there".length, "script text is not counted as chapter text");
});

test("image-only, multiple images, non-image file rejected by signature", () => {
  const s = summarizeClipboard({ files: [f("a.png", PNG), f("b.jpg", JPG, "image/jpeg"), f("x.png", new Uint8Array([60, 115]), "image/png")], html: "", text: "" });
  assert.equal(s.kind, "images");
  assert.equal(s.images.length, 2);
  assert.deepEqual(s.rejected.map((r) => r.name), ["x.png"]);
});

test("empty clipboard and links only are never a success", () => {
  assert.equal(summarizeClipboard({ files: [], html: "", text: "  " }).kind, "empty");
  assert.match(summaryLine(summarizeClipboard({ files: [], html: "", text: "" })), /nothing that can be used/);
  const l = summarizeClipboard({ files: [], html: `<img src="https://a/1.jpg"><img srcset="https://a/2.jpg 2x">`, text: "" });
  assert.equal(l.kind, "links-only");
  assert.equal(countHtmlImages(`<img src="https://a/1.jpg"><img srcset="https://a/2.jpg 2x">`).links, 2);
});

test("large pastes are split into parts, every image once, in order", () => {
  const imgs = Array.from({ length: 7 }, (_, i) => ({ bytes: new Uint8Array(40 + i) }));
  const parts = planParts(imgs, 100);
  assert.deepEqual(parts.flatMap((p) => p.files), [0, 1, 2, 3, 4, 5, 6]);
  assert.deepEqual(parts.map((p) => p.final), [...parts.slice(1).map(() => false), true]);
  assert.ok(parts.length > 1);
  assert.deepEqual(planParts([], 100), [{ files: [], final: true }], "text-only paste: one part");
  assert.equal(planParts(Array.from({ length: 5 }, () => ({ bytes: new Uint8Array(1) })), 1e9, 2).length, 3);
});
