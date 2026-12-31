// How one text ended being spoken, and what a reader does then. One rule for
// Magic Copy-Paste, the Manga Reader, Story Mode, Books and the queue.
//
// Before (25 Dec 2026) every reader worked it out from the player's state after
// the fact, each a little differently: another voice starting in between looked
// like "this page was read", a page of only "..." never ended in Story Mode, and
// trying out a pronunciation turned the page.
export type FlowState = "idle" | "loading" | "playing" | "paused" | "stopped";

export type Spoken =
  | { how: "finished" }      // spoken to its last word
  | { how: "nothing" }       // no word in it that can be spoken ("...", "!!")
  | { how: "interrupted" }   // Stop, or other speech took its place
  | { how: "failed"; why: string };

export function howItEnded(x: { speakable: boolean; current: boolean; state: FlowState; error: string | null }): Spoken {
  if (!x.current) return { how: "interrupted" };
  if (x.error) return { how: "failed", why: x.error };
  if (x.state !== "idle") return { how: "interrupted" };
  return { how: x.speakable ? "finished" : "nothing" };
}

/** Only a text that was really spoken, or has nothing to speak, is done.
 *  Everything else keeps the reader where it is. */
export function isRead(s: Spoken): boolean {
  return s.how === "finished" || s.how === "nothing";
}
