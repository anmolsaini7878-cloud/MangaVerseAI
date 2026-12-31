// Selected words (meaning, highlight, note) in every reader, the dictionary,
// the complete backup, and the page's own lock against outside connections
// (27 Dec). Real clicks and drags; Gemini is the local stand-in.
// node e2e/text_tools.mjs <web> <api> <manga> <debug port>
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { launch, sleep } from "./cdp.mjs";
const [web, api, manga, port] = process.argv.slice(2);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name}${info === "" ? "" : ` — ${typeof info === "string" ? info : JSON.stringify(info)}`}`); };
const J = (u, m = "GET", body) => fetch((u.startsWith("/__e2e") ? api : web) + u, { method: m, headers: { "Content-Type": "application/json" }, body: body && JSON.stringify(body) }).then((r) => r.json());
for (const k of ["narration_language", "response_language"]) await J(`/api/settings/${k}`, "PUT", { key: k, value: "en" });
await J("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
const b = await launch({ port: +port });
await b.send("Emulation.setDeviceMetricsOverride", { width: 1200, height: 900, deviceScaleFactor: 1, mobile: false });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1"); window.__csp = []; document.addEventListener("securitypolicyviolation", (e) => __csp.push(e.effectiveDirective + " " + e.blockedURI));` });
const violations = [];
const shot = async (n) => { if (process.env.MV_SHOTS) writeFileSync(join(process.env.MV_SHOTS, `${n}.png`), Buffer.from((await b.send("Page.captureScreenshot", { format: "png" })).result.data, "base64")); };
const open = async (p) => { try { violations.push(...((await b.evaluate("window.__csp")) ?? [])); } catch { /* first page */ } await b.send("Page.navigate", { url: web + p }); await sleep(1200); };
const q = (id) => `document.querySelector('[data-testid="${id}"]')`;
const text = (id) => b.evaluate(`${q(id)}?.innerText ?? ""`);
const has = (id) => b.evaluate(`!!${q(id)}`);
const click = (id) => b.evaluate(`(() => { const e = ${q(id)}; if (!e || e.disabled) return false; e.click(); return true; })()`);
const until = async (fn, ms = 15000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(80); } return false; };
const type = (id, v) => b.evaluate(`(() => { const e = ${q(id)}; const p = e.tagName === "TEXTAREA" ? HTMLTextAreaElement : HTMLInputElement; Object.getOwnPropertyDescriptor(p.prototype, "value").set.call(e, ${JSON.stringify(v)}); e.dispatchEvent(new Event("input", { bubbles: true })); })()`);
const asked = async () => (await J("/__e2e/meanings")).length;
/** Drag over these words inside the element, as a mouse does. */
const drag = async (sel, words) => {
  const r = await b.evaluate(`(async () => { const root = document.querySelector(${JSON.stringify(sel)}); const w = document.createTreeWalker(root, 4); let n;
    while ((n = w.nextNode())) { const i = n.data.indexOf(${JSON.stringify(words)}); if (i < 0) continue; n.parentElement.scrollIntoView({ block: "center", behavior: "instant" }); await new Promise((f) => setTimeout(f, 700));
      const r = document.createRange(); r.setStart(n, i); r.setEnd(n, i + ${words.length}); const c = [...r.getClientRects()]; const a = c[0], z = c.at(-1);
      return [a.left + 1, a.top + a.height / 2, z.right - 1, z.top + z.height / 2]; } return null; })()`);
  if (!r) return false;
  await b.drag(...r);
  return until(() => has("selection-tools"), 3000);
};

try {
  // ---- Books
  const bookId = (await J("/api/books/import-text", "POST", { title: "Text tools", text: "Chapter 1\n\nHe kicked the bucket at dawn.\n\nNobody in the village wept.\n\nThe third line ends it." })).book_id;
  await open(`/books/${bookId}`);
  await until(async () => (await text("book-text")).includes("kicked"));
  ok("no bar without a selection", !(await has("selection-tools")));
  const pos = await text("book-position");
  ok("Books: dragging over words shows the bar", await drag("[data-testid=book-text]", "kicked the bucket"));
  ok("selecting words does not move the reading place", (await text("book-position")) === pos, pos);
  ok("nothing is asked before the click", (await asked()) === 0);
  await click("selection-meaning");
  ok("the meaning appears with the original words", (await until(() => has("meaning-text"))) && (await text("meaning-original")) === "kicked the bucket", await text("meaning-original")); await shot("books");
  const [m] = await J("/__e2e/meanings");
  ok("one request, text only, with the lines around it", (await asked()) === 1 && m.pictures === 0 && m.prompt.includes("Nobody in the village wept."));
  ok("an unsure answer says so", (await text("meaning-uncertain")).startsWith("Not certain"), await text("meaning-uncertain"));
  const inWin = await b.evaluate(`(() => { const r = ${q("selection-tools")}.getBoundingClientRect(); return r.left >= 0 && r.top >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; })()`);
  ok("the card lies inside the window", inWin);
  await b.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
  ok("Escape closes it", await until(async () => !(await has("selection-tools"))));
  await drag("[data-testid=book-text]", "kicked the bucket"); await click("selection-meaning"); await until(() => has("meaning-text"));
  ok("asked again: the saved answer, no second request", (await asked()) === 1 && (await text("meaning")).includes("saved answer"), await text("meaning-original"));
  await click("selection-close");
  await drag("[data-testid=book-text]", "at dawn"); await click("selection-highlight");
  ok("highlight is painted", await until(() => b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] mark")].some((x) => x.textContent === "at dawn")`)));
  await drag("[data-testid=book-text]", "village"); await click("selection-note"); await until(() => has("selection-note-text"));
  await type("selection-note-text", "Which village? <b>x</b>"); await sleep(100); await click("selection-note-save");
  ok("the note is saved", await until(async () => (await text("book-notes-toggle")).includes("(2)")));
  await open(`/books/${bookId}`);
  ok("after a reload both are there", await until(async () => (await b.evaluate(`document.querySelectorAll("[data-testid=book-text] mark").length`)) === 2));
  await click("book-notes-toggle"); await until(() => has("marks-panel"));
  ok("the list shows the note as plain text", (await text("marks-panel")).includes("Which village? <b>x</b>"));
  await click("marks-bookmark");
  ok("bookmark", await until(async () => (await b.evaluate(`document.querySelectorAll("[data-testid=mark]").length`)) === 3));
  await b.evaluate(`[...document.querySelectorAll("[data-testid=mark][data-type=note] button")][0].click()`);
  ok("a note leads to its paragraph", await until(async () => (await text("book-position")).includes("paragraph 2 ") || (await text("book-position")).includes("paragraph 3 ")), await text("book-position"));
  await b.evaluate(`document.querySelector("[data-testid=mark][data-type=highlight] [aria-label=Delete]").click()`);
  ok("delete", await until(async () => (await b.evaluate(`document.querySelectorAll("[data-testid=mark]").length`)) === 2));

  // ---- Magic Copy-Paste
  await open("/magic-paste");
  await b.evaluate(`(() => { const dt = new DataTransfer(); dt.setData("text/html", ${JSON.stringify(`<h1>Chapter 1</h1>${["one", "two", "three", "four"].map((w) => `<p>The blue guard number ${w} walked slowly to the old gate of the town.</p>`).join("")}`)}); document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true })); })()`);
  await until(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname"))); await until(() => has("magic-reader")); await sleep(600);
  await shot("magic");
  ok("Magic: the bar appears", await drag("[data-testid=magic-reader]", "walked slowly"));
  await click("selection-highlight");
  ok("Magic: highlight kept", await until(async () => (await text("magic-notes-toggle")).includes("(1)")));
  await b.send("Page.reload"); await sleep(2000);
  ok("Magic: there after a reload", await until(async () => (await b.evaluate(`document.querySelectorAll("[data-testid=magic-reader] mark").length`)) >= 1 || (await text("magic-notes-toggle")).includes("(1)")));

  // ---- Reader: an area of the picture, read on this computer
  const before = await asked();
  await open(`/reader/${manga}`);
  await until(() => b.evaluate(`[...document.querySelectorAll("button")].some((x) => x.innerText.trim() === "Select area")`));
  await until(() => b.evaluate(`[...document.images].some((i) => i.naturalWidth > 600)`));
  await b.evaluate(`[...document.querySelectorAll("button")].find((x) => x.innerText.trim() === "Select area").click()`);
  await until(() => b.evaluate(`!!document.querySelector('[role=application]')`)); await sleep(500);
  const box = await b.evaluate(`(() => { const e = document.querySelector('[role=application]'); const i = [...document.images].find((x) => x.naturalWidth === 900).getBoundingClientRect(); const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height, i.left, i.top, i.width, i.height]; })()`);
  ok("Reader: the area to select is exactly the picture", box.slice(0, 4).every((v, i) => Math.abs(v - box[i + 4]) < 1.5), box.map(Math.round));
  await b.drag(box[0] + box[2] * 0.04, box[1] + box[3] * 0.03, box[0] + box[2] * 0.95, box[1] + box[3] * 0.16);
  ok("Reader: Meaning for a selected area", await until(() => has("region-meaning")));
  await click("region-meaning");
  await shot("reader");
  ok("Reader: the area's own words are explained", (await until(() => has("meaning-text"))) && /KAEL|PAGE/i.test(await text("meaning-original")), await text("meaning-original") || await text("region-words"));
  ok("Reader: one text request, no picture", (await asked()) === before + 1 && (await J("/__e2e/meanings")).at(-1).pictures === 0);

  // ---- Story: the narration text; the note arrives in the reader's list
  await J(`/api/story/ai/narrate/${manga}`, "POST", { lang: "en", start_page: 1, end_page: 1 });
  await open(`/story/${manga}`);
  const words = await (async () => { let w = null; await until(async () => (w = await b.evaluate(`(() => { const e = [...document.querySelectorAll(".mv-inset")].find((x) => /KAEL PAGE/.test(x.innerText)); if (!e) return null; e.id = "story-words"; return "KAEL PAGE"; })()`)) !== null, 20000); return w; })();
  await shot("story");
  ok("Story: the bar appears over the narration", words !== null && await drag("#story-words", words));
  await click("selection-note"); await until(() => has("selection-note-text")); await type("selection-note-text", "from the story"); await sleep(100); await click("selection-note-save");
  ok("Story: the note is with the book", await until(async () => (await J(`/api/userdata/${manga}`)).notes.some((n) => n.text === "from the story" && n.anchor_text === "KAEL PAGE")));

  // ---- Dictionary
  await open("/settings"); await until(() => has("dictionary"));
  await b.evaluate(`${q("dictionary")}.open = true`); await sleep(500);
  await type("dictionary-term", "Kael"); await type("dictionary-say", "Kayl"); await sleep(100); await click("dictionary-save");
  ok("Dictionary: added for every book", await until(async () => (await text("dictionary-list")).includes("Kael → Kayl")));
  await b.evaluate(`[...document.querySelectorAll("[data-testid=dictionary-list] button")].find((x) => x.innerText === "Edit").click()`); await sleep(150);
  await type("dictionary-term", "Kaell"); await sleep(100); await click("dictionary-save");
  ok("Dictionary: a changed word replaces the old one", await until(async () => { const l = await J("/api/pronunciations"); return l.length === 1 && l[0].term === "Kaell"; }), await J("/api/pronunciations"));

  // ---- Complete backup
  const zip = Buffer.from(await (await fetch(`${web}/api/backup/full`)).arrayBuffer());
  const f = join(mkdtempSync(join(tmpdir(), "mv-bk-")), "b.zip"), bad = f.replace("b.zip", "bad.zip");
  writeFileSync(f, zip); writeFileSync(bad, zip.subarray(0, zip.length - 500));
  const give = async (path) => { const root = (await b.send("DOM.getDocument", {})).result.root; const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=full-backup-file]" })).result; await b.send("DOM.setFileInputFiles", { nodeId, files: [path] }); };
  await give(bad);
  ok("a broken-off backup is refused", await until(async () => (await text("full-backup-error")).includes("damaged or incomplete")), await text("full-backup-error"));
  await give(f);
  ok("a complete one shows what it holds", await until(() => has("full-backup-preview")), (await text("full-backup-preview")).split("\n")[1]);
  ok("no restore without the tick", !(await click("full-backup-restore")));
  await click("full-backup-sure"); await sleep(100); await click("full-backup-restore");
  ok("it waits for the next start", await until(() => has("full-backup-pending")));
  ok("the library works on meanwhile", (await J("/api/books")).books.length >= 1);
  await b.evaluate(`[...${q("full-backup-pending")}.querySelectorAll("button")][0].click()`);
  ok("and can be called off", await until(async () => (await J("/api/backup/full/status")).pending === null));

  // ---- The page's lock
  const out = await b.evaluate(`fetch("https://example.com/x").then(() => "sent", () => "blocked")`);
  await sleep(200);
  ok("the page cannot send anything to another address", out === "blocked" && (await b.evaluate("window.__csp")).some((x) => x.includes("example.com")));
  ok("and none of the app's own work needed one", violations.length === 0, violations);
  ok("no script errors", b.errors.length === 0, b.errors.slice(0, 3));
} catch (e) { ok("the run itself", false, String(e?.stack ?? e).slice(0, 600)); }
b.close();
console.log(fails ? `${fails} FAILED` : "ALL PASSED");
process.exit(fails ? 1 : 0);
