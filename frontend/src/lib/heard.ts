// How far into a text the listener has really heard, so "Continue" goes on with
// the next sentence instead of the start of the paragraph or page. One rule for
// Books, the Manga Reader, Story Mode and Magic Copy-Paste.
//
// - Only what was spoken to its end counts, and only up to the end of a
//   sentence (or of a quoted line): the sentence that was being spoken when it
//   stopped is said again as a whole. When in doubt, the earlier place.
// - The place is a position in the text as shown. The voice gets a slightly
//   different text (names, symbols), so the two are compared letter by letter.
// - It belongs to exactly this text (`check`): another translation, a corrected
//   page or another language starts at the beginning.
import type { ScriptPart } from "./delivery.ts";
import { speakableText, splitSentences } from "./textChunking.ts";

export interface HeardPlace { offset: number; check: string }

const LETTER = /[\p{L}\p{M}\p{N}]/u;
export const lettersOf = (s: string): string => (s ?? "").replace(/[^\p{L}\p{M}\p{N}]+/gu, "");

/** Identifies a text; spaces do not matter. */
export function textCheck(text: string): string {
  const t = lettersOf(text);
  let h = 0x811c9dc5;
  for (let i = 0; i < t.length; i++) h = Math.imul(h ^ t.charCodeAt(i), 0x01000193) >>> 0;
  return `${t.length}-${h.toString(36)}`;
}

/** The position after the first `n` letters, their closing marks and the space
 *  behind them. The opening quote of what follows stays with what follows. */
export function afterLetters(text: string, n: number): number {
  if (n <= 0) return 0;
  let seen = 0, i = 0;
  for (const ch of text) {
    i += ch.length;
    if (LETTER.test(ch) && (seen += ch.length) >= n) break;
  }
  const rest = text.slice(i);
  const close = /^(?:[^\p{L}\p{M}\p{N}\s"'“‘「『«(（[【]|["'](?=\s|$|[.,!?;:]))*\s*/u.exec(rest);
  return i + (close ? close[0].length : 0);
}

/** The letters after which a sentence of the text ends. */
function sentenceEnds(text: string): number[] {
  let n = 0;
  return splitSentences(speakableText(text)).map((s) => (n += lettersOf(s).length));
}

/** The start of the sentence that letter `n` belongs to. */
export function sentenceAt(text: string, n: number): number {
  const before = sentenceEnds(text).filter((e) => e <= n);
  return before.length ? afterLetters(text, before[before.length - 1]) : 0;
}

/** Follows one text while it is spoken. `spoken` is how the voice gets a text. */
export class HeardText {
  private parts: { from: number; text: string; ends?: { raw: number; said: number }[] }[] = [];
  private readonly known: boolean;
  private last = 0;
  private readonly text: string;
  private readonly spoken: (t: string) => string;
  constructor(text: string, script: ScriptPart[] | null, spoken: (t: string) => string) {
    this.text = text;
    this.spoken = spoken;
    const list = script ? script.map((p) => (p.text ?? "").trim()).filter(Boolean) : [text];
    let from = 0;
    for (const t of list) { this.parts.push({ from, text: t }); from += lettersOf(t).length; }
    this.known = !script || lettersOf(list.join("")) === lettersOf(text);
  }

  /** `said` letters of part `k` were spoken: the new position in the text, or
   *  null when no further sentence is complete. */
  at(k: number, said: number): number | null {
    const part = this.known ? this.parts[k] : undefined;
    if (!part) return null;
    part.ends ??= this.ends(part.text);
    let raw = 0;
    for (const e of part.ends) if (e.said <= said) raw = Math.max(raw, e.raw);
    if (!raw) return null;
    const letters = part.from + raw;
    const offset = letters >= lettersOf(this.text).length ? this.text.length : afterLetters(this.text, letters);
    if (offset <= this.last) return null;
    return (this.last = offset);
  }

  private ends(text: string) {
    const all = lettersOf(this.spoken(text));
    return sentenceEnds(text).flatMap((raw, i, list) => {
      if (i === list.length - 1) return [{ raw, said: all.length }];
      const said = lettersOf(this.spoken(text.slice(0, afterLetters(text, raw))));
      return all.startsWith(said) ? [{ raw, said: said.length }] : [];
    });
  }
}

/** What is left of a text and its script from `offset` on. */
export function restOf(text: string, script: ScriptPart[] | null | undefined, offset: number): { text: string; script: ScriptPart[] | null } {
  if (!(offset > 0)) return { text, script: script ?? null };
  const rest = text.slice(offset);
  if (!script) return { text: rest, script: null };
  let skip = lettersOf(text.slice(0, offset)).length;
  if (lettersOf(script.map((p) => p.text ?? "").join("")) !== lettersOf(text)) return { text: rest, script: null };
  const out: ScriptPart[] = [];
  for (const p of script) {
    const n = lettersOf(p.text ?? "").length;
    if (skip >= n) { skip -= n; continue; }
    out.push(skip ? { ...p, text: p.text.slice(afterLetters(p.text, skip)) } : p);
    skip = 0;
  }
  return { text: rest, script: out };
}

/** Where to go on in `text`: 0 (its start) unless the saved place is this
 *  text's; the text's length when all of it was heard. */
export function goOnAt(text: string, place: { offset?: number | null; check?: string | null } | null | undefined): number {
  const n = place?.offset;
  if (typeof n !== "number" || !(n > 0) || !place?.check || place.check !== textCheck(text)) return 0;
  return lettersOf(text.slice(n)) ? Math.min(n, text.length) : text.length;
}
