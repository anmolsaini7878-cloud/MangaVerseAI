// Real-browser check: Translation Studio never shows a translation under the
// wrong language. The provider's answers are stand-ins made in the page; no
// request leaves the computer.
import { launch, sleep } from "./cdp.mjs";
const [web] = process.argv.slice(2);
const b = await launch({ port: 9349 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const until = async (expr, ms = 15000) => { for (const end = Date.now() + ms; Date.now() < end; await sleep(100)) if (await b.evaluate(expr)) return true; return false; };

await fetch(`${web}/api/onboarding`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ skipped: true }) });
await b.send("Page.enable");
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  const real = window.fetch; window.__asked = []; window.__wait = 0;
  window.fetch = async (u, o) => {
    const p = new URL(typeof u === "string" ? u : u.url, location.href).pathname;
    const json = (x) => new Response(JSON.stringify(x), { status: 200, headers: { "Content-Type": "application/json" } });
    if (p === "/api/translate/status") return json({ available: true, provider_id: "gemini", provider_name: "Stand-in", reason: null });
    if (p === "/api/translate/providers") return json([{ id: "gemini", name: "Stand-in", available: true }]);
    if (p === "/api/translate" && o?.method === "POST") {
      const q = JSON.parse(o.body); window.__asked.push(q.target_lang);
      await new Promise((r) => setTimeout(r, window.__wait));
      if (window.__fail) return json({ id: null, translated_text: "", source_text: q.text, source_lang: "auto", target_lang: q.target_lang, provider_id: "gemini", available: true, error: "Translation failed: 503 UNAVAILABLE", cached: false });
      return json({ id: "x", translated_text: "[" + q.target_lang + "] " + q.text, source_text: q.text, source_lang: "auto", target_lang: q.target_lang, provider_id: "gemini", available: true, error: null, cached: false });
    }
    if (p === "/api/ai/providers") return json([{ id: "gemini", name: "Stand-in", available: true }]);
    if (p === "/api/library") return json([{ manga_id: "standin", title: "Stand-in", total_pages: 3 }]);
    if (p === "/api/ai/chat") (window.__chats ??= []).push(JSON.parse(o.body));
    if (p === "/api/ai/chat") return json({ available: true, provider_id: "gemini", question: "", answer: window.__busy === false ? "It is ready." : "", error: window.__busy === false ? null : "Gemini is busy (503)." });
    return real(u, o);
  };` });
await b.send("Page.navigate", { url: `${web}/translation` });
const T = `document.querySelector("[data-testid=studio-target]")`;
const OUT = `document.querySelector("textarea[readonly]")`;
ok("Studio opens", await until(`!!${T}`));
const offered = await b.evaluate(`[...${T}.options].map(o => o.value).sort().join()`);
ok("every language of the app is offered", offered === "en,es,hi,ja,ko,zh", offered);
const set = (el, v) => b.evaluate(`(() => { const e = ${el}; const p = e.tagName === "SELECT" ? HTMLSelectElement : HTMLTextAreaElement; Object.getOwnPropertyDescriptor(p.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event(e.tagName === "SELECT" ? "change" : "input", { bubbles: true })); })()`);
const press = () => b.evaluate(`[...document.querySelectorAll("button")].filter(x => /^Translat/.test(x.textContent.trim()) && !x.disabled).at(-1)?.click()`);
const free = () => until(`[...document.querySelectorAll("button")].some(x => /^Translate/.test(x.textContent.trim()) && !x.disabled)`);
await set(T, "en"); await set(`document.querySelector("textarea:not([readonly])")`, "Hola"); await sleep(200); await press();
ok("English translation shown", await until(`${OUT}.value === "[en] Hola"`), await b.evaluate(`${OUT}.value`));
await set(T, "hi"); await sleep(200);
ok("choosing Hindi removes the English translation", (await b.evaluate(`${OUT}.value`)) === "", await b.evaluate(`${OUT}.value`));
await b.evaluate("window.__wait = 1500"); await free(); await press(); await sleep(300);
await set(T, "ko"); await sleep(2200);
ok("a late Hindi answer is not shown under Korean", (await b.evaluate(`${OUT}.value`)) === "", await b.evaluate(`${OUT}.value`));
await b.evaluate("window.__wait = 0"); await free(); await press();
ok("Korean translation shown", await until(`${OUT}.value === "[ko] Hola"`), await b.evaluate(`${OUT}.value + " asked " + window.__asked`));
// A request that failed comes back with `available: true` and an error (29 Dec: the page said "Translated via gemini.").
const RESULT = `document.querySelector("[data-testid=studio-result]")?.innerText ?? ""`;
ok("a good answer says so", /Translated via gemini/.test(await b.evaluate(RESULT)), await b.evaluate(RESULT));
ok("the button names the language chosen", await b.evaluate(`[...document.querySelectorAll("button")].some(x => x.textContent === "Manga page (OCR)" && (x.click(), true))`) && await until(`[...document.querySelectorAll("button")].some(x => /^Translate page/.test(x.textContent) && /Korean/.test(x.textContent))`));
await b.evaluate(`[...document.querySelectorAll("button")].find(x => x.textContent === "Typed / pasted text").click()`); await sleep(300);
await b.evaluate("window.__fail = true"); await free(); await press();
ok("a failed translation is never called translated", await until(`/Not translated.*503/s.test(${RESULT}) && !/Translated via/.test(${RESULT})`), await b.evaluate(RESULT));
await b.evaluate("window.__fail = false"); await b.evaluate(`[...document.querySelectorAll("[data-testid=studio-result] button")].at(-1)?.click()`);
ok("Retry brings the translation", await until(`${OUT}.value === "[ko] Hola" && /Translated via/.test(${RESULT})`), await b.evaluate(RESULT));
// 29 Dec, real Gemini: after two 503 the Assistant showed "Ask about this page to begin", the notice was gone after 4 s.
await b.send("Page.navigate", { url: `${web}/assistant/standin/1` });
const BOX = `document.querySelector("main textarea")`, PAGE = `document.querySelector("main").innerText`;
await until(`!!${BOX} && !${BOX}.disabled`); await set(BOX, "Who speaks?"); await sleep(300);
const ask = `[...document.querySelectorAll("main button")].find(x => x.textContent.trim() === "Ask" && !x.disabled)`;
await until(`!!${ask}`); await b.evaluate(`${ask}.click()`); await sleep(6000);
ok("why there was no answer stays on the page", await b.evaluate(`/No answer.*503/.test(${PAGE})`), await b.evaluate(`${PAGE}.slice(-300)`));
ok("the question is still there", (await b.evaluate(`${BOX}.value`)) === "Who speaks?");
await b.evaluate("window.__busy = false"); await b.evaluate(`${ask}.click()`);
ok("asked again, the answer comes and the box is empty", await until(`/It is ready/.test(${PAGE}) && ${BOX}.value === ""`));

// AI Story Panel: the reader's own note goes as a note (29 Dec: real Gemini ignored it as doubtful page text).
await b.send("Page.navigate", { url: `${web}/ai` });
const NOTE = `document.querySelector("#ai-context")`, ASK = `[...document.querySelectorAll("main textarea")].pop()`;
await until(`!!${NOTE} && !!${ASK} && !${ASK}.disabled`);
await until(`document.querySelector("[data-testid=ai-pick] select")?.options.length > 1`);
await b.evaluate(`(() => { const e = document.querySelector("[data-testid=ai-pick] select"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "standin"); e.dispatchEvent(new Event("change", { bubbles: true })); })()`);
await set(NOTE, "The captain is called Mira."); await set(ASK, "Who is the captain?"); await until(`!!${ask}`);
await b.evaluate(`(() => { const x = ${ask}; x.click(); x.click(); })()`);
ok("Story Panel: why there was no answer is shown", await until(`/503/.test(${PAGE})`));
ok("Story Panel: question and note are kept", await b.evaluate(`${ASK}.value === "Who is the captain?" && ${NOTE}.value === "The captain is called Mira."`));
const chats = await b.evaluate("window.__chats");
ok("Story Panel: two quick clicks are one request, with the note apart from page text", chats?.length === 1 && chats[0].note === "The captain is called Mira." && !chats[0].context, JSON.stringify(chats));
await b.evaluate("window.__busy = false"); await b.evaluate(`${ask}.click()`);
ok("Story Panel: asked again, the answer comes, the note stays", await until(`/It is ready/.test(${PAGE}) && ${ASK}.value === "" && ${NOTE}.value !== ""`));
b.close();
console.log(fails ? `${fails} studio checks failed` : "all studio checks passed");
process.exit(fails ? 1 : 0);
