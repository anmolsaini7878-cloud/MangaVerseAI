import { test } from "node:test";
import assert from "node:assert/strict";
import { deflateSync } from "node:zlib";
import { checkPages, imageSize, isComplete, pageNumber } from "./pasteCheck.ts";

const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (b: Uint8Array) => { let c = 0xffffffff; for (const x of b) c = crcT[(c ^ x) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const chunk = (type: string, data: Uint8Array) => {
  const len = Buffer.alloc(4); len.writeUInt32BE(data.length);
  const td = Buffer.concat([Buffer.from(type), data]); const c = Buffer.alloc(4); c.writeUInt32BE(crc(td));
  return Buffer.concat([len, td, c]);
};
function png(w: number, h: number, v = 0): Uint8Array {
  const ihdr = Buffer.alloc(13); ihdr.writeUInt32BE(w, 0); ihdr.writeUInt32BE(h, 4); ihdr[8] = 8; ihdr[9] = 0;
  const raw = Buffer.alloc((w + 1) * h, v);
  return new Uint8Array(Buffer.concat([Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]), chunk("IHDR", ihdr),
    chunk("IDAT", deflateSync(raw)), chunk("IEND", Buffer.alloc(0))]));
}
// Minimal baseline JPEG header: SOI, SOF0 (h=300, w=200), ..., EOI.
const jpeg = (complete: boolean) => new Uint8Array([0xff, 0xd8, 0xff, 0xc0, 0x00, 0x11, 0x08, 0x01, 0x2c, 0x00, 0xc8, 0x03,
  1, 0x22, 0, 2, 0x11, 1, 3, 0x11, 1, 0xff, 0xda, 0x00, 0x02, 0x12, 0x34, ...(complete ? [0xff, 0xd9] : [])]);

test("page numbers from file names", () => {
  assert.equal(pageNumber("page-012.png"), 12);
  assert.equal(pageNumber("Chapter 5_03.jpg"), 3, "the LAST number is the page");
  assert.equal(pageNumber("cover.png"), null);
});

test("Explorer selection order is put back into page order, and said so", () => {
  const im = (name: string) => ({ name, type: "image/png" as const, bytes: png(100, 150) });
  const r = checkPages([im("p03.png"), im("p01.png"), im("p02.png")]);
  assert.deepEqual(r.order, [1, 2, 0]);
  assert.equal(r.reordered, true);
  assert.deepEqual(r.missingNumbers, []);
});

test("gaps in the numbering are reported as missing pages", () => {
  const im = (name: string) => ({ name, type: "image/png" as const, bytes: png(100, 150) });
  const r = checkPages([im("1.png"), im("2.png"), im("5.png"), im("6.png")]);
  assert.deepEqual(r.missingNumbers, [3, 4]);
});

test("unnumbered (clipboard) images keep the clipboard order", () => {
  const im = (name: string) => ({ name, type: "image/png" as const, bytes: png(100, 150) });
  const r = checkPages([im("clipboard image"), im("embedded image"), im("pasted image")]);
  assert.deepEqual(r.order, [0, 1, 2]);
  assert.equal(r.reordered, false);
});

test("cut-off images are reported", () => {
  const whole = png(80, 120);
  assert.equal(isComplete("image/png", whole), true);
  assert.equal(isComplete("image/png", whole.slice(0, whole.length - 20)), false);
  assert.equal(isComplete("image/jpeg", jpeg(true)), true);
  assert.equal(isComplete("image/jpeg", jpeg(false)), false);
  const r = checkPages([{ name: "a.png", type: "image/png", bytes: whole.slice(0, 40) }]);
  assert.deepEqual(r.incomplete, ["a.png"]);
});

test("sizes read from headers; an odd-sized page is pointed out", () => {
  assert.deepEqual(imageSize("image/png", png(80, 120)), { w: 80, h: 120 });
  assert.deepEqual(imageSize("image/jpeg", jpeg(true)), { w: 200, h: 300 });
  const pages = [1, 2, 3, 4].map((i) => ({ name: `p${i}.png`, type: "image/png" as const, bytes: png(100, 150, i) }));
  pages.push({ name: "p5.png", type: "image/png", bytes: png(300, 40) });
  assert.deepEqual(checkPages(pages).oddSize, ["p5.png"]);
});
