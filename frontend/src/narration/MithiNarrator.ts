// Local Mithi v2 Flash narrator (offline neural TTS via the local backend).
//
// The browser never talks to a cloud speech service here: text is POSTed to the
// local FastAPI backend, which runs the Mithi model on this machine and returns
// a WAV from the local audio cache. Playback uses a real <audio> element, so
// pause/resume truly continue the same audio and auto-advance happens on the
// audio `ended` event (never on a guessed timer).
//
// Streaming pipeline (fast start, no gaps):
//   - The text is split into sentence groups. The FIRST group is generated and
//     played as soon as it is ready; it does not wait for the whole page.
//   - While a group plays, the next ones are generated and their audio is
//     preloaded, so the hand-off is near-instant.
//   - prefetch(texts) prepares the texts after it (lib/voiceStore), only after
//     the current text is fully generated, so it never delays it.
//
// Honest states: a missing model / missing packages / generation error surfaces
// as an error message ("stopped", never "idle", so Story Mode never skips a
// page); nothing is silently replaced with cloud TTS.

import { absoluteApiUrl } from "../services/apiClient";
import { wordCount } from "../lib/textChunking";
import { lettersOf } from "../lib/heard";
import { mithiFirstPart, mithiParts, MITHI_DEFAULT_RTF, startWaitMs } from "../lib/mithiParts";
import { LETTERS_PER_S } from "../lib/prepareAhead";
import { VoiceStore, type VoiceBuffer, type VoiceClip, type VoicePart } from "../lib/voiceStore";
export { mithiParts, mithiFirstPart, MITHI_MAX_PART_CHARS } from "../lib/mithiParts";

/** Natural pauses at the joins between generated parts: the silence ADDED
 *  between two clips (the server trims every clip to 40 ms edges, so the
 *  pause heard = this + 80 ms). Tuned to Mithi's own rhythm, measured in a
 *  10-page Hindi recording: pauses inside its utterances median 340 ms, its
 *  sentence pause ≈ 560 ms, its comma pause ≈ 220 ms. */
export const JOIN_PAUSE_MS = { sentence: 370, clause: 140 } as const;
/** A storyteller's breath when the page turns (only when narration flows
 *  straight on from the previous page): ≈ 600 ms heard. */
export const PAGE_PAUSE_MS = 520;
/** A page counts as "flowing on" when it starts within this time of the last. */
const FLOW_WINDOW_MS = 3000;

/** The same words in the same voice are the same audio, whatever page they are
 *  on (the page only says where the file is kept). */
function ctxKey(c: SynthContext): string {
  return `${c.lang}|${c.voice}`;
}

type Part = VoicePart & { ctx: SynthContext };
/** One text that will be read later. */
export interface NextText { text: string; mangaId: string | null; pageNumber: number | null; voice?: string }

function joinPause(prevPart: string): number {
  return /[.!?।॥。！？…"'”’」』)]$/u.test(prevPart.trim()) ? JOIN_PAUSE_MS.sentence : JOIN_PAUSE_MS.clause;
}
import type {
  NarrationCallbacks,
  NarrationLang,
  NarrationState,
} from "./SpeechSynthesisNarrator";
import { claimPlayback, releasePlayback } from "./playbackOwner";
import { markAudible, now, recordPartGap } from "./metrics";
import { stallDetector, timeouts, TimeoutError } from "../lib/timeouts";

/** A random id for one synthesis request. */
export function newRequestId(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `mv-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`;
  }
}

/** Ask the backend to skip these still-queued requests (fire and forget). */
export function cancelMithiRequests(ids: string[]): void {
  if (ids.length === 0) return;
  void fetch(absoluteApiUrl("/api/tts/mithi/cancel"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    keepalive: true,
    body: JSON.stringify({ request_ids: ids }),
  }).catch(() => undefined);
}

/** Longest extra wait before a fresh opening part (see waitForSecondPart). */
export const START_WAIT_CAP_MS = 3000; // first audio quickly; a longer wait felt like a frozen Play button

/** The audio's real duration in seconds (metadata only), or 0 if unknown. */
function audioDuration(audio: HTMLAudioElement, timeoutMs: number): Promise<number> {
  if (Number.isFinite(audio.duration) && audio.duration > 0) return Promise.resolve(audio.duration);
  return new Promise((resolve) => {
    const done = () => resolve(Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : 0);
    audio.addEventListener("loadedmetadata", done, { once: true });
    audio.addEventListener("error", () => resolve(0), { once: true });
    setTimeout(done, timeoutMs);
  });
}

export interface MithiNarratorOptions extends NarrationCallbacks {
  lang?: NarrationLang;
  voice?: string;
  mangaId?: string | null;
  pageNumber?: number | null;
}

interface SynthContext {
  lang: NarrationLang;
  voice: string;
  mangaId: string | null;
  pageNumber: number | null;
}

class HttpError extends Error {
  constructor(message: string, public status: number) {
    super(message);
  }
}


export class MithiNarrator {
  /** Live estimate of generation time ÷ audio time on this PC (shared). */
  static rtf = MITHI_DEFAULT_RTF;
  /** When the previous text's last audio ended (for the page-turn pause). */
  private lastSpeakEnd: number | null = null;
  private callbacks: NarrationCallbacks;
  private audio: HTMLAudioElement | null = null;
  private abort: AbortController | null = null;
  private token = 0;
  private resolveCurrent: (() => void) | null = null;
  private pendingPause = false;
  private lang: NarrationLang;
  private voice: string;
  private mangaId: string | null;
  private pageNumber: number | null;
  private rate = 1;
  private volume = 1;
  /** Every generated part and what comes next (shared rule: lib/voiceStore). */
  private store = new VoiceStore<Part>((p, signal) => this.requestAudio(p.text, p.ctx, signal));
  /** The text being read: its parts and the one that plays. */
  private reading: { parts: Part[]; at: number } | null = null;
  /** Part plans by voice context + text, fixed when first made (a prefetched
   *  page is spoken with exactly the parts that were prepared). Bounded. */
  private plans = new Map<string, string[]>();

  private planFor(text: string, ctx: SynthContext, ahead = 0): string[] {
    const key = `${ctx.lang}|${ctx.voice}|${text}`;
    let plan = this.plans.get(key);
    if (!plan) {
      plan = mithiParts(text ?? "", { rtf: MithiNarrator.rtf * this.rate, ahead }); // faster listening leaves less time
      this.plans.set(key, plan);
      while (this.plans.size > 300) this.plans.delete(this.plans.keys().next().value as string);
    }
    return plan;
  }

  private partsOf(text: string, ctx: SynthContext, ahead = 0): Part[] {
    return this.planFor(text, ctx, ahead).map((t) => ({ key: `${ctxKey(ctx)}|${t}`, text: t, ctx }));
  }
  public state: NarrationState = "idle";

  constructor(opts: MithiNarratorOptions = {}) {
    this.callbacks = opts;
    this.lang = opts.lang ?? "hi";
    this.voice = opts.voice ?? "charvi";
    this.mangaId = opts.mangaId ?? null;
    this.pageNumber = opts.pageNumber ?? null;
  }

  isSupported(): boolean {
    return (
      typeof window !== "undefined" &&
      typeof window.Audio !== "undefined" &&
      typeof fetch !== "undefined"
    );
  }

  setLang(lang: NarrationLang): void {
    this.lang = lang;
  }

  setVoice(voice: string): void {
    this.voice = voice;
  }

  /**
   * Playback speed. The model has no speed input, so this uses the browser's
   * pitch-preserving time-stretch (`preservesPitch`), not resampling.
   */
  setRate(rate: number): void {
    this.rate = Math.max(0.5, Math.min(2, Number.isFinite(rate) ? rate : 1));
    if (this.audio) this.audio.playbackRate = this.rate;
  }

  setVolume(volume: number): void {
    this.volume = Math.max(0, Math.min(1, Number.isFinite(volume) ? volume : 1));
    if (this.audio) this.audio.volume = this.volume;
  }

  setPageContext(mangaId: string | null, pageNumber: number | null): void {
    this.mangaId = mangaId;
    this.pageNumber = pageNumber;
  }

  private setState(state: NarrationState): void {
    this.state = state;
    this.callbacks.onStateChange?.(state);
  }

  private emitProgress(percent: number, wordsSpoken: number, totalWords: number, part = 0, parts = 1): void {
    const clamped = Math.max(0, Math.min(100, percent));
    this.callbacks.onProgress?.({
      chunkIndex: part,
      chunkCount: parts,
      wordsSpoken,
      totalWords,
      percent: clamped,
    });
  }

  private finish(): void {
    const resolve = this.resolveCurrent;
    this.resolveCurrent = null;
    resolve?.();
  }

  private cancelCurrent(): void {
    // Settle the superseded wait; otherwise anything awaiting it (queue
    // player, replay) would wait forever. Found by the browser E2E.
    this.finish();
    this.token += 1;
    this.abort?.abort();
    this.abort = null;
    if (this.audio) {
      try {
        this.audio.pause();
        this.audio.src = "";
        this.audio.load();
      } catch {
        /* ignore */
      }
      this.audio = null;
    }
    this.pendingPause = false;
  }

  /** POST one part to the local backend; returns the cached WAV URL. */
  private async requestAudio(text: string, ctx: SynthContext, signal: AbortSignal): Promise<VoiceClip> {
    // The backend generates one part at a time. If this request is abandoned
    // (page change, Stop), tell it, so its turn is skipped instead of making
    // the audio the listener now needs wait behind it.
    const requestId = newRequestId();
    // Bounded: a part that is not ready within the limit is stopped (and its
    // turn on the backend cancelled) and reported, never waited for forever.
    const limitMs = timeouts().voiceRequestMs;
    const ctl = new AbortController();
    let timedOut = false;
    const follow = () => ctl.abort();
    if (signal.aborted) ctl.abort();
    else signal.addEventListener("abort", follow, { once: true });
    const timer = setTimeout(() => { timedOut = true; ctl.abort(); }, limitMs);
    try {
      return await this.requestAudioOnce(text, ctx, ctl.signal, requestId);
    } catch (err) {
      if (timedOut && !signal.aborted) throw new TimeoutError("The voice for this part", limitMs);
      throw err;
    } finally {
      clearTimeout(timer);
      signal.removeEventListener("abort", follow);
    }
  }

  private async requestAudioOnce(text: string, ctx: SynthContext, signal: AbortSignal, requestId: string): Promise<VoiceClip> {
    const onAbort = () => cancelMithiRequests([requestId]);
    signal.addEventListener("abort", onAbort, { once: true });
    let resp: Response;
    try {
      resp = await fetch(absoluteApiUrl("/api/tts/mithi/synthesize"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal,
        body: JSON.stringify({
          text,
          language: ctx.lang,
          voice: ctx.voice,
          manga_id: ctx.mangaId,
          page_number: ctx.pageNumber,
          request_id: requestId,
        }),
      });
    } finally {
      signal.removeEventListener("abort", onAbort);
      if (signal.aborted) cancelMithiRequests([requestId]);
    }
    if (!resp.ok) {
      let detail = `${resp.status} ${resp.statusText}`;
      try {
        const body = await resp.json();
        if (body && typeof body.detail === "string") detail = body.detail;
      } catch {
        /* keep status text */
      }
      throw new HttpError(detail, resp.status);
    }
    const data = (await resp.json()) as {
      audio_url: string;
      cached?: boolean;
      generation_ms?: number;
      duration_seconds?: number;
    };
    // Learn this PC's real generation speed (fresh generations only).
    if (!data.cached && data.generation_ms && data.duration_seconds) {
      const observed = data.generation_ms / (data.duration_seconds * 1000);
      if (Number.isFinite(observed) && observed > 0) {
        // Cautious: follow a slow-down at once, a speed-up only gradually.
        const w = observed > MithiNarrator.rtf ? 0.6 : 0.15;
        MithiNarrator.rtf = MithiNarrator.rtf * (1 - w) + observed * w;
      }
    }
    return { url: absoluteApiUrl(data.audio_url), seconds: data.duration_seconds ?? 0 };
  }

  /** One retry for transient failures (server busy, dropped connection);
   *  a 4xx (bad voice, bad input) is deterministic and is not retried. */
  private async requestWithRetry(text: string, ctx: SynthContext, signal: AbortSignal): Promise<VoiceClip> {
    try {
      return await this.requestAudio(text, ctx, signal);
    } catch (err) {
      if (signal.aborted) throw err;
      // A part that timed out already waited the whole limit: report it (Retry
      // asks again) instead of doubling the wait.
      if (err instanceof TimeoutError) throw err;
      if (err instanceof HttpError && err.status >= 400 && err.status < 500) throw err;
      await new Promise((r) => setTimeout(r, 500));
      if (signal.aborted) throw err;
      return this.requestAudio(text, ctx, signal);
    }
  }

  private makeAudio(url: string): HTMLAudioElement {
    const audio = new Audio(url);
    audio.preload = "auto";
    (audio as HTMLAudioElement & { preservesPitch?: boolean }).preservesPitch = true;
    audio.playbackRate = this.rate;
    audio.defaultPlaybackRate = this.rate;
    audio.volume = this.volume;
    return audio;
  }

  async speak(text: string): Promise<void> {
    claimPlayback(this); // one narrator at a time, across the whole app
    this.cancelCurrent();
    const token = ++this.token;
    const parts = this.planFor(text ?? "", { lang: this.lang, voice: this.voice, mangaId: this.mangaId, pageNumber: this.pageNumber });
    const ctxNow: SynthContext = { lang: this.lang, voice: this.voice, mangaId: this.mangaId, pageNumber: this.pageNumber };
    const own = this.partsOf(text ?? "", ctxNow);
    // Flowing straight on from the previous page: keep one storyteller's
    // rhythm with a natural breath, not an abrupt cut or a random gap.
    const flowingOn = this.lastSpeakEnd !== null && now() - this.lastSpeakEnd < FLOW_WINDOW_MS;
    const pageStartAt = flowingOn ? (this.lastSpeakEnd as number) + PAGE_PAUSE_MS / this.rate : null;
    this.lastSpeakEnd = null;
    if (parts.length === 0) {
      this.setState("idle");
      return;
    }
    const totalWords = wordCount(parts.join(" "));
    this.emitProgress(0, 0, totalWords, 0, parts.length);
    this.setState("loading");

    const controller = new AbortController();
    this.abort = controller;
    const urls = new Map<number, Promise<string>>();
    this.reading = { parts: own, at: 0 };
    const preloaded = new Map<number, HTMLAudioElement>();
    const generate = (i: number): Promise<string> => {
      let p = urls.get(i);
      if (!p) {
        // Joined when it was prepared (or is being prepared) ahead.
        p = this.store.get(own[i], controller.signal, (x, sig) => this.requestWithRetry(x.text, x.ctx, sig)).then((c) => c.url);
        urls.set(i, p);
        // Preload the audio as soon as it exists, so the hand-off is instant.
        p.then((u) => {
          if (token === this.token && i > 0) preloaded.set(i, this.makeAudio(u));
        }).catch(() => undefined);
      }
      return p;
    };
    // Settles when all parts are generated (or the attempt failed/was cut).
    let markGenerated: () => void = () => undefined;
    this.store.begin(own, new Promise<void>((r) => (markGenerated = r)));

    let wordsBefore = 0;
    let heard = 0;
    let lastEnd: number | null = null;
    try {
      for (let i = 0; i < parts.length; i++) {
        const late = i > 0 && this.store.length(own[i].key) === null; // needed now, not generated yet
        const url = await generate(i);
        if (token !== this.token) return;
        this.reading = { parts: own, at: i };
        // The rest of this text while it plays, one part after the other, and
        // then what comes after it (24 Dec: only two parts ahead before, so on a
        // long page the voice rested although the next pages were waiting).
        if (i === 0) {
          void (async () => {
            for (let k = 1; k < parts.length && token === this.token; k++) await generate(k);
          })().catch(() => undefined).finally(() => markGenerated());
        }
        const audio = preloaded.get(i) ?? this.makeAudio(url);
        preloaded.delete(i);
        if (i === 0 && pageStartAt === null && parts.length > 1) {
          // Fresh start (Play / a jump), page not prepared ahead: if part 2
          // cannot be generated while this opening plays, begin a little
          // later instead of going silent mid-story after the first line.
          await this.waitForSecondPart(audio, parts, urls.get(1), token);
          if (token !== this.token) return;
        }
        const partWords = wordCount(parts[i]);
        // The natural pause before this part: a sentence/clause breath after
        // the previous part, or the page-turn breath for the first part.
        const planned = i === 0 ? (pageStartAt !== null ? PAGE_PAUSE_MS / this.rate : 0) : joinPause(parts[i - 1]) / this.rate;
        const startAt = i === 0 ? pageStartAt : lastEnd !== null ? lastEnd + planned : null;
        if (startAt !== null && startAt > now()) {
          await new Promise((res) => setTimeout(res, startAt - now()));
          if (token !== this.token) return;
        }
        const outcome = await this.playPart(audio, token, {
          wordsBefore, partWords, totalWords, part: i, parts: parts.length, lastEnd, planned, late,
        });
        if (token !== this.token) return;
        if (outcome === "error") return; // state "stopped" + message already set
        wordsBefore += partWords;
        lastEnd = now();
        // Its audio carries no word times, so only a finished part counts.
        heard += lettersOf(parts[i]).length;
        this.callbacks.onHeard?.(heard);
      }
      this.emitProgress(100, totalWords, totalWords, parts.length - 1, parts.length);
      this.lastSpeakEnd = now();
      this.reading = null;
      this.setState("idle");
    } catch (err) {
      if (token !== this.token || controller.signal.aborted) {
        // A newer speak()/stop() superseded this request: not an error.
        return;
      }
      const message =
        err instanceof DOMException && err.name === "NotAllowedError"
          ? "The browser blocked audio playback. Press Play again to allow narration."
          : err instanceof Error
            ? err.message
            : String(err);
      this.setState("stopped");
      this.callbacks.onError?.(`Mithi narration failed: ${message}`);
    } finally {
      markGenerated();
      if (token === this.token) this.abort = null;
    }
  }

  /** Delay the opening part so that every later part is (predicted) ready in
   *  time (lib/mithiParts startWaitMs: this PC's live generation speed; 26 Dec:
   *  only the second part was looked at, so a long page could still go silent
   *  before its third). Shorter once the second part is there; never longer
   *  than START_WAIT_CAP_MS. */
  private async waitForSecondPart(
    audio: HTMLAudioElement, parts: string[], second: Promise<string> | undefined, token: number,
  ): Promise<void> {
    if (!second) return;
    let ready = false;
    void second.then(() => { ready = true; }, () => { ready = true; });
    await Promise.resolve();
    if (ready) return;
    const dur = await audioDuration(audio, 1500);
    if (!dur || token !== this.token) return;
    const need = (done: number) => Math.min(START_WAIT_CAP_MS,
      startWaitMs(parts.map((p) => p.length), dur / this.rate, MithiNarrator.rtf * this.rate, (k) => joinPause(parts[k]) / this.rate, done));
    const from = now();
    if (need(1) <= 50) return;
    let until = from + need(1);
    let counted = false;
    while (token === this.token && now() < until) {
      if (ready && !counted) { counted = true; until = Math.min(until, now() + need(2)); continue; }
      await new Promise((r) => setTimeout(r, 50));
    }
  }

  /** Play one generated part to its end. */
  private playPart(
    audio: HTMLAudioElement,
    token: number,
    p: { wordsBefore: number; partWords: number; totalWords: number; part: number; parts: number; lastEnd: number | null; planned: number; late: boolean },
  ): Promise<"ended" | "error" | "cancelled"> {
    this.audio = audio;
    return new Promise((resolve) => {
      let settled = false;
      let begun = this.pendingPause; // the listener's own pause, or a resume, is no gap
      // Audio that should be playing but does not move (never started, or
      // stuck) ends this part as an error after the limit, like a playback
      // error: state "stopped" + message, so the reader stops at this part and
      // offers Retry instead of waiting forever. Pause is never a stall.
      const stallMs = timeouts().audioStallMs;
      const stall = stallDetector(stallMs, now);
      const watch = setInterval(() => {
        if (settled || token !== this.token) return;
        if (!stall.tick(audio.paused || this.pendingPause, audio.currentTime)) return;
        try { audio.pause(); } catch { /* already stopped */ }
        if (this.audio === audio) this.audio = null;
        this.setState("stopped");
        this.callbacks.onError?.(`Mithi audio stopped playing (no progress for ${Math.round(stallMs / 1000)} s). Press Retry to continue from here.`);
        settle("error");
      }, Math.max(50, Math.min(1000, stallMs / 4)));
      const settle = (r: "ended" | "error" | "cancelled") => {
        if (settled) return;
        settled = true;
        clearInterval(watch);
        resolve(r);
      };
      // cancelCurrent()/stop() settle this wait through finish().
      this.resolveCurrent = () => settle("cancelled");
      audio.addEventListener("playing", () => {
        if (token !== this.token) return;
        if (p.lastEnd === null) markAudible("mithi", p.planned);
        else if (!begun) recordPartGap("mithi", now() - p.lastEnd, p.planned, p.late);
        begun = true;
        this.setState("playing");
      });
      audio.addEventListener("timeupdate", () => {
        if (token !== this.token) return;
        const duration = audio.duration;
        if (!duration || !Number.isFinite(duration)) return;
        const within = (audio.currentTime / duration) * p.partWords;
        const spoken = p.wordsBefore + within;
        this.emitProgress(p.totalWords ? (spoken / p.totalWords) * 100 : 0, Math.round(spoken), p.totalWords, p.part, p.parts);
      });
      audio.addEventListener("ended", () => {
        if (token !== this.token) return;
        if (this.audio === audio) this.audio = null;
        settle("ended");
      });
      audio.addEventListener("error", () => {
        if (token !== this.token) return;
        // "stopped" (not "idle") so Story Mode does not treat a failure as
        // "page finished" and skip it.
        this.setState("stopped");
        this.callbacks.onError?.("Mithi audio could not be played by this browser.");
        settle("error");
      });

      if (this.pendingPause) {
        // Pause was requested while this part was being generated: stay
        // paused with the audio ready; resume() starts it.
        this.setState("paused");
        return;
      }
      audio.play().catch((err) => {
        if (token !== this.token) return;
        const blocked = err instanceof DOMException && err.name === "NotAllowedError";
        this.setState("stopped");
        this.callbacks.onError?.(
          blocked
            ? "Mithi narration failed: The browser blocked audio playback. Press Play again to allow narration."
            : `Mithi narration failed: ${String(err)}`,
        );
        settle("error");
      });
    });
  }

  /**
   * The texts that are read after this one, in order: their whole voice is
   * generated while this one plays (this one first). Each is planned now and
   * remembered, so speak() later asks for exactly these parts. While nothing is
   * read the list waits for the next speak(). Best effort.
   */
  prefetch(next: NextText[]): void {
    // What is heard before each text: the voice that is ready, and what the texts
    // before it add while they play (they are generated faster than they are heard).
    let ahead = this.buffer().playable * this.rate * LETTERS_PER_S;
    const gain = Math.max(0, 1 - MithiNarrator.rtf * this.rate);
    this.store.want(next.flatMap((n) => {
      const parts = this.partsOf(n.text, { lang: this.lang, voice: n.voice ?? this.voice, mangaId: n.mangaId, pageNumber: n.pageNumber }, ahead);
      // Finished parts are in `playable` already: only what is still to be made adds time.
      for (const p of parts) if (this.store.length(p.key) === null) ahead += p.text.length * gain;
      return parts;
    }),
      this.state !== "idle" && this.state !== "stopped");
  }

  /**
   * Nothing is playing and this text is on the screen: generate its first two
   * parts now, on this PC, so Play is heard at once (24 Dec: 5 s after the click
   * - 1.4 s for the first part, then the wait for the second).
   */
  prepareOpening(text: string, mangaId: string | null, pageNumber: number | null): void {
    if ((this.state !== "idle" && this.state !== "stopped") || !mithiFirstPart(text ?? "")) return;
    this.store.ready(this.partsOf(text, { lang: this.lang, voice: this.voice, mangaId, pageNumber }).slice(0, 2));
  }

  /** What can be heard from now on without a gap (generated audio only). */
  buffer(): VoiceBuffer {
    const a = this.audio;
    const r = this.reading;
    const rest = a && Number.isFinite(a.duration) ? Math.max(0, a.duration - a.currentTime)
      : r && this.state !== "loading" ? this.store.length(r.parts[r.at]?.key ?? "") ?? 0 : 0;
    return this.store.buffer(rest, r ? r.parts.slice(this.state === "loading" && !a ? r.at : r.at + 1) : [], this.rate, MithiNarrator.rtf);
  }

  /** Seconds this text takes at the listener's speed: measured where its voice exists, otherwise expected. */
  secondsOf(text: string, mangaId: string | null, pageNumber: number | null): number {
    const ctx: SynthContext = { lang: this.lang, voice: this.voice, mangaId, pageNumber };
    const plan = this.plans.get(`${ctx.lang}|${ctx.voice}|${text}`);
    const s = plan ? plan.reduce((n, t) => n + (this.store.length(`${ctxKey(ctx)}|${t}`) ?? this.store.guess(t)), 0) : this.store.guess(text);
    return s / this.rate;
  }

  pause(): void {
    if (this.audio) {
      this.audio.pause();
      this.setState("paused");
      return;
    }
    if (this.state === "loading" || this.state === "playing") {
      // Between parts, or still generating: start the next part paused.
      this.pendingPause = true;
      this.setState("paused");
    }
  }

  resume(): void {
    if (this.pendingPause) {
      this.pendingPause = false;
      if (this.audio) {
        void this.audio.play().then(() => this.setState("playing")).catch((err) => {
          this.callbacks.onError?.(`Mithi resume failed: ${String(err)}`);
        });
      } else {
        this.setState("loading"); // the next part plays as soon as it is ready
      }
      return;
    }
    if (!this.audio) return;
    void this.audio
      .play()
      .then(() => this.setState("playing"))
      .catch((err) => {
        this.callbacks.onError?.(`Mithi resume failed: ${String(err)}`);
      });
  }

  stop(): void {
    releasePlayback(this);
    this.cancelCurrent();
    this.store.stop(); // what is generated stays, and so does the list of what comes next
    this.reading = null;
    this.lastSpeakEnd = null;
    this.setState("stopped");
    this.emitProgress(0, 0, 0);
    this.finish();
  }
}
