// The Books Reader with a real file of every format: import through the file
// button, the book's own layout, contents, search, links, page modes, look,
// marks, PDF pages, the order of narration, and nothing of a book ever run.
// node e2e/book_formats.mjs <web> <api> <folder with files> <debug port>
import { writeFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { launch, sleep } from "./cdp.mjs";
const [web, api, dir, port] = process.argv.slice(2);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name}${info === "" ? "" : ` — ${typeof info === "string" ? info : JSON.stringify(info)}`}`); };
const J = (u, m = "GET", body) => fetch(web + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
const b = await launch({ port: +port });
const size = (w, h, mobile = false) => b.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile });
await size(1280, 860);
// The browser voice, written down instead of heard: what is spoken, in order.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1"); window.__said = []; window.__csp = [];
  document.addEventListener("securitypolicyviolation", (e) => __csp.push(e.effectiveDirective + " " + e.blockedURI));
  const voices = [{ name: "Test English", lang: "en-US", localService: true, default: true, voiceURI: "t" }];
  let live = null; const synth = { speaking: false, pending: false, paused: false, onvoiceschanged: null, addEventListener() {}, removeEventListener() {}, getVoices: () => voices,
    speak(u) { __said.push(u.text); synth.speaking = true; live = u; setTimeout(() => { if (live !== u) return; u.onstart?.({}); setTimeout(() => { if (live !== u) return; live = null; synth.speaking = false; u.onend?.({}); }, window.__slow ?? 25); }, 5); },
    cancel() { const u = live; live = null; synth.speaking = false; u?.onerror?.({ error: "canceled" }); }, pause() { synth.paused = true; }, resume() { synth.paused = false; } };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  window.SpeechSynthesisUtterance = class { constructor(t) { this.text = t; this.rate = this.pitch = this.volume = 1; this.lang = ""; this.voice = null; } addEventListener(n, f) { this["on" + n] = f; } removeEventListener() {} };` });
const shot = async (n) => { if (process.env.MV_SHOTS) writeFileSync(join(process.env.MV_SHOTS, `${n}.png`), Buffer.from((await b.send("Page.captureScreenshot", { format: "png" })).result.data, "base64")); };
const violations = [];
const open = async (p) => { try { violations.push(...((await b.evaluate("window.__csp")) ?? [])); } catch { /* first page */ } await b.send("Page.navigate", { url: web + p }); await sleep(700); };
const q = (id) => `document.querySelector('[data-testid="${id}"]')`;
const text = (id) => b.evaluate(`${q(id)}?.innerText ?? ""`);
const has = (id) => b.evaluate(`!!${q(id)}`);
const click = (id) => b.evaluate(`(() => { const e = ${q(id)}; if (!e || e.disabled) return false; e.click(); return true; })()`);
const until = async (fn, ms = 12000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(60); } return false; };
const type = (id, v) => b.evaluate(`(() => { const e = ${q(id)}; Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event("input", { bubbles: true })); })()`);
const pick = (k, v) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="look-${k}"] [data-value="${v}"]'); e?.click(); return !!e; })()`);
const give = async (file) => { const root = (await b.send("DOM.getDocument", {})).result.root; const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result; await b.send("DOM.setFileInputFiles", { nodeId, files: [file] }); };
const key = async (k) => { for (const t of ["keyDown", "keyUp"]) await b.send("Input.dispatchKeyEvent", { type: t, key: k, code: k, windowsVirtualKeyCode: { ArrowRight: 39, ArrowLeft: 37, PageDown: 34, Escape: 27 }[k] ?? 0 }); await sleep(120); };
const seen = (sel) => b.evaluate(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) return false; const p = document.querySelector("[data-testid=book-text]").getBoundingClientRect(); return [...e.getClientRects()].some((r) => r.bottom > p.top && r.top < p.bottom && r.right > p.left && r.left < p.right); })()`);
const place = async (id) => (await J(`/api/books/${id}`)).progress;
const ids = {};

try {
  // ---- every format through the import button
  const words = { "garden.epub": "The gate was old", "sample.fb2": "First words", "sample.md": "Some slanted and strong words", "sample.html": "Some words & more", "sample.mobi": "Before the chapters", "huff.mobi": "Before the chapters",
    "sample.azw3": "First words of the book", "sample.pdf": "", "sample.txt": "The plain text begins", "word.doc": "This is bold", "word.docx": "This is bold", "word.odt": "This is bold", "word.rtf": "This is bold", "word.html": "This is bold" };
  for (const [name, first] of Object.entries(words)) {
    await open("/books"); await until(() => has("book-file"));
    await give(join(dir, name));
    const there = await until(async () => /^\/books\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname")) && (await b.evaluate(`document.querySelectorAll("[data-testid=book-text] p").length`)) > 0);
    ids[name] = (await b.evaluate("location.pathname")).split("/").pop();
    const t = await text("book-text");
    ok(`${name}: opens and shows its text`, there && t.replace(/\s+/g, " ").includes(first), there ? t.slice(0, 60).replace(/\s+/g, " ") : await b.evaluate(`document.querySelector("[role=alert]")?.innerText ?? location.pathname`));
    if (name.startsWith("word.d") || ["sample.fb2", "sample.azw3", "sample.md"].includes(name)) await shot(name);
  }
  const books = (await J("/api/books")).books;
  ok("every book once in the list, with its own title", books.length >= 14 && books.some((x) => x.title === "The AZW3 Sample") && books.some((x) => x.title === "The FB2 Sample" && x.author === "Test Writer"), books.map((x) => x.title));
  await open("/books"); await until(() => has("book-file")); await give(join(dir, "word.docx"));
  await until(async () => /^\/books\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname")));
  ok("the same file again: the same book", (await J("/api/books")).books.length === books.length);
  await open("/books");
  ok("covers in the list", await until(async () => (await b.evaluate(`[...document.querySelectorAll("[data-testid=book-card] img")].filter((i) => i.naturalWidth > 40).length`)) >= 4)); await shot("list");

  // ---- the look of Word files
  for (const n of ["word.docx", "word.rtf", "word.odt", "word.doc"]) {
    await open(`/books/${ids[n]}`); await until(async () => (await text("book-text")).includes("bold"));
    const f = await b.evaluate(`(() => { const r = ${q("book-text")}; return { strong: r.querySelector("strong")?.innerText, em: r.querySelector("em")?.innerText, li: [...r.querySelectorAll("li")].map((x) => x.innerText.trim()), rows: r.querySelectorAll("tr").length, img: [...r.querySelectorAll("img")].filter((i) => i.naturalWidth > 0 || !i.complete).length, h: [...r.querySelectorAll("h1,h2")].map((x) => x.innerText), link: r.querySelector("a[href]")?.href, note: r.querySelector("aside")?.innerText.trim() }; })()`);
    ok(`${n}: bold, italic, lists, table, picture, headings, link, note`, f.strong === "bold" && f.em === "italic" && f.li.length === 4 && f.rows === 3 && f.img === 1 && f.h.includes("Chapter One: Beginnings") && f.link === "https://example.org/page" && f.note === "The words of the footnote.", f);
  }

  // ---- EPUB: layout, safety, contents, links, notes
  const E = ids["garden.epub"];
  await open(`/books/${E}`); await until(async () => (await text("book-text")).includes("The gate was old"));
  const st = await b.evaluate(`(() => { const r = ${q("book-text")}; const h = r.querySelector("h2[data-title]"); return { align: h && getComputedStyle(h).textAlign, hidden: [...r.querySelectorAll("p")].find((x) => /never be hidden/.test(x.innerText))?.getBoundingClientRect().height, evil: window.__evil ?? null, frames: r.querySelectorAll("iframe,script,object,embed").length, bad: [...r.querySelectorAll("a")].filter((a) => /javascript/i.test(a.getAttribute("href") ?? "")).length, ext: [...r.querySelectorAll("a[href]")].map((a) => a.rel), missing: /A lost picture/.test(r.innerText), on: [...r.querySelectorAll("*")].some((e) => e.hasAttribute("onclick") || e.hasAttribute("onerror")) }; })()`);
  ok("EPUB: its style is used, nothing read aloud is hidden", st.align === "center" && st.hidden > 10, st);
  ok("EPUB: no script, frame, handler or javascript link; outside links are marked", st.evil === null && st.frames === 0 && st.bad === 0 && !st.on && st.ext.every((x) => x.includes("noopener")));
  ok("EPUB: a missing picture is said", st.missing);
  await shot("epub");
  await click("book-contents"); await until(() => has("book-toc"));
  ok("contents of the book, with levels", await until(async () => (await text("book-toc")).split("\n").join("|") === "One: The Gate|The Wall|Two: Many Tongues|Three: The End"), await text("book-toc"));
  await b.evaluate(`[...document.querySelectorAll("[data-testid=book-toc] button")][1].click()`);
  ok("a contents entry inside a section leads to its place", await until(async () => /paragraph 4 /.test(await text("book-position")) && await seen("#b-wall")), await text("book-position"));
  await b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] a")].find((a) => a.innerText === "the end").click()`);
  ok("a link inside the book leads to the other section", await until(async () => /Section 3 of 3 · paragraph 2/.test(await text("book-position")) && await seen("#b-end")), await text("book-position"));
  await click("book-back");
  ok("Back returns", await until(async () => /Section 1 of 3/.test(await text("book-position")) && !(await has("book-back"))), await text("book-position"));
  await b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] a")].find((a) => a.innerText === "1").click()`);
  ok("a note mark leads to its note", await until(() => seen("#b-n1")));
  await b.evaluate(`document.querySelector("[data-testid=book-text] .mv-bk img").click()`);
  ok("a picture opens large", await until(() => has("book-picture"))); await key("Escape"); ok("and closes", await until(async () => !(await has("book-picture"))));

  // ---- search
  await click("book-find"); await until(() => has("book-search"));
  await type("book-search", "end of the  GARDEN");
  ok("search over all sections, spaces and case do not matter", await until(async () => (await text("book-search-count")).startsWith("1 place")), await text("book-search-count"));
  await click("book-hit");
  ok("a result leads there and is marked", await until(async () => /Section 3 of 3 · paragraph 2/.test(await text("book-position")) && await b.evaluate(`document.querySelector("[data-testid=book-text] .mv-find")?.innerText`) === "end of the garden"), await text("book-position")); await shot("search");
  await type("book-search", "हिन्दी"); ok("search in Hindi", await until(async () => (await text("book-search-count")).startsWith("1 place")));
  await type("book-search", "日本語"); ok("search in Japanese", await until(async () => (await text("book-search-count")).startsWith("1 place")));
  await type("book-search", "zebra"); ok("nothing found is said", await until(async () => (await text("book-search-count")).includes("not in this book")));
  await b.evaluate(`document.querySelector("[data-testid=book-side] [aria-label=Close]").click()`);

  // ---- look and pages
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "‹ Prev").click()`); await sleep(300);
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "‹ Prev").click()`);
  await until(async () => /Section 1 of 3/.test(await text("book-position")));
  await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="12"]').click()`); await until(async () => /paragraph 13 /.test(await text("book-position")));
  await click("book-look"); await until(() => has("look-panel"));
  const px = () => b.evaluate(`parseFloat(getComputedStyle(document.querySelector('[data-testid=book-text] [data-para="12"]')).fontSize)`);
  const s0 = await px();
  for (let i = 0; i < 4; i++) await b.evaluate(`document.querySelector("[data-testid=look-size] [aria-label=Larger]").click()`);
  ok("text size changes and the place stays in view", await until(async () => Math.abs((await px()) / s0 - 1.4) < 0.02 && await seen('[data-para="12"]')), [s0, await px()]);
  for (const [k, v, css, want] of [["theme", "sepia", "backgroundColor", "rgb(243, 231, 207)"], ["align", "justify", "textAlign", "justify"], ["font", "serif", "fontFamily", "Georgia"], ["line", "2", "lineHeight", ""]]) {
    await pick(k, v);
    ok(`look: ${k}`, await until(async () => { const s = await b.evaluate(`getComputedStyle(${k === "theme" ? q("book-text") : `document.querySelector('[data-testid=book-text] [data-para="12"]')`})[${JSON.stringify(css)}]`); return want ? s.includes(want) : Math.abs(parseFloat(s) / (await px()) - 2) < 0.02; }));
  }
  await shot("look");
  await open(`/books/${E}`); await until(async () => (await text("book-text")).includes("The gate was old"));
  ok("after a reload: the look and the place are the same", (await until(async () => /paragraph 13 /.test(await text("book-position")) && await seen('[data-para="12"]'))) && Math.abs((await px()) / s0 - 1.4) < 0.02, await text("book-position"));
  await click("book-look"); await until(() => has("look-panel")); await click("look-reset");
  ok("one click takes everything back", await until(async () => Math.abs((await px()) - s0) < 0.1));
  for (const mode of ["one", "two"]) {
    await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="12"]').click()`); await sleep(150);
    await pick("mode", mode); await sleep(300);
    const n = () => text("book-page-no");
    ok(`${mode}: pages instead of scrolling, the place is on the page shown`, await until(async () => /Page \d+ of (?:[2-9]|\d\d)/.test(await n()) && await seen('[data-para="12"]')), await n());
    await shot(`pages-${mode}`);
    // Every paragraph is on exactly the pages that are turned through.
    await click("book-look"); await sleep(250);
    for (let i = 0; i < 20 && !(await n()).startsWith("Page 1 "); i++) await key("ArrowLeft");
    const met = new Set(); let turns = 0;
    for (; turns < 30; turns++) {
      for (const p of await b.evaluate(`(() => { const box = document.querySelector(".mv-book-columns").getBoundingClientRect(); return [...document.querySelectorAll("[data-testid=book-text] [data-para]")].filter((e) => [...e.getClientRects()].some((r) => r.left >= box.left - 2 && r.right <= box.right + 2)).map((e) => +e.dataset.para); })()`)) met.add(p);
      if (!/Section 1 of/.test(await text("book-position"))) break;
      await key("ArrowRight");
    }
    ok(`${mode}: turning pages shows every paragraph, then the next section`, met.size >= 26 && /Section 2 of 3/.test(await text("book-position")), [met.size, turns, await text("book-position")]);
    await key("ArrowLeft");
    ok(`${mode}: back from the first page: the last page of the section before`, await until(async () => { const m = /Page (\d+) of (\d+)/.exec(await n()); return /Section 1 of 3/.test(await text("book-position")) && m && m[1] === m[2]; }), await n());
    await click("book-look"); await until(() => has("look-panel"));
  }
  await pick("mode", "scroll"); await pick("view", "text");
  ok("Text only: the same paragraphs, plainly", await until(async () => (await b.evaluate(`document.querySelectorAll("[data-testid=book-text] p[data-para]").length`)) === 26 && !(await b.evaluate(`!!document.querySelector(".mv-bk")`))));
  await pick("view", "original"); await click("book-look"); await sleep(400);

  // ---- the place follows scrolling
  await b.evaluate(`${q("book-text")}.scrollTo({ top: 1e6, behavior: "instant" })`);
  ok("scrolling saves the place, without jumping", await until(async () => ((await place(E))?.paragraph ?? 0) > 13), await place(E));

  // ---- marks in the book's layout, over formatting
  await size(1280, 1100); await sleep(500);
  await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="0"]').scrollIntoView({ block: "center", behavior: "instant" })`); await sleep(700);
  const r = await b.evaluate(`(() => { const p = document.querySelector('[data-testid=book-text] [data-para="0"]'); const e = p.querySelector("em"), s = p.querySelector("strong"); const a = e.getClientRects()[0], z = s.getClientRects()[0]; return [a.left + 1, a.top + a.height / 2, z.right - 1, z.top + z.height / 2]; })()`);
  await b.drag(...r); await until(() => has("selection-highlight"), 4000); await shot("mark"); await click("selection-highlight");
  ok("a highlight across italic and bold words", await until(async () => (await b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] mark")].map((m) => m.innerText).join("")`)).includes("creaked and groaned")));
  await open(`/books/${E}`);
  ok("it is there after a reload", await until(async () => (await b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] mark")].map((m) => m.innerText).join("")`)).includes("creaked and groaned")));

  // ---- narration: titles, order, nothing twice, nothing left out
  await b.evaluate(`${q("book-chapter")}.value = "0"`);
  await open(`/books/${E}`); await until(async () => (await text("book-text")).length > 100);
  await J(`/api/books/${E}/progress`, "PUT", { chapter: 0, paragraph: 0 }); await open(`/books/${E}`); await until(async () => /paragraph 1 /.test(await text("book-position")));
  const pictures = () => b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] img")].filter((i) => i.complete && i.naturalWidth > 0).map((i) => i.src).join()`);
  await until(async () => (await pictures()).length > 0, 8000); const drawn = await pictures();
  await b.evaluate("window.__said = []"); await click("book-play");
  ok("a picture shown before Play is there while it reads", drawn.length > 0 && await until(async () => (await b.evaluate("__said.length")) > 0) && (await pictures()) === drawn, JSON.stringify([drawn, await pictures()]).slice(0, 300));
  // The test has an English voice only: at a paragraph in another script it stops and says so
  // (never leaves it out silently); the listener decides to go on.
  const refused = [];
  ok("reads to the end of the book", await until(async () => {
    if ((await b.evaluate("__said.join(' ')")).trim().endsWith("quiet garden.") && refused.length >= 4 && !(await has("book-stop"))) return true;
    const m = /stopped at paragraph (\d+).*cannot speak/s.exec(await text("book-voice-stopped"));
    if (m && !refused.includes(+m[1])) { refused.push(+m[1]); await b.evaluate(`[...document.querySelectorAll("[data-testid=book-voice-stopped] button")].find((x) => x.innerText.startsWith("Continue")).click()`); }
    return false;
  }, 60000));
  ok("a paragraph this voice cannot speak: stops there and says why", refused.join() === "1,2,3,4", refused);
  const all = []; for (let c = 0; c < 3; c++) { const x = await J(`/api/books/${E}/chapters/${c}`); all.push(x.title, ...x.paragraphs); }
  const norm = (s) => s.replace(/[\s\p{P}]+/gu, "").toLowerCase();
  const said = norm(await b.evaluate("__said.join(' ')")), want = norm(all.filter((x) => !/^(यह|日本語|这是|한국어)/.test(x)).join(" "));
  ok("spoken: every title and paragraph once, in order", said === want, said === want ? `${all.length} pieces` : [said.length, want.length, [...said].findIndex((c, i) => c !== want[i]), said.slice(0, 120)]);
  await b.evaluate("window.__slow = 1500; window.__said = []"); await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="0"]').click()`); await click("book-play");
  await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="2"]').click()`);
  ok("a click while reading: that paragraph, marked on the page", await until(() => b.evaluate(`document.querySelector("[data-testid=book-text] [data-current]")?.dataset.para === "2" && __said.at(-1).startsWith(document.querySelector('[data-para="2"]').innerText.slice(0, 12))`)), await b.evaluate("__said.at(-1)?.slice(0, 40)"));
  await shot("narration"); await click("book-stop");

  // ---- PDF pages
  const P = ids["sample.pdf"];
  await open(`/books/${P}`);
  ok("PDF: its real pages", await until(async () => (await b.evaluate(`[...document.querySelectorAll("[data-page] img")].filter((i) => i.naturalWidth >= 800).length`)) >= 1) && (await b.evaluate(`document.querySelectorAll("[data-page]").length`)) === 3);
  await until(() => b.evaluate(`document.querySelectorAll("[data-page] p[data-para] span").length > 2`));
  await until(() => b.evaluate(`!!document.querySelector('[data-page="1"] p[data-para] span')`));
  await b.evaluate(`document.querySelector('[data-page="1"] p[data-para] span').click()`);
  ok("PDF: a click on a line chooses the place, over sections", await until(async () => /Section 2 of 3/.test(await text("book-position")) && /Page 2 of 3/.test(await text("book-page-no"))), await text("book-position"));
  await b.evaluate("window.__slow = 1200; window.__said = []"); await click("book-play");
  ok("PDF: the line being read is marked on the page", await until(() => b.evaluate(`!!document.querySelector('[data-page="1"] [class*="bg-shu-500"]')`)) && await until(() => seen('[data-page="1"] [class*="bg-shu-500"]'))); await shot("pdf"); await click("book-stop");
  await click("book-find"); await until(() => has("book-search")); await type("book-search", "silver river"); await until(async () => (await text("book-search-count")).startsWith("1")); await click("book-hit");
  ok("PDF: search marks the line", await until(() => b.evaluate(`!!document.querySelector("[data-page] .mv-find")`)));
  await click("book-look"); await until(() => has("look-panel")); const w0 = await b.evaluate(`document.querySelector("[data-page]").clientWidth`);
  await b.evaluate(`document.querySelector("[data-testid=look-zoom] [aria-label=Larger]").click()`);
  ok("PDF: zoom", await until(async () => Math.abs((await b.evaluate(`document.querySelector("[data-page]").clientWidth`)) / w0 - 1.25) < 0.02));
  await b.evaluate(`document.querySelector("[data-testid=look-zoom] [aria-label=Smaller]").click()`);
  await pick("view", "text"); ok("PDF: the text view", await until(async () => (await b.evaluate(`document.querySelectorAll("[data-page]").length`)) === 0 && /silver river/.test(await text("book-text")))); await pick("view", "original");

  // ---- a phone
  await size(390, 800, true); await open(`/books/${ids["word.docx"]}`); await until(async () => (await text("book-text")).length > 100); await sleep(500); await shot("phone");
  const wide = await b.evaluate(`({ page: document.documentElement.scrollWidth, text: ${q("book-text")}.clientHeight })`);
  ok("phone: nothing wider than the screen, room to read", wide.page <= 391 && wide.text > 400, wide);
  ok("phone: the other controls are one touch away", !(await b.evaluate(`!!${q("book-notes-toggle")}.offsetParent`)) && await click("book-more") && await until(() => b.evaluate(`!!${q("book-notes-toggle")}.offsetParent`)));
  await size(1280, 860);

  // ---- files that are not books
  await open("/books"); await until(() => has("book-file"));
  const bad = join(dir, "broken.docx"); writeFileSync(bad, Buffer.from("PK\u0003\u0004 this is not a document"));
  const before = (await J("/api/books")).books.length; await give(bad);
  ok("a damaged file is refused with a reason", await until(async () => /broken\.docx: .*(damaged|incomplete)/.test(await b.evaluate(`document.querySelector("[role=alert]")?.innerText ?? ""`))), await b.evaluate(`document.querySelector("[role=alert]")?.innerText ?? ""`));
  ok("and nothing is imported", (await J("/api/books")).books.length === before);

  // ---- more files, given from outside
  for (const f of process.env.MV_BOOK_EXTRA ? readdirSync(process.env.MV_BOOK_EXTRA) : []) {
    await open("/books"); await until(() => has("book-file")); const t0 = Date.now(); await give(join(process.env.MV_BOOK_EXTRA, f));
    ok(`${f}: opens`, await until(async () => /^\/books\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname")) && (await text("book-text")).length > 20 || (await b.evaluate(`document.querySelectorAll("[data-page] img").length`)) > 0, 60000), `${Date.now() - t0} ms`);
    await sleep(700); await shot(`extra-${f}`);
  }
  violations.push(...((await b.evaluate("window.__csp")) ?? []));
  ok("no book asked for anything outside", violations.length === 0, violations.slice(0, 4));
  ok("no script errors", b.errors.length === 0, b.errors.slice(0, 3));
} catch (e) { ok("the run itself", false, String(e?.stack ?? e).slice(0, 600)); }
b.close();
console.log(fails ? `${fails} FAILED` : "ALL PASSED");
process.exit(fails ? 1 : 0);
