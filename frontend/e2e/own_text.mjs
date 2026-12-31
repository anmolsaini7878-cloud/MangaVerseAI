// Reading without AI (25 Dec, round 35): a book whose text was never recognised.
// Every page is read or says why not, always the NEXT page follows, other speech
// in between never turns a page, and an answer for a language that was left never
// lands in the one that is open. Story Mode and the Manga Reader (in REAL full
// screen: real mouse clicks, the browser's own function).
// node e2e/own_text.mjs <web> <api> <debug port> <book for Story> <book for the Reader>
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, book, book2, part] = process.argv.slice(2);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name} — ${typeof info === "string" ? info : JSON.stringify(info)}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
const t0 = Date.now() / 1000;
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
const b = await launch({ port: +port });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1");
{ const of = window.fetch; window.fetch = async (u, o) => { const s = String(u?.url ?? u); if (sessionStorage.getItem("failText") && s.includes("/page-text/1?")) return new Response("{}", { status: 500 }); if (window.__slowLang && s.includes("lang=" + window.__slowLang) && s.includes("/segments/generate")) await new Promise((r) => setTimeout(r, 2500)); return of(u, o); }; }
(() => { const v = [{ name: "Test English", lang: "en-US", voiceURI: "t", localService: true, default: true }]; let cur = null, tm = null; window.__said = []; window.__ms = +(sessionStorage.getItem("ms") || 1000);
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => (window.__noVoice ? [{ name: 'Only German', lang: 'de-DE', voiceURI: 'd', localService: true, default: true }] : v), addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; s.speaking = true; const e = { p: +((u.text || "").match(/Page (\\d+)/) || [])[1] || 0, t: u.text, a: Date.now(), z: 0 }; __said.push(e); setTimeout(() => u.onstart?.({ type: "start", utterance: u }), 5);
    tm = setTimeout(() => { e.z = Date.now(); cur = null; s.speaking = false; u.onend?.({ type: "end", utterance: u }); }, window.__ms); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; if (__said.length && !__said.at(-1).z) __said.at(-1).z = Date.now(); u?.onerror?.({ type: "error", error: "canceled", utterance: u }); }, pause() {}, resume() {} };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} }; })();` });
const said = () => b.evaluate("window.__said.map((x) => x.t)");
const WORDS = [["DOOR", 1], ["WHO", 3], ["LEAVE", 5], ["HOUSE", 6]];
const pages = async () => (await said()).map((t) => WORDS.find(([w]) => t.toUpperCase().includes(w))?.[1] ?? t).filter((x, i, l) => x !== l[i - 1]);
const text = (sel = "body") => b.evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const at = (t) => `[...document.querySelectorAll("button")].find((e) => !e.disabled && e.offsetParent && e.innerText.trim().includes(${JSON.stringify(t)}))`;
const mouse = async (expr) => { // a real click, as a person's
  const p = await b.evaluate(`(() => { const e = ${expr}; if (!e) return null; e.scrollIntoView({ block: "center" }); const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`);
  if (!p) return false;
  for (const type of ["mousePressed", "mouseReleased"]) await b.send("Input.dispatchMouseEvent", { type, x: p[0], y: p[1], button: "left", clickCount: 1 });
  return true;
};
const until = async (fn, ms = 40000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(80); } return false; };
const same = (a, l) => a.join() === l.join();
const shown = () => b.evaluate(`+(document.body.innerText.match(/Page (\\d+) \\/ \\d+/) || [])[1]`);
const openStory = async (id = book) => { await b.send("Page.navigate", { url: `${web}/story/${id}` }); await sleep(700); await until(async () => !!(await b.evaluate(`!!(${at("▶ Play")} || document.querySelector("[data-testid=start-own-text]"))`))); await sleep(400); };
const speed = (ms) => b.evaluate(`sessionStorage.setItem("ms", "${ms}"); window.__ms = ${ms}; 1`);

try {
  if (part !== "reader") {
  // ---- Story Mode
  await openStory(); await speed(500);
  await b.evaluate(`window.__seen = []; setInterval(() => { const m = document.querySelector("img[src*='/pages/'][src$='/image']")?.src.match(/pages\\/(\\d+)\\//); if (m && __seen.at(-1) !== +m[1]) __seen.push(+m[1]); }, 40)`);
  ok("Story: a book nobody ran OCR on can be read at once", await mouse(`document.querySelector("[data-testid=start-own-text]")`), "");
  await J(`/api/library/${book}/pages/4/ocr/correct`, "POST", { corrected_text: "... !!" }); // a page of signs only
  const end = await until(async () => (await text()).includes("End of story"), 60000);
  ok("Story: every page with text is read, in order, once", end && same(await pages(), [1, 3, 5, 6]), await said());
  ok("Story: pages without a word (2, 4) are shown on the way", same(await b.evaluate("window.__seen"), [1, 2, 3, 4, 5, 6]), await b.evaluate("window.__seen"));
  ok("Story: finished only at the end screen", (await J(`/api/story/progress/${book}`)).completed === true);

  // A jump to a page without text: the page after THAT one follows (it went back to page 2 of the text list).
  await mouse(at("Start again")); await sleep(300); await speed(1500);
  await until(async () => (await said()).length > 4); await b.evaluate("window.__said.length = 0");
  await mouse(at("Next ▶")); await sleep(200); await mouse(at("Next ▶")); await sleep(200); await mouse(at("Next ▶")); await sleep(300);
  const jumped = await shown(); await speed(500);
  await until(async () => (await text()).includes("End of story"), 30000);
  ok("Story: after a jump to page 4 (no text) come 5 and 6, never an earlier page", jumped === 4 && same((await pages()).slice(-2), [5, 6]) && !(await pages()).includes(1), { jumped, said: await pages() });

  // Pause on a page without text holds there; Continue goes on.
  await mouse(at("Start again")); await sleep(300); await speed(400);
  await until(async () => (await shown()) === 2); await mouse(at("⏸ Pause")); await sleep(3500);
  const held = await shown(); await mouse(at("▶ Continue"));
  ok("Story: Pause on a page without text holds, Continue goes on", held === 2 && await until(async () => (await shown()) === 3, 8000), { held });
  // Stop, then Play: the same page again.
  await speed(3000); await until(async () => (await shown()) === 5); await sleep(300); await mouse(`document.querySelector("[data-testid=story-stop]")`); await sleep(1200);
  const n = (await said()).length;
  ok("Story: Stop is silent and stays", (await shown()) === 5 && !(await b.evaluate("speechSynthesis.speaking")));
  await mouse(at("▶ Play")); await sleep(500);
  ok("Story: Play reads that page again", (await said()).length === n + 1 && /LEAVE/i.test((await said()).at(-1)), (await said()).at(-1));

  // Other speech (the app's own narrator, a pronunciation tried out) in the middle of a page.
  await speed(700); await mouse(at("Story tools")); await sleep(700);
  await mouse(`[...document.querySelectorAll("button,[role=tab]")].find((e) => /pronunc|say it|names/i.test(e.innerText))`); await sleep(500);
  const tried = await b.evaluate(`(() => { const i = [...document.querySelectorAll("input")].filter((e) => /say|sound|spoken/i.test((e.placeholder || "") + (e.getAttribute("aria-label") || ""))).at(-1); if (!i) return "no field: " + [...document.querySelectorAll("input")].map((e) => e.placeholder + "|" + e.getAttribute("aria-label")).join(";"); Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(i, "Kay ell"); i.dispatchEvent(new Event("input", { bubbles: true })); return "ok"; })()`);
  const before = await shown(); await sleep(200); await mouse(at("▶ Try")); await sleep(2500);
  ok("Story: trying out a pronunciation turns no page", tried === "ok" && /Kay ell/.test((await said()).at(-1)) && (await shown()) === before, { tried, before, now: await shown(), last: (await said()).at(-1) });

  // A language left again before its answer came: that answer never lands here.
  await openStory(); await b.evaluate(`window.__slowLang = "es"; 1`);
  const pick = (v) => b.evaluate(`(() => { const e = document.querySelector("#story-language") ?? document.querySelector("select[id*=language]"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "${v}"); e.dispatchEvent(new Event("change", { bubbles: true })); return e.value; })()`);
  await pick("es"); await sleep(300);
  const back = await until(async () => { await J("/api/settings/response_language", "PUT", { key: "response_language", value: "en" }); return b.evaluate(`!!document.querySelector("#story-language")`); }, 1500);
  if (back) await pick("en");
  await sleep(4500);
  if (back) ok("Story: a late answer of the language before does not land here", !/in another language/.test(await text()), (await text()).slice(0, 200));
  else { ok("Story: English page text is not read as Spanish", /in another language/.test(await text()), ""); await pick("en"); await sleep(2500); ok("Story: back in English the page has its text", !/in another language/.test(await text())); }

  // The pages' own text chosen by hand, in another language than the narration: read, not asked about again (29 Dec).
  const form = new FormData();
  form.append("files", new Blob([await (await fetch(`${web}/api/library/${book}/pages/1/image`)).arrayBuffer()], { type: "image/png" }), "One Page.png");
  const one = (await (await fetch(`${web}/api/import`, { method: "POST", headers: { Origin: web }, body: form })).json()).id;
  await J("/api/settings/response_language", "PUT", { key: "response_language", value: "es" });
  await b.evaluate(`localStorage.setItem("mangaverse.response_language", "es")`); await openStory(one); await b.evaluate("window.__said.length = 0");
  await b.evaluate(`speechSynthesis.getVoices().push({ name: "Test Spanish", lang: "es-ES", voiceURI: "es", localService: true, default: false }); 1`);
  await mouse(`document.querySelector("[data-testid=start-own-text]")`);
  ok("Story: own text chosen by hand is read although it is English and the narration Spanish", await until(async () => /DOOR/i.test((await said()).join()), 20000) && !/in another language/.test(await text()), { said: await said(), note: (await text()).match(/.{0,80}another language.{0,60}/)?.[0] });
  ok("Story: and it ends as a story that was read", await until(async () => /End of story/.test(await text()), 20000) && !/Nothing could be read/.test(await text()), (await text()).slice(-200));
  await J("/api/settings/response_language", "PUT", { key: "response_language", value: "en" }); await b.evaluate(`localStorage.setItem("mangaverse.response_language", "en")`);
  }
  // ---- Manga Reader, full screen
  await b.send("Page.navigate", { url: `${web}/story/${book2}` }); await until(async () => !!(await shown())); // only its page 4 was read before
  ok("Story: starts at page 1, not at the only page that was recognised before", (await shown()) === 1, await shown());
  // A page whose text cannot be recognised: said so, and trying again never means Gemini.
  await b.evaluate(`sessionStorage.setItem("failText", "1")`); await openStory(book2); await mouse(at("▶ Play"));
  const stuck = await until(async () => /text of page 1 could not be recognised/.test(await text()), 15000);
  const offers = await b.evaluate(`[!!document.querySelector("[data-testid=ai-prepare-retry]"), document.querySelector("[data-testid=read-own-text]")?.innerText].join()`);
  ok("Story: text that cannot be recognised is said, with Try again (not Gemini)", stuck && /^false,.*Try again/.test(offers) && !(await said()).length, offers);
  await b.evaluate(`sessionStorage.removeItem("failText")`); await mouse(`document.querySelector("[data-testid=read-own-text]")`);
  ok("Story: Try again reads that page", await until(async () => /OPEN/i.test((await said()).join()), 20000), await said());
  await b.send("Page.navigate", { url: `${web}/library` }); await sleep(1200); await speed(900);
  await b.send("Page.navigate", { url: `${web}/reader/${book2}` }); await sleep(3000);
  await b.send("Page.bringToFront"); await sleep(500); // a page in the background is refused full screen
  await mouse(`document.querySelector("[aria-label=Fullscreen]")`);
  await sleep(700); if (!(await b.evaluate("!!document.fullscreenElement"))) console.log("INFO", await b.evaluate(`JSON.stringify([...document.querySelectorAll("[aria-label=Fullscreen]")].map((e) => { const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)?.outerHTML.slice(0, 90)]; })) + document.body.innerText.slice(0, 500) + " policy=" + document.fullscreenEnabled + " " + navigator.userActivation.hasBeenActive`));
  const fs = await until(() => b.evaluate(`!!document.fullscreenElement && document.fullscreenElement.contains(document.querySelector("[data-testid=fs-play]"))`), 5000);
  ok("Reader: REAL full screen (the browser's own)", fs, await b.evaluate(`String(document.fullscreenElement?.tagName) + " " + innerWidth + "x" + innerHeight + " native=" + /native code/.test(Element.prototype.requestFullscreen.toString())`));
  if (!fs) throw new Error("no full screen");
  await b.evaluate(`window.__pages = []; setInterval(() => { const m = [...document.querySelectorAll("img[src*='/pages/']")].map((i) => i.src.match(/pages\\/(\\d+)/)?.[1])[0]; if (m && __pages.at(-1) !== +m) __pages.push(+m); }, 40)`);
  await mouse(`document.querySelector("[data-testid=fs-play]")`);
  ok("Reader: a book nobody ran OCR on is read, in order, once, to the end", await until(async () => /End of the book/.test(await text("[data-testid=fs-narration-note]")), 60000) && same(await pages(), [1, 3, 5, 6]), { said: await pages(), note: await text("[data-testid=fs-narration-note]") });
  ok("Reader: every page was shown", same(await b.evaluate("window.__pages"), [1, 2, 3, 4, 5, 6]), await b.evaluate("window.__pages"));
  ok("Reader: still in full screen after five page turns", await b.evaluate("!!document.fullscreenElement"));
  await b.evaluate("document.exitFullscreen().then(() => 1)"); await sleep(600);
  ok("Reader: leaving full screen gives the normal controls back", !(await b.evaluate("!!document.fullscreenElement")) && await b.evaluate(`!!document.querySelector("[aria-label=Fullscreen]")`));

  // ---- no voice for the language: said, and the page stays
  await b.send("Page.navigate", { url: `${web}/reader/${book2}` }); await sleep(2500);
  await b.evaluate("window.__noVoice = true; 1"); await mouse(`document.querySelector("[aria-label=Fullscreen]")`); await sleep(700);
  const from = await b.evaluate(`document.querySelector("img[src*='/pages/']")?.src.match(/pages\\/(\\d+)/)?.[1]`);
  if (!(await mouse(`document.querySelector("[data-testid=fs-play]")`))) console.log("INFO no play button");
  ok("Reader: without a matching voice nothing is spoken, it says so and stays", await until(async () => /No English voice/.test(await text("[data-testid=fs-narration-note]")), 20000) && (await said()).length === 0
    && from === await b.evaluate(`document.querySelector("img[src*='/pages/']")?.src.match(/pages\\/(\\d+)/)?.[1]`), await text("[data-testid=fs-narration-note]"));

  ok("nothing was sent to Gemini", (await J("/__e2e/started")).filter((x) => x.at > t0 && [book, book2].includes(x.book)).length === 0);
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 400)); } finally { b.close(); }
console.log(fails ? `${fails} own-text checks failed` : "all own-text checks passed");
process.exit(fails ? 1 : 0);
