// Which AI story page to prepare next (pure, unit-tested).
//
// The page being read comes first, then the pages right after it, never more
// than `ahead` pages in front of the reader (each page is one free-tier Gemini
// request, so nothing is generated far ahead "just in case").

export interface PrefetchInput {
  currentPage: number;
  totalPages: number;
  prepared: { has(page: number): boolean };
  ahead: number;
}

/** A page number to generate now, "wait" (enough is ready), or "done". */
export function nextAiPageToPrepare({ currentPage, totalPages, prepared, ahead }: PrefetchInput): number | "wait" | "done" {
  if (totalPages <= 0) return "done";
  const from = Math.min(Math.max(1, currentPage), totalPages);
  const to = Math.min(totalPages, from + Math.max(0, ahead));
  for (let p = from; p <= to; p++) if (!prepared.has(p)) return p;
  for (let p = 1; p <= totalPages; p++) if (!prepared.has(p)) return "wait"; // reader may still go there
  return "done";
}
