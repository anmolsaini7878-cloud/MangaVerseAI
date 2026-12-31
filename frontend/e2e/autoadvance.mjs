// Real-browser regression: automatic AND manual page movement during REAL
// audio playback (Mithi local voice → <audio>), for one language.
// Book: 8 pages, no OCR except page 5; AI narration saved for pages 1-2 only.
// AI preparation of page 3 is slow and then FAILS after page 2 has finished
// (the owner's real situation: preparation stops while the reader waits).
// Fake Gemini only (no network, no quota).
// Args: book api lang(en|hi)
import { launch, sleep } from "./cdp.mjs";
const web = `http://127.0.0.1:${process.env.MV_E2E_AI_FRONTEND_PORT || 5183}`;
const [book, api, lang] = process.argv.slice(2);
const TOTAL = 8;
const J = (u, m = "GET", body) => fetch(u, { method: m, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
for (const [k, v] of [["tts_engine", "mithi"], ["mithi_language", lang], ["mithi_voice", "charvi"], ["narration_language", lang]])
  await J(`${web}/api/settings/${k}`, "PUT", { key: k, value: v });
// Slow + failing preparation of page 3 (fails ~9 s after the book opens).
await J(`${api}/__e2e/config`, "POST", { delay: 5, refuse: [3] });
await J(`${api}/api/story/progress/${book}`, "PUT", { manga_id: book, current_segment: 0, total_segments: 2, completed: false }).catch(() => 0);

const b = await launch({ port: 9343 });
let fails = 0;
const ok = (name, cond, info) => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + `[${lang}] ` + name + " — " + info); };
await b.send("Page.navigate", { url: `${web}/` }); await sleep(800);
await b.evaluate(`localStorage.setItem("mv-story-intro-hidden","1")`);
// Record every real audio element: which page's text it is, play/ended/stop.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__aud = []; window.__urlText = {}; const T0 = performance.now(); window.__T0 = T0;
  const of = window.fetch;
  window.fetch = async (u, o) => { const r = await of(u, o);
    try { if (String(u).includes("/api/tts/mithi/synthesize") && o && o.body) { const body = JSON.parse(o.body); const j = await r.clone().json();
      const url = j.url || j.audio_url || ""; if (url) window.__urlText[url.split("/").pop()] = body.text; } } catch {}
    return r; };
  const op = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    const el = this; const key = (el.src || "").split("/").pop(); const rec = { key, start: performance.now() - T0, end: null, how: null };
    if (!el.__mv) { el.__mv = true;
      el.addEventListener("ended", () => { const r = el.__rec; if (r && !r.end) { r.end = performance.now() - T0; r.how = "ended"; } });
      el.addEventListener("pause", () => { const r = el.__rec; if (r && !r.end && !el.ended) { r.end = performance.now() - T0; r.how = "stopped"; } }); }
    if (!el.__rec || el.__rec.key !== key || el.__rec.end) { el.__rec = rec; window.__aud.push(rec); }
    (window.__els ||= new Set()).add(el);
    return op.call(this); };
  // What is REALLY audible: elements whose playback position advances.
  window.__maxAudible = 0; window.__overlapAt = [];
  setInterval(() => { let n = 0;
    for (const el of window.__els || []) { const t = el.currentTime; if (!el.paused && !el.ended && el.__lastT !== undefined && t > el.__lastT) n++; el.__lastT = t; }
    if (n > 1) window.__overlapAt.push(Math.round(performance.now() - T0));
    window.__maxAudible = Math.max(window.__maxAudible, n); }, 100);
` });
await b.send("Page.navigate", { url: `${web}/story/${book}` });
await b.waitFor(`/Page [0-9]+ \\/ [0-9]+/.test(document.body.innerText)`, "story page", 30000);
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el) return "missing"; if (el.disabled) return "disabled"; el.click(); return "ok"; })()`);
const pg = async () => { const t = await b.evaluate("document.body.innerText"); if (t.includes("End of story")) return "END"; const m = t.match(/Page ([0-9]+) \/ ([0-9]+)/); return m ? +m[1] : "?"; };
const audio = () => b.evaluate(`JSON.stringify(window.__aud.map((a) => ({ ...a, text: window.__urlText[a.key] || "?" })))`).then(JSON.parse);
const pageOf = (t) => +((t.match(/Page ([0-9]+)/i) || [])[1] || 0);
const dedupe = (xs) => xs.filter((x, i) => i === 0 || xs[i - 1] !== x);
const tl = [];
// Owner's rule of 24 Dec: at a page without narration reading STOPS and the
// reader decides. Here it always decides "go on" (and that is counted).
const skips = [];
const goOn = async (p) => { if (await b.evaluate(`(() => { const e = document.querySelector("[data-testid=skip-missing]"); if (!e || e.disabled) return false; e.click(); return true; })()`)) skips.push(p); };
const watchUntil = async (cond, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const p = await pg(); if (p === 3) await goOn(p); if (tl[tl.length - 1] !== p) tl.push(p); if (cond(p)) return true; await sleep(120); } return false; };
const overlaps = (list) => { let n = 0; for (let i = 0; i < list.length; i++) for (let j = i + 1; j < list.length; j++) { const a = list[i], c = list[j]; const ae = a.end ?? 1e12, ce = c.end ?? 1e12; if (a.start < ce - 30 && c.start < ae - 30) n++; } return n; };

ok("story counts the whole book", (await pg()) === 1 && (await b.evaluate("document.body.innerText")).includes(`/ ${TOTAL}`), `Page ${await pg()} / ${TOTAL}`);

// ---- A. Automatic: Play once, touch nothing. Pages 1-2 have AI text; page 3's
// preparation fails while the reader waits; reading stops there and says so, and
// after "Go on" 4-8 are read; the end screen comes only after page 8.
// The browser allows sound only after a click, so Play is pressed once (22 Dec).
await click("▶ Play");
console.log("mode button:", await b.evaluate(`[...document.querySelectorAll("button")].map((x) => x.innerText.trim()).find((t) => /^(Auto|Manual)/.test(t))`));
const t0 = Date.now();
let banner = "";
let onLast = null; // saved progress while the last page is being read: not "completed" (23 Dec: a refresh there went back to page 1)
const reachedEnd = await watchUntil((p) => {
  void b.evaluate(`[...document.querySelectorAll('[data-testid="ai-prepare-error"]')].map((x) => x.innerText).join(" ")`).then((t) => { if (t) banner = t; });
  if (p === TOTAL && !onLast) onLast = new Promise((r) => setTimeout(r, 700)).then(() => fetch(`${web}/api/story/progress/${book}`)).then((r) => r.json()).catch((e) => ({ error: String(e) }));
  return p === "END"; }, 90000);
const lastSaved = await onLast;
ok("A. a refresh on the last page comes back to it", lastSaved?.current_page === TOTAL && lastSaved.completed === false, JSON.stringify(lastSaved));
// The save is sent as the end screen appears, so it may still be on its way.
let atEnd = null; const tEnd = Date.now();
while (Date.now() - tEnd < 3000) { atEnd = await (await fetch(`${web}/api/story/progress/${book}`)).json(); if (atEnd.completed) break; await sleep(50); }
ok("A. finished only at the end screen", atEnd?.completed === true, `saved after ${Date.now() - tEnd} ms ${JSON.stringify(atEnd)}`);
const aud = await audio();
ok("A. automatic: plays every page in order and ends only after the last page",
  reachedEnd && tl.join("→") === "1→2→3→4→5→6→7→8→END", `${tl.join("→")} in ${((Date.now() - t0) / 1000).toFixed(0)}s`);
ok("A. stopped at page 3 once, went on only when asked", skips.join() === "3", skips.join());
const finished = dedupe(aud.map((a) => pageOf(a.text)));
ok("A. real audio: every page with text (all but page 3, which Gemini refused) played to its natural end, in order, once each, nothing cut",
  JSON.stringify(finished) === "[1,2,4,5,6,7,8]" && aud.every((a) => a.how === "ended"),
  aud.map((a) => `p${pageOf(a.text)}:${a.how}`).join(","));
const maxA = await b.evaluate("window.__maxAudible");
ok("A. never more than one voice audible at a time", maxA <= 1, `max simultaneously audible: ${maxA}`);


// ---- B. Manual during playback.
await click("↺ Start again from page 1"); await sleep(1500);
await b.evaluate("window.__aud.length = 0; window.__maxAudible = 0; window.__overlapAt = []");
tl.length = 0;
const r1 = await click("▶ Play"); await sleep(150);
const r2 = await click("Next");                       // while page 1's audio is LOADING
await sleep(2000); const afterLoadingNext = await pg();
await b.waitFor(`window.__aud.some((a) => !a.end)`, "page 2 audio playing", 15000).catch(() => 0);
await sleep(400);
await click("◀ Prev"); await sleep(1200); const afterPrev = await pg();   // while page 2 PLAYS
await b.waitFor(`window.__aud.some((a) => !a.end)`, "page 1 audio playing", 15000).catch(() => 0);
for (let i = 0; i < 3; i++) { await click("Next"); await sleep(120); }  // repeated Next
await sleep(1500); const afterNext3 = await pg();
for (let i = 0; i < 2; i++) { await click("◀ Prev"); await sleep(120); } // repeated Prev
const mark = await b.evaluate("performance.now() - window.__T0");
await sleep(1500); const afterPrev2 = await pg();
ok("B. manual Next/Prev work during loading and playback, repeated presses land on the right page",
  r2 === "ok" && afterLoadingNext === 2 && afterPrev === 1 && afterNext3 === 4 && afterPrev2 === 2,
  `Next(loading)→${afterLoadingNext}, Prev(playing)→${afterPrev}, Next×3→${afterNext3}, Prev×2→${afterPrev2}`);
// After manual moves, automatic advancing resumes from page 2 with no double jumps.
tl.length = 0; tl.push(afterPrev2);
const end2 = await watchUntil((p) => p === "END", 90000);
ok("B. automatic advancing resumes after manual moves, no double jumps, ends after page 8",
  end2 && tl.join("→") === "2→3→4→5→6→7→8→END", tl.join("→"));
const aud2 = await audio();
const tail = aud2.filter((a) => a.start >= mark - 1500 && pageOf(a.text) && (pageOf(a.text) !== 2 || a.start >= mark - 1500));
const tailRun = dedupe(aud2.filter((a) => a.start >= mark).map((a) => pageOf(a.text)));
const maxB = await b.evaluate("window.__maxAudible");
ok("B. real audio: interrupted pages go silent at once (never two voices); after the last manual move the pages from 2 on play fully",
  maxB <= 1 && tailRun.join(",") === "2,4,5,6,7,8" && aud2.filter((a) => a.start >= mark).every((a) => a.how === "ended"),
  `max audible ${maxB}; after last move: ${aud2.filter((a) => a.start >= mark).map((a) => `p${pageOf(a.text)}:${a.how}`).join(",")}; before: ${aud2.filter((a) => a.start < mark).map((a) => `p${pageOf(a.text)}:${a.how}`).join(",")}; ${tail.length}`);
ok("AI failure is explained (not silent)", /could not be prepared/i.test(banner), banner.slice(0, 160) || "(no banner)");
// No beep/click when a page turns: every clip the browser played starts silent
// (the voice used to begin each clip with a ~10 ms full-scale burst).
const clicks = await b.evaluate(`(async () => {
  const srcs = [...new Set([...(window.__els || [])].map((e) => e.src).filter(Boolean))];
  const out = [];
  for (const u of srcs) {
    const buf = new DataView(await (await fetch(u)).arrayBuffer());
    let off = 12, data = -1, sr = 24000, ch = 1;
    while (off + 8 <= buf.byteLength) { const id = String.fromCharCode(buf.getUint8(off), buf.getUint8(off+1), buf.getUint8(off+2), buf.getUint8(off+3)); const sz = buf.getUint32(off + 4, true);
      if (id === "fmt ") { ch = buf.getUint16(off + 10, true); sr = buf.getUint32(off + 12, true); }
      if (id === "data") { data = off + 8; break; } off += 8 + sz + (sz & 1); }
    let peak = 0; const n = Math.floor(sr * 0.01) * ch;
    for (let i = 0; i < n && data >= 0; i++) peak = Math.max(peak, Math.abs(buf.getInt16(data + 2 * i, true)) / 32768);
    out.push(peak);
  }
  return out;
})()`);
ok("no beep at page turns: every played clip starts silent (first 10 ms)",
  clicks.length > 0 && clicks.every((p) => p < 0.01), `${clicks.length} clips, loudest start ${Math.max(0, ...clicks).toFixed(3)}`);
ok("no page errors", b.errors.length === 0, JSON.stringify(b.errors).slice(0, 300));
b.close(); process.exit(fails ? 1 : 0);
