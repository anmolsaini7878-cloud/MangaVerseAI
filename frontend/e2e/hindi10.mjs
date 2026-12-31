// Acceptance: 10 consecutive Hindi pages narrated by Mithi in Story Mode,
// verified on the REAL audio the page outputs (captured from the Web Audio
// graph, i.e. exactly the samples sent to the speakers), not on events alone.
// Saves the recording as a WAV so a person can listen to it.
// Usage: node e2e/hindi10.mjs <web> <bookId> <fixture.json> <out.wav> <report.json>
import { launch, reporter, sleep } from "./cdp.mjs";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { dirname } from "node:path";

const [web, book, fixturePath, outWav, outReport] = process.argv.slice(2);
const fixture = JSON.parse(readFileSync(fixturePath, "utf8"));
const PAGES = fixture.pages.length;
const b = await launch({ port: 9338 });
const r = reporter();
let harnessFailed = false;

const CAPTURE = `
  window.__cap = { chunks: [], parts: [], t0: null, rate: 0, recording: false, srcText: {} };
  const pageNow = () => { const m = (document.body?.innerText || "").match(/Page ([0-9]+) . [0-9]+/); return m ? Number(m[1]) : null; };
  let ctx = null, sink = null;
  function graph() {
    if (ctx) return;
    ctx = new AudioContext();
    sink = ctx.createGain();
    sink.connect(ctx.destination);
    const proc = ctx.createScriptProcessor(4096, 1, 1);
    proc.channelCount = 1; proc.channelCountMode = "explicit";
    sink.connect(proc);
    const mute = ctx.createGain(); mute.gain.value = 0;
    proc.connect(mute); mute.connect(ctx.destination);
    window.__cap.rate = ctx.sampleRate;
    proc.onaudioprocess = (e) => {
      const C = window.__cap;
      if (!C.recording) return;
      if (C.t0 === null) C.t0 = e.playbackTime;
      C.chunks.push(new Float32Array(e.inputBuffer.getChannelData(0)));
    };
  }
  const origPlay = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    graph();
    if (ctx.state !== "running") ctx.resume();
    const el = this;
    if (!el.__wired) {
      el.__wired = true;
      ctx.createMediaElementSource(el).connect(sink);
      el.addEventListener("playing", () => {
        const C = window.__cap;
        if (C.recording) C.parts.push({ src: el.src.split("/").pop(), page: pageNow(), t: ctx.currentTime, perf: performance.now(), end: null });
      });
      el.addEventListener("ended", () => {
        const C = window.__cap;
        const p = [...C.parts].reverse().find((x) => x.src === el.src.split("/").pop() && x.end === null);
        if (p) p.end = ctx.currentTime;
      });
    }
    return origPlay.call(this);
  };
  const origFetch = window.fetch.bind(window);
  window.__cap.reqs = [];
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    const isSynth = url.includes("/api/tts/mithi/synthesize") && init?.body;
    const rec = isSynth ? { sent: performance.now(), done: null, aborted: false } : null;
    if (rec) { try { const q = JSON.parse(init.body); rec.page = q.page_number; rec.chars = q.text.length; rec.head = q.text.slice(0, 12); } catch {} window.__cap.reqs.push(rec); }
    let res;
    try { res = await origFetch(input, init); } catch (e) { if (rec) { rec.aborted = true; rec.done = performance.now(); } throw e; }
    if (isSynth) {
      try {
        const req = JSON.parse(init.body);
        res.clone().json().then((j) => {
          rec.done = performance.now(); rec.cached = j.cached; rec.gen = j.generation_ms; rec.queue = j.queue_ms;
          window.__cap.srcText[j.audio_url.split("/").pop()] = { text: req.text, page: req.page_number, gen: j.generation_ms, cached: j.cached };
        }).catch(() => {});
      } catch {}
    }
    return res;
  };
`;
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: CAPTURE });

const api = (path, method = "GET", body) =>
  fetch(`${web}${path}`, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })
    .then(async (x) => ({ status: x.status, json: await x.json().catch(() => null) }));
const setting = (key, value) => api(`/api/settings/${key}`, "PUT", { key, value });
const btn = (t) => `[...document.querySelectorAll("button")].find(x => x.title === ${JSON.stringify(t)})`;
const page = () => b.evaluate(`Number((document.body.innerText.match(/Page ([0-9]+) . [0-9]+/) || [])[1] || 0)`);
const stopAll = async () => {
  for (let i = 0; i < 25; i++) {
    await sleep(400);
    const st = await b.evaluate(`JSON.stringify({ play: !!${btn("Play narration")}, stop: !!${btn("Stop narration")} && !${btn("Stop narration")}.disabled })`).then(JSON.parse);
    if (st.play && !st.stop) return;
    if (st.stop) await b.click(btn("Stop narration"));
  }
};
// Same "speakable" normalisation as the app (emoji/arrows removed, spaces).
const norm = (s) => s.replace(/[←-⇿•·★☆✨️‍]|\p{Extended_Pictographic}/gu, " ").replace(/\s+/g, " ").trim();

try {
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
  await setting("tts_engine", "mithi");
  await setting("mithi_language", "hi");
  await setting("mithi_voice", "charvi");
  // The app loads the voice model when it is opened (once, 4-8 s here). Play is
  // measured with it loaded, as after the first moments in the app; how long the
  // load took is printed. (24 Dec, model still loading at the click: 4.4 s.)
  const warm = await api("/api/tts/mithi/warmup?lang=hi", "POST");
  console.log(`INFO voice model loaded in ${warm.json?.ms} ms (already loaded: ${warm.json?.already_warm})`);
  await b.send("Page.navigate", { url: `${web}/story/${book}` });
  await b.waitFor(`document.readyState === "complete"`, "load");
  await b.waitFor(`/Page [0-9]+ . ${PAGES}/.test(document.body.innerText) && document.body.innerText.includes("AI narration")`, "Hindi AI story loaded", 30000);
  await sleep(1500);
  await stopAll();
  while ((await page()) > 1) { await b.click(btn("Previous page/scene")); await sleep(300); }
  await stopAll();
  await sleep(1500); // the app prepares the opening of the page on display

  // ---------------- one Play click, then hands off ----------------
  const before = await b.evaluate(`window.__mvNarrationMetrics().length`);
  await b.evaluate(`(window.__cap.recording = true, window.__cap.clickPerf = performance.now(), true)`);
  await b.click(btn("Play narration"));
  const t0 = Date.now();
  // Done when the last page's audio has ended and narration is at rest (the
  // app then shows its "End of story" view, or the Play button again).
  const doneExpr = `window.__cap.parts.some(p => p.page === ${PAGES}) && window.__cap.parts.every(p => p.end !== null) && (!!${btn("Play narration")} || document.body.innerText.includes("End of story"))`;
  for (let waited = 0; !(await b.evaluate(doneExpr)); waited += 20) {
    if (waited > 12 * 60) throw new Error(`not finished after 12 min; ${await b.evaluate(`JSON.stringify({ parts: window.__cap.parts.map(p => p.page + (p.end === null ? "*" : "")), body: document.body.innerText.slice(0, 300) })`)}`);
    await sleep(20000);
    console.log(`  … ${waited + 20}s: parts played on pages ${await b.evaluate(`window.__cap.parts.map(p => p.page + (p.end === null ? "*" : "")).join(",")`)}`);
  }
  await sleep(1200);
  await b.evaluate(`(window.__cap.recording = false, true)`);
  const wallSec = Math.round((Date.now() - t0) / 1000);

  // ---------------- collect ----------------
  const cap = await b.evaluate(`JSON.stringify({ reqs: window.__cap.reqs, parts: window.__cap.parts, t0: window.__cap.t0, rate: window.__cap.rate, srcText: window.__cap.srcText, clickPerf: window.__cap.clickPerf, n: window.__cap.chunks.reduce((a, c) => a + c.length, 0) })`).then(JSON.parse);
  const metrics = (await b.evaluate(`JSON.stringify(window.__mvNarrationMetrics())`).then(JSON.parse)).slice(before);
  // Downsample to 16 kHz Int16 in the page, then transfer in slices.
  const total16 = await b.evaluate(`(() => {
    const C = window.__cap, step = C.rate / 16000;
    const all = new Float32Array(C.chunks.reduce((a, c) => a + c.length, 0));
    let o = 0; for (const c of C.chunks) { all.set(c, o); o += c.length; }
    const n = Math.floor(all.length / step), out = new Int16Array(n);
    for (let i = 0; i < n; i++) { const v = all[Math.floor(i * step)]; out[i] = Math.max(-32768, Math.min(32767, Math.round(v * 32767))); }
    window.__pcm = out; return n; })()`);
  const pcm = new Int16Array(total16);
  const SLICE = 200000;
  for (let off = 0; off < total16; off += SLICE) {
    const b64 = await b.evaluate(`(() => { const s = window.__pcm.subarray(${off}, ${off + SLICE}); let bin = ""; const u = new Uint8Array(s.buffer, s.byteOffset, s.byteLength); for (let i = 0; i < u.length; i += 8192) bin += String.fromCharCode.apply(null, u.subarray(i, i + 8192)); return btoa(bin); })()`);
    const buf = Buffer.from(b64, "base64");
    pcm.set(new Int16Array(buf.buffer, buf.byteOffset, buf.byteLength / 2), off);
  }
  mkdirSync(dirname(outWav), { recursive: true });
  const hdr = Buffer.alloc(44);
  hdr.write("RIFF", 0); hdr.writeUInt32LE(36 + pcm.byteLength, 4); hdr.write("WAVEfmt ", 8);
  hdr.writeUInt32LE(16, 16); hdr.writeUInt16LE(1, 20); hdr.writeUInt16LE(1, 22); hdr.writeUInt32LE(16000, 24);
  hdr.writeUInt32LE(32000, 28); hdr.writeUInt16LE(2, 32); hdr.writeUInt16LE(16, 34); hdr.write("data", 36); hdr.writeUInt32LE(pcm.byteLength, 40);
  writeFileSync(outWav, Buffer.concat([hdr, Buffer.from(pcm.buffer)]));

  // ---------------- analyse the real audio ----------------
  const FR = 160; // 10 ms frames at 16 kHz
  const frames = Math.floor(pcm.length / FR);
  const loud = new Float32Array(frames);
  for (let f = 0; f < frames; f++) { let s = 0; for (let i = f * FR; i < (f + 1) * FR; i++) s += (pcm[i] / 32768) ** 2; loud[f] = Math.sqrt(s / FR); }
  const THR = 0.006; // ≈ -44 dBFS
  const firstSpeech = loud.findIndex((v) => v > THR);
  let lastSpeech = frames - 1; while (lastSpeech > 0 && loud[lastSpeech] <= THR) lastSpeech--;
  const sil = []; let run = 0;
  for (let f = firstSpeech; f <= lastSpeech; f++) {
    if (loud[f] <= THR) run++;
    else { if (run * 10 >= 150) sil.push({ startMs: (f - run) * 10, ms: run * 10 }); run = 0; }
  }
  const toRecMs = (ctxT) => (ctxT - cap.t0) * 1000;
  const parts = cap.parts.map((p) => ({ ...p, startMs: toRecMs(p.t), endMs: toRecMs(p.end), ...(cap.srcText[p.src] || {}) }));
  const firstOfPage = new Set(); { let prev = null; for (const p of parts) { if (p.page !== prev) firstOfPage.add(p); prev = p.page; } }
  const classify = (s) => {
    const mid = s.startMs + s.ms;
    const j = parts.find((p, i) => i > 0 && Math.abs(p.startMs - mid) < 400);
    if (!j) return "inside an utterance (Mithi's own pause)";
    return firstOfPage.has(j) ? "page turn" : "join between parts";
  };
  const groups = {};
  for (const s of sil) (groups[classify(s)] ??= []).push(s.ms);
  const st = (xs) => xs?.length ? { n: xs.length, median: [...xs].sort((a, c) => a - c)[Math.floor(xs.length / 2)], max: Math.max(...xs) } : { n: 0 };

  // Coverage: what was PLAYED, per page, against the page text.
  const playedByPage = {};
  for (const p of parts) (playedByPage[p.page] ??= []).push(p.text ?? "?");
  const coverage = fixture.pages.map((txt, i) => {
    const played = norm((playedByPage[i + 1] || []).join(" "));
    return { page: i + 1, exact: played === norm(txt), played: played.length, expected: norm(txt).length };
  });
  const order = parts.map((p) => p.page).filter((p, i, a) => p !== a[i - 1]);
  const syncOk = parts.every((p) => p.page === (cap.srcText[p.src]?.page ?? p.page));
  // Loudness per part (dBFS of voiced frames) — voice consistency proxy.
  const partDb = parts.map((p) => {
    const a = Math.max(0, Math.floor(p.startMs / 10)), z = Math.min(frames, Math.floor(p.endMs / 10));
    const v = []; for (let f = a; f < z; f++) if (loud[f] > THR) v.push(loud[f]);
    return v.length ? 20 * Math.log10(Math.sqrt(v.reduce((s, x) => s + x * x, 0) / v.length)) : null;
  }).filter((x) => x !== null);
  const firstAudio = metrics.find((m) => m.kind === "first-audio")?.ms;
  const unplanned = metrics.filter((m) => m.kind === "part-gap" || m.kind === "page-gap").map((m) => Math.max(0, m.ms - (m.planned ?? 0)));
  const report = {
    pages: PAGES, wall_seconds: wallSec, recording_seconds: Math.round(pcm.length / 16000),
    speech_seconds: Math.round((lastSpeech - firstSpeech) / 100),
    play_to_first_audio_ms: firstAudio, parts: parts.length,
    silences_over_150ms: Object.fromEntries(Object.entries(groups).map(([k, v]) => [k, st(v)])),
    longest_silence_ms: sil.length ? Math.max(...sil.map((s) => s.ms)) : 0,
    unplanned_wait_ms: st(unplanned),
    loudness_dbfs: partDb.length ? { min: Math.min(...partDb).toFixed(1), max: Math.max(...partDb).toFixed(1) } : null,
    page_order: order, coverage, page_sync: syncOk,
    generation_ms: parts.map((p) => p.gen ?? null), part_chars: parts.map((p) => (p.text ?? "").length),
    wav: outWav,
    // For each page turn: when the previous page ended, when the new page's
    // opening was requested/answered, and how long the turn really took.
    page_turns: parts.filter((p) => firstOfPage.has(p) && p.page > 1).map((p) => {
      const prev = parts[parts.indexOf(p) - 1];
      const reqs = cap.reqs.filter((q) => q.page === p.page && q.head === (p.text ?? "").slice(0, 12))
        .map((q) => ({ sent: Math.round(q.sent - prev.perf), back: q.done ? Math.round(q.done - prev.perf) : null, cached: q.cached, gen: q.gen, queue: q.queue, aborted: q.aborted }));
      const endPerf = prev.perf + (prev.endMs - prev.startMs);
      return { page: p.page, turn_ms: Math.round(p.startMs - prev.endMs), prev_part_ms: Math.round(prev.endMs - prev.startMs), opening_requests_rel_prev_part_start: reqs, started_rel_prev_end: Math.round(p.perf - endPerf) };
    }),
    // The voice requests around the click (ms after it): what Play waited for.
    opening: cap.reqs.filter((q) => q.sent - cap.clickPerf < 6000).map((q) => ({ page: q.page, head: q.head,
      sent: Math.round(q.sent - cap.clickPerf), back: q.done ? Math.round(q.done - cap.clickPerf) : null, cached: q.cached, gen: q.gen, queue: q.queue, aborted: q.aborted })),
    page_gap_metrics: metrics.filter((m) => m.kind === "page-gap").map((m) => ({ ms: m.ms, planned: m.planned })),
  };
  writeFileSync(outReport, JSON.stringify(report, null, 2));

  await r.check(`one Play click → all ${PAGES} Hindi pages narrated in order, automatically`, async () => {
    if (order.join(",") !== Array.from({ length: PAGES }, (_, i) => i + 1).join(",")) throw new Error(`order ${order}`);
    return `${parts.length} parts, ${report.speech_seconds}s of speech in ${wallSec}s`;
  });
  await r.check("nothing skipped, repeated or reordered (played text = page text, every page)", async () => {
    const bad = coverage.filter((c) => !c.exact);
    if (bad.length) throw new Error(JSON.stringify(bad));
    const srcs = parts.map((p) => p.src);
    if (new Set(srcs).size !== srcs.length) throw new Error("an audio part was played twice");
    return "all 10 pages exact";
  });
  await r.check("visible page matches the narration at every part", async () => {
    if (!syncOk) throw new Error("page mismatch");
    return "in sync";
  });
  await r.check("Play → first audible Hindi speech is quick", async () => {
    if (!(firstAudio >= 0 && firstAudio < 2500)) throw new Error(`${firstAudio} ms`);
    return `${firstAudio} ms`;
  });
  await r.check("no waiting: generation always ahead of playback (unplanned silence)", async () => {
    const s = report.unplanned_wait_ms;
    if (s.max > 300) throw new Error(JSON.stringify(s));
    return `unplanned wait at joins/page turns: median ${s.median} ms, max ${s.max} ms (n=${s.n})`;
  });
  await r.check("no long silences in the real audio output", async () => {
    if (report.longest_silence_ms > 1200) throw new Error(JSON.stringify(report.silences_over_150ms));
    return Object.entries(report.silences_over_150ms).map(([k, v]) => `${k}: median ${v.median} / max ${v.max} ms (n=${v.n})`).join("; ");
  });
  await r.check("joins sound like the storyteller's own pauses (not clipped, not dragged, even)", async () => {
    const all = sil.map((x) => ({ ...x, kind: classify(x) }));
    const joins = all.filter((x) => x.kind === "join between parts").map((x) => x.ms);
    const inner = all.filter((x) => x.kind.startsWith("inside")).map((x) => x.ms);
    const turns = all.filter((x) => x.kind === "page turn").map((x) => x.ms);
    const med = (xs) => [...xs].sort((a, c) => a - c)[Math.floor(xs.length / 2)];
    if (joins.length && (med(joins) < 250 || med(joins) > 600 || Math.max(...joins) > 800)) throw new Error(`joins ${JSON.stringify(st(joins))}`);
    if (turns.length && Math.max(...turns) > 1000) throw new Error(`page turns ${JSON.stringify(st(turns))}`);
    return `Mithi's own pauses median ${inner.length ? med(inner) : "-"} ms; joins median ${joins.length ? med(joins) : "-"} (max ${joins.length ? Math.max(...joins) : "-"}) ms; page turns median ${turns.length ? med(turns) : "-"} (max ${turns.length ? Math.max(...turns) : "-"}) ms`;
  });
  await r.check("steady loudness across parts (no level jumps between clips)", async () => {
    const L = report.loudness_dbfs;
    if (!L || Number(L.max) - Number(L.min) > 4) throw new Error(JSON.stringify(L));
    return `${L.min} … ${L.max} dBFS`;
  });
  await r.check("Voice: Preview plays a real sample to its end", async () => {
    await b.send("Page.navigate", { url: `${web}/story/${book}` });
    await b.waitFor(`!!document.querySelector("[data-testid=voice-preview]") && !document.querySelector("[data-testid=voice-preview]").disabled`, "the Preview button", 40000);
    await b.evaluate(`(window.__cap.recording = true, window.__cap.parts = [], document.querySelector("[data-testid=voice-preview]").click(), true)`);
    await b.waitFor(`window.__cap.parts.length > 0`, "the sample to sound", 60000);
    await b.waitFor(`window.__cap.parts[0].end !== null && document.querySelector("[data-testid=voice-preview]").textContent.trim() === "Preview"`, "the sample to end", 30000);
    const loud = await b.evaluate(`Math.max(...window.__cap.chunks.slice(-200).map((c) => c.reduce((m, x) => Math.max(m, Math.abs(x)), 0)))`);
    if (!(loud > 0.02)) throw new Error(`silent sample (${loud})`);
    return `peak ${loud.toFixed(2)}`;
  });
} catch (e) {
  harnessFailed = true;
  console.log(`FAIL  harness — ${e.message}`);
} finally {
  b.close();
}
const failed = r.done();
process.exit(failed || harnessFailed ? 1 : 0);
