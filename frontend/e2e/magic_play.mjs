// Real-browser check: what Preview shows is what Play shows (28 Dec 2026).
// A chapter that began with a heading showed only that heading in the player:
// the page view drew the one part being read, not the page it stands on.
// For every kind of captured chapter: every picture and text of Preview is in
// the reader, in the same order, once, loaded; no page is empty; and while
// narration runs its picture is on the page. Stand-in Gemini, no network.
// MV_MAGIC_PLAY_PART = 1, 2, 3 (kinds of chapters) or 4 (waiting, pause, page
// changes, Play again, skip): one part alone; not set: everything.
import { deflateSync } from "node:zlib";
import { launch, sleep } from "./cdp.mjs";
const [web, api, port = "9399"] = process.argv.slice(2);
const b = await launch({ port: Number(port) });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
const PART = Number(process.env.MV_MAGIC_PLAY_PART || 0);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + (cond ? "" : info)); };
const until = async (fn, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(100); } return false; };
const J = { "Content-Type": "application/json" };
const fetch = async (...a) => { const r = await globalThis.fetch(...a); const t = await r.text(); return { ok: r.ok, status: r.status, text: async () => t, json: async () => JSON.parse(t) }; }; // every answer read whole
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: J, body: JSON.stringify({ key: k, value: v }) });
const fake = (c) => fetch(`${api}/__e2e/config`, { method: "POST", headers: J, body: JSON.stringify({ delay: 0, fail_once: [], ...c }) });
const click = (id) => b.evaluate(`(() => { const e = document.querySelector("[data-testid=${id}]"); if (!e || e.disabled) return false; e.click(); return true; })()`);
await put("tts_engine", "browser");
await put("narration_language", "en"); await put("response_language", "en");
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: J, body: JSON.stringify({ skipped: true }) });
await fake({});

// ---- pictures: every one different
const crcT = Array.from({ length: 256 }, (_, n) => { let c = n; for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1; return c >>> 0; });
const crc = (x) => { let c = 0xffffffff; for (const v of x) c = crcT[(c ^ v) & 0xff] ^ (c >>> 8); return (c ^ 0xffffffff) >>> 0; };
const chunk = (t, d) => { const n = Buffer.alloc(4), c = Buffer.alloc(4), td = Buffer.concat([Buffer.from(t), d]); n.writeUInt32BE(d.length); c.writeUInt32BE(crc(td)); return Buffer.concat([n, td, c]); };
let seed = 0;
function png(w, h) {
  const s = ++seed; const raw = Buffer.alloc((1 + w) * h);
  let r = s * 7919; const rows = Array.from({ length: Math.ceil(h / 60) }, () => Array.from({ length: Math.ceil(w / 60) }, () => (r = (r * 1103515245 + 12345) & 0x7fffffff) % 230 + 20));
  for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) raw[y * (1 + w) + 1 + x] = rows[Math.floor(y / 60)][Math.floor(x / 60)];
  const ih = Buffer.alloc(13); ih.writeUInt32BE(w, 0); ih.writeUInt32BE(h, 4); ih[8] = 8;
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk("IHDR", ih), chunk("IDAT", deflateSync(raw, { level: 1 })), chunk("IEND", Buffer.alloc(0))]);
}
const LINES = ["The wind rose over the harbour and nobody spoke.", "She closed the ledger and walked to the window.", "A bell rang twice at the far end of the street.", "He counted the steps down to the cellar door.",
  "Rain had washed the chalk marks off the wall.", "The lamp went out before the letter was finished.", "Somewhere below, a horse stamped in its stall."];
let said = 0;
const line = () => `${LINES[said % LINES.length]} Part number ${++said} of this tale ends here.`;

// H heading (worded unlike the page title: a mere repeat of that is left out as website text), T text, I picture, S tall strip, M picture that could not be captured, D the picture before it once more
async function make(title, spec, { view, direction } = {}) {
  const sid = (await (await fetch(`${web}/api/magic/sessions`, { method: "POST", headers: J, body: JSON.stringify({ title }) })).json()).id;
  const files = []; const blocks = [];
  for (const k of spec) {
    if (k === "H") blocks.push({ kind: "heading", level: 1, text: "Here begins the old tale of the harbour town." });
    else if (k === "T") blocks.push({ kind: "text", text: line() });
    else if (k === "M") blocks.push({ kind: "image", url: `https://pictures.invalid/${sid}/${blocks.length}.png`, alt: "lost" });
    else {
      if (k !== "D") files.push(k === "S" ? png(480, 1500) : png(480, 680));
      blocks.push({ kind: "image", file: files.length - 1, name: `p${files.length}.png`, url: `https://pictures.invalid/${sid}/p${files.length}${k === "D" ? "again" : ""}.png` });
    }
  }
  for (let at = 0, op = null; at < Math.max(1, files.length); at += 60) { // a long chapter arrives in parts
    const part = files.slice(at, at + 60); const last = at + 60 >= files.length;
    const f = new FormData();
    f.append("manifest", JSON.stringify(op ? { part: { op, final: last } } : { title, blocks, file_count: files.length, language: "en", part: { final: last } }));
    f.append("file_index", JSON.stringify(part.map((_, i) => at + i)));
    part.forEach((x, i) => f.append("files", new Blob([x], { type: "image/png" }), `p${at + i + 1}.png`));
    const r = await fetch(`${web}/api/magic/sessions/${sid}/capture`, { method: "POST", body: f });
    const j = await r.json(); if (!r.ok) throw new Error(`${title}: ${r.status} ${JSON.stringify(j).slice(0, 300)}`);
    op = j.op;
  }
  for (const [type, value] of [["view", view], ["direction", direction]]) if (value) {
    const r = await fetch(`${web}/api/magic/sessions/${sid}/corrections`, { method: "POST", headers: J, body: JSON.stringify({ action: type, value }) });
    if (!r.ok) throw new Error(`${title}: correction ${type} ${r.status} ${await r.text()}`);
  }
  return sid;
}
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__seen = []; window.__speakMs = 260;
  window.__now = () => { const units = [...document.querySelectorAll("[data-testid=magic-reader] [data-unit]")];
    return { page: Number(document.querySelector("[data-testid=magic-page-select]")?.value ?? 0), at: units.find((e) => e.className.includes("ring-shu-400"))?.dataset.unit ?? null,
      units: units.map((e) => ({ id: e.dataset.unit, img: e.tagName === "IMG" ? e.src : null, loaded: e.tagName !== "IMG" || (e.complete && e.naturalWidth > 0 && e.getBoundingClientRect().height > 50) })) }; };
  speechSynthesis.speak = (u) => { setTimeout(() => { u.onstart && u.onstart(); }, 0);
    setTimeout(() => { window.__seen.push({ text: u.text, ...window.__now() }); u.onend && u.onend(new Event("end")); }, window.__speakMs); };
` });
const open = async (sid) => { await b.send("Page.navigate", { url: `${web}/magic-paste/${sid}` });
  return until(() => b.evaluate(`!!document.querySelector("[data-testid=magic-reader]") && document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus === "available" && location.pathname.endsWith("${sid}")`), 30000); };
const preview = () => b.evaluate(`[...document.querySelectorAll("[data-testid=magic-blocks] [data-block]")].filter((l) => !l.className.includes("opacity-40")).map((l) => ({ id: l.dataset.block, kind: l.dataset.kind, img: l.querySelector("img")?.src ?? null }))`);
const now = () => b.evaluate("window.__now()");
const view = () => b.evaluate(`document.querySelector("[data-testid=magic-view]").value`);
const goto = (p) => b.evaluate(`(() => { const s = document.querySelector("[data-testid=magic-page-select]"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(s, "${p}"); s.dispatchEvent(new Event("change", { bubbles: true })); })()`);
const pages = () => b.evaluate(`document.querySelector("[data-testid=magic-page-select]").options.length`);

/** Page by page through the reader: exactly Preview's content. */
async function sameAsPreview(name, want) {
  const pre = await preview();
  ok(`${name}: Preview holds all that was captured`, pre.map((x) => ({ heading: "H", text: "T", image: "I", image_ref: "M" })[x.kind]).join("") === want.replaceAll(/[SD]/g, "I"), pre.map((x) => x.kind).join());
  const got = []; const v = await view(); let empty = 0; let notLoaded = 0;
  const n = v === "pages" ? await pages() : 1;
  for (let p = 0; p < n; p++) {
    if (n > 1) await goto(p);
    if (v !== "pages") await b.evaluate(`(async () => { for (const e of document.querySelectorAll("[data-testid=magic-reader] img[data-unit]")) { e.scrollIntoView({ block: "center", behavior: "instant" }); for (let i = 0; i < 60 && !e.complete; i++) await new Promise((r) => setTimeout(r, 50)); } })()`);
    if (!(await until(async () => { const x = await now(); return x.page === p && x.units.length > 0 && x.units.every((u) => u.loaded); }, 8000))) notLoaded++;
    const x = await now(); if (!x.units.length) empty++;
    if (v === "pages" && pre.some((u) => u.kind.startsWith("image")) && !x.units.some((u) => u.img || pre.find((y) => y.id === u.id)?.kind === "image_ref")) empty++;
    got.push(...x.units);
  }
  ok(`${name}: the player holds the same parts, in Preview's order, each once (${v}, ${n} page(s))`, JSON.stringify(got.map((x) => x.id)) === JSON.stringify(pre.map((x) => x.id)), JSON.stringify([pre.map((x) => x.id), got.map((x) => x.id)]).slice(0, 600));
  ok(`${name}: every Preview picture (${pre.filter((x) => x.img).length}) is really displayed`, JSON.stringify(got.filter((x) => x.img).map((x) => x.img)) === JSON.stringify(pre.filter((x) => x.img).map((x) => x.img)) && !notLoaded, `not loaded on ${notLoaded} page(s)`);
  ok(`${name}: no empty page`, empty === 0, String(empty));
  if (n > 1) await goto(0);
  return pre;
}
const aiOn = () => b.evaluate(`(() => { const c = document.querySelector("[data-testid=magic-ai]"); if (!c.checked) c.click(); })()`);
const ended = () => b.evaluate(`!document.querySelector("[data-testid=magic-stop]")`);
const trouble = () => b.evaluate(`(document.querySelector("[data-testid=magic-needs-ai],[data-testid=magic-narration-failure],[data-testid=magic-incomplete-warning]")?.innerText ?? "").slice(0, 200)`);
/** What was said was said with the right part marked and its picture shown. */
function inStep(name, seen, pre, all = true) {
  const order = seen.map((x) => pre.findIndex((u) => u.id === x.at));
  const speakable = pre.filter((u) => u.kind !== "image_ref").map((u) => u.id);
  ok(`${name}: narration goes through the parts in Preview's order`, seen.length > 0 && order.every((x, i) => x >= 0 && (i === 0 || x >= order[i - 1])), order.join());
  if (all) ok(`${name}: every part was reached by narration`, speakable.every((id) => seen.some((x) => x.at === id)), speakable.filter((id) => !seen.some((x) => x.at === id)).join());
  ok(`${name}: the picture being read is on the screen, loaded`, seen.every((x) => { const u = pre.find((y) => y.id === x.at); return !u?.img || x.units.some((y) => y.id === u.id && y.loaded); }));
  const paged = seen.filter((x) => x.paged);
  ok(`${name}: never only text while the page has a picture`, paged.every((x) => x.units.some((y) => y.img) || pre.find((y) => y.id === x.at)?.kind === "image_ref" || x.units.some((y) => pre.find((z) => z.id === y.id)?.kind === "image_ref")));
}
async function playAll(name, pre) {
  await aiOn(); await sleep(200);
  await b.evaluate("window.__seen = []");
  await click("magic-play");
  if (pre.some((x) => x.kind === "image_ref")) { // an incomplete chapter is said first, then the listener decides
    ok(`${name}: the missing picture is reported before reading`, await until(async () => /incomplete/.test(await trouble()), 8000));
    await click("magic-continue-incomplete");
  }
  await until(async () => !(await ended()), 5000);
  const done = await until(ended, 120000);
  ok(`${name}: Play reads to the end`, done && !(await trouble()), await trouble());
  const paged = (await view()) === "pages" && pre.some((x) => x.img);
  inStep(name, (await b.evaluate("window.__seen")).map((x) => ({ ...x, paged })), pre);
}

try {
  // 1. Every kind of chapter: walked through, then read aloud.
  const kinds = [
    ["Heading and 19 pictures", "H" + "I".repeat(19), {}, true],
    ["Pictures only", "IIIII", {}, true],
    ["Right-to-left manga", "HIIII", { view: "pages", direction: "rtl" }, true],
    ["Text only novel", "HTTTTT", {}, true],
    ["Text and pictures mixed", "HTITTIIT", {}, true],
    ["Mixed, one page at a time", "HTTITTIIT", { view: "pages" }, true],
    ["Text after the last picture", "HIIITT", { view: "pages" }, true],
    ["Webtoon strip", "HSSSSS", {}, true],
    ["Webtoon, one page at a time", "HSSS", { view: "pages" }, false],
    ["A picture is missing", "HIMI", { view: "pages" }, true],
    ["The same picture twice", "HIIDI", { view: "pages" }, false],
    ["One picture", "I", {}, false],
    ["Long manga chapter", "H" + "I".repeat(120), { view: "pages" }, false],
    ["Long webtoon", "H" + "S".repeat(70), { view: "strip" }, false],
    ["Long illustrated novel", "H" + "TTTI".repeat(40), {}, false],
  ];
  for (const [i, [name, spec, opts, aloud]] of kinds.entries()) {
    if (PART && PART !== (i % 3) + 1) continue;
    const sid = await make(name, spec, opts);
    ok(`${name}: opens`, await open(sid));
    const pre = await sameAsPreview(name, spec);
    if (aloud) await playAll(name, pre);
  }

  if (PART && PART !== 4) throw null; // the other parts run by themselves

  // 2. The reported case: the heading needs translation, Gemini takes its time.
  //    The first picture is on the screen before Play, while waiting, and after.
  await put("narration_language", "hi"); await put("response_language", "hi"); await fake({ delay: 4 });
  ok("waiting for the heading: opens", await open(await make("Waiting for the heading", "H" + "I".repeat(4), { view: "pages" })));
  const firstPicture = async () => (await now()).units.filter((x) => x.img && x.loaded).length === 1;
  ok("waiting for the heading: the first picture is there before Play", await until(firstPicture, 8000));
  await click("magic-play");
  let shown = 0; let looked = 0;
  for (let i = 0; i < 15; i++) { await sleep(200); looked++; if (await firstPicture()) shown++; }
  ok("waiting for the heading: the picture stays while the translation is prepared", shown === looked, `${shown}/${looked}`);
  await click("magic-stop");
  await fake({}); await put("narration_language", "en"); await put("response_language", "en");

  // 3. Pause, Continue, page changes, Stop and Play again: still the same content.
  const name = "Again and again"; const sid = await make(name, "HIIIIII", { view: "pages" });
  await open(sid); let pre = await sameAsPreview(name, "HIIIIII");
  await aiOn(); await b.evaluate("window.__speakMs = 700"); await click("magic-play");
  await until(async () => (await b.evaluate("window.__seen.length")) >= 1);
  await click("magic-pause"); await sleep(400);
  const held = await now();
  ok(`${name}: paused on a page with its picture`, held.units.some((x) => x.img && x.loaded), JSON.stringify(held));
  await sleep(1200);
  ok(`${name}: the page stays while paused`, (await now()).page === held.page);
  await click("magic-resume");
  ok(`${name}: Continue goes on`, await until(async () => (await now()).page > held.page, 20000));
  for (const [what, act, want] of [["Next page", () => click("magic-page-next"), 1], ["Previous page", () => click("magic-page-prev"), -1]]) {
    await click("magic-stop"); await sleep(150);
    const at = (await now()).page; await act();
    ok(`${name}: ${what} shows that page's picture`, await until(async () => { const x = await now(); return x.page === at + want && x.units.some((u) => u.img && u.loaded); }, 5000));
  }
  await goto(4); await b.evaluate("window.__seen = []; window.__speakMs = 260"); await click("magic-play");
  await until(async () => !(await ended()), 5000); await until(ended, 60000);
  inStep(`${name}, from page 5`, (await b.evaluate("window.__seen")).map((x) => ({ ...x, paged: true })), pre, false);
  await b.send("Page.reload", {}); await sleep(800); await open(sid);
  pre = await sameAsPreview(`${name}, after a reload`, "HIIIIII");
  await goto(0); await playAll(`${name}, second Play`, pre);

  // 4. A part the reader skips in Preview is not in the player; restored, it is back.
  const skip = async (v) => fetch(`${web}/api/magic/sessions/${sid}/corrections`, { method: "POST", headers: J, body: JSON.stringify({ action: v ? "skip" : "unskip", id: pre[2].id }) });
  const r = await skip(true); ok("skip accepted", r.ok, r.ok ? "" : await r.text());
  await open(sid); await sameAsPreview("One picture skipped by hand", "HIIIII");
  await skip(false); await open(sid); await sameAsPreview("Skipped picture restored", "HIIIIII");
} catch (e) { if (e !== null) ok("the suite ran to its end", false, String(e?.stack ?? e)); }
console.log(fails ? `${fails} FAILED` : "ALL PASS");
b.close(); process.exit(fails ? 1 : 0);
