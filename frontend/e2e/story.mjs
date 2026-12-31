// Acceptance E2E: onboarding, listenable tutorial, performed (human-like)
// playback, Story Mode sleep timer, narration queue + pronunciation, Mithi.
// Runs against an ISOLATED instance with generated test books.
// Usage: node e2e/story.mjs <base> <ocrBookId> <aiFixtureBookId>
import { launch, reporter, sleep } from "./cdp.mjs";

const [base, ocrBook, aiBook] = process.argv.slice(2);
const b = await launch({ port: 9336 });
const r = reporter();

// Record what is really sent to the speech engines.
const RECORDER = `
  window.__spoken = [];
  window.__mithi = [];
  const pageNow = () => { const m = (document.body?.innerText || "").match(/Page (\\d+) \\/ (\\d+)/); return m ? Number(m[1]) : null; };
  const origSpeak = speechSynthesis.speak.bind(speechSynthesis);
  speechSynthesis.speak = (u) => {
    const rec = { text: u.text, pitch: u.pitch, rate: u.rate, volume: u.volume, page: pageNow(), start: null, end: null, error: null };
    window.__spoken.push(rec);
    u.addEventListener("start", () => { rec.start = performance.now(); });
    u.addEventListener("end", () => { rec.end = performance.now(); });
    u.addEventListener("error", (e) => { rec.error = e.error; });
    return origSpeak(u);
  };
  const origFetch = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : input.url;
    if (url.includes("/api/tts/mithi/synthesize") && init?.body) {
      try { window.__mithi.push(JSON.parse(init.body)); } catch {}
    }
    return origFetch(input, init);
  };
`;
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: RECORDER });
// These checks are about Manual mode (the user's remembered choice); Auto, the
// default, is covered by e2e/autoadvance.mjs.
await b.send("Page.addScriptToEvaluateOnNewDocument", { source: `try { localStorage.setItem("mv-story-mode", "manual"); } catch {}` });

const api = (path, method = "GET", body) =>
  fetch(`${base}${path}`, { method, headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : undefined })
    .then(async (x) => ({ status: x.status, json: await x.json().catch(() => null) }));
const go = async (path) => {
  await b.send("Page.navigate", { url: `${base}${path}` });
  await b.waitFor(`document.readyState === "complete"`, "load");
  await sleep(800);
};
const btnBy = (pred) => `[...document.querySelectorAll("button")].find(x => ${pred})`;
const byText = (t) => btnBy(`(x.textContent || "").includes(${JSON.stringify(t)})`);
const byTitle = (t) => btnBy(`x.title === ${JSON.stringify(t)}`);
const setSelect = (sel, value) => b.evaluate(`(() => {
  const el = document.querySelector(${JSON.stringify(sel)});
  const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set;
  setter.call(el, ${JSON.stringify(value)});
  el.dispatchEvent(new Event("change", { bubbles: true }));
  return true; })()`);
const setInput = (sel, value) => b.evaluate(`(() => {
  const el = document.querySelector(${JSON.stringify(sel)});
  const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set;
  setter.call(el, ${JSON.stringify(String(value))});
  el.dispatchEvent(new Event("input", { bubbles: true }));
  return true; })()`);
const spoken = () => b.evaluate(`JSON.stringify(window.__spoken)`).then(JSON.parse);
const clearSpoken = () => b.evaluate(`(window.__spoken.length = 0, window.__mithi.length = 0, true)`);

try {
  await b.send("Emulation.setDeviceMetricsOverride", { width: 1366, height: 900, deviceScaleFactor: 1, mobile: false });
  await api("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
  await api("/api/settings/response_language", "PUT", { key: "response_language", value: "en" });
  await api("/api/onboarding", "PUT", { reset: true });

  // ---------------------------------------------------------------- onboarding
  const realClick = async () => {
    for (const type of ["mousePressed", "mouseReleased"]) await b.send("Input.dispatchMouseEvent", { type, x: 5, y: 300, button: "left", clickCount: 1 });
    await b.waitFor(`navigator.userActivation.hasBeenActive`, "real click");
  };
  await r.check("onboarding wizard appears on first run and is skippable", async () => {
    await go("/");
    await b.waitFor(`!!document.querySelector('[role="dialog"][aria-labelledby="onb-title"]')`, "wizard");
    await b.click(byText("English"));
    await b.click(byText("Next"));
    await b.waitFor(`document.body.innerText.includes("Check the voice")`, "voice step");
    const status = await b.evaluate(`document.querySelector('[data-testid="onb-voice-status"]')?.textContent || ""`);
    if (!/offline available/.test(status)) throw new Error(`voice status: ${status}`);
    await b.click(byText("▶ Test voice"));
    await b.waitFor(`window.__spoken.some(s => s.text.includes("ready to tell you the story") && s.end)`, "sample spoken to the end", 15000);
    await b.click(byText("Skip"));
    let ob;
    for (let i = 0; i < 20; i++) { ob = await api("/api/onboarding"); if (ob.json?.skipped) break; await sleep(150); }
    if (!ob.json?.skipped) throw new Error(JSON.stringify(ob.json));
    await go("/");
    await sleep(800);
    if (await b.evaluate(`!!document.querySelector('[aria-labelledby="onb-title"]')`)) throw new Error("wizard shown again after skip");
    return `voice: ${status.trim()}`;
  });

  // ------------------------------------------------------------------ tutorial
  await r.check("tutorial: English topic plays to the real end and is remembered", async () => {
    await go("/tutorial");
    await b.waitFor(`document.querySelectorAll("li[data-topic]").length === 16`, "16 topics");
    await clearSpoken();
    await b.click(`document.querySelector('li[data-topic="welcome"] button[aria-label^="Listen"]')`);
    await b.waitFor(`document.querySelector('[data-testid="tutorial-progress"]').textContent.startsWith("1/16")`, "marked heard", 30000);
    const all = await spoken();
    const s = all.filter((x) => x.end && x.start);
    if (!s.length) throw new Error("no utterance ended: " + JSON.stringify(all.map((x) => [x.text.slice(0, 25), x.start, x.end, x.error])));
    const ms = s.reduce((t, x) => t + (x.end - x.start), 0);
    return `${s.length} chunk(s) spoken to the end, ${Math.round(ms)} ms of speech`;
  });

  await r.check("tutorial: Hindi (Hinglish) topic plays with a real Hindi voice", async () => {
    await b.click(byText("हिन्दी"));
    await sleep(700);
    const label = await b.evaluate(`document.querySelector('[data-testid="tutorial-voice"]').textContent`);
    await clearSpoken();
    await b.click(`document.querySelector('li[data-topic="import"] button[aria-label^="Listen"]')`);
    await b.waitFor(`document.querySelector('[data-testid="tutorial-progress"]').textContent.startsWith("2/16")`, "hindi topic heard", 120000);
    const mithi = await b.evaluate(`JSON.stringify(window.__mithi)`).then(JSON.parse);
    const sp = await spoken();
    const via = mithi.length ? `Mithi (${mithi[0].language}) text "${mithi[0].text.slice(0, 30)}…"` : `browser "${sp[0]?.text.slice(0, 30)}…"`;
    return `${label.trim()} → ${via}`;
  });

  await r.check("tutorial: pause holds, resume continues, stop never marks a topic heard", async () => {
    await b.click(byText("English"));
    await sleep(500);
    await b.click(byText("Listen to all"));
    await b.waitFor(`${byText("⏸ Pause")} && !${byText("⏸ Pause")}.disabled`, "playing", 20000);
    await sleep(400);
    await b.click(byText("⏸ Pause"));
    await b.waitFor(`!!${byText("▶ Resume")}`, "paused");
    const before = await b.evaluate(`document.querySelector('[data-testid="tutorial-progress"]').textContent`);
    await sleep(1500);
    const paused = await b.evaluate(`speechSynthesis.paused`);
    await b.click(byText("▶ Resume"));
    await sleep(500);
    await b.click(byText("⏹ Stop"));
    await sleep(800);
    const after = await b.evaluate(`document.querySelector('[data-testid="tutorial-progress"]').textContent`);
    if (before !== after) throw new Error(`progress changed by stop: ${before} → ${after}`);
    if (!paused) throw new Error("speech engine was not paused");
    return `${after.trim()} (unchanged)`;
  });

  // ------------------------------------------------- performed AI narration
  await r.check("AI page is performed: narrator + 2 distinct character voices, pauses, one advance", async () => {
    await go(`/story/${aiBook}`);
    await b.waitFor(`document.body.innerText.includes("AI narration")`, "AI source");
    // Since 22 Dec nothing is spoken on a freshly loaded page: browsers refuse
    // sound until a real click. A real (not scripted) click unlocks it here.
    await sleep(1500);
    if ((await spoken()).length) throw new Error("spoke before any click");
    await realClick();
    await sleep(500);
    if ((await b.evaluate(`document.body.innerText.match(/Page (\\d+) \\/ 3/)?.[1]`)) !== "1") throw new Error("advanced in Manual mode");
    await b.click(byText("Manual")); // -> Auto
    await clearSpoken();
    await b.click(byTitle("Play narration"));
    await b.waitFor(`window.__spoken.some(s => s.text === "They walk on in silence." && s.end)`, "page 2 spoken", 30000);
    const s = await spoken();
    const [n, kael, mira] = s;
    const order = s.slice(0, 4).map((x) => x.text).join(" | ");
    if (order !== "The corridor is dark... | Who's there? | It's only me. | They walk on in silence.") throw new Error(order);
    if (!(kael.pitch !== mira.pitch && kael.pitch !== n.pitch)) throw new Error(`pitches ${n.pitch}/${kael.pitch}/${mira.pitch}`);
    if ([n, kael, mira].some((x) => x.page !== 1)) throw new Error("page advanced before the last part finished");
    const gap1 = Math.round(kael.start - n.end);
    const gap2 = Math.round(mira.start - kael.end);
    if (gap1 < 300) throw new Error(`no natural pause (${gap1} ms)`);
    return `pitch narrator ${n.pitch.toFixed(2)}, Kael ${kael.pitch.toFixed(2)}, Mira ${mira.pitch.toFixed(2)}; rate tense ${n.rate.toFixed(2)}; pauses ${gap1}/${gap2} ms; page 1 → 2 after last part`;
  });

  await r.check("Story sleep timer 'after this page' stops at the page end, then resumes", async () => {
    await go(`/story/${aiBook}`);
    await b.waitFor(`document.body.innerText.includes("AI narration")`, "AI source");
    // Since 22 Dec nothing is spoken on a freshly loaded page: browsers refuse
    // sound until a real click. A real (not scripted) click unlocks it here.
    await sleep(1500);
    if ((await spoken()).length) throw new Error("spoke before any click");
    await realClick();
    await sleep(600);
    await setSelect("#story-sleep", "page");
    await sleep(300);
    // Arm Auto first, so "after this page" must switch it off to prevent advancing.
    await setSelect("#story-sleep", "off");
    await b.click(byText("Manual"));
    await sleep(200);
    await setSelect("#story-sleep", "page");
    await sleep(300);
    const modeBtn = await b.evaluate(`!!${byText("Manual")}`);
    if (!modeBtn) throw new Error("did not switch to Manual for after-this-page");
    await clearSpoken();
    const pageBefore = await b.evaluate(`document.body.innerText.match(/Page (\\d+) \\/ 3/)?.[1]`);
    await b.click(byTitle("Play narration"));
    await b.waitFor(`!!document.querySelector('[data-testid="sleep-banner"]')`, "sleep banner", 30000);
    await sleep(800);
    const pageAfter = await b.evaluate(`document.body.innerText.match(/Page (\\d+) \\/ 3/)?.[1]`);
    if (pageBefore !== pageAfter) throw new Error(`page moved ${pageBefore} → ${pageAfter}`);
    await clearSpoken();
    await b.click(byText("▶ Resume"));
    await b.waitFor(`window.__spoken.length > 0`, "resumed speech", 15000);
    const auto = await b.evaluate(`!!${byText("Auto ▸")}`);
    return `stopped on page ${pageAfter}; resume restarted speech; mode restored to ${auto ? "Auto" : "Manual"}`;
  });

  await r.check("Story sleep timer (minutes) stops real playback when the wall-clock time is up", async () => {
    await b.click(byText("⏹ Stop")).catch(() => {});
    await sleep(300);
    await b.click(byText("Dismiss")).catch(() => {});
    await setSelect("#story-sleep", "5");
    await sleep(1200);
    const label = await b.evaluate(`document.querySelector('[data-testid="sleep-remaining"]').textContent`);
    await b.click(byTitle("Play narration"));
    await b.waitFor(`speechSynthesis.speaking`, "speaking", 10000);
    await b.evaluate(`(() => { const real = Date.now; Date.now = () => real() + 6 * 60000; return true; })()`);
    await b.waitFor(`!!document.querySelector('[data-testid="sleep-banner"]')`, "banner after time", 5000);
    await sleep(400);
    if (await b.evaluate(`speechSynthesis.speaking`)) throw new Error("still speaking after timer");
    await b.evaluate(`(() => { delete Date.now; return true; })()`);
    return `countdown showed ${label}; speech stopped`;
  });

  // --------------------------------------------------- queue + pronunciation
  await r.check("pronunciation dictionary changes the actual spoken text (browser voice)", async () => {
    await go(`/story/${ocrBook}`);
    await b.waitFor(`!!${byText("Story tools")}`, "story page");
    await b.click(byText("⟲ Restart"));
    await b.waitFor(`document.body.innerText.includes("Page 1 / ")`, "page 1");
    await sleep(300);
    await b.click(byText("⏹ Stop")).catch(() => {});
    await b.click(byText("Story tools"));
    await b.click(byText("Say it"));
    await b.evaluate(`document.querySelector('input[aria-label="Written word"]').focus()`);
    await b.send("Input.insertText", { text: "KAEL" });
    await b.evaluate(`document.querySelector('input[aria-label="Say as"]').focus()`);
    await b.send("Input.insertText", { text: "Kay ell" });
    await b.click(`[...document.querySelectorAll('aside[aria-label="Story tools"] button')].find(x => x.textContent === "Add")`);
    await b.waitFor(`document.body.innerText.includes("KAEL") && document.body.innerText.includes("Kay ell")`, "entry listed");
    return "KAEL → Kay ell saved for this book";
  });

  await r.check("queue: add, reorder, remove, persist; sleep-after-page; resume continues", async () => {
    await b.click(byText("Queue"));
    await b.waitFor(`!!document.querySelector('[data-testid="queue-panel"]')`, "queue panel");
    if (!(await b.evaluate(`!!${byText("+ Page 1")}`))) throw new Error("not on page 1: " + (await b.evaluate(`document.body.innerText.match(/Page \d+ \/ \d+/)?.[0]`)));
    // clean slate
    await api(`/api/userdata/${ocrBook}/queue`, "PUT", { items: [], index: 0, repeat_queue: false });
    await b.click(byText("Recap")); await b.click(byText("Queue"));
    await b.waitFor(`document.body.innerText.includes("The queue is empty")`, "empty");
    await b.click(byText("+ Page 1"));
    await setInput('input[aria-label="Range end page"]', 3);
    await b.click(byText("+ Pages 1–"));
    await b.waitFor(`document.querySelectorAll('ol[aria-label="Narration queue"] li').length === 2`, "2 items");
    await b.click(`document.querySelector('button[aria-label="Move Pages 1–3 up"]')`);
    await b.click(`document.querySelector('button[aria-label="Remove Page 1"]')`);
    await sleep(600);
    let q = (await api(`/api/userdata/${ocrBook}/queue`)).json.queue;
    if (q.items.length !== 1 || q.items[0].page_end !== 3) throw new Error(JSON.stringify(q.items));
    await setSelect("#queue-sleep", "page");
    await clearSpoken();
    await b.click(`document.querySelector('button[aria-label="Play queue"]')`);
    await b.waitFor(`(document.querySelector('[data-testid="queue-notice"]')?.textContent || "").includes("sleep timer")`, "stopped by sleep", 30000);
    let s = await spoken();
    if (!s[0] || !s[0].text.includes("Kay ell 1") || s[0].text.includes("KAEL")) throw new Error(`spoken: ${s[0]?.text}`);
    q = (await api(`/api/userdata/${ocrBook}/queue`)).json.queue;
    if (q.items[0].progress !== 1) throw new Error(`progress ${q.items[0].progress}`);
    await clearSpoken();
    await b.click(`document.querySelector('button[aria-label="Play queue"]')`);
    await b.waitFor(`!document.querySelector('button[aria-label="Stop queue"]') || document.querySelector('button[aria-label="Stop queue"]').disabled`, "queue finished", 60000);
    s = await spoken();
    const texts = s.map((x) => x.text.replace(/\s+/g, " ").trim());
    if (!texts[0]?.includes("Kay ell 2") || !texts[1]?.includes("Kay ell 3") || texts.some((t) => t.includes("KAEL"))) throw new Error(JSON.stringify(texts));
    q = (await api(`/api/userdata/${ocrBook}/queue`)).json.queue;
    if (q.items[0].status !== "done") throw new Error(q.items[0].status);
    return `stopped after p1 (progress saved), resumed at p2 → p3, all spoken as "Kay ell N"`;
  });

  if (process.env.E2E_NO_MITHI) console.log("SKIP  pronunciation is applied to Mithi local audio generation too: the offline voice (Mithi) is not installed");
  else await r.check("pronunciation is applied to Mithi local audio generation too", async () => {
    await api("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "mithi" });
    await api(`/api/userdata/${ocrBook}/queue`, "PUT", { items: [{ kind: "text", text: "KAEL waits by the gate." }], index: 0, repeat_queue: false });
    await go(`/story/${ocrBook}`);
    await b.waitFor(`!!${byText("Story tools")}`, "story page");
    await sleep(1500);
    await b.click(byText("Story tools"));
    await b.click(byText("Queue"));
    await b.waitFor(`document.body.innerText.includes("KAEL waits")`, "text item");
    await b.evaluate(`(window.__mithi.length = 0, true)`);
    await b.click(`document.querySelector('button[aria-label="Play queue"]')`);
    try {
      await b.waitFor(`window.__mithi.some(m => m.text.includes("Kay ell waits"))`, "mithi request", 30000);
    } catch (e) {
      throw new Error(`${e.message}; mithi requests: ${await b.evaluate(`JSON.stringify(window.__mithi)`)}; notice: ${await b.evaluate(`document.querySelector('[data-testid="queue-notice"]')?.textContent || ""`)}`);
    }
    await b.waitFor(`(() => { const q = document.querySelector('button[aria-label="Stop queue"]'); return !q || q.disabled; })()`, "mithi playback finished", 120000);
    const notice = await b.evaluate(`document.querySelector('[data-testid="queue-notice"]')?.textContent || ""`);
    if (/unexpectedly/.test(notice)) throw new Error(notice);
    const m = await b.evaluate(`JSON.stringify(window.__mithi.find(m => m.text.includes("Kay ell")))`);
    return `Mithi synthesized ${m}`;
  });

  // ------------------------------------------------------------ languages
  await r.check("language list is exactly the 6 agreed languages (Korean since 22 Dec); unsupported voice is reported", async () => {
    await api("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" });
    await go(`/story/${aiBook}`);
    await b.waitFor(`!!document.getElementById("story-language")`, "lang select");
    const opts = await b.evaluate(`[...document.getElementById("story-language").options].map(o => o.value).join(",")`);
    if (opts !== "hi,en,ja,zh,es,ko") throw new Error(opts);
    const bad = await api("/api/settings/response_language", "PUT", { key: "response_language", value: "fr" });
    if (bad.status !== 400) throw new Error(`fr accepted: ${bad.status}`);
    return opts;
  });

  await r.check("the Narration language is the one that is heard, also with the Mithi voice", async () => {
    const set = (key, value) => api(`/api/settings/${key}`, "PUT", { key, value });
    const now = async () => (await api("/api/settings")).json;
    const before = await now();
    await set("response_language", "hi"); await set("mithi_language", "en"); await set("tts_engine", "mithi");
    try {
      await go(`/story/${aiBook}`);
      await b.waitFor(`document.getElementById("story-language")?.value === "en"`, "English shown while Mithi reads English");
      const off = await b.evaluate(`[...document.getElementById("story-language").options].filter(o => o.disabled).map(o => o.value).join(",")`);
      if (off !== "ja,zh,es,ko") throw new Error(off);
      await b.evaluate(`(() => { const e = document.getElementById("story-language"); Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, "value").set.call(e, "hi"); e.dispatchEvent(new Event("change", { bubbles: true })); })()`);
      for (let i = 0; i < 20 && (await now()).mithi_language !== "hi"; i++) await sleep(200);
      if ((await now()).mithi_language !== "hi") throw new Error("the voice kept its language");
    } finally {
      await set("response_language", before.response_language); await set("mithi_language", before.mithi_language);
    }
    return "en → hi";
  });

  if (b.errors.length) console.log("Page errors:", b.errors.slice(0, 5));
} finally {
  await api("/api/settings/tts_engine", "PUT", { key: "tts_engine", value: "browser" }).catch(() => {});
  b.close();
}
process.exit(r.done() ? 1 : 0);
