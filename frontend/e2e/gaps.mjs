// Measure REAL playback of a few AI pages (Mithi local voice → <audio>):
// silence between consecutive audio parts and pages (vs. the intended
// storytelling pause), whether every word of each page was sent to the voice,
// whether any part was cut, repeated or overlapped.
// Args: book api lang fromPage toPage [cast:on|off]
import { launch, sleep } from "./cdp.mjs";
const web = `http://127.0.0.1:${process.env.MV_E2E_AI_FRONTEND_PORT || 5183}`;
const [book, api, lang, fromS, toS, cast = "off"] = process.argv.slice(2);
const from = +fromS, to = +toS;
const J = (u, m = "GET", body) => fetch(u, { method: m, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined }).then((r) => r.json());
for (const [k, v] of [["tts_engine", "mithi"], ["mithi_language", lang], ["mithi_voice", "charvi"], ["narration_language", lang]])
  await J(`${web}/api/settings/${k}`, "PUT", { key: k, value: v });
const ai = await J(`${api}/api/story/ai/narration/${book}?lang=${lang}`).catch(() => null);
const b = await launch({ port: 9344 });
let fails = 0;
const ok = (name, cond, info) => { if (!cond) fails++; console.log((cond ? "PASS " : "FAIL ") + `[${lang}${cast === "on" ? " cast" : ""}] ` + name + " — " + info); };
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `
  window.__aud = []; window.__synth = []; const T0 = performance.now(); window.__T0 = T0;
  const of = window.fetch;
  window.fetch = async (u, o) => { const t0 = performance.now() - T0; const r = await of(u, o);
    try { if (String(u).includes("/api/tts/mithi/synthesize") && o && o.body) { const body = JSON.parse(o.body); const j = await r.clone().json();
      window.__synth.push({ text: body.text, page: body.page_number, key: (j.audio_url || "").split("/").pop(), gen: j.generation_ms, cached: j.cached, wait: Math.round(performance.now() - T0 - t0) }); } } catch {}
    return r; };
  const op = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function () {
    const el = this; const key = (el.src || "").split("/").pop();
    if (!el.__mv) { el.__mv = true;
      el.addEventListener("playing", () => { const r = el.__rec; if (r && r.audible == null) r.audible = performance.now() - T0; });
      el.addEventListener("ended", () => { const r = el.__rec; if (r && !r.end) { r.end = performance.now() - T0; r.how = "ended"; r.dur = el.duration; } });
      el.addEventListener("pause", () => { const r = el.__rec; if (r && !r.end && !el.ended) { r.end = performance.now() - T0; r.how = "stopped"; } }); }
    if (!el.__rec || el.__rec.key !== key || el.__rec.end) { el.__rec = { key, start: performance.now() - T0, audible: null, end: null, how: null }; window.__aud.push(el.__rec); }
    return op.call(this); };
` });
await b.send("Page.navigate", { url: `${web}/` }); await sleep(800);
await b.evaluate(`localStorage.setItem("mv-story-intro-hidden","1"); localStorage.setItem("mv-story-mode","manual")`);
await b.send("Page.navigate", { url: `${web}/story/${book}` });
await b.waitFor(`/Page [0-9]+ \\/ [0-9]+/.test(document.body.innerText)`, "story page", 30000);
const click = (label) => b.evaluate(`(() => { const el = [...document.querySelectorAll("button")].find((x) => x.innerText.trim().startsWith(${JSON.stringify(label)})); if (!el) return "missing"; if (el.disabled) return "disabled"; el.click(); return "ok"; })()`);
const pg = async () => { const t = await b.evaluate("document.body.innerText"); if (t.includes("End of story")) return 1e9; const m = t.match(/Page ([0-9]+) \/ ([0-9]+)/); return m ? +m[1] : 0; };
if (cast === "on") {
  await b.evaluate(`fetch("/api/userdata/${book}/character-voices", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled: true, map: {} }) }).then((r) => r.status)`);
  await b.send("Page.reload"); await b.waitFor(`/Page [0-9]+ \/ [0-9]+/.test(document.body.innerText)`, "story page", 30000);
}
// Go to the first page (Prev/Next without playing).
for (let i = 0; i < 40 && (await pg()) > from; i++) { await click("◀ Prev"); await sleep(250); }
for (let i = 0; i < 40 && (await pg()) < from; i++) { await click("Next"); await sleep(250); }
for (let i = 0; i < 10 && !(await b.evaluate(`[...document.querySelectorAll("button")].some((x) => x.innerText.trim().startsWith("▶ Play"))`)); i++) { await click("⏹ Stop"); await sleep(300); }
await sleep(800);
await b.evaluate(`window.__aud.length = 0; window.__synth.length = 0`);
console.log("start page", await pg(), "play", await click("▶ Play"));
const t0 = Date.now();
while (Date.now() - t0 < 600000 && (await pg()) <= to) await sleep(300);
await click("⏸ Pause"); await click("⏹ Stop"); await sleep(500);
const aud = await b.evaluate(`JSON.stringify(window.__aud)`).then(JSON.parse);
const synth = await b.evaluate(`JSON.stringify(window.__synth)`).then(JSON.parse);
const metrics = await b.evaluate(`JSON.stringify((window.__mvNarrationMetrics?.() || []))`).then(JSON.parse);
const textOf = Object.fromEntries(synth.map((s) => [s.key, s]));
// Only parts of the measured pages, in play order.
const played = aud.map((a) => ({ ...a, text: textOf[a.key]?.text ?? "", page: textOf[a.key]?.page ?? 0 })).filter((a) => a.page >= from && a.page <= to);
// Silence = next part becomes audible - previous part ended.
const gaps = [];
for (let i = 1; i < played.length; i++) {
  const p = played[i - 1], c = played[i];
  if (p.end != null && c.audible != null) gaps.push({ ms: Math.round(c.audible - p.end), pageTurn: c.page !== p.page, to: `p${c.page}` });
}
const stat = (xs) => { const s = xs.slice().sort((x, y) => x - y); return s.length ? { n: s.length, median: s[Math.floor(s.length / 2)], p90: s[Math.floor(s.length * 0.9)], max: s[s.length - 1] } : { n: 0 }; };
const within = gaps.filter((g) => !g.pageTurn).map((g) => g.ms), turns = gaps.filter((g) => g.pageTurn).map((g) => g.ms);
console.log("   silence between parts (ms):", JSON.stringify(stat(within)), " page turns:", JSON.stringify(stat(turns)));
const pm = metrics.filter((m) => m.kind === "part-gap" || m.kind === "page-gap");
const unplanned = pm.map((m) => m.ms - (m.planned || 0));
console.log("   app metrics: intended pause (ms):", JSON.stringify(stat(pm.map((m) => m.planned || 0))), " unplanned wait (ms):", JSON.stringify(stat(unplanned)));
console.log("   generation per part (ms, request→response / backend generation):", played.slice(0, 6).map((a) => { const x = textOf[a.key] || {}; return `p${a.page}:${a.text.length}ch ${x.wait}/${x.gen ?? "?"}${x.cached ? "c" : ""}`; }).join(", "));
console.log("   largest silences:", gaps.slice().sort((x, y) => y.ms - x.ms).slice(0, 5).map((g) => `${g.ms}ms→${g.to}${g.pageTurn ? "(turn)" : ""}`).join(", "));
// Words: every word of each page's narration reached the voice, in order, once.
const norm = (s) => (s || "").replace(/[\s"'“”‘’«»—–\-…,.!?।॥:;()]+/g, "").toLowerCase();
const pagesText = Object.fromEntries((ai?.segments || ai || []).map((s) => [s.page_number, s.narration || s.text || ""]));
const wordIssues = [];
for (let p = from; p <= to; p++) {
  const sent = played.filter((a) => a.page === p).map((a) => a.text).join(" ");
  if (pagesText[p] && norm(sent) !== norm(pagesText[p])) wordIssues.push(`p${p}: sent ${norm(sent).length} of ${norm(pagesText[p]).length} chars`);
}
ok("every word of every page was spoken, in order, once (nothing cut, nothing repeated)", wordIssues.length === 0 && played.length > 0, wordIssues.join("; ") || `${played.length} parts on pages ${from}-${to}`);
ok("every part played to its natural end (none cut off)", played.every((a) => a.how === "ended"), played.filter((a) => a.how !== "ended").map((a) => `p${a.page}:${a.how}:${a.text.slice(0, 30)}`).join(" | ") || "all ended");
let ov = 0; for (let i = 1; i < played.length; i++) if (played[i - 1].end != null && played[i].audible != null && played[i].audible < played[i - 1].end - 30) ov++;
ok("no overlapping audio", ov === 0, `${ov} overlaps`);
console.log(`GAPS_JSON=${JSON.stringify({ lang, cast, within: stat(within), turns: stat(turns), unplanned: stat(unplanned) })}`);
b.close(); process.exit(fails ? 1 : 0);
