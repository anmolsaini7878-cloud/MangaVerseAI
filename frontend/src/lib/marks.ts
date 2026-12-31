// Selected text and its marks: pure helpers.

export interface Piece { text: string; marks: string[] }

/** A paragraph cut where marked words begin and end. Words that are no longer
 *  there (another translation is shown) simply mark nothing. */
export function pieces(text: string, marks: { id: string; quote: string }[]): Piece[] {
  const found = marks.filter((m) => m.quote).map((m) => ({ id: m.id, from: text.indexOf(m.quote), to: text.indexOf(m.quote) + m.quote.length }))
    .filter((m) => m.from >= 0);
  if (!found.length) return [{ text, marks: [] }];
  const cuts = [...new Set([0, text.length, ...found.flatMap((m) => [m.from, m.to])])].sort((a, b) => a - b);
  return cuts.slice(1).map((to, i) => ({ text: text.slice(cuts[i], to), marks: found.filter((m) => m.from <= cuts[i] && m.to >= to).map((m) => m.id) }));
}

/** The lines around a place, nearest first when it gets too long. */
export function around(lines: string[], i: number, before = 3, after = 2, max = 2800): string {
  let from = i, to = i, size = (lines[i] ?? "").length;
  for (let d = 1; d <= Math.max(before, after); d++) {
    if (d <= before && from > 0 && size + lines[from - 1].length <= max) size += lines[--from].length;
    if (d <= after && to < lines.length - 1 && size + lines[to + 1].length <= max) size += lines[++to].length;
  }
  return lines.slice(from, to + 1).join("\n").slice(0, max);
}

/** Where a box of this size fits near the selection, always inside the window. */
export function nearby(sel: { left: number; top: number; bottom: number }, box: { w: number; h: number }, win: { w: number; h: number }) {
  const below = sel.bottom + 8 + box.h <= win.h;
  const top = below ? sel.bottom + 8 : Math.max(8, sel.top - 8 - box.h);
  return { left: Math.max(8, Math.min(sel.left, win.w - box.w - 8)), top: Math.max(8, Math.min(top, win.h - box.h - 8)) };
}
