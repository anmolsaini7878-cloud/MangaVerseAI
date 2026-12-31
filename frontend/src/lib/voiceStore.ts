// The store of ready speech: one for every reader (24 Dec). Two different things
// were counted as one before: narration that is WRITTEN and narration that can be
// HEARD. Only the voice of the single next text was generated ahead, so after two
// short pictures the listener waited for the voice although minutes of text were
// there. Here the voice of everything that comes next is made in reading order,
// one part at a time, and "ready" means: generated, its real length known.
import { LETTERS_PER_S, MAX_READY_S } from "./prepareAhead.ts";

export interface VoicePart { key: string; text: string }
export interface VoiceClip { url: string; seconds: number }

export interface VoiceBuffer {
  /** Seconds that can be heard from now on without a gap, at the listener's speed. */
  playable: number;
  /** Length is estimated from the text (browser voices speak without a file). */
  estimated: boolean;
  /** Parts after the one that plays: generated / being generated / not begun. */
  ready: number; making: number; waiting: number;
  /** Seconds this PC needs for the parts that are not generated yet. */
  toMake: number;
}
export const NO_VOICE: VoiceBuffer = { playable: 0, estimated: false, ready: 0, making: 0, waiting: 0, toMake: 0 };

const REUSE_MS = 10 * 60_000; // later the file is asked for again (saved: at once)
const MOST_KNOWN = 1500;
type Made = { clip: Promise<VoiceClip>; seconds: number | null; at: number };

export class VoiceStore<P extends VoicePart> {
  private made = new Map<string, Made>();
  private wanted: P[] = [];
  /** Nothing plays: only these (the start of the text on the screen). */
  private opening: P[] | null = null;
  private last = ""; // the text that was started last
  private fresh = false; // the list was given for the text that starts next
  private busy: { key: string; ctl: AbortController } | null = null;
  private running = false;
  private off = true; // nothing is read: nothing is generated ahead
  private hold: Promise<unknown> = Promise.resolve();
  private letters = 0;
  private seconds = 0;
  private make: (p: P, signal: AbortSignal) => Promise<VoiceClip>;
  private clock: () => number;

  constructor(make: (p: P, signal: AbortSignal) => Promise<VoiceClip>, clock: () => number = () => Date.now()) {
    this.make = make;
    this.clock = clock;
  }

  /** The part's audio: joined when it is on its way, reused when it is there. */
  get(p: P, signal: AbortSignal, make = this.make): Promise<VoiceClip> {
    const have = this.made.get(p.key);
    if (have && (have.seconds === null || this.clock() - have.at < REUSE_MS)) {
      return have.clip.catch((e) => { if (signal.aborted) throw e; return this.start(p, signal, make); });
    }
    return this.start(p, signal, make);
  }

  private start(p: P, signal: AbortSignal, make: (p: P, signal: AbortSignal) => Promise<VoiceClip>): Promise<VoiceClip> {
    const again = this.made.get(p.key);
    if (again && again.seconds === null) return again.clip; // somebody else began it meanwhile
    const m: Made = { clip: make(p, signal), seconds: null, at: this.clock() };
    this.made.set(p.key, m);
    m.clip.then((c) => {
      m.seconds = c.seconds; m.at = this.clock();
      if (c.seconds > 0) { this.letters += p.text.trim().length; this.seconds += c.seconds; }
      while (this.made.size > MOST_KNOWN) this.made.delete(this.made.keys().next().value as string);
    }, () => { if (this.made.get(p.key) === m) this.made.delete(p.key); });
    return m.clip;
  }

  /** Real length of a generated part; null: not generated. */
  length(key: string): number | null { return this.made.get(key)?.seconds ?? null; }
  isMaking(key: string): boolean { const m = this.made.get(key); return Boolean(m && m.seconds === null); }
  /** Expected length of a text without a voice yet, learned from the real ones. */
  guess(text: string): number {
    return text.trim().length / (this.seconds > 20 ? this.letters / this.seconds : LETTERS_PER_S);
  }

  /** What comes after the text being read, in reading order. The part being made
   *  is stopped only when it is not wanted any more. */
  want(parts: P[], reading = true): void {
    this.wanted = parts;
    this.fresh = true;
    if (this.busy && ![...parts, ...(this.opening ?? [])].some((x) => x.key === this.busy?.key)) this.busy.ctl.abort();
    if (!reading && !this.opening) this.off = true; // the next text is about to start: it goes first
    if (this.off) return;
    void this.pump();
  }
  upcoming(): readonly P[] { return this.wanted; }

  /** A text starts now; `hold` ends when its own parts are all generated. */
  begin(parts: P[], hold: Promise<unknown>): void {
    const own = new Set(parts.map((x) => x.key));
    const same = parts.map((x) => x.key).join("\n");
    this.opening = null;
    const last = this.wanted.map((x) => own.has(x.key)).lastIndexOf(true);
    if (last >= 0) this.wanted = this.wanted.slice(last + 1);
    else if (!this.fresh && same !== this.last) this.wanted = []; // a jump: the old list is over
    this.last = same;
    this.fresh = false;
    this.off = false;
    this.hold = hold;
    // This text first: only then may the voice go on with a later one.
    const covered = parts.every((x) => this.length(x.key) !== null || this.isMaking(x.key));
    if (this.busy && !own.has(this.busy.key) && !covered) this.busy.ctl.abort();
    void this.pump();
  }

  /** Nothing plays, but Play may come: these parts now, and no others. The list
   *  of what comes next stays (24 Dec: it was replaced, so after Play page 2 had
   *  no voice until page 1 had ended). */
  ready(parts: P[]): void {
    if (this.busy && !parts.some((x) => x.key === this.busy?.key)) this.busy.ctl.abort();
    this.opening = parts;
    this.off = false;
    this.hold = Promise.resolve();
    void this.pump();
  }

  /** Stop: nothing more is generated. What is there stays, and so does the list. */
  stop(): void {
    this.off = true;
    this.opening = null;
    this.fresh = true;
    this.busy?.ctl.abort();
  }

  private next(): P | null {
    let ready = 0;
    for (const p of this.opening ?? this.wanted) {
      const s = this.length(p.key);
      if (s === null) return this.isMaking(p.key) || ready >= MAX_READY_S ? null : p;
      ready += s;
    }
    return null;
  }

  private async pump(): Promise<void> {
    if (this.running) return;
    this.running = true;
    try {
      while (!this.off) {
        const h = this.hold;
        await h;
        if (h !== this.hold) continue;
        const p = this.off ? null : this.next();
        if (!p) return;
        const ctl = new AbortController();
        this.busy = { key: p.key, ctl };
        let failed = false;
        try { await this.get(p, ctl.signal); } catch { failed = !ctl.signal.aborted; }
        this.busy = null;
        if (failed) return; // reading asks for it itself and says what is wrong
      }
    } finally { this.running = false; }
  }

  /** `rest`: seconds left of the part that plays; `parts`: the text's own later ones. */
  buffer(rest: number, parts: P[], rate: number, rtf: number): VoiceBuffer {
    const b: VoiceBuffer = { playable: rest, estimated: false, ready: 0, making: 0, waiting: 0, toMake: 0 };
    let whole = true;
    for (const p of [...parts, ...this.wanted]) {
      const s = this.length(p.key);
      if (s !== null) { b.ready++; if (whole) b.playable += s; continue; }
      whole = false; // nothing behind a missing part can be heard without a gap
      if (this.isMaking(p.key)) b.making++; else b.waiting++;
      b.toMake += this.guess(p.text) * rtf;
    }
    b.playable = Math.round((b.playable / Math.max(0.1, rate)) * 10) / 10;
    b.toMake = Math.round(b.toMake);
    return b;
  }
}
