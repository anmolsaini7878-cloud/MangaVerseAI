// Where a story continues after a refresh or restart.
//
// The place used to be only an index into the NARRATED pages. When Gemini
// failed and pages went by without narration, that index pointed past the end
// and the story opened at page 1 (22 Dec). Now the page number is saved too.
export interface SavedPlace { current_segment: number; current_page?: number | null }

/** Index into `pages` (page numbers of the segments, ascending). */
export function placeToResume(saved: SavedPlace, pages: number[]): number {
  if (!pages.length) return 0;
  const page = saved.current_page;
  if (typeof page === "number" && page >= 1) {
    let at = 0;
    pages.forEach((p, i) => { if (p <= page) at = i; }); // that page, or the last narrated one before it
    return at;
  }
  if (saved.current_segment < 0) return 0;
  return Math.min(saved.current_segment, pages.length - 1); // saved before 22 Dec
}
