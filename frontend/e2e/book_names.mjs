// Real-browser check (R2): names in a Books Reader book are spoken the same way
// everywhere, the owner's correction wins, and narration separates dialogue
// from narration. What the voice receives is recorded from speechSynthesis.
import { launch, sleep } from "./cdp.mjs";
const [web, txtPath] = process.argv.slice(2);
const b = await launch({ port: 9350 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 20000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(250); } return false; };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
await put("tts_engine", "browser");
await put("narration_language", "hi");
await put("response_language", "hi");
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });

// Record every utterance; finish it quickly so reading moves on. This suite checks
// the TEXT a voice receives, so the two voices are stand-ins (and named so): Chrome's
// only Hindi voice is an online one that is sometimes not there (25 Dec: 2 of 5 runs
// failed for that). What happens without a voice: own_text.mjs and the narrator's unit tests.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__spoken = [];
  const standIns = [["Stand-in Hindi (test)", "hi-IN"], ["Stand-in English (test)", "en-US"]].map(([name, lang], i) => ({ name, lang, voiceURI: name, localService: true, default: i === 1 }));
  speechSynthesis.getVoices = () => standIns;
  window.SpeechSynthesisUtterance = class extends EventTarget { constructor(t) { super(); this.text = t; this.voice = null; } };
  speechSynthesis.speak = (u) => { window.__spoken.push(u.text); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, 30); };
` });
await b.send("Page.navigate", { url: `${web}/books` }); await sleep(2500);
const root = (await b.send("DOM.getDocument", {})).result.root;
const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
await b.send("DOM.setFileInputFiles", { nodeId, files: [txtPath] });
ok("book opens", await waitFor(async () => (await txt()).includes("Fang Yue looked at the mountain")));

ok("Say it panel opens", await click("Say it"));
ok("names recognised as Chinese, with the reason", await waitFor(async () => /Names look Chinese/.test(await txt())));
ok("automatic Devanagari name listed", await waitFor(async () => (await txt()).includes("Fang Yue → फ़ांग युए")));
ok("English words are not treated as names", !(await txt()).includes("Silver →"));

// Read the original (English) text with the Hindi voice: names converted.
// The Hindi narration language arrives from the backend asynchronously; only
// then is "Read original instead" offered. Clicking before it exists left the
// reader in Hindi-translation mode (no AI here -> nothing spoken): the cause of
// the intermittent full-run failure (reproduced by delaying /api/settings).
ok("Hindi narration offers the original text", await waitFor(() => click("Read original instead")));
await sleep(300);
await b.evaluate(`window.__spoken = []`);
ok("Read aloud starts", await click("▶ Read aloud"));
await waitFor(async () => (await b.evaluate("window.__spoken.length")) >= 6);
await click("■ Stop"); await sleep(300);
let spoken = await b.evaluate("window.__spoken.join(' | ')");
ok("voice receives the Devanagari name", spoken.includes("फ़ांग युए") && !/Fang Yue/.test(spoken), spoken.slice(0, 200));
ok("dialogue spoken as its own part (pause between)", (await b.evaluate(`window.__spoken.some((t) => t.startsWith("\\u201c"))`)));

// Owner correction wins, everywhere in the book.
await b.evaluate(`(() => { const s = (l, v) => { const el = document.querySelector('[aria-label="' + l + '"]'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set; set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); }; s("Name in the text", "Fang Yue"); s("Say it as", "फंग युवे"); })()`);
await click("Save");
ok("correction saved and listed", await waitFor(async () => (await txt()).includes("Fang Yue → फंग युवे")));
await b.evaluate(`window.__spoken = []`);
await click("▶ Read aloud");
await waitFor(async () => (await b.evaluate("window.__spoken.length")) >= 6);
await click("■ Stop");
spoken = await b.evaluate("window.__spoken.join(' | ')");
ok("the voice now uses the owner's spelling", spoken.includes("फंग युवे") && !spoken.includes("फ़ांग युए"), spoken.slice(0, 200));

// ---- English voice: same book, narration switched to English.
await put("narration_language", "en");
await put("response_language", "en");
const bookUrl = await b.evaluate("location.href");
// From the beginning: otherwise it rightly goes on where Stop was pressed above, which depends on the computer's speed.
await b.send("Page.navigate", { url: `${web}/library` });
await fetch(`${web}/api/books/${new URL(bookUrl).pathname.split("/")[2]}/progress`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ chapter: 0, paragraph: 0, client_ts: Date.now() }) });
await b.send("Page.navigate", { url: bookUrl }); await sleep(2500);
ok("book reopens", await waitFor(async () => (await txt()).includes("Fang Yue looked at the mountain")));
if (!(await b.evaluate(`!!document.querySelector("[data-testid=book-names]")`))) await click("Say it");
ok("English-voice list shown", await waitFor(async () => (await txt()).includes("Fang Yue → Fahng Yoo-eh")));
ok("ordinary English words get no English hint", !/Silver →|Worm →|Brother →/.test(await txt()));
await b.evaluate(`window.__spoken = []`);
ok("Read aloud starts (English)", await click("▶ Read aloud"));
await waitFor(async () => (await b.evaluate("window.__spoken.length")) >= 6 && (await b.evaluate("window.__spoken.join()")).includes("In spring the village"));
await click("■ Stop"); await sleep(300);
spoken = await b.evaluate("window.__spoken.join(' | ')");
ok("English voice receives the respelling, not Devanagari", spoken.includes("Fahng Yoo-eh") && !/[\u0900-\u097F]/.test(spoken), spoken.slice(0, 200));
ok("ordinary English words untouched", ["Brother", "smiled coldly", "walked past them", "In spring the village"].every((w) => spoken.includes(w)));
ok("page still shows the original spelling", (await txt()).includes("Fang Yue looked at the mountain"));

// Owner correction for the English voice only.
await b.evaluate(`(() => { const s = (l, v) => { const el = document.querySelector('[aria-label="' + l + '"]'); const set = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set; set.call(el, v); el.dispatchEvent(new Event("input", { bubbles: true })); }; s("Name in the text", "Fang Yue"); s("Say it as", "Fong Yewen");
  const sel = document.querySelector("[data-testid=book-names-voice]"); const set = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set; set.call(sel, "en"); sel.dispatchEvent(new Event("change", { bubbles: true })); })()`);
await click("Save");
ok("English correction listed with its voice", await waitFor(async () => /Fang Yue → Fong Yewen\s*\(English voice\)/.test(await txt())));
await b.evaluate(`window.__spoken = []`);
await click("▶ Read aloud");
await waitFor(async () => (await b.evaluate("window.__spoken.length")) >= 6);
await click("■ Stop");
spoken = await b.evaluate("window.__spoken.join(' | ')");
ok("English voice uses the owner's English spelling", spoken.includes("Fong Yewen") && !spoken.includes("Fahng Yoo-eh"), spoken.slice(0, 200));
const bookId = new URL(bookUrl).pathname.split("/")[2];
const eff = await (await fetch(`${web}/api/books/${bookId}/pronunciations`)).json();
const hiOwner = eff.user.filter((e) => e.term === "Fang Yue").map((e) => `${e.say_as}:${e.voice ?? "both"}`).sort();
ok("Hindi correction kept separately (one entry per voice)", JSON.stringify(hiOwner) === JSON.stringify(["Fong Yewen:en", "फंग युवे:both"]), JSON.stringify(hiOwner));
await put("narration_language", "hi");
await put("response_language", "hi");

b.close();
console.log(fails ? `${fails} book name checks failed` : "all book name checks passed");
process.exit(fails ? 1 : 0);
