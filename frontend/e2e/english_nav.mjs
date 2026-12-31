// Real-browser regression: English narration with an AI story that has only
// page 1 saved (owner's real situation). Page 2 preparation either fails
// ("fail") or works ("ok"). Auto-advance, manual Next/Prev and the last page
// must all work. "fail" is an outage (503): since 22 Dec the app asks again by
// itself after a pause, so the pages still come in order. Fake Gemini only (no network). Args: book dataDir fail|ok [mithiLang]
import { launch, sleep } from "./cdp.mjs";
import fs from "node:fs";
const web = `http://127.0.0.1:${process.env.MV_E2E_AI_FRONTEND_PORT || 5183}`, api = `http://127.0.0.1:${process.env.MV_E2E_AI_BACKEND_PORT || 8013}`;
const [book, dataDir, failMode] = process.argv.slice(2);
const J = (u, m = "GET", body) => fetch(u, { method: m, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
for (const [k, v] of [["tts_engine", "mithi"], ["mithi_language", process.argv[5] || "en"], ["mithi_voice", "charvi"], ["narration_language", "en"]])
  await J(`${web}/api/settings/${k}`, "PUT", { key: k, value: v });
// English AI story with ONLY page 1 saved (like the owner's library).
for (const f of fs.readdirSync(`${dataDir}/story/${book}`)) if (f.startsWith("ai_narration_en")) fs.unlinkSync(`${dataDir}/story/${book}/${f}`);
await J(`${api}/__e2e/config`, "POST", { delay: 0.3 });
console.log("page1", (await J(`${api}/api/story/ai/narrate/${book}`, "POST", { lang: "en", start_page: 1, end_page: 1 })).count);
await J(`${api}/__e2e/config`, "POST", { delay: 0.3, fail_once: failMode === "fail" ? [2, 2] : [] });
await J(`${api}/api/story/progress/${book}`, "PUT", { manga_id: book, current_segment: 0, total_segments: 1, completed: false }).catch(() => 0);
const b = await launch({ port: 9341 });
let fails = 0; const ok = (name, cond, info) => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + name + " — " + info); };
await b.send("Page.navigate", { url: `${web}/` }); await sleep(1000);
await b.evaluate(`localStorage.setItem("mv-story-intro-hidden","1")`);
await b.send("Page.navigate", { url: `${web}/story/${book}` }); await sleep(3500);
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el) return "missing"; if (el.disabled) return "disabled"; el.click(); return "ok"; })()`);
const state = () => b.evaluate(`JSON.stringify({ hdr: (document.body.innerText.match(/Page [0-9]+ . [0-9]+/) || ["END?"])[0],
  btns: [...document.querySelectorAll("button")].filter((x) => /Play|Pause|Next|Prev/.test(x.innerText)).map((x) => x.innerText.trim().slice(0, 8) + (x.disabled ? "(dis)" : "")).join(","),
  banner: [...document.querySelectorAll('[data-testid="ai-preparing"],[data-testid="ai-prepare-error"],[data-testid="narration-error"]')].map((x) => x.innerText.slice(0, 70)).join(" | "),
  src: document.body.innerText.includes("AI narration") ? "ai" : "ocr" })`);
for (let i = 0; i < 10 && (await state()).includes("Page") && !(await state()).includes('"Page 1 /'); i++) { await click("◀ Prev"); await sleep(400); }
for (let i = 0; i < 20 && !(await state()).includes("▶ Play"); i++) { await click("⏹ Stop"); await sleep(400); }
console.log("start", await state());
const pg = async () => { const m = (await state()).match(/Page ([0-9]+) \//); return m ? +m[1] : "END"; };
const tl = []; const watch = async (ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { const p = await pg(); if (tl[tl.length - 1] !== p) tl.push(p); await sleep(150); } };
console.log("play", await click("▶ Play"));
const t0 = Date.now(); while (Date.now() - t0 < 75000 && (await pg()) !== 3) { const p = await pg(); if (tl[tl.length - 1] !== p) tl.push(p); await sleep(150); }
// Record the final page only if the loop has not already recorded it (it can
// change between the loop condition and the body: that is not a second visit).
const reached = await pg(); if (tl[tl.length - 1] !== reached) tl.push(reached);
ok(`[${failMode}] English narration advances by itself 1→2→3`, tl.join("→") === "1→2→3", tl.join("→"));
const n = await click("Next"); await sleep(1000); const a1 = await pg();
const p1 = await click("◀ Prev"); await sleep(1000); const a2 = await pg();
const p2 = await click("◀ Prev"); await sleep(400); const a3 = await pg();
ok(`[${failMode}] manual Next / Prev work during English narration`, a1 === 4 && a2 === 3 && a3 === 2, `Next→${a1}, Prev→${a2}, Prev→${a3}`);
tl.length = 0; tl.push(a3); await watch(25000);
ok(`[${failMode}] after manual changes: no unexpected or double jumps, last page ends the story`, tl.join("→") === "2→3→4→5→6→END", tl.join("→"));
ok(`[${failMode}] no page errors`, b.errors.length === 0, JSON.stringify(b.errors).slice(0, 300));
b.close(); process.exit(fails ? 1 : 0);
