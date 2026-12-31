// Long pages read aloud with the REAL local voice on a busy PC, at the listener's speed (1.1).
// 27 Dec 2026: on the owner's PC narration went silent for up to 17 s inside one page: a long
// part took longer to generate than the part before it played. Every silence is measured here
// between the end of one audio part and the start of the next, without the planned breath.
//   MV_BUSY=n  processes that keep the PC busy meanwhile (default 3)
import { spawn } from "node:child_process";
import { launch, sleep } from "./cdp.mjs";

const [web, book, api, port] = process.argv.slice(2);
const b = await launch({ port: Number(port || 9367) });
const ev = (x) => b.evaluate(x);
const waitFor = async (fn, ms) => { const t0 = Date.now(); while (Date.now() - t0 < ms) { try { if (await fn()) return true; } catch { /* not yet */ } await sleep(150); } return false; };
const put = (k, v) => fetch(`${web}/api/settings/${k}`, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ key: k, value: v }) });
let failed = false;
const ok = (n, good, more = "") => { if (!good) failed = true; console.log(`${good ? "PASS" : "FAIL"} ${n} ${more}`); };
for (const [k, v] of [["tts_engine", "mithi"], ["mithi_language", "hi"], ["mithi_voice", "satvik"], ["narration_language", "hi"], ["response_language", "hi"], ["narration_rate", 1.1]]) await put(k, v);
const paras = [
  "उसने धीरे से भारी दरवाज़ा खोला और अंदर झाँककर देखा कि उस पुराने कमरे में कोई उसका इंतज़ार कर रहा है या नहीं, क्योंकि पिछली रात की आवाज़ें अब भी उसके कानों में गूँज रही थीं।",
  "सामने की दीवार पर एक बहुत पुरानी घड़ी टंगी थी, जिसकी सुइयाँ न जाने कितने साल पहले रुक चुकी थीं, और उसके ठीक नीचे रखी मेज़ पर धूल की मोटी परत के बीच किसी की उंगलियों के ताज़ा निशान साफ़ दिखाई दे रहे थे।",
  "काएल ने गहरी साँस ली और सोचा कि अब यहाँ से वापस लौटने का कोई रास्ता नहीं बचा है, इसलिए उसने अपनी लालटेन ऊपर उठाई और उस लंबे, अँधेरे गलियारे की तरफ़ कदम बढ़ा दिए जहाँ से वह रोशनी आई थी।",
  "तभी पीछे से मीरा की घबराई हुई आवाज़ आई कि रुक जाओ, आगे का फ़र्श टूटा हुआ है और नीचे बहता पानी इतना तेज़ है कि उसमें गिरने वाला आज तक कोई भी ज़िंदा वापस नहीं लौटा।",
];
await fetch(`${api}/__e2e/config`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ delay: 0.5, fail_once: [], narration_extra: { book, paras } }) });
await fetch(`${web}/api/tts/mithi/warmup?lang=hi`, { method: "POST" });
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `window.__made = []; const of = window.fetch.bind(window);
  window.fetch = (i, o) => of(i, o).then(async (r) => { if (String(i.url ?? i).includes("mithi/synthesize") && r.ok) { const j = await r.clone().json();
    window.__made.push([Math.round(performance.now() / 100) / 10, j.page_number, j.chars, j.duration_seconds, j.generation_ms / 1000]); } return r; });` });
const busy = Array.from({ length: Number(process.env.MV_BUSY ?? 3) }, () => spawn(process.execPath, ["-e", "const t=Date.now();while(Date.now()-t<150000);"], { stdio: "ignore" }));
try {
  await b.send("Page.navigate", { url: `${web}/story/${book}` });
  await waitFor(async () => /Page \d+ \/ 6/.test(await ev("document.body.innerText")), 30000);
  const btn = (t) => `[...document.querySelectorAll("button")].find(x => (x.textContent || "").includes(${JSON.stringify(t)}) || x.title === ${JSON.stringify(t)})`;
  for (let k = 0; k < 8; k++) { await sleep(250); if (await ev(`!!${btn("Stop narration")} && !${btn("Stop narration")}.disabled`)) await ev(`${btn("Stop narration")}.click()`); }
  const m0 = await ev("window.__mvNarrationMetrics().length");
  await ev(`${btn("AI narrate story")}.click()`);
  const all = async () => JSON.parse(await ev(`JSON.stringify(window.__mvNarrationMetrics().slice(${m0}))`));
  const reached = await waitFor(async () => (await all()).filter((x) => x.kind === "page-gap").length >= 2, 140000); // two whole pages
  const m = await all();
  const gaps = m.filter((x) => x.kind === "part-gap" || x.kind === "page-gap").map((x) => x.ms - (x.planned || 0));
  const long = gaps.filter((x) => x > 1000);
  console.log(`INFO ${JSON.stringify({ gaps: gaps.length, silences_over_1s: long, silent_s: Math.round(long.reduce((a, x) => a + x, 0) / 100) / 10, longest_ms: Math.max(0, ...gaps) })}`);
  console.log(`INFO made [at, page, letters, seconds, generation] ${await ev("JSON.stringify(window.__made)")}`);
  console.log(`INFO heard ${JSON.stringify(m.map((x) => [Math.round(x.at / 100) / 10, x.kind, x.ms - (x.planned || 0)]))}`);
  ok("two long pages are read to their end", reached);
  ok("no silence over 1 s inside or between the pages", gaps.length >= 6 && long.length === 0, JSON.stringify(long));
  const said = (await (await fetch(`${api}/api/health`)).json()).status;
  ok("the server still answers", Boolean(said));
} catch (e) { ok("the suite ran to its end", false, String(e)); } finally { busy.forEach((p) => p.kill()); await b.close?.(); }
process.exit(failed ? 1 : 0);
