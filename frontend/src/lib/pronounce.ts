// Apply the pronunciation dictionary to text that is about to be SPOKEN.
// Page text, OCR and AI output are never modified — only the speech input.
export interface PronEntry {
  term: string;
  say_as: string;
  /** Optional: apply only in sentences that also contain this word/phrase
   *  (the same spelling can be said differently in different contexts). */
  context?: string | null;
}

const RE_SPECIAL = new Set(".*+?^$" + "{}()|[]\\/");

function escapeRe(s: string): string {
  let out = "";
  for (const ch of s) out += RE_SPECIAL.has(ch) ? "\\" + ch : ch;
  return out;
}

/**
 * Whole-word, case-insensitive replacement that works for any script
 * (Latin, Devanagari, …): a "word" boundary is any non-letter/non-mark.
 * Longer terms win over shorter ones ("Kael Ren" before "Kael").
 */
export function applyPronunciations(text: string, entries: PronEntry[]): string {
  const usable = entries.filter((e) => e.term && e.term.trim() && e.say_as && e.say_as.trim());
  const ctx = usable.filter((e) => e.context && e.context.trim());
  if (!ctx.length || !text) return applyPlain(text, usable);
  // Context entries first, sentence by sentence (they are the more specific
  // rule); then the plain entries everywhere.
  const out = text.replace(/[^.!?।\n]+[.!?।\n]*/gu, (sentence) => {
    const here = ctx.filter((e) => containsWord(sentence, e.context!.trim()));
    return here.length ? applyPlain(sentence, here) : sentence;
  });
  return applyPlain(out, usable.filter((e) => !(e.context && e.context.trim())));
}

function containsWord(text: string, word: string): boolean {
  return new RegExp(`(?<![\\p{L}\\p{M}\\p{N}])${escapeRe(word)}(?![\\p{L}\\p{M}\\p{N}])`, "iu").test(text);
}

function applyPlain(text: string, entries: PronEntry[]): string {
  const list = entries
    .filter((e) => e.term && e.term.trim() && e.say_as && e.say_as.trim())
    .sort((a, b) => b.term.length - a.term.length);
  if (!list.length || !text) return text;
  const map = new Map(list.map((e) => [e.term.trim().toLocaleLowerCase(), e.say_as.trim()]));
  const pattern = new RegExp(
    `(?<![\\p{L}\\p{M}\\p{N}])(${list.map((e) => escapeRe(e.term.trim())).join("|")})(?![\\p{L}\\p{M}\\p{N}])`,
    "giu",
  );
  return text.replace(pattern, (m) => map.get(m.toLocaleLowerCase()) ?? m);
}
