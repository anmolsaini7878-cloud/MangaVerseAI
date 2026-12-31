// Things people do while the voice is speaking (26 Dec): another layout, page order
// or language, turned pages, a pause during preparation, the app closed and opened.
// node e2e/switches.mjs <web> <api> <debug port> <book>x3   (stand-in Gemini, real request queue)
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
(() => { const v = [{ name: "Test English", lang: "en-US", voiceURI: "t", localService: true, default: true }, { name: "Test Spanish", lang: "es-ES", voiceURI: "s", localService: true, default: false }]; let cur = null, tm = null, left = 0, t0 = 0, end = null; window.__said = []; window.__ms = +(sessionStorage.getItem("ms") || 1000);
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; (window.__langs ??= []).push(u.voice?.lang || u.lang); s.speaking = true; const e = { p: +((u.text || "").match(/Page (\\d+)/) || [])[1] || 0, t: u.text, a: Date.now(), z: 0 }; __said.push(e); setTimeout(() => u.onstart?.({ type: "start", utterance: u }), 5);
    end = () => { e.z = Date.now(); cur = null; s.speaking = false; u.onend?.({ type: "end", utterance: u }); }; left = window.__ms; t0 = Date.now(); s.paused = false; tm = setTimeout(end, left); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; s.paused = false; if (__said.length && !__said.at(-1).z) __said.at(-1).z = Date.now(); u?.onerror?.({ type: "error", error: "canceled", utterance: u }); }, 
  pause() { if (cur && !s.paused) { s.paused = true; clearTimeout(tm); left -= Date.now() - t0; } }, resume() { if (s.paused) { s.paused = false; t0 = Date.now(); tm = setTimeout(end, left); } } };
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
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await until(() => b.evaluate(`!!document.querySelector("header") && location.pathname === "/magic-paste"`)); await sleep(1500);
  await b.evaluate(`sessionStorage.setItem("ms", "${ms}")`);
  await b.evaluate(`(async () => { const dt = new DataTransfer(); let h = "";
    for (let i = 1; i <= ${n}; i++) { const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 72px sans-serif"; g.fillText("${tag} " + i, 60, 260 + 30 * i);
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" })); h += '<img src="https://example.invalid/${tag}' + i + '.png">'; }
    dt.setData("text/html", h); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
  if (!(await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))))) throw new Error("chapter not saved: " + await b.evaluate("location.href") + " " + (await text()).slice(0, 900));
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

const choose = (id, v) => b.evaluate(`(() => { const e = document.querySelector('${id}'); if (!e) return false; Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`);
const key = (k, code) => b.evaluate(`dispatchEvent(new KeyboardEvent("keydown", { key: ${JSON.stringify(k)}, code: ${JSON.stringify(code)}, bubbles: true }))`);
const mouse = async (expr) => { // a real click, as a person's
  const p = await b.evaluate(`(() => { const e = ${expr}; if (!e) return null; e.scrollIntoView({ block: "center" }); const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  if (!p) return false;
  for (const type of ["mousePressed", "mouseReleased"]) await b.send("Input.dispatchMouseEvent", { type, x: p[0], y: p[1], button: "left", clickCount: 1 });
  return true;
};
const seq = (n, from = 1) => Array.from({ length: n - from + 1 }, (_, i) => from + i);
const heardFrom = async (n) => (await said()).slice(n);
const overlap = async () => { const l = await b.evaluate("window.__said"); return l.slice(1).filter((x, i) => l[i].z && x.a < l[i].z - 20).length; };
const only = process.env.MV_SWITCH_ONLY; // "reader": part 5 only
try {
  if (only !== "reader" && only !== "story") {
  // 1. Magic: layout, page order, size of the page and the picture text's language
  //    are changed while the voice is speaking.
  await plan({}); await chapter("SWITCH", 9, 1200);
  await plan({ delay: 0.3, delay_magic: 1 });
  await click("magic-play"); await until(async () => (await said()).includes(2));
  const sent = [];
  for (const v of ["strip", "pages", "flow"]) { sent.push(await choose("[data-testid=magic-view]", v)); await sleep(500); }
  sent.push(await choose("[data-testid=magic-direction]", "rtl")); await sleep(900);
  sent.push(await choose("[data-testid=magic-direction]", "ltr"));
  ok("Magic: layout and order can be changed while it reads", sent.every(Boolean), sent);
  ok("Magic: narration goes on to the end, each picture once", await until(async () => (await said()).includes(9), 45000) && same(await said(), seq(9)), await said());
  let asked = (await started(MAGIC)).map((x) => x.page);
  ok("Magic: no picture was asked for twice", new Set(asked).size === asked.length, asked);
  ok("Magic: never two voices", (await overlap()) === 0);

  // 2. Magic: another narration language while it reads; it stops, and Play goes
  //    on from the same picture in the new language.
  await plan({}); await chapter("TONGUE", 5, 1500);
  await plan({ delay: 0.3, delay_magic: 0.6 });
  await click("magic-play"); await until(async () => (await said()).includes(3));
  await choose("[data-testid=magic-lang]", "es"); await sleep(400);
  let n = (await b.evaluate("window.__said")).length; await sleep(2500);
  ok("Magic: another language stops the old voice", (await b.evaluate("window.__said")).length === n && !(await b.evaluate("speechSynthesis.speaking")));
  n = (await said()).length;
  ok("Magic: Play is offered again", await until(() => click("magic-play"), 5000));
  ok("Magic: it goes on from the same picture to the end", await until(async () => (await heardFrom(n)).includes(5), 40000) && same(await heardFrom(n), seq(5, 3)), await said());

  const spanish = (await b.evaluate("window.__langs")).at(-1);
  ok("Magic: ...in the new language's voice", /^es/.test(spanish), spanish);
  for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });

  // 3. Magic: pages turned while the voice is speaking.
  await plan({}); await chapter("TURN", 6, 1500);
  await plan({ delay: 0.3, delay_magic: 0.6 });
  await click("magic-play"); await until(async () => (await said()).includes(2)); const place = () => b.evaluate(`[document.querySelector("[data-testid=magic-page-select]")?.value, document.querySelector("[data-testid=magic-play]")?.innerText].join()`);
  const places = [await place()]; await click("magic-next"); await sleep(300); places.push(await place()); await click("magic-next"); await sleep(300); places.push(await place());
  ok("Magic: Next goes forward, also in a right-to-left book", places.map((x) => x.split(",")[0]).join() === "1,2,3", places);
  await sleep(700);
  const quiet = (await said()).length; await sleep(1800);
  ok("Magic: Next stops the old picture's voice", (await said()).length === quiet && !(await b.evaluate("speechSynthesis.speaking")), await said());
  await click("magic-play");
  ok("Magic: Play reads on from the shown picture", await until(async () => (await said()).includes(6), 30000) && same(await heardFrom(quiet), seq(6, 4)), { said: await said(), places });

  // 4. The app is closed in the middle and opened again: the place and what was
  //    prepared are still there, nothing is asked for again.
  await plan({}); await chapter("CLOSE", 6, 1500);
  await plan({ delay: 0.3, delay_magic: 0.6 });
  await click("magic-play"); await until(async () => (await said()).includes(3)); const url = await b.evaluate("location.href");
  await until(async () => (await started(MAGIC)).length >= 6, 15000); await sleep(900);
  await b.send("Page.navigate", { url: `${web}/sw.js` }); await sleep(800); // the app is gone
  await b.send("Page.navigate", { url }); await sleep(2500);
  ok("Reopened: Play is there", await until(() => click("magic-play"), 10000));
  ok("Reopened: goes on where it was, to the end", await until(async () => (await said()).includes(6), 30000) && same(await said(), seq(6, 3)), await said());
  asked = (await started(MAGIC)).map((x) => x.page);
  ok("Reopened: nothing was asked for again", new Set(asked).size === asked.length, asked);

  }
  if (only !== "story") {
  // 5. Manga Reader in full screen: another layout while a page is read aloud. The
  //    page is neither read again nor left behind (until 26 Dec: both).
  await plan({ delay: 0.3 });
  await b.send("Page.navigate", { url: `${web}/library` }); await sleep(800); await b.evaluate(`sessionStorage.setItem("ms", "1600")`);
  await b.send("Page.navigate", { url: `${web}/reader/${books[0]}` }); await sleep(3000); await b.send("Page.bringToFront"); await sleep(400);
  const heard = async () => (await b.evaluate("window.__said")).map((x) => +(/PAGE\s*(\d)/i.exec(x.t || "") || [])[1]).filter(Boolean);
  const seen = () => b.evaluate(`[...document.querySelectorAll("img[src*='/pages/']")].map((i) => +(i.src.match(/pages\\/(\\d+)/) || [])[1]).filter(Boolean).sort()`);
  await mouse(`document.querySelector("[aria-label=Fullscreen]")`);
  ok("Reader: full screen", await until(() => b.evaluate(`!!document.fullscreenElement && !!document.querySelector("[data-testid=fs-play]")`), 6000));
  await key("2", "Digit2"); await sleep(300);
  await mouse(`document.querySelector("[data-testid=fs-play]")`);
  ok("Reader: two pages side by side are read one after the other", await until(async () => (await heard()).at(-1) === 2, 25000) && same(await seen(), [1, 2]), { heard: await heard(), seen: await seen() });
  await sleep(300); await key("1", "Digit1"); await sleep(700);
  ok("Reader: one page from two: the page being read is shown and not read again", same(await seen(), [2]) && same(await heard(), [1, 2]), { heard: await heard(), seen: await seen() });
  await until(async () => (await heard()).at(-1) === 3, 8000); await sleep(200);
  ok("Reader: ...and the picture turns with the voice", same(await seen(), [3]), await seen());
  await key("2", "Digit2");
  await until(async () => (await heard()).at(-1) === 4, 8000); await sleep(300);
  ok("Reader: two pages from one: the pair stays whole", same(await seen(), [3, 4]), await seen());
  await until(async () => (await heard()).at(-1) === 5, 8000); await sleep(200); await key("1", "Digit1");
  await until(async () => (await heard()).at(-1) === 6, 8000); await sleep(300);
  ok("Reader: one page again: voice and picture stay together", same(await seen(), [6]), { heard: await heard(), seen: await seen() });
  await key("3", "Digit3"); await until(async () => (await heard()).at(-1) === 8, 12000);
  ok("Reader: to the end, every page once, one voice", same(await heard(), seq(8)) && (await overlap()) === 0, await heard());
  await b.evaluate("document.exitFullscreen().then(() => 1)"); await sleep(500);

  }
  // 6. Story Mode: a page turned by hand, pause and continue while pages are prepared.
  await plan({ delay: 1.2 }); await b.send("Page.navigate", { url: `${web}/library` }); await sleep(1200); await story(books[1], 1500); await press("AI narrate story");
  await until(async () => (await said()).includes(1)); const before = (await said()).length;
  const pressed = await until(() => press("⏸ Pause"), 5000); await sleep(600); const held = (await b.evaluate("window.__said")).length; await sleep(2500);
  ok("Story: paused while pages are prepared, it is silent", pressed && (await b.evaluate("window.__said")).length === held);
  ok("Story: Resume is there", await press("▶ Resume"));
  ok("Story: every page to the end, in order", await until(async () => (await text()).includes("End of story"), 40000) && same(await said(), [1, 2, 3, 4]), [before, await said()]);
  ok("Story: never two voices", (await overlap()) === 0);
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 400)); } finally { b.close(); }
console.log(fails ? `${fails} switching checks failed` : "all switching checks passed");
process.exit(fails ? 1 : 0);
