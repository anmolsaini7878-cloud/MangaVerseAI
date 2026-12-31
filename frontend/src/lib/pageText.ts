// The text of a page that is read aloud without AI, for Story Mode and the Manga
// Reader. A page whose text was never recognised is recognised now, on this PC
// (backend story_page_text); it is never taken for a page without text.
export interface PageText<T> {
  state: "text" | "no_text" | "other_language" | "not_read";
  segment: T | null;
}

export function pageTexts<T>(ask: (page: number) => Promise<PageText<T>>) {
  const asked = new Map<number, Promise<PageText<T>>>();
  return {
    /** Never rejects: a page that could not be asked for is "not_read" (asked again next time). */
    get(page: number): Promise<PageText<T>> {
      let p = asked.get(page);
      if (!p) {
        p = ask(page).catch(() => ({ state: "not_read" as const, segment: null }))
          .then((r) => { if (r.state === "not_read") asked.delete(page); return r; });
        asked.set(page, p);
      }
      return p;
    },
  };
}

export type PageTexts<T> = ReturnType<typeof pageTexts<T>>;

/** How long a page without text stays on the screen before reading goes on. */
export const NO_TEXT_PAGE_DWELL_MS = 2500;
