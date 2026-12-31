// Pure reader navigation rules (unit-tested in readerNav.test.ts).
export type Direction = "ltr" | "rtl";
export type ReaderMode = "single" | "double" | "vertical";
export type NavAction = "next" | "prev" | null;

/** Pages to move per step: a double-page spread advances by two. */
export function stepFor(mode: ReaderMode): number {
  return mode === "double" ? 2 : 1;
}

/** Arrow keys follow the reading direction: in RTL manga, Left = next page. */
export function keyAction(key: string, direction: Direction): NavAction {
  if (key === "ArrowLeft") return direction === "rtl" ? "next" : "prev";
  if (key === "ArrowRight") return direction === "rtl" ? "prev" : "next";
  if (key === " " || key === "PageDown") return "next";
  if (key === "PageUp") return "prev";
  return null;
}

/**
 * Horizontal swipe → page turn. Swiping left reveals the next page in LTR;
 * in RTL the next page is to the left, so swiping right turns forward.
 * Mostly-vertical gestures (scrolling) and short drags are ignored.
 */
export function swipeAction(dx: number, dy: number, direction: Direction, minDistance = 50): NavAction {
  if (Math.abs(dx) < minDistance || Math.abs(dx) < Math.abs(dy) * 1.5) return null;
  const forward = direction === "rtl" ? dx > 0 : dx < 0;
  return forward ? "next" : "prev";
}

export function clampPage(page: number, total: number, mode: ReaderMode = "single"): number {
  const max = Math.max(1, total);
  let p = Math.max(1, Math.min(max, Math.round(page) || 1));
  // A spread starts on an odd page (1-2, 3-4, …) so steps of two stay aligned.
  if (mode === "double" && p > 1 && p % 2 === 0) p -= 1;
  return p;
}

/** The page after the view was changed. Two pages side by side start on the odd one, so
 *  page 2 becomes the pair 1-2; ``from`` remembers that it was page 2. Back in one page
 *  or scrolling, without a page turned in between, it is page 2 again (it was page 1,
 *  and that was saved as the reader's place). */
export function alignPage(page: number, total: number, mode: ReaderMode, from: number | null): { page: number; from: number | null } {
  const to = clampPage(page, total, mode);
  if (mode === "double") return { page: to, from: to !== page ? page : from !== null && clampPage(from, total, mode) === to ? from : null };
  return { page: from !== null && from === to + 1 ? clampPage(from, total, mode) : to, from: null };
}

/** The page number after narration goes on to page `next`: the second page of a
 *  pair is on the screen already, so nothing is turned there. */
export function turnedTo(cur: number, next: number, total: number, mode: ReaderMode): number {
  return mode === "double" && next === cur + 1 && cur % 2 === 1 ? cur : clampPage(next, total, mode);
}

export interface Rect { left: number; top: number; width: number; height: number }

/** Convert a drag between two client points into a normalized region of the image box. */
export function toRegion(
  a: { x: number; y: number },
  b: { x: number; y: number },
  box: Rect,
): { x: number; y: number; w: number; h: number } | null {
  if (box.width <= 0 || box.height <= 0) return null;
  const clamp01 = (v: number) => Math.max(0, Math.min(1, v));
  const x1 = clamp01((Math.min(a.x, b.x) - box.left) / box.width);
  const y1 = clamp01((Math.min(a.y, b.y) - box.top) / box.height);
  const x2 = clamp01((Math.max(a.x, b.x) - box.left) / box.width);
  const y2 = clamp01((Math.max(a.y, b.y) - box.top) / box.height);
  const w = x2 - x1;
  const h = y2 - y1;
  if (w < 0.02 || h < 0.02) return null; // too small to be a deliberate selection
  const r = (v: number) => Math.round(v * 10000) / 10000;
  return { x: r(x1), y: r(y1), w: r(w), h: r(h) };
}
