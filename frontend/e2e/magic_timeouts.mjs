// Real-browser check: Magic Copy-Paste never waits forever. Three waits that
// had no limit are forced to hang (with short test limits via localStorage
// "mv.timeouts"), against the isolated FAKE-Gemini backend and the real local
// Mithi voice. For each: a clear failure at the right place, nothing after it
// spoken, nothing marked finished, background preparation stopped, and Retry
// continues from the same place with no repeat and no second Gemini request.
//   A. a picture request that answers too late (fake Gemini slower than the limit): since the recovery
//      of 23 Dec this does not end narration - it waits, uses the late answer and goes on by itself
//   B. a voice request that never answers (the page's request hangs)
//   C. audio that "plays" but never moves (stalled player)
// Usage: node magic_timeouts.mjs <web> <api>  (run by e2e_run_all.py, MV_E2E_ONLY_MAGIC_TIMEOUTS=1)
import { launch, sleep } from "./cdp.mjs";
const [web, api] = process.argv.slice(2);
const b = await launch({ port: 9367 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const ev = (x) => b.evaluate(x);
const click = (sel) => ev(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(200); } return false; };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
const fake = (cfg) => fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(cfg) });
const pictureCalls = async () => (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).filter((c) => c.page !== undefined).length;

const LIMITS = { pictureMs: 2500, voiceRequestMs: 2500, audioStallMs: 2000, namesMs: 3000, textPrepMs: 30000 };
await put("tts_engine", "mithi"); await put("mithi_language", "hi"); await put("mithi_voice", "satvik");
await put("narration_language", "hi"); await put("response_language", "hi");
await fake({ delay: 0.3, fail_once: [] });
await fetch(`${web}/api/tts/mithi/warmup?lang=hi`, { method: "POST" });

// Page-side controls: short limits; a fetch wrapper that can hang the voice
// request of one paragraph (until the app aborts it) and records every voice
// request; a player wrapper that can stall one paragraph's audio and records
// what really played (src -> text through the voice responses).
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  try { if (!sessionStorage.getItem("mt.custom")) localStorage.setItem("mv.timeouts", ${JSON.stringify(JSON.stringify(LIMITS))}); } catch { /* about:blank */ }
  window.__ctl = { hang: null, stall: null };
  window.__voice = []; window.__srcText = {}; window.__played = [];
  const of = window.fetch.bind(window);
  window.fetch = (i, init) => {
    const u = typeof i === "string" ? i : i.url;
    if (!u.includes("/api/tts/mithi/synthesize") || !init || !init.body) return of(i, init);
    let text = ""; try { text = JSON.parse(init.body).text || ""; } catch {}
    const rec = { text, t0: Date.now(), aborted: false, hung: false };
    window.__voice.push(rec);
    if (window.__ctl.hang && text.toUpperCase().includes(window.__ctl.hang)) {
      rec.hung = true;
      return new Promise((_, rej) => {
        const sig = init.signal;
        const stop = () => { rec.aborted = true; rec.t1 = Date.now(); rej(new DOMException("aborted", "AbortError")); };
        if (sig) { if (sig.aborted) stop(); else sig.addEventListener("abort", stop, { once: true }); }
      });
    }
    return of(i, init).then(async (r) => { try { const j = await r.clone().json(); if (j.audio_url) window.__srcText[new URL(j.audio_url, location.href).pathname] = text; } catch {} return r; });
  };
  const P = HTMLMediaElement.prototype, realPlay = P.play;
  const pausedDesc = Object.getOwnPropertyDescriptor(P, "paused");
  Object.defineProperty(P, "paused", { configurable: true, get() { return this.__stalled ? !!this.__stallPaused : pausedDesc.get.call(this); } });
  const realPause = P.pause;
  P.pause = function () { if (this.__stalled) this.__stallPaused = true; return realPause.call(this); };
  P.play = function () {
    const text = window.__srcText[new URL(this.src, location.href).pathname] || "";
    if (window.__ctl.stall && text.toUpperCase().includes(window.__ctl.stall)) { this.__stalled = true; this.__stallPaused = false; window.__played.push({ text, stalled: true }); return Promise.resolve(); }
    if (!this.__rec) { this.__rec = 1; this.addEventListener("ended", () => window.__played.push({ text, ended: true })); }
    return realPlay.call(this);
  };
` });

async function pasteChapter(html, pictures) {
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2000);
  await ev(`(async () => {
    const dt = new DataTransfer();
    for (const name of ${JSON.stringify(pictures)}) {
      const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
      const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
      g.font = "bold 64px sans-serif"; g.fillText(name.toUpperCase(), 40, 220);
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], name + ".png", { type: "image/png" }));
    }
    dt.setData("text/html", ${JSON.stringify(html)});
    document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
  })()`);
  await waitFor(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await ev("location.pathname")), 30000);
  await waitFor(async () => (await ev(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available", 30000);
  if (!(await ev(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("[data-testid=magic-ai]");
  await sleep(400);
}
const progress = () => ev(`document.querySelector("[data-testid=magic-progress]")?.innerText ?? ""`);
const failureBox = () => ev(`(() => { const f = document.querySelector("[data-testid=magic-narration-failure]"); return f ? { stage: f.dataset.stage, text: f.innerText } : null; })()`);
// Capitals reach the voice in small letters since 25 Dec (it would spell some of them): compared without case.
const played = () => ev("JSON.stringify(window.__played)").then(JSON.parse).then((l) => l.map((x) => ({ ...x, text: x.text.toUpperCase() })));
const finished = async () => { const p = await progress(); const m = p.match(/^(\d+) of (\d+)/); return !!m && m[1] === m[2] && !/reading|playing|preparing|getting|waiting|recover/.test(p) && !(await failureBox()); };

const ONLY = (process.env.MV_MT_ONLY || "ABCD").toUpperCase();
// ---------- A. picture request answers too late ----------
if (ONLY.includes("A")) {
  // Only the picture limit is under test here. The voice is the real one: on a busy computer it needs more than
  // the 2.5 s of part B, and the app then rightly stops with a voice failure (reproduced 30 Dec with 16 busy
  // processes: exactly the three checks that had failed once before). It gets the app's own limits.
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(1500);
  await ev(`sessionStorage.setItem("mt.custom", "1"); localStorage.setItem("mv.timeouts", ${JSON.stringify(JSON.stringify({ pictureMs: LIMITS.pictureMs, textPrepMs: LIMITS.textPrepMs }))})`);
  await pasteChapter('<p>ALPHA opens the chapter.</p><img src="https://example.invalid/pa.png"><p>BRAVO follows the first picture.</p><img src="https://example.invalid/pb.png"><p>CHARLIE ends it.</p>', ["pa", "pb"]);
  const c0 = await pictureCalls();
  await fake({ delay: 6 }); // each picture takes 6 s; the limit is 2.5 s
  await ev("window.__played = []; window.__voice = []");
  await click("[data-testid=magic-play]");
  await waitFor(async () => (await played()).some((x) => x.text.includes("ALPHA") && x.ended), 20000);
  await sleep(1000);
  const during = await played();
  ok("A: a late picture: nothing after it is read, nothing is called finished", !during.some((x) => /BRAVO|CHARLIE/.test(x.text)) && !(await finished()), JSON.stringify(during.map((x) => x.text.slice(0, 22))));
  ok("A: the wait is said on the screen", /recover|preparing|getting picture/i.test(await progress()), await progress());
  const done = await waitFor(finished, 90000);
  ok("A: it goes on by itself to the end, without a failure message", done && !(await failureBox()), (await progress()) + " " + JSON.stringify(await failureBox()));
  const order = (await played()).map((x) => /ALPHA|BRAVO|CHARLIE|PAGE 1|PAGE 2/.exec(x.text)?.[0]).filter(Boolean);
  ok("A: everything once and in order", order.join() === "ALPHA,PAGE 1,BRAVO,PAGE 2,CHARLIE", order.join());
  await sleep(1500);
  ok("A: no second Gemini request for a late picture (its saved answer is used)", (await pictureCalls()) - c0 === 2, `picture requests: ${(await pictureCalls()) - c0}`);
  await fake({ delay: 0.3 });
  await ev(`sessionStorage.removeItem("mt.custom"); localStorage.setItem("mv.timeouts", ${JSON.stringify(JSON.stringify(LIMITS))})`);
}

// ---------- B. voice request never answers ----------
if (ONLY.includes("B")) {
  // Long enough for the real voice of the other paragraphs on a slow computer (1 Jan: 2.5 s was not, and the
  // first paragraph already stopped), still far below the app's own limit.
  const HANG_MS = 12000;
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(500);
  await ev(`sessionStorage.setItem("mt.custom", "1"); localStorage.setItem("mv.timeouts", ${JSON.stringify(JSON.stringify({ ...LIMITS, voiceRequestMs: HANG_MS }))})`);
  await pasteChapter('<p>DELTA is the first paragraph.</p><p>ECHO is the second paragraph.</p><p>FOXTROT is the third paragraph.</p>', []);
  await ev(`window.__ctl.hang = "ECHO"; window.__played = []; window.__voice = []`);
  await click("[data-testid=magic-play]");
  const stopped = await waitFor(async () => !!(await failureBox()), 90000);
  const f = await failureBox();
  ok("B: a voice part that never arrives stops narration with a voice failure", stopped && f?.stage === "audio", JSON.stringify(f));
  const v = await ev("JSON.stringify(window.__voice)").then(JSON.parse);
  const hung = v.filter((x) => x.hung);
  ok("B: every hanging voice request was stopped by the app (aborted), none left open", hung.length >= 1 && hung.every((x) => x.aborted), JSON.stringify(hung.map((x) => ({ waited: x.t1 - x.t0, aborted: x.aborted }))));
  // One asked ahead may be handed over to the paragraph's own request before its limit (the server still finishes and keeps it).
  ok("B: the one waited for was stopped at the limit (not earlier), none later", hung.every((x) => x.t1 - x.t0 < HANG_MS + 3500) && hung.at(-1)?.t1 - hung.at(-1)?.t0 >= HANG_MS - 100);
  await sleep(1000);
  const pB = await played();
  ok("B: the first paragraph was read; nothing from the failed one on", pB.some((x) => x.text.includes("DELTA") && x.ended) && !pB.some((x) => /ECHO|FOXTROT/.test(x.text)), JSON.stringify(pB.map((x) => x.text.slice(0, 22))));
  ok("B: not 'reading' and not finished after the failure", !(await progress()).includes("reading") && !(await finished()), await progress());
  // The limit was under test up to here, and only the stall limit in C: the real voice gets time enough.
  await ev(`window.__ctl.hang = null; window.__played = []; localStorage.setItem("mv.timeouts", ${JSON.stringify(JSON.stringify({ ...LIMITS, voiceRequestMs: 90000 }))})`);
  await click("[data-testid=magic-narration-retry]");
  const done = await waitFor(finished, 120000);
  const pR = await played();
  ok("B: Retry reads on from the failed paragraph to the end", done, await progress());
  ok("B: …without repeating the first paragraph, each part once", !pR.some((x) => x.text.includes("DELTA")) && pR.filter((x) => x.text.includes("ECHO")).length >= 1 && pR.some((x) => x.text.includes("FOXTROT")) && new Set(pR.map((x) => x.text)).size === pR.length, JSON.stringify(pR.map((x) => x.text.slice(0, 22))));
}

// ---------- C. audio that never moves ----------
if (ONLY.includes("C")) {
  await pasteChapter('<p>GOLF is the first paragraph.</p><p>HOTEL is the second paragraph.</p><p>INDIA is the third paragraph.</p>', []);
  await ev(`window.__ctl.stall = "HOTEL"; window.__played = []`);
  const t0 = Date.now();
  await click("[data-testid=magic-play]");
  const stopped = await waitFor(async () => !!(await failureBox()), 90000);
  const f = await failureBox();
  ok("C: stalled audio stops narration with a voice failure (no endless 'reading')", stopped && f?.stage === "audio", JSON.stringify(f));
  const pC = await played();
  ok("C: the first paragraph finished; the stalled one is not counted as read; nothing after it", pC.some((x) => x.text.includes("GOLF") && x.ended) && pC.some((x) => x.text.includes("HOTEL") && x.stalled) && !pC.some((x) => x.text.includes("HOTEL") && x.ended) && !pC.some((x) => x.text.includes("INDIA")), JSON.stringify(pC));
  ok("C: not 'reading' and not finished after the failure", !(await progress()).includes("reading") && !(await finished()), await progress());
  await ev(`window.__ctl.stall = null; window.__played = []`);
  await click("[data-testid=magic-narration-retry]");
  const done = await waitFor(finished, 120000);
  const pR = await played();
  ok("C: Retry plays the stalled paragraph and the rest, without repeating the first", done && !pR.some((x) => x.text.includes("GOLF")) && pR.some((x) => x.text.includes("HOTEL") && x.ended) && pR.some((x) => x.text.includes("INDIA") && x.ended), JSON.stringify(pR.map((x) => x.text.slice(0, 22))));
  console.log(`INFO C total ${Date.now() - t0} ms`);
}

// ---------- D. pausing is never a stall ----------
if (ONLY.includes("D")) {
  // Only the stall limit is under test here: give the real voice a realistic
  // time to generate this long paragraph (2.5 s is too short for it, and that
  // limit would stop it before any audio plays).
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(1500);
  await ev(`sessionStorage.setItem("mt.custom", "1"); localStorage.setItem("mv.timeouts", ${JSON.stringify(JSON.stringify({ ...LIMITS, voiceRequestMs: 90000 }))})`);
  await pasteChapter('<p>JULIET is a longer first paragraph so that there is time to pause it in the middle while it is being read aloud by the voice.</p><p>KILO is the second paragraph.</p>', []);
  await ev(`(() => { window.__played = []; window.__dlog = []; const t0 = performance.now(); const T = () => Math.round(performance.now() - t0);
    const P = HTMLMediaElement.prototype, rp = P.pause, rpl = P.play;
    P.pause = function () { window.__dlog.push([T(), "pause()", Math.round(this.currentTime * 100) / 100]); return rp.call(this); };
    P.play = function () { window.__dlog.push([T(), "play()", this.src.slice(-14)]); window.__lastAudio = this;
      if (!this.__dl) { this.__dl = 1; for (const e of ["playing", "pause", "ended", "error", "waiting", "canplay", "loadedmetadata"]) this.addEventListener(e, () => window.__dlog.push([T(), "ev:" + e, Math.round(this.currentTime * 100) / 100])); }
      return rpl.call(this); };
    const btn = () => document.querySelector("[data-testid=magic-pause]") ? "P" : document.querySelector("[data-testid=magic-resume]") ? "R" : "-";
    window.__dtick = setInterval(() => { const a = window.__lastAudio; window.__dlog.push([T(), "tick", btn(), !!document.querySelector("[data-testid=magic-narration-failure]"), a ? Math.round(a.currentTime * 100) / 100 : null, a ? a.paused : null, a ? a.readyState : null]); }, 250);
  })()`);
  await click("[data-testid=magic-play]");
  // Pause once this paragraph's audio has really moved for a while.
  const moving = await waitFor(async () => (await ev(`(window.__lastAudio && window.__lastAudio.currentTime > 1.0 && !!document.querySelector("[data-testid=magic-pause]"))`)), 60000);
  const clicked = moving && (await click("[data-testid=magic-pause]"));
  await ev(`window.__dlog.push(["CLICK pause", ${clicked}])`);
  ok("D: paused in the middle of a playing paragraph", clicked, "audio moving: " + moving);
  await sleep(LIMITS.audioStallMs * 2 + 1000); // paused much longer than the stall limit
  const log = await ev("JSON.stringify(window.__dlog.filter((x) => x[1] !== 'tick' || x[3]).slice(0, 40))");
  ok("D: a pause longer than the stall limit is not reported as a failure", !(await failureBox()), "log: " + log);
  await click("[data-testid=magic-resume]");
  const done = await waitFor(finished, 90000);
  ok("D: after resuming, narration finishes normally", done, await progress());
  await ev("clearInterval(window.__dtick)");
}

await b.close();
if (fails) process.exitCode = 1;
console.log(fails ? `FAIL magic_timeouts: ${fails} check(s) failed` : "PASS magic_timeouts: all checks passed");
