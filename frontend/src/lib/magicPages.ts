// Magic Copy-Paste reading: pages, and which picture to prepare next.
// Pure functions (unit-tested in magicPages.test.ts).

export interface PageUnit { id: string; kind: string }

const isPicture = (u: PageUnit) => u.kind === "image" || u.kind === "image_ref";

/** Unit index where each page starts. A page is one picture (captured, or a
 *  missing one: its place is kept) with the text after it; text before the
 *  first picture belongs to page 1. With no pictures, the chapter is one page. */
export function pageStarts(units: PageUnit[]): number[] {
  const starts: number[] = [];
  units.forEach((u, i) => { if (isPicture(u)) starts.push(i); });
  if (!starts.length) return [0];
  starts[0] = 0;
  return starts;
}

/** Everything on page `page`, in reading order: what the page view shows. All
 *  pages together are the whole chapter, each part exactly once (28 Dec: only
 *  the part being read was shown, so a heading before the first picture hid
 *  that picture until the heading had been read). */
export function pageUnits<T extends PageUnit>(units: T[], starts: number[], page: number): T[] {
  return units.slice(starts[page] ?? 0, starts[page + 1] ?? units.length);
}

/** 0-based page that contains unit `idx`. */
export function pageOf(starts: number[], idx: number): number {
  let p = 0;
  for (let k = 0; k < starts.length; k++) if (starts[k] <= idx) p = k;
  return p;
}

/** The next captured picture to prepare in the background, in reading order:
 *  the picture being read (or the next one) and up to `ahead` pictures after
 *  it, one at a time. `requested` holds pictures already asked for (finished
 *  or still running). "wait": everything in the window is asked for, more
 *  pictures follow; "done": nothing left to prepare. */
export function nextPictureToPrepare(units: PageUnit[], currentIdx: number, requested: Set<string>, ahead: number): string | "wait" | "done" {
  const pics = units.slice(Math.max(0, currentIdx)).filter((u) => u.kind === "image");
  const window = pics.slice(0, ahead + 1);
  const todo = window.find((u) => !requested.has(u.id));
  if (todo) return todo.id;
  return pics.length > window.length ? "wait" : "done";
}

/** "Not read aloud" summary, one entry per reason with its count (20 Dec: a
 *  Korean chapter mixed "text read, needs translation" and "no text found"
 *  into one line, so readable text looked unreadable). */
export function notSpokenSummary(items: { why: string }[]): string {
  const counts = new Map<string, number>();
  for (const x of items) counts.set(x.why, (counts.get(x.why) ?? 0) + 1);
  return [...counts].map(([why, n]) => `${n} × ${why}`).join("; ");
}

/** How many pictures one request may cover. Also the picture the listener is
 *  waiting for brings the next ones along (24 Dec): the answer is read while it
 *  arrives and every picture is handed over as soon as its own part is there,
 *  so its company costs it no waiting. Without AI there is no request. */
export function pictureGroupFor(ai: boolean, group: number): number {
  return ai ? Math.max(1, Math.min(8, Math.floor(group))) : 1;
}

/** What narration will say after unit `i`, so its voice can be prepared
 *  while unit `i` is being read (Story Mode prepares the next page the same
 *  way). `textOf(u)`: the unit's final spoken text; null = known to be silent
 *  (skipped); undefined = not known yet (a picture still being read, or a
 *  place where reading will stop). Nothing past an unknown unit is guessed,
 *  so only the text that really comes next is ever prepared.
 *  - { text, id }: that text is next
 *  - { wait: id }: unit `id` decides it once it is ready
 *  - null: nothing more will be said */
export function nextSpokenText(
  units: PageUnit[], i: number, textOf: (u: PageUnit) => string | null | undefined,
): { id: string; text: string } | { wait: string } | null {
  for (let j = i + 1; j < units.length; j++) {
    const u = units[j];
    if (u.kind === "image_ref") continue; // a missing picture is never spoken
    const t = textOf(u);
    if (t === undefined) return { wait: u.id };
    if (t && t.trim()) return { id: u.id, text: t };
  }
  return null;
}

/** How a picture is fitted: the screen height left under the reader's
 *  controls (CSS length) and the zoom (1 = fit). */
export type Fit = { maxH: string; zoom: number };

/** CSS width of a picture; its height follows from its own shape (never
 *  stretched). Strip (webtoon): the column width. Pages: as large as fits the
 *  column AND the screen height left under the controls, never above its own
 *  size (like the Manga Reader's single page). Times the zoom. */
export function pictureWidth(w: number | null | undefined, h: number | null | undefined, strip: boolean | undefined, fit: Fit | undefined): string {
  const z = fit?.zoom ?? 1;
  if (strip || !fit) return `calc(100% * ${z})`;
  if (!w || !h) return `calc(min(100%, ${fit.maxH}) * ${z})`;
  return `calc(min(100%, ${w}px, ${fit.maxH} * ${+(w / h).toFixed(4)}) * ${z})`;
}

/** May the picture at `start` be asked for while the chapter's text is still
 *  being prepared (20 Dec)? Only a real picture with no text or heading before
 *  it, so its narration context is the same either way. */
export function firstPictureEarly(units: PageUnit[], start: number): boolean {
  const u = units[start];
  if (!u || u.kind !== "image") return false;
  return !units.slice(0, start).some((x) => x.kind === "text" || x.kind === "heading");
}
