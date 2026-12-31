// The background worker, driven with a fake browser (no Chrome): the steps a
// real-Chrome test cannot reach (after the user says yes to Chrome's own
// permission prompt), message-sender checks, and a full capture flow.
import { test } from "node:test";
import assert from "node:assert/strict";

const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 1, 2, 3]);
const b64 = Buffer.from(PNG).toString("base64");
const store = { session: {}, local: { app: "http://127.0.0.1:8000", token: "mvp_" + "t".repeat(40) } };
const area = (name) => ({
  get: async (k) => (typeof k === "string" ? { [k]: store[name][k] } : Array.isArray(k) ? Object.fromEntries(k.map((x) => [x, store[name][x]])) : { ...store[name] }),
  set: async (o) => { Object.assign(store[name], JSON.parse(JSON.stringify(o))); },
});
let listener = null;
const scripts = [];
let walkResult = null;
globalThis.chrome = {
  storage: { session: area("session"), local: area("local") },
  runtime: { id: "extid", onMessage: { addListener: (fn) => { listener = fn; } }, getPlatformInfo: async () => ({}), getManifest: () => ({ version: "1.4.0" }) },
  scripting: {
    executeScript: async ({ func, args }) => {
      scripts.push(func.name);
      if (func.name === "walkChapter") return [{ result: walkResult }];
      if (func.name === "readPictures") return [{ result: args[0].map((it) => (it.url.includes("cdn.other") ? { key: it.key, error_code: "blocked_cross_site" } : { key: it.key, b64 })) }];
      return [{ result: true }];
    },
  },
  permissions: { contains: async ({ origins }) => origins[0].includes("allowed.example") },
};
const posts = [];
const fetched = [];
globalThis.fetch = async (url, init = {}) => {
  fetched.push({ url, credentials: init.credentials, auth: init.headers?.Authorization });
  if (url.startsWith("http://127.0.0.1:8000/api/capture/chapter")) {
    const manifest = JSON.parse(init.body.get("manifest"));
    posts.push({ manifest, files: init.body.getAll("files").length, auth: init.headers.Authorization });
    return new Response(JSON.stringify({ session_id: "s".repeat(32), op: posts.length, final: true }), { status: 201 });
  }
  if (url.includes("gone")) return new Response("", { status: 404 });
  return new Response(PNG, { status: 200 });
};
await import("./background.js");
const send = (msg, sender = { id: "extid", url: "chrome-extension://extid/popup.html" }) =>
  new Promise((res) => { const r = listener(msg, sender, res); if (r === false) setTimeout(() => res(undefined), 20); });
const until = async (fn) => { for (let i = 0; i < 200; i++) { if (await fn()) return true; await new Promise((r) => setTimeout(r, 10)); } return false; };

test("after the user allows the image site: pictures fetched without cookies, added to the same chapter", async () => {
  posts.length = 0; fetched.length = 0;
  store.session.job = { id: "1", status: "done", session: "a".repeat(32), source_url: "https://site.example/ch-1",
    blockedUrls: ["https://img.test/x3.png", "https://img.test/gone.png"], blockedHosts: ["https://img.test/*"] };
  await send({ type: "mv-add-blocked" });
  assert.ok(await until(() => store.session.job.status === "done" && /added/.test(store.session.job.message)));
  const imgFetches = fetched.filter((f) => f.url.startsWith("https://img.test/"));
  assert.ok(imgFetches.every((f) => f.credentials === "omit" && !f.auth), "no cookies, no app code sent to the image site");
  assert.equal(posts.length, 1);
  assert.equal(posts[0].manifest.continue_session, "a".repeat(32));
  assert.deepEqual(posts[0].manifest.blocks.map((b) => b.url), ["https://img.test/x3.png"]);
  assert.match(store.session.job.message, /1 picture\(s\) added to the chapter; 1 still could not be read/);
  assert.deepEqual(store.session.job.blockedUrls, ["https://img.test/gone.png"]);
});

test("a web page (content script sender) cannot start or steer a capture", async () => {
  scripts.length = 0;
  const r = await send({ type: "mv-capture", tabId: 1, tabUrl: "https://evil.example/" }, { id: "extid", tab: { id: 9 }, url: "https://evil.example/" });
  assert.equal(r, undefined);
  assert.equal(scripts.length, 0);
  const other = await send({ type: "mv-capture", tabId: 1, tabUrl: "https://x/" }, { id: "another-extension" });
  assert.equal(other, undefined);
});

test("a full capture: page read, picture bytes, image site allowed earlier read by the extension, sent with the code", async () => {
  posts.length = 0; scripts.length = 0;
  walkResult = { title: "Ch 9", blocks: [
    { kind: "heading", text: "Chapter 9", level: 2 },
    { kind: "image", url: "https://site.example/1.png", source: "img", el: 0 },
    { kind: "text", text: "“Run!”", ctx: "dialogue" },
    { kind: "image", url: "https://cdn.other.allowed.example/2.png", source: "img", el: 1 },
    { kind: "image", url: "https://cdn.other.blocked/3.png", source: "img", el: 2 },
    { kind: "image", url: "https://site.example/4.png", source: "img", el: 3, lazy: true },
    { kind: "image", url: "", source: "canvas", el: 4, error_code: "canvas_protected" }],
    truncated: false, stopped: false, scrolled: true, scroller: "window", icons: 2, furniture: 3, frames_other_site: 0, link_thumbs: 0 };
  const r = await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9?sess=SECRET#x", scroll: "auto" });
  assert.deepEqual(r, { ok: true });
  assert.ok(await until(() => store.session.job.status === "done"));
  assert.deepEqual(scripts.slice(0, 2), ["walkChapter", "readPictures"]);
  const m = posts[0].manifest;
  assert.equal(m.source_url, "https://site.example/ch-9", "query (session data) removed");
  assert.equal(posts[0].auth, "Bearer " + store.local.token);
  assert.deepEqual(m.blocks.map((b) => b.error_code ?? (b.file !== undefined ? `file${b.file}` : b.kind)),
    ["heading", "file0", "text", "file1", "blocked_cross_site", "not_loaded", "canvas_protected"]);
  assert.equal(posts[0].files, 2);
  const j = store.session.job;
  assert.equal(j.summary.as_data, 2);
  assert.deepEqual(j.summary.missing, { blocked_cross_site: 1, not_loaded: 1, canvas_protected: 1 });
  assert.deepEqual(j.blockedHosts, ["https://cdn.other.blocked/*"], "only the site still blocked is offered for permission");
  assert.equal(store.local.lastSession.id, "s".repeat(32));
  assert.ok(!JSON.stringify(m).includes("SECRET"));
});

test("a second capture is refused while one runs; Stop stops it before anything is sent", async () => {
  posts.length = 0;
  let release;
  walkResult = new Promise((r) => { release = r; });
  const orig = chrome.scripting.executeScript;
  chrome.scripting.executeScript = async (o) => (o.func.name === "walkChapter" ? [{ result: await walkResult }] : orig(o));
  await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-10" });
  const second = await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-10" });
  assert.deepEqual(second, { ok: false, error: "A capture is already running." });
  await send({ type: "mv-stop" });
  release({ title: "x", blocks: [{ kind: "text", text: "a" }], stopped: true });
  assert.ok(await until(() => store.session.job.status === "stopped"));
  assert.equal(posts.length, 0, "nothing sent");
  chrome.scripting.executeScript = orig;
});

// ---- Screen copy and Retry missing images (fake screenshots: what matters is
// which part of each screenshot goes where in the copied picture).
const draws = [];
let shotError = null;
let shots = 0;
let fakesOn = false;
let lastRect = null;
let moveOnce = false;
let flatScreen = false;
let onScreen = "start"; // what the window shows (which picture, scrolled how far)
let lastTag = "start"; // what the last screenshot showed
let staleShots = 0; // this many screenshots still show the screen from before the scroll
let staleFrom = 0; // ...starting with this screenshot
function screenFakes() {
  if (fakesOn) return;
  fakesOn = true;
  globalThis.createImageBitmap = async () => ({ width: 2000, height: 1600, tag: lastTag, close() {} }); // a 1000x800 CSS px window at 2x
  globalThis.OffscreenCanvas = class {
    // 48x96: the "is it one flat colour?" check, not part of the copy.
    constructor(w, h) { this.w = w; this.h = h; this.probe = (w === 48 && h === 96) || (w === 96 && h === 192); if (!this.probe) draws.push({ size: [w, h] }); }
    getContext() {
      return {
        drawImage: (...a) => { this.tag = a[0].tag; if (!this.probe) draws.push({ draw: a.slice(1), tag: a[0].tag }); },
        getImageData: (x, y, w, h) => ({ data: w === 96 ? new TextEncoder().encode(this.tag) : Uint8ClampedArray.from({ length: w * h * 4 }, (_, i) => (flatScreen ? 250 : (i >> 2) % 7 * 30)) }),
      };
    }
    async convertToBlob() { return new Blob([PNG]); }
  };
  chrome.tabs = {
    get: async (id) => ({ id, active: true, windowId: 7, url: "https://site.example/ch-9" }),
    captureVisibleTab: async (win, opts) => {
      if (shotError) throw new Error(shotError);
      shots++;
      if (staleShots > 0 && shots >= staleFrom) staleShots--; else lastTag = onScreen;
      assert.equal(win, 7);
      assert.equal(opts.format, "png");
      return "data:image/png;base64," + b64;
    },
  };
  const baseExec = chrome.scripting.executeScript;
  let tallH = 1500;
  chrome.scripting.executeScript = async (o) => {
    if (o.func.name === "readPictures") {
      scripts.push("readPictures");
      return [{ result: o.args[0].map((it) => (it.url.includes("hidden") ? { key: it.key, error_code: "blocked_cross_site", displayed: false }
        : it.url.includes("locked") ? { key: it.key, error_code: "blocked_cross_site", displayed: true } : { key: it.key, b64, method: "original" })) }];
    }
    if (o.func.name === "shotPos") {
      const y = o.args[1];
      // Element 1000 CSS px wide at left 0; the window is 800 high; scrolled so y is at the top (the page end stops at 1500-800).
      const top = -Math.min(y, tallH - 800 > 0 ? tallH - 800 : 0);
      lastRect = { left: 0, top, width: 1000, height: tallH };
      onScreen = `${o.args[0]}@${-top}`;
      return [{ result: { ok: true, rect: { left: 0, top, width: 1000, height: tallH }, vw: 1000, vh: 800, iw: 1000, covered: false } }];
    }
    if (o.func.name === "shotWhere") return [{ result: moveOnce ? (moveOnce = false, { ...lastRect, top: lastRect.top - 40 }) : lastRect }];
    if (["shotBegin", "shotEnd"].includes(o.func.name)) { scripts.push(o.func.name); return [{ result: true }]; }
    return baseExec(o);
  };
}

test("a visible picture the page may not read is copied from the screen, in slices, then the page is restored", async () => {
  screenFakes();
  posts.length = 0; scripts.length = 0; draws.length = 0; shots = 0; shotError = null;
  walkResult = { title: "Ch 9", blocks: [
    { kind: "image", url: "https://site.example/1.png", source: "img", el: 0 },
    { kind: "image", url: "https://cdn.locked.example/tall.png", source: "img", el: 1 },
    { kind: "image", url: "https://cdn.locked.example/hidden.png", source: "img", el: 2 }],
    truncated: false, stopped: false, scrolled: false, scroller: "window", icons: 0, furniture: 0, frames_other_site: 0, link_thumbs: 0 };
  await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "never" });
  assert.ok(await until(() => store.session.job.status === "done"));
  assert.equal(shots, 1 + 2, "one look before scrolling; 1500 px tall picture in an 800 px window: two screenshots");
  assert.deepEqual(draws[0], { size: [2000, 3000] }, "full size at the screen's pixel density");
  // slice 1: rows 0-800 (CSS) -> 0-1600 px; slice 2: page end reached at 700 px scroll: rows 800-1500 from screen row 100.
  assert.deepEqual(draws[1].draw, [0, 0, 2000, 1600, 0, 0, 2000, 1600]);
  assert.deepEqual(draws[2].draw, [0, 200, 2000, 1400, 0, 1600, 2000, 1400]);
  assert.deepEqual(scripts.filter((s) => s.startsWith("shot")), ["shotBegin", "shotEnd"], "bars hidden once and restored");
  const blocks = posts[0].manifest.blocks;
  assert.equal(blocks[1].method, "screen");
  assert.equal(blocks[1].reencoded, true);
  assert.equal(blocks[2].error_code, "blocked_cross_site", "not visible: not copied, real reason kept");
  assert.equal(store.session.job.summary.screen, 1);
});

test("when Chrome does not allow copying the screen it is said, with the real reason kept", async () => {
  posts.length = 0; shotError = "Either the '<all_urls>' or 'activeTab' permission is required.";
  await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "never" });
  assert.ok(await until(() => store.session.job.status === "done"));
  const b = posts[0].manifest.blocks[1];
  assert.equal(b.error_code, "blocked_cross_site");
  assert.match(b.error, /copying it from the screen did not work: Chrome did not allow copying the screen/);
  assert.equal(store.session.job.screenDenied, true);
  shotError = null;
});

test("Retry missing images: asks the app, reads only those pictures, each fills its own place", async () => {
  posts.length = 0; scripts.length = 0; fetched.length = 0;
  const sid = "d".repeat(32);
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url, init = {}) => {
    if (String(url).endsWith(`/api/capture/chapter/${sid}/missing`)) {
      fetched.push({ url, auth: init.headers?.Authorization, credentials: init.credentials, method: init.method });
      return new Response(JSON.stringify({ session_id: sid, source_urls: ["https://site.example/ch-9"], items: [
        { id: "b1-2", position: 2, url: "https://cdn.locked.example/tall.png", source: "img", ordinal: 1, reason: "blocked_cross_site", source_url: "https://site.example/ch-9" },
        { id: "b1-4", position: 4, url: "", source: "canvas", ordinal: 3, reason: "canvas_protected", source_url: "https://site.example/ch-9" },
        { id: "b1-5", position: 5, url: "https://site.example/gone-now.png", source: "img", ordinal: 4, reason: "not_loaded", source_url: "https://site.example/ch-9" }] }), { status: 200 });
    }
    return prevFetch(url, init);
  };
  walkResult = { title: "Ch 9", blocks: [
    { kind: "image", url: "https://site.example/1.png", source: "img", el: 0 },
    { kind: "image", url: "https://cdn.locked.example/tall.png", source: "img", el: 1 },
    { kind: "image", url: "https://site.example/3.png", source: "img", el: 2 },
    { kind: "image", url: "", source: "canvas", el: 3, error_code: "canvas_protected" }],
    truncated: false, stopped: false, scrolled: false, scroller: "window", icons: 0, furniture: 0, frames_other_site: 0, link_thumbs: 0 };
  const r = await send({ type: "mv-retry", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "auto", session: sid });
  assert.deepEqual(r, { ok: true });
  assert.ok(await until(() => store.session.job.status === "done" && store.session.job.kind === "retry"));
  globalThis.fetch = prevFetch;
  assert.equal(fetched[0].auth, "Bearer " + store.local.token);
  assert.equal(fetched[0].credentials, "omit");
  assert.equal(fetched[0].method, "POST", "POST: Chrome sends the extension origin with it");
  const m = posts[0].manifest;
  assert.equal(m.continue_session, sid);
  assert.deepEqual(m.blocks.map((b) => [b.fills, b.file !== undefined ? "file" : b.error_code]), [["b1-2", "file"], ["b1-4", "canvas_protected"]]);
  assert.equal(m.blocks[0].method, "screen");
  assert.equal(posts[0].files, 1, "only the recovered picture is sent");
  assert.match(store.session.job.message, /Recovered 1 of 3 missing picture\(s\) \(1 copied from the screen\); 2 still missing \(1 not found on this page now\)/);
});

test("Retry refuses a malformed chapter id and another page's chapter", async () => {
  const bad = await send({ type: "mv-retry", tabId: 5, tabUrl: "https://site.example/ch-9", session: "../x" });
  assert.equal(bad.ok, false);
  const sid = "e".repeat(32);
  const prevFetch = globalThis.fetch;
  globalThis.fetch = async (url, init) => (String(url).includes("/missing")
    ? new Response(JSON.stringify({ session_id: sid, source_urls: ["https://site.example/ch-1"], items: [{ id: "b1-1", position: 1, url: "https://site.example/a.png", source_url: "https://site.example/ch-1" }] }))
    : prevFetch(url, init));
  await send({ type: "mv-retry", tabId: 5, tabUrl: "https://site.example/ch-9", session: sid });
  assert.ok(await until(() => store.session.job.status === "failed"));
  globalThis.fetch = prevFetch;
  assert.match(store.session.job.message, /Open the chapter page this capture came from[\s\S]*ch-1/);
});

test("the page moving during a screenshot: that slice is taken again (never a shifted copy)", async () => {
  posts.length = 0; draws.length = 0; shots = 0; shotError = null; moveOnce = true;
  await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "never" });
  assert.ok(await until(() => store.session.job.status === "done"));
  assert.equal(shots, 1 + 3, "2 slices + 1 retaken");
  assert.equal(draws.filter((d) => d.draw).length, 2, "the moved screenshot is not used");
  assert.equal(posts[0].manifest.blocks[1].method, "screen");
});

test("an empty screen copy (only a placeholder on screen) is never used as the picture", async () => {
  posts.length = 0; draws.length = 0; shots = 0; shotError = null; flatScreen = true;
  await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "never" });
  assert.ok(await until(() => store.session.job.status === "done"));
  flatScreen = false;
  const b = posts[0].manifest.blocks[1];
  assert.equal(b.error_code, "blocked_cross_site", JSON.stringify(b));
  assert.match(b.error, /only an empty area was on the screen/);
});

test("a screen copy identical to the previous one is taken again after a pause; still identical = a real repeat, kept", async () => {
  posts.length = 0; draws.length = 0; shots = 0; shotError = null;
  const exec = chrome.scripting.executeScript;
  chrome.scripting.executeScript = async (o) => {
    if (o.func.name === "walkChapter") {
      return [{ result: { title: "T", blocks: [
        { kind: "image", url: "https://cdn.example/locked-1.png", key: "e0", el: 0, source: "img", doc: [0, 0, 1000, 1500] },
        { kind: "image", url: "https://cdn.example/locked-2.png", key: "e1", el: 1, source: "img", doc: [0, 1600, 1000, 1500] }] } }];
    }
    return exec(o);
  };
  await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "never" });
  let ok = false; // 6 screenshots at Chrome's pace (0.6 s apart) + one pause
  for (let i = 0; i < 100 && !ok; i++) { ok = store.session.job.status === "done"; if (!ok) await new Promise((r) => setTimeout(r, 100)); }
  assert.ok(ok, JSON.stringify(store.session.job));
  chrome.scripting.executeScript = exec;
  const [a, b] = posts[0].manifest.blocks;
  assert.equal(a.method, "screen");
  assert.equal(b.method, "screen", "kept in its own place (the app flags it as a repeat)");
  assert.equal(shots, 1 + 2 + 2 + 2, "first place 2 slices; second place 2 slices, taken twice");
});

for (const [what, from] of [["first", 2], ["second", 3]]) {
  test(`a screenshot that still shows the screen from before the scroll is not used (${what} piece of the first picture)`, async () => {
    // 23 Dec: on a busy PC the first picture copied from the screen was the page
    // shown before scrolling, stored without a word: nothing to compare it with.
    posts.length = 0; draws.length = 0; shots = 0; shotError = null; onScreen = "start"; staleFrom = from; staleShots = 1;
    await send({ type: "mv-capture", tabId: 5, tabUrl: "https://site.example/ch-9", scroll: "never" });
    let ok = false;
    for (let i = 0; i < 60 && !ok; i++) { ok = store.session.job.status === "done"; if (!ok) await new Promise((r) => setTimeout(r, 100)); }
    assert.ok(ok, JSON.stringify(store.session.job));
    assert.deepEqual(draws.filter((d) => d.draw).map((d) => d.tag), ["1@0", "1@700"], "each piece shows its own part");
    assert.equal(shots, 1 + 2 + 1);
  });
}
