// What is being read aloud stays in view in full screen: Magic Copy-Paste, Manga Reader, Books.
// The full screen, the scrolling and the mouse are the browser's own; the voice is a stand-in that
// takes its time letter by letter, and Gemini is a stand-in. What is checked is the app's own way:
// Play -> its narration loop -> the part it marks as being read -> the box that scrolls -> in view.
// node e2e/follow.mjs <web> <api> <debug port> <manga> <book.epub> <file.pdf>
// MV_FOLLOW_PART = strip, flow, pages (Magic), single, double, vertical (Manga Reader), scroll, one, two, pdf (Books): one alone.
import { readFileSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, manga, epub, pdf] = process.argv.slice(2);
const PART = process.env.MV_FOLLOW_PART || "";
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name}${info === "" ? "" : ` — ${typeof info === "string" ? info : JSON.stringify(info)}`}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
await J("/api/settings/narration_rate", "PUT", { key: "narration_rate", value: 1 });
await J("/api/onboarding", "PUT", { skipped: true });
await J("/__e2e/config", "POST", { delay: 0, fail_once: [], narration_extra: { book: "magic-copy-paste", paras: Array(5).fill("The lantern in the {nth} window burned low while the whole harbour waited for the boat to come home.") } });
const b = await launch({ port: +port });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
// __letter: milliseconds a letter takes. __moves: every place a scrolling box was at.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1");
(() => { const v = [{ name: "Test English", lang: "en-US", voiceURI: "t", localService: true, default: true }]; let cur = null, tm = 0, left = null; window.__said = []; window.__moves = [];
const run = (u, e, from) => { const L = +(localStorage.getItem("__letter") || 20); left = { u, e, from, t: Date.now(), L };
  tm = setTimeout(() => { e.z = 1; cur = null; left = null; s.speaking = false; u.onend?.({}); }, (u.text.length - from) * L); };
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; s.speaking = true; const e = { t: u.text, z: 0, at: Date.now() }; __said.push(e); setTimeout(() => { if (cur === u) { u.onstart?.({}); run(u, e, 0); } }, 5); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; left = null; s.speaking = false; u?.onerror?.({ error: "canceled" }); },
  pause() { if (left) { clearTimeout(tm); left.from += Math.floor((Date.now() - left.t) / left.L); } }, resume() { if (left) run(left.u, left.e, left.from); } };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} };
document.addEventListener("scroll", (e) => { const x = e.target === document ? document.scrollingElement : e.target; __moves.push([Date.now(), Math.round(x.scrollTop), Math.round(x.scrollLeft)]); }, { capture: true, passive: true }); })();` });
const until = async (fn, ms = 15000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(40); } return false; };
const q = (id) => `document.querySelector('[data-testid="${id}"]')`;
const has = (id) => b.evaluate(`!!${q(id)}`);
const click = (id) => b.evaluate(`(() => { const e = ${q(id)}; if (!e || e.disabled) return false; e.click(); return true; })()`);
const store = (k, v) => b.evaluate(`localStorage.setItem(${JSON.stringify(k)}, ${JSON.stringify(String(v))})`);
const mouse = (type, x, y, extra = {}) => b.send("Input.dispatchMouseEvent", { type, x, y, ...extra });
const press = async (expr) => { const p = await b.evaluate(`(() => { const e = ${expr}; if (!e) return null; const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`); if (!p) return false; for (const type of ["mousePressed", "mouseReleased"]) await mouse(type, ...p, { button: "left", clickCount: 1 }); return true; };
const wheel = async (dy, n = 3) => { for (let i = 0; i < n; i++) { await mouse("mouseWheel", 683, 560, { deltaX: 0, deltaY: dy }); await sleep(90); } await sleep(500); };
const open = async (p) => { await b.send("Page.navigate", { url: web + p }); await sleep(600); };
const isFull = () => b.evaluate("!!document.fullscreenElement");
const goFull = async (sel) => { await b.send("Page.bringToFront"); await sleep(150); await press(sel); return until(isFull, 5000); };
const leaveFull = async () => { await b.evaluate("document.exitFullscreen()"); await until(async () => !(await isFull()), 5000); };
const shot = async (n) => { if (process.env.MV_SHOTS) writeFileSync(join(process.env.MV_SHOTS, `${n}.png`), Buffer.from((await b.send("Page.captureScreenshot", { format: "png" })).result.data, "base64")); };
const moved = async (ms) => { const t = Date.now(); await sleep(ms); return (await b.evaluate("__moves")).filter((m) => m[0] >= t).length; };
/** Of the part being read: how much of the free area it fills, or how much of it can be seen (the larger). */
const seen = async (part, top = "0") => b.evaluate(`(() => { const e = ${part}; if (!e) return { share: 0, none: true }; const from = ${top}, r = e.getBoundingClientRect();
  const high = Math.max(0, Math.min(innerHeight, r.bottom) - Math.max(from, r.top)), wide = Math.min(innerWidth, r.right) - Math.max(0, r.left);
  return { share: wide <= 0 ? 0 : Math.round(100 * Math.max(high / Math.max(1, r.height), high / Math.max(1, innerHeight - from))) / 100, top: Math.round(r.top - from), high: Math.round(r.height), free: Math.round(innerHeight - from) }; })()`);

/** The same questions for every reader. d: { name, now() what is being read, look() how it is seen, full, playing, choose } */
async function questions(d) {
  const far = [], n = d.name;
  if (d.start) { ok(`${n}: real full screen`, await goFull(d.full)); await d.start(); await until(async () => (await d.now()) >= 2, 40000); }
  else { await until(async () => (await d.now()) >= 3, 40000); ok(`${n}: real full screen while reading`, await goFull(d.full)); }
  await sleep(1000);
  let v = await d.look(); ok(`${n}: entering full screen shows what is being read`, v.share >= 0.6, { reading: await d.now(), ...v }); await shot(`follow-${n}-enter`.replace(/\W+/g, "-"));
  for (let k = 0; k < (d.steps ?? 3); k++) {
    const was = await d.now(); if (!(await until(async () => (await d.now()) > was, 30000))) { far.push({ stuck: was }); break; }
    await sleep(1300); v = await d.look(); if (v.share < 0.6) far.push({ reading: await d.now(), ...v });
  }
  ok(`${n}: it follows to the next parts by itself`, far.length === 0, far);
  await store("__letter", d.slow); const w = await d.now(); await until(async () => (await d.now()) > w, 30000); await sleep(1600);
  ok(`${n}: no movement while one part is read`, (await moved(1500)) === 0);
  const at0 = await d.now(); await d.pause(); await sleep(700); const y0 = await d.look(); await d.resume(); await sleep(500); const y1 = await d.look();
  ok(`${n}: pause and continue do not move the page`, y0.top === y1.top && (await d.now()) === at0 && y1.share >= 0.6, { y0, y1 });
  if (d.away) {
    const before = await d.look(); await d.away(); const gone = await d.look(), still = await moved(1300), later = await d.look(), same = (await d.now()) === at0;
    ok(`${n}: a scroll by hand is left alone`, same && gone.top !== before.top && still === 0 && later.top === gone.top, { same, before: before.top, gone: gone.top, later: later.top, still });
    await store("__letter", d.fast); await until(async () => (await d.now()) > at0, 60000); await sleep(1300); v = await d.look();
    ok(`${n}: ... and the next part is shown again`, v.share >= 0.6, { reading: await d.now(), ...v });
  }
  await store("__letter", d.fast);
  if (d.choose) { const want = await d.choose(); const there = await until(async () => (await d.now()) === want, 8000); await sleep(900); v = await d.look(); ok(`${n}: another part chosen by hand is shown and read`, there && v.share >= 0.6, { want, reading: await d.now(), ...v }); }
  await leaveFull(); await sleep(900); v = await d.look(); ok(`${n}: after leaving full screen it is in view, too`, v.share >= 0.5, { reading: await d.now(), ...v });
  ok(`${n}: full screen again`, await goFull(d.full)); await sleep(900); v = await d.look(); ok(`${n}: ... shows what is being read`, v.share >= 0.6, { reading: await d.now(), ...v });
}

// ---------------------------------------------------------------- Magic Copy-Paste
const { deflateSync, crc32 } = await import("node:zlib");
const chunk = (t, d) => { const n = Buffer.alloc(4), c = Buffer.alloc(4), td = Buffer.concat([Buffer.from(t), d]); n.writeUInt32BE(d.length); c.writeUInt32BE(crc32(td)); return Buffer.concat([n, td, c]); };
const png = (w, h, s) => { const raw = Buffer.alloc((1 + w) * h); for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) raw[y * (1 + w) + 1 + x] = 20 + (((x / 60 | 0) * 37 + (y / 60 | 0) * 71 + s * 53) % 230);
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(h, 4); ih[8] = 8; return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ih), chunk("IDAT", deflateSync(raw, { level: 1 })), chunk("IEND", Buffer.alloc(0))]); };
async function chapter(title, view, spec) {
  const files = [], blocks = [], sid = (await J("/api/magic/sessions", "POST", { title })).id;
  for (const [i, x] of spec.entries()) { if (typeof x === "string") { blocks.push({ kind: "text", text: x }); continue; } files.push(png(...x, i + 1)); blocks.push({ kind: "image", file: files.length - 1, name: `p${i}.png`, url: `https://pictures.invalid/${sid}/${i}.png` }); }
  const f = new FormData(); f.append("manifest", JSON.stringify({ title, blocks, file_count: files.length, language: "en", part: { final: true } })); f.append("file_index", JSON.stringify(files.map((_, i) => i)));
  files.forEach((x, i) => f.append("files", new Blob([x], { type: "image/png" }), `p${i}.png`));
  const r = await fetch(`${web}/api/magic/sessions/${sid}/capture`, { method: "POST", body: f }); if (!r.ok) throw new Error(`${title}: ${r.status} ${await r.text()}`);
  const c = await fetch(`${web}/api/magic/sessions/${sid}/corrections`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action: "view", value: view }) }); if (!c.ok) throw new Error(`${title}: view ${c.status}`);
  return sid;
}
const words = (n) => `Part ${n} of the harbour tale: the wind rose, the lamp went out, and nobody on the long pier spoke a word for a while.${" The rope creaked, the gulls slept on the roof, and the old clock over the square stood still.".repeat(3)}`; // as long as real narration: 150 to 700 letters
for (const [name, view, spec] of [
  ["Magic strip", "strip", [[480, 680], [480, 2600], [480, 900], [480, 300], [480, 1700], [480, 680], [480, 2600], [480, 400], [480, 900], [480, 1200], [480, 680], [480, 900], [480, 2600], [480, 680]]],
  ["Magic text and pictures", "flow", Array.from({ length: 16 }, (_, i) => (i % 3 === 1 ? [480, i % 2 ? 1400 : 600] : words(i + 1) + (i % 4 === 0 ? ` ${words(i + 100)}`.repeat(2) : "")))],
  ["Magic pages", "pages", [[480, 680], [480, 2600], [480, 900], [480, 300], [480, 1700], [480, 680], [480, 2600], [480, 400], [480, 900], [480, 1200], [480, 680], [480, 900], [480, 2600], [480, 680]]],
]) {
  if (PART && PART !== view) continue;
  const sid = await chapter(name, view, spec);
  await open(`/magic-paste/${sid}`); await until(() => has("magic-play")); await store("__letter", 7); await sleep(500);
  await until(async () => (await b.evaluate(`${q("magic-ai")}?.dataset.aiStatus`)) === "available"); await b.evaluate(`(() => { const c = ${q("magic-ai")}; if (!c.checked) c.click(); })()`); await sleep(200);
  await click("magic-play"); await until(() => has("magic-stop"));
  const now = async () => Number((await b.evaluate(`${q("magic-progress")}.innerText`)).match(/(\d+) of \d+/)?.[1]);
  await questions({ name, now, look: () => seen(`document.querySelector("[data-testid=magic-reader] [data-unit].ring-shu-400")`, `Math.max(${q("magic-notices")}.getBoundingClientRect().bottom, 0)`),
    full: q("magic-fullscreen"), fast: 7, slow: 28, pause: () => click("magic-pause"), resume: () => click("magic-resume"), away: view === "pages" ? null : () => wheel(700, 3),
    choose: view === "pages" ? async () => { await click("magic-page-next"); await click("magic-page-next"); return Number((await b.evaluate(`${q("magic-page-label")}.innerText`)).match(/Page (\d+)/)[1]); } : null });
  ok(`${name}: the controls are there in full screen`, (await isFull()) && (await has("magic-stop")) && (await has("magic-next")) && (await has("magic-page-select")));
  await b.evaluate(`(() => { const e = document.getElementById("magic-sleep"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "page"); e.dispatchEvent(new Event("change", { bubbles: true })); })()`);
  const slept = await now(), stopped = await until(() => has("sleep-banner"), 40000); ok(`${name}: the sleep timer "after this page" stops the reading in full screen`, stopped && !(await has("magic-stop")), { set: slept, stopped: await now() });
  // Scrolled away while nothing is read, then Play in full screen: the same part is current already.
  await wheel(-900, 4); await click("sleep-resume"); await until(() => has("magic-stop")); await sleep(1000);
  const v = await seen(`document.querySelector("[data-testid=magic-reader] [data-unit].ring-shu-400")`, `Math.max(${q("magic-notices")}.getBoundingClientRect().bottom, 0)`);
  ok(`${name}: Play in full screen shows the part it goes on with`, v.share >= 0.6, { reading: await now(), ...v });
  await click("magic-stop"); await leaveFull(); ok(`${name}: Stop works, the page is as before`, await until(() => has("magic-play"), 4000));
}

// ---------------------------------------------------------------- Manga Reader
for (const mode of ["single", "double", "vertical"]) {
  if (PART && PART !== mode) continue;
  const name = `Manga Reader ${mode}`;
  await J(`/api/userdata/${manga}/position`, "PUT", { page: 1, chapter_id: null, reader_mode: mode, direction: "ltr", zoom: 1, client_ts: Date.now() });
  await open(`/reader/${manga}`); await until(() => b.evaluate(`!!document.querySelector("img[alt^='Page ']")`)); await store("__letter", 22); await sleep(700);
  const now = async () => Number((await b.evaluate("__said.at(-1)?.t ?? ''")).match(/Leaf (\d+)/)?.[1] ?? 0);
  const look = async () => { const n = await now(); return seen(`[...document.querySelectorAll("img[alt^='Page ']")].find((e) => parseInt(e.alt.slice(5)) === ${n})`); };
  const fs = async () => { await mouse("mouseMoved", 500, 400); await mouse("mouseMoved", 507, 405); await sleep(150); };
  await questions({ name, now, look, full: `document.querySelector("[aria-label=Fullscreen]")`, fast: 22, slow: 110, steps: 2,
    start: async () => { await fs(); await click("fs-play"); }, pause: async () => { await fs(); await click("fs-play"); }, resume: async () => { await fs(); await click("fs-play"); }, away: null, choose: async () => { const n = await now(); await b.send("Input.dispatchKeyEvent", { type: "keyDown", key: "ArrowRight", code: "ArrowRight", windowsVirtualKeyCode: 39 }); return mode === "double" ? n + (n % 2 ? 2 : 1) : n + 1; } });
  await leaveFull();
}

// ---------------------------------------------------------------- Books
{
  const send = async (file) => { const f = new FormData(); f.append("files", new Blob([readFileSync(file)]), basename(file)); const r = await (await fetch(`${web}/api/import?allow_duplicate=true`, { method: "POST", body: f })).json(); return r.book_id ?? r.book?.book_id ?? r.id; };
  for (const [name, file, mode] of [["Books scrolling", epub, "scroll"], ["Books one page", epub, "one"], ["Books two pages", epub, "two"], ["Books PDF", pdf, "pdf"]]) {
    if (PART && PART !== mode) continue;
    const id = await send(file); await open(`/books/${id}`); await until(() => b.evaluate(`!!document.querySelector("[data-testid=book-text] [data-para], [data-page]")`)); await store("__letter", mode === "pdf" ? 6 : 22); await sleep(600);
    if (file === epub) { await click("book-look"); await until(() => has("look-panel")); await b.evaluate(`document.querySelector('[data-testid="look-mode"] [data-value="${mode}"]')?.click()`); await sleep(300); await click("book-look"); await sleep(400); }
    await click("book-play");
    // Section and paragraph (a PDF shows all its sections at once).
    const now = async () => { const m = (await b.evaluate(`${q("book-position")}?.innerText ?? ""`)).match(/Section (\d+) of \d+ . paragraph (\d+)/); return m ? (m[1] - 1) * 1000 + +m[2] : 0; };
    const look = async () => { const at = await now(), i = (at % 1000) - 1; if (mode === "pdf") return seen(`document.querySelector('[data-testid=book-text] [data-para="${i}"][data-ch="${Math.floor(at / 1000)}"] > span')`); return seen(`[...document.querySelectorAll('[data-testid=book-text] [data-para="${i}"]')].flatMap((e) => (e.matches("[data-ch]") ? [...e.children] : [e])).map((e) => ({ getBoundingClientRect: () => [...e.getClientRects()].find((r) => r.right > 4 && r.left < innerWidth - 4 && r.bottom > 4 && r.top < innerHeight - 4) ?? e.getBoundingClientRect() }))[0]`); };
    await questions({ name, now, look, full: q("book-fullscreen"), fast: mode === "pdf" ? 6 : 22, slow: mode === "pdf" ? 40 : 110, pause: () => click("book-pause"), resume: () => click("book-resume"), away: mode === "scroll" || mode === "pdf" ? () => wheel(700, 3) : null, choose: null });
    await click("book-stop"); await leaveFull();
  }
}
ok("no page error", b.errors.length === 0, b.errors.slice(0, 3));
console.log(fails ? `${fails} FAILED` : "ALL PASS"); b.close(); process.exit(fails ? 1 : 0);
