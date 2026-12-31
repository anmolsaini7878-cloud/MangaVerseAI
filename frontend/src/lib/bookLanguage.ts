/**
 * Per-book source language (what the book is written in). The owner's choice
 * is saved with the book; the backend uses it for Auto OCR and Re-run OCR.
 * Latin text alone is never treated as English (see backend/book_language.py).
 */
export interface BookLanguageOption { code: string; label: string; ocr_lang: string }
export interface BookLanguageResolved {
  code: string; label: string; ocr_lang: string; source: "you" | "book"; exact: boolean; note: string;
}
export interface BookLanguageState {
  choice: string | null;
  resolved: BookLanguageResolved | null;
  options: BookLanguageOption[];
}

/** Every Tesseract language an option needs is installed. */
export function bookLanguageInstalled(o: BookLanguageOption, installed: string[]): boolean {
  return o.ocr_lang.split("+").every((l) => installed.includes(l));
}

/** One honest line for the page: where the book language comes from. */
export function bookLanguageStatus(s: BookLanguageState | null): string {
  if (!s || !s.resolved) return "Book language: not set — each page's language is found automatically.";
  if (s.resolved.source === "you") return `Book language: ${s.resolved.label} (set by you).`;
  return `Book language: ${s.resolved.label} (from the book's own language tag or text).`;
}

/** One page's source language (books that mix languages); see backend/book_language.resolve_source. */
export interface PageLanguageState {
  page: number;
  choice: string | null;
  resolved: { source_language: string | null; family: string | null; level: string | null; evidence: string };
  options: BookLanguageOption[];
}

const LEVEL_WORDS: Record<string, string> = {
  page_choice: "set by you for this page",
  book_choice: "set by you for this book",
  import: "from the book's own language tag or text",
};

/** One honest line: the language narration and OCR use for this page, and why. */
export function pageLanguageStatus(s: PageLanguageState | null): string {
  if (!s) return "";
  const r = s.resolved;
  const label = s.options.find((o) => o.code === r.source_language)?.label;
  if (!r.source_language || !label) {
    if (r.family === "zh") return "Page language: Chinese, script not confirmed (set the book or page language to choose Simplified or Traditional).";
    return "Page language: unknown — narration is not told a source language.";
  }
  const why = (r.level && LEVEL_WORDS[r.level]) || `from ${r.evidence}`;
  return `Page language: ${label} (${why}).`;
}
