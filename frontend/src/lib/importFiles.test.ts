import { test } from "node:test";
import assert from "node:assert/strict";
import {
  ACCEPT_ATTRIBUTE,
  SUPPORTED_IMPORT_EXTENSIONS,
  extensionOf,
  formatBytes,
  isSupportedFile,
  partitionSupported,
} from "./importFiles.ts";

test("accept attribute covers every supported backend format", () => {
  const acceptExt = ACCEPT_ATTRIBUTE.split(",").map((s) => s.trim().replace(/^\./, ""));
  for (const ext of ["pdf", "epub", "txt", "cbz", "zip", "jpg", "jpeg", "png", "webp"]) {
    assert.ok(acceptExt.includes(ext), `accept missing ${ext}`);
    assert.ok(SUPPORTED_IMPORT_EXTENSIONS.has(ext), `supported set missing ${ext}`);
  }
});

test("extensionOf is case-insensitive and handles dots", () => {
  assert.equal(extensionOf("Manga.PDF"), "pdf");
  assert.equal(extensionOf("page.01.JPEG"), "jpeg");
  assert.equal(extensionOf("noextension"), "");
  assert.equal(extensionOf(".hidden"), "hidden");
});

test("isSupportedFile accepts real manga formats and rejects others", () => {
  for (const name of ["a.pdf", "b.cbz", "c.zip", "d.JPG", "e.png", "f.webp", "g.bmp", "h.gif", "i.tiff", "novel.EPUB", "webnovel.txt"]) {
    assert.ok(isSupportedFile(name), name);
  }
  // .txt is a supported book format since the universal import (backend checks it is text).
  for (const name of ["virus.exe", "setup.msi", "app.apk", "script.js", "clip.mp4", "song.mp3", "noextension"]) {
    assert.ok(!isSupportedFile(name), name);
  }
});

test("partitionSupported splits without dropping files", () => {
  const files = [{ name: "one.pdf" }, { name: "two.exe" }, { name: "three.PNG" }];
  const { supported, rejected } = partitionSupported(files);
  assert.deepEqual(supported.map((f) => f.name), ["one.pdf", "three.PNG"]);
  assert.deepEqual(rejected.map((f) => f.name), ["two.exe"]);
  assert.equal(supported.length + rejected.length, files.length);
});

test("formatBytes shows readable sizes", () => {
  assert.equal(formatBytes(0), "0 B");
  assert.equal(formatBytes(512), "512 B");
  assert.equal(formatBytes(3103), "3.0 KB");
  assert.equal(formatBytes(1536), "1.5 KB");
  assert.equal(formatBytes(2 * 1024 * 1024), "2.00 MB");
});
