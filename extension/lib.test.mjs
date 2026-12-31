import { test } from "node:test";
import assert from "node:assert/strict";
import { checkCapture, hostPatterns, normalizeAppUrl, pickPageImages, sniffImage, TOKEN_RE, MAX_IMAGE_BYTES } from "./lib.js";

test("app address: this computer or a private network only", () => {
  assert.equal(normalizeAppUrl("http://127.0.0.1:8000/"), "http://127.0.0.1:8000");
  assert.equal(normalizeAppUrl(" http://localhost:8000 "), "http://localhost:8000");
  assert.equal(normalizeAppUrl("http://192.168.1.20:8000"), "http://192.168.1.20:8000");
  assert.equal(normalizeAppUrl("http://172.20.0.5:8000"), "http://172.20.0.5:8000");
  for (const bad of ["https://evil.example", "http://8.8.8.8:8000", "http://172.32.0.1", "file:///c:/x", "javascript:alert(1)",
    "http://user:pw@127.0.0.1:8000", "http://127.0.0.1.evil.example", ""]) {
    assert.throws(() => normalizeAppUrl(bad), undefined, bad);
  }
});

test("pairing code format", () => {
  assert.ok(TOKEN_RE.test("mvp_" + "A".repeat(43)));
  assert.ok(!TOKEN_RE.test("Bearer x"));
  assert.ok(!TOKEN_RE.test("mvp_short"));
});

test("page images: order kept, small/unloaded/repeats/odd schemes dropped", () => {
  const r = pickPageImages([
    { src: "https://cdn.example/1.jpg", w: 800, h: 1200 },
    { src: "https://site.example/logo.png", w: 120, h: 40 },
    { src: "https://cdn.example/2.jpg", w: 800, h: 1200 },
    { src: "https://cdn.example/1.jpg", w: 800, h: 1200 },
    { src: "javascript:alert(1)", w: 800, h: 1200 },
    { src: "chrome://favicon/x", w: 800, h: 1200 },
    { src: "blob:https://site.example/abc", w: 700, h: 1000 },
  ]);
  assert.deepEqual(r.map((x) => x.src), ["https://cdn.example/1.jpg", "https://cdn.example/2.jpg", "blob:https://site.example/abc"]);
});

test("bytes checked by signature and limits", () => {
  const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1]);
  const svg = new TextEncoder().encode("<svg/>");
  assert.equal(sniffImage(png), "png");
  assert.equal(sniffImage(svg), null);
  const big = new Uint8Array(MAX_IMAGE_BYTES + 1); big.set(png);
  const { ok, skipped } = checkCapture([{ src: "a", bytes: png }, { src: "b", bytes: svg }, { src: "c", bytes: big }]);
  assert.deepEqual(ok.map((x) => x.src), ["a"]);
  assert.deepEqual(skipped.map((x) => x.src), ["b", "c"]);
});

test("host permission patterns only for http(s) images", () => {
  assert.deepEqual(hostPatterns(["https://cdn.example/a.jpg?x=1", "https://cdn.example/b.jpg", "blob:https://x/1", "http://img.example:8080/c.png"]),
    ["https://cdn.example/*", "http://img.example/*"]);
});

import { buildChapterCapture, cleanSourceUrl } from "./lib.js";

test("chapter capture: order kept, every image placed, failures explained", () => {
  const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 7]);
  const walk = [
    { kind: "heading", text: "Chapter 5", level: 1 },
    { kind: "image", url: "https://cdn.example/c5/001.png" },
    { kind: "text", text: "“Run!” she said." },
    { kind: "image", url: "https://cdn.example/c5/002.png" },
    { kind: "image", url: "https://cdn.example/c5/003.png", lazy: true },
    { kind: "image", url: "https://cdn.example/c5/001.png" },
    { kind: "image", url: "https://cdn.example/c5/fake.png" },
  ];
  const got = new Map([
    ["https://cdn.example/c5/001.png", { bytes: PNG }],
    ["https://cdn.example/c5/002.png", { error_code: "http_error", detail: "HTTP 403" }],
    ["https://cdn.example/c5/fake.png", { bytes: new Uint8Array([60, 104, 116]) }],
  ]);
  const { blocks, files, parts } = buildChapterCapture(walk, got);
  assert.deepEqual(blocks.map((b) => b.kind), ["heading", "image", "text", "image", "image", "image", "image"]);
  assert.equal(blocks[1].file, 0);
  assert.equal(blocks[1].name, "001.png");
  assert.equal(blocks[3].error_code, "http_error");
  assert.equal(blocks[3].error, "the site refused to give this image (HTTP 403)");
  assert.equal(blocks[4].error_code, "not_loaded");
  assert.match(blocks[4].error, /had not loaded/);
  assert.equal(blocks[5].file, 0, "the same image twice is sent once; both places kept");
  assert.match(blocks[6].error, /not a supported image/);
  assert.equal(files.length, 1);
  assert.deepEqual(parts, [[0]]);
});

test("chapter capture: parts by size", () => {
  const img = (n) => { const b = new Uint8Array(n); b.set([0xff, 0xd8, 0xff]); return b; };
  const walk = [1, 2, 3].map((i) => ({ kind: "image", url: `https://x/${i}.jpg` }));
  const got = new Map(walk.map((w) => [w.url, { bytes: img(60) }]));
  assert.deepEqual(buildChapterCapture(walk, got, 100).parts, [[0], [1], [2]]);
  assert.deepEqual(buildChapterCapture([], new Map()).parts, [[]]);
});

test("source address: no query or fragment, web pages only", () => {
  assert.equal(cleanSourceUrl("https://site.example/manga/c5?token=abc#p3"), "https://site.example/manga/c5");
  assert.equal(cleanSourceUrl("file:///c:/x.html"), "");
  assert.equal(cleanSourceUrl("not a url"), "");
});

test("a broken image keeps its place and says it failed on the page", () => {
  const cap = buildChapterCapture([{ kind: "image", url: "https://s/x.png", broken: true, attrs: { "data-index": "2" } },
    { kind: "text", text: "after", ctx: "dialogue" }], new Map());
  assert.equal(cap.blocks.length, 2);
  assert.match(cap.blocks[0].error, /failed to load on the page itself/);
  assert.deepEqual(cap.blocks[0].attrs, { "data-index": "2" });
  assert.equal(cap.blocks[1].ctx, "dialogue");
  assert.equal(cap.files.length, 0);
});

test("popup.js imports every lib.js function it calls", async () => {
  const { readFile } = await import("node:fs/promises");
  const src = await readFile(new URL("./popup.js", import.meta.url), "utf8");
  const lib = await import("./lib.js");
  const imported = new Set(src.match(/import \{([^}]*)\} from "\.\/lib\.js"/)[1].split(",").map((x) => x.trim()).filter(Boolean));
  const used = Object.keys(lib).filter((name) => new RegExp(`\\b${name}\\b`).test(src.replace(/import \{[^}]*\} from "\.\/lib\.js";/, "")));
  assert.deepEqual(used.filter((n) => !imported.has(n)), [], "used but not imported");
});

test("srcset: the largest candidate is chosen", async () => {
  const { bestFromSrcset } = await import("./lib.js");
  assert.equal(bestFromSrcset("a.jpg 480w, b.jpg 1080w, c.jpg 720w"), "b.jpg");
  assert.equal(bestFromSrcset("a.jpg 1x, b.jpg 2x"), "b.jpg");
  assert.equal(bestFromSrcset("https://x/p,1.jpg 800w, https://x/p2.jpg 400w"), "https://x/p,1.jpg");
  assert.equal(bestFromSrcset(""), null);
});

test("capture stats: data vs missing by reason; re-encoded pictures counted; non-http urls not sent as links", async () => {
  const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 7]);
  const walk = [
    { kind: "image", url: "blob:https://s/1", key: "k1", source: "img" },
    { kind: "image", url: "https://s/bg.jpg", source: "css-background" },
    { kind: "image", url: "", key: "c1", source: "canvas", error_code: "canvas_protected" },
    { kind: "image", url: "https://other/x.jpg" },
  ];
  const got = new Map([["k1", { bytes: PNG, reencoded: true }], ["https://s/bg.jpg", { bytes: PNG }],
    ["https://other/x.jpg", { error_code: "blocked_cross_site" }]]);
  const cap = buildChapterCapture(walk, got);
  assert.equal(cap.stats.as_data, 2);
  assert.equal(cap.stats.reencoded, 1);
  assert.deepEqual(cap.stats.missing, { canvas_protected: 1, blocked_cross_site: 1 });
  assert.equal(cap.blocks[0].url, "", "a blob: address is not a link the app could use");
  assert.equal(cap.blocks[0].reencoded, true);
  assert.equal(cap.blocks[1].source, "css-background");
  assert.match(cap.blocks[2].error, /protects/);
  assert.equal(cap.files[0].name, "image-1.png");
});

test("upload: parts retried, then success; a failing part stops with an error; stop closes the operation", async () => {
  const { uploadParts } = await import("./lib.js");
  const cap = { parts: [[0], [1], [2]] };
  const calls = [];
  let fails = 1;
  const post = async (m, files) => {
    calls.push([m.part, files]);
    if (files[0] === 1 && fails-- > 0) throw new Error("network");
    return { session_id: "s".repeat(32), op: 1 };
  };
  const r = await uploadParts(cap, { blocks: [] }, post, { pause: async () => {} });
  assert.deepEqual(r, { session: "s".repeat(32), op: 1, sentParts: 3, stopped: false, report: null });
  assert.equal(calls.length, 4, "part 2 retried once");
  assert.deepEqual(calls[0][0], { final: false });
  assert.deepEqual(calls.at(-1)[0], { session: "s".repeat(32), op: 1, final: true });

  const bad = async (m, files) => { if (files[0] === 1) { const e = new Error("HTTP 413"); e.retry = false; throw e; } return { session_id: "a", op: 2 }; };
  const r2 = await uploadParts(cap, {}, bad, { pause: async () => {} });
  assert.equal(r2.sentParts, 1);
  assert.equal(r2.error, "HTTP 413");

  let n = 0;
  const sent = [];
  const r3 = await uploadParts(cap, {}, async (m, f) => { sent.push([m.part, f]); n++; return { session_id: "b", op: 3 }; }, { stop: () => n >= 1 });
  assert.equal(r3.stopped, true);
  assert.deepEqual(sent[1], [{ session: "b", op: 3, final: true }, []], "an empty final part closes the operation");
});

test("background.js imports every lib.js / inpage.js function it uses; in-page functions are self-contained", async () => {
  const { readFile } = await import("node:fs/promises");
  const src = await readFile(new URL("./background.js", import.meta.url), "utf8");
  for (const mod of ["lib", "inpage"]) {
    const exp = Object.keys(await import(`./${mod}.js`));
    const m = src.match(new RegExp(`import \\{([^}]*)\\} from "\\./${mod}\\.js"`));
    const imported = new Set((m ? m[1] : "").split(",").map((x) => x.trim()).filter(Boolean));
    const body = src.replace(/^import .*$/gm, "");
    assert.deepEqual(exp.filter((n) => new RegExp(`\\b${n}\\b`).test(body) && !imported.has(n)), [], `${mod}: used but not imported`);
  }
  // Chrome serialises injected functions: they must not use module-level names.
  const inpage = await import("./inpage.js");
  for (const [name, fn] of Object.entries(inpage)) {
    const code = fn.toString();
    assert.doesNotMatch(code, /\b(MISSING_REASONS|bestFromSrcset|sniffImage|MAX_IMAGE_BYTES)\b/, `${name} uses a module name`);
    assert.doesNotThrow(() => new Function(`return (${code})`), `${name} parses on its own`);
  }
  const manifest = JSON.parse(await readFile(new URL("./manifest.json", import.meta.url), "utf8"));
  assert.deepEqual(manifest.permissions.sort(), ["activeTab", "scripting", "storage"], "no new permissions");
  assert.deepEqual(manifest.host_permissions, ["http://127.0.0.1/*", "http://localhost/*"]);
  assert.equal(manifest.background.service_worker, "background.js");
});

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3]);

test("retry matching: by the picture's own address, else by its number on the same page", async () => {
  const { matchMissing, buildRetryCapture } = await import("./lib.js");
  const walk = [{ kind: "text", text: "x" }, { kind: "image", url: "https://s/a.png", key: "https://s/a.png" },
    { kind: "image", url: "", source: "canvas", key: "e1" }, { kind: "image", url: "https://s/c.png", key: "https://s/c.png" }];
  const items = [
    { id: "b1-1", position: 3, url: "https://s/c.png", ordinal: 9, source_url: "https://s/ch" },
    { id: "b1-2", position: 2, url: "", source: "canvas", ordinal: 1, source_url: "https://s/ch" },
    { id: "b1-3", position: 4, url: "", source: "canvas", ordinal: 1, source_url: "https://s/other-page" },
    { id: "b1-4", position: 1, url: "", source: "img", ordinal: 1, source_url: "https://s/ch" }];
  const m = matchMissing(items, walk, "https://s/ch?x=1");
  assert.deepEqual(m.map((x) => [x.item.id, x.block.key]), [["b1-1", "https://s/c.png"], ["b1-2", "e1"]],
    "number used only on the same page and for the same kind of picture");
  const got = new Map([["https://s/c.png", { bytes: PNG, method: "screen", reencoded: true }], ["e1", { error_code: "canvas_protected" }]]);
  const rc = buildRetryCapture(m, got);
  assert.deepEqual(rc.blocks, [
    { kind: "image", file: 0, url: "https://s/c.png", fills: "b1-1", name: "c.png", method: "screen", reencoded: true },
    { kind: "image", url: "", fills: "b1-2", error_code: "canvas_protected", error: "it is drawn on a canvas the site protects; it cannot be read" }]);
  assert.deepEqual(rc.stats, { recovered: 1, still: { canvas_protected: 1 }, screen: 1 });
  assert.equal(rc.files.length, 1);
});

test("screen copy geometry: slices, scale, page end, too wide, gaps", async () => {
  const { slicePiece } = await import("./lib.js");
  const pos = (top, h = 1500, left = 0, w = 1000) => ({ rect: { left, top, width: w, height: h }, vw: 1000, vh: 800 });
  const a = slicePiece(pos(0), 2000, 0);
  assert.deepEqual([a.sx, a.sy, a.sw, a.sh, a.dy, a.outW, a.outH, a.next, a.done], [0, 0, 2000, 1600, 0, 2000, 3000, 800, false]);
  const b = slicePiece(pos(-700), 2000, 800); // page end: could only scroll 700
  assert.deepEqual([b.sy, b.sh, b.dy, b.done], [200, 1400, 1600, true]);
  const small = slicePiece(pos(120, 400, 100, 600), 1000, 0); // 1x, fits
  assert.deepEqual([small.sx, small.sy, small.sw, small.sh, small.done], [100, 120, 600, 400, true]);
  assert.match(slicePiece(pos(0, 400, -10, 1100), 1000, 0).error, /wider/);
  assert.match(slicePiece(pos(-900), 2000, 800).error, /scroll/, "a gap is never left");
  assert.match(slicePiece({ rect: null, vw: 1000, vh: 800 }, 1000, 0).error, /nothing/);
});

test("captured blocks carry their picture number and how they were captured", async () => {
  const { buildChapterCapture } = await import("./lib.js");
  const walk = [{ kind: "image", url: "https://s/a.png" }, { kind: "text", text: "t" }, { kind: "image", url: "https://s/b.png", lazy: true },
    { kind: "image", url: "https://s/c.png" }];
  const got = new Map([["https://s/a.png", { bytes: PNG, method: "original" }], ["https://s/c.png", { bytes: PNG, method: "screen", reencoded: true }]]);
  const cap = buildChapterCapture(walk, got);
  assert.deepEqual(cap.blocks.filter((b) => b.kind === "image").map((b) => [b.ordinal, b.method ?? b.error_code]),
    [[0, "original"], [1, "not_loaded"], [2, "screen"]]);
  assert.equal(cap.stats.screen, 1);
});

test("update check compares version numbers only", async () => {
  const { isNewerVersion } = await import("./lib.js");
  assert.equal(isNewerVersion("1.2.0", "1.1.9"), true);
  assert.equal(isNewerVersion("1.10", "1.9.5"), true);
  assert.equal(isNewerVersion("1.2.0", "1.2.0"), false);
  assert.equal(isNewerVersion("1.1.0", "1.2.0"), false);
  assert.equal(isNewerVersion("<script>", "1.0"), false);
  assert.equal(isNewerVersion(null, "1.0"), false);
});

test("new failure reasons are explained in plain words", async () => {
  const { MISSING_REASONS, SCREEN_RETRY } = await import("./lib.js");
  for (const k of ["timeout", "network", "needs_interaction", "no_permission", "unknown"]) assert.ok(MISSING_REASONS[k], k);
  assert.match(MISSING_REASONS.unknown, /exact reason could not be determined/);
  assert.ok(SCREEN_RETRY.has("blocked_cross_site") && !SCREEN_RETRY.has("not_loaded") && !SCREEN_RETRY.has("broken"));
});

test("accidental duplicates (same picture stacked on the same spot) are one record; real repeats are kept", async () => {
  const { buildChapterCapture, overlapShare } = await import("./lib.js");
  const PNG2 = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 9, 9, 9]);
  const walk = [
    { kind: "image", url: "https://s/1.png", rect: [0, 0, 500, 700] },
    { kind: "image", url: "https://s/1.png", rect: [0, 0, 500, 700] },        // same address, same spot: accidental
    { kind: "image", url: "https://s/1b.png", rect: [2, 1, 500, 700] },       // same bytes, same spot: accidental
    { kind: "image", url: "https://s/2.png", rect: [0, 720, 500, 700] },
    { kind: "text", text: "Recap:" },
    { kind: "image", url: "https://s/1.png", rect: [0, 1500, 500, 700] },     // the cover again later: kept
    { kind: "image", url: "https://s/3.png", rect: [0, 2220, 500, 700] },
    { kind: "image", url: "https://s/3.png", rect: [0, 2940, 500, 700] }];    // shown twice, one below the other: kept
  const got = new Map([["https://s/1.png", { bytes: PNG }], ["https://s/1b.png", { bytes: PNG }], ["https://s/2.png", { bytes: PNG2 }],
    ["https://s/3.png", { bytes: PNG2 }]]);
  const cap = buildChapterCapture(walk, got);
  assert.equal(cap.stats.accidental, 2);
  assert.deepEqual(cap.blocks.filter((b) => b.kind === "image").map((b) => [b.url, b.ordinal]),
    [["https://s/1.png", 0], ["https://s/2.png", 3], ["https://s/1.png", 4], ["https://s/3.png", 5], ["https://s/3.png", 6]],
    "picture numbers still count every picture on the page (Retry matches by them)");
  assert.equal(overlapShare([0, 0, 10, 10], [5, 5, 10, 10]), 0.25);
  assert.equal(overlapShare([0, 0, 10, 10], [20, 0, 10, 10]), 0);
});

test("file names follow the data actually sent", async () => {
  const { fileName } = await import("./lib.js");
  assert.equal(fileName("page-3.avif", "png", "image-3"), "page-3.png");
  assert.equal(fileName("p.jpeg", "jpg", "image-1"), "p.jpeg");
  assert.equal(fileName("p.webp", "webp", "image-1"), "p.webp");
  assert.equal(fileName("", "png", "image-4"), "image-4.png");
  assert.equal(fileName("noext", "gif", "image-2"), "image-2.gif");
});

test("layers: placeholder + placeholder + real page (refused) on one spot is ONE place, never three", async () => {
  const { groupLayers, resolveLayers, buildChapterCapture } = await import("./lib.js");
  const BLANK = new Uint8Array([0xff, 0xd8, 0xff, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]);
  const walk = [];
  const got = new Map();
  for (let p = 0; p < 4; p++) {
    const doc = [0, p * 2250, 720, 2250];
    walk.push({ kind: "image", key: `e${p * 3}`, url: "", source: "img", doc });
    walk.push({ kind: "image", key: `e${p * 3 + 1}`, url: "", source: "img", doc });
    walk.push({ kind: "image", key: `https://cdn/x/${p + 1}.jpeg`, url: `https://cdn/x/${p + 1}.jpeg`, source: "img", doc });
    got.set(`e${p * 3}`, { bytes: BLANK, blank: true });
    got.set(`e${p * 3 + 1}`, { bytes: BLANK, blank: true });
    // pages 1 and 3: refused (403); 2 and 4: the screen copy fallback worked
    got.set(`https://cdn/x/${p + 1}.jpeg`, p % 2 ? { bytes: new Uint8Array([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10, p]), method: "screen", reencoded: true }
      : { error_code: "http_error", detail: "HTTP 403", displayed: true });
  }
  const { blocks, stats } = resolveLayers(groupLayers(walk), got);
  assert.equal(blocks.length, 4, "one place per page");
  assert.deepEqual(blocks.map((b) => b.url), [1, 2, 3, 4].map((n) => `https://cdn/x/${n}.jpeg`), "the real page is the one kept, in order");
  assert.equal(stats.placeholders, 8);
  const cap = buildChapterCapture(blocks, got);
  assert.deepEqual(cap.blocks.map((b) => (b.file !== undefined ? "img" : b.error_code)), ["http_error", "img", "http_error", "img"]);
  assert.equal(cap.stats.as_data, 2, "a placeholder is never counted as captured");
  assert.equal(cap.files.length, 2);
  assert.equal(cap.blocks[1].diag.layers, 2);
});

test("layers: different pictures on one spot (a slider), and same-size different pages one below the other, stay separate", async () => {
  const { groupLayers, resolveLayers } = await import("./lib.js");
  const img = (n) => new Uint8Array([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10, n]);
  const slider = [1, 2, 3].map((n) => ({ kind: "image", key: `s${n}`, url: `https://s/${n}.png`, doc: [0, 0, 800, 1200] }));
  const strip = [1, 2, 3].map((n) => ({ kind: "image", key: `t${n}`, url: `https://t/${n}.png`, doc: [0, n * 1200, 800, 1200] }));
  const got = new Map([...slider, ...strip].map((b, i) => [b.key, { bytes: img(i) }]));
  assert.equal(resolveLayers(groupLayers(slider), got).blocks.length, 3, "three different pictures read on one spot: three places");
  assert.equal(resolveLayers(groupLayers(strip), got).blocks.length, 3, "same size, different places: three places");
  // Two failed different addresses on one spot: also not merged (unknown what they are).
  const g2 = new Map(slider.map((b) => [b.key, { error_code: "http_error", displayed: true }]));
  assert.equal(resolveLayers(groupLayers(slider), g2).blocks.length, 3);
  // Truly identical pictures stacked: one place, counted as an accidental duplicate.
  const twin = [{ kind: "image", key: "a", url: "https://s/a.png", doc: [0, 0, 800, 1200] }, { kind: "image", key: "b", url: "https://s/b.png", doc: [0, 0, 800, 1200] }];
  const g3 = new Map([["a", { bytes: img(9) }], ["b", { bytes: img(9) }]]);
  const r = resolveLayers(groupLayers(twin), g3);
  assert.equal(r.blocks.length, 1);
  assert.equal(r.stats.accidental, 1);
  // The same picture shown again further down (a recap) is not a layer: kept.
  const recap = [twin[0], { kind: "image", key: "c", url: "https://s/a.png", doc: [0, 5000, 800, 1200] }];
  assert.equal(resolveLayers(groupLayers(recap), new Map([["a", { bytes: img(9) }], ["c", { bytes: img(9) }]])).blocks.length, 2);
});

test("a stack showing only placeholders on retry is not a recovered picture", async () => {
  const { buildRetryCapture } = await import("./lib.js");
  const r = buildRetryCapture([{ item: { id: "b1-3", url: "https://cdn/x/1.jpeg", position: 1 }, block: { key: "k", url: "https://cdn/x/1.jpeg" } }],
    new Map([["k", { bytes: new Uint8Array([0xff, 0xd8, 0xff, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]), blank: true }]]));
  assert.equal(r.files.length, 0);
  assert.equal(r.blocks[0].error_code, "placeholder");
  assert.equal(r.blocks[0].fills, "b1-3");
});

test("empty pictures: flat areas and light grey placeholders yes; coloured or contrasted pages no", async () => {
  const { looksEmpty } = await import("./lib.js");
  const make = (fn) => { const d = new Uint8ClampedArray(48 * 96 * 4); for (let i = 0; i < 48 * 96; i++) { const [r, g, b] = fn(i % 48, Math.floor(i / 48)); d.set([r, g, b, 255], i * 4); } return d; };
  assert.equal(looksEmpty(make(() => [250, 250, 250])), true, "white");
  assert.equal(looksEmpty(make(() => [20, 20, 30])), true, "one dark colour");
  assert.equal(looksEmpty(make((x, y) => ((x + y) % 2 ? [240, 240, 240] : [255, 255, 255]))), true, "the light grey checkerboard placeholder");
  assert.equal(looksEmpty(make((x, y) => (((x >> 2) + (y >> 2)) % 2 ? [145, 195, 110] : [164, 214, 91]))), false, "a low-contrast coloured page");
  assert.equal(looksEmpty(make((x, y) => (y % 20 < 2 && x > 5 && x < 40 ? [20, 20, 20] : [252, 252, 252]))), false, "white page with lines of text");
  assert.equal(looksEmpty(make((x) => [x * 5, x * 5, x * 5])), false, "a gradient");
  assert.equal(looksEmpty(make((x, y) => (((x >> 3) + (y >> 3)) % 2 ? [55, 125, 200] : [200, 82, 43]))), false, "two colours of equal brightness");
});
