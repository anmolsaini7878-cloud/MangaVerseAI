// The live stage of what the listener waits for, and the timeline events only
// the browser knows (the click, its own pauses, the first sound). 22 Dec: a
// wait of 4 min 37 s showed only "preparing", and no log had the click or the
// start of the voice. Local only: nothing here asks Gemini for anything.

export type Stage = "none" | "local" | "queued" | "gemini" | "pause";
export interface LiveStage { stage: Stage; seconds: number; attempt: number }

export type TimelineEvent = "play_click" | "retry_wait" | "voice_requested" | "voice_start" | "stopped" | "paused" | "resumed" | "gave_up" | "silence";
type Send = (event: TimelineEvent, item: string, more: { seconds?: number; code?: string }) => void;

export const itemFor = (kind: "magic" | "story" | "book" | "reader", id: string, part: string | number): string => `${kind}:${id}:${part}`;

/** "Waiting for Gemini: 43 s · attempt 3". Null: nothing to show. */
export function stageText(live: LiveStage | null, extraSeconds = 0): string | null {
  if (!live || live.stage === "none") return null;
  const s = Math.max(0, Math.floor(live.seconds + extraSeconds));
  const nth = Math.max(1, live.attempt);
  switch (live.stage) {
    case "local": return `Preparing on this computer: ${s} s (nothing sent to Gemini${live.attempt ? " in this step" : ""} yet)`;
    case "queued": return `Ready on this computer. Waiting for its turn to be sent: ${s} s · attempt ${live.attempt + 1}`;
    case "gemini": return `Waiting for Gemini: ${s} s · attempt ${nth}`;
    case "pause": return `Gemini could not answer attempt ${nth}. Short pause before attempt ${nth + 1}: ${s} s`;
  }
}

let send: Send | null = null;
let expected: { item: string; at: number } | null = null;
let heard: string | null = null; // the text whose voice started last

export function setTimelineSender(fn: Send | null): void { send = fn; }

export function timeline(event: TimelineEvent, item: string, more: { seconds?: number; code?: string } = {}): void {
  if (event === "play_click" || event === "stopped") heard = null; // the quiet before a click is the listener's own
  try { send?.(event, item, more); } catch { /* a log never stops narration */ }
}

/** The next sound belongs to this item: its start is logged once. */
export function expectVoice(item: string, now = Date.now()): void {
  expected = { item, at: now };
  timeline("voice_requested", item);
}

/** Called by the narrators when audio is really playing. */
export function voiceStarted(now = Date.now()): void {
  if (!expected) return;
  const e = expected;
  expected = null;
  heard = e.item;
  timeline("voice_start", e.item, { seconds: Math.max(0, (now - e.at) / 1000) });
}

/** Longer than this without a planned pause, it is written down. */
export const SILENCE_S = 1;

/** Nobody could say why narration went quiet in the middle of a page (27 Dec:
 *  17 s inside one page, and no line in any log). `why`: "voice_not_ready" (the
 *  part was still being generated), "audio_start" (it was there, the browser
 *  began late), "next_page" (between two pages). */
export function silence(ms: number, plannedMs: number, why: "voice_not_ready" | "audio_start" | "next_page"): void {
  const s = (ms - plannedMs) / 1000;
  if (heard && s > SILENCE_S) timeline("silence", heard, { seconds: Math.round(s * 10) / 10, code: why });
}

export function forgetVoice(): void { expected = null; }
