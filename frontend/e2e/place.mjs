// "Continue" goes on where the reader really stopped: the sentence, the words on
// top of the page, the place inside a tall picture. Books, Manga Reader, Story
// Mode and Magic, with everything that could move or spoil the place.
// node e2e/place.mjs <web> <api> <debug port> <book.epub> <second.epub> <file.pdf> <manga>
import { readFileSync, writeFileSync } from "node:fs";
import { basename, join } from "node:path";
import { launch, sleep } from "./cdp.mjs";
import { textCheck } from "../src/lib/heard.ts";
const pages6 = [1, 2, 3, 4, 5, 6].map((n) => Array.from({ length: 12 }, (_, k) => `Leaf ${n} Sentence ${k + 1} of the picture is spoken now.`).join(" "));
const [web, api, port, epub, epub2, pdf, manga] = process.argv.slice(2);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name}${info === "" ? "" : ` — ${typeof info === "string" ? info : JSON.stringify(info)}`}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
await J("/api/settings/narration_rate", "PUT", { key: "narration_rate", value: 1 });
const send = async (file) => { const f = new FormData(); f.append("files", new Blob([readFileSync(file)]), basename(file)); const r = await (await fetch(`${web}/api/import?allow_duplicate=true`, { method: "POST", body: f })).json(); const id = r.book_id ?? r.book?.book_id ?? r.id; if (!id) throw new Error(`${basename(file)}: ${JSON.stringify(r)}`); return id; };
const A = await send(epub), B = await send(epub2), P = await send(pdf);
const calls = async () => JSON.stringify(await J("/__e2e/gemini-calls")).length;
const calls0 = await calls();
const b = await launch({ port: +port });
const size = (w, h) => b.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
await size(1280, 860);
// The browser voice, written down: what was begun (t) and what was said to its
// end (z). localStorage __bound: it also reports each word, as the natural voices do.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");localStorage.setItem("mv-story-intro-hidden","1");
(() => { const v = [{ name: "Test English", lang: "en-US", voiceURI: "t", localService: true, default: true }]; let cur = null, tm = [], left = null; window.__said = [];
const run = (u, e, from) => { const L = +(localStorage.getItem("__letter") || 3), n = u.text.length; tm.forEach(clearTimeout); tm = []; left = { u, e, from, t: Date.now(), L };
  if (localStorage.getItem("__bound")) for (const m of u.text.matchAll(/\\S+/g)) if (m.index >= from) tm.push(setTimeout(() => { e.at = m.index; u.onboundary?.({ name: "word", charIndex: m.index }); }, (m.index - from) * L));
  tm.push(setTimeout(() => { e.z = 1; cur = null; left = null; s.speaking = false; u.onend?.({}); }, (n - from) * L)); };
const s = { speaking: false, pending: false, paused: false, onvoiceschanged: null, getVoices: () => v, addEventListener() {}, removeEventListener() {},
  speak(u) { cur = u; s.speaking = true; const e = { t: u.text, z: 0, at: 0 }; __said.push(e); setTimeout(() => { if (cur === u) { u.onstart?.({}); run(u, e, 0); } }, 5); },
  cancel() { tm.forEach(clearTimeout); const u = cur; cur = null; left = null; s.speaking = false; u?.onerror?.({ error: "canceled" }); },
  pause() { if (left) { tm.forEach(clearTimeout); left.from += Math.floor((Date.now() - left.t) / left.L); } }, resume() { if (left) run(left.u, left.e, left.from); } };
Object.defineProperty(window, "speechSynthesis", { value: s, configurable: true });
window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} }; })();` });
const shot = async (n) => { if (process.env.MV_SHOTS) writeFileSync(join(process.env.MV_SHOTS, `${n}.png`), Buffer.from((await b.send("Page.captureScreenshot", { format: "png" })).result.data, "base64")); };
const until = async (fn, ms = 12000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(50); } return false; };
const q = (id) => `document.querySelector('[data-testid="${id}"]')`;
const has = (id) => b.evaluate(`!!${q(id)}`);
const click = (id) => b.evaluate(`(() => { const e = ${q(id)}; if (!e || e.disabled) return false; e.click(); return true; })()`);
const button = (t) => b.evaluate(`(() => { const e = [...document.querySelectorAll("button")].find((x) => !x.disabled && x.offsetParent && x.innerText.trim().startsWith(${JSON.stringify(t)})); e?.click(); return !!e; })()`);
const store = (k, v) => b.evaluate(v === null ? `localStorage.removeItem(${JSON.stringify(k)})` : `localStorage.setItem(${JSON.stringify(k)}, ${JSON.stringify(String(v))})`);
const said = () => b.evaluate("window.__said");
// The fixtures' sentences are numbered: "Sentence 17 of the garden ...".
const nums = (l) => l.flatMap((e) => [...e.t.matchAll(/Sentence (\d+)/g)].map((m) => +m[1]));
const doneNums = (l) => l.filter((e) => e.z).flatMap((e) => nums([e]));
/** Sentences said to their end in the last, unfinished piece (word times known). */
const begunIn = (l) => { const e = l.at(-1); return e && !e.z ? [...e.t.matchAll(/Sentence (\d+)/g)].filter((m) => m.index > 0 && m.index <= e.at).map((m) => +m[1] - 1) : []; };
const from1 = (n) => Array.from({ length: n }, (_, i) => i + 1);
const same = (a, c) => a.join() === c.join();
const open = async (p) => { await b.send("Page.navigate", { url: web + p }); await sleep(500); };
const openBook = async (id) => { await open(`/books/${id}`); await until(() => b.evaluate(`!!document.querySelector("[data-testid=book-text] [data-para], [data-page]")`)); await sleep(500); };
const bookPlace = async (id = A) => (await J(`/api/books/${id}`)).progress;
const setBook = (p, id = A) => J(`/api/books/${id}/progress`, "PUT", p);
/** Reads aloud until sentence n was finished; gives everything said. */
const readTo = async (n) => { await until(async () => doneNums(await said()).includes(n) || begunIn(await said()).includes(n), 60000); return said(); };
const mouse = (type, x, y, extra = {}) => b.send("Input.dispatchMouseEvent", { type, x, y, ...extra });
const press = async (expr) => { const p = await b.evaluate(`(() => { const e = ${expr}; if (!e) return null; const r = e.getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; })()`); if (!p) return false; await mouse("mousePressed", ...p, { button: "left", clickCount: 1 }); await mouse("mouseReleased", ...p, { button: "left", clickCount: 1 }); return true; };
const wheel = async (dy, times = 1) => { const p = await b.evaluate(`(() => { const r = (document.querySelector("[data-testid=book-text]") ?? document.body).getBoundingClientRect(); return [r.left + r.width / 2, Math.min(innerHeight, Math.max(r.top, 0) + 300)]; })()`); for (let i = 0; i < times; i++) { await mouse("mouseWheel", ...p, { deltaX: 0, deltaY: dy }); await sleep(120); } await sleep(700); };
/** The number of the sentence at the top of the book's page. */
const top = () => b.evaluate(`(() => { const root = document.querySelector(".mv-book-columns") ?? ${q("book-text")}, box = root.getBoundingClientRect(), paged = root.className.includes("columns");
  for (const p of document.querySelectorAll("[data-testid=book-text] [data-para]")) { const w = document.createTreeWalker(p, 4); for (let n = w.nextNode(); n; n = w.nextNode()) for (const m of n.data.matchAll(/Sentence (\\d+)/g)) { const r = document.createRange(); r.setStart(n, m.index); r.setEnd(n, m.index + 8); const x = r.getClientRects()[0]; if (x && (paged ? x.left >= box.left - 2 : x.top >= box.top - 2)) return +m[1]; } } return 0; })()`);
const inView = (n) => b.evaluate(`(() => { const box = (document.querySelector(".mv-book-columns") ?? ${q("book-text")}).getBoundingClientRect();
  for (const p of document.querySelectorAll("[data-testid=book-text] [data-para]")) { const w = document.createTreeWalker(p, 4); for (let t = w.nextNode(); t; t = w.nextNode()) { const i = t.data.indexOf("Sentence ${n} "); if (i < 0) continue; const r = document.createRange(); r.setStart(t, i); r.setEnd(t, i + 8); const x = r.getClientRects()[0]; return !!x && x.bottom > box.top && x.top < box.bottom && x.right > box.left && x.left < box.right; } } return false; })()`);
const look = async (k, v) => { if (!(await has(`look-${k}`))) { await click("book-look"); await sleep(250); } await b.evaluate(`document.querySelector('[data-testid="look-${k}"] [data-value="${v}"]')?.click()`); await sleep(550); };

let l, p, k, n;
try {
  if (!process.env.MV_PLACE_SKIP_BOOKS) {
  // ================================================================== Books
  await openBook(A);
  ok("Books, first opening: the beginning, nothing resumed", (await bookPlace()) === null && /paragraph 1 of/.test(await b.evaluate(`${q("book-position")}.innerText`)));
  await click("book-play");
  l = await readTo(9);
  await open("/books"); // left in the middle of a paragraph of 60 sentences
  const first = doneNums(l);
  ok("the first reading begins at sentence 1", same(first.slice(0, 5), from1(5)), first.join());
  p = await bookPlace();
  ok("the place inside the paragraph is saved", p.paragraph === 0 && p.offset > 0 && !!p.check, p);
  await openBook(A);
  ok("nothing speaks and Gemini is not asked by opening it", (await said()).length === 0 && (await calls()) === calls0);
  await click("book-play");
  l = await readTo(20);
  await click("book-stop");
  n = nums(l);
  ok("Continue: the next sentence; none twice, none left out", n[0] === Math.max(...first) + 1 && same(n, n.map((_, i) => n[0] + i)), { heard: first.at(-1), then: n.slice(0, 4) });
  ok("the title is not read again", !l.some((e) => /Chapter One/.test(e.t)), l[0]?.t);

  // Stop, then Read aloud again; pause and go on; pause and leave
  await sleep(300);
  k = Math.max(...doneNums(l));
  await b.evaluate("window.__said = []"); await click("book-play"); l = await readTo(k + 5);
  ok("Stop, then Read aloud: goes on", nums(l)[0] === k + 1, { k, next: nums(l)[0] });
  await click("book-pause"); await sleep(500);
  const paused = await said(); await click("book-resume"); l = await readTo(k + 10); n = nums(l);
  ok("Pause and Resume: nothing twice", same(n, n.map((_, i) => n[0] + i)) && l.length > paused.length, n.join());
  await click("book-pause"); await sleep(400); k = Math.max(...doneNums(await said()));
  await b.send("Page.reload", {}); await sleep(900); await until(() => has("book-play")); await sleep(400);
  await click("book-play"); l = await readTo(k + 3);
  ok("closed while paused: goes on after the last finished sentence", nums(l)[0] === k + 1, { k, next: nums(l)[0] });

  // A voice that reports its words: to the sentence inside a longer piece
  await store("__bound", 1); await click("book-stop"); await sleep(200);
  await openBook(A); await store("__letter", 14); await click("book-play");
  await until(async () => begunIn(await said()).length === 1, 20000); await sleep(100);
  l = await said(); k = Math.max(...begunIn(l)); await open("/books"); await store("__letter", 3);
  await openBook(A); await click("book-play"); l = await readTo(k + 2);
  ok("a voice with word times: not even the finished sentences of a piece again", nums(l)[0] === k + 1, { k, next: nums(l)[0] });
  await click("book-stop"); await store("__bound", null);

  // The window vanishes without a goodbye
  await b.evaluate("window.__said = []; ['pagehide', 'visibilitychange'].forEach((t) => window.addEventListener(t, (e) => e.stopImmediatePropagation(), true))");
  await store("__letter", 14); await click("book-play"); await sleep(9000);
  k = Math.max(...doneNums(await said())); p = await bookPlace();
  const words = (await J(`/api/books/${A}/chapters/0`)).paragraphs[p.paragraph]; await store("__letter", 3);
  const next = +/Sentence (\d+)/.exec(words.slice(p.offset))?.[1];
  ok("while it reads, the server is never far behind (a crash loses at most the last piece)", next >= k - 2 && next <= k + 1, { k, next });
  await click("book-stop");

  // By hand: scrolled into a long paragraph; every layout keeps the words
  await setBook({ chapter: 0, paragraph: 0 }); await openBook(A);
  await wheel(260, 3); n = await top(); await sleep(500); p = await bookPlace();
  ok("scrolled by hand: the words on top are saved", n > 3 && p.view?.at > 0, { top: n, view: p.view });
  await b.send("Page.reload", {}); await sleep(1500);
  for (let i = 0; i < 40 && !(Math.abs((await top()) - n) <= 1); i++) await sleep(200); // a loaded computer opens the book later than 1.5 s
  ok("opened again: the same words on top", Math.abs((await top()) - n) <= 1, { before: n, now: await top() });
  await shot("place-scroll");
  for (const [key, v] of [["theme", "light"], ["font", "sans"], ["width", "narrow"], ["align", "justify"], ["line", "2"], ["mode", "one"], ["mode", "two"], ["mode", "scroll"], ["view", "text"], ["view", "original"], ["width", "normal"]]) {
    await look(key, v);
    ok(`${key} ${v}: still there`, (await inView(n)) || (await inView(n + 1)), { want: n, top: await top() });
  }
  await b.evaluate(`document.activeElement?.blur?.()`);
  for (const motion of ["no-preference", "reduce"]) { // Windows with "Animation effects" on and off
    await b.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: motion }] });
    for (const c of ["+", "+", "+", "-", "-", "-"]) { await b.evaluate(`window.dispatchEvent(new KeyboardEvent("keydown", { key: "${c}" }))`); await sleep(300); ok(`letters ${c} (motion: ${motion}): still there`, await until(async () => Math.abs((await top()) - n) <= 1, 3000), await top()); } // the same words on top, not only somewhere on the page
  }
  await b.send("Emulation.setEmulatedMedia", { features: [] });
  for (const [w, h] of [[900, 700], [1600, 900], [1280, 860]]) { await size(w, h); await sleep(700); ok(`window ${w}×${h}: still there`, (await inView(n)) || (await inView(n + 1)), await top()); }
  ok("and the saved place is the same", JSON.stringify((await bookPlace()).view) === JSON.stringify(p.view), { was: p.view, is: (await bookPlace()).view });
  await b.evaluate("window.__said = []"); await click("book-play"); l = await readTo(n + 3); await click("book-stop");
  ok("Read aloud begins at the words on top", Math.abs(nums(l)[0] - n) <= 1, { top: n, first: nums(l)[0] });

  // Page mode: turned by hand, closed, opened
  await setBook({ chapter: 0, paragraph: 0 }); await openBook(A); await look("mode", "one"); await click("book-look"); await sleep(400);
  await click("book-page-next"); await sleep(900);
  n = await top(); const no = await b.evaluate(`${q("book-page-no")}.innerText`);
  await b.send("Page.reload", {}); await sleep(1500);
  ok("page mode: the same page again", (await b.evaluate(`${q("book-page-no")}.innerText`)) === no && (await top()) === n, { no, now: await b.evaluate(`${q("book-page-no")}.innerText`), n });
  await click("book-play"); await sleep(400);
  ok("page mode: Read aloud stays on that page", (await b.evaluate(`${q("book-page-no")}.innerText`)) === no && Math.abs(nums(await said())[0] - n) <= 1, nums(await said())[0]);
  l = await readTo(n + 14); await sleep(200);
  ok("page mode: the page follows the voice", await inView(Math.max(...nums(await said())) - 1) || await inView(Math.max(...nums(await said()))), await b.evaluate(`${q("book-page-no")}.innerText`));
  await click("book-stop"); await sleep(200);
  k = Math.max(...doneNums(await said())); await b.send("Page.reload", {}); await sleep(1500);
  ok("page mode, left while read aloud: the page of that sentence", (await inView(k)) || (await inView(k + 1)), { k, page: await b.evaluate(`${q("book-page-no")}.innerText`) });
  await look("mode", "scroll");

  // Places chosen by hand
  await b.evaluate("window.__said = []"); await b.evaluate(`document.querySelector('[data-para="2"]').click()`); await sleep(300);
  p = await bookPlace(); ok("a paragraph clicked: its beginning", p.paragraph === 2 && !p.offset && !p.view, p);
  await click("book-play"); await until(async () => (await said()).length > 0); l = await said(); await click("book-stop");
  ok("and it is read from its beginning", /^The third paragraph/.test(l[0]?.t ?? ""), l[0]?.t);
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Next ›").click()`); await sleep(700);
  p = await bookPlace(); ok("next chapter: its first paragraph", p.chapter === 1 && p.paragraph === 0 && !p.offset, p);
  await b.send("Page.reload", {}); await sleep(900);
  await until(() => b.evaluate(`/Section 2 of/.test(${q("book-position")}.innerText)`));
  ok("and opened there", /Section 2 of/.test(await b.evaluate(`${q("book-position")}.innerText`)));
  for (let i = 0; i < 12; i++) await click("book-para-next");
  await open("/books"); await sleep(300); p = await bookPlace();
  ok("twelve quick steps, then away at once: the last one counts", p.chapter === 1 && p.paragraph === 12, p);

  // Independent books; broken and old places
  await setBook({ chapter: 0, paragraph: 1 }, B); const a = await bookPlace(A);
  await openBook(B); await click("book-play"); await sleep(500); await click("book-stop"); await sleep(200);
  ok("another book has its own place", JSON.stringify(await bookPlace(A)) === JSON.stringify(a) && (await bookPlace(B)).paragraph >= 1);
  await setBook({ chapter: 0, paragraph: 0, offset: 400, check: "9999-zzz" }); await openBook(A); await click("book-play"); await until(async () => nums(await said()).length > 0); l = await said(); await click("book-stop");
  ok("a place in another text (a new translation): the start of the paragraph", nums(l)[0] === 1, nums(l)[0]);
  await setBook({ chapter: 0, paragraph: 2 }); await openBook(A);
  ok("a place saved by the version before: that paragraph", /paragraph 3 of/.test(await b.evaluate(`${q("book-position")}.innerText`)));
  await setBook({ chapter: 0, paragraph: 0, view: { paragraph: 0, at: 700, of: 1400 } }); await openBook(A);
  n = await top(); ok("the top of a page in a text of another length: about as far", n > 12 && n < 48, n);

  // Chapter end into the next chapter
  await setBook({ chapter: 0, paragraph: 3 }); await openBook(A); await click("book-play");
  await until(async () => (await bookPlace()).chapter === 1, 20000); await sleep(150); await open("/books"); p = await bookPlace();
  ok("reading into the next chapter is saved", p.chapter === 1, p);

  // PDF pages
  await openBook(P); await until(() => b.evaluate(`!!document.querySelector("[data-page]")`)); await sleep(400); await wheel(300, 4); await sleep(500);
  const pdfAt = () => b.evaluate(`(() => { const t = ${q("book-text")}.getBoundingClientRect(); const g = [...document.querySelectorAll("[data-page]")].find((x) => x.getBoundingClientRect().bottom > t.top + 1); const r = g.getBoundingClientRect(); return +g.dataset.page + (t.top - r.top) / r.height; })()`);
  n = await pdfAt(); await b.send("Page.reload", {}); await sleep(600); await until(() => b.evaluate(`!!document.querySelector("[data-page]")`)); await sleep(1200);
  ok("PDF: the same part of the same page", n > 0.3 && Math.abs((await pdfAt()) - n) < 0.03, { before: n, now: await pdfAt() });
  await size(900, 700); await sleep(900); ok("PDF: another window, the same part", Math.abs((await pdfAt()) - n) < 0.05, await pdfAt()); await size(1280, 860);
  }

  // ============================================================ Manga Reader
  const pos = async () => (await J(`/api/userdata/${manga}/position`)).position;
  const openReader = async () => { await open(`/reader/${manga}`); await until(() => b.evaluate(`!!document.querySelector("img[alt^='Page ']")`)); await sleep(500); };
  const full = async () => { await b.send("Page.bringToFront"); await sleep(300); await press(`document.querySelector("[aria-label*='ullscreen' i], [title*='ullscreen' i]")`); if (!(await until(() => b.evaluate(`!!document.fullscreenElement && !!document.querySelector("[data-testid=fs-play]")`)))) throw new Error("no full screen"); await sleep(300); };
  const play = async () => { await mouse("mouseMoved", 500, 400); await mouse("mouseMoved", 505, 405); await sleep(150); await press(q("fs-play")); };
  // "Page 3 Sentence 5 ...": page * 100 + sentence
  const pn = (list) => list.flatMap((e) => [...e.t.matchAll(/Leaf (\d+) Sentence (\d+)/g)].map((m) => +m[1] * 100 + +m[2]));
  const ALL = from1(6).flatMap((x) => from1(12).map((y) => x * 100 + y));
  const pdone = (list) => pn(list.filter((e) => e.z));
  const upTo = async (x) => { await until(async () => Math.max(0, ...pdone(await said())) >= x, 40000); return said(); };
  await open("/"); await store("__letter", 3);
  await openReader(); await full(); await play(); l = await upTo(104);
  ok("Manga: the first reading begins at page 1", pn(l)[0] === 101, pn(l).slice(0, 3)); await shot("place-manga");
  if (!l.length) console.log(await b.evaluate("location.href + ' ' + !!document.fullscreenElement + ' ' + document.body.innerText.slice(0, 1500)"));
  k = Math.max(...pdone(await said())); await open("/"); await sleep(200);
  p = await pos(); ok("Manga: the sentence is saved with its page", p.page === 1 && p.text_page === 1 && p.text_offset > 0, p);
  await until(() => button("▶ Continue")); await sleep(1500);
  ok("Dashboard: Continue opens the reader at that page", (await b.evaluate("location.pathname")) === `/reader/${manga}`);
  await full(); await play(); l = await upTo(203); k = [k, Math.max(...pdone(l))]; n = pn(l);
  ok("Manga: goes on with the next sentence, over the page turn, none twice, none left out", n[0] === k[0] + 1 && same(n, ALL.slice(ALL.indexOf(n[0]), ALL.indexOf(n[0]) + n.length)), { heard: k[0], then: n.join() });
  await openReader(); p = await pos();
  ok("Manga: turned by the voice, the page is saved", p.page === 2 && p.text_page === 2, p);
  await full(); await play(); await until(async () => pn(await said()).length > 0); l = await said();
  ok("Manga: goes on in page 2", pn(l)[0] > 201 && pn(l)[0] <= 212, pn(l)[0]);
  // by hand to another page: from its beginning; then left at once
  await play(); await sleep(200); await b.evaluate(`document.querySelector("[data-testid=fs-stop]").click()`); await sleep(200);
  await b.evaluate("window.__said = []"); await b.evaluate(`${q("fs-next")}.click()`); await sleep(300); await play(); await until(async () => pn(await said()).length > 0);
  ok("Manga: a page chosen by hand is read from its beginning", pn(await said())[0] === 301, pn(await said())[0]);
  await b.evaluate(`document.querySelector("[data-testid=fs-stop]").click()`); await b.evaluate(`${q("fs-next")}.click()`); await sleep(60); await open("/"); await sleep(300);
  ok("Manga: turned and closed at once: the new page is saved", (await pos()).page === 4, await pos());
  // two pages: the right one was being read
  await J(`/api/userdata/${manga}/position`, "PUT", { page: 1, reader_mode: "double", direction: "rtl", client_ts: Date.now() });
  await openReader(); await full(); await play(); l = await upTo(203); k = Math.max(...pdone(l)); await open("/"); await sleep(300); p = await pos();
  ok("Two pages: the spread and the right page's sentence", p.page === 1 && p.text_page === 2 && p.reader_mode === "double" && p.direction === "rtl", p);
  await openReader(); await full(); await play(); await until(async () => pn(await said()).length > 0);
  ok("Two pages: goes on in the page that was being read", pn(await said())[0] === Math.max(...pdone(l)) + 1, { k, next: pn(await said())[0] });
  await b.evaluate(`document.querySelector("[data-testid=fs-stop]").click()`);
  await J(`/api/userdata/${manga}/position`, "PUT", { page: 2, reader_mode: "single", text_page: 2, text_offset: 90, text_check: "1-old", client_ts: Date.now() });
  await openReader(); await full(); await play(); await until(async () => pn(await said()).length > 0);
  ok("a page whose text is another one now: its beginning", pn(await said())[0] === 201, pn(await said())[0]);
  await b.evaluate(`document.querySelector("[data-testid=fs-stop]").click()`);
  // vertical: inside a tall picture
  await J(`/api/userdata/${manga}/position`, "PUT", { page: 2, reader_mode: "vertical", client_ts: Date.now() });
  await openReader(); await sleep(1400);
  const line = () => b.evaluate(`(() => { const y = innerHeight * 0.35; const g = [...document.querySelectorAll("[data-page]")].filter((x) => x.getBoundingClientRect().top <= y).at(-1); const r = g.getBoundingClientRect(); return +g.dataset.page + Math.min(0.999, (y - r.top) / r.height); })()`);
  await wheel(500, 4); n = await line(); await sleep(1000); p = await pos();
  ok("Vertical: the part of the picture is saved", p.page === Math.floor(n) && Math.abs(p.page + p.page_at - n) < 0.02, { line: n, page: p.page, at: p.page_at });
  await openReader(); if (process.env.MV_TRACE) for (let i = 0; i < 14; i++) { console.log("TRACE", i, await line(), await b.evaluate(`[...document.querySelectorAll("[data-page]")].map((e) => Math.round(e.getBoundingClientRect().height)).join() + " y=" + Math.round(scrollY)`)); await sleep(100); }
  await sleep(1600);
  ok("Vertical: opened at the same part", Math.abs((await line()) - n) < 0.03, { before: n, now: await line() }); await shot("place-vertical");
  for (const t of ["Smaller", "Larger", "Larger", "Smaller"]) { await press(`document.querySelector("[title='${t}']")`); await sleep(700); ok(`Vertical, ${t.toLowerCase()}: the same part`, Math.abs((await line()) - n) < 0.05, await line()); }
  for (const [w, h] of [[800, 700], [1280, 860]]) { await size(w, h); await sleep(900); ok(`Vertical, window ${w}×${h}: the same page, about the same part`, Math.abs((await line()) - n) < 0.06, await line()); }
  await sleep(900); ok("Vertical: and it is still what is saved", (await pos()).page === Math.floor(n), await pos());

  // ============================================================== Story Mode
  await J(`/api/story/progress/${manga}`, "POST", { manga_id: manga, chapter_id: null, current_segment: 0, current_page: 1, total_segments: 4, completed: false, last_segment_at: null });
  const page = () => b.evaluate(`+(document.body.innerText.match(/Page (\\d+) \\/ \\d+/) || [])[1]`);
  const openStory = async () => { await open(`/story/${manga}`); await until(async () => (await page()) > 0); await sleep(500); };
  const go = async () => { if (!(await said()).length) await button("▶ Play"); };
  await openStory(); await b.evaluate(`document.querySelector("button").focus()`); await go(); l = await upTo(105); k = Math.max(...pdone(await said()));
  await open("/"); await sleep(300); p = await J(`/api/story/progress/${manga}`);
  ok("Story: the sentence is saved with its page", p.current_page === 1 && p.text_offset > 0, p);
  await until(() => button("▶ Continue")); await until(async () => (await page()) > 0); await sleep(500); await go();
  l = await upTo(203); n = pn(l);
  ok("Story: Continue goes on with the next sentence and over the page", n[0] === k + 1 && n.includes(112) && n.includes(201) && new Set(n).size === n.length, { k, n: n.join() });
  await button("■ Stop"); await button("⏹"); await sleep(300); k = await page();
  await openStory(); ok("Story: that page again", (await page()) === k, k);

  // The last page, heard to its end: Continue reads it again instead of showing nothing.
  const last = (await J(`/api/story/progress/${manga}`)).total_segments, whole = pages6[last - 1];
  await J(`/api/story/progress/${manga}`, "POST", { manga_id: manga, chapter_id: null, current_segment: last - 1, current_page: last, total_segments: last, completed: false, last_segment_at: null, text_offset: whole.length, text_check: textCheck(whole), client_ts: Date.now() });
  await openStory(); await b.evaluate(`document.querySelector("button").focus()`); await go(); await until(async () => pn(await said()).length > 0);
  ok("Story: the last page, heard to its end, is read again", pn(await said())[0] === last * 100 + 1 && (await page()) === last, { last, next: pn(await said())[0] });
  await button("■ Stop"); await button("⏹");

  // =================================================================== Magic
  const sid = (await J("/api/magic/sessions", "POST", { title: "Place" })).id;
  const f = new FormData(); f.append("manifest", JSON.stringify({ text: [1, 2, 3].map((x) => from1(12).map((y) => `Leaf ${x} Sentence ${y} of the pasted chapter is here.`).join(" ")).join("\n\n") }));
  await fetch(`${web}/api/magic/sessions/${sid}/capture`, { method: "POST", body: f, headers: { Origin: web } });
  await open(`/magic-paste/${sid}`); await until(() => has("magic-play")); await sleep(500); await click("magic-play");
  l = await upTo(105); k = Math.max(...pdone(l)); await open("/magic-paste"); await sleep(300);
  p = (await J(`/api/magic/sessions/${sid}`)).progress; ok("Magic: the sentence is saved with its part", !!p?.block && p.offset > 0, p);
  await open(`/magic-paste/${sid}`); await until(() => has("magic-play")); await sleep(500); await click("magic-play"); l = await upTo(203); n = pn(l);
  ok("Magic: Resume goes on with the next sentence", n[0] === k + 1 && n.includes(201) && new Set(n).size === n.length, { k, n: n.slice(0, 20).join() });

  ok("Gemini was never asked for any of this", (await calls()) === calls0);
  ok("no error in the page", b.errors.length === 0, b.errors.slice(0, 3));
} catch (e) { ok("the suite ran to its end", false, String(e.stack ?? e)); }
b.close();
console.log(fails ? `${fails} failed` : "all place checks passed");
process.exit(fails ? 1 : 0);
