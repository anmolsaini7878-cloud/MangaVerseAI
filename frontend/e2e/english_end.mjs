// Real-browser regression for the owner's report: English narration, Next on
// page 1 showed "End of story". Book: 8 pages, NO OCR on any page, English AI
// story with only page 1 saved. Fake Gemini only (no network).
// Args: book api mode(fail|ok)
import { launch, sleep } from "./cdp.mjs";
const web = `http://127.0.0.1:${process.env.MV_E2E_AI_FRONTEND_PORT || 5183}`;
const [book, api, mode] = process.argv.slice(2);
const TOTAL = 8;
const J = (u, m = "GET", body) => fetch(u, { method: m, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
for (const [k, v] of [["tts_engine", "mithi"], ["mithi_language", "en"], ["mithi_voice", "charvi"], ["narration_language", "en"]])
  await J(`${web}/api/settings/${k}`, "PUT", { key: k, value: v });
await J(`${api}/__e2e/config`, "POST", { delay: 0.3, refuse: mode === "fail" ? [2] : [] });
const b = await launch({ port: 9342 });
let fails = 0;
const ok = (name, cond, info) => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + `[${mode}] ` + name + " — " + info); };
await b.send("Page.navigate", { url: `${web}/` }); await sleep(1000);
await b.evaluate(`localStorage.setItem("mv-story-intro-hidden","1"); localStorage.setItem("mv-story-mode","manual")`); // manual-movement test; Auto is covered by autoadvance.mjs
await b.send("Page.navigate", { url: `${web}/story/${book}` }); await sleep(3500);
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el) return "missing"; if (el.disabled) return "disabled"; el.click(); return "ok"; })()`);
const txt = () => b.evaluate("document.body.innerText");
const pg = async () => { const t = await txt(); if (t.includes("End of story")) return "END"; const m = t.match(/Page ([0-9]+) \/ ([0-9]+)/); return m ? `${m[1]}/${m[2]}` : "?"; };
// Start from page 1
if ((await pg()) === "END") { await click("↺ Start again from page 1"); await sleep(1500); }
for (let i = 0; i < 10 && (await pg()) !== `1/${TOTAL}`; i++) { await click("◀ Prev"); await sleep(400); }
ok("story counts the whole book", (await pg()) === `1/${TOTAL}`, await pg());
if (mode === "fail") {
  // AI page 2 fails, no OCR anywhere: Next / Prev must still move through real pages.
  await sleep(2500);
  let body = ""; // page 2: its own text when that was read in time, otherwise "no text"
  const seq = [];
  for (const [label, n] of [["Next", 3], ["◀ Prev", 1], ["Next", 1]]) for (let i = 0; i < n; i++) { await click(label); await sleep(700); if (!seq.length) { const t = Date.now(); const all = (x) => ["This page has no AI narration yet", "could not be prepared", "Retry", "Read the page's own text"].every((w) => x.includes(w)); do { body = await txt(); if (all(body)) break; await sleep(100); } while (Date.now() - t < 15000); console.log(`INFO honest page and error shown ${700 + Date.now() - t} ms after Next`); if (!all(body)) console.log("INFO " + body.replace(/\s+/g, " ").slice(0, 900)); } seq.push(await pg()); }
  ok("Next / Prev move through real pages, no false End of story", seq.join(",") === "2/8,3/8,4/8,3/8,4/8", seq.join(","));
  // Owner's rule of 24 Dec: raw page text is never read unasked (before, page 2 went on with it).
  ok("page without AI narration says so, never shows its raw text unasked; Retry and the choices are there", body.includes("This page has no AI narration yet") && !/QUIET (\d+ )?PAGE 2/.test(body) && body.includes("could not be prepared") && body.includes("Read the page's own text"), "");
  for (let i = 0; i < 4; i++) { await click("Next"); await sleep(500); }
  const last = await pg();
  // 31 Dec: the end screen took the open Story tools away, with the answer somebody waited for in them.
  await click("Story tools"); await sleep(500); await click("Summary"); await sleep(300);
  await click("Next"); await sleep(1200);
  const tools = await b.evaluate(`document.querySelector('aside[aria-label="Story tools"]')?.innerText ?? ""`);
  ok("open Story tools stay, on the same tab, when the story ends", /Summarise/.test(tools), tools.slice(0, 80)); await click("✕");
  ok("End of story only after the real last page", last === "8/8" && (await pg()) === "END", `${last} → ${await pg()}`);
  await click("↺ Start again from page 1"); await sleep(1500);
  ok("Start again from page 1 still works", (await pg()) === `1/${TOTAL}`, await pg());
} else {
  // Gemini works: one Play narrates page 1 and continues by itself.
  for (let i = 0; i < 20 && !(await txt()).includes("▶ Play"); i++) { await click("⏹ Stop"); await sleep(400); }
  await click("▶ Play");
  const tl = [await pg()]; const t0 = Date.now();
  while (Date.now() - t0 < 40000 && tl.length < 4) { const p = await pg(); if (tl[tl.length - 1] !== p) tl.push(p); await sleep(150); }
  ok("English narration advances by itself through AI pages", tl.slice(0, 4).join("→") === "1/8→2/8→3/8→4/8", tl.join("→"));
  const n = await click("Next"); await sleep(1500); const a = await pg();
  const p = await click("◀ Prev"); await sleep(1500); const c = await pg();
  ok("Next / Prev during narration", a !== "END" && c !== "END" && +a.split("/")[0] === +c.split("/")[0] + 1, `Next(${n})→${a}, Prev(${p})→${c}`);
}
ok("no page errors", b.errors.length === 0, JSON.stringify(b.errors).slice(0, 300));
b.close(); process.exit(fails ? 1 : 0);
