// Pure text utilities for narration. No story invention; just safe splitting.

/** Normalize whitespace for speech. */
export function normalizeForSpeech(text: string): string {
  return (text ?? "").replace(/\s+/g, " ").trim();
}

// Sentence enders incl. Hindi danda (। U+0964), double danda (॥ U+0965) and
// the Japanese/Chinese full-width enders (。！？), so CJK text is split at
// sentence ends instead of hard-cut mid-sentence.
// A full stop inside a number ("1.9" was two sentences: "one." "nine") or after a
// title or label before what it belongs to ("Mr. Kim", "Vol. 3") ends nothing.
const INNER_STOP = String.raw`(?<=\d)\.(?=\d)|(?<=(?<![\p{L}\p{M}\p{N}])(?:Mr|Mrs|Ms|Dr|Prof))\.(?=\s*\p{L})|(?<=(?<![\p{L}\p{M}\p{N}])(?:Vol|Chap|Ch|Eps|Ep|Lvl|Lv|No))\.(?=\s*\d)`;
const SENTENCE_SPLIT = new RegExp(String.raw`(?:[^.!?।॥。！？]|${INNER_STOP})+[.!?।॥。！？]*["')\]」』）]*\s*`, "gu");

// Decorative symbols that speech engines read out loud as words ("graduation
// cap", "right arrow") or choke on: emoji/pictographs, arrows, bullets, stars.
const DECORATIVE = /[\p{Extended_Pictographic}\u{FE0F}\u{200D}←-⇿•·★☆✨]/gu;

/**
 * Text as it should be spoken: decorative symbols removed, whitespace tidied.
 * Words, numbers and real punctuation (all scripts) are kept unchanged.
 */
export function speakableText(text: string): string {
  return normalizeForSpeech((text ?? "").replace(DECORATIVE, " "));
}

/** True when a chunk contains something a voice can actually say. */
export function hasSpeakableContent(text: string): boolean {
  return /[\p{L}\p{N}]/u.test(text ?? "");
}

/** Split text into sentences (keeping punctuation). */
export function splitSentences(text: string): string[] {
  const norm = normalizeForSpeech(text);
  if (!norm) return [];
  const matches = norm.match(SENTENCE_SPLIT);
  if (!matches) return [norm];
  // A quote that opens with dots ('"... किसने?') is one sentence: its opening mark
  // alone was a part without a word, and the voice lost where the quote begins.
  const out: string[] = [];
  let lead = "";
  for (const m of matches) {
    if (hasSpeakableContent(m)) { out.push((lead + m).trim()); lead = ""; } else lead += m;
  }
  if (lead.trim()) { if (out.length) out[out.length - 1] = `${out[out.length - 1]} ${lead.trim()}`; else out.push(lead.trim()); }
  return out.filter(Boolean);
}

/** Last clause boundary (comma, semicolon, colon, dash; Latin, CJK, Hindi)
 *  at or before maxLen, so a long sentence pauses where a reader would. */
function clauseCut(s: string, maxLen: number): number {
  const window = s.slice(0, maxLen + 1);
  let best = -1;
  for (const m of window.matchAll(/(?:,(?!\d)|:(?!\s*\d)|[;，、；：—–])\s*/g)) {
    const end = (m.index ?? 0) + m[0].length;
    if (end <= maxLen && end > maxLen * 0.3) best = end;
  }
  return best;
}

/** Hard-split a too-long sentence: at a clause boundary when there is one,
 *  else at a space, never inside a word when avoidable. */
function hardSplit(s: string, maxLen: number): string[] {
  const out: string[] = [];
  let rest = s;
  while (rest.length > maxLen) {
    let cut = clauseCut(rest, maxLen);
    if (cut <= 0) cut = rest.lastIndexOf(" ", maxLen);
    if (cut <= 0) cut = maxLen; // no space (e.g. CJK without punctuation); cut hard
    out.push(rest.slice(0, cut).trim());
    rest = rest.slice(cut).trim();
  }
  if (rest) out.push(rest);
  return out;
}

/**
 * Split text into speakable chunks <= maxLen chars. Groups whole sentences
 * where possible. Used because browsers cap utterance length and long single
 * utterances can be truncated or stopped early. No content is added/removed.
 */
export function splitIntoChunks(text: string, maxLen = 180): string[] {
  const sentences = splitSentences(text);
  const chunks: string[] = [];
  let cur = "";
  for (const sentence of sentences) {
    const pieces = sentence.length > maxLen ? hardSplit(sentence, maxLen) : [sentence];
    for (const piece of pieces) {
      if (!piece) continue;
      if (!cur) {
        cur = piece;
      } else if (cur.length + 1 + piece.length <= maxLen) {
        cur = cur + " " + piece;
      } else {
        chunks.push(cur);
        cur = piece;
      }
    }
  }
  if (cur) chunks.push(cur);
  return chunks.filter((c) => c.length > 0);
}

/** Rough word count (for progress). */
export function wordCount(text: string): number {
  const n = normalizeForSpeech(text);
  return n ? n.split(/\s+/).length : 0;
}
