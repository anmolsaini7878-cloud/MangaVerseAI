import { test } from "node:test";
import assert from "node:assert/strict";
import { analyzePaste, imageSources, pageNames, sniffImage } from "./pasteDetect.ts";
import { buildZip, crc32 } from "./zipStore.ts";

const png = (seed: number) => new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, seed, seed + 1]);
const jpg = (seed: number) => new Uint8Array([0xff, 0xd8, 0xff, 0xe0, seed]);
const webp = new Uint8Array([0x52, 0x49, 0x46, 0x46, 1, 0, 0, 0, 0x57, 0x45, 0x42, 0x50, 9]);
const b64 = (b: Uint8Array) => btoa(String.fromCharCode(...b));

test("real signatures only, not names or claimed types", () => {
  assert.equal(sniffImage(png(1)), "image/png");
  assert.equal(sniffImage(jpg(1)), "image/jpeg");
  assert.equal(sniffImage(webp), "image/webp");
  assert.equal(sniffImage(new TextEncoder().encode("MZ fake.png")), null);
  const r = analyzePaste({ files: [{ name: "evil.png", type: "image/png", bytes: new Uint8Array([0x4d, 0x5a, 0x90]) }], html: "", text: "" });
  assert.equal(r.images.length, 0);
  assert.equal(r.rejected[0].name, "evil.png");
  assert.equal(r.kind, "empty");
});

test("files + embedded HTML images in clipboard order, duplicates removed, links only listed", () => {
  const html = `<div><img src="data:image/png;base64,${b64(png(5))}"><p>x</p>
    <img alt="a" src='https://site.example/p2.jpg?a=1&amp;b=2'>
    <img src="data:image/png;base64,${b64(png(1))}">
    <IMG SRC=https://site.example/p3.webp></div>`;
  const r = analyzePaste({ files: [{ name: "a.png", type: "", bytes: png(1) }, { name: "b.jpg", type: "", bytes: jpg(2) }], html, text: "" });
  assert.deepEqual(r.images.map((i) => i.name), ["a.png", "b.jpg", "embedded image 1"]);
  assert.equal(r.duplicates, 1, "the second embedded copy of a.png is dropped");
  assert.deepEqual(r.imageLinks, ["https://site.example/p2.jpg?a=1&b=2", "https://site.example/p3.webp"]);
  assert.equal(r.kind, "images");
  assert.deepEqual(pageNames(r.images), ["page-0001.png", "page-0002.jpg", "page-0003.png"]);
});

test("text, mixed and links-only detection", () => {
  const long = "Chapter 1\n\n" + "Words of a web novel. ".repeat(20);
  assert.equal(analyzePaste({ files: [], html: "", text: long }).kind, "text");
  assert.equal(analyzePaste({ files: [], html: "", text: "too short" }).kind, "empty");
  assert.equal(analyzePaste({ files: [{ name: "p", type: "", bytes: png(3) }], html: "", text: long }).kind, "mixed");
  assert.equal(analyzePaste({ files: [], html: '<img src="https://x.example/1.png">', text: "" }).kind, "links-only");
  assert.deepEqual(imageSources('<img src="javascript:alert(1)">'), ["javascript:alert(1)"]);
  assert.deepEqual(analyzePaste({ files: [], html: '<img src="javascript:alert(1)">', text: "" }).imageLinks, [], "only http(s) links are listed");
});

test("zip writer: valid structure, exact bytes, deterministic, unsafe names refused", () => {
  assert.equal(crc32(new TextEncoder().encode("123456789")), 0xcbf43926);
  const a = buildZip([{ name: "page-0001.png", data: png(1) }, { name: "page-0002.jpg", data: jpg(2) }]);
  const b = buildZip([{ name: "page-0001.png", data: png(1) }, { name: "page-0002.jpg", data: jpg(2) }]);
  assert.deepEqual(a, b);
  const dv = new DataView(a.buffer);
  assert.equal(dv.getUint32(0, true), 0x04034b50);
  const end = a.length - 22;
  assert.equal(dv.getUint32(end, true), 0x06054b50);
  assert.equal(dv.getUint16(end + 10, true), 2, "two entries");
  // The first entry's data is stored unchanged right after its header + name.
  assert.deepEqual(a.slice(30 + 13, 30 + 13 + 10), png(1));
  assert.throws(() => buildZip([{ name: "../x.png", data: png(1) }]));
  assert.throws(() => buildZip([{ name: "/abs.png", data: png(1) }]));
});
