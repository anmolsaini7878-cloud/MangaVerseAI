// Measurement (not a pass/fail test): Magic Copy-Paste preparation and
// narration timing on an identical local fixture, against the FAKE Gemini
// backend (every answer takes CONFIG delay; no network, no quota).
// Usage: node bench_magic.mjs <web> <api>   (run by e2e_run_all.py with MV_E2E_ONLY_BENCH_MAGIC=1)
import { launch, sleep } from "./cdp.mjs";
const [web, api] = process.argv.slice(2);
const DELAY = 1.0, SPEAK = 1500, PAGES = 6;
const b = await launch({ port: 9364 });
const click = (sel) => b.evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (!el || el.disabled) return false; el.click(); return true; })()`);
const waitFor = async (fn, ms = 60000) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* */ } await sleep(200); } return false; };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
await put("tts_engine", "browser"); await put("narration_language", "hi"); await put("response_language", "hi");
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: DELAY, fail_once: [] }) });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__spokenAt = [];
  speechSynthesis.speak = (u) => { window.__spokenAt.push([Date.now(), u.text]); setTimeout(() => { u.onstart && u.onstart(); u.onend && u.onend(new Event("end")); }, ${SPEAK}); };` });
await b.send("Page.navigate", { url: `${web}/magic-paste` }); await sleep(2500);
await b.evaluate(`(async () => {
  const dt = new DataTransfer(); let html = '<h2>Bench chapter</h2><p>The night was quiet in the old town.</p>';
  for (let i = 1; i <= ${PAGES}; i++) {
    const c = document.createElement("canvas"); c.width = 700; c.height = 1000;
    const g = c.getContext("2d"); g.fillStyle = "#fff"; g.fillRect(0, 0, 700, 1000); g.fillStyle = "#000";
    g.font = "bold 72px sans-serif"; g.fillText("SCENE " + i, 60, 260);
    dt.items.add(new File([await new Promise((r) => c.toBlob(r, "image/png"))], "s" + i + ".png", { type: "image/png" }));
    html += '<img src="https://example.invalid/s' + i + '.png">' + (i % 2 ? '<p>“Line number ' + i + ',” she said.</p>' : "");
  }
  dt.setData("text/html", html);
  document.body.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true }));
})()`);
await waitFor(async () => /^\/magic-paste\/[0-9a-f]{32}$/.test(await b.evaluate("location.pathname")));
await waitFor(async () => (await b.evaluate(`document.querySelector("[data-testid=magic-ai]")?.dataset.aiStatus ?? ""`)) === "available");
await sleep(400); if (!(await b.evaluate(`document.querySelector("[data-testid=magic-ai]").checked`))) await click("[data-testid=magic-ai]"); await sleep(400);
const calls = async () => (await (await fetch(`${api}/__e2e/gemini-calls`)).json());
// Real browser voices only (never faked). Headless Chrome publishes them
// asynchronously and, on a busy PC, sometimes late: wait until a Hindi voice is
// listed, else report that the measurement could not be taken.
const hindiVoice = await waitFor(async () => b.evaluate(`speechSynthesis.getVoices().some((v) => /^hi/i.test(v.lang))`), 60000);
let failed = 0;
const run = async (label) => {
  const c0 = (await calls()).length;
  await b.evaluate("window.__spokenAt = []");
  if (!hindiVoice) { failed++; console.log(`FAIL ${label}: no Hindi voice was published by this headless browser within 60 s - nothing could be measured`); return; }
  let t0 = Date.now();
  const played = await waitFor(async () => { t0 = Date.now(); return click("[data-testid=magic-play]"); }, 30000);
  if (!played) { failed++; console.log(`FAIL ${label}: the Play button could not be pressed within 30 s`); return; }
  await waitFor(async () => (await b.evaluate("window.__spokenAt.map(x => x[1]).join(' ')")).includes(`Page ${PAGES}.`), 120000);
  await sleep(SPEAK + 300);
  const at = await b.evaluate("window.__spokenAt");
  const cs = (await calls()).slice(c0);
  const pics = cs.filter((x) => x.page !== undefined).length, tr = cs.filter((x) => x.page === undefined).length;
  const gaps = at.slice(1).map(([t], i) => t - (at[i][0] + SPEAK));
  const out = {
    label, first_speech_ms: at[0] ? at[0][0] - t0 : null, done_ms: at.length ? at[at.length - 1][0] + SPEAK - t0 : null,
    spoken_parts: at.length, pages: PAGES, picture_requests: pics, other_requests: tr,
    requests_per_page: +((pics + tr) / PAGES).toFixed(2),
    gap_ms_median: gaps.sort((a, b) => a - b)[Math.floor(gaps.length / 2)] ?? null, gap_ms_max: gaps.length ? Math.max(...gaps) : null,
    waiting_ms_total: gaps.reduce((a, g) => a + Math.max(0, g), 0),
  };
  if (at.length) console.log("PASS measured " + JSON.stringify(out));
  else { failed++; console.log("FAIL measured (nothing was spoken) " + JSON.stringify(out)); }
  if (!at.length) console.log("FAIL debug " + JSON.stringify(await b.evaluate(`({ reader: document.querySelector("[data-testid=magic-reader]")?.innerText.slice(0, 700), body: document.body.innerText.slice(0, 400), ai: document.querySelector("[data-testid=magic-ai]")?.checked })`)));
};
await run("first reading (nothing saved yet)");
await click("[data-testid=magic-stop]"); await sleep(500);
await b.evaluate(`(() => { const u = document.querySelector("[data-unit]"); u.parentElement.dispatchEvent(new MouseEvent("dblclick", { bubbles: true })); })()`);
await sleep(500);
await run("second reading (saved answers)");
await b.close();
if (failed) process.exitCode = 1;
process.exit(0);
