// The owner's 25 Dec: a Chinese chapter ran past 22 pages in 19 s without a word
// (AI narration was off by default, nothing said so clearly) and the listener was
// asked which Chinese script it is. Every reader, every source language: press
// Play and nothing goes by unheard.
// node e2e/zero_skip.mjs <web> <api> <debug port> <chinese book> <english book, page 2 without text> <reader book> [part]
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, zhBook, gapBook, readerBook] = process.argv.slice(2);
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
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1"); { let fsEl = null; Object.defineProperty(document, "fullscreenElement", { get: () => fsEl, configurable: true }); Element.prototype.requestFullscreen = function () { fsEl = this; document.dispatchEvent(new Event("fullscreenchange")); return Promise.resolve(); }; }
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


const LINES = {
  "zh-Hans": ["我们该走了，时间不多", "你为什么还没说话", "这个问题让我来处理", "他们从东边进来", "请听我说，别动手"],
  "zh-Hant": ["我們該走了，時間不多", "你為什麼還沒說話", "這個問題讓我來處理", "他們從東邊進來", "請聽我說，別動手"],
  ja: ["今日は学校に行きますか", "君の名前は何ですか", "これは大切な本です", "早く逃げてください", "明日また会いましょう"],
  ko: ["지금 어디로 가는 거야", "나는 너를 믿고 있어", "오늘은 정말 춥구나", "빨리 여기서 나가자", "그 사람은 누구였지"],
  es: ["QUE ESTA PASANDO AQUI", "NO ME LO PUEDO CREER", "LA PUERTA ESTABA ABIERTA", "TENGO QUE IR CON ELLA", "PERO ESTE NO ES EL"],
  en: ["WHERE ARE YOU GOING", "I DO NOT BELIEVE YOU", "THE DOOR WAS OPEN", "WE MUST LEAVE HERE", "WHO WAS THAT MAN"] };
const FONT = { "zh-Hans": "Microsoft YaHei", "zh-Hant": "Microsoft JhengHei", ja: "Yu Gothic", ko: "Malgun Gothic", es: "Arial", en: "Arial" };
/** A new chapter of pictures in one language. The AI switch is NOT touched. */
async function chapter(lang, n, ms, art = []) {
  since = Date.now() / 1000;
  await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(1500);
  await b.evaluate(`sessionStorage.setItem("ms", "${ms}")`);
  await b.evaluate(`(async () => { const dt = new DataTransfer(); let h = ""; const L = ${JSON.stringify(LINES[lang])};
    for (let i = 1; i <= ${n}; i++) { const c = document.createElement("canvas"); c.width = 900; c.height = 1100; const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 900, 1100); g.fillStyle = "#000"; g.font = "bold 56px '${FONT[lang]}'";
      if (!${JSON.stringify(art)}.includes(i)) for (let k = 0; k < 4; k++) g.fillText(L[(i + k) % 5], 60, 140 + 110 * k);
      g.strokeRect(50 + i, 640, 780, 380); g.beginPath(); g.arc(300 + 20 * i, 820, 90, 0, 7); g.stroke();
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "p" + i + ".png", { type: "image/png" })); h += '<img src="https://example.invalid/${lang}${ms}-' + i + '.png">'; }
    dt.setData("text/html", h); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
  if (!(await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))))) throw new Error("chapter not saved");
  await open(await b.evaluate("location.href"));
  return (await b.evaluate("location.pathname")).split("/").pop();
}
const open = async (url) => { await b.send("Page.navigate", { url }); await sleep(800); await until(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus`)) === "available"); };
const checked = () => b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.checked`);
const place = () => b.evaluate(`+(document.querySelector("[data-testid=magic-page-label]")?.innerText.match(/Page (\\d+)/) || [])[1]`);
const range = (n) => Array.from({ length: n }, (_, i) => i + 1);
const part = process.argv[8];
const run = (p) => !part || part.split(",").includes(p);

try {
  if (run("magic")) {
  // 1. Any language, nothing chosen, only Play.
  for (const lang of ["zh-Hans", "zh-Hant", "ja", "ko", "es"]) {
    await plan({ delay: 0.3, delay_magic: 1.5 }); const id = await chapter(lang, 5, 500);
    const s = await J(`/api/magic/sessions/${id}`);
    ok(`${lang}: the language is found without being told`, s.language === lang.slice(0, 2), s.language);
    if (lang.startsWith("zh")) ok(`${lang}: the script is found too`, s.chinese_script?.variant === (lang === "zh-Hans" ? "simplified" : "traditional"), s.chinese_script);
    ok(`${lang}: the listener is not asked to choose a script`, !/could not be told|choose/i.test(await text("[data-testid=magic-zh-script]")), await text("[data-testid=magic-zh-script]"));
    ok(`${lang}: AI narration is ready by itself`, await until(checked, 4000));
    await click("magic-play");
    ok(`${lang}: Play reads every picture, in order, once`, await until(async () => (await said()).includes(5), 45000) && same(await said(), range(5)), await said());
    const reqs = await started(MAGIC); const sent = new Set(reqs.map((x) => x.at.toFixed(1))).size;
    ok(`${lang}: no picture asked for twice, no more requests than groups`, new Set(reqs.map((x) => x.page)).size === reqs.length && sent <= 3, { sent, pages: reqs.map((x) => x.page) });
  } }

  if (part === "basic") {
  // Only English and Hindi can be recognised (a new installation): wrong letters are never read out.
  for (const lang of ["zh-Hans", "ja", "ko"]) {
    await plan({ delay: 0.3, delay_magic: 1 }); await chapter(lang, 4, 400);
    await click("magic-play");
    ok(`${lang}, not readable here: Play stops at the first picture and says why`, await until(async () => /not installed/.test(await text("[data-testid=magic-needs-ai]")), 60000), (await text("[data-testid=magic-needs-ai]")).slice(0, 400));
    await sleep(3000);
    ok(`${lang}: nothing was said, nothing sent, the place is kept`, (await b.evaluate("window.__said")).length === 0 && (await started(MAGIC)).length === 0 && (await place()) === 1, (await b.evaluate("window.__said")).map((x) => x.t));
    ok(`${lang}: one press turns AI narration on`, await click("magic-needs-ai-on"));
    ok(`${lang}: ...and every picture is read, in order, once`, await until(async () => (await said()).includes(4)) && same(await said(), range(4)), await said());
  }
  await plan({ delay: 0.3, delay_magic: 0.5 }); await chapter("en", 3, 400); await sleep(1000); await click("magic-play");
  ok("English is read locally as before, nothing sent", await until(async () => (await b.evaluate("window.__said")).length >= 3) && (await started(MAGIC)).length === 0, (await b.evaluate("window.__said")).map((x) => x.t.slice(0, 40)));
  }

  if (run("off") && part !== "basic") {
  // 2. AI was switched off for this chapter (or saved as off by an older version).
  await plan({ delay: 0.3, delay_magic: 0.8 }); const id = await chapter("zh-Hans", 6, 400);
  await J(`/api/magic/sessions/${id}/progress`, "PUT", { block: null, lang: "en", ai: false, mode: "auto" });
  await open(`${web}/magic-paste/${id}`); await sleep(1500);
  ok("switched off: it stays off", !(await checked()));
  await click("magic-play"); await sleep(7000);
  ok("switched off: Play does not run past the pages", (await place()) === 1, { page: await place() });
  ok("...and nothing was sent or said", (await started(MAGIC)).length === 0 && (await said()).length === 0);
  ok("...and says why, with a way on", /cannot be read aloud/.test(await text("[data-testid=magic-needs-ai]")), (await text("[data-testid=magic-needs-ai]")).slice(0, 220));
  ok("one press turns it on", await click("magic-needs-ai-on"));
  ok("...and reads every picture from there", await until(async () => (await said()).includes(6)) && same(await said(), range(6)), await said());
  // An explicit "go on" is respected, and each part left out is counted.
  await J(`/api/magic/sessions/${id}/progress`, "PUT", { block: null, lang: "en", ai: false, mode: "auto" });
  await open(`${web}/magic-paste/${id}`); await click("magic-play"); await until(async () => (await text("[data-testid=magic-needs-ai]")) !== "");
  await click("magic-needs-ai-pass");
  ok("going on without them is the listener's own choice, and is noted", await until(async () => /6 items were not read aloud/.test(await text("[data-testid=magic-not-spoken]")), 15000), await text("[data-testid=magic-not-spoken]"));

  // 3. A chapter in the listener's own language: free and local, as before.
  await plan({ delay: 0.3, delay_magic: 0.5 }); await chapter("en", 3, 400); await sleep(1000);
  ok("English in English: AI is not switched on by itself", !(await checked()));
  await click("magic-play");
  ok("English in English: its own text is read, nothing is sent", await until(async () => (await b.evaluate("window.__said")).length >= 3 && !(await b.evaluate(`!!document.querySelector("[data-testid=magic-stop]")`))) && (await started(MAGIC)).length === 0, (await b.evaluate("window.__said")).map((x) => x.t.slice(0, 40)));

  // 4. A page of drawings only, inside a foreign chapter.
  await plan({ delay: 0.3, delay_magic: 0.8 }); await chapter("ja", 5, 400, [3]); await until(checked, 4000); await click("magic-play");
  ok("a page without text is narrated too, none passed over", await until(async () => (await said()).includes(5)) && same(await said(), range(5)), await said());
  }

  if (run("trouble")) {
  // 5. Gemini busy in the middle (503) and a late answer (504).
  for (const code of ["service_unavailable", "timeout"]) {
    await plan({}); await chapter("zh-Hant", 6, 600); await until(checked, 4000);
    await plan({ delay: 0.3, delay_magic: 1, fail_once: [3], fail_code: code });
    await click("magic-play");
    ok(`${code} in the middle: nothing skipped, nothing said twice`, await until(async () => (await said()).includes(6), 70000) && same(await said(), range(6)), await said());
  }
  // 6. Nothing works for one picture: reading stands there, for good, and Retry goes on.
  await plan({}); await chapter("zh-Hans", 5, 500); await until(checked, 4000);
  const refuse = { delay: 0.3, delay_magic: 0.5, refuse: [3], fail_code: "content_blocked" };
  await plan(refuse); await click("magic-play");
  const stopped = await until(async () => (await text("[data-testid=magic-narration-failure]")) !== "", 45000); await sleep(3000);
  ok("a picture that cannot be narrated: reading stops there", stopped && same(await said(), [1, 2]) && (await place()) === 3, { said: await said(), page: await place() });
  await plan({ delay: 0.3, delay_magic: 0.5, refuse: [], fail_clear: true }); await click("magic-narration-retry");
  ok("Retry goes on with exactly that picture", await until(async () => (await said()).includes(5)) && same(await said(), range(5)), await said());
  }

  if (run("others")) {
  // 7. Story Mode, a Chinese book whose pages were read by OCR, no AI narration yet.
  await plan({ delay: 0.4 });
  await b.send("Page.navigate", { url: `${web}/library` }); await sleep(1200); await b.evaluate(`sessionStorage.setItem("ms", "500")`);
  await b.send("Page.navigate", { url: `${web}/story/${zhBook}` }); await until(async () => /AI narrate story/.test(await text())); await sleep(500);
  await b.send("Input.dispatchMouseEvent", { type: "mousePressed", x: 3, y: 3, button: "left", clickCount: 1 }); await b.send("Input.dispatchMouseEvent", { type: "mouseReleased", x: 3, y: 3, button: "left", clickCount: 1 });
  await press("▶ Play"); await press("Next ▶"); await sleep(4000);
  const raw = (await b.evaluate("window.__said")).map((x) => x.t);
  ok("Story: Chinese page text is never given to the English voice unasked", !raw.some((t) => /[\u4e00-\u9fff]/.test(t)), raw);
  ok("Story: it says the page has no narration", /has no AI narration/.test(await text()), "");
  await b.send("Page.navigate", { url: `${web}/story/${zhBook}` }); await until(async () => /AI narrate story/.test(await text())); await sleep(500);
  await press("Prev"); await sleep(500); // the place kept is page 2 (Next was pressed above)
  await press("AI narrate story");
  ok("Story: every page is narrated, in order, once", await until(async () => (await text()).includes("End of story"), 60000) && same(await said(), range(4)), await said());

  // 8. Story Mode, free local reading: a page without text between two others is shown.
  await b.send("Page.navigate", { url: `${web}/story/${gapBook}` }); await until(async () => /AI narrate story/.test(await text())); await sleep(500);
  await b.evaluate(`window.__seen = []; setInterval(() => { const m = document.querySelector("img[src*='/pages/'][src$='/image']")?.src.match(/pages\\/(\\d+)\\//); if (m && __seen.at(-1) !== +m[1]) __seen.push(+m[1]); }, 60)`);
  await press("Auto"); await press("▶ Play");
  const end = await until(async () => (await b.evaluate("window.__seen")).includes(3), 20000);
  ok("Story: a page without text is shown on the way, not passed over", end && same(await b.evaluate("window.__seen"), [1, 2, 3]), await b.evaluate("window.__seen"));

  // 9. Manga Reader: page text in another language is not its narration.
  await b.send("Page.navigate", { url: `${web}/reader/${readerBook}` }); await sleep(3000);
  await b.evaluate(`document.querySelector("[aria-label=Fullscreen]")?.click(); 1`); await sleep(1500);
  const began = await until(() => click("fs-play"), 8000); await sleep(4000);
  ok("Reader: stays on the page and says what is missing", began && /Page 1 has no/.test(await text("[data-testid=fs-narration-note]")) && (await b.evaluate("window.__said")).length === 0, { began, note: await text("[data-testid=fs-narration-note]"), said: await b.evaluate("window.__said") });

  // 10. Books: a pasted Spanish text, heard in English, is translated first.
  const para = ["La puerta estaba abierta, pero no había nadie en la casa. Ella no sabía qué hacer.", "Cuando el hombre llegó, todos estaban en la calle y él no dijo nada.", "Ahora tengo que irme, pero mañana vuelvo con ellos para ver qué pasa."];
  const book = await J("/api/books/import-text", "POST", { title: "Cuento", text: para.join("\n\n") });
  const bid = book.book?.book_id ?? book.book_id ?? book.id;
  ok("Books: Spanish is recognised", (book.book?.language ?? book.language) === "es", book.book?.language ?? book.language ?? book);
  await b.send("Page.navigate", { url: `${web}/books/${bid}` }); await until(async () => /▶ Read aloud/.test(await text())); await sleep(800);
  await click("book-play"); const all = () => b.evaluate("window.__said.map((x) => x.t)");
  ok("Books: every paragraph is read translated, in order", await until(async () => (await all()).filter((t) => /In English/.test(t)).length >= 3, 30000) && (await all()).every((t, i, l) => i === 0 || t !== l[i - 1]), await all());
  }
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 400)); } finally { b.close(); }
console.log(fails ? `${fails} zero-skip checks failed` : "all zero-skip checks passed");
process.exit(fails ? 1 : 0);
