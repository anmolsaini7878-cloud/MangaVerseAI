// Magic Copy-Paste and Story Mode while Gemini is slow or failing (23 Dec): a
// request nobody waits for any more never holds up the active reader, a page that
// was not sent is not called a failure, a failed picture does not end the chapter.
// node e2e/flow.mjs <web> <api> <debug port> <book>x3   (stand-in Gemini, real request queue)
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

const only = process.env.MV_FLOW_ONLY; // "new": parts 7 and 8 only
try {
  if (only !== "new") {
  // 1. The owner's 23 Dec: a Magic picture is on its way in an outage, the reader
  //    leaves for the story. Its page is asked for at once, not after the picture.
  await plan({}); await chapter("LEFT", 3, 1500);
  await plan({ delay: 0.5, delay_magic: 14, outage_s: 0, fail_once: [1], fail_code: "timeout" });
  const state0 = (await J("/api/ai/gemini/quota-status")).state; // an earlier suite may have left its own warning
  await click("magic-play"); await until(async () => (await started(MAGIC)).length > 0);
  await click("magic-stop"); await sleep(300);
  await story(books[0], 1500); const t0 = Date.now(); await press("AI narrate story");
  await until(async () => (await started(books[0])).length > 0);
  const waited = (Date.now() - t0) / 1000;
  ok("left for the story: its page is asked for at once", waited < 3, `${waited.toFixed(1)} s (the picture nobody waits for takes 14 s)`);
  await until(async () => (await said()).includes(1));
  await sleep(Math.max(0, 15500 - (Date.now() - t0))); // the old picture has failed by now
  const quota = await J("/api/ai/gemini/quota-status");
  ok("its late failure starts no outage and no warning", !quota.health.failing && quota.state === state0, { before: state0, state: quota.state, failing: quota.health.failing });
  ok("...and it was counted as sent, left and timed out", quota.today.abandoned >= 1 && quota.today.timeouts >= 1, quota.today);
  ok("story reads to its end, every page once", await until(async () => (await text()).includes("End of story")) && same(await said(), [1, 2, 3, 4]), await said());

  // 2. A page held back because of an EARLIER failure: said so, no try used up.
  await plan({ delay: 0.5, group: 1 }); await story(books[1], 9000); await press("AI narrate story");
  await until(async () => (await said()).includes(1)); await plan({ delay: 2.5, outage_s: 6, group: 1 });
  const sentBefore = (await started(books[1])).length;
  const seen = new Set();
  await until(async () => { const n = await text("[data-testid=gemini-recovery]"); if (n) seen.add(n.replace(/\d+ s\b/, "N s")); return (await started(books[1])).length >= 4; }, 30000);
  const notes = [...seen];
  console.log(`INFO held back: ${sentBefore} pages sent before the outage; all: ${JSON.stringify((await J("/__e2e/gemini-calls")).filter((x) => x.book === books[1]).map((x) => [x.page, +(x.ended - x.started).toFixed(1)]))}`);
  ok("held back: the page is said to be not sent yet", notes.some((n) => /has not been sent to Gemini yet/.test(n)), notes);
  ok("held back: never called a retry of that page", notes.length > 0 && !notes.some((n) => /automatic try|asked again/.test(n)));
  ok("the page being read plays on meanwhile", same(await said(), [1]) || same(await said(), [1, 2]), await said());
  await b.evaluate("window.__ms = 800");
  ok("...and the story goes on to its end, every page once", await until(async () => (await text()).includes("End of story")) && same(await said(), [1, 2, 3, 4]), await said());
  ok("no page was asked for twice", new Set((await started(books[1])).map((x) => x.page)).size === (await started(books[1])).length);

  // 3. A failed picture in the middle (Gemini busy): goes on by itself, in order,
  //    and the pictures after it come with the repeated request.
  await plan({}); await chapter("MIDDLE", 6, 700);
  await plan({ delay: 0.3, delay_magic: 2, fail_once: [2] });
  await click("magic-play");
  ok("failed middle picture: read to the end by itself, in order", await until(async () => (await said()).includes(6), 60000) && same(await said(), [1, 2, 3, 4, 5, 6]), await said());
  let reqs = await started(MAGIC); const at = new Set(reqs.map((x) => x.at.toFixed(1)));
  console.log(`INFO failed middle picture: ${at.size} requests for 6 pictures, silence between pictures ${await silence()} s`);
  ok("failed middle picture: at most one request more than without the failure", at.size <= 4, [...reqs.map((x) => `${x.page}/${x.with}`)]);

  // 4. A picture Gemini refuses: said clearly, and the chapter goes on from there.
  await plan({}); await chapter("REFUSED", 4, 500);
  const refuse = { delay: 0.3, delay_magic: 0.5, fail_once: [2], fail_code: "content_blocked" };
  await plan(refuse); await click("magic-play");
  // Refused to the read-ahead and to narration itself: refused until it is said.
  const stopped = await until(async () => { if (await text("[data-testid=magic-narration-failure]")) return true; await plan(refuse); return false; }, 20000);
  ok("refused picture: it is said, and nothing after it is read", stopped && same(await said(), [1]), { note: (await text("[data-testid=magic-narration-failure]")).slice(0, 160), said: await said() });
  await plan({ delay: 0.3, delay_magic: 0.5, fail_clear: true });
  ok("refused picture: Retry is offered", await click("magic-narration-retry"));
  ok("refused picture: Retry goes on from there without starting over", await until(async () => (await said()).includes(4)) && same(await said(), [1, 2, 3, 4]), { stopped, said: await said() });

  // 5. Pictures are heard faster than they are read: Pause fills the store.
  await plan({}); await chapter("SHORT", 7, 300);
  await plan({ delay: 0.3, delay_magic: 2.5, group: 3 });
  await click("magic-play"); await until(async () => (await said()).includes(1));
  const tip = await until(async () => /Press Pause for a while/.test(await text("[data-testid=magic-progress]")), 5000);
  await click("magic-pause"); await sleep(500); const before = await said();
  let now1; // the next picture is first read on this PC, then sent
  const counted = await until(async () => { now1 = (await J("/api/ai/gemini/quota-status")).today; return now1.running >= 1; }, 8000);
  ok("a request on its way is counted", counted, now1);
  await sleep(9000);
  ok("paused: silent, the next pictures are still prepared", same(await said(), before) && new Set((await started(MAGIC)).map((x) => x.page)).size === 7, { said: await said(), tip });
  const t5 = Date.now(); await click("magic-resume"); await until(async () => (await said()).includes(7), 20000);
  ok("continue: the rest without a wait, each picture once", (Date.now() - t5) < 6000 && same(await said(), [1, 2, 3, 4, 5, 6, 7]), { s: (Date.now() - t5) / 1000, said: await said() });
  ok("the hint about Pause was shown", tip);

  // 6. Stop in Magic, and Play again while the request is still on its way.
  await plan({}); await chapter("AGAIN", 3, 600);
  await plan({ delay: 0.3, delay_magic: 3 });
  await click("magic-play"); await until(async () => (await started(MAGIC)).length > 0); await sleep(400);
  await click("magic-stop"); await sleep(4500);
  ok("stopped: nothing starts to speak when the answer comes", (await said()).length === 0, await said());
  reqs = await started(MAGIC); const nBefore = reqs.length; await sleep(1500);
  ok("stopped: nothing more is asked", (await started(MAGIC)).length === nBefore);
  await click("magic-play"); await sleep(500); await click("magic-stop"); await sleep(200); await click("magic-play");
  ok("play again: to the end, each picture once", await until(async () => (await said()).includes(3)) && same((await said()).slice(-3), [1, 2, 3]), await said());
  const asked = (await started(MAGIC)).map((x) => x.page);
  ok("play again: no picture asked for twice", new Set(asked).size === asked.length, asked);
  }

  // 7. The owner's 23 Dec, 14:15:46: Play while Gemini is failing; the next picture
  //    reaches the queue first, and is refused.
  await plan({}); await chapter("FIRST", 3, 900);
  await plan({ delay: 0.3, delay_magic: 0.5, outage_s: 0, slow_start: { 1: 3 }, fail_once: [2], first_pause: 15, group: 1 });
  let t7 = Date.now(); await click("magic-play"); await until(async () => (await said()).includes(1), 45000);
  ok("Play in trouble: the clicked picture is sent first", (await started(MAGIC))[0]?.page === 1, (await started(MAGIC)).map((x) => x.page));
  ok("...and heard without read-ahead's pause", Date.now() - t7 < 8000, `${(Date.now() - t7) / 1000} s`);
  ok("...and the chapter goes on to its end, each picture once", await until(async () => (await said()).includes(3), 45000) && same(await said(), [1, 2, 3]), await said());

  // 8. Narration reaches a page whose read-ahead is on its way and then fails: it
  //    does not wait for read-ahead's long pause. Both readers.
  await plan({}); await chapter("JOINED", 5, 700);
  // Picture 5 is sent after the good answers for 1-4 (an older request would be old news).
  await plan({ delay: 0.3, delay_magic: 4, fail_once: [5], fail_code: "timeout", first_pause: 25 });
  await click("magic-play"); await until(async () => (await said()).includes(4)); t7 = Date.now();
  ok("Magic: joined read-ahead failed, the picture is asked for soon", await until(async () => (await said()).includes(5), 60000) && Date.now() - t7 < 18000, `${(Date.now() - t7) / 1000} s ${JSON.stringify((await started(MAGIC)).map((x) => `${x.page}/${x.with}`))}`);
  await plan({}); await story(books[2], 700); await plan({ delay: 2.5, fail_once: [2], fail_code: "timeout", first_pause: 25 });
  await press("AI narrate story"); await until(async () => (await said()).includes(1)); t7 = Date.now();
  ok("Story: joined read-ahead failed, the page is asked for soon", await until(async () => (await said()).includes(2), 45000) && Date.now() - t7 < 16000, `${(Date.now() - t7) / 1000} s`);
  const asked2 = (await started(books[2])).filter((x) => x.page === 2).length;
  ok("...with one repeat, no more", asked2 === 2, asked2);
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 400)); } finally { b.close(); }
console.log(fails ? `${fails} flow checks failed` : "all flow checks passed");
process.exit(fails ? 1 : 0);
