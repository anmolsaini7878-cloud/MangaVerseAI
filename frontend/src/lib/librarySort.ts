// Library sorting / filtering (pure, unit-tested).
export interface LibraryBook {
  manga_id: string;
  title: string;
  favorite?: boolean;
  hidden?: boolean;
  progress_percent: number;
  last_opened_at: string | null;
  created_at: string | null;
}

export const SORTS = {
  recent: "Recently read",
  added: "Recently added",
  title: "Title A–Z",
  progress: "Most progress",
  unread: "Least progress",
} as const;
export type SortKey = keyof typeof SORTS;
export type LibraryFilter = "all" | "favorites" | "in_progress" | "finished" | "hidden";

const ts = (s: string | null) => (s ? Date.parse(s) || 0 : 0);

export function sortBooks<T extends LibraryBook>(books: T[], key: SortKey, favoritesFirst = true): T[] {
  const cmp: Record<SortKey, (a: T, b: T) => number> = {
    recent: (a, b) => ts(b.last_opened_at) - ts(a.last_opened_at),
    added: (a, b) => ts(b.created_at) - ts(a.created_at),
    title: (a, b) => a.title.localeCompare(b.title, undefined, { sensitivity: "base", numeric: true }),
    progress: (a, b) => b.progress_percent - a.progress_percent,
    unread: (a, b) => a.progress_percent - b.progress_percent,
  };
  return books.slice().sort((a, b) => {
    if (favoritesFirst && !!a.favorite !== !!b.favorite) return a.favorite ? -1 : 1;
    // Stable, deterministic tie-break by title.
    return cmp[key](a, b) || a.title.localeCompare(b.title, undefined, { sensitivity: "base", numeric: true });
  });
}

export function filterBooks<T extends LibraryBook>(books: T[], filter: LibraryFilter, query: string): T[] {
  const q = query.trim().toLowerCase();
  return books.filter((b) => {
    if (filter === "hidden" ? !b.hidden : b.hidden) return false;
    if (filter === "favorites" && !b.favorite) return false;
    if (filter === "in_progress" && !(b.progress_percent > 0 && b.progress_percent < 100)) return false;
    if (filter === "finished" && b.progress_percent < 100) return false;
    return !q || b.title.toLowerCase().includes(q);
  });
}
