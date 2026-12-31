// Books read in Hindi while Gemini fails or is slow: a failed section goes on by
// itself, nothing is lost or read twice, Stop ends the session, the place is kept.
// node e2e/books_flow.mjs <web> <api> <debug port> <epub>x3  (stand-in Gemini, real request queue)
import { launch, sleep } from "./cdp.mjs";
const [web, api, port, ...epubs] = process.argv.slice(2);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name} — ${typeof info === "string" ? info : JSON.stringify(info)}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
const plan = (o) => J("/__e2e/config", "POST", { delay: 0.5, real_gate: true, one_slot: false, outage_s: null, translate_fail: 0, ...o });
const setLang = async (v) => { for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: v }); };
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" }); await setLang("hi");
const b = await launch({ port: +port });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");
(() => { const v = [{ name: "Test Hindi", lang: "hi-IN", voiceURI: "h", localService: true, default: true }, { name: "Test English", lang: "en-US", voiceURI: "t", localService: true }]; let cur = null, tm = null; window.__said = []; window.__ms = 500;
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; s.speaking = true; __said.push(u.text); setTimeout(() => u.onstart?.({ type: "start", utterance: u }), 5); tm = setTimeout(() => { cur = null; s.speaking = false; u.onend?.({ type: "end", utterance: u }); }, window.__ms); },
  cancel() { clearTimeout(tm); const u = cur; cur = null; s.speaking = false; u?.onerror?.({ type: "error", error: "canceled", utterance: u }); }, pause() {}, resume() {} };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} }; })();` });
// "2b" = section 2 begins, "2e" = section 2 ends; anything untranslated is kept as it is.
const said = async () => (await b.evaluate("window.__said")).map((t) => { const m = /Section (\d) (b|e)/.exec(t); return m && t.includes("हिंदी") ? m[1] + m[2] : `?${t}`; });
const all = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => [`${from + i}b`, `${from + i}e`]).flat();
const same = (a, l) => a.join() === l.join();
const text = (sel = "body") => b.evaluate(`document.querySelector(${JSON.stringify(sel)})?.innerText ?? ""`);
const click = (id) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="${id}"]'); if (!e || e.disabled) return false; e.click(); return true; })()`);
const until = async (fn, ms = 40000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(100); } return false; };
const asked = async (since) => (await J("/__e2e/started")).filter((x) => x.book === "translation" && x.at > since).map((x) => +/Section (\d)/.exec(x.page)[1]);
async function open(epub) {
  await b.send("Page.navigate", { url: `${web}/books` }); await sleep(1500);
  const root = (await b.send("DOM.getDocument", {})).result.root;
  const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
  await b.send("DOM.setFileInputFiles", { nodeId, files: [epub] });
  if (!(await until(async () => (await text()).includes("Section 1 begins.") && (await text()).includes("Translate this section")))) throw new Error("book not opened");
  await b.evaluate("window.__said = []"); return Date.now() / 1000;
}
try {
  // 1. Section 2 fails while section 1 is read (its read-ahead, then the section itself).
  await plan({}); let t = await open(epubs[0]);
  await click("book-play"); await until(async () => (await said()).length >= 1); await plan({ translate_fail: 2 });
  ok("failed section: read to the end of the book by itself, every paragraph once, in order", await until(async () => (await said()).includes("4e"), 70000) && same(await said(), all(1, 4)), await said());
  const failed = (await J("/__e2e/gemini-calls")).filter((x) => x.translation_failed && x.started > t).length;
  ok("failed section: it really failed, and no section was asked for twice", failed === 2 && same((await asked(t)).sort(), [1, 2, 3, 4]), { failed, asked: await asked(t) });
  ok("failed section: no error is left on the page", !/could not be translated/.test(await text()));

  // 2. An earlier request got no answer: the section is not sent yet, and said so.
  //    (Read aloud itself may ask during a pause: it is the reader's own click.)
  await plan({ delay: 2.5 }); t = await open(epubs[1]); await b.evaluate("window.__ms = 1500");
  await click("book-play"); await until(async () => (await said()).length >= 1); await plan({ delay: 0.3, outage_s: 18 });
  const seen = new Set();
  await until(async () => { const n = await text("[data-testid=gemini-recovery]"); if (n) seen.add(n.replace(/\d+ s\b/, "N s")); return (await said()).includes("3b"); }, 40000);
  await b.evaluate("window.__ms = 500");
  const notes = [...seen];
  ok("held back: said to be not sent, never a retry or a failure", notes.length ? notes.every((n) => /has not been sent to Gemini yet|is being asked for now/.test(n)) : false, notes);
  ok("held back: goes on by itself, nothing read twice", same((await said()).slice(0, 5), all(1, 3).slice(0, 5)), await said());

  // 3. Stop while the next section is being asked for; then go on.
  await plan({ delay: 3 }); await click("book-stop"); await sleep(300);
  const before = await said(); const n = (await asked(t)).length; await sleep(5000);
  ok("Stop: silent, and no further section is asked for", same(await said(), before) && (await asked(t)).length === n, { said: before, asked: await asked(t) });
  await plan({ delay: 0.3 }); await b.evaluate("window.__said = []"); await click("book-play");
  ok("Read aloud again: from the same paragraph to the end", await until(async () => (await said()).includes("5e")) && same((await said()).slice(-4), all(4, 5)) && !(await said()).includes("2b"), await said());
  ok("no section asked for twice", new Set(await asked(t)).size === (await asked(t)).length, await asked(t));

  // 4. Next while the open section is still being translated; its late answer
  //    changes nothing; the place survives a reload.
  await plan({ delay: 4 }); t = await open(epubs[2]); await click("book-play"); await until(async () => (await asked(t)).length === 1);
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.startsWith("Next ›")).click()`); await sleep(6000);
  ok("Next during a request: its late answer starts nothing", (await said()).length === 0 && (await text()).includes("Section 2 begins."), await said());
  await plan({ delay: 0.3 }); await b.evaluate("window.__ms = 4000"); await click("book-play"); await until(async () => (await said()).includes("2e"));
  await sleep(500); await b.evaluate("window.__old = 1"); await b.send("Page.reload", {});
  ok("after a reload: the same section", await until(async () => !(await b.evaluate("window.__old")) && (await text()).includes("Section 2 ends."), 10000));
  const clicked = await until(() => click("book-play"), 5000); const spoke = await until(async () => (await said()).length > 0, 15000);
  ok("after a reload: the same paragraph, with the saved translation", spoke && (await said())[0] === "2e",
    { clicked, said: await said(), ...(spoke ? {} : { page: (await text("main")).slice(0, 700) }) });

  // 5. The narration language, chosen in the book: the place stays, what was
  //    read goes on there, and nothing of the other language is heard.
  const pick = (v) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="book-lang"]'); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event("change", { bubbles: true })); return e.value; })()`);
  const raw = () => b.evaluate("window.__said"); const wipe = () => b.evaluate("window.__said = []");
  await plan({ delay: 0.3 }); t = Date.now() / 1000; await wipe(); await pick("en");
  ok("language: English goes on at the same paragraph, in the book's own words", await until(async () => (await raw()).length > 0, 8000) && (await raw())[0] === "Section 2 ends.", await raw());
  await wipe(); await pick("hi");
  ok("language: back to Hindi, same paragraph, the saved translation", await until(async () => (await said()).length > 0, 8000) && (await said())[0] === "2e" && !(await asked(t)).includes(2), { said: await said(), asked: await asked(t) });
  const kept = await J("/api/settings/narration_language");
  ok("language: remembered", JSON.stringify(kept).includes('"hi"'), kept);
  await plan({ delay: 5 }); await pick("es"); await sleep(1200); const page = await text("main");
  ok("language: a third one never shows or reads the Hindi of before", !page.includes("हिंदी में") && page.includes("Section 2 ends."), page.slice(0, 300));
  await wipe(); await pick("en"); await until(async () => (await raw()).length > 0, 8000); await click("book-stop"); await sleep(6000);
  ok("language: a late answer for the language before starts nothing", (await raw()).length === 1 && (await raw())[0] === "Section 2 ends." && !(await text("main")).includes("In English:"), await raw());
  await wipe(); await click("book-play"); await until(async () => (await raw()).length > 0, 8000); await until(() => click("book-pause"), 5000); await sleep(300); await wipe(); await pick("hi"); await sleep(1500);
  ok("language: changed during a pause, it stays silent until Read aloud", (await raw()).length === 0, await raw());
  await click("book-play"); ok("language: Read aloud then uses the new one", await until(async () => (await said()).length > 0, 8000) && (await said())[0] === "2e", await said());
  ok("no page errors", !b.errors.length, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e?.stack ?? e).slice(0, 400)); } finally { await setLang("en"); await plan({ real_gate: false }); b.close(); }
console.log(fails ? `${fails} books_flow checks failed` : "all books_flow checks passed");
process.exit(fails ? 1 : 0);
