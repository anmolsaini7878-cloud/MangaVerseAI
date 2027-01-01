// The shared store of ready speech in all four readers (24 Dec), in a real browser
// with real <audio> elements. Time runs SPEED times faster; numbers are printed in
// story seconds. A stand-in voice: one part at a time, RTF seconds of work per second
// of speech, as this PC's Mithi (0.55). Stand-in Gemini: ANSWER seconds per request.
// This checks the APP; it says nothing about how Gemini or Google behave.
//   node e2e/voice_store.mjs <web> <api> <debug port> <manga book> <epub>
//   MV_VS=magic,story,missing,books (missing: Story, then the Manga Reader)   MV_VS_N=78   MV_VS_ANSWER=70   MV_VS_RTF=0.55
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, book, book2, epub] = process.argv.slice(2);
const env = (k, d) => +(process.env[k] || d);
const ONLY = (process.env.MV_VS || "magic,story,missing,books").split(",");
const N = env("MV_VS_N", 24), ANSWER = env("MV_VS_ANSWER", 70), RTF = env("MV_VS_RTF", 0.55), SPEED = env("MV_VS_SPEED", 5), RATE = 1.1, GROUP = env("MV_VS_GROUP", 0);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name} — ${typeof info === "string" ? info : JSON.stringify(info)}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
const set = (k, v) => J(`/api/settings/${k}`, "PUT", { key: k, value: v });
// 9 s of speech per picture, as measured for the real narrations of 24 Dec (8 pictures = 73-80 s).
const PARAS = ["He looks at the door and does not move, and lamp {nth} falls from his hand. Then the light {nth} goes out."];
// A full manga page is longer: the owner's 116 saved pages have a median of 448 letters (25 Dec; before, 9 s were assumed here too).
// Each paragraph is its own: a sentence said twice uses one clip twice, and truth() would miss the second time.
const PAGE = ["red", "blue", "green", "white"].map((c) => PARAS[0].replaceAll("{nth}", `${c} {nth}`).replace("the door", `the ${c} door`));
const plan = (o = {}) => J("/__e2e/config", "POST", { delay: ANSWER / SPEED, delay_magic: ANSWER / SPEED, real_gate: true, one_slot: false, outage_s: null, fail_clear: true, group: GROUP, ...o });
for (const k of ["narration_language", "response_language", "mithi_language"]) await set(k, "en");
await set("tts_engine", "mithi"); await set("mithi_voice", "satvik"); await set("narration_rate", RATE);
const b = await launch({ port: +port });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1");
let fsEl = null; Object.defineProperty(document, "fullscreenElement", { get: () => fsEl }); // headless: the real full screen is not tested here
Element.prototype.requestFullscreen = function () { fsEl = this; document.dispatchEvent(new Event("fullscreenchange")); return Promise.resolve(); };
(() => { // The app's own pauses and looks run in the same fast time (long limits stay).
const clock = window.setTimeout.bind(window); window.setTimeout = (f, ms = 0, ...a) => clock(f, ms <= 5000 ? ms / ${SPEED} : ms, ...a);
const SPEED = ${SPEED}, RTF = ${RTF}; const v = window.__voice = { asked: [], played: [], clips: new Map(), rtf: RTF, fail: null };
let slot = Promise.resolve(); const real = window.fetch.bind(window); const off = new Set();
const wav = (s) => { const n = Math.max(200, Math.round(s * 8000)), d = new DataView(new ArrayBuffer(44 + n)); const w = (o, t) => [...t].forEach((c, i) => d.setUint8(o + i, c.charCodeAt(0)));
  w(0, "RIFF"); d.setUint32(4, 36 + n, true); w(8, "WAVEfmt "); d.setUint32(16, 16, true); d.setUint16(20, 1, true); d.setUint16(22, 1, true); d.setUint32(24, 8000, true); d.setUint32(28, 8000, true); d.setUint16(32, 1, true); d.setUint16(34, 8, true); w(36, "data"); d.setUint32(40, n, true);
  for (let i = 0; i < n; i++) d.setUint8(44 + i, 128); return URL.createObjectURL(new Blob([d.buffer], { type: "audio/wav" })); };
window.fetch = async (u, o) => { const url = String(u?.url ?? u);
  if (url.includes("/api/tts/mithi/cancel")) { JSON.parse(o.body).request_ids.forEach((x) => off.add(x)); return new Response("{}"); }
  if (!url.includes("/api/tts/mithi/synthesize")) { const res = real(u, o);
    if (typeof o?.body === "string" && o.body.includes('"beyond":true')) { const row = { at: Date.now(), page: url.slice(-60), took: 0, got: null }; (v.beside ??= []).push(row);
      res.then((x) => x.clone().json()).then((j) => { row.took = Date.now() - row.at; row.got = j.nothing ? "nothing" : j.ok ? "ok" : j.error_code ?? j.error; }).catch((e) => { row.got = String(e); }); }
    return res; }
  const q = JSON.parse(o.body); const e = { text: q.text, page: q.page_number, at: Date.now(), done: 0 }; v.asked.push(e);
  const before = slot; let free; slot = new Promise((r) => { free = r; });
  try { await before; if (o.signal?.aborted || off.has(q.request_id)) throw new DOMException("stopped", "AbortError");
    if (v.fail && q.text.includes(v.fail)) { v.fail = null; return new Response(JSON.stringify({ detail: "voice test failure" }), { status: 422 }); }
    const seconds = q.text.length / 15.2; await new Promise((r) => clock(r, seconds * v.rtf * 1000 / SPEED));
    if (o.signal?.aborted) throw new DOMException("stopped", "AbortError");
    const id = "/test-voice/" + v.asked.indexOf(e); v.clips.set(id, { src: wav(seconds / SPEED), text: q.text, page: q.page_number }); e.done = Date.now();
    return new Response(JSON.stringify({ audio_url: id, cached: false, generation_ms: seconds * v.rtf * 1000, duration_seconds: seconds }), { headers: { "Content-Type": "application/json" } });
  } finally { free(); } };
const A = window.Audio; window.Audio = function (src) { const k = [...v.clips.keys()].find((x) => String(src).endsWith(x)); const c = k && v.clips.get(k); const a = new A(c ? c.src : src);
  if (c) { v.now = a; let row = null; a.addEventListener("playing", () => { if (!row) v.played.push(row = { text: c.text, page: c.page, a: performance.now(), z: 0 }); }); a.addEventListener("ended", () => { row.z = performance.now(); }); }
  return a; }; window.Audio.prototype = A.prototype; })();` });
const text = (sel = "body") => b.evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const click = (id) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="${id}"]'); if (!e || e.disabled) return false; e.click(); return true; })()`);
const press = (t) => b.evaluate(`(() => { const x = [...document.querySelectorAll("button")].find((e) => !e.disabled && e.offsetParent && e.innerText.trim().includes(${JSON.stringify(t)})); x?.click(); return !!x; })()`);
const until = async (fn, ms = 60000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(100); } return false; };
const played = () => b.evaluate("window.__voice.played");
const asked = () => b.evaluate("window.__voice.asked");
const clean = () => b.evaluate("window.__voice.asked = []; window.__voice.played = []; 1");
const shown = () => b.evaluate(`(() => { const e = document.querySelector("[data-testid=voice-buffer]"); return e && { s: +e.dataset.seconds, ready: +e.dataset.ready, making: +e.dataset.making, waiting: +e.dataset.waiting, est: e.dataset.estimated === "true" }; })()`);

/** What can really be heard now: the rest of the clip that plays and every finished clip after it. */
const truth = () => b.evaluate(`(() => { const v = window.__voice, p = v.played.at(-1); if (!p || p.z) return null; const len = (t) => t.length / 15.2 * 1;
  const old = new Set(v.played.map((x) => x.text)); return (Math.max(0, len(p.text) - (performance.now() - p.a) * ${SPEED} / 1000 * ${RATE}) + v.asked.filter((x) => x.done && !old.has(x.text)).reduce((n, x) => n + len(x.text), 0)) / ${RATE}; })()`);

/** Listen until `n` numbered things were heard; then what the listener got. */
async function listen(name, t0, expected, numberOf, o = {}) {
  const buffer = [], off = []; let last = 0, quiet = 0, printed = Date.now();
  const end = Date.now() + (o.ms ?? env("MV_VS_MS", 240000));
  while (Date.now() < end) {
    const p = await played(); const s = await shown(); if (s && p.length) buffer.push([p.length, s.s]);
    if (p.length % 3 === 2) { const real = await truth(), again = await shown(); if (real !== null && s && again) off.push(+Math.min(Math.abs(s.s - real), Math.abs(again.s - real)).toFixed(1)); }
    last = p.length ? numberOf(p).at(-1) : 0;
    if (Date.now() - printed > 15000) { printed = Date.now(); console.log(`  ... ${name}: part ${last} is heard, ${s?.s ?? "?"} s ready (${s?.ready} parts made, ${s?.making} being made, ${s?.waiting} written and waiting)`); }
    quiet = p.length && p.at(-1).z ? quiet + 1 : 0;
    if (last >= expected.at(-1) && quiet > 12) break;
    await sleep(100);
  }
  // Not finished in time: say what the app shows and what the browser does with the sound (1 Jan: one such stop, never explained).
  if (last < expected.at(-1) || !quiet) console.log(`INFO ${name} did not finish: ` + await b.evaluate(`(() => { const a = window.__voice.now, p = window.__voice.played.at(-1); return JSON.stringify({ sound: a && { at: a.currentTime, of: a.duration, paused: a.paused, ended: a.ended, ready: a.readyState, error: a.error?.message }, playing_for_s: p && !p.z ? Math.round((performance.now() - p.a) / 1000) : 0, hidden: document.hidden,
    said: [...document.querySelectorAll('[role=alert],[role=status],[data-testid*=error]')].map((e) => e.innerText.trim()).filter(Boolean).slice(0, 6), retry: [...document.querySelectorAll("button")].map((x) => x.innerText.trim()).filter((t) => /retry|try again|play|resume/i.test(t)).slice(0, 6) }); })()`));
  await sleep(300);
  const p = await played(); const q = await asked();
  const heard = numberOf(p).filter((x, i, l) => x && x !== l[i - 1]);
  const nr = numberOf(p); const gaps = p.slice(1).map((x, i) => [nr[i + 1], +((x.a - p[i].z) * SPEED / 1000).toFixed(1)]).filter(([, g]) => Number.isFinite(g));
  // The app's own pauses are up to 0.52 s, and 0.1 s of the browser counts as 0.5 s here.
  const waits = gaps.filter(([, g]) => g > 3);
  const twice = q.filter((x) => x.done).map((x) => x.text).filter((x, i, l) => l.indexOf(x) !== i);
  const at = (k) => buffer.filter(([, s]) => s !== null).map((x) => x[1])[k];
  const later = buffer.slice(Math.floor(buffer.length / 3), Math.floor(buffer.length * 2 / 3)).map((x) => x[1]);
  const spoken = p.reduce((n, x) => n + Math.max(0, x.z - x.a), 0) * SPEED / 1000;
  console.log("INFO " + JSON.stringify({ name, per_number_s: +(spoken / expected.length).toFixed(1), whole_s: Math.round((p.at(-1).z - p[0].a) * SPEED / 1000), median_gap_s: gaps.map((x) => x[1]).sort((x, y) => x - y)[gaps.length >> 1], first_speech_s: +((p[0] ? await b.evaluate(`performance.timeOrigin + ${p[0].a}`) : NaN) - t0).toFixed(0) / 1000 * SPEED, clips: p.length, waits_s: waits,
    waited_s: +waits.reduce((n, [, g]) => n + g, 0).toFixed(1), buffer_s: { first: at(0), middle_min: Math.min(...later), most: Math.max(...buffer.map((x) => x[1])) }, asked_twice: twice.length }));
  const work = q.filter((x) => x.done).sort((x, y) => x.done - y.done); // how busy the one voice slot was
  const busy = work.reduce((n, x, i) => n + x.done - Math.max(x.at, i ? work[i - 1].done : 0), 0) * SPEED / 1000;
  console.log("INFO " + JSON.stringify({ name, voice_work_s: Math.round(busy), voice_needed_s: Math.round(work.reduce((n, x) => n + x.text.length / 15.2 * RTF, 0)), parts: work.length, stopped: q.length - work.length }));
  ok(`${name}: everything in order, each once`, heard.join() === expected.join(), heard.join() === expected.join() ? "" : heard);
  off.sort((x, y) => x - y);
  if (off.length > 5) ok(`${name}: the shown time is what can really be heard`, off[Math.floor(off.length * 0.8)] <= 15, { looks: off.length, median_off_s: off[off.length >> 1], p80_off_s: off[Math.floor(off.length * 0.8)] });
  ok(`${name}: no part's voice generated twice`, !twice.length, twice.slice(0, 3));
  return { waits, buffer, p, most: Math.max(...buffer.map((x) => x[1])) };
}
const seq = (n, from = 1) => Array.from({ length: n - from + 1 }, (_, i) => from + i);
/** Clips carry a page's first words or not: the number is the last "Page n" said so far. */
const counter = (re) => (l) => { let n = 0; return l.map((x) => { const f = re.exec(x.text); return f ? (n = +f[1]) : n; }); };
const now = () => Date.now() / 1000;
const requests = async (name, t) => { console.log("INFO beside: " + JSON.stringify(((await b.evaluate("window.__voice.beside")) ?? []).map((x) => [Math.round((x.at / 1000 - t) * SPEED), Math.round(x.took / 1000 * SPEED), x.got]))); const l = (await J("/__e2e/started")).filter((x) => x.book === name && x.at > t); const by = new Map(); l.forEach((x) => { const k = x.at.toFixed(2); by.set(k, [...(by.get(k) ?? []), x.page]); });
  console.log("INFO sent (story seconds after Play: pictures) " + [...by].map(([k, p]) => `${Math.round((+k - t) * SPEED)}: ${p[0]}-${p.at(-1)}`).join(", ")); return { pages: l.map((x) => x.page), requests: new Set(l.map((x) => `${x.at.toFixed(2)}|${x.with}`)).size }; };

try {
  await b.send("Page.navigate", { url: `${web}/` }); await sleep(1500);
  if (ONLY.includes("magic")) {
    await plan({ narration_extra: { book: "magic-copy-paste", paras: PARAS } });
    await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(1500);
    await b.evaluate(`(async () => { const dt = new DataTransfer(); let h = "";
      for (let i = 1; i <= ${N}; i++) { const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 72px sans-serif"; g.fillText("VOICE " + i, 60, 260 + 30 * (i % 22));
        dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" })); h += '<img src="https://example.invalid/v' + i + '.png">'; }
      dt.setData("text/html", h); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
    if (!(await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))))) throw new Error("chapter not saved");
    await until(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus`)) === "available");
    if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("magic-ai");
    await sleep(4000); await clean(); const t = now();
    await click("magic-play"); const t0 = Date.now();
    const r = await listen("magic", t0, seq(N), counter(/Page (\d+)\./));
    const q = await requests("magic-copy-paste", t);
    console.log("INFO magic " + JSON.stringify(q));
    ok("magic: every picture asked for once", new Set(q.pages).size === q.pages.length && q.pages.length === N, q);
    ok("magic: once two answers are there the voice never waits", r.waits.every(([p]) => p <= 17), r.waits);
    // Two requests at a time bring 16 pictures (133 s of speech) per 77 s, so it grows by about 56 s each time: a short chapter ends before 3 minutes are full.
    ok("magic: 3 to 6 minutes of finished audio, where the chapter has that much", r.most >= Math.min(180, 0.28 * N * 8.3) && r.most <= 420, r.most);
  }
  const story = async (id, o) => {
    await plan({ narration_extra: { book: id, paras: PAGE }, ...o });
    await b.send("Page.navigate", { url: `${web}/story/${id}` }); await sleep(3000); await clean(); const t0 = Date.now();
    if (!(await press("AI narrate story")) && !(await press("Continue AI story"))) throw new Error("no start button: " + (await text()).slice(0, 400));
    return t0;
  };
  if (ONLY.includes("story")) {
    const t = now(); const t0 = await story(book, {});
    const r = await listen("story", t0, seq(24), counter(/Page (\d+)\./)); const q = await requests(book, t);
    ok("story: every page asked for once", new Set(q.pages).size === q.pages.length && q.pages.length === 24, q);
    ok("story: once two answers are there the voice never waits", r.waits.every(([p]) => p <= 17), r.waits);
    // Two requests at a time bring 16 pictures (133 s of speech) per 77 s, so it grows by about 56 s each time: a short chapter ends before 3 minutes are full.
    ok("story: 3 to 6 minutes of finished audio, where the chapter has that much", r.most >= 180 && r.most <= 420, r.most);
  }
  if (ONLY.includes("missing")) {
    await story(book2, { refuse: [5], delay: 1 }); await listen("missing", Date.now(), seq(4), counter(/Page (\d+)\./));
    // Page 5 is refused by Gemini: reading stops there; its raw text is read only when asked for.
    const there = await until(async () => (await b.evaluate(`!!document.querySelector("[data-testid=read-own-text]")`)));
    const before = (await played()).length; await sleep(3000);
    ok("story: a page without narration stops reading and says so", there && (await text("[data-testid=ai-prepare-error]")).includes("Reading stopped here"), (await text("[data-testid=ai-prepare-error]")).slice(0, 200));
    ok("story: its raw text is not read unasked", (await played()).length === before, (await played()).slice(before));
    ok("story: the place is saved", (await J(`/api/story/progress/${book2}`)).current_page === 5 || (await text()).includes("Page 5"), "");
    await click("skip-missing");
    ok("story: 'Go on' reads page 6", await until(async () => (await played()).slice(before).some((x) => /Page 6\./.test(x.text)), 60000), (await played()).slice(before).map((x) => x.text.slice(0, 30)));
    await until(async () => (await played()).some((x) => /Page 8\./.test(x.text)), 60000);
    await click("story-stop"); await sleep(500);
    while (!(await b.evaluate(`!!document.querySelector("[data-testid=read-own-text]")`)) && (await press("Prev"))) await sleep(400);
    const old = (await played()).length; await click("read-own-text");
    ok("story: asked for, the page's own text is read", await until(async () => (await played()).slice(old).some((x) => /page 5$/i.test(x.text)), 15000), (await played()).slice(old).map((x) => x.text));
    await click("story-stop"); await sleep(500);
    // (Capitals reach the voice in small letters since 25 Dec: otherwise it spells some of them.)
    // The Manga Reader reads what Story Mode saved; page 5 has none.
    await plan(); await b.send("Page.navigate", { url: `${web}/reader/${book2}` }); await sleep(3000); await clean();
    await b.evaluate(`document.querySelector("[aria-label=Fullscreen]")?.click(); 1`); await sleep(1500);
    const t0 = Date.now(); const started = await until(() => click("fs-play"), 8000);
    if (!started) ok("reader: narration starts", false, "no fullscreen controls in this browser");
    else {
      const from = await until(async () => (await played()).length > 0, 20000) ? +/Page (\d+)\./.exec((await played())[0].text)?.[1] : 0;
      console.log("INFO reader own text " + JSON.stringify(await J(`/api/story/session/${book2}/segments`).catch(String)).slice(0, 700)); await listen("reader", t0, seq(4, from), counter(/Page (\d+)\./), { ms: 90000 });
      ok("reader: stops at the page without AI narration and offers the choice", await until(async () => b.evaluate(`!!document.querySelector("[data-testid=fs-own-text]")`), 15000), await text("[data-testid=fs-narration-note]"));
      const old = (await played()).length; await sleep(1500);
      ok("reader: silent until something is chosen", (await played()).length === old);
      await click("fs-own-text");
      ok("reader: asked for, the page's own text is read", await until(async () => (await played()).slice(old).some((x) => /page 5$/i.test(x.text)), 15000), (await played()).slice(old).map((x) => x.text));
    }
  }
  if (ONLY.includes("books")) {
    await plan(); await set("tts_engine", "mithi");
    await b.send("Page.navigate", { url: `${web}/books` }); await sleep(1500);
    const root = (await b.send("DOM.getDocument", {})).result.root;
    const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
    await b.send("DOM.setFileInputFiles", { nodeId, files: [epub] });
    if (!(await until(async () => (await text()).includes("Section 1 begins.")))) throw new Error("book not opened");
    await sleep(1500); await clean(); const t0 = Date.now(); await click("book-play");
    const key = (l) => l.map((x) => { const m = /Section (\d+) (begins|ends)/.exec(x.text); return m ? +m[1] * 2 - (m[2] === "begins" ? 1 : 0) : 0; });
    const r = await listen("books", t0, seq(12), key, { ms: 90000 });
    ok("books: across sections without waiting for the voice", r.waits.length === 0, r.waits);
    // Stop keeps what is made: Play again needs nothing new for this paragraph.
  }
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 700)); } finally { await set("tts_engine", "browser"); await set("narration_rate", 1); await plan({ delay: 0.5, delay_magic: 0, real_gate: false }); b.close(); }
console.log(fails ? `${fails} voice store checks failed` : "all voice store checks passed");
process.exit(fails ? 1 : 0);
