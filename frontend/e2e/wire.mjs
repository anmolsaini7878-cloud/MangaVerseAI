// The whole way in a real browser: page, server, the app's own Google client. Only
// Google is a stand-in (tests/e2e_wire_backend.py): it answers like a small model, and
// now and then not at all. Every feature that asks Gemini is used once from the page.
import { launch, sleep } from "./cdp.mjs";
const [web, api, book, port, part] = process.argv.slice(2); // part: story | magic | rest | (all)
const run = (x) => !part || part === x;
if (part && !["story", "magic", "rest"].includes(part)) throw new Error(`no such part: ${part} (nothing was tested)`);
const b = await launch({ port: Number(port || 9341) });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const until = async (expr, ms = 30000) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(150)) { try { if (await b.evaluate(expr)) return true; } catch { /* page loading */ } } return false; };
const json = { "Content-Type": "application/json" };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: json, body: JSON.stringify({ key: k, value: v }) });
const next = (...faults) => fetch(`${api}/__e2e/faults`, { method: "POST", headers: json, body: JSON.stringify({ next: faults }) });
const asked = async (from = 0) => (await (await fetch(`${api}/__e2e/asked`)).json()).slice(from);
const go = async (path) => { await b.send("Page.navigate", { url: web + path }); await sleep(500); // the first load of a dev server is slow
  await until(`document.readyState === "complete" && (document.querySelector("main")?.innerText.length ?? 0) > 40`, 60000); await sleep(1500); };
const MAIN = `(document.querySelector("main") || document.body).innerText`;
const button = (re, more = "true") => `[...document.querySelectorAll("button")].find((x) => ${re}.test(x.textContent.trim()) && !x.disabled && ${more})`;
const press = async (re, ms = 20000) => (await until(`!!${button(re)}`, ms)) && b.evaluate(`(${button(re)}.click(), true)`);
const set = (el, v) => b.evaluate(`(() => { const e = ${el}; const p = e.tagName === "SELECT" ? HTMLSelectElement : e.tagName === "INPUT" ? HTMLInputElement : HTMLTextAreaElement;
  Object.getOwnPropertyDescriptor(p.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event(e.tagName === "SELECT" ? "change" : "input", { bubbles: true })); return true; })()`);
const spoken = () => b.evaluate(`window.__spoken.join(" ")`);
await fetch(`${web}/api/onboarding`, { method: "PUT", headers: json, body: JSON.stringify({ skipped: true }) });
await put("tts_engine", "browser"); await put("narration_language", "hi"); await put("response_language", "hi"); // the language chosen at the top of every page
// The voice is not what is tested here: every line is noted and ends after a moment.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__spoken = [];
  const standIns = [["Stand-in Hindi (test)", "hi-IN"], ["Stand-in English (test)", "en-US"]].map(([name, lang], i) => ({ name, lang, voiceURI: name, localService: true, default: i === 1 }));
  speechSynthesis.getVoices = () => standIns;
  window.SpeechSynthesisUtterance = class extends EventTarget { constructor(t) { super(); this.text = t; this.voice = null; } };
  speechSynthesis.speak = (u) => { window.__spoken.push(u.text); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, 120); };` });

let said, log, from;
// 1. Story Mode: six pages in Hindi, one 503 on the way
if (run("story")) {
await next("", "503");
await go(`/story/${book}`);
ok("Story: AI narration starts", await press(/AI narrate story/));
const last = await until(`/यह पन्ना 6 है/.test(window.__spoken.join(" "))`, 60000);
said = await spoken();
const order = [1, 2, 3, 4, 5, 6].map((n) => said.indexOf(`यह पन्ना ${n} है`));
ok("Story: all six pages are told, in order, through a 503", last && order.every((x, i) => x >= 0 && (i === 0 || x > order[i - 1])), JSON.stringify(order) + (last ? "" : " " + (await b.evaluate(MAIN)).slice(0, 2500) + JSON.stringify(await b.evaluate("window.__spoken.slice(0, 9)"))));
ok("Story: no name in kanji and no English line is said", !/[\u4e00-\u9fff]/.test(said) && !/walk home together/.test(said) && /माकोतो/.test(said) && /वे बारिश में/.test(said), said.slice(0, 300));
log = await asked();
ok("Story: few requests", log.filter((x) => x.kind === "narration").length <= 5 && log.length <= 8, JSON.stringify(log.map((x) => x.kind + x.pictures + x.fault)));

}

// 2. Magic Copy-Paste: six pictures; the first answer breaks off
if (run("magic")) {
from = (await asked()).length;
await next("broken");
await go("/magic-paste");
await b.evaluate(`(async () => {
  const dt = new DataTransfer(); let html = "";
  for (let i = 1; i <= 6; i++) {
    const c = document.createElement("canvas"); c.width = 700; c.height = 1000; const g = c.getContext("2d");
    g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000"; g.font = "bold 60px sans-serif"; g.fillText("MAGIC PAGE " + i, 60, 200); g.fillText("COME WITH ME", 60, 700);
    dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], i + ".png", { type: "image/png" })); html += '<img src="https://example.invalid/' + i + '.png">';
  }
  dt.setData("text/html", html); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
ok("Magic: pictures pasted", await until(`/^\\/magic-paste\\/[0-9a-f]{32}$/.test(location.pathname)`));
await until(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus === "available"`);
await sleep(500);
if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await b.evaluate(`document.querySelector("[data-testid=magic-ai]").click()`);
await sleep(300); await b.evaluate(`document.querySelector("[data-testid=magic-play]").click()`);
const end = await until(`/यह पन्ना 6 है/.test(window.__spoken.join(" "))`, 60000);
said = await spoken();
const magic = [1, 2, 3, 4, 5, 6].map((n) => said.indexOf(`यह पन्ना ${n} है`));
ok("Magic: all six pictures are told, in order, after a broken answer", end && magic.every((x, i) => x >= 0 && (i === 0 || x > magic[i - 1])), JSON.stringify(magic) + (end ? "" : " " + (await b.evaluate(MAIN)).slice(0, 700)));
ok("Magic: everything said is Hindi", !/[\u4e00-\u9fff]/.test(said) && !/walk home together/.test(said), said.slice(0, 300));
log = await asked(from);
ok("Magic: few requests", log.length <= 8, JSON.stringify(log.map((x) => x.kind + x.pictures + x.fault)));

}

if (run("rest")) {
// 3. Books: a section in Hindi; Google stops the first answer
from = (await asked()).length;
await next("stopped");
const made = await (await fetch(`${api}/api/books/import-text`, { method: "POST", headers: json, body: JSON.stringify({ title: "Wire book", text: "Anna walks home through the quiet town.\n\nIt is raining very hard tonight.\n\nShe is not afraid of the dark." }) })).json();
await go(`/books/${made.book_id}`);
await press(/^▶ Read aloud/);
ok("Books: Google's stop is said as such, once", await until(`/content rules/.test(${MAIN})`, 20000) && (await asked(from)).length === 1, JSON.stringify(await asked(from)) + (await b.evaluate(MAIN)).slice(0, 600));
ok("Books: Read aloud goes on", await press(/^▶ Read aloud/));
ok("Books: the section is read in Hindi to its end", await until(`(window.__spoken.join(" ").match(/पूरा है/g) || []).length >= 2`, 30000), await spoken());

// 4. Translation Studio: cut, then whole
await next("cut");
await go("/translation");
const T = `document.querySelector("[data-testid=studio-target]")`, OUT = `document.querySelector("textarea[readonly]")`, RESULT = `(document.querySelector("[data-testid=studio-result]")?.innerText ?? "")`;
await until(`!!${T}`); await set(T, "hi"); await set(`document.querySelector("textarea:not([readonly])")`, "She walks home in the rain."); await sleep(300);
await press(/^Translate/);
ok("Studio: a cut answer is not a translation", await until(`/Not translated/.test(${RESULT}) && /cut|complete/.test(${RESULT})`) && (await b.evaluate(`${OUT}.value`)) === "", await b.evaluate(RESULT));
await press(/^Translate/);
ok("Studio: asked again, the whole translation comes", await until(`${OUT}.value === "यह पूरा अनुवाद है।"`), await b.evaluate(RESULT));

// 5. Reading Assistant and AI Story Panel
await next("sign_in");
await go(`/assistant/${book}/1`);
const BOX = `document.querySelector("main textarea")`, ASK = button(/^Ask$/);
await until(`!!${BOX} && !${BOX}.disabled`); await set(BOX, "Who speaks here?"); await until(`!!${ASK}`); await b.evaluate(`${ASK}.click()`);
ok("Assistant: a hotspot's sign-in page is said in plain words", await until(`/No answer.*(internet|reach)/s.test(${MAIN})`) && !(await b.evaluate(`/Expecting value|JSON/.test(${MAIN})`)), (await b.evaluate(MAIN)).slice(-400));
await until(`!!${ASK}`); await sleep(5500); await b.evaluate(`${ASK}.click()`);
ok("Assistant: the answer comes", await until(`/stand-in is complete/.test(${MAIN})`), (await b.evaluate(MAIN)).slice(-300));
await go("/ai");
await until(`document.querySelector("[data-testid=ai-pick] select")?.options.length > 1`);
await set(`document.querySelector("[data-testid=ai-pick] select")`, book); await sleep(500);
const PANEL = `[...document.querySelectorAll("main textarea")].pop()`;
await until(`!${PANEL}.disabled`); await set(PANEL, "What is this story about?"); await until(`!!${ASK}`); await b.evaluate(`${ASK}.click()`);
ok("AI Story Panel: the answer comes", await until(`/stand-in is complete/.test(${MAIN})`), (await b.evaluate(MAIN)).slice(-300));
}
ok("no page error", b.errors.length === 0, b.errors.join(" | ").slice(0, 300));
await put("narration_language", "en"); await put("response_language", "en");
b.close();
console.log(fails ? `${fails} wire checks failed` : "all wire checks passed");
process.exit(fails ? 1 : 0);
