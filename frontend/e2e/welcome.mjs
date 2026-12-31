// The welcome window (26 Dec): once by itself on a first launch, never over a
// book, reopened from "About & Limitations"; honest text, readable on a phone;
// changes nothing. Args: web, reader book (6 pages), folder for screenshots.
import { writeFileSync } from "node:fs";
import { join } from "node:path";
import { launch, sleep } from "./cdp.mjs";
const [web, book, shots] = process.argv.slice(2);
const b = await launch({ port: 9366, firstLaunch: true });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const ev = (x) => b.evaluate(x);
const J = async (m, u, d) => (await fetch(web + u, { method: m, headers: { "Content-Type": "application/json" }, body: d && JSON.stringify(d) })).json();
const waitFor = async (expr, ms = 12000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch { /* navigating */ } await sleep(120); } return false; };
const go = async (p, ready = `document.querySelector("header")`) => { await b.send("Page.navigate", { url: web + p }); await waitFor(`!!(${ready})`); await sleep(900); };
const size = (width, height, mobile = false) => b.send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile });
const shot = async (n) => { if (shots) writeFileSync(join(shots, `welcome_${n}.png`), Buffer.from((await b.send("Page.captureScreenshot", { format: "png" })).result.data, "base64")); };
const WIN = `document.querySelector("[data-testid=about-window]")`, WIZ = `document.querySelector('[aria-labelledby="onb-title"]')`;
const press = (label) => ev(`[...${WIN}.querySelectorAll("button")].find((x) => (x.getAttribute("aria-label") || x.innerText).trim() === "${label}").click()`);
const key = async (k, code) => { for (const type of ["keyDown", "keyUp"]) await b.send("Input.dispatchKeyEvent", { type, key: k, code: k, windowsVirtualKeyCode: code }); await sleep(250); };
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `(() => { const f = window.fetch; window.__calls = []; window.fetch = (...a) => { const u = String(a[0]?.url || a[0]), m = a[1]?.method || "GET"; window.__calls.push(m + " " + u.replace(location.origin, ""));
  if (window.name === "busy" && u.includes("/quota-status")) return Promise.resolve(new Response(JSON.stringify({ state: "ok", problems: { "gemini-3.8-flash": { state: "overloaded", reason: "busy" } } }), { headers: { "Content-Type": "application/json" } }));
  return f(...a); }; })()` });
await size(1366, 768);
await J("PUT", "/api/onboarding", { reset: true });
const before = JSON.stringify(await J("GET", "/api/settings"));

// 1. A book opened first is left alone; the next ordinary screen shows the welcome.
await J("PUT", `/api/userdata/${book}/position`, { page: 2, reader_mode: "single", direction: "ltr", zoom: 1, client_ts: Date.now() });
await go(`/reader/${book}`, `document.getElementById("reader-page-input")`);
ok("no welcome over an open book", !(await ev(`!!${WIN}`)));
await go("/");
ok("first launch: the welcome is there, and alone", await ev(`!!${WIN} && !${WIZ}`));
await shot("desktop");
const text = (await ev(`${WIN}.innerText`)).replace(/\s+/g, " ");
for (const t of ["Welcome to MangaVerseAI", "Created by Anmol", "Important: Things You Should Know", "Slow answers", "Temporary errors", "Free-tier limits", "Changes by Google",
  "Reading mistakes", "AI needs a key and the internet", "Voices", "Recommended Model: Gemini 3.6 Flash", "Alternative: Gemini 3.8 Flash", "We have not compared it", "one request per model"])
  ok(`it says "${t}"`, text.includes(t));
ok("app faults are not under Google", await ev(`!/misread|fault/i.test(${WIN}.querySelector("[data-limits=google]").innerText) && /misread/.test(${WIN}.querySelector("[data-limits=app]").innerText)`));
ok("the OCR note is there once, in English, Hindi folded away", await ev(`(() => { const n = document.querySelectorAll("[data-testid=about-ocr]"); return n.length === 1 && /cannot guarantee 100% accuracy/.test(n[0].innerText) && !n[0].querySelector("details").open; })()`));
await ev(`document.querySelector("[data-testid=about-ocr] summary").click()`); await sleep(200);
ok("...and one click shows the Hindi text", await ev(`(() => { const d = document.querySelector("[data-testid=about-ocr] details"); d.scrollIntoView({ block: "center" }); return d.open && d.lang === "hi" && /गारंटी नहीं दी जा सकती/.test(d.innerText); })()`)); await shot("ocr_hindi");
await ev(`document.querySelector("[data-testid=about-ocr] summary").click()`);
ok("it is centred and fits the window", await ev(`(() => { const r = ${WIN}.firstElementChild.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight && Math.abs(r.left + r.right - innerWidth) < 24; })()`));

// 2. Closing, and what is remembered.
await ev(`${WIN}.querySelector("input[type=checkbox]").click()`); await press("Got it"); await sleep(600);
ok("closed; now the first-run wizard may ask", await ev(`!${WIN} && !!${WIZ}`));
await go("/"); ok("“Don't show this again” switched off: it comes at the next start", await ev(`!!${WIN}`));
await press("Close"); await sleep(400); ok("the X closes it", !(await ev(`!!${WIN}`)));
await J("PUT", "/api/onboarding", { skipped: true });
await go("/"); await go("/library"); ok("dismissed: it does not come again", !(await ev(`!!${WIN}`)));

// 3. The button, on every screen and with the menu made small.
const BTN = `document.querySelector("[data-testid=about-button]")`, MOB = `document.querySelector("[data-testid=about-button-mobile]")`;
const seen = (el) => `(() => { const e = ${el}, r = e.getBoundingClientRect(), t = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2); return r.width > 30 && r.height >= 35 && r.bottom <= innerHeight + 1 && e.contains(t); })()`;
const apart = (el) => `(() => { const a = ${el}.getBoundingClientRect(), m = document.querySelector("main").getBoundingClientRect(); return a.right <= m.left + 1; })()`;
for (const p of ["/", "/library", "/books", "/settings", "/tutorial", `/reader/${book}`]) { await go(p); ok(`button in view beside the content: ${p.slice(0, 9)}`, await ev(`${seen(BTN)} && ${apart(BTN)}`)); }
await go("/"); ok("the menu still shows every entry at 768 px", await ev(`(() => { const n = document.querySelector('nav[aria-label="Main navigation"]'); return n.scrollHeight <= n.clientHeight + 1; })()`),
  await ev(`(() => { const n = document.querySelector('nav[aria-label="Main navigation"]'); return n.scrollHeight + " in " + n.clientHeight; })()`)); await go(`/reader/${book}`);
await size(1024, 560); await sleep(400); ok("...in a low window too", await ev(seen(BTN))); await size(1366, 768);
await ev(`document.querySelector('[aria-label="Toggle sidebar"]').click()`); await sleep(500);
ok("...and with the small menu", await ev(`${seen(BTN)} && ${apart(BTN)} && ${BTN}.getAttribute("aria-label") === "About & Limitations"`)); await shot("reader_small_menu");

// 4. Over an open book it touches nothing.
const at = () => ev(`document.getElementById("reader-page-input").value`);
const page = await at();
await ev(`window.__calls.length = 0; ${BTN}.focus(); ${BTN}.click()`); await waitFor(`!!${WIN}`); await sleep(400);
ok("the button opens the whole window again", await ev(`${WIN}.innerText.includes("Things You Should Know") && ${WIN}.innerText.includes("Recommended Model")`));
await key("ArrowRight", 39); await key("ArrowRight", 39);
ok("arrow keys do not turn the page behind it", (await at()) === page, `page ${page} -> ${await at()}`);
let inside = true; for (let i = 0; i < 8; i++) { await key("Tab", 9); inside &&= await ev(`${WIN}.contains(document.activeElement)`); }
ok("Tab stays inside the window", inside);
await key("Escape", 27); await sleep(300);
ok("Escape closes it and gives the focus back", await ev(`!${WIN} && document.activeElement === ${BTN}`));
const calls = await ev(`window.__calls.filter((c) => !c.startsWith("GET ") || /gemini\\/(test|verify)/.test(c)).join()`);
ok("opening and closing it changes and asks nothing", !calls.replace(/PUT \/api\/userdata\/[^,]*|POST \/api\/(userdata|stats)[^,]*/g, "").replace(/,/g, ""), calls);
await key("ArrowRight", 39); await sleep(500); ok("afterwards the arrow key turns pages again", (await at()) !== page, `page ${await at()}`);

// 5. A voice that is reading goes on.
await go("/tutorial"); await sleep(800);
await ev(`window.__cut = 0; for (const n of ["cancel", "pause"]) { const f = speechSynthesis[n].bind(speechSynthesis); speechSynthesis[n] = () => { window.__cut++; f(); }; } document.querySelector('li[data-topic="welcome"] button[aria-label^="Listen"]').click()`);
const spoke = await waitFor(`speechSynthesis.speaking`, 8000); await sleep(700);
await ev(`window.__cut = 0; ${BTN}.click()`); await waitFor(`!!${WIN}`); await sleep(500); const during = await ev("speechSynthesis.speaking"); await press("Got it"); await sleep(300);
ok("narration goes on while it is opened and closed", spoke && during && (await ev("window.__cut")) === 0, `speaking ${spoke}/${during}, stopped or paused ${await ev("window.__cut")} times`);

// 6. Google's trouble with the alternative is said while it lasts.
await ev(`window.name = "busy"`); await go("/"); await ev(`${BTN}.click()`);
ok("3.8 Flash unavailable now: said", await waitFor(`${WIN}?.querySelectorAll("[data-testid=about-model-now]").length === 1 && /Alternative[^]*Temporarily unavailable right now/.test(${WIN}.innerText)`));
await ev(`window.name = ""`);

// 7. Phones.
for (const [w, h] of [[390, 844], [320, 568]]) {
  await size(w, h, true); await go(`/reader/${book}`, `document.getElementById("reader-page-input")`);
  ok(`${w} px: the button is in the bottom bar`, await ev(seen(MOB)) && await ev(`document.documentElement.scrollWidth <= innerWidth + 1`)); if (w === 390) await shot("phone_reader");
  await ev(`${MOB}.click()`); await waitFor(`!!${WIN}`); await sleep(500); await shot(`phone_${w}`);
  const r = JSON.parse(await ev(`(() => { const d = ${WIN}.firstElementChild, s = d.querySelector("[role=region]"), g = [...d.querySelectorAll("button")].map((x) => x.getBoundingClientRect());
    s.scrollTop = 1e6; const last = [...s.querySelectorAll("dd")].pop().getBoundingClientRect(), q = s.getBoundingClientRect();
    return JSON.stringify({ fit: d.getBoundingClientRect().bottom <= innerHeight && d.scrollWidth <= d.clientWidth + 1 && s.scrollWidth <= s.clientWidth + 1, keys: g.every((x) => x.height >= 43 && x.top >= 0 && x.bottom <= innerHeight), end: last.bottom <= q.bottom + 1,
      small: Math.min(...[...d.querySelectorAll("p,li,dd,dt,span,h2,h3,h4")].filter((e) => e.textContent.trim()).map((e) => parseFloat(getComputedStyle(e).fontSize))), room: Math.round(q.height) }); })()`));
  ok(`${w} px: fits, buttons in reach, readable to the end`, r.fit && r.keys && r.end && r.small >= 12, JSON.stringify(r)); if (w === 390) await shot("phone_end");
  await press("Got it"); await sleep(300);
}
const after = JSON.stringify(await J("GET", "/api/settings"));
ok("no setting was changed", before === after);
ok("no page errors", b.errors.length === 0, JSON.stringify([...new Set(b.errors)]).slice(0, 300));
b.close(); console.log(fails ? `${fails} FAILED` : "all welcome checks passed"); process.exit(fails ? 1 : 0);
