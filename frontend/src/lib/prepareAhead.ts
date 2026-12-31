// How far ahead narration is prepared: one rule for Magic Copy-Paste, the
// Manga Reader and Books (24 Dec).
//
// Before, each reader counted things (8 pictures, 3 pages, 1 section). What
// matters is how long the voice can go on while Gemini works on the next
// answer: 8 pictures are 1-2 minutes of speech, while single answers took 14 to
// 132 s and some failed after 120 s. So the reader counts SECONDS of speech that
// are ready, and wants enough for a slow answer AND a second try.

/** Letters spoken per second (measured with the Hindi voice at normal speed). */
export const LETTERS_PER_S = 15.2;
export const MIN_READY_S = 180;
/** The next request goes out below this: while Gemini answers (55-90 s) the voice
 *  reads on, and what is ready should not fall under MIN_READY_S meanwhile. */
export const REFILL_BELOW_S = 270;
export const MAX_READY_S = 360;
/** The largest picture group one request may carry (backend GROUP_MAX). */
export const PICTURE_GROUP = 8;
/** Never further ahead than this, however short the texts are (quota). The seconds
 *  above are the real limit; 24 pictures of the real chapters were only about
 *  200 s, and the second request beside a slow one ended at 16 (25 Dec). */
export const MAX_PICTURES_AHEAD = 40;
export const MAX_SECTIONS_AHEAD = 3;
/** Story pages: the PC's mode (1-3) times this many, at most. */
export const PAGES_PER_STEP = 8;

export function speechSeconds(text: string | null | undefined): number {
  return (text ?? "").trim().length / LETTERS_PER_S;
}

/** Seconds of speech to keep ready, from the latest answer times (seconds):
 *  two and a half times the slowest of the last five, within the limits. */
export function readyTarget(answers: readonly number[]): number {
  const recent = answers.slice(-5).filter((x) => Number.isFinite(x) && x > 0);
  const slowest = recent.length ? Math.max(...recent) : 0;
  return Math.min(MAX_READY_S, Math.max(REFILL_BELOW_S, 2.5 * slowest));
}

/** Seconds ready without a gap after the part being read. `lengths`: the parts
 *  after it, in order; null = not ready yet (nothing behind it counts). */
export function readySeconds(lengths: Iterable<number | null>): number {
  let s = 0;
  for (const x of lengths) {
    if (x === null) break;
    s += x;
  }
  return s;
}

/** How many parts beyond the current one may be asked for now. Enough is
 *  ready: none. Too little: as many as the reader allows. */
export function aheadNow(ready: number, answers: readonly number[], most: number): number {
  return ready < readyTarget(answers) ? most : 0;
}
