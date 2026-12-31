// Books and Magic Copy-Paste in Hindi while the translation is still arriving
// (26 Dec): the first word comes with the first finished paragraph, everything
// is said once and in order, never untranslated, and no request is made twice.
// node e2e/early_text.mjs <web> <api> <debug port>   MEASURE=1: only the times
import { launch, sleep } from "./cdp.mjs";
const [web, api, port] = process.argv.slice(2);
const measure = !!process.env.MEASURE;
let fails = 0;
const ok = (name, cond, info = "") => { if (measure) return; if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name} — ${typeof info === "string" ? info : JSON.stringify(info)}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
const plan = (stream, o = {}) => J("/__e2e/config", "POST", { delay: 0.5, stream, ...o });
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "hi" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
const b = await launch({ port: +port });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");
(() => { const v = [{ name: "Test Hindi", lang: "hi-IN", voiceURI: "h", localService: true, default: true }]; let cur = null, tm = null; window.__said = []; window.__ms = 600;
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { (window.__langs ??= []).push(u.voice?.lang || u.lang); cur = u; s.speaking = true; const e = { t: u.text, a: Date.now(), z: 0 }; __said.push(e); setTimeout(() => u.onstart?.({ type: "start", utterance: u }), 5); tm = setTimeout(() => { e.z = Date.now(); cur = null; s.speaking = false; u.onend?.({ type: "end", utterance: u }); }, window.__ms); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; u?.onerror?.({ type: "error", error: "canceled", utterance: u }); }, pause() {}, resume() {} };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} }; })();` });
const said = () => b.evaluate("window.__said");
const text = (sel = "body") => b.evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const click = (id) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="${id}"]'); if (!e || e.disabled) return false; e.click(); return true; })()`);
const until = async (fn, ms = 40000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(80); } return false; };
const WORDS = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"];
const story = (tag) => WORDS.map((w) => `The ${tag} guard number ${w} walked slowly to the old gate.`);
// Which paragraphs were said ("?" = something untranslated was spoken).
const heard = async (tag) => (await said()).filter((x) => x.t.includes(tag)).map((x) => { const i = WORDS.findIndex((w) => x.t.includes(`number ${w} `)); return (/[\u0900-\u097f]/.test(x.t) ? "" : "?") + i; });
const inOrder = async (tag, n = 10) => (await heard(tag)).join() === Array.from({ length: n }, (_, i) => i).join();
const asked = async (tag) => (await J("/__e2e/started")).filter((x) => x.book === "translation" && x.page.includes(tag)).map((x) => x.n);
const newBook = async (tag) => {
  const r = await J("/api/books/import-text", "POST", { title: `Book ${tag}`, text: story(tag).join("\n\n") });
  const id = r.book_id ?? r.book?.book_id;
  await b.send("Page.navigate", { url: `${web}/books/${id}` });
  if (!(await until(async () => (await text()).includes(`${tag} guard number one`)))) throw new Error(`book ${tag} not opened: ${JSON.stringify(r).slice(0, 200)}`);
  await until(async () => b.evaluate(`!!document.querySelector('[data-testid="book-play"]:not([disabled])')`)); await sleep(400); return id;
};
const paste = async (html, pictures = 0) => {
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(1500);
  await b.evaluate(`(async () => { const dt = new DataTransfer();
    for (let i = 1; i <= ${pictures}; i++) { const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 56px sans-serif"; g.fillText("GATE " + i + " OPENS", 40, 200 + i * 20);
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" })); }
    dt.setData("text/html", ${JSON.stringify(html)}); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
  if (!(await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))))) throw new Error("not pasted");
  await until(() => b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus === "available" && document.querySelector("[data-testid=magic-ai]").checked`)); await sleep(500);
};
const wait = async (tag, t0) => { await until(async () => (await said()).some((x) => x.t.includes(tag))); return (((await said()).find((x) => x.t.includes(tag))?.a ?? NaN) - t0) / 1000; };
const PACE = { first: 3, each: 0.5 }; // 8 s for the whole answer
const times = {};
try {
  // 1. Books
  await plan(PACE); await newBook("red"); let t0 = Date.now(); await click("book-play");
  times.books = await wait("red", t0);
  await until(async () => (await heard("red")).length >= 10, 30000); await sleep(900);
  const gaps = (await said()).slice(1).map((x, i, l) => x.a - (i ? l[i - 1] : { z: x.a }).z).slice(1);
  times.books_longest_gap = Math.max(...gaps) / 1000;
  ok("Books: the first word comes with the first paragraph, not after the last", times.books < 5.5, `${times.books.toFixed(1)} s; the whole answer takes 8 s`);
  ok("Books: every paragraph once, in order, in Hindi", await inOrder("red"), await heard("red"));
  ok("Books: one request", (await asked("red")).join() === "10", await asked("red"));

  // 2. Magic Copy-Paste, text only
  await plan(PACE); await paste(story("blue").map((p) => `<p>${p}</p>`).join("")); t0 = Date.now(); await click("magic-play");
  times.magic_text = await wait("blue", t0);
  await until(async () => (await heard("blue")).length >= 10, 30000); await sleep(600);
  ok("Magic: the first word comes with the first paragraph", times.magic_text < 5.5, `${times.magic_text.toFixed(1)} s`);
  ok("Magic: every paragraph once, in order, in Hindi", await inOrder("blue"), await heard("blue"));
  ok("Magic: one request", (await asked("blue")).join() === "10", await asked("blue"));

  // 3. A chapter whose only text is its title: nothing to translate, the pictures at once.
  await plan({ first: 6, each: 0.5 }, { delay: 1 }); await paste(`<h2>Silver Rain - 006 The Pale Gate</h2>` + [1, 2, 3, 4].map((i) => `<img src="https://example.invalid/p${i}.png">`).join(""), 4);
  t0 = Date.now(); await click("magic-play");
  times.title_first_word = await wait("Silver Rain", t0);
  await until(async () => (await said()).some((x) => /Page 1/.test(x.t)), 40000); times.title_first_picture = ((await said()).find((x) => /Page 1/.test(x.t))?.a - t0) / 1000;
  ok("Magic: a title alone is read as it is, without a request", times.title_first_word < 3 && (await asked("Silver Rain")).length === 0, times);
  ok("Magic: all four pictures follow, in order", await until(async () => (await said()).some((x) => /Page 4/.test(x.t)), 40000) && (await said()).map((x) => /Page (\d)/.exec(x.t)?.[1]).filter(Boolean).filter((x, i, l) => x !== l[i - 1]).join() === "1,2,3,4", (await said()).map((x) => x.t.slice(0, 30)));
  if (measure) { console.log(`INFO ${JSON.stringify(times)}`); b.close(); process.exit(0); }

  // 4. One paragraph comes back in English: only that one is asked for again; it is never spoken in English.
  await plan({ ...PACE, leave: ["number five "] }); await newBook("green"); await click("book-play");
  await until(async () => (await heard("green")).length >= 10, 40000); await sleep(600);
  ok("left in English: said in Hindi all the same, in order", await inOrder("green"), await heard("green"));
  ok("left in English: only that paragraph is asked for again", (await asked("green")).concat((await asked("number five")).filter((n) => n === 1)).join().startsWith("10,1"), await J("/__e2e/started").then((l) => l.slice(-2)));

  // A page opened directly (or refreshed) in Hindi uses the Hindi voice; it kept the English one before.
  ok("opened directly: the Hindi voice is used", !/No English voice/.test(await text()) && await b.evaluate("window.__langs.every((l) => l.startsWith('hi'))"), await b.evaluate("[...new Set(window.__langs)]"));

  // 5. The answer breaks off: what was there is read, the rest follows by itself.
  await plan({ ...PACE, break_after: 4 }); await newBook("white"); await click("book-play");
  await until(async () => (await heard("white")).length >= 10, 60000); await sleep(600);
  ok("broken off: every paragraph once, in order", await inOrder("white"), await heard("white"));
  ok("broken off: only the missing paragraphs are asked for again", (await J("/__e2e/started")).slice(-2).map((x) => x.n).join() === "10,6", (await J("/__e2e/started")).slice(-2));
  ok("broken off: no error is left on the page", !/could not be translated/.test(await text()));

  // 6. Stop while the rest arrives, then Read aloud: goes on from its place, no second request.
  await plan({ first: 2, each: 1 }); await newBook("black"); await click("book-play");
  await until(async () => (await heard("black")).length >= 2); await click("book-stop"); await sleep(400);
  const n = (await heard("black")).length; await sleep(2500);
  ok("Stop: silent although paragraphs go on arriving", (await heard("black")).length === n, await heard("black"));
  await click("book-play"); await until(async () => (await heard("black")).includes("9"), 40000);
  const h = await heard("black");
  ok("after Stop: goes on from the same paragraph to the end", h.slice(n).join() === Array.from({ length: 11 - n }, (_, i) => n - 1 + i).join(), h);
  ok("after Stop: still one request", (await asked("black")).join() === "10", await asked("black"));
  ok("no page errors", b.errors.length === 0, [...new Set(b.errors)].slice(0, 3));
} catch (e) { fails++; console.log("FAIL the test itself — " + (e?.stack || e)); }
b.close(); console.log(`INFO ${JSON.stringify(times)}`); console.log(fails ? `${fails} FAILED` : "all early-text checks passed"); process.exit(fails ? 1 : 0);
