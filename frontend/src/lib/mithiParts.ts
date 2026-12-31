// How text is cut into Mithi generation parts (pure; unit-tested).
//
// Goal: ONE continuous storyteller. Mithi voices each request as one
// utterance, and its prosody model plans pauses and intonation only WITHIN an
// utterance (it has no memory of the previous one). So:
//   * parts are always whole sentences (a sentence is never cut, unless it is
//     longer than one utterance can be, exactly as the engine itself would);
//   * the first part is the first sentence, so the first audio is quick; a
//     long first sentence starts with its first clause, at its own comma or
//     dash (21 Dec: 42 of 130 real Hindi narrations opened with such a
//     sentence; 126 characters took 4.9 s to generate before any sound);
//   * every later part is as LARGE as can still be generated while the part
//     before it plays (buffer-aware), up to one utterance. Bigger parts mean
//     fewer joins and more of the story shaped by the model in one flow.
import { hasSpeakableContent, speakableText, splitIntoChunks, splitSentences } from "./textChunking.ts";

/** Longest part, kept under the 400-phoneme piece Mithi voices as ONE
 *  utterance. 240 Hindi characters ≈ 20 s of audio. Generation slows with
 *  length (measured 0.38 → 0.56 × real time from 12 to 163 characters). */
export const MITHI_MAX_PART_CHARS = 240;
/** Generation time ÷ audio duration (real-time factor) assumed until the
 *  live value is known (owner's PC, 27 Dec: 0.37 when nothing else runs, 0.5-0.9
 *  on a busy PC; the same for short and long parts since the writer keeps its work). */
export const MITHI_DEFAULT_RTF = 0.5;
/** Use only this share of the playing part's duration for generating the
 *  next one (head-room for slower moments). */
export const MITHI_SAFETY = 0.8;
/** A part is at most this many times longer than the part before it. */
export const MITHI_MAX_GROWTH = 1.6;

export interface MithiPlanOptions {
  /** Live generation time ÷ time the audio plays (so × the listening speed); lower = faster PC. */
  rtf?: number;
  maxChars?: number;
  /** Letters of finished voice that are heard before this text begins (a page
   *  prepared ahead): with enough of it no sentence has to be cut. */
  ahead?: number;
}

/** Whole sentences; one longer than an utterance is split at commas first. */
function units(text: string, maxChars: number): string[] {
  return splitSentences(speakableText(text))
    .flatMap((s) => (s.length > maxChars ? splitIntoChunks(s, maxChars) : [s]))
    .filter(hasSpeakableContent);
}

/** The first part alone: independent of the speed estimate, so a next-page
 *  prefetch always matches what is spoken later. */
export function mithiFirstPart(text: string, maxChars = MITHI_MAX_PART_CHARS): string | null {
  return openingUnits(units(text ?? "", maxChars))[0] ?? null;
}

/** A long FIRST sentence starts with its first clause when it has a natural
 *  break (comma, semicolon, colon, dash) within OPENING_CLAUSE_CHARS: the
 *  same rule already used for a long sentence after a short opening. Every
 *  word is kept, in order; without such a break the sentence stays whole. */
function openingUnits(list: string[]): string[] {
  if (list.length === 0 || list[0].length <= OPENING_CLAUSE_CHARS) return list;
  const head = clauseHead(list[0], OPENING_CLAUSE_CHARS);
  return head ? [head[0], head[1], ...list.slice(1)] : list;
}

/** Longest first clause taken from a long sentence after a short opening. */
export const OPENING_CLAUSE_CHARS = 80;
/** Shortest clause that is worth its own utterance. */
const MIN_CLAUSE_CHARS = 8;

/** Split `u` after the LAST clause boundary (comma, semicolon, colon, dash)
 *  that keeps the head within `limit` characters. Null when there is none:
 *  the sentence is then kept whole (never cut between words). */
export function clauseHead(u: string, limit: number): [string, string] | null {
  const re = /[,،;]\s|:\s(?!\d)|\s[—–-]\s|[—–]/gu;
  let best = -1;
  for (let m = re.exec(u); m; m = re.exec(u)) {
    const end = m.index + m[0].length;
    if (end > limit) break;
    if (end >= MIN_CLAUSE_CHARS && u.length - end >= MIN_CLAUSE_CHARS) best = end;
  }
  if (best < 0) return null;
  return [u.slice(0, best).trim(), u.slice(best).trim()];
}

/** No break near the start: the first one there is, when the whole sentence would
 *  be waited for much longer than its first clause (27 Dec: "Page 1." and then 184
 *  letters, 3 s of silence). A fast PC keeps the sentence whole. */
function firstClause(u: string, rtf: number): [string, string] | null {
  for (let limit = OPENING_CLAUSE_CHARS + 20; limit < u.length; limit += 20) {
    const cut = clauseHead(u, limit);
    if (cut) return (cut[1].length / LETTERS_A_SECOND) * rtf > 1 ? cut : null;
  }
  return null;
}
const LETTERS_A_SECOND = 15.2;

export function mithiParts(text: string, opts: MithiPlanOptions = {}): string[] {
  const maxChars = opts.maxChars ?? MITHI_MAX_PART_CHARS;
  const rtf = Math.min(3, Math.max(0.05, opts.rtf ?? MITHI_DEFAULT_RTF));
  const list = openingUnits(units(text ?? "", maxChars));
  if (list.length === 0) return [];
  const parts = [list[0]];
  // Characters that can be generated while a part of `len` characters plays.
  // Generation slows per character as parts grow, so growth is also capped.
  const budgetAfter = (len: number) => Math.min((len * MITHI_SAFETY) / rtf, len * MITHI_MAX_GROWTH);
  let budget = budgetAfter(list[0].length);
  let cur = "";
  const queue = list.slice(1);
  while (queue.length > 0) {
    const u = queue.shift() as string;
    if (!cur) {
      // A page that starts without having been prepared ahead (Play, a jump): a
      // long sentence cannot be generated while the short start plays (owner's PC:
      // 0.84 s of audio vs 5.4 s to generate → seconds of silence). It starts with
      // its first clause (a natural comma/dash pause, never a cut between words);
      // with no clause break it stays whole. 27 Dec: only the second part was
      // looked at, and the third or fourth could still be late. Everything made so
      // far counts: once enough is ahead, sentences stay whole.
      const heard = parts.reduce((n, p) => n + p.length, 0);
      const fits = parts.length === 1 ? budget
        : Math.max(OPENING_CLAUSE_CHARS, ((heard + (opts.ahead ?? 0)) * MITHI_SAFETY) / rtf - (heard - parts[0].length));
      const limit = Math.min(maxChars, Math.max(fits, OPENING_CLAUSE_CHARS));
      const head = u.length > Math.min(maxChars, fits) ? clauseHead(u, limit) ?? firstClause(u, rtf) : null;
      if (head) {
        parts.push(head[0]);
        budget = budgetAfter(head[0].length);
        queue.unshift(head[1]);
        continue;
      }
      cur = u;
      continue;
    }
    const next = `${cur} ${u}`;
    if (next.length > Math.min(maxChars, budget)) {
      parts.push(cur);
      budget = budgetAfter(cur.length);
      cur = "";
      queue.unshift(u); // re-check it against the new budget
    } else {
      cur = next;
    }
  }
  if (cur) parts.push(cur);
  return parts;
}

/** How long the opening part should wait so that no LATER part is still being
 *  generated when its turn comes (ms, not capped). Parts are generated one after
 *  the other: part k is ready after the generation of all parts from `done` to k,
 *  and is needed when all parts before it have been heard.
 *  `lengths`: characters per part; `openingS`: real length of the first part's
 *  audio; `rtf`: generation time / audio time; `pauseMs`: pause after part k. */
export function startWaitMs(lengths: number[], openingS: number, rtf: number, pauseMs: (k: number) => number, done = 1): number {
  if (lengths.length < 2 || !(openingS > 0)) return 0;
  const perChar = openingS / Math.max(1, lengths[0]);
  let heard = openingS * 1000 + pauseMs(0);
  let made = 0;
  let need = 0;
  for (let k = 1; k < lengths.length; k++) {
    const audioMs = lengths[k] * perChar * 1000;
    if (k >= done) {
      made += rtf * audioMs;
      need = Math.max(need, made - heard);
    }
    heard += audioMs + pauseMs(k);
  }
  return need;
}
