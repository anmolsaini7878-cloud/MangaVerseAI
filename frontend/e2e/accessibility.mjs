// Real-browser check (owner decision 2026-12-12): a PDF that forbids copying
// but permits accessibility extraction opens in the Books Reader for reading and
// narration only; copy/cut/drag/selection are blocked and online translation is
// refused. A PDF without the accessibility permission keeps the page + OCR
// workflow. An ordinary text PDF is the control: none of the blocks apply.
import { launch, sleep } from "./cdp.mjs";
const [web, allowedPdf, forbiddenPdf, openPdf] = process.argv.slice(2);
const b = await launch({ port: 9360 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const txt = () => b.evaluate("document.body.innerText");
const has = (sel) => b.evaluate(`!!document.querySelector(${JSON.stringify(sel)})`);
const waitFor = async (fn, ms = 30000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(250); } return false; };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
await put("tts_engine", "browser");
await put("narration_language", "hi");   // an English book + Hindi narration: translation would normally be offered
await put("response_language", "hi");
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });

// The voices are stand-ins (and named so): Chrome's only Hindi voice is an online
// one that is sometimes not there (25 Dec); see book_names.mjs.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__spoken = [];
  const standIns = [["Stand-in Hindi (test)", "hi-IN"], ["Stand-in English (test)", "en-US"]].map(([name, lang], i) => ({ name, lang, voiceURI: name, localService: true, default: i === 1 }));
  speechSynthesis.getVoices = () => standIns;
  window.SpeechSynthesisUtterance = class extends EventTarget { constructor(t) { super(); this.text = t; this.voice = null; } };
  speechSynthesis.speak = (u) => { window.__spoken.push(u.text); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, 30); };
  // Seen after React's handlers have run (window is the last bubble target).
  window.__events = [];
  for (const t of ["copy", "cut", "dragstart"]) window.addEventListener(t, (e) => window.__events.push(t + ":" + e.defaultPrevented));
` });

async function importFromBooksPage(path) {
  await b.send("Page.navigate", { url: `${web}/books` }); await sleep(2000);
  const root = (await b.send("DOM.getDocument", {})).result.root;
  const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
  await b.send("DOM.setFileInputFiles", { nodeId, files: [path] });
}

// Select the first paragraph, press Ctrl+C / Ctrl+X with the real keyboard, try a drag.
async function tryToTakeText() {
  await b.evaluate("window.__events = []");
  const select = `(() => { const p = document.querySelector("[data-testid=book-text] p"); const r = document.createRange(); r.selectNodeContents(p); const s = getSelection(); s.removeAllRanges(); s.addRange(r); return s.toString().length; })()`;
  for (const [key, code] of [["c", "KeyC"], ["x", "KeyX"]]) {
    await b.evaluate(select);  // a fresh selection for each key
    const ev = { key, code, modifiers: 2, windowsVirtualKeyCode: key.toUpperCase().charCodeAt(0), commands: [key === "c" ? "copy" : "cut"] };
    await b.send("Input.dispatchKeyEvent", { type: "keyDown", ...ev });
    await b.send("Input.dispatchKeyEvent", { type: "keyUp", ...ev });
    await sleep(150);
  }
  await b.evaluate(`document.querySelector("[data-testid=book-text] p").dispatchEvent(new DragEvent("dragstart", { bubbles: true, cancelable: true }))`);
  return b.evaluate("window.__events.slice()");
}

// --- 1. accessibility allowed ---
await importFromBooksPage(allowedPdf);
ok("allowed PDF opens in the Books Reader", await waitFor(async () => /\/books\/[0-9a-f]+/.test(await b.evaluate("location.pathname")) && (await has("[data-testid=book-text] p"))));
ok("accessibility notice shown", await waitFor(() => has("[data-testid=book-accessibility-only]")),
   (await txt()).match(/Accessibility text[^\n]*/)?.[0] ?? "");
// Text outside the first frame is drawn a frame later (content-visibility): it is waited for.
ok("text is readable (chapter text visible)", await waitFor(async () => (await txt()).includes("The rain had not stopped"), 5000));
ok("selection turned off (user-select: none)",
   (await b.evaluate(`getComputedStyle(document.querySelector("[data-testid=book-text]")).userSelect`)) === "none");
let events = await tryToTakeText();
ok("Ctrl+C is blocked", events.includes("copy:true") && !events.includes("copy:false"), events.join(","));
ok("Ctrl+X is blocked", events.includes("cut:true") && !events.includes("cut:false"), events.join(","));
ok("drag is blocked", events.includes("dragstart:true"), events.join(","));
ok("blocked copy also clears the selection", (await b.evaluate("getSelection().toString().length")) === 0);
ok("no translate controls offered", !(await has("[data-testid=book-translate]")) && !(await has("[data-testid=book-mode]")));
const bookId = (await b.evaluate("location.pathname")).split("/").pop();
const tr = await b.evaluate(`fetch("/api/books/${bookId}/chapters/0/translate", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ target: "hi" }) }).then((r) => r.json())`);
ok("server refuses online translation before any provider request", tr.ok === false && tr.error_code === "accessibility_only", JSON.stringify(tr).slice(0, 160));
const detail = await (await fetch(`${web}/api/books/${bookId}`)).json();
ok("book marked accessibility-only", detail.accessibility_only === true);
await b.evaluate("window.__spoken = []");
ok("Read aloud starts", await b.evaluate(`(() => { const x = document.querySelector("[data-testid=book-play]"); if (!x || x.disabled) return false; x.click(); return true; })()`));
ok("narration works locally (voice receives the text)", await waitFor(async () => (await b.evaluate("window.__spoken.join(' ')")).includes("rain")),
   (await b.evaluate("window.__spoken.join(' | ')")).slice(0, 120));
await b.evaluate(`document.querySelector("[data-testid=book-stop]")?.click()`);

// --- 2. accessibility NOT allowed: page pictures + OCR, as before ---
await importFromBooksPage(forbiddenPdf);
ok("forbidden PDF opens in the Manga Reader (pages)", await waitFor(async () => (await b.evaluate("location.pathname")).startsWith("/reader/")));
ok("banner explains why", await waitFor(async () => /Protected text book/.test(await b.evaluate(`document.querySelector("[data-testid=reader-switch-text]")?.innerText ?? ""`))));
await b.evaluate(`document.querySelector("[data-testid=reader-switch-why]")?.click()`); await sleep(300);
ok("evidence says the text was not read", /does not permit text extraction/.test(await b.evaluate(`document.querySelector("[data-testid=reader-switch-evidence]")?.innerText ?? ""`)));
ok("no switch to Books offered", !(await has("[data-testid=reader-switch-btn]")));
ok("page images shown", await waitFor(() => b.evaluate(`[...document.querySelectorAll("img")].some((i) => i.complete && i.naturalWidth > 100)`)));

// --- 3. control: an ordinary text PDF is not restricted ---
await importFromBooksPage(openPdf);
ok("ordinary PDF opens in the Books Reader", await waitFor(async () => /\/books\//.test(await b.evaluate("location.pathname")) && (await has("[data-testid=book-text] p"))));
ok("no accessibility notice", !(await has("[data-testid=book-accessibility-only]")));
ok("translate offered as before", await waitFor(() => has("[data-testid=book-translate]"), 8000));
events = await tryToTakeText();
ok("copy not blocked on an ordinary book", events.includes("copy:false"), events.join(","));
ok("selection kept on an ordinary book", (await b.evaluate("getSelection().toString().length")) > 20);

b.close();
console.log(fails ? `${fails} accessibility checks failed` : "all accessibility checks passed");
process.exit(fails ? 1 : 0);
