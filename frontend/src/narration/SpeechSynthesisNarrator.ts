// Browser SpeechSynthesis narration controller.
//
// - Uses ONLY voices actually reported by window.speechSynthesis.
// - Hindi/English supported where an installed browser/system voice matches;
//   we never fake a voice. If no matching voice exists, we say so and use the
//   browser default honestly.
// - No story invention; narrates exactly the provided extracted text.
import { hasSpeakableContent, speakableText, splitIntoChunks, wordCount } from "../lib/textChunking";
import { lettersOf } from "../lib/heard";

export type NarrationState = "idle" | "loading" | "playing" | "paused" | "stopped";

export interface VoiceInfo {
  name: string;
  lang: string;
  default: boolean;
  localService: boolean;
  voiceURI: string;
}

export interface NarrationProgress {
  chunkIndex: number; // 0-based
  chunkCount: number;
  wordsSpoken: number; // approximate, from boundary events
  totalWords: number;
  percent: number; // 0..100 across current page text
}

export interface NarrationCallbacks {
  onStateChange?: (state: NarrationState) => void;
  onProgress?: (p: NarrationProgress) => void;
  onError?: (message: string) => void;
  /** Recoverable problem that playback worked around (e.g. switched voice). */
  onNotice?: (message: string) => void;
  /** Letters of the current text that were spoken to their end (lib/heard). */
  onHeard?: (letters: number) => void;
}

/** Engine errors worth one retry / a different voice (not user cancels). */
const RECOVERABLE = new Set([
  "synthesis-failed", "synthesis-unavailable", "audio-busy", "audio-hardware", "network",
  "voice-unavailable", "language-unavailable", "unknown", "no-start", "stalled",
]);
/** An utterance that has not started after this long is treated as failed. */
const START_TIMEOUT_MS = 10000;
const MAX_RECOVERIES_PER_TEXT = 3;

type ChunkOutcome = { ok: true } | { ok: false; error: string };

const wait = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

import { LANGUAGE_INFO, voiceMatches, type AppLanguage } from "../lib/languages";
import { bestVoice } from "../lib/voiceQuality";
import { claimPlayback, releasePlayback } from "./playbackOwner";
import { markAudible, now, recordPartGap } from "./metrics";

export type NarrationLang = AppLanguage;

export class SpeechSynthesisNarrator {
  /** Utterances that have not started after this long count as failed. */
  static startTimeoutMs = START_TIMEOUT_MS;
  /** How long a voice of the narration language may take to appear. */
  static voiceWaitMs = 5000;
  private synth: SpeechSynthesis | null;
  private voices: SpeechSynthesisVoice[] = [];
  private selectedVoiceName: string | null = null;
  private rate = 1.0;
  private pitch = 1.0;
  private volume = 1.0;
  private lang: NarrationLang = "en";
  private state: NarrationState = "idle";
  private callbacks: NarrationCallbacks = {};

  // current utterance session
  private sessionToken = 0;
  private cancelled = false;
  private paused = false;
  private lastPartEnd: number | null = null;

  constructor(callbacks: NarrationCallbacks = {}) {
    this.callbacks = callbacks;
    this.synth = typeof window !== "undefined" && "speechSynthesis" in window ? window.speechSynthesis : null;
    if (this.synth) {
      this.refreshVoices();
      // Chrome populates voices async.
      this.synth.addEventListener("voiceschanged", this.onVoicesChanged);
    }
  }

  private readonly onVoicesChanged = () => this.refreshVoices();

  /** Stop and detach from the browser's (global) speech object. Without this
   * every narrator ever created stayed reachable from speechSynthesis. */
  dispose(): void {
    this.stop();
    this.synth?.removeEventListener("voiceschanged", this.onVoicesChanged);
  }

  isSupported(): boolean {
    return !!this.synth;
  }

  setCallbacks(cb: NarrationCallbacks) {
    this.callbacks = cb;
  }

  // ---- voices ----
  refreshVoices(): void {
    if (!this.synth) return;
    this.voices = this.synth.getVoices();
  }

  getVoices(): VoiceInfo[] {
    this.refreshVoices();
    return this.voices.map((v) => ({
      name: v.name,
      lang: v.lang,
      default: v.default,
      localService: v.localService,
      voiceURI: v.voiceURI,
    }));
  }

  /** Voices matching the current narration language (prefix match). Empty if none. */
  getVoicesForLang(lang?: NarrationLang): VoiceInfo[] {
    const l = lang ?? this.lang;
    return this.getVoices().filter((v) => voiceMatches(l, v.lang));
  }

  setVoiceByName(name: string | null): void {
    this.selectedVoiceName = name;
  }

  /**
   * The voice actually used: the user's choice, else the most natural voice
   * available for the narration language (never a wrong-language voice).
   */
  effectiveVoice(): SpeechSynthesisVoice | null {
    const chosen = this.getVoiceByName(this.selectedVoiceName);
    if (chosen && voiceMatches(this.lang, chosen.lang)) return chosen;
    if (this.synth && !this.voices.length) this.voices = this.synth.getVoices();
    return bestVoice(this.voices, this.lang);
  }

  getVoiceByName(name: string | null): SpeechSynthesisVoice | null {
    if (!name) return null;
    return this.voices.find((v) => v.name === name) ?? null;
  }

  // ---- settings ----
  setRate(rate: number): void {
    this.rate = clamp(rate, 0.25, 4);
  }
  getRate(): number {
    return this.rate;
  }
  setPitch(pitch: number): void {
    this.pitch = clamp(pitch, 0, 2);
  }
  setVolume(volume: number): void {
    this.volume = clamp(volume, 0, 1);
  }
  setLang(lang: NarrationLang): void {
    this.lang = lang;
  }
  getLang(): NarrationLang {
    return this.lang;
  }

  getState(): NarrationState {
    return this.state;
  }

  // ---- controls ----
  /** Resolve once the browser has published its voice list (or after `ms`). */
  async waitForVoices(ms = 2500): Promise<void> {
    if (!this.synth) return;
    this.refreshVoices();
    const t0 = Date.now();
    while (this.voices.length === 0 && Date.now() - t0 < ms) {
      await wait(100);
      this.refreshVoices();
    }
  }

  /**
   * Narrate `text`. Resolves when every chunk was spoken (state "idle"), or
   * when stopped/superseded; rejects with a clear message when speech fails
   * and could not be recovered (state "stopped", never "idle", so Story Mode
   * never treats a failure as "page finished").
   *
   * Recovery ladder for an engine failure (synthesis-failed, network, a voice
   * that never starts or never finishes): retry the same sentence once, then a
   * different voice for the same language (reported via onNotice), then stop
   * with an explanation. Bounded: at most MAX_RECOVERIES_PER_TEXT attempts.
   */
  speak(text: string): Promise<void> {
    if (!this.synth) return Promise.reject(new Error("SpeechSynthesis is not available in this browser."));
    const clean = speakableText(text ?? "");
    const chunks = splitIntoChunks(clean).filter(hasSpeakableContent);
    const totalWords = wordCount(clean);

    // One active session across ALL narrators: stop the previous owner cleanly
    // first, then clear the (global) browser queue.
    claimPlayback(this);
    this.cancelled = true;
    try {
      this.synth.cancel();
    } catch {
      /* ignore */
    }
    const token = ++this.sessionToken;
    this.cancelled = false;
    this.paused = false;

    if (chunks.length === 0) {
      this.setState("idle");
      return Promise.resolve(); // honest: nothing speakable
    }
    // Busy until the engine really starts/finishes, so a stale "idle" from
    // the previous text can never be mistaken for this text completing.
    this.setState("loading");
    return this.runSession(token, chunks, totalWords);
  }

  private alive(token: number): boolean {
    return !this.cancelled && token === this.sessionToken;
  }

  private fail(message: string): never {
    this.setState("stopped");
    this.callbacks.onError?.(message);
    throw new Error(message);
  }

  private async runSession(token: number, chunks: string[], totalWords: number): Promise<void> {
    // Voices load asynchronously (Chrome/Edge): never decide before they exist.
    await this.waitForVoices();
    if (!this.alive(token)) return;
    const langName = LANGUAGE_INFO[this.lang]?.english ?? this.lang;
    // Mithi reads Hindi and English only: for the others that advice led in a circle (30 Dec).
    const mithiToo = this.lang === "hi" || this.lang === "en";
    let voice = this.effectiveVoice();
    // Chrome lists the voices of this PC first and its online ones (its only
    // Hindi voice) some time later: give the missing one a moment (25 Dec: Play
    // right after opening said "no Hindi voice" although it was about to come).
    const until = Date.now() + SpeechSynthesisNarrator.voiceWaitMs;
    while (!voice && this.voices.length > 0 && Date.now() < until) {
      await wait(100);
      if (!this.alive(token)) return;
      this.refreshVoices();
      voice = this.effectiveVoice();
    }
    if (!voice && this.voices.length > 0) {
      // Speaking with a wrong-language voice is silently skipped by the
      // browser (it "finishes" instantly with nothing said): refuse honestly.
      this.fail(
        `No ${langName} voice is available in this browser, so this text cannot be spoken. ` +
          // A page opened within a second of starting Chrome can miss its online voices for good (measured 30 Dec: 5 of 24).
          `If the browser was only just started, reload this page once. ` +
          (mithiToo
            ? `Otherwise choose another voice or language in Settings or use the Mithi local voice.`
            : `Otherwise add a ${langName} voice in Windows (Settings → Time & language → Speech) and restart the browser, open the app in Microsoft Edge, or choose another language. The text itself is saved.`),
      );
    }
    const tried = new Set<string>(voice ? [voice.name] : []);
    const queue = [...chunks];
    let i = 0;
    let attempt = 0;
    let recoveries = 0;
    let wordsBefore = 0;
    let heard = 0;
    this.lastPartEnd = null;
    this.emitProgress(0, queue.length, 0, totalWords);

    while (i < queue.length) {
      if (!this.alive(token)) return;
      const chunk = queue[i];
      const outcome = await this.speakChunk(token, chunk, voice, (charIndex) => {
        this.emitProgress(i, queue.length, wordsBefore + wordCount(chunk.slice(0, charIndex)), totalWords);
        this.callbacks.onHeard?.(heard + lettersOf(chunk.slice(0, charIndex)).length); // the words before the one that begins now
      });
      if (!this.alive(token)) return; // our own stop()/new speak(): silent
      if (outcome.ok) {
        this.lastPartEnd = now();
        wordsBefore += wordCount(chunk);
        heard += lettersOf(chunk).length;
        this.callbacks.onHeard?.(heard);
        i += 1;
        attempt = 0;
        this.emitProgress(Math.min(i, queue.length - 1), queue.length, wordsBefore, totalWords);
        continue;
      }
      const reason = outcome.error;
      if (reason === "interrupted" || reason === "canceled") {
        // Interrupted by the browser/OS (not by us): the text did NOT finish.
        this.fail("Speech was interrupted by the browser before it finished. Press Play to continue.");
      }
      if (reason === "not-allowed") {
        this.fail("The browser blocked speech until you interact with the page. Press Play again.");
      }
      if (reason === "text-too-long" && chunk.length > 40) {
        queue.splice(i, 1, ...splitIntoChunks(chunk, Math.max(40, Math.floor(chunk.length / 2))));
        continue;
      }
      const voiceLabel = voice ? `“${voice.name}”` : "the browser's default voice";
      if (!RECOVERABLE.has(reason) || recoveries >= MAX_RECOVERIES_PER_TEXT) {
        const online = voice && !voice.localService;
        this.fail(
          `The browser's speech engine failed (${reason}) with ${voiceLabel}.` +
            (online ? " This is an online voice: check the internet connection, or" : "") +
            ` Choose another ${langName} voice in Settings${mithiToo ? ", or use the Mithi local voice" : ""}.`,
        );
      }
      recoveries += 1;
      attempt += 1;
      try {
        this.synth?.cancel(); // clear a stuck engine before trying again
      } catch {
        /* ignore */
      }
      await wait(400);
      if (!this.alive(token)) return;
      if (attempt >= 2) {
        // Same voice failed twice on this sentence: try another voice for
        // the same language (offline first), and say so.
        const alternative = this.alternativeVoice(tried);
        if (alternative) {
          tried.add(alternative.name);
          this.callbacks.onNotice?.(
            `${voiceLabel} failed (${reason}); continuing with “${alternative.name}”.`,
          );
          voice = alternative;
        }
      }
      // loop: retry the same chunk (nothing is skipped)
    }
    if (!this.alive(token)) return;
    this.setState("idle");
    this.emitProgress(queue.length - 1, queue.length, totalWords, totalWords);
  }

  /** Another voice for the current language, offline voices first. */
  private alternativeVoice(exclude: Set<string>): SpeechSynthesisVoice | null {
    this.refreshVoices();
    const candidates = this.voices.filter((v) => voiceMatches(this.lang, v.lang) && !exclude.has(v.name));
    candidates.sort((a, b) => Number(b.localService) - Number(a.localService));
    return candidates[0] ?? null;
  }

  /** Speak one chunk; settles exactly once with the real outcome. */
  private speakChunk(
    token: number,
    chunk: string,
    voice: SpeechSynthesisVoice | null,
    onBoundary: (charIndex: number) => void,
  ): Promise<ChunkOutcome> {
    return new Promise<ChunkOutcome>((resolve) => {
      let settled = false;
      let started = false;
      let elapsed = 0;
      // Generous upper bound for a chunk that started but never ends
      // (Chrome's online voices can stop without firing onend).
      const endLimit = Math.max(6000, (chunk.length * 110) / Math.max(0.25, this.rate)) * 2.5 + 5000;
      const timer = setInterval(() => {
        if (this.paused) return; // a paused utterance is not stuck
        elapsed += 250;
        if (!started && elapsed > SpeechSynthesisNarrator.startTimeoutMs) settle({ ok: false, error: "no-start" });
        else if (started && elapsed > endLimit) settle({ ok: false, error: "stalled" });
      }, 250);
      const settle = (o: ChunkOutcome) => {
        if (settled) return;
        settled = true;
        clearInterval(timer);
        resolve(o);
      };

      // Fresh voice object from the current list (Chrome recreates them).
      const fresh = voice ? (this.synth?.getVoices().find((v) => v.name === voice.name) ?? voice) : null;
      const utter = new SpeechSynthesisUtterance(chunk);
      utter.rate = this.rate;
      utter.pitch = this.pitch;
      utter.volume = this.volume;
      if (fresh) utter.voice = fresh;
      utter.lang = fresh?.lang ?? (LANGUAGE_INFO[this.lang]?.bcp47 ?? "en-US");
      utter.onstart = () => {
        started = true;
        elapsed = 0;
        if (this.lastPartEnd !== null) recordPartGap("browser", now() - this.lastPartEnd);
        else markAudible("browser");
        this.lastPartEnd = null;
        if (this.alive(token) && !this.paused) this.setState("playing");
      };
      utter.onboundary = (ev: SpeechSynthesisEvent) => {
        if (this.alive(token)) onBoundary(ev.charIndex);
      };
      utter.onend = () => settle({ ok: true });
      utter.onerror = (ev: SpeechSynthesisErrorEvent) => settle({ ok: false, error: ev.error || "unknown" });
      try {
        this.synth!.speak(utter);
      } catch {
        settle({ ok: false, error: "synthesis-failed" });
      }
    });
  }

  pause(): void {
    if (!this.synth) return;
    this.paused = true;
    try {
      this.synth.pause();
    } catch {
      /* ignore */
    }
    this.setState("paused");
  }

  resume(): void {
    if (!this.synth) return;
    this.paused = false;
    try {
      this.synth.resume();
    } catch {
      /* ignore */
    }
    this.setState("playing");
  }

  stop(): void {
    releasePlayback(this);
    this.cancelled = true;
    this.paused = false;
    this.sessionToken += 1;
    if (this.synth) {
      try {
        this.synth.cancel();
      } catch {
        /* ignore */
      }
    }
    this.setState("stopped");
    this.emitProgress(0, 0, 0, 0);
  }

  // ---- internals ----
  private setState(s: NarrationState) {
    this.state = s;
    this.callbacks.onStateChange?.(s);
  }

  private emitProgress(chunkIndex: number, chunkCount: number, wordsSpoken: number, totalWords: number) {
    const percent = totalWords > 0 ? Math.min(100, Math.round((wordsSpoken / totalWords) * 100)) : chunkCount > 0 ? Math.round((chunkIndex / chunkCount) * 100) : 0;
    this.callbacks.onProgress?.({ chunkIndex, chunkCount, wordsSpoken, totalWords, percent });
  }
}


function clamp(n: number, lo: number, hi: number): number {
  if (Number.isNaN(n)) return lo;
  return Math.max(lo, Math.min(hi, n));
}
