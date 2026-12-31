// Faults found in the whole-app check of 22 Dec, each once in a real browser:
// lost place in vertical mode, invisible notifications, top-bar search, "Open"
// on a duplicate import, late backend, AI panel without a book, sliders by
// keyboard, one broken answer emptying the window.
// Args: web, reader book (6 pages), the same book's file, a second book's id.
import { launch, sleep } from "./cdp.mjs";
import { writeFileSync } from "node:fs";
const [web, book, bookFile, other] = process.argv.slice(2);
const b = await launch({ port: 9364 });
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " " + info); };
const ev = (x) => b.evaluate(x);
const J = async (m, u, d) => (await fetch(web + u, { method: m, headers: { "Content-Type": "application/json" }, body: d && JSON.stringify(d) })).json();
const waitFor = async (expr, ms = 12000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await ev(expr)) return true; } catch { /* navigating */ } await sleep(200); } return false; };
const go = async (p, ready = "document.querySelector('header')") => { await b.send("Page.navigate", { url: web + p }); await waitFor(`!!(${ready})`); await sleep(500); };
const type = (sel, proto, v) => ev(`(() => { const i = document.querySelector(${JSON.stringify(sel)}); Object.getOwnPropertyDescriptor(${proto}.prototype, "value").set.call(i, ${JSON.stringify(v)}); i.dispatchEvent(new Event(i.tagName === "SELECT" ? "change" : "input", { bubbles: true })); })()`);
const clickText = (t) => ev(`(() => { const x = [...document.querySelectorAll("button")].find((e) => e.innerText.trim().startsWith(${JSON.stringify(t)})); x?.click(); return !!x; })()`);
await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 768, deviceScaleFactor: 1, mobile: false });
await J("PUT", "/api/onboarding", { skipped: true });

// 1. Vertical mode keeps the place, and the page controls work in it.
const pos = `/api/userdata/${book}/position`;
await J("PUT", pos, { page: 4, reader_mode: "vertical", direction: "ltr", zoom: 1, client_ts: Date.now() });
const at = () => ev(`document.getElementById("reader-page-input")?.value`);
await go(`/reader/${book}`, `document.querySelector("[data-page]")`); await sleep(2500);
ok("vertical mode opens at the saved page", (await at()) === "4", `page ${await at()}`);
ok("...and does not save another one over it", (await J("GET", pos)).position?.page === 4);
await ev(`document.getElementById("reader-next").click()`); await sleep(1500);
ok("Next works in vertical mode", (await at()) === "5", `page ${await at()}`);
await type("#reader-page-input", "HTMLInputElement", "2"); await sleep(1800);
ok("a typed page number works in vertical mode", (await at()) === "2"
  && await ev(`(() => { const r = document.querySelector('[data-page="2"]').getBoundingClientRect(); return r.top < innerHeight / 2 && r.bottom > 80; })()`), `page ${await at()}`);

// 2. Search in the top bar, twice.
const search = async (t) => { await type("header input", "HTMLInputElement", t); await sleep(100); await ev(`document.querySelector("header form").requestSubmit()`); await sleep(1200);
  return JSON.parse(await ev(`JSON.stringify([...document.querySelectorAll("[data-book]")].map((x) => x.innerText.toLowerCase()))`)); };
await go("/");
const s1 = await search("e2e_reader"), s2 = await search("e2e_story");
ok("top-bar search shows only what was searched, a second time too",
  s1.length === 1 && s1[0].includes("e2e_reader") && s2.length === 1 && s2[0].includes("e2e_story"), JSON.stringify([s1.length, s2.length]));

// 3. Import: a failure is really visible; "Open" on a duplicate opens the book.
const pick = async (file) => {
  await go("/library"); await clickText("Import"); await sleep(500);
  const root = (await b.send("DOM.getDocument", {})).result.root;
  const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[role=dialog] input[type=file]" })).result;
  await b.send("DOM.setFileInputFiles", { nodeId, files: [file] }); await sleep(400);
  await ev(`document.getElementById("import-confirm").click()`);
};
const broken = bookFile.replace(/\.cbz$/, "-broken.cbz"); writeFileSync(broken, "this is not a comic archive");
await pick(broken);
ok("a failed import is notified inside the window", await waitFor(`[...document.querySelectorAll("p, div, span, strong")].some((e) => {
  if (e.children.length || e.textContent.trim() !== "Import failed" || e.closest("[role=dialog]")) return false;
  const r = e.getBoundingClientRect(); let f = e; while (f && getComputedStyle(f).position !== "fixed") f = f.parentElement;
  return !!f && r.top >= 0 && r.bottom <= innerHeight && r.right <= innerWidth; })`, 9000));
await pick(bookFile);
ok("the same file again is recognised", await waitFor(`!!document.querySelector("[data-testid=import-duplicate]")`));
await clickText("Open “"); await sleep(1500);
ok("...and Open leads to the book, not to an error page", (await ev("location.pathname")) === `/reader/${book}`, await ev("location.pathname"));

// 4. A slider moved with the keyboard is saved.
await go("/settings", `document.querySelector("input[type=range]")`); await sleep(800);
const z0 = (await J("GET", "/api/settings")).default_zoom;
await ev(`[...document.querySelectorAll("input[type=range]")].find((e) => /zoom/i.test((e.labels?.[0] ?? e.parentElement).textContent))?.focus()`);
for (const t of ["keyDown", "keyUp"]) await b.send("Input.dispatchKeyEvent", { type: t, key: "ArrowRight", code: "ArrowRight", windowsVirtualKeyCode: 39 });
await sleep(1000);
const z1 = (await J("GET", "/api/settings")).default_zoom;
ok("a slider moved with the arrow keys is saved", z1 !== z0, `${z0} -> ${z1}`);

// 5. AI Story Panel from the menu: a book can be chosen (nothing is asked here).
await go("/ai", `document.querySelector("main, textarea")`); await sleep(1500);
const picker = await ev(`!!document.querySelector("[data-testid=ai-pick] select")`);
if (picker) { await type("[data-testid=ai-pick] select", "HTMLSelectElement", other); await sleep(500); }
ok("the AI panel lets you choose a book", picker && await ev(`document.querySelector("[data-testid=ai-pick] select").value`) === other);

// 6. One broken answer never empties the window; the menu stays.
const patch = async (source) => (await b.send("Page.addScriptToEvaluateOnNewDocument", { source })).result.identifier;
const unpatch = (identifier) => b.send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
const p1 = await patch(`const f = fetch; window.fetch = (...a) => /\\/api\\/stats/.test(String(a[0]?.url || a[0]))
  ? Promise.resolve(new Response('{"totals":null,"books":null}', { headers: { "Content-Type": "application/json" } })) : f(...a);`);
const before = b.errors.length;
await go("/stats"); await sleep(1500);
ok("a broken answer leaves the menu usable", await ev(`!!document.querySelector("nav") && document.body.innerText.trim().length > 60`));
b.errors.length = before; // that error was made on purpose
await unpatch(p1);

// 7. The page opened before the backend: "offline", then online by itself.
const p2 = await patch(`window.__down = true; const f = fetch; window.fetch = (...a) => window.__down && /\\/api\\//.test(String(a[0]?.url || a[0])) ? Promise.reject(new TypeError("down")) : f(...a);`);
await go("/"); await sleep(1500);
const off = await ev(`document.querySelector("header").innerText`);
// 7a. Not answered is not "empty" and not "not configured" (29 Dec: "Your library is empty", "0 books").
const main = () => ev(`document.querySelector("main").innerText.replace(/\\s+/g, " ")`);
const nav = async (t) => { await ev(`[...document.querySelectorAll("aside button, nav button")].find((x) => x.innerText.trim() === ${JSON.stringify(t)}).click()`); await sleep(800); await waitFor(`/did not answer|could not (be )?load/i.test(document.querySelector("main").innerText)`, 9000); return main(); };
const down = {};
for (const t of ["Home", "Library", "Translation Studio", "AI Story Panel", "Reading Assistant", "Story Mode"]) down[t] = await nav(t);
const wrong = Object.entries(down).filter(([, v]) => /library is empty|shelf is waiting|\b0 books|None yet|No manga in the library|No (LLM |AI |translation )?provider (is )?configured/i.test(v) || !/did not answer|could not (be )?load/i.test(v));
ok("without an answer no page says empty or not configured, each says why", !wrong.length, JSON.stringify(wrong.map(([k, v]) => [k, v.slice(0, 160)])));
await ev("window.__down = false");
ok("...and the open page fills itself when the app answers again", await waitFor(`!/Could not load/.test(document.querySelector("main").innerText) && !!document.querySelector("main select")`, 40000), (await main()).slice(0, 120));
ok("backend started late: offline is shown, then online without a reload", /offline/i.test(off) && await waitFor(`/online/i.test(document.querySelector("header").innerText)`, 40000), JSON.stringify(off).slice(0, 80));
await unpatch(p2);

// 8. The saved place cannot be read (23 Dec: the book opened at page 1 without
//    a word, and the next page turn was saved over the real place).
await J("PUT", pos, { page: 5, reader_mode: "single", direction: "ltr", zoom: 1, client_ts: Date.now() });
const failing = (end, n) => patch(`let n = ${n}; window.__heal = () => { n = 0; }; const f = fetch; window.fetch = (...a) => String(a[0]?.url || a[0]).includes(${JSON.stringify(end)}) && (a[1]?.method || "GET") === "GET" && n-- > 0 ? Promise.resolve(new Response('{"detail":"busy"}', { status: 503 })) : f(...a);`);
const p3 = await failing("/position", 1);
await go(`/reader/${book}`, `document.getElementById("reader-page-input")`);
ok("place unreadable once: asked again, opens at the right page", (await at()) === "5", `page ${await at()}`);
await unpatch(p3);
const p4 = await failing("/position", 99); // until healed: development mode loads twice
await go(`/reader/${book}`, `[...document.querySelectorAll("button")].find((x) => x.innerText === "Try again")`);
ok("place stays unreadable: said, not opened at page 1", await ev(`document.body.innerText.includes("Your saved place could not be read") && !document.getElementById("reader-page-input")`));
await ev("window.__heal()"); await clickText("Try again"); await waitFor(`!!document.getElementById("reader-page-input")`); await sleep(1500);
ok("...Try again opens the saved page, and it is still saved", (await at()) === "5" && (await J("GET", pos)).position?.page === 5, `page ${await at()}`);
await unpatch(p4);
const p5 = await failing("/api/story/progress/", 99);
await go(`/story/${other}`, `[...document.querySelectorAll("button")].find((x) => x.innerText === "Try again")`);
ok("Story Mode does the same", await ev(`document.body.innerText.includes("Your saved place could not be read")`));
await unpatch(p5);

// 9. The very first page cannot be narrated: it stays on screen (23 Dec: only a
//    4 s notification said it).
const p6 = await patch(`const f = fetch; const json = (d) => Promise.resolve(new Response(JSON.stringify(d), { headers: { "Content-Type": "application/json" } })); window.fetch = (...a) => {
  const u = String(a[0]?.url || a[0]);
  if (u.includes("/api/story/segments") || u.includes("/segments/generate")) return json([]);
  if (u.includes("/api/story/ai/status")) return json({ available: true, configured: true, consent: true });
  if (u.includes("/api/story/ai/narrate")) return json({ available: false, segments: [], error: "empty_narration", detail: "Page 1: empty_narration — Gemini returned no narration text." });
  return f(...a); };`);
await go(`/story/${book}`, `[...document.querySelectorAll("button")].find((x) => x.innerText.includes("AI narrate story"))`);
await ev(`[...document.querySelectorAll("button")].find((x) => x.innerText.includes("AI narrate story"))?.click()`); await sleep(6000);
const said = await ev(`document.querySelector("[data-testid=ai-prepare-error]")?.innerText || ""`);
ok("a failed first page is still explained after the notification", said === "Page 1 could not be prepared: Gemini returned no narration text.", said);
await unpatch(p6);

ok("no page errors", b.errors.length === 0, JSON.stringify([...new Set(b.errors)]).slice(0, 300));
b.close(); console.log(fails ? `${fails} FAILED` : "all app shell checks passed"); process.exit(fails ? 1 : 0);
