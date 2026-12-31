// Vertical (webtoon) reading: which page is being read, and staying on the page
// that was asked for while the pictures above it are still loading.

export interface PageBox { page: number; top: number; bottom: number }

/** Part of the view height at which a page counts as the one being read. */
export const READ_LINE = 0.35;

/** The page under the reading line. `boxes` are in page order, measured from
 *  the top of the view. Between two pages (the gap) it is the one above. */
export function pageAtLine(boxes: readonly PageBox[], line: number): number | null {
  if (!boxes.length) return null;
  let lo = 0, hi = boxes.length - 1, found = 0;
  while (lo <= hi) {
    const mid = (lo + hi) >> 1;
    if (boxes[mid].top <= line) { found = mid; lo = mid + 1; } else hi = mid - 1;
  }
  return boxes[found].page;
}

/** A page that was asked for (saved place, Next, page number, narration) is
 *  held until the reader scrolls: pictures loading above it move the strip, and
 *  that movement must never be taken for reading another page. */
export class ScrollHold {
  private goal: number | null = null;
  private movedAt = 0;
  /** The app is scrolling to `page` now. */
  hold(page: number, now: number): void { this.goal = page; this.movedAt = now; }
  /** The strip was put back onto the held page. */
  moved(now: number): void { this.movedAt = now; }
  /** The reader touched the wheel, the screen, the scroll bar or a key. */
  release(): void { this.goal = null; }
  get page(): number | null { return this.goal; }
  /** May a scroll event change the page? Not while a page is held, except when
   *  nothing of ours has moved for a while (then somebody else scrolled). */
  allows(now: number, quietMs = 1200): boolean {
    if (this.goal === null) return true;
    if (now - this.movedAt < quietMs) return false;
    this.goal = null;
    return true;
  }
}
