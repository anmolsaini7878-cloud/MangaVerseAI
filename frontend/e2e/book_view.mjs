// The chosen paragraph of a book stays on the page shown (28 Dec): whatever is
// changed right after choosing it (page mode, letters, theme, window), at any
// moment, again and again. The place on the screen, the place said above the
// text and the saved place are always the same paragraph.
import { launch, sleep } from "./cdp.mjs";
import { join } from "node:path";
const [web, dir, port] = process.argv.slice(2);
const ROUNDS = Number(process.env.MV_BV_ROUNDS || 48);
let fails = 0;
const ok = (name, cond, info = "") => { if (!cond) fails++; console.log(`${cond ? "PASS" : "FAIL"} ${name}${info === "" ? "" : ` — ${typeof info === "string" ? info : JSON.stringify(info)}`}`); };
const b = await launch({ port: +port });
/** Windows with "Animation effects" on or off (1 Jan: off, a page was measured before the letters had their new size). */
const motion = (on) => b.send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-reduced-motion", value: on ? "no-preference" : "reduce" }] });
const size = (w, h) => b.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false });
await size(1280, 860);
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `localStorage.setItem("mangaverse.onboarding.done","1");` });
const until = async (fn, ms = 12000) => { const t = Date.now(); while (Date.now() - t < ms) { try { if (await fn()) return true; } catch { /* page changes */ } await sleep(40); } return false; };
const q = (id) => `document.querySelector('[data-testid="${id}"]')`;
const text = (id) => b.evaluate(`${q(id)}?.innerText ?? ""`);
const click = (id) => b.evaluate(`(() => { const e = ${q(id)}; if (!e || e.disabled) return false; e.click(); return true; })()`);
const look = (k, v) => b.evaluate(`(() => { const e = document.querySelector('[data-testid="look-${k}"] [data-value="${v}"]'); e?.click(); return !!e; })()`);
const larger = (word) => b.evaluate(`document.querySelector("[data-testid=look-size] [aria-label=${word}]").click()`);
/** Where paragraph i is: how much of it can be seen, and what the app says. */
const state = (i) => b.evaluate(`(() => { const p = (document.querySelector(".mv-book-columns") ?? ${q("book-text")}).getBoundingClientRect();
  const shown = [...document.querySelectorAll('[data-testid=book-text] [data-para="${i}"]')].flatMap((e) => [...e.getClientRects()]).some((r) => r.width > 0 && r.bottom > p.top + 4 && r.top < p.bottom - 4 && r.right > p.left + 4 && r.left < p.right - 4);
  return { shown, said: ${q("book-position")}?.innerText.match(/paragraph (\\d+)/)?.[1], page: ${q("book-page-no")}?.innerText ?? "scroll" }; })()`);
const press = async (i) => { // a real mouse click on the paragraph, where it can be seen
  const at = await b.evaluate(`(() => { const p = (document.querySelector(".mv-book-columns") ?? ${q("book-text")}).getBoundingClientRect(); for (const e of document.querySelectorAll('[data-testid=book-text] [data-para="${i}"]')) for (const r of e.getClientRects()) { const x = r.left + Math.min(r.width / 2, 60), y = r.top + Math.min(r.height / 2, 9); if (x > p.left && x < p.right && y > p.top && y < p.bottom && document.elementFromPoint(x, y)?.closest("[data-para]")?.dataset.para === "${i}" && !document.elementFromPoint(x, y).closest("a,button,img")) return [x, y]; } return null; })()`);
  if (!at) return false;
  for (const type of ["mousePressed", "mouseReleased"]) await b.send("Input.dispatchMouseEvent", { type, x: at[0], y: at[1], button: "left", clickCount: 1 });
  return true;
};

try {
  await b.send("Page.navigate", { url: `${web}/books` }); await until(() => b.evaluate(`!!${q("book-file")}`));
  const root = (await b.send("DOM.getDocument", {})).result.root;
  const { nodeId } = (await b.send("DOM.querySelector", { nodeId: root.nodeId, selector: "[data-testid=book-file]" })).result;
  await b.send("DOM.setFileInputFiles", { nodeId, files: [join(dir, "garden.epub")] });
  await until(async () => /^\/books\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname")) && (await b.evaluate(`document.querySelectorAll("[data-testid=book-text] [data-para]").length`)) > 10);
  const id = (await b.evaluate("location.pathname")).split("/").pop();
  const last = await b.evaluate(`Math.max(...[...document.querySelectorAll("[data-testid=book-text] [data-para]")].map((e) => +e.dataset.para))`);
  await click("book-look"); await until(() => b.evaluate(`!!${q("look-panel")}`));

  const waits = [0, 20, 60, 120, 200, 300, 345, 380, 450, 700];
  const changes = [
    ["one page", () => look("mode", "one")], ["larger letters", () => larger("Larger")], ["two pages", () => look("mode", "two")], ["smaller letters", () => larger("Smaller")],
    ["window smaller", () => size(1040, 700)], ["scrolling", () => look("mode", "scroll")], ["everything back", () => click("look-reset")], ["window larger", () => size(1280, 860)],
    ["one page", () => look("mode", "one")], ["serif", () => look("font", "serif")], ["narrow lines", () => look("line", "2")], ["scrolling", () => look("mode", "scroll")],
    ["one page", () => look("mode", "one")], ["everything back", () => click("look-reset")], ["sepia", () => look("theme", "sepia")],
  ];
  const lost = [];
  for (let n = 0; n < ROUNDS; n++) {
    await motion(n < ROUNDS / 2); // the second half without animations
    const i = (n * 7 + 3) % (last + 1), wait = waits[n % waits.length], [name, change] = changes[n % changes.length];
    if (n % 3 === 0 && await press(i)) { /* a real click */ } else await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="${i}"]').click()`);
    await sleep(wait);
    await change();
    const came = await until(async () => { const s = await state(i); return s.shown && s.said === String(i + 1); }, 2500);
    await sleep(500); // ... and it stays
    const s = await state(i);
    if (!came || !s.shown || s.said !== String(i + 1)) lost.push({ n, change: name, wait, want: i + 1, came, ...s, comes_back: await until(async () => (await state(i)).shown, 3000) });
  }
  await motion(true);
  ok(`the chosen paragraph stays on the page (${ROUNDS} changes)`, lost.length === 0, lost.slice(0, 6));

  // Back from another section and at once to a note, on a slow computer: a timer
  // of the way back came last and showed the top of the section again.
  await click("look-reset"); await sleep(300);
  const noNote = [], link = (t) => b.evaluate(`[...document.querySelectorAll("[data-testid=book-text] a")].find((a) => a.innerText === "${t}").click()`);
  const where = async (re) => until(async () => re.test(await text("book-position")));
  for (let n = 0; n < 12; n++) {
    await b.send("Emulation.setCPUThrottlingRate", { rate: [4, 4, 3, 6][n % 4] });
    await link("the end"); await where(/Section 3 of 3 . paragraph 2/);
    await click("book-back"); await where(/Section 1 of 3/);
    await link("1"); await until(async () => (await state(last)).shown, 2500); await sleep(500);
    const s = await state(last);
    if (!s.shown || s.said !== String(last + 1)) noNote.push({ n, want: last + 1, ...s });
    await b.send("Emulation.setCPUThrottlingRate", { rate: 1 });
    if (await click("book-back")) await sleep(300);
  }
  ok("a note right after Back stays on the page (12 times, slow computer)", noNote.length === 0, [noNote.length, ...noNote.slice(0, 3)]);

  // Next / previous paragraph in page mode: the page goes with it.
  await click("look-reset"); await look("mode", "one"); await sleep(400);
  await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="2"]').click()`); await sleep(400);
  const bad = [];
  for (const [button, from, d, times] of [["book-para-next", 2, 1, last - 2], ["book-para-prev", last, -1, last]]) for (let k = 1; k <= times; k++) {
    await click(button); const i = from + d * k;
    if (!(await until(async () => { const s = await state(i); return s.shown && s.said === String(i + 1); }, 2500))) bad.push([button, i + 1, await state(i)]);
  }
  ok("next and previous paragraph: always on the page shown", bad.length === 0, bad.slice(0, 5));

  // The saved place is that paragraph, and it is there again after a reload.
  const again = [];
  for (const [i, mode] of [[9, "one"], [17, "two"], [last, "one"], [5, "scroll"], [13, "one"]]) {
    await look("mode", mode); await sleep(200);
    await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="${i}"]').click()`); await sleep(900);
    const saved = (await (await fetch(`${web}/api/books/${id}`)).json()).progress;
    await b.send("Page.navigate", { url: `${web}/books/${id}` }); await sleep(500);
    const back = await until(async () => { const s = await state(i); return s.shown && s.said === String(i + 1); }, 8000);
    await sleep(600); const s = await state(i);
    if (saved?.paragraph !== i || !back || !s.shown) again.push([i + 1, mode, saved?.paragraph, s]);
    await click("book-look"); await until(() => b.evaluate(`!!${q("look-panel")}`));
  }
  ok("after a reload: the same paragraph on the page shown", again.length === 0, again);

  // Turned by hand, the reader's own page counts, not the paragraph chosen before.
  await look("mode", "one"); await sleep(300);
  await b.evaluate(`document.querySelector('[data-testid=book-text] [data-para="3"]').click()`); await sleep(500);
  for (let k = 0; k < 3; k++) { await click("book-page-next"); await sleep(450); }
  const turned = await text("book-page-no"); await sleep(700);
  ok("a page turned by hand stays", (await text("book-page-no")) === turned && Number((await text("book-position")).match(/paragraph (\d+)/)?.[1]) > 4, [turned, await text("book-position")]);
} catch (e) { ok("no error in the check itself", false, String(e?.stack ?? e)); }
b.close();
console.log(fails ? `${fails} book view checks failed` : "all book view checks passed");
process.exit(fails ? 1 : 0);
