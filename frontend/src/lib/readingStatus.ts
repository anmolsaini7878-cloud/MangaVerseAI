// What narration is really doing, in one line (22 Dec, round 23). Before, the
// readers said "reading" from the click on Play to the end, also through
// minutes of silence while Gemini was down. The voice's own state decides:
// nothing is called "playing" unless sound is playing.
import type { FlowState } from "./narrationFlow";

export type ReadingStatus =
  | "stopped" | "problem" | "paused" | "ready" | "playing" | "recovering" | "waiting" | "preparing" | "voice" | "next";

export interface ReadingFacts {
  reading: boolean;      // the reading session is on
  audio: FlowState;      // the narrator's own state
  held?: boolean;        // the listener pressed Pause while nothing was playing yet
  recovering?: boolean;  // a temporary failure is being waited out for the part needed now
  waiting?: boolean;     // the part needed now is not ready
  first?: boolean;       // ... and it is the one Play was pressed on
  problem?: boolean;     // narration ended because of a problem
}

export function readingStatus(f: ReadingFacts): ReadingStatus {
  if (f.audio === "playing") return "playing";
  if (!f.reading) return f.problem ? "problem" : "stopped";
  if (f.held) return f.waiting || f.recovering ? "paused" : "ready";
  if (f.audio === "paused") return "paused";
  if (f.recovering) return "recovering";
  if (f.waiting) return f.first ? "preparing" : "waiting";
  return f.audio === "loading" ? "voice" : "next";
}

const TEXT: Record<ReadingStatus, string> = {
  stopped: "narration stopped",
  problem: "narration stopped: there is a problem (see the message)",
  paused: "narration paused",
  ready: "ready for narration (paused: press Continue)",
  playing: "narration playing",
  recovering: "recovering after a temporary failure (no sound yet, continues by itself)",
  waiting: "waiting for the next page (no sound yet, continues by itself)",
  preparing: "preparing (no sound yet, starts by itself)",
  voice: "preparing the voice",
  next: "ready for narration",
};
export const readingStatusText = (s: ReadingStatus): string => TEXT[s];
