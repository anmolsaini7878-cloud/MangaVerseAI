// "Performance" planning for human-like narration with browser voices.
//
// The AI splits each page into ordered script parts (narrator / dialogue /
// thought / sfx) with an optional tone grounded in what the page shows. This
// module turns those parts into concrete utterances: per-tone pace, a small
// per-speaker pitch difference (so conversations are not one flat voice), and
// short natural pauses between narration and dialogue. It never changes the
// words — only how they are delivered.

export const TONES = [
  "neutral", "calm", "tense", "sad", "happy", "excited", "angry", "fearful", "whisper", "gentle", "playful",
] as const;
export type Tone = (typeof TONES)[number];
export type PartKind = "narration" | "dialogue" | "thought" | "sfx";

export interface ScriptPart {
  speaker: string | null;
  text: string;
  kind?: PartKind;
  tone?: Tone | string;
}

export interface DeliveryStep {
  text: string;
  speaker: string | null;
  kind: PartKind;
  tone: Tone;
  rate: number;
  pitch: number;
  volume: number;
  pauseMs: number;
}

export interface DeliveryOptions {
  baseRate: number;
  basePitch: number;
  baseVolume: number;
  /** Browser voices support pitch; Mithi does not. */
  pitchSupported: boolean;
  /** Story style chosen for this narration (affects overall pace only). */
  style?: string | null;
  /**
   * Natural (neural) voices already carry expression; large pitch shifts make
   * them sound artificial, so speaker/tone pitch changes are halved.
   */
  subtle?: boolean;
}

// Multipliers: [rate, pitch, volume]. Deliberately small — a storyteller
// shades the delivery, it does not do cartoon voices.
const TONE_SHAPE: Record<Tone, [number, number, number]> = {
  neutral: [1, 1, 1],
  calm: [0.94, 0.98, 0.95],
  tense: [0.95, 0.97, 1],
  sad: [0.88, 0.94, 0.9],
  happy: [1.05, 1.05, 1],
  excited: [1.1, 1.07, 1],
  angry: [1.05, 0.96, 1],
  fearful: [1.03, 1.04, 0.92],
  whisper: [0.9, 0.97, 0.6],
  gentle: [0.93, 1.01, 0.88],
  playful: [1.05, 1.06, 1],
};

const STYLE_PACE: Record<string, number> = {
  natural: 1, cinematic: 0.97, suspenseful: 0.94, horror: 0.9, emotional: 0.95, sad: 0.92,
  romance: 0.95, comedy: 1.04, action: 1.07, dramatic: 0.96, calm: 0.92,
};

const SPEAKER_PITCH = [-0.12, 0.1, -0.07, 0.14, -0.15, 0.06, -0.04, 0.17, -0.18, 0.03];

export function normalizeTone(t: unknown): Tone {
  return typeof t === "string" && (TONES as readonly string[]).includes(t) ? (t as Tone) : "neutral";
}

export function normalizeKind(part: ScriptPart): PartKind {
  if (part.kind === "dialogue" || part.kind === "thought" || part.kind === "sfx" || part.kind === "narration") return part.kind;
  return part.speaker ? "dialogue" : "narration";
}

/** Stable small pitch offset per named speaker (narrator = 0). */
export function speakerPitchOffset(speaker: string | null): number {
  if (!speaker) return 0;
  return SPEAKER_PITCH[speakerBucket(speaker)];
}

function speakerBucket(speaker: string): number {
  // FNV-1a: stable across pages and sessions for the same name.
  let h = 0x811c9dc5;
  for (const ch of speaker.trim().toLowerCase()) {
    h ^= ch.codePointAt(0)!;
    h = Math.imul(h, 0x01000193) >>> 0;
  }
  return h % SPEAKER_PITCH.length;
}

const clamp = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));

export function planDelivery(parts: ScriptPart[], o: DeliveryOptions): DeliveryStep[] {
  const pace = STYLE_PACE[(o.style ?? "natural").toLowerCase()] ?? 1;
  const steps: DeliveryStep[] = [];
  let prev: DeliveryStep | null = null;
  // Two different speakers in one conversation must never share a pitch.
  const bucketOf = new Map<string, number>();
  const used = new Set<number>();
  const offsetFor = (speaker: string | null): number => {
    if (!speaker) return 0;
    const key = speaker.trim().toLowerCase();
    if (!bucketOf.has(key)) {
      let b = speakerBucket(key);
      for (let i = 0; i < SPEAKER_PITCH.length && used.has(b); i++) b = (b + 1) % SPEAKER_PITCH.length;
      bucketOf.set(key, b);
      used.add(b);
    }
    return SPEAKER_PITCH[bucketOf.get(key)!];
  };
  for (const part of parts) {
    const text = (part.text ?? "").trim();
    if (!text) continue;
    const kind = normalizeKind(part);
    const tone = normalizeTone(part.tone);
    const [r, p0, v] = TONE_SHAPE[tone];
    const k = o.subtle ? 0.5 : 1;
    const p = 1 + (p0 - 1) * k;
    const speaker = kind === "narration" ? null : part.speaker;
    let pitch = o.basePitch * p;
    if (o.pitchSupported && (kind === "dialogue" || kind === "thought")) pitch += offsetFor(speaker) * k;
    let pauseMs = 0;
    if (prev) {
      const switched = prev.kind !== kind || prev.speaker !== speaker;
      pauseMs = switched ? 320 : 140;
      if (/(\.\.\.|…)$/.test(prev.text)) pauseMs += 250; // trailing off
      if (kind === "sfx" || prev.kind === "sfx") pauseMs += 120;
      if (tone === "tense" || tone === "fearful") pauseMs += 120; // let tension land
    }
    const step: DeliveryStep = {
      text,
      speaker,
      kind,
      tone,
      rate: clamp(o.baseRate * r * pace * (kind === "thought" ? 0.95 : 1), 0.5, 2),
      pitch: o.pitchSupported ? clamp(pitch, 0.5, 2) : o.basePitch,
      volume: clamp(o.baseVolume * v * (kind === "thought" ? 0.85 : 1), 0, 1),
      pauseMs,
    };
    steps.push(step);
    prev = step;
  }
  return steps;
}
