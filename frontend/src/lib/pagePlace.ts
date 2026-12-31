// The words at the top of a page of a book, counted in letters of their
// paragraph: another font, width or page mode moves them, never their number.
import { lettersOf } from "./heard";

const LETTER = /[\p{L}\p{M}\p{N}]/u;

function* textNodes(els: HTMLElement[]): Generator<Text> {
  for (const el of els) {
    const walk = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    for (let n = walk.nextNode(); n; n = walk.nextNode()) if (n.parentElement?.closest("[data-para]") === el) yield n as Text;
  }
}
export const lettersIn = (els: HTMLElement[]): number => { let n = 0; for (const t of textNodes(els)) n += lettersOf(t.data).length; return n; };

/** Where letter `n` (from 0) of a paragraph is on the screen. */
export function letterRect(els: HTMLElement[], n: number): DOMRect | null {
  let left = Math.max(0, n), last: Text | null = null;
  for (const t of textNodes(els)) {
    const count = lettersOf(t.data).length;
    if (!count) continue;
    last = t;
    if (left >= count) { left -= count; continue; }
    let i = 0;
    for (const ch of t.data) { if (LETTER.test(ch) && (left -= ch.length) < 0) break; i += ch.length; }
    return rectOf(t, i);
  }
  return last ? rectOf(last, last.data.trimEnd().length - 1) : null;
}
function rectOf(t: Text, i: number): DOMRect | null {
  const r = document.createRange();
  r.setStart(t, Math.max(0, Math.min(i, t.data.length - 1)));
  r.setEnd(t, Math.max(0, Math.min(i, t.data.length - 1)) + 1);
  return r.getClientRects()[0] ?? null;
}

/** The first letter of the paragraph for which `reached` holds (it holds for
 *  every later one, too); the number of letters when it holds for none. */
export function firstLetter(els: HTMLElement[], total: number, reached: (r: DOMRect) => boolean): number {
  let lo = 0, hi = total;
  while (lo < hi) {
    const mid = (lo + hi) >> 1, r = letterRect(els, mid);
    if (r && reached(r)) hi = mid; else lo = mid + 1;
  }
  return lo;
}
