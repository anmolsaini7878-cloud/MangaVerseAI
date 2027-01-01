// Buttons no other suite presses, on the real server (tests/e2e_wire_backend.py: only
// Google is a stand-in). For each: the request really left the browser and what the
// server answered, what the page then shows, what is really saved, and what the page
// says when the server refuses. Nothing is answered inside the page.
import { createServer, request as ask } from "node:http";
import { mkdtempSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { launch, sleep } from "./cdp.mjs";
const [web, api, book, port, part] = process.argv.slice(2); // part: library | story | settings | magic | books | (all)
const run = (x) => !part || part === x;
if (part && !["library", "story", "settings", "magic", "books"].includes(part)) throw new Error(`no such part: ${part} (nothing was tested)`);
const net = [];
const b = await launch({ port: Number(port || 9342), net });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + (cond ? "" : " " + info)); };
const wait = async (fn, ms = 20000) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(150)) { try { const v = await fn(); if (v) return v; } catch { /* page loading */ } } return false; };
const until = (expr, ms) => wait(() => b.evaluate(expr), ms);
const head = { "Content-Type": "application/json" };
const J = async (path, init) => (await fetch(api + path, init)).json(); // the test's own look at the server
const send = (path, body, method = "POST") => J(path, { method, headers: head, body: JSON.stringify(body) });
const refuse = (method, path, status = 500, times = 1) => send("/__e2e/fail", { next: [{ method, path, status, times }] });
const BODY = "document.body.innerText";
const page = async () => (await b.evaluate(BODY)).slice(-900);
const go = async (path) => { await b.send("Page.navigate", { url: web + path }); await sleep(500);
  await until(`document.readyState === "complete" && (document.querySelector("main")?.innerText.length ?? 0) > 40`, 60000); await sleep(1200); };
const btn = (re, root = "document") => `[...${root}.querySelectorAll("button, [role=tab]")].find((x) => !x.disabled && ${re}.test((x.getAttribute("aria-label") || x.textContent).trim()))`;
const press = async (re, root) => (await until(`!!${btn(re, root)}`)) && b.evaluate(`(${btn(re, root)}.click(), true)`);
const click = async (sel) => (await until(`!!document.querySelector(${JSON.stringify(sel)}) && !document.querySelector(${JSON.stringify(sel)}).disabled`)) && b.evaluate(`(document.querySelector(${JSON.stringify(sel)}).click(), true)`);
const set = async (sel, v) => (await until(`!!document.querySelector(${JSON.stringify(sel)})`)) && b.evaluate(`(() => { const e = document.querySelector(${JSON.stringify(sel)});
  const p = e.tagName === "SELECT" ? HTMLSelectElement : e.tagName === "INPUT" ? HTMLInputElement : HTMLTextAreaElement;
  Object.getOwnPropertyDescriptor(p.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event(e.tagName === "SELECT" ? "change" : "input", { bubbles: true })); return true; })()`);
const file = async (sel, path) => { const { root } = (await b.send("DOM.getDocument")).result; const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: sel })).result; await b.send("DOM.setFileInputFiles", { nodeId, files: [path] }); };
/** Press, then require: this request left the browser and got this status, and the page shows it. */
const act = async (name, doIt, method, path, shows, { status = 0, saved = null, ms = 20000 } = {}) => {
  const from = net.length;
  const pressed = await doIt();
  const hit = await wait(() => net.slice(from).find((x) => x.method === method && path.test(x.path)), ms);
  const seen = shows === null || (await until(typeof shows === "string" ? shows : `${shows}.test(${BODY})`, ms));
  const kept = saved === null || (await wait(saved, 8000));
  ok(name, pressed && hit && (status ? hit.status === status : hit.status >= 200 && hit.status < 300) && seen && kept, JSON.stringify({ pressed, hit: hit && [hit.method, hit.path, hit.status], seen, kept }) + " " + (await page()));
};
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.confirm = () => true; window.prompt = () => "My queue"; window.__spoken = [];
  speechSynthesis.getVoices = () => [{ name: "Stand-in English (test)", lang: "en-US", voiceURI: "t", localService: true, default: true }];
  window.SpeechSynthesisUtterance = class extends EventTarget { constructor(t) { super(); this.text = t; this.voice = null; } };
  speechSynthesis.speak = (u) => { window.__spoken.push(u.text); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, 120); };` });
await send("/api/onboarding", { skipped: true }, "PUT");
await send("/api/settings/tts_engine", { key: "tts_engine", value: "browser" }, "PUT");
const user = () => J(`/api/userdata/${book}`);
const shelf = async () => (await J("/api/library?include_hidden=true")).find((x) => x.manga_id === book);

// In this order: Settings removes the key, Library deletes the book for good.
if (run("magic")) {
  await go("/magic-paste");
  await b.evaluate(`(async () => {
    const dt = new DataTransfer(); let html = "<p>Before the pictures.</p>";
    for (let i = 1; i <= 2; i++) {
      const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d");
      g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 40px sans-serif"; if (i === 1) { g.fillText("PICTURE ONE", 60, 150); g.fillText("NOT TODAY", 60, 800); }
      else { // four texts around a middle: no line divides them, so the order inside is a guess
        g.fillText("COME WITH ME NOW", 60, 140); ["WAIT", "FOR", "US", "HERE", "TODAY"].forEach((x, k) => g.fillText(x, 520, 140 + k * 52));
        ["THE", "GATE", "IS", "OPEN", "AGAIN"].forEach((x, k) => g.fillText(x, 60, 260 + k * 52)); g.fillText("NOBODY IS THERE", 290, 468); }
      dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], i + ".png", { type: "image/png" })); html += '<img src="https://example.invalid/' + i + '.png">';
    }
    dt.setData("text/html", html); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
  })()`);
  ok("Magic: pasted", await until(`/^\\/magic-paste\\/[0-9a-f]{32}$/.test(location.pathname)`), await page());
  const sid = (await b.evaluate("location.pathname")).split("/").pop(), M = () => J(`/api/magic/sessions/${sid}`);
  await act("Magic: pictures analysed", () => click("[data-testid=magic-analyse]"), "POST", /\/analysis$/, /analysed \(/, { ms: 60000, saved: async () => (await M()).analysis });
  await refuse("POST", "/corrections$");
  const W = `document.querySelector("[data-testid=magic-workspace]")`, ops = async () => ((await M()).corrections?.skipped ?? []).length, had = await ops();
  await act("Magic: a correction that was not saved is said", () => click("[data-testid=magic-workspace] [data-testid=magic-skip], [data-testid=magic-workspace] button[title*=arrator]"), "POST", /\/corrections$/, `/disk is full/.test(document.querySelector("[data-testid=magic-error]")?.innerText)`, { status: 500, saved: async () => (await ops()) === had });
  await act("Magic: a block taken out of the narration", () => click("[data-testid=magic-workspace] [data-testid=magic-skip], [data-testid=magic-workspace] button[title*=arrator]"), "POST", /\/corrections$/, null, { saved: async () => (await ops()) > had });
  await act("Magic: inside a picture", async () => (await until(`!!document.querySelector("[data-testid=magic-inside-btn]")`)) && b.evaluate(`([...document.querySelectorAll("[data-testid=magic-inside-btn]")].at(-1).click(), true)`), "POST", /\/blocks\/[^/]+\/ocr$/, `!!document.querySelector("[data-testid=magic-inside]")`, { ms: 40000 });
  if (process.env.E2E_NO_LINE_OCR) console.log("SKIP Magic: AI checks an uncertain order: the better OCR models are not installed, so no order is uncertain here");
  else await act("Magic: AI checks an uncertain order", () => click("[data-testid=magic-ai-order]"), "POST", /\/ai-order$/, `!!document.querySelector("[data-testid=magic-ai-order-result]")`,
    { ms: 30000, saved: async () => (await J("/__e2e/asked")).some((x) => x.kind === "order" && x.pictures === 1) });
  await go("/magic-paste"); await click("[data-testid=magic-regroup]"); await set('[aria-label="Series name"]', "Gate Keepers"); await set('[aria-label="Chapter number"]', "7");
  await act("Magic: series and chapter number", () => press(/^Save$/, `document.querySelector("[data-testid=magic-grouping-editor]")`), "PUT", /\/grouping$/, /Gate Keepers/, { saved: async () => (await M()).grouping?.chapter_number === "7" });
  await act("Magic: removed from the list", () => press(/^Remove$/), "DELETE", new RegExp(`/sessions/${sid}$`), `!document.querySelector("[data-testid=magic-session-open]")`, { saved: async () => (await fetch(`${api}/api/magic/sessions/${sid}`)).status === 404 });

  // Studio with a page of the library
  await send("/api/settings/response_language", { key: "response_language", value: "hi" }, "PUT");
  await fetch(`${api}/api/library/${book}/pages/1/ocr?lang=eng`, { method: "POST" });
  await go("/translation"); await press(/^Manga page \(OCR\)/);
  await act("Studio: a page's text", async () => { await until(`[...document.querySelectorAll("select option")].some((o) => o.value === "${book}")`);
    return b.evaluate(`(() => { const e = [...document.querySelectorAll("select")].find((s) => [...s.options].some((o) => o.value === "${book}")); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "${book}"); e.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`); },
    "GET", /\/pages\/1\/ocr$/, /chars from local OCR/);
  await set("[data-testid=studio-target]", "hi"); await sleep(400);
  await act("Studio: the page translated", () => press(/^Translate/), "POST", /\/translate/, `[...document.querySelectorAll("textarea")].some((t) => t.value === "यह पूरा अनुवाद है।")`, { saved: async () => (await J("/api/translate/history")).length > 0 });
  await go("/translation"); await press(/^Manga page \(OCR\)/); await set("[data-testid=studio-target]", "hi");
  await act("Studio: the saved translation is back without asking again", () => b.evaluate(`(() => { const e = [...document.querySelectorAll("select")].find((s) => [...s.options].some((o) => o.value === "${book}")); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "${book}"); e.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`),
    "GET", /\/pages\/1\/translation$/, `[...document.querySelectorAll("textarea")].some((t) => t.value === "यह पूरा अनुवाद है।")`);
  await go("/translation");
  await refuse("DELETE", "/translate/history$");
  await act("Studio: a history that was not cleared stays", () => press(/^Clear$/), "DELETE", /\/translate\/history$/, `!!${btn(/^Clear$/)}`, { status: 500, saved: async () => (await J("/api/translate/history")).length > 0 });
  await act("Studio: history cleared", () => press(/^Clear$/), "DELETE", /\/translate\/history$/, /No translations yet/, { saved: async () => !(await J("/api/translate/history")).length });
  await act("Stats: read from the server", async () => { await go("/stats"); return true; }, "GET", /\/api\/stats$/, null);
}

if (run("books")) {
  const { book_id: B } = await send("/api/books/import-text", { title: "Pressed book", text: "Kael walks to the harbour.\n\nThe lamp burns all night.\n\nKael sleeps." });
  const marks = async () => (await J(`/api/marks/book/${B}`)).marks, open = () => go(`/books/${B}`);
  await open();
  await click("[data-testid=book-find]");
  await act("Books: search", () => set("[data-testid=book-search]", "Kael"), "GET", /\/search$/, `/^2 places/.test(document.querySelector("[data-testid=book-search-count]")?.innerText)`);
  await click("[data-testid=book-notes-toggle]");
  const P = `document.querySelector("[data-testid=marks-panel]")`;
  await act("Books: bookmark", () => click("[data-testid=marks-bookmark]"), "POST", /\/marks\/book\//, `!!document.querySelector("[data-testid=mark][data-type=bookmark]")`, { saved: async () => (await marks()).length === 1 });
  await send(`/api/marks/book/${B}`, { type: "note", section: 0, anchor: "1", quote: "lamp", text: "First note" }); await open(); await click("[data-testid=book-notes-toggle]");
  await press(/^Edit$/, P); await set('[data-testid=marks-panel] [aria-label="Edit note"]', "Changed note"); await refuse("PATCH", "/marks/");
  await act("Books: a note that was not saved stays open and says so", () => press(/^Save$/, P), "PATCH", /\/marks\//, `!!${P}.querySelector("[role=alert]") && ${P}.querySelector("textarea")?.value === "Changed note"`, { status: 500 });
  await act("Books: note changed", () => press(/^Save$/, P), "PATCH", /\/marks\//, `/Changed note/.test(${P}.innerText) && !${P}.querySelector("textarea")`, { saved: async () => (await marks()).some((m) => m.text === "Changed note") });
  await act("Books: note deleted", () => b.evaluate(`(document.querySelector("[data-testid=mark][data-type=note] [aria-label=Delete]").click(), true)`), "DELETE", /\/marks\//, `!document.querySelector("[data-testid=mark][data-type=note]")`, { saved: async () => (await marks()).length === 1 });
  await click("[data-testid=book-names-toggle]"); await until(`!!document.querySelector("[data-testid=book-names] form")`);
  const said = async () => (await J(`/api/books/${B}/pronunciations`)).user ?? [];
  await act("Books: Say it added", async () => { await b.evaluate(`document.querySelectorAll("[data-testid=book-names] form input").forEach((e, i) => e.id = "said" + i)`); await set("#said0", "Kael"); await set("#said1", "Kay-ell"); return click("[data-testid=book-names-add]"); },
    "POST", /\/pronunciations$/, `/Kay-ell/.test(document.querySelector("[data-testid=book-names-user]")?.innerText)`, { saved: async () => (await said()).length === 1 });
  await act("Books: Say it deleted", () => press(/delete|remove|✕/i, `document.querySelector("[data-testid=book-names-user]")`), "DELETE", /\/pronunciations\//, `!/Kay-ell/.test(document.querySelector("[data-testid=book-names-user]")?.innerText ?? "")`, { saved: async () => !(await said()).length });
  await go("/books");
  await press(/^Delete Pressed book/); await refuse("DELETE", "/books/");
  await act("Books: a refused deletion keeps the book", () => click("[data-testid=book-delete-confirm]"), "DELETE", /\/api\/books\//, /could not|not deleted|failed|disk is full/i, { status: 500, saved: async () => (await J("/api/books")).books.length === 1 });
  if (!(await b.evaluate(`!!document.querySelector("[data-testid=book-delete-confirm]")`))) await press(/^Delete Pressed book/);
  await act("Books: to Recently deleted", () => click("[data-testid=book-delete-confirm]"), "DELETE", /\/api\/books\//, `!document.querySelector("[data-testid=book-card]")`, { saved: async () => !(await J("/api/books")).books.length });
  await until(`!!document.querySelector("[data-testid=recently-deleted]")`); await b.evaluate(`(document.querySelector("[data-testid=recently-deleted]").open = true)`);
  await act("Books: restored with its bookmark", () => press(/^Restore /), "POST", /\/restore$/, `!!document.querySelector("[data-testid=book-card]")`, { saved: async () => (await marks()).length === 1 });
}

if (run("story")) {
  await send("/api/settings/response_language", { key: "response_language", value: "en" }, "PUT"); // the stand-in voice speaks English
  await fetch(`${api}/api/library/${book}/pages/1/ocr?lang=eng`, { method: "POST" });
  await send(`/api/story/session/${book}/segments/generate?lang=en`, {});
  await send(`/api/progress/${book}`, { page_number: 3, percent: 50 });
  await go(`/story/${book}`);
  await press(/^(▶ )?(Read the page's own text|Read.*own text)/i); await until(`!!${btn(/^Story tools$/)}`, 40000);
  const TOOLS = `document.querySelector('aside[aria-label="Story tools"]')`, tab = (re) => press(re, TOOLS), T = (re) => `${re}.test(${TOOLS}.innerText)`;
  ok("Story tools: open", await press(/^Story tools$/) && await until(`!!${TOOLS}`), await page());
  const intel = `/api/story/intel/${book}`, queue = async () => (await J(`/api/userdata/${book}/queue`)).queue;
  // Queue
  await tab(/^Queue$/);
  await act("Queue: page added", () => press(/^\+ Page 1$/, TOOLS), "PUT", /\/queue$/, T(/Page 1/), { saved: async () => (await queue()).items?.length === 1 });
  await act("Queue: own text added", async () => { await set('[aria-label="Custom text to queue"]', "My own words."); return press(/^Add$/, TOOLS); }, "PUT", /\/queue$/, T(/My own words/), { saved: async () => (await queue()).items?.length === 2 });
  await act("Queue: saved under a name", () => press(/^Save/, TOOLS), "POST", /\/queue\/save$/, null, { saved: async () => (await user()).saved_queues?.length === 1 });
  await act("Queue: played to its end", () => press(/^Play queue$/, TOOLS), "POST", /\/speech-text$/, `/My own words/.test(window.__spoken.join(" "))`, { ms: 30000 });
  await sleep(1500);
  await act("Queue: item removed", () => press(/^Remove .*My own words/, TOOLS), "PUT", /\/queue$/, null, { saved: async () => (await queue()).items?.length === 1 });
  const saved = (await user()).saved_queues?.[0]?.id;
  await act("Queue: saved one loaded", () => b.evaluate(`(() => { const e = [...${TOOLS}.querySelectorAll("select")].at(-1); e.value = ${JSON.stringify(saved ?? "")}; e.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`), "POST", /\/queue\/load\//, T(/My own words/), { saved: async () => (await queue()).items?.length === 2 });
  // AI tools
  await tab(/^Recap$/);
  const RECAP = () => press(/^Recap where I left off/, TOOLS);
  await act("Recap", RECAP, "POST", /\/recap$/, T(/Mira stands at the gate/), { ms: 30000 });
  await tab(/^Summary$/);
  await act("Summary", () => press(/summar/i, `${TOOLS}.querySelector(".overflow-y-auto")`), "POST", /\/summary$/, T(/Mira waits at the gate/), { ms: 30000 });
  await tab(/^Memory$/);
  const mem = async () => (await J(`${intel}/memory`)), people = async () => { const m = await mem(); return ((m.memory ?? m).characters ?? []).length; };
  await act("Memory: updated from the pages read", () => press(/^Update from pages read/, TOOLS), "POST", /\/memory\/update$/, T(/Mira/), { saved: async () => (await people()) === 1, ms: 30000 });
  ok("Memory: a relationship is told in words, not as raw data", await b.evaluate(`${T(/Mira & Kael — sister and brother \(p\.1\)/)} && !/[{}]/.test(${TOOLS}.innerText)`), await b.evaluate(`${TOOLS}.innerText`));
  await refuse("PUT", "/memory$");
  await act("Memory: a removal that was not saved leaves the line", () => press(/^Remove from memory$/, TOOLS), "PUT", /\/memory$/, T(/Mira/), { status: 500, saved: async () => (await people()) === 1 });
  await act("Memory: a line removed", () => press(/^Remove from memory$/, TOOLS), "PUT", /\/memory$/, null, { saved: async () => (await people()) === 0 });
  await act("Memory: reset", () => press(/^Reset$/, TOOLS), "DELETE", /\/memory$/, T(/Memory is empty/));
  await act("Memory: put back", () => press(/^Restore previous$/, TOOLS), "POST", /\/memory\/restore$/, T(/Previous memory restored/));
  await tab(/^Recap$/); await send("/__e2e/faults", { next: ["429", "429", "429"] });
  await act("Recap: Google's refusal is said, only the page's own text is shown", RECAP, "POST", /\/recap$/, `${T(/AI unavailable/)} && !${T(/Mira stands/)}`, { ms: 40000 });
  await send("/__e2e/faults", { next: [] });
  // Say it
  await tab(/^Say it$/); await set('[aria-label="Written word"]', "Kael"); await set('[aria-label="Say as"]', "Kay-ell");
  const words = async () => (await J(`/api/pronunciations?manga_id=${book}`)).filter?.((x) => x.term === "Kael") ?? [];
  await act("Say it: added", () => press(/^Add$/, TOOLS), "POST", /\/pronunciations$/, T(/Kay-ell/), { saved: async () => (await words()).length === 1 });
  await act("Say it: deleted", () => press(/^Delete Kael$/, TOOLS), "DELETE", /\/pronunciations\//, null, { saved: async () => (await words()).length === 0 });
  await press(/^Close$/, TOOLS);
  const STYLE = `[...document.querySelectorAll("select")].find((s) => /sounds/.test(s.closest("label")?.title ?? ""))`;
  await act("Story: the storyteller's style is kept", () => b.evaluate(`(() => { const e = ${STYLE}; e.selectedIndex = e.selectedIndex === 1 ? 2 : 1; window.__style = e.value; e.dispatchEvent(new Event("change", { bubbles: true })); return true; })()`),
    "PUT", /\/story-prefs$/, null, { saved: async () => (await user()).story_prefs?.style === (await b.evaluate("window.__style")) });
  await act("Story: memory rebuilt from the text", () => press(/^Rebuild story memory from OCR$/), "POST", /\/rebuild-memory$/, /Memory rebuil[dt]/, { ms: 40000 });
}

if (run("settings")) {
  const S = () => J("/api/settings");
  await go("/settings");
  await act("Settings: Test connection reaches Google's address", () => press(/^Test connection$/), "POST", /\/gemini\/test$/, /Connection verified/, { saved: async () => (await J("/__e2e/asked")).length > 0 });
  await send("/__e2e/faults", { next: ["503", "503", "503"] });
  await act("Settings: a busy Google is said as Google's", () => press(/^Test connection$/), "POST", /\/gemini\/test$/, /Google|high demand|busy/i);
  await send("/__e2e/faults", { next: [] });
  const VERIFY = `[...document.querySelectorAll("button")].find((x) => x.textContent.trim() === "Verify" && !x.disabled)`;
  await act("Settings: a model verified", () => b.evaluate(`(${VERIFY}.click(), true)`), "POST", /\/verify-model$/, /verified/i, { ms: 40000 });
  await set("#vision-manga", book);
  await act("Settings: one page's picture is looked at", () => press(/^Test vision$/), "POST", /\/test-vision$/, /Vision verified/, { ms: 40000, saved: async () => (await J("/__e2e/asked")).some((x) => x.pictures === 1) });
  // (The download itself: tests/test_parts.py and the workflow "clean install". Here the server refuses, so nothing is fetched.)
  await until(`!!document.querySelector("[data-testid=parts-panel]")`);
  if (!(await b.evaluate(`!!document.querySelector("[data-testid=parts-install]")`))) ok("Settings: every part is there, so nothing is offered", await b.evaluate(`document.querySelectorAll("[data-testid=parts-panel] [data-installed=true]").length === 3`));
  else { await refuse("POST", "/api/parts/install");
    await act("Settings: missing parts that cannot be fetched are said, and can be tried again", () => click("[data-testid=parts-install]"), "POST", /\/parts\/install$/, `!!document.querySelector("[data-testid=parts-panel] [role=alert]") && !document.querySelector("[data-testid=parts-install]").disabled`, { status: 500 }); }
  if (process.env.E2E_NO_VOICE_PACKAGES) console.log("SKIP Settings: the voice model cannot be fetched without internet, and that is said: the optional voice packages are not installed");
  else await act("Settings: the voice model cannot be fetched without internet, and that is said", () => press(/^(Download model|Retry download)/), "POST", /\/mithi\/install$/, `!!${btn(/^Retry download/)}`, { ms: 60000 });
  await refuse("PUT", "gemini_api_key$");
  const KEY = 'input[type=password][placeholder^="Saved:"], input[type=password][placeholder="Paste your Gemini API key"]';
  await act("Settings: a key that was not saved says so", async () => { await set(KEY, "another-stand-in-key-0123456789"); return press(/^Save key$/); }, "PUT", /gemini_api_key$/, /Could not save key/, { status: 500 });
  await act("Settings: key saved, never sent back", () => press(/^Save key$/), "PUT", /gemini_api_key$/, /Key saved/, { saved: async () => { const s = await S(); return s.gemini_api_key_set && !JSON.stringify(s).includes("another-stand-in-key"); } });
  await act("Settings: key removed", () => press(/^Remove key$/), "DELETE", /gemini_api_key$/, /Key removed/, { saved: async () => !(await S()).gemini_api_key_set });
  // Grok: nothing leaves this computer (the server's way out is closed in this test)
  const G = `document.querySelector("[data-testid=grok-panel]")`;
  await until(`!!${G}`); await set("[data-testid=grok-panel] input[type=password]", "xai-stand-in-key-0123456789");
  await act("Grok: key saved", () => press(/^Save key$/, G), "PUT", /grok_api_key$/, `/Key saved/.test(${G}.innerText)`);
  await act("Grok: switched on", () => click("[data-testid=grok-enabled]"), "PUT", /grok_enabled$/, `document.querySelector("[data-testid=grok-enabled]").checked`);
  await act("Grok: test says that it was not reached", () => click("[data-testid=grok-test]"), "POST", /\/grok\/verify$/, `/reach|not/i.test(${G}.innerText)`, { ms: 40000 });
  await refuse("PUT", "grok_api_key$");
  await act("Grok: a key that is still there is not called removed", () => press(/^Remove key$/, G), "PUT", /grok_api_key$/, `/not saved/.test(${G}.innerText) && !/Key removed/.test(${G}.innerText)`, { status: 500 });
  await act("Grok: key removed", () => press(/^Remove key$/, G), "PUT", /grok_api_key$/, `/Key removed/.test(${G}.innerText)`);
  // Small backup: out as a file, and the same file in again
  await send(`/api/userdata/${book}/notes`, { page: 1, text: "Kept in the backup" });
  await until(`!!document.querySelector('[aria-label="Backup file to restore"]')`);
  await b.evaluate(`(() => { const d = document.querySelector('[aria-label="Backup file to restore"]').closest("details"); if (d && !d.open) d.querySelector("summary").click(); return true; })()`);
  const into = mkdtempSync(join(tmpdir(), "mv-download-")); // Chrome hands a download over to itself: the file is the proof, not the page's network list
  await b.send("Page.setDownloadBehavior", { behavior: "allow", downloadPath: into });
  const lands = (re) => wait(() => readdirSync(into).find((n) => re.test(n) && statSync(join(into, n)).size > 100), 40000);
  await b.evaluate(`(document.querySelector('a[href*="/api/backup/export"]').click(), true)`);
  ok("Backup: the small one lands as a file", await lands(/\.json$/), readdirSync(into).join());
  await sleep(500); await b.evaluate(`(document.querySelector("[data-testid=full-backup-download]").click(), true)`);
  ok("Backup: the complete one lands as a file", await lands(/\.zip$/), readdirSync(into).join());
  const copy = join(mkdtempSync(join(tmpdir(), "mv-backup-")), "backup.json"), bad = `${copy}.bad.json`;
  writeFileSync(copy, await (await fetch(`${api}/api/backup/export`)).text()); writeFileSync(bad, "{ not a backup");
  for (const n of (await user()).notes) await fetch(`${api}/api/userdata/${book}/notes/${n.id}`, { method: "DELETE" });
  const PICK = '[aria-label="Backup file to restore"]';
  await act("Backup: a file that is not a backup is refused in words", async () => { await file(PICK, bad); return true; }, "POST", /\/backup\/import$/, `/not|valid|backup/i.test(document.querySelector('${PICK}').closest(".space-y-3").querySelector(".text-red-300")?.innerText ?? "")`, { status: 400 });
  await act("Backup: a preview changes nothing", async () => { await file(PICK, copy); return true; }, "POST", /\/backup\/import$/, /nothing changed yet/, { saved: async () => !(await user()).notes.length });
  await act("Backup: restored, the note is back", () => press(/^Restore$/, `document.querySelector('${PICK}').closest(".space-y-3")`), "POST", /\/backup\/import$/, /Restored: /, { saved: async () => (await user()).notes[0]?.text === "Kept in the backup" });
  for (const n of (await user()).notes) await fetch(`${api}/api/userdata/${book}/notes/${n.id}`, { method: "DELETE" });
  // Browser extension pairing
  const E = `document.querySelector("[data-testid=extension-pairing]")`, paired = async () => (await J("/api/capture/pairing")).paired;
  await act("Extension: pairing code made", () => press(/code|pair/i, E), "POST", /\/capture\/pairing$/, null, { saved: paired });
  await refuse("DELETE", "/capture/pairing$");
  await act("Extension: a pairing that is still there is not silent", () => press(/^(Remove|Unpair)/i, E), "DELETE", /\/capture\/pairing$/, `/NOT removed/.test(${E}.innerText)`, { status: 500, saved: paired });
  await act("Extension: pairing removed", () => press(/^(Remove|Unpair)/i, E), "DELETE", /\/capture\/pairing$/, `!/NOT removed/.test(${E}.innerText)`, { saved: async () => !(await paired()) });
  // Devices, and the phone's own page. A phone's request comes with its address and the same Host, as from the launcher (vite.config.ts).
  const lan = () => J("/api/lan/status"), LAN = `[...document.querySelectorAll("label")].find((x) => /Allow phones and tablets/.test(x.textContent))`;
  await until(`!!${LAN}`);
  await act("Devices: switched on", () => b.evaluate(`(${LAN}.querySelector("input").click(), true)`), "POST", /\/lan\/enable$/, `!!${btn(/^Generate new PIN$/)}`, { saved: async () => (await lan()).enabled });
  let pin = "";
  const seePin = async () => (pin = ((await b.evaluate(BODY)).match(/\b\d{4}\s?\d{4}\b/) ?? [""])[0].replace(/\s/g, ""));
  await act("Devices: new PIN shown", () => press(/^Generate new PIN$/), "POST", /\/lan\/pin$/, /\b\d{4}\s?\d{4}\b/, { saved: seePin });
  const proxy = createServer((q, r) => { const to = new URL(q.url.startsWith("/api/") ? api : web);
    q.pipe(ask({ host: to.hostname, port: to.port, path: q.url, method: q.method, headers: { ...q.headers, "x-forwarded-for": "192.168.77.5" } }, (a) => { r.writeHead(a.statusCode, a.headers); a.pipe(r); }).on("error", () => r.destroy())); });
  await new Promise((r) => proxy.listen(0, "127.0.0.1", r));
  const phone = `http://127.0.0.1:${proxy.address().port}`;
  ok("Phone: without pairing the library is refused", (await fetch(`${phone}/api/library`)).status === 401 || (await fetch(`${phone}/api/library`)).status === 403);
  await b.send("Page.navigate", { url: `${phone}/library` });
  await act("Phone: a wrong PIN is refused in words", async () => { await set('[aria-label="Pairing PIN"]', pin === "00000000" ? "11111111" : "00000000"); await sleep(200); return click("form button"); }, "POST", /\/lan\/pair$/, /PIN/, { status: 403 });
  await act("Phone: paired with the PIN, the library opens", async () => { await set('[aria-label="Pairing PIN"]', pin); await sleep(200); return click("form button"); }, "POST", /\/lan\/pair$/, `/WIRE|Library/i.test(${BODY}) && !document.querySelector('[aria-label="Pairing PIN"]')`, { saved: async () => (await lan()).devices.length === 1 });
  await go("/settings");
  await act("Devices: one removed", () => b.evaluate(`([...document.querySelectorAll("button")].filter((x) => x.textContent.trim() === "Remove").at(-1).click(), true)`), "DELETE", /\/lan\/devices\/[^/]+$/, null, { saved: async () => !(await lan()).devices.length });
  await b.send("Page.navigate", { url: `${phone}/library` });
  ok("Phone: a removed device must pair again", await until(`!!document.querySelector('[aria-label="Pairing PIN"]')`), await page());
  proxy.close(); proxy.closeAllConnections?.();
  pin = (await send("/api/lan/pin", {})).pin;
  for (const name of ["Tablet", "Old phone"]) await send("/api/lan/pair", { pin, name });
  await go("/settings");
  await act("Devices: all removed", () => press(/^Remove all devices$/), "DELETE", /\/lan\/devices$/, null, { saved: async () => !(await lan()).devices.length });
  await act("Devices: switched off", () => b.evaluate(`(${LAN}.querySelector("input").click(), true)`), "POST", /\/lan\/enable$/, `!${btn(/^Generate new PIN$/)}`, { saved: async () => !(await lan()).enabled });
}

if (run("library")) {
  // Library
  await go("/library");
  const CARD = `document.querySelector('[data-book="${book}"]')`, FLAGS = /\/flags$/, name = (await shelf()).title;
  await act("Library: favourite", () => press(/^Favorite /, CARD), "PATCH", FLAGS, `!!${btn(/^Unfavorite /, CARD)}`, { saved: async () => (await shelf()).favorite });
  await press(/^Rename /, CARD); await set('[aria-label="New title"]', "Renamed here");
  await act("Library: rename", () => press(/^Save$/, CARD), "PATCH", FLAGS, `/Renamed here/.test(${CARD}.innerText)`, { saved: async () => (await shelf()).title === "Renamed here" });
  await act("Library: original title back", () => press(/^restore$/, CARD), "PATCH", FLAGS, `!/Renamed here/.test(${CARD}.innerText)`, { saved: async () => (await shelf()).title === name });
  await act("Library: hide", () => press(/^Hide /, CARD), "PATCH", FLAGS, /Hidden \(nothing deleted\)/, { saved: async () => (await shelf()).hidden });
  await press(/^Hidden/); // the filter
  await refuse("PATCH", "/flags$");
  await act("Library: a refused change is said and not shown as done", () => press(/^Unhide /, CARD), "PATCH", FLAGS, `/Could not update/.test(${BODY}) && !!${btn(/^Unhide /, CARD)}`, { status: 500, saved: async () => (await shelf()).hidden });
  await act("Library: show again", () => press(/^Unhide /, CARD), "PATCH", FLAGS, /Back in your library/, { saved: async () => !(await shelf()).hidden });
  await press(/^All/);
  await act("Library: Re-run OCR", () => press(/^Re-run OCR/, CARD), "POST", /\/ocr\/rerun$/, `!!${btn(/^(Cancel|Stop)/, CARD)}`);
  await act("Library: Re-run OCR cancelled", () => press(/^(Cancel|Stop)/, CARD), "POST", /\/ocr\/rerun\/cancel$/, null, { saved: async () => !["running", "queued"].includes((await J(`/api/library/${book}/ocr/rerun`)).state) });

  // OCR correction
  await go(`/ocr/${book}/2`);
  if (await b.evaluate(`!!${btn(/^Run OCR on page/)}`)) await act("OCR: read this page", () => press(/^Run OCR on page/), "POST", /\/pages\/2\/ocr$/, /Extracted text/, { ms: 60000 });
  else await act("OCR: read this page again", () => press(/^Re-OCR/), "POST", /\/pages\/2\/ocr$/, /Extracted text/, { ms: 60000 });
  const BOX = '[aria-label="Extracted text"]', textOf = async () => (await J(`/api/library/${book}/pages/2/ocr`)).text;
  await until(`!!document.querySelector('${BOX}')`); await set(BOX, "Corrected by hand."); await refuse("POST", "/ocr/correct$");
  await act("OCR: a correction that was not saved says so and stays in the box", () => press(/^Save correction/), "POST", /\/ocr\/correct$/, `/Save failed/.test(${BODY}) && document.querySelector('${BOX}').value === "Corrected by hand."`, { status: 500 });
  await act("OCR: correction saved", () => press(/^Save correction/), "POST", /\/ocr\/correct$/, /Corrected text saved/, { saved: async () => (await textOf()) === "Corrected by hand." });
  await act("OCR: book language", () => set('[aria-label="Book language"]', "en"), "PUT", new RegExp(`${book}/language$`), /Book language saved/, { saved: async () => (await J(`/api/library/${book}/language`)).choice === "en" });
  await act("OCR: page language", () => set('[aria-label="Page language"]', "ja"), "PUT", /\/pages\/2\/language$/, /Page language saved/, { saved: async () => (await J(`/api/library/${book}/pages/2/language`)).choice === "ja" });
  await set('[aria-label="Page language"]', ""); await set('[aria-label="Book language"]', ""); await sleep(800);

  // Reader: notes, bookmark, cover, selected area
  await go(`/reader/${book}`);
  await act("Reader: bookmark", () => press(/^Bookmark this page$/), "POST", /\/bookmarks$/, /Bookmarked page/, { saved: async () => (await user()).bookmarks.length === 1 });
  await press(/^Bookmarks, notes and highlights$/);
  await act("Reader: note", async () => { await set('input[placeholder^="Note for page"]', "First words"); return press(/^Add$/); }, "POST", /\/notes$/, /First words/, { saved: async () => (await user()).notes[0]?.text === "First words" });
  await press(/^Edit$/); await set('[aria-label="Edit note"]', "Changed words");
  await act("Reader: note changed", () => press(/^Save$/), "PATCH", /\/notes\/[^/]+$/, /Changed words/, { saved: async () => (await user()).notes[0]?.text === "Changed words" });
  await act("Reader: cover", () => press(/as the book cover$/), "POST", /\/cover$/, /Cover updated/);
  await refuse("DELETE", "/notes/");
  const DEL = `[...document.querySelectorAll("aside [aria-label=Delete]")].at(-1)`;
  await act("Reader: a note that was not deleted stays", () => b.evaluate(`(${DEL}.click(), true)`), "DELETE", /\/notes\//, `/Delete failed/.test(${BODY}) && /Changed words/.test(${BODY})`, { status: 500 });
  await act("Reader: note deleted", () => b.evaluate(`(${DEL}.click(), true)`), "DELETE", /\/notes\//, `!/Changed words/.test(${BODY})`, { saved: async () => !(await user()).notes.length });

  // Recently deleted: a copy of the test's own book
  await go("/library");
  await act("Library: what a deletion takes along", () => press(/^Delete /, CARD), "GET", /\/deletion-impact$/, `!!document.querySelector("[data-testid=deletion-impact]")`);
  await act("Library: to Recently deleted", () => press(/^Move to Recently deleted/), "DELETE", new RegExp(`/library/${book}$`), /Moved to Recently deleted/, { saved: async () => !(await shelf()) });
  await until(`!!document.querySelector("[data-testid=recently-deleted]")`); await b.evaluate(`(document.querySelector("[data-testid=recently-deleted]").open = true)`);
  await act("Library: restored with its bookmark", () => press(/^Restore /), "POST", /\/restore$/, `!!${CARD}`, { saved: async () => (await shelf()) && (await user()).bookmarks.length === 1 });
  await press(/^Delete /, CARD); await press(/^Move to Recently deleted/); await until(`!${CARD}`);
  await b.evaluate(`(document.querySelector("[data-testid=recently-deleted]").open = true)`);
  await refuse("DELETE", "/trash/");
  await act("Library: a refused final deletion is said", () => press(/^Delete .* forever$/), "DELETE", /\/trash\//, /Could not delete/, { status: 500, saved: async () => (await J("/api/trash")).length === 1 });
  await act("Library: deleted forever", () => press(/^Delete .* forever$/), "DELETE", /\/trash\//, /Deleted forever/, { saved: async () => !(await J("/api/trash")).length });
}

ok("Every request went to the server, none failed without a reason", net.every((x) => x.status || x.failed), JSON.stringify(net.filter((x) => !x.status && !x.failed).slice(0, 3)));
console.log(`${net.length} real requests from the page; ${fails ? `${fails} FAILED` : "ALL PASS"}`);
await b.close();
process.exit(fails ? 1 : 0);
