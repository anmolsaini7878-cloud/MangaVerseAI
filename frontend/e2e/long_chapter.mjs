// A whole chapter of 78 pictures in Magic Copy-Paste (24 Dec), at one tenth of real
// time: a picture is spoken in 1.6 s (really ~16 s), an answer takes 4.5 s (really
// ~45 s, the slowest good one measured). The answers are a stand-in: this checks the
// APP - order, nothing twice, nothing lost, the store of ready speech, recovery - and
// says nothing about Gemini. The app's own pauses after a failure are NOT shortened.
//   MV_LONG=normal   no failure          MV_LONG=trouble   503, 504, a minute of outage,
//                                                          pause, another screen and back
// node e2e/long_chapter.mjs <web> <api> <debug port>
import { launch, sleep } from "./cdp.mjs";
const [web, api, port] = process.argv.slice(2);
const WHICH = process.env.MV_LONG || "normal"; // or "trouble"
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name} — ${typeof info === "string" ? info : JSON.stringify(info)}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
const plan = (o) => J("/__e2e/config", "POST", { delay: 0.5, fail_once: [], real_gate: true, one_slot: false, outage_s: null, ...o });
const MAGIC = "magic-copy-paste";
let since = 0; // the pictures of each new chapter count from 1 again
const started = async (book) => (await J("/__e2e/started")).filter((x) => x.book === book && x.at > since);
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
const b = await launch({ port: +port });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1");
(() => { const v = [{ name: "Test English", lang: "en-US", voiceURI: "t", localService: true, default: true }]; let cur = null, tm = null; window.__said = []; window.__ms = +(sessionStorage.getItem("ms") || 1000);
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; s.speaking = true; const e = { p: +((u.text || "").match(/Page (\\d+)/) || [])[1] || 0, t: u.text, a: Date.now(), z: 0 }; __said.push(e); setTimeout(() => u.onstart?.({ type: "start", utterance: u }), 5);
    s.end = () => { e.z = Date.now(); cur = null; s.speaking = false; u.onend?.({ type: "end", utterance: u }); }; tm = setTimeout(s.end, window.__ms); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; if (__said.length && !__said.at(-1).z) __said.at(-1).z = Date.now(); u?.onerror?.({ type: "error", error: "canceled", utterance: u }); }, pause() { if (!cur) return; clearTimeout(tm); s.paused = true; cur.onpause?.({ type: "pause" }); }, resume() { if (!cur || !s.paused) return; s.paused = false; tm = setTimeout(s.end, window.__ms); cur.onresume?.({ type: "resume" }); } };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} }; })();` });
const said = async () => (await b.evaluate("window.__said")).filter((x) => x.p).map((x) => x.p);
const silence = async () => { const l = await b.evaluate("window.__said"); let g = 0; for (let i = 1; i < l.length; i++) g += Math.max(0, l[i].a - l[i - 1].z); return Math.round(g / 100) / 10; };
const text = (sel = "body") => b.evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const click = (id) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="${id}"]'); if (!e || e.disabled) return false; e.click(); return true; })()`);
const press = (t) => b.evaluate(`(() => { const x = [...document.querySelectorAll("button")].find((e) => !e.disabled && e.offsetParent && e.innerText.trim().includes(${JSON.stringify(t)})); x?.click(); return !!x; })()`);
const until = async (fn, ms = 40000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(100); } return false; };
const same = (a, l) => a.join() === l.join();

/** A new chapter of pictures without page text, opened with AI narration on. */
async function chapter(tag, n, ms) {
  since = Date.now() / 1000;
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(1500);
  await b.evaluate(`sessionStorage.setItem("ms", "${ms}")`);
  await b.evaluate(`(async () => { const dt = new DataTransfer(); let h = "";
    for (let i = 1; i <= ${n}; i++) { const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 72px sans-serif"; g.fillText("${tag} " + i, 60, 260 + 30 * (i % 22));
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" })); h += '<img src="https://example.invalid/${tag}' + i + '.png">'; }
    dt.setData("text/html", h); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
  if (!(await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))))) throw new Error("chapter not saved");
  const url = await b.evaluate("location.href");
  await b.send("Page.navigate", { url }); await sleep(800); // the voice above knows its length only after a new load
  await until(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus`)) === "available");
  if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("magic-ai");
  await sleep(1500); // the pictures' text is read (local)
}

const N = +(process.env.MV_LONG_N || 78);
// MV_LONG_SLOW=3: three times slower, so nearer to real time (10). The local reading of
// the pictures (OCR) is never sped up: at one tenth it has a tenth of its real time.
const SLOW = +(process.env.MV_LONG_SLOW || 1), SPOKEN = 800 * SLOW, ANSWER = 4.5 * SLOW; // a narration is spoken in two parts
// About 16 s of speech by the app's own estimate, as a real narration has.
const PARAS = ["He looks at the door and does not move, and his hand closes around the handle of the lamp while the wind goes through the hall.",
  "Then the light goes out, and behind him somebody says his name quietly, as if nothing had happened at all."];
const cfg = (o = {}) => plan({ delay: 0.3, delay_magic: ANSWER, narration_extra: { book: MAGIC, paras: PARAS }, ...o });
const seq = (n) => Array.from({ length: n }, (_, i) => i + 1);
try {
  await plan({}); await chapter("LONG", N, SPOKEN); await sleep(4000);
  await cfg();
  const t0 = Date.now(); await click("magic-play");
  await until(async () => (await said()).length > 0, 60000);
  const first = (Date.now() - t0) / 1000;
  const done = new Set(), buffer = [], shown = new Set(); let steps = WHICH === "trouble" ? ["503", "504", "outage", "pause", "screen"] : [];
  const when = { 503: 10, 504: 24, outage: 38, pause: 52, screen: 62 }; const log = []; let outageAt = 0;
  const watching = Date.now(); let printed = 0, ended = 0;
  while (Date.now() - watching < 480000) {
    const heard = await said(); const now = heard.at(-1) ?? 0;
    for (const c of await J("/__e2e/gemini-calls")) if (c.book === MAGIC && !c.failed && c.ended > since) done.add(c.page);
    let ready = 0; while (done.has(now + ready + 1)) ready++;
    if (now) buffer.push([now, ready]);
    const note = await text("[data-testid=gemini-recovery]"); if (note) shown.add(note.replace(/\d+ (s|min)\b/g, "N $1"));
    if (Date.now() - printed > 15000) { printed = Date.now(); console.log(`  ... ${Math.round((printed - t0) / 1000)} s: picture ${now} is heard, ${ready} ready, ${JSON.stringify(await text("[data-testid=magic-progress]")).slice(0, 160)}`); }
    if (await b.evaluate(`!document.querySelector("[data-testid=magic-stop]") && !!document.querySelector("[data-testid=magic-play]")`) && now) { if (ended++ > 15) break; } else ended = 0; // the app says it is over
    if (now >= N) break;
    if (steps.length && now >= when[steps[0]]) {
      const s = steps.shift(); const next = Math.max(...done, now) + 1;
      if (s === "503" || s === "504") await cfg({ fail_once: seq(8).map((k) => next + 7 + k), fail_code: s === "503" ? "service_unavailable" : "timeout" });
      if (s === "outage") { outageAt = Date.now(); await cfg({ fail_clear: true, outage_s: 60 }); }
      if (s === "pause") { await click("magic-pause"); await sleep(500); const at = (await said()).length; await sleep(4000); log.push(["pause is silent", (await said()).length === at]); await click("magic-resume"); }
      if (s === "screen") {
        const url = await b.evaluate("location.pathname"); const before = await said();
        await b.evaluate("window.__keep = 1"); // the app stays loaded: only its screen changes
        await b.evaluate(`history.pushState({}, "", "/library"); dispatchEvent(new PopStateEvent("popstate"))`); await sleep(2500);
        const quiet = (await said()).length; await sleep(2000); log.push(["another screen: silent", (await said()).length === quiet]);
        await b.evaluate(`history.pushState({}, "", ${JSON.stringify(url)}); dispatchEvent(new PopStateEvent("popstate"))`);
        await until(async () => await b.evaluate(`!!document.querySelector("[data-testid=magic-play]")`)); await sleep(1500);
        await click("magic-play"); await sleep(800); const after = await said();
        log.push(["back: goes on where it was", after.length > before.length && Math.abs(after[before.length] - before.at(-1)) <= 1, [before.at(-1), after[before.length]]]);
      }
      log.push([s, `at picture ${now}, ${ready} ready`]);
    }
    await sleep(200);
  }
  await until(async () => !(await b.evaluate("speechSynthesis.speaking")), 5000);
  const heard = await said(); const l = (await b.evaluate("window.__said")).filter((x) => x.p);
  const gaps = l.slice(1).map((x, i) => [x.p, (x.a - l[i].z) / 1000]);
  const waits = gaps.filter(([, g]) => g > (SPOKEN + 200) / 1000); // (the second part of a narration names no page: its time is in here)
  const reqs = await started(MAGIC); const byTime = new Map(); reqs.forEach((x) => byTime.set(x.at.toFixed(2), x.with));
  const each = heard.filter((x, i) => x !== heard[i - 1]); // the picture a listener comes back to is read from its start
  const failed = (await J("/__e2e/gemini-calls")).filter((c) => c.book === MAGIC && c.failed && c.ended > since).map((c) => c.page);
  const good = {}; (await J("/__e2e/gemini-calls")).filter((c) => c.book === MAGIC && !c.failed && c.ended > since).forEach((c) => { good[c.page] = (good[c.page] ?? 0) + 1; });
  console.log("INFO " + JSON.stringify({ which: WHICH, first_speech_s: first, answer_s: ANSWER, requests: byTime.size, sizes: [...byTime.values()].join(","), failed: failed.length,
    ready_pictures: { after_20: Math.min(...buffer.filter(([p]) => p >= 20 && p < N - 24).map((x) => x[1])), most: Math.max(...buffer.map((x) => x[1])) },
    gaps_over_1s: waits, silence_s: +gaps.reduce((a, [, g]) => a + Math.max(0, g), 0).toFixed(1), median_gap_ms: Math.round(gaps.map((x) => x[1]).sort((x, y) => x - y)[gaps.length >> 1] * 1000), log }));
  const other = (await b.evaluate("window.__said")).filter((x) => !x.p && !PARAS.some((y) => y.includes((x.t || "").trim().slice(0, 40)))).map((x) => x.t);
  console.log(`INFO spoken, not from an answer (${other.length}): ${JSON.stringify(other.slice(0, 6))}`);
  console.log("INFO shown to the reader: " + JSON.stringify([...shown]));
  ok(`all ${N} pictures, in order, each once`, same(each, seq(N)), each.length === N ? "" : each);
  ok("no picture was narrated twice by a good answer", Object.values(good).every((n) => n === 1), Object.entries(good).filter(([, n]) => n > 1));
  if (WHICH === "normal") {
    // The first answer brings only a few pictures; from then on the voice must not wait.
    ok("no silence after the first store is there (pictures 9 to the end)", waits.every(([p]) => p <= 8), waits);
    ok("few requests", byTime.size <= Math.ceil(N / 8) + 4, byTime.size);
  } else {
    for (const [name, good_, info] of log.filter((x) => typeof x[1] === "boolean")) ok(name, good_, info ?? "");
    ok("trouble at Google is said on the screen", shown.size > 0 || !waits.length, [...shown]);
  }
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 400)); } finally { b.close(); }
console.log(fails ? `${fails} long chapter checks failed` : "all long chapter checks passed");
process.exit(fails ? 1 : 0);
