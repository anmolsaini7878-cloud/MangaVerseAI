// Gemini answers, but slowly (29 Dec, the owner's session of 28 Dec: picture 6 of 20).
// The same model needed 100, 113 and 132 s for good answers that day; the app gave up
// after 90 s and then sent the same large request with the same limit again, so
// narration stood still at one picture. Here Google's times are real seconds played at
// one twentieth, and the app's OWN time limit (backend/gemini_limits.py) ends a wait.
// The answers are a stand-in: this checks the app, it says nothing about Gemini.
// node e2e/slow_gemini.mjs <web> <api> <debug port> <book of 12 pages> [part]
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, book, only] = process.argv.slice(2);
const PARTS = ["slow", "slower", "faults", "dead", "stop", "story"];
if ((only || "").split(",").some((x) => x && !PARTS.includes(x))) throw new Error(`no such part: ${only} (nothing was tested)`);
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
  await until(() => b.evaluate(`!!document.querySelector("main h1")`)); await sleep(300); // (a busy computer opened it later than the paste)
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
const seq = (n, from = 1) => Array.from({ length: n - from + 1 }, (_, i) => i + from);
const T = { delay: 0.05, pauses: [0.4, 0.8, 2.2, 4.5, 12, 20, 30] }; // the app's pauses at the same scale
const fast = { 1: 24, 2: 30, 3: 35, 4: 40, more: 50 };
const failure = () => text("[data-testid=magic-narration-failure]");
const requests = async (b_) => { const m = new Map(); for (const x of await started(b_)) { const k = x.at.toFixed(3); m.set(k, [...(m.get(k) ?? []), x.page]); } return [...m.values()]; };
const answered = async (b_) => { const g = {}; (await J("/__e2e/gemini-calls")).filter((c) => c.book === b_ && !c.failed && c.ended > since).forEach((c) => { g[c.page] = (g[c.page] ?? 0) + 1; }); return g; };
const once = (g) => Object.values(g).every((n) => n === 1);
/** Until picture n is heard, or narration has halted. */
const upTo = async (n, ms) => { await until(async () => (await said()).at(-1) >= n || await failure(), ms); await sleep(300); };
const report = async (name, b_ = MAGIC) => console.log(`INFO ${name} ` + JSON.stringify({ heard: (await said()).join(","), silence_s_at_scale: await silence(), requests: (await requests(b_)).map((x) => x.join("+")).join(" | ") }));

const parts = {
  // The owner's case: answers of 100-113 s, 20 pictures.
  async slow() {
    await plan(T); await chapter("SLOW", 20, 900);
    await plan({ ...T, slow: { scale: 0.05, by_size: { 1: 95, 2: 100, 3: 105, 4: 113, more: 132 } } });
    await click("magic-play"); await upTo(20, 150000); await report("slow");
    ok("slow: all 20 pictures, in order, each once", same(await said(), seq(20)), [await said(), await failure()]);
    const g = await answered(MAGIC);
    ok("slow: every picture was answered exactly once", once(g) && Object.keys(g).length === 20, g);
    ok("slow: no request was given up", (await requests(MAGIC)).flat().length === 20, await requests(MAGIC));
  },
  // Slower than the first limit when four pictures go together: the next try must not be the same request again.
  async slower() {
    await plan(T); await chapter("SLOWER", 20, 900);
    await plan({ ...T, slow: { scale: 0.05, by_size: { 1: 95, 2: 125, 3: 210, 4: 260, more: 400 } } });
    await click("magic-play"); await upTo(20, 200000); await report("slower");
    ok("slower: all 20 pictures, in order, each once", same(await said(), seq(20)), [await said(), await failure()]);
    ok("slower: every picture was answered exactly once", once(await answered(MAGIC)), await answered(MAGIC));
    const r = await requests(MAGIC);
    ok("slower: few requests are lost before the size fits", r.filter((x) => x.length > 2).length <= 4, r);
  },
  // 30 pictures with every kind of failure on the way.
  async faults() {
    await plan(T); await chapter("FAULT", 30, 900);
    await plan({ ...T, slow: { scale: 0.05, by_size: fast }, faults: { 3: ["503"], 7: ["504"], 12: ["429"], 16: ["hang"], 20: ["net", "net"], 24: ["late"], 27: ["503", "504"] } });
    await click("magic-play"); await upTo(30, 200000); await report("faults");
    ok("faults: all 30 pictures, in order, each once", same(await said(), seq(30)), [await said(), await failure()]);
    ok("faults: every picture was answered exactly once", once(await answered(MAGIC)), await answered(MAGIC));
    const n = {}; (await requests(MAGIC)).forEach((x) => { n[x[0]] = (n[x[0]] ?? 0) + 1; });
    ok("faults: at most 4 requests for any picture", Object.values(n).every((x) => x <= 4), n);
  },
  // Gemini never answers for picture 6: narration halts there, says so, and Retry goes on.
  async dead() {
    await plan(T); await chapter("DEAD", 10, 900);
    const hang = Array(20).fill("hang");
    await plan({ ...T, slow: { scale: 0.05, by_size: fast }, faults: { 6: hang } });
    await click("magic-play"); const t0 = Date.now();
    ok("dead: narration halts and says so", await until(async () => Boolean(await failure()), 90000), await failure());
    const halted = (Date.now() - t0) / 1000 / 0.05 / 60; await report("dead");
    ok("dead: the picture is named", /picture 6/i.test(await failure()), await failure());
    const n = (await requests(MAGIC)).length, of6 = (await requests(MAGIC)).filter((x) => x[0] === 6).length;
    ok("dead: at most 3 requests without an answer that begin with it", of6 <= 3, { of6, minutes_real: Math.round(halted) });
    ok("dead: only the pictures before it were read, each once", same(await said(), [1, 2, 3, 4, 5]), await said());
    await sleep(8000);
    ok("dead: nothing is asked by itself afterwards", (await requests(MAGIC)).length === n, (await requests(MAGIC)).length - n);
    await plan({ ...T, slow: { scale: 0.05, by_size: fast } }); await click("magic-narration-retry");
    await upTo(10, 60000);
    ok("dead: Retry goes on at picture 6, to the end, each once", same(await said(), seq(10)), [await said(), await failure()]);
    ok("dead: saved results were not asked for again", once(await answered(MAGIC)), await answered(MAGIC));
  },
  // Stop while a slow request is on its way, then Play: its answer is used, not asked for again.
  async stop() {
    await plan(T); await chapter("STOP", 8, 900);
    await plan({ ...T, slow: { scale: 0.05, by_size: { 1: 100, 2: 105, 3: 110, 4: 113 } } });
    await click("magic-play"); await until(async () => (await requests(MAGIC)).length > 0); await sleep(1500);
    await click("magic-stop"); await sleep(1000);
    ok("stop: silent", (await said()).length === 0, await said());
    await click("magic-play"); await upTo(8, 60000); await report("stop");
    ok("stop: then all 8 pictures, in order, each once", same(await said(), seq(8)), [await said(), await failure()]);
    ok("stop: every picture was answered exactly once", once(await answered(MAGIC)), await answered(MAGIC));
  },
  // The Manga Reader's story uses the same requests.
  async story() {
    since = Date.now() / 1000; await b.send("Page.navigate", { url: web }); await sleep(800);
    await b.evaluate(`sessionStorage.setItem("ms", "900")`);
    await plan({ ...T, slow: { scale: 0.05, by_size: { 1: 95, 2: 100, 3: 105, 4: 113, more: 132 } } });
    await b.send("Page.navigate", { url: `${web}/story/${book}` });
    await until(async () => /AI narrate story|▶ (Play|Continue)/.test(await text())); await sleep(500);
    await press("AI narrate story");
    await until(async () => (await said()).at(-1) >= 12 || await text("[data-testid=ai-prepare-error]"), 120000); await report("story", book);
    ok("story: all 12 pages, in order, each once", same(await said(), seq(12)), [await said(), await text("[data-testid=ai-prepare-error]")]);
    ok("story: every page was answered exactly once", once(await answered(book)), await answered(book));
    // The page is in another language than the narration: while Gemini works on it, reading has not "stopped".
    await b.evaluate(`(() => { const e = document.getElementById("story-language"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "hi"); e.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
    await sleep(1000); await press("Restart");
    const stopped = async () => /Reading stopped here/.test(await text("[data-testid=ai-prepare-error]"));
    ok("story: without AI narration the page says reading stopped", await until(stopped, 15000), (await text("main")).slice(0, 500));
    ok("story: its AI narration is asked for", await press("AI narrate story") && await until(async () => /Preparing page/.test(await text("main")), 5000));
    let wrong = 0, looks = 0; for (; looks < 15 && /Preparing page/.test(await text("main")); looks++) { if (await stopped()) wrong++; await sleep(150); }
    ok("story: while it is prepared the page does not say reading stopped", looks > 5 && wrong === 0, { looks, wrong });
  },
};
for (const [name, run] of Object.entries(parts)) {
  if (only && !only.split(",").includes(name)) continue;
  try { await run(); } catch (e) { ok(`${name}: ran to its end`, false, String(e?.stack ?? e).slice(0, 400)); }
}
ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
await plan({ pauses: [4, 15, 45, 90, 240, 420, 600] });
await b.close();
console.log(fails ? `${fails} FAILED` : "ALL PASS");
process.exit(fails ? 1 : 0);
