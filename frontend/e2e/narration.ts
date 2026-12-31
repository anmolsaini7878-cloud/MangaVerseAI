// Real-browser narration checks (run by e2e/run-narration-e2e.mjs).
// Exercises the production narrator classes against a running backend:
// real WAV generation, real <audio> playback to the `ended` event, pause,
// resume, interruption, an error path, speed/volume, and the Story Mode
// auto-advance rule. Results are exposed on window.__e2e.
import { MithiNarrator, mithiParts } from "../src/narration/MithiNarrator";
import { markPlayRequested, narrationMetrics } from "../src/narration/metrics";
import { SpeechSynthesisNarrator } from "../src/narration/SpeechSynthesisNarrator";
import { howItEnded, isRead, type FlowState } from "../src/lib/narrationFlow";

type Result = { name: string; ok: boolean; detail: string };
const results: Result[] = [];
const log = (r: Result) => {
  results.push(r);
  document.getElementById("log")!.textContent = results.map((x) => `${x.ok ? "PASS" : "FAIL"} ${x.name}: ${x.detail}`).join("\n");
};
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));
// Bounded wait so one stuck case reports a failure instead of hanging.
async function waitFor(cond: () => boolean, what: string, ms = 60000) {
  const t0 = performance.now();
  while (!cond()) {
    if (performance.now() - t0 > ms) throw new Error(`timeout waiting for ${what}`);
    await sleep(50);
  }
}
function step(name: string) {
  document.getElementById("log")!.textContent += `
… ${name}`;
}

function narrator() {
  const states: FlowState[] = [];
  const errors: string[] = [];
  const n = new MithiNarrator({
    lang: "en",
    voice: "satvik",
    onStateChange: (s) => states.push(s),
    onError: (e) => errors.push(e),
  });
  return { n, states, errors };
}

async function run() {
  step("1 full playback");
  // 1. Full playback to natural completion → final state idle → Story advances.
  {
    const { n, states, errors } = narrator();
    const t0 = performance.now();
    await n.speak("The rain kept falling on the old bridge.");
    const ms = Math.round(performance.now() - t0);
    const sawPlaying = states.includes("playing");
    const last = states[states.length - 1];
    const advances = isRead(howItEnded({ speakable: true, current: true, state: states[states.length - 1], error: errors[0] ?? null })) ? 1 : 0;
    log({
      name: "mithi plays to the end",
      ok: sawPlaying && last === "idle" && errors.length === 0 && advances === 1,
      detail: `states=${states.join(">")} advances=${advances} ${ms}ms errors=${errors.join("|")}`,
    });
  }

  step("2 pause/resume");
  // 2. Pause really pauses the audio clock; resume continues; still finishes.
  {
    const { n, states } = narrator();
    const done = n.speak("She opened the door slowly and looked into the dark hall beyond.");
    await waitFor(() => states.includes("playing"), "playing");
    await sleep(400);
    n.pause();
    const audio = (n as unknown as { audio: HTMLAudioElement }).audio;
    const tPause = audio.currentTime;
    await sleep(700);
    const stillPaused = audio.paused && Math.abs(audio.currentTime - tPause) < 0.05;
    n.resume();
    await done;
    log({
      name: "mithi pause/resume",
      ok: stillPaused && states[states.length - 1] === "idle" && tPause > 0,
      detail: `pausedAt=${tPause.toFixed(2)}s frozen=${stillPaused} final=${states[states.length - 1]}`,
    });
  }

  step("3 interruption");
  // 3. Interruption: stop mid-playback → audio halts, no auto-advance.
  {
    const { n, states } = narrator();
    const done = n.speak("He ran across the rooftops while the city lights flickered below him.");
    await waitFor(() => states.includes("playing"), "playing");
    await sleep(300);
    const audio = (n as unknown as { audio: HTMLAudioElement }).audio;
    n.stop();
    await done;
    const advances = isRead(howItEnded({ speakable: true, current: true, state: states[states.length - 1], error: null })) ? 1 : 0;
    log({
      name: "mithi interruption",
      ok: audio.paused && states[states.length - 1] === "stopped" && advances === 0,
      detail: `states=${states.join(">")} advances=${advances}`,
    });
  }

  step("4 superseded");
  // 4. Interruption by a new speak(): only the second text completes.
  {
    const { n, states } = narrator();
    const first = n.speak("First line that will be cut off before it ends properly.");
    await waitFor(() => states.includes("playing"), "playing");
    await sleep(200);
    const second = n.speak("Second line.");
    await Promise.all([first, second]);
    log({
      name: "mithi superseded by new speech",
      ok: states[states.length - 1] === "idle",
      detail: `states=${states.join(">")}`,
    });
  }

  step("5 error path");
  // 5. Error path: invalid voice → error reported, state stopped, no advance.
  {
    const states: FlowState[] = [];
    const errors: string[] = [];
    const n = new MithiNarrator({ lang: "en", voice: "no-such-voice", onStateChange: (s) => states.push(s), onError: (e) => errors.push(e) });
    await n.speak("This must fail honestly.");
    const advances = isRead(howItEnded({ speakable: true, current: true, state: states[states.length - 1], error: errors[0] ?? null }));
    log({
      name: "mithi error never skips",
      ok: errors.length === 1 && states[states.length - 1] === "stopped" && !advances,
      detail: `states=${states.join(">")} error=${(errors[0] ?? "").slice(0, 80)}`,
    });
  }

  step("6 speed/volume");
  // 6. Speed + volume are applied to the real audio element, pitch preserved.
  {
    const { n, states } = narrator();
    n.setRate(1.5);
    n.setVolume(0.4);
    const done = n.speak("Faster and quieter now.");
    await waitFor(() => states.includes("playing"), "playing");
    const audio = (n as unknown as { audio: HTMLAudioElement & { preservesPitch?: boolean } }).audio;
    const ok = audio.playbackRate === 1.5 && Math.abs(audio.volume - 0.4) < 1e-6 && audio.preservesPitch === true;
    const detail = `rate=${audio.playbackRate} volume=${audio.volume} preservesPitch=${audio.preservesPitch}`;
    await done;
    log({ name: "mithi speed/volume", ok, detail });
  }

  // ===================== streaming / recovery (2026-12-07) =====================
  const HI_LONG =
    "रात गहरी थी और हवा ठंडी चल रही थी। काएल ने पुराने पुल पर धीरे से कदम रखा। उसके हाथ में एक छोटी लालटेन थी, जिसकी रोशनी हवा में काँप रही थी। " +
    "अचानक दूर से किसी के कदमों की आवाज़ आई। उसने साँस रोक ली और अँधेरे में ध्यान से देखने लगा। फिर एक धीमी आवाज़ आई, रुको, मैं तुम्हारा दुश्मन नहीं हूँ। " +
    "काएल ने लालटेन ऊपर उठाई और देखा कि सामने मीरा खड़ी थी।";
  const EN_LONG =
    "The night was deep and the wind was cold. Kael stepped slowly onto the old bridge. In his hand was a small lantern whose light trembled in the wind. " +
    "Suddenly, footsteps sounded from far away. He held his breath and stared into the dark. Then a quiet voice said, wait, I am not your enemy. " +
    "Kael raised the lantern and saw Mira standing in front of him.";
  const HINGLISH =
    "Kael ने धीरे से कहा, we leave at dawn. Mira ने सिर हिलाया और बोली, ठीक है, लेकिन पहले Shadowblade को ढूँढना होगा। " +
    "उन्होंने पुराना map खोला और जंगल का रास्ता देखा। दूर पहाड़ों के पीछे सूरज डूब रहा था, और हवा में बारिश की खुशबू थी।";

  // Count how many <audio> elements are audible at the same time.
  const playingNow = new Set<HTMLMediaElement>();
  let maxConcurrent = 0;
  const origPlay = HTMLMediaElement.prototype.play;
  HTMLMediaElement.prototype.play = function (this: HTMLMediaElement) {
    const el = this;
    if (!(el as unknown as { __tracked?: boolean }).__tracked) {
      (el as unknown as { __tracked?: boolean }).__tracked = true;
      el.addEventListener("playing", () => { playingNow.add(el); maxConcurrent = Math.max(maxConcurrent, playingNow.size); });
      for (const ev of ["pause", "ended", "emptied", "error"]) el.addEventListener(ev, () => playingNow.delete(el));
    }
    return origPlay.call(this);
  };

  async function wholeTextMs(text: string, lang: string, voice: string) {
    const t0 = performance.now();
    const r = await fetch("/api/tts/mithi/synthesize", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, language: lang, voice, force: true }),
    });
    if (!r.ok) throw new Error(`whole-text synth ${r.status}`);
    return Math.round(performance.now() - t0);
  }

  async function streamCheck(name: string, lang: "hi" | "en", voice: string, text: string) {
    const states: FlowState[] = [];
    const errors: string[] = [];
    const n = new MithiNarrator({ lang, voice, onStateChange: (s) => states.push(s), onError: (e) => errors.push(e) });
    const parts = mithiParts(text, { rtf: MithiNarrator.rtf }).length;
    const before = narrationMetrics().length;
    maxConcurrent = 0;
    markPlayRequested("mithi");
    const t0 = performance.now();
    await n.speak(text);
    const totalMs = Math.round(performance.now() - t0);
    const m = narrationMetrics().slice(before);
    const first = m.find((x) => x.kind === "first-audio")?.ms ?? -1;
    const joins = m.filter((x) => x.kind === "part-gap");
    const gaps = joins.map((x) => x.ms);
    const unplanned = joins.map((x) => Math.max(0, x.ms - (x.planned ?? 0)));
    const whole = await wholeTextMs(text, lang, voice);
    const maxUnplanned = unplanned.length ? Math.max(...unplanned) : 0;
    const ok = errors.length === 0 && states[states.length - 1] === "idle" && parts >= 2 &&
      gaps.length === parts - 1 && first > 0 && first < whole && maxUnplanned < 250 && maxConcurrent === 1;
    log({
      name,
      ok,
      detail: `parts=${parts} first-audio=${first}ms (old whole-text generation=${whole}ms) joins=[${joins.map((j) => `${j.ms}/${j.planned}`).join(",")}]ms (heard/natural pause) unplanned max=${maxUnplanned}ms total=${totalMs}ms concurrent=${maxConcurrent} errors=${errors.join("|")}`,
    });
  }

  step("8 mithi streaming hi");
  await streamCheck("mithi streams Hindi: first part plays before the page is generated, no gaps", "hi", "charvi", HI_LONG);
  step("9 mithi streaming en");
  await streamCheck("mithi streams English: first part plays before the page is generated, no gaps", "en", "satvik", EN_LONG);
  step("10 mithi streaming hinglish");
  await streamCheck("mithi streams mixed Hindi-English (Hinglish)", "hi", "charvi", HINGLISH);

  step("11 pause while generating");
  {
    const states: FlowState[] = [];
    const errors: string[] = [];
    const n = new MithiNarrator({ lang: "en", voice: "satvik", onStateChange: (s) => states.push(s), onError: (e) => errors.push(e) });
    const done = n.speak("A brand new sentence that is paused before it can start playing. It continues after resume.");
    await sleep(30);
    n.pause(); // still generating
    await sleep(2500);
    const silent = playingNow.size === 0 && states[states.length - 1] === "paused";
    n.resume();
    await done;
    log({
      name: "mithi pause during generation stays silent, resume plays to the end",
      ok: silent && states[states.length - 1] === "idle" && errors.length === 0,
      detail: `silentWhilePaused=${silent} states=${states.join(">")}`,
    });
  }

  step("12 next page prefetch");
  {
    const n = new MithiNarrator({ lang: "en", voice: "satvik" });
    const pageB = "Page two begins. Mira lowers her hood and smiles at him.";
    const pageC = "Page three begins. The river below them roars in the darkness.";
    const done = n.speak("Page one is playing now. Meanwhile the next page is prepared.");
    n.prefetch([{ text: pageB, mangaId: null, pageNumber: null }]);
    await done;
    await sleep(2500); // let the background preparation finish
    const before = narrationMetrics().length;
    markPlayRequested("mithi");
    await n.speak(pageB);
    const fb = narrationMetrics().slice(before).find((x) => x.kind === "first-audio")?.ms ?? -1;
    const before2 = narrationMetrics().length;
    markPlayRequested("mithi");
    await n.speak(pageC);
    const fc = narrationMetrics().slice(before2).find((x) => x.kind === "first-audio")?.ms ?? -1;
    log({
      name: "mithi prefetch makes the next page start without a generation wait",
      ok: fb >= 0 && fc > 0 && fb < fc && fb < 400,
      detail: `prefetched page first-audio=${fb}ms, not-prefetched page=${fc}ms`,
    });
  }

  step("13 stop and restart");
  {
    const states: FlowState[] = [];
    const errors: string[] = [];
    const n = new MithiNarrator({ lang: "en", voice: "satvik", onStateChange: (s) => states.push(s), onError: (e) => errors.push(e) });
    maxConcurrent = 0;
    void n.speak(EN_LONG);
    await waitFor(() => states.includes("playing"), "playing");
    await sleep(400);
    n.stop();
    await sleep(300);
    const stoppedSilent = playingNow.size === 0 && states[states.length - 1] === "stopped";
    states.length = 0;
    await n.speak(EN_LONG);
    log({
      name: "mithi stop is silent at once; restart plays the page again to the end, never overlapping",
      ok: stoppedSilent && states[states.length - 1] === "idle" && errors.length === 0 && maxConcurrent === 1,
      detail: `stoppedSilent=${stoppedSilent} restart=${states.join(">")} maxConcurrent=${maxConcurrent}`,
    });
  }

  // ---- browser engine: real Chrome speech, with failures injected as the
  // real SpeechSynthesisErrorEvent the engine fires ----
  const synth = window.speechSynthesis;
  const realSpeak = synth.speak.bind(synth);
  const realGetVoices = synth.getVoices.bind(synth);
  const attempts: string[] = [];
  function inject(plan: (text: string, i: number) => "real" | "fail" | "hang") {
    let i = 0;
    attempts.length = 0;
    synth.speak = (u: SpeechSynthesisUtterance) => {
      attempts.push(u.text);
      const mode = plan(u.text, i++);
      if (mode === "real") return realSpeak(u);
      if (mode === "fail") {
        setTimeout(() => u.onerror?.call(u, new SpeechSynthesisErrorEvent("error", { utterance: u, error: "synthesis-failed" })), 30);
      }
      // "hang": the engine never starts (no event at all)
    };
  }
  function restore() {
    synth.speak = realSpeak;
    synth.getVoices = realGetVoices;
  }
  function browserNarrator() {
    const states: FlowState[] = [];
    const errors: string[] = [];
    const notices: string[] = [];
    const n = new SpeechSynthesisNarrator({
      onStateChange: (s) => states.push(s), onError: (e) => errors.push(e), onNotice: (m) => notices.push(m),
    });
    n.setLang("en");
    return { n, states, errors, notices };
  }
  const voicesReady = realGetVoices().length > 0 || (await new Promise((r) => { synth.addEventListener("voiceschanged", () => r(true), { once: true }); setTimeout(() => r(false), 5000); }));

  step("14 synthesis-failed once");
  if (!voicesReady) log({ name: "browser recovery checks", ok: false, detail: "no browser voices in this Chrome" });
  else {
    {
      const { n, states, errors, notices } = browserNarrator();
      inject((_t, i) => (i === 0 ? "fail" : "real"));
      await n.speak("The lantern flickered. Kael kept walking.");
      restore();
      log({
        name: "browser: synthesis-failed once → same sentence retried, page finishes (nothing skipped)",
        ok: states[states.length - 1] === "idle" && errors.length === 0 && attempts[0] === attempts[1],
        detail: `attempts=${JSON.stringify(attempts)} notices=${notices.length} final=${states[states.length - 1]}`,
      });
    }
    step("15 synthesis-failed twice");
    {
      const { n, states, errors, notices } = browserNarrator();
      inject((_t, i) => (i < 2 ? "fail" : "real"));
      await n.speak("Mira raised her hand.");
      restore();
      log({
        name: "browser: voice keeps failing → switches to another voice for the same language and says so",
        ok: states[states.length - 1] === "idle" && errors.length === 0 && notices.length === 1 && /continuing with/.test(notices[0]),
        detail: `notice=${notices[0] ?? "none"}`,
      });
    }
    step("16 synthesis-failed always");
    {
      const { n, states, errors } = browserNarrator();
      inject(() => "fail");
      const t0 = performance.now();
      let rejected = false;
      try { await n.speak("This can never be spoken."); } catch { rejected = true; }
      const ms = Math.round(performance.now() - t0);
      restore();
      log({
        name: "browser: persistent synthesis-failed → clear message, stops (never 'idle', no page skip), bounded retries",
        ok: rejected && !states.includes("idle") && states[states.length - 1] === "stopped" && errors.length === 1 &&
          /synthesis-failed/.test(errors[0]) && attempts.length === 4 && ms < 6000,
        detail: `attempts=${attempts.length} in ${ms}ms message="${errors[0]}"`,
      });
    }
    step("17 engine never starts");
    {
      SpeechSynthesisNarrator.startTimeoutMs = 1500;
      const { n, states, errors } = browserNarrator();
      inject((_t, i) => (i === 0 ? "hang" : "real"));
      await n.speak("The bridge creaked under their feet.");
      restore();
      SpeechSynthesisNarrator.startTimeoutMs = 10000;
      log({
        name: "browser: an utterance that never starts is detected (watchdog) and retried; queue never sticks",
        ok: states[states.length - 1] === "idle" && errors.length === 0 && attempts.length === 2,
        detail: `attempts=${attempts.length} final=${states[states.length - 1]}`,
      });
    }
    step("18 missing voice");
    {
      const { n, states, errors } = browserNarrator();
      n.setLang("ja");
      synth.getVoices = () => realGetVoices().filter((v) => v.lang.toLowerCase().startsWith("en"));
      inject(() => "real");
      let rejected = false;
      try { await n.speak("こんにちは。今日はいい天気です。"); } catch { rejected = true; }
      restore();
      log({
        name: "browser: no voice for the language → honest message, nothing 'spoken' silently by a wrong voice",
        ok: rejected && attempts.length === 0 && /No Japanese voice/.test(errors[0] ?? "") && !states.includes("idle"),
        detail: errors[0] ?? "no error",
      });
    }
    step("19 voices load late");
    {
      const { n, states, errors } = browserNarrator();
      const t0 = performance.now();
      synth.getVoices = () => (performance.now() - t0 < 700 ? [] : realGetVoices());
      let usedVoice: string | null = null;
      synth.speak = (u: SpeechSynthesisUtterance) => { usedVoice = u.voice?.name ?? null; return realSpeak(u); };
      await n.speak("Voices arrived a little late.");
      restore();
      log({
        name: "browser: waits for the asynchronous voice list before choosing a voice",
        ok: !!usedVoice && states[states.length - 1] === "idle" && errors.length === 0,
        detail: `voice=${usedVoice}`,
      });
    }
    step("20 decorative text");
    {
      const { n, states } = browserNarrator();
      inject(() => "real");
      await n.speak("🎓 → ✨ …");
      const onlySymbols = [...attempts];
      await n.speak("🎓 Welcome to MangaVerse → let's start ✨");
      restore();
      log({
        name: "browser: emoji/arrows are not read aloud; symbol-only text is skipped honestly",
        ok: onlySymbols.length === 0 && attempts.length === 1 && attempts[0] === "Welcome to MangaVerse let's start" && states[states.length - 1] === "idle",
        detail: `spoken=${JSON.stringify(attempts)}`,
      });
    }
    step("21 one narrator at a time");
    {
      const a = browserNarrator();
      const m = narrator();
      maxConcurrent = 0;
      const aDone = a.n.speak(EN_LONG);
      await waitFor(() => a.states.includes("playing"), "browser playing", 15000);
      await m.n.speak("Mithi takes over now.");
      await aDone.catch(() => undefined);
      log({
        name: "starting Mithi stops browser speech cleanly (no false error, no overlap)",
        ok: a.errors.length === 0 && a.states[a.states.length - 1] === "stopped" && !synth.speaking &&
          m.states[m.states.length - 1] === "idle" && m.errors.length === 0,
        detail: `browser=${a.states.join(">")} mithi=${m.states.join(">")}`,
      });
    }
  }

  step("7 browser voices");
  // 7. Browser SpeechSynthesis: report what this browser really offers.
  {
    const b = new SpeechSynthesisNarrator({});
    await sleep(300);
    const voices = b.getVoices();
    log({
      name: "browser speech availability (informational)",
      ok: true,
      detail: `supported=${b.isSupported()} voices=${voices.length} hindi=${voices.filter((v) => v.lang.toLowerCase().startsWith("hi")).length}`,
    });
  }
}

run()
  .catch((e) => log({ name: "harness", ok: false, detail: String(e) }))
  .finally(() => {
    (window as unknown as { __e2e: unknown }).__e2e = { done: true, results };
  });
