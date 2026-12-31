// Measurement (not pass/fail): when does narration become AUDIBLE, Story Mode
// (Manga Reader AI narration) vs Magic Copy-Paste, with the REAL local Mithi
// voice and the FAKE Gemini (fixed delay; no network, no quota). Equivalent
// content: six pages lettered "KAEL PAGE n / THE STORY GOES ON" in both.
// One scenario per run (fresh isolated data, so no audio cache is shared):
//   MV_BENCH_SCENARIO=A  Play pressed as soon as the chapter is open
//   MV_BENCH_SCENARIO=B  chapter open 3 s first, then Play
//   MV_BENCH_ORDER=story-first | magic-first
// Usage (via e2e_run_all.py, MV_E2E_ONLY_BENCH_NARRATION=1): node bench_narration.mjs <web> <book> <api>
import { launch, sleep } from "./cdp.mjs";

const [web, book, api] = process.argv.slice(2);
const SCEN = process.env.MV_BENCH_SCENARIO || "A";
const ORDER = (process.env.MV_BENCH_ORDER || "story-first").split("-")[0];
const WAIT_BEFORE_PLAY = SCEN === "B" ? 3000 : 0;
const b = await launch({ port: 9366 });
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
const waitFor = async (fn, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(150); } return false; };
const ev = (x) => b.evaluate(x);
const T0 = Date.now();
const step = (m) => process.env.MV_BENCH_TRACE && console.log(`INFO +${((Date.now() - T0) / 1000).toFixed(1)}s ${m}`);
await put("tts_engine", "mithi"); await put("mithi_language", "hi"); await put("mithi_voice", "satvik");
await put("narration_language", "hi"); await put("response_language", "hi");
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: 1.0, fail_once: [], narration_extra: { book, paras: [
  "“We have to cross the {nth} river before the sun goes down, or the soldiers from the northern fort will find us,” Kael said quietly.",
  "Mira looked at the dark water for a long moment and then nodded, holding the {nth} map close to her chest."] } }) });
// The one-time model start is measured elsewhere (hindi10); both readers here start warm.
const tw = Date.now();
await fetch(`${web}/api/tts/mithi/warmup?lang=hi`, { method: "POST" });
console.log(`PASS info Mithi warm-up (once, before both readers): ${Date.now() - tw} ms`);

await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__aud = { starts: [], ends: [], synth: [] };
  const P = HTMLMediaElement.prototype, op = P.play;
  P.play = function () {
    if (!this.__t) { this.__t = 1;
      this.addEventListener("playing", () => window.__aud.starts.push(performance.now()));
      this.addEventListener("ended", () => window.__aud.ends.push(performance.now())); }
    return op.call(this);
  };
  const of = window.fetch.bind(window);
  window.fetch = (i, init) => { const u = typeof i === "string" ? i : i.url;
    if (u.includes("/api/tts/mithi/synthesize") && init?.body) { try { const j = JSON.parse(init.body); window.__aud.synth.push({ t: performance.now(), text: j.text, page: j.page_number }); } catch {} }
    if (!window.__trace) return of(i, init);
    const T = window.__trace, rec = { id: T.req.length, t0: performance.now(), url: u.replace(location.origin, ""), method: (init && init.method) || "GET" };
    if (u.includes("/api/tts/mithi/synthesize") && init?.body) { try { const j = JSON.parse(init.body); rec.text = j.text; rec.voice = j.voice; rec.page = j.page_number;
      rec.caller = (new Error().stack || "").split("\\n").slice(2, 9).map((l) => (l.match(/at (?:async )?([\\w.$<>]+)/) || [])[1]).filter(Boolean).join(" < "); } catch {} }
    T.req.push(rec);
    return of(i, init).then(async (r) => { rec.t1 = performance.now(); rec.status = r.status;
      if (rec.text !== undefined) { try { const j = await r.clone().json(); rec.cached = !!j.cached; rec.gen_ms = j.generation_ms ?? null; } catch {} }
      return r; }, (e) => { rec.t1 = performance.now(); rec.error = String(e && e.name || e); throw e; }); };
  ${process.env.MV_BENCH_TRACE ? "window.__trace = { req: [], audio: [] };" : ""}
  if (window.__trace) { const P2 = HTMLMediaElement.prototype, op2 = P2.play;
    P2.play = function () { const T = window.__trace; if (!this.__tr) { this.__tr = T.audio.length + 1;
        for (const ev of ["playing", "ended", "pause", "error", "stalled", "waiting", "abort", "emptied"]) this.addEventListener(ev, () => T.audio.push({ t: performance.now(), el: this.__tr, ev, src: (this.currentSrc || "").slice(-40) })); }
      T.audio.push({ t: performance.now(), el: this.__tr, ev: "play()", src: (this.src || "").slice(-40) });
      return op2.call(this).catch((e) => { T.audio.push({ t: performance.now(), el: this.__tr, ev: "play-rejected:" + (e && e.name), src: "" }); throw e; }); }; }` });

const summarize = (label, tPlay, m, aud, geminiCalls) => {
  const first = m.filter((x) => x.kind === "first-audio").map((x) => x.ms);
  const gaps = m.filter((x) => x.kind === "page-gap").map((x) => x.ms - (x.planned || 0));
  const silences = aud.starts.slice(1).map((s, i) => s - (aud.ends[i] ?? s)).filter((x) => x >= 0);
  const med = (a) => a.length ? Math.round([...a].sort((x, y) => x - y)[Math.floor(a.length / 2)]) : null;
  const texts = aud.synth.map((x) => x.text);
  return {
    reader: label, scenario: SCEN, play_to_first_audio_ms: aud.starts[0] ? Math.round(aud.starts[0] - tPlay) : null,
    text_ready_to_audio_ms: { median: med(first), max: first.length ? Math.max(...first) : null, n: first.length },
    silence_between_audio_ms: { median: med(silences), max: silences.length ? Math.round(Math.max(...silences)) : null, n: silences.length },
    unplanned_wait_between_parts_ms: { median: med(gaps), max: gaps.length ? Math.max(...gaps) : null },
    total_ms: aud.ends.length ? Math.round(aud.ends[aud.ends.length - 1] - tPlay) : null,
    gemini_requests: geminiCalls, voice_requests: texts.length, duplicate_voice_requests: texts.length - new Set(texts).size,
    chars_spoken: [...new Set(texts)].reduce((a, t) => a + (t || "").length, 0),
  };
};
// Test-only: full voice-request trace (text, cached, caller) appended to a file.
const dumpTrace = async (label, tPlay) => {
  if (!process.env.MV_BENCH_TRACE_FILE) return;
  const T = await ev("JSON.stringify(window.__trace || null)").then(JSON.parse);
  if (!T) return;
  const { appendFileSync } = await import("node:fs");
  const syn = T.req.filter((r) => r.text !== undefined && r.t0 >= tPlay - 1000).map((r) => ({
    at: Math.round(r.t0 - tPlay), ms: r.t1 ? Math.round(r.t1 - r.t0) : null, cached: r.cached, gen_ms: r.gen_ms, err: r.error, voice: r.voice, page: r.page, text: r.text, caller: r.caller }));
  appendFileSync(process.env.MV_BENCH_TRACE_FILE, JSON.stringify({ reader: label, synth: syn }) + "\n");
};
const geminiCount = async () => (await (await fetch(`${api}/__e2e/gemini-calls`)).json()).length;

async function story() {
  // Manga Reader AI narration ("✨ AI narrate story"): it asks Gemini for the
  // first page only, plays it, and prepares the next pages in the background.
  // Its preparation starts with that click, so A and B are the same for it
  // (B only waits 3 s on the open chapter first).
  await b.send("Page.navigate", { url: `${web}/story/${book}` });
  await waitFor(async () => /Page \d+ \/ 6/.test(await ev("document.body.innerText")), 30000);
  const byTitle = (t) => `[...document.querySelectorAll("button")].find(x => x.title === ${JSON.stringify(t)})`;
  const byText = (t) => `[...document.querySelectorAll("button")].find(x => (x.textContent || "").includes(${JSON.stringify(t)}))`;
  const playBtn = `document.querySelector('[title="Next page/scene"]')?.previousElementSibling`;
  if (await ev(`!!${byText("Start again from page 1")}`)) { await ev(`${byText("Start again from page 1")}.click()`); await sleep(800); }
  for (let k = 0; k < 25; k++) { // the OCR narration starts on its own in Auto: stop it
    await sleep(300);
    const stop = await ev(`!!${byTitle("Stop narration")} && !${byTitle("Stop narration")}.disabled`);
    if (stop) await ev(`${byTitle("Stop narration")}.click()`);
    else if ((await ev(`${playBtn}?.title ?? ""`)) === "Play narration") break;
  }
  const pg = () => ev(`Number((document.body.innerText.match(/Page (\\d+) \\/ \\d+/) || [])[1] || 0)`);
  for (let k = 0; k < 10 && (await pg()) > 1; k++) { await ev(`${byTitle("Previous page/scene")}?.click()`); await sleep(250); }
  step(`story: ready at page ${await pg()}`);
  await sleep(WAIT_BEFORE_PLAY);
  await ev("(window.__aud = { starts: [], ends: [], synth: [] }, true)");
  const g0 = await geminiCount();
  const m0 = await ev("window.__mvNarrationMetrics().length");
  if (!(await ev(`!!${byText("AI narrate story")}`))) { console.log("FAIL no 'AI narrate story' button"); return; }
  const tPlay = await ev(`(${byText("AI narrate story")}.click(), performance.now())`);
  // Done: page 6 reached, every audio part that started has ended, and
  // nothing new for 4 s (the last page's audio is over).
  let quiet = 0, lastN = -1;
  const done = await waitFor(async () => {
    const st = await ev(`JSON.stringify({ p: (document.body.innerText.match(/Page (\\d+) \\/ \\d+/) || [])[1], s: window.__aud.starts.length, e: window.__aud.ends.length })`).then(JSON.parse);
    if (st.p !== "6" || !st.s || st.e < st.s) { quiet = 0; return false; }
    if (st.s !== lastN) { lastN = st.s; quiet = Date.now(); }
    return Date.now() - quiet >= 4000;
  }, 300000);
  const m = (await ev("JSON.stringify(window.__mvNarrationMetrics())").then(JSON.parse)).slice(m0);
  const aud = await ev("JSON.stringify(window.__aud)").then(JSON.parse);
  const out = summarize("story_mode", tPlay, m, aud, (await geminiCount()) - g0);
  await dumpTrace("story_mode", tPlay);
  console.log(`${done ? "PASS" : "FAIL"} measured ${JSON.stringify(out)}`);
}

async function magic() {
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2000);
  await ev(`(async () => {
    const dt = new DataTransfer(); let html = "";
    const NTH = ["", "first", "second", "third", "fourth", "fifth", "sixth"];
    for (let i = 1; i <= 6; i++) {
      const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
      const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
      g.font = "bold 56px sans-serif"; g.fillText("KAEL PAGE " + i, 60, 260); g.fillText("THE STORY GOES ON", 60, 360);
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" }));
      html += '<img src="https://example.invalid/p' + i + '.png">' +
        '<p>“We have to cross the ' + NTH[i] + ' river before the sun goes down, or the soldiers from the northern fort will find us,” Kael said quietly.</p>' +
        '<p>Mira looked at the dark water for a long moment and then nodded, holding the ' + NTH[i] + ' map close to her chest.</p>';
    }
    dt.setData("text/html", html);
    document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
  })()`);
  await waitFor(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await ev("location.pathname")), 30000);
  await waitFor(async () => (await ev(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available", 30000);
  if (!(await ev(`document.querySelector("[data-testid=magic-ai]").checked`))) await ev(`document.querySelector("[data-testid=magic-ai]").click()`);
  const g0 = await geminiCount();
  await sleep(WAIT_BEFORE_PLAY);
  const m0 = await ev("window.__mvNarrationMetrics().length");
  const tPlay = await ev(`(document.querySelector("[data-testid=magic-play]").click(), performance.now())`);
  await waitFor(async () => (await ev(`document.querySelector("[data-testid=magic-progress]")?.innerText ?? ""`)).includes("reading"), 10000);
  const done = await waitFor(async () => {
    const p = await ev(`document.querySelector("[data-testid=magic-progress]")?.innerText ?? ""`);
    const m = p.match(/^(\d+) of (\d+)/);
    return !!m && m[1] === m[2] && !p.includes("reading") && (await ev("window.__aud.ends.length >= window.__aud.starts.length && window.__aud.starts.length > 0"));
  }, 240000);
  const m = (await ev("JSON.stringify(window.__mvNarrationMetrics())").then(JSON.parse)).slice(m0);
  const aud = await ev("JSON.stringify(window.__aud)").then(JSON.parse);
  const out = summarize("magic_copy_paste", tPlay, m, aud, (await geminiCount()) - g0);
  await dumpTrace("magic_copy_paste", tPlay);
  console.log(`${done ? "PASS" : "FAIL"} measured ${JSON.stringify(out)}`);
  if (process.env.MV_BENCH_ASSERT) {
    // Regression check for the cause found on 2026-12-14: each part's voice was
    // generated only when it was reached (median 3.2 s of silence before EVERY
    // paragraph). Prepared ahead, the silence is the planned breath (~0.5 s);
    // a fresh generation alone takes >= 2.7 s here, hence the 2 s line.
    const silences = aud.starts.slice(1).map((t, i) => t - (aud.ends[i] ?? t));
    const worst = Math.round(Math.max(0, ...silences));
    const cjkN = aud.synth.filter((x) => /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/.test(x.text || "")).length;
    if (!done || worst >= 2000 || cjkN) process.exitCode = 1;
    console.log(`${done && worst < 2000 ? "PASS" : "FAIL"} Magic: next part's voice prepared while the current one plays (longest silence ${worst} ms, limit 2000)`);
    const cjk = aud.synth.filter((x) => /[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/.test(x.text || ""));
    console.log(`${cjk.length ? "FAIL" : "PASS"} Magic: no Japanese/Chinese/Korean text sent to the voice (${cjk.length})`);
  }
  if (!done) console.log("FAIL debug " + JSON.stringify(await ev(`({ progress: document.querySelector("[data-testid=magic-progress]")?.innerText, failure: document.querySelector("[data-testid=magic-narration-failure]")?.innerText })`)));
  if (process.env.MV_BENCH_TRACE) {
    const T = await ev("JSON.stringify(window.__trace || null)").then(JSON.parse);
    if (T) {
      const rel = (t) => Math.round(t - tPlay);
      const pend = T.req.filter((r) => r.t1 === undefined && r.t0 >= tPlay - 1000);
      console.log(`INFO trace requests=${T.req.length} pending-at-end=${pend.length} ${JSON.stringify(pend.map((r) => ({ at: rel(r.t0), url: r.url.slice(0, 70), text: (r.text || "").slice(0, 40) })))}`);
      const syn = T.req.filter((r) => r.text !== undefined && r.t0 >= tPlay - 1000);
      console.log("INFO trace synth " + JSON.stringify(syn.map((r) => ({ at: rel(r.t0), ms: r.t1 ? Math.round(r.t1 - r.t0) : null, cached: r.cached, gen: r.gen_ms, err: r.error, text: (r.text || "").slice(0, 32), caller: r.caller }))));
      if (!done) {
        console.log("INFO trace last-requests " + JSON.stringify(T.req.slice(-12).map((r) => ({ at: rel(r.t0), end: r.t1 ? rel(r.t1) : null, st: r.status, err: r.error, url: r.url.slice(0, 70) }))));
        console.log("INFO trace last-audio " + JSON.stringify(T.audio.slice(-14).map((a) => ({ at: rel(a.t), el: a.el, ev: a.ev, src: a.src }))));
      }
    }
  }
}

const ONLY = process.env.MV_BENCH_ONLY;
const REPEAT = Math.max(1, Number(process.env.MV_BENCH_REPEAT || 1)); // test-only: repeat to catch intermittent stalls
for (let rep = 1; rep <= REPEAT; rep++) {
  if (REPEAT > 1) console.log(`INFO repeat ${rep} of ${REPEAT}`);
  for (const f of (ORDER === "magic" ? [magic, story] : [story, magic]).filter((f) => !ONLY || f.name === ONLY)) {
    await ev("window.__aud && (window.__aud = { starts: [], ends: [], synth: [] })").catch(() => undefined);
    await f();
  }
}
await b.close();
if (process.env.MV_BENCH_ASSERT && process.exitCode) console.log("FAIL magic_voice regression check");
