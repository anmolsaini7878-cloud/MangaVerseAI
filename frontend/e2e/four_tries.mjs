// Owner's rule of 24 Dec: after 4 requests that failed for one part narration
// halts. The place and everything prepared are kept, nothing is asked again by
// itself (not by waiting, not by a refresh); a click goes on from there.
// node e2e/four_tries.mjs <web> <api> <debug port> <book>   (stand-in Gemini, real queue and repeats)
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, ...books] = process.argv.slice(2);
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
    tm = setTimeout(() => { e.z = Date.now(); cur = null; s.speaking = false; u.onend?.({ type: "end", utterance: u }); }, window.__ms); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; if (__said.length && !__said.at(-1).z) __said.at(-1).z = Date.now(); u?.onerror?.({ type: "error", error: "canceled", utterance: u }); }, pause() {}, resume() {} };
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
    for (let i = 1; i <= ${n}; i++) { const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 72px sans-serif"; g.fillText("${tag} " + i, 60, 260 + 30 * i);
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" })); h += '<img src="https://example.invalid/${tag}' + i + '.png">'; }
    dt.setData("text/html", h); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
  if (!(await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))))) throw new Error("chapter not saved");
  const url = await b.evaluate("location.href");
  await b.send("Page.navigate", { url }); await sleep(800); // the voice above knows its length only after a new load
  await until(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus`)) === "available");
  if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("magic-ai");
  await sleep(1500); // the pictures' text is read (local)
}
async function story(book, ms) {
  await b.evaluate(`sessionStorage.setItem("ms", "${ms}")`);
  await b.send("Page.navigate", { url: `${web}/story/${book}` });
  await until(async () => /AI narrate story|▶ (Play|Continue)/.test(await text()));
  await sleep(500);
}

const asked = async (book, page) => (await started(book)).filter((x) => x.page === page).length;
const QUIET = 12000; // the pauses are 1 s here: anything automatic would have come by then
const shorter = { delay: 0.3, pauses: [1, 1, 1, 1, 1, 1, 1] };
try {
  // 1. Magic Copy-Paste, its normal groups: pictures 1-4 are read, 5 and 6 stay busy.
  await plan(shorter); await chapter("FOUR", 6, 700);
  await plan({ ...shorter, busy: [5, 6] }); await click("magic-play");
  const failed = async () => Boolean(await text("[data-testid=magic-narration-failure]"));
  ok("magic: narration halts and says so", await until(failed, 60000), await text("[data-testid=magic-narration-failure]"));
  ok("magic: exactly 4 requests for the picture", (await asked(MAGIC, 5)) === 4, await asked(MAGIC, 5));
  ok("magic: the pictures before it were read once each", same(await said(), [1, 2, 3, 4]), await said());
  let n = (await started(MAGIC)).length; await sleep(QUIET);
  ok("magic: nothing is asked by itself afterwards", (await started(MAGIC)).length === n, { n, now: (await started(MAGIC)).length });
  await b.send("Page.reload", {}); await sleep(3000);
  await until(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus`)) === "available"); await sleep(1500);
  ok("magic: a refresh asks for nothing", (await started(MAGIC)).length === n, (await started(MAGIC)).length - n);
  await plan(shorter); await click("magic-play");
  ok("magic: after the refresh Play goes on at picture 5, to the end", await until(async () => (await said()).includes(6)) && same(await said(), [5, 6]), await said());
  ok("magic: prepared pictures were not asked for again", (await Promise.all([1, 2, 3, 4].map((p) => asked(MAGIC, p)))).every((x) => x === 1), await started(MAGIC).then((l) => l.map((x) => x.page)));

  // 2. Story Mode: page 3 stays busy. It halts there and does not read raw page text.
  const [book] = books; await plan({ ...shorter, group: 1 }); await story(book, 700);
  await plan({ ...shorter, group: 1, busy: [3] }); await press("AI narrate story");
  ok("story: narration halts and says so", await until(async () => /(several|4) requests/i.test(await text("[data-testid=ai-prepare-error]")), 60000), await text("[data-testid=ai-prepare-error]"));
  await sleep(1500);
  ok("story: exactly 4 requests for the page", (await asked(book, 3)) === 4, await asked(book, 3));
  const all = async () => (await b.evaluate("window.__said")).map((x) => x.t.slice(0, 40));
  let before = await all();
  ok("story: pages 1 and 2 read once, nothing read instead of page 3", same(await said(), [1, 2]) && before.length === 2, before);
  n = (await started(book)).length; await sleep(QUIET);
  ok("story: nothing is asked or read by itself afterwards", (await started(book)).length === n && (await all()).length === before.length, { more: (await started(book)).length - n, said: await all() });
  // Still busy: one click allows 4 more, not an endless row.
  await click("ai-prepare-retry"); await until(async () => (await asked(book, 3)) === 8, 60000); await sleep(QUIET);
  ok("story: a click while it is still busy costs at most 4 more", (await asked(book, 3)) === 8, await asked(book, 3));
  await plan({ ...shorter, group: 1 }); await click("ai-prepare-retry");
  ok("story: once Gemini works, Retry goes on at page 3, to the end, each page once", await until(async () => (await said()).includes(5)) && same(await said(), [1, 2, 3, 4, 5]), await all());
  ok("story: pages 1 and 2 were not asked for again", (await asked(book, 1)) === 1 && (await asked(book, 2)) === 1, [await asked(book, 1), await asked(book, 2)]);
  ok("no page errors", !(b.errors?.length), b.errors ?? []);
} catch (e) { ok("the test itself ran", false, String(e?.stack ?? e)); }
await plan({ pauses: [4, 15, 45, 90, 240, 420, 600] });
await b.close?.();
console.log(fails ? `${fails} FAILED` : "ALL PASS");
process.exit(fails ? 1 : 0);
