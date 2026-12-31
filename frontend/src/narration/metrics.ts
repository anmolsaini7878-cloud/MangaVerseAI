// Real narration timings, measured in the browser (not guessed):
//   - play request -> first audible audio ("playing" event / utterance start)
//   - gap between the end of one audio part and the start of the next
// Kept in memory only (bounded); exposed on window for diagnostics and E2E.

import { silence, voiceStarted } from "../lib/narrationTimeline.ts";

export interface NarrationMetric {
  kind: "first-audio" | "part-gap" | "page-gap" | "ai-page-ready";
  engine: string;
  ms: number;
  /** Intentional storytelling pause included in `ms` (a breath between
   *  sentences or pages); `ms - planned` is unplanned waiting. */
  planned?: number;
  at: number;
  detail?: string;
}

const MAX = 300;
const metrics: NarrationMetric[] = [];
let pendingPlay: { engine: string; t: number } | null = null;
let lastPageEnd: number | null = null;

function push(m: NarrationMetric) {
  metrics.push(m);
  if (metrics.length > MAX) metrics.splice(0, metrics.length - MAX);
}

export function now(): number {
  return typeof performance !== "undefined" ? performance.now() : Date.now();
}

/** The user (or auto-advance) asked for speech to start. */
export function markPlayRequested(engine: string): void {
  pendingPlay = { engine, t: now() };
}

/** Audio became audible. Records time-to-first-audio once per request. */
export function markAudible(engine: string, plannedPageMs = 0): void {
  const t = now();
  if (lastPageEnd !== null) silence(t - lastPageEnd, plannedPageMs, "next_page");
  voiceStarted();
  if (pendingPlay) {
    push({ kind: "first-audio", engine: pendingPlay.engine, ms: Math.round(t - pendingPlay.t), at: t });
    pendingPlay = null;
  }
  if (lastPageEnd !== null) {
    push({ kind: "page-gap", engine, ms: Math.round(t - lastPageEnd), planned: Math.round(plannedPageMs), at: t });
    lastPageEnd = null;
  }
}

export function recordPartGap(engine: string, ms: number, planned = 0, late = false): void {
  silence(ms, planned, late ? "voice_not_ready" : "audio_start");
  voiceStarted(); // speech went straight on into another page
  push({ kind: "part-gap", engine, ms: Math.round(ms), planned: Math.round(planned), at: now() });
}

/** A page's narration ended naturally (the next page's start measures the gap). */
export function markPageEnded(): void {
  lastPageEnd = now();
}

export function cancelPageGap(): void {
  lastPageEnd = null;
}

export function recordAiPageReady(ms: number, detail: string): void {
  push({ kind: "ai-page-ready", engine: "gemini", ms: Math.round(ms), at: now(), detail });
}

export function narrationMetrics(): NarrationMetric[] {
  return metrics.slice();
}

if (typeof window !== "undefined") {
  (window as unknown as { __mvNarrationMetrics: () => NarrationMetric[] }).__mvNarrationMetrics = narrationMetrics;
}
