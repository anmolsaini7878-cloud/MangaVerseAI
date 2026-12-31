// Books Reader API. Separate from the manga Library endpoints.
import { absoluteApiUrl } from "./apiClient";
import type { BookLayout, ChapterView, PdfLine } from "../lib/bookView";

export interface BookProgress extends BookPlace {
  updated_at: string;
}

export interface BookSummary {
  book_id: string;
  title: string;
  author: string;
  language: string;
  format: string;
  chapter_count: number;
  word_count: number;
  imported_at: string | null;
  progress: BookProgress | null;
  /** Text taken under a PDF's accessibility-only permission: read and narrate only. */
  accessibility_only?: boolean;
  /** How far the reader is, in letters read. */
  percent?: number | null;
}

export interface BookDetail extends BookSummary {
  chapters: { index: number; title: string; paragraph_count: number; chars?: number }[];
}

export interface BookChapter {
  index: number;
  title: string;
  paragraphs: string[];
  chapter_count: number;
}

async function json<T>(res: Response): Promise<T> {
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* keep the status text */
    }
    throw new Error(detail);
  }
  return res.json() as Promise<T>;
}

export async function listBooks(): Promise<BookSummary[]> {
  return (await json<{ books: BookSummary[] }>(await fetch(absoluteApiUrl("/api/books")))).books;
}

export async function importBook(file: File): Promise<BookSummary & { created: boolean }> {
  const form = new FormData();
  form.append("file", file);
  return json(await fetch(absoluteApiUrl("/api/books/import"), { method: "POST", body: form }));
}

export async function importBookText(text: string, title: string, html = ""): Promise<BookSummary & { created: boolean }> {
  // ``html``: the clipboard's HTML, so headings, paragraphs and chapters are kept
  // (the server only reads it as text; nothing in it is fetched or run).
  return json(await fetch(absoluteApiUrl("/api/books/import-text"), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ text, title, html: html.length <= 8 * 1024 * 1024 ? html : "" }),
  }));
}

export async function getBook(bookId: string): Promise<BookDetail> {
  return json(await fetch(absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}`)));
}

export async function getChapter(bookId: string, index: number): Promise<BookChapter> {
  return json(await fetch(absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}/chapters/${index}`)));
}

/** Moved to Recently deleted; nothing is erased. */
export const deleteBook = async (bookId: string) =>
  json<{ title: string }>(await fetch(absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}`), { method: "DELETE" }));

const url = (bookId: string, rest: string) => absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}/${rest}`);
export const coverUrl = (bookId: string) => url(bookId, "cover");
export const pdfPageUrl = (bookId: string, page: number, width: number) => url(bookId, `pdf/${page}/image?w=${width}`);

export async function getLayout(bookId: string): Promise<BookLayout> { return json(await fetch(url(bookId, "layout"))); }
export async function getChapterView(bookId: string, index: number): Promise<ChapterView> { return json(await fetch(url(bookId, `view/${index}`))); }
export async function getPdfLines(bookId: string, page: number): Promise<PdfLine[]> {
  return (await json<{ lines: PdfLine[] }>(await fetch(url(bookId, `pdf/${page}/lines`)))).lines;
}

export interface SearchHit { chapter: number; paragraph: number; title: boolean; before: string; match: string; after: string }
/** Every place the words occur in; searched on this computer. */
export async function searchBook(bookId: string, q: string, signal?: AbortSignal): Promise<{ total: number; hits: SearchHit[] }> {
  return json(await fetch(url(bookId, `search?q=${encodeURIComponent(q)}`), { signal }));
}

export interface SectionTranslation {
  ok: boolean;
  paragraphs?: string[];
  same_language?: boolean;
  cached?: boolean;
  error?: string;
  error_code?: string;
  retry_after_s?: number | null;
  /** Held back in MangaVerse: Gemini was not asked. */
  not_sent?: boolean;
  stats?: { requests: number; cached_batches: number; batches: number; input_tokens: number; output_tokens: number };
}

import type { AskPriority } from "../lib/geminiRecovery";

/** Translation of one section. cachedOnly never sends a Gemini request. */
export async function translateSection(bookId: string, index: number, target: string, cachedOnly = false,
  priority: AskPriority = "now", session?: string): Promise<SectionTranslation> {
  return json(await fetch(absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}/chapters/${index}/translate`), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ target, cached_only: cachedOnly, ...(priority === "now" ? {} : { priority }), ...(session ? { session } : {}) }),
  }));
}

/** Finished paragraphs of a translation that is being made right now (null = not
 *  there yet). Only looks: no Gemini request. */
export async function arrivedParagraphs(bookId: string, index: number, target: string): Promise<(string | null)[]> {
  const r = await fetch(absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}/chapters/${index}/translate/arrived?target=${encodeURIComponent(target)}`));
  return (await json<{ paragraphs: (string | null)[] }>(r)).paragraphs;
}

/** Where a book is read: the paragraph; how far it was heard (`offset` into the
 *  text whose `check` this is, lib/heard); and the words at the top of the page
 *  (letters into a paragraph, of how many), which no layout can move. */
export interface BookPlace {
  chapter: number; paragraph: number; offset?: number; check?: string;
  view?: { paragraph: number; at: number; of: number; page?: number } | null;
}

export async function saveBookProgress(bookId: string, place: BookPlace & { client_ts: number }, leaving = false): Promise<void> {
  await fetch(absoluteApiUrl(`/api/books/${encodeURIComponent(bookId)}/progress`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    keepalive: leaving,
    body: JSON.stringify(place),
  }).catch(() => undefined); // best effort: reading never stops for a save
}

export interface BookPronEntry { id?: string; term: string; say_as: string; source_language?: string; voice?: "hi" | "en" | null; context?: string | null }

export interface BookPronunciations {
  user: BookPronEntry[];
  auto: BookPronEntry[];
  /** English-letter respellings for the English voice (only names English would misread). */
  auto_en?: BookPronEntry[];
  source_language: string | null;
  evidence: string[];
  note: string;
}

export async function getBookPronunciations(bookId: string): Promise<BookPronunciations> {
  const r = await fetch(absoluteApiUrl(`/api/books/${bookId}/pronunciations`));
  if (!r.ok) throw new Error(`Could not load names (${r.status})`);
  return r.json();
}

export async function addBookPronunciation(bookId: string, term: string, sayAs: string, voice: "hi" | "en" | null = null): Promise<BookPronEntry> {
  const r = await fetch(absoluteApiUrl(`/api/books/${bookId}/pronunciations`), {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ term, say_as: sayAs, voice }),
  });
  if (!r.ok) throw new Error((await r.json().catch(() => null))?.detail ?? `Could not save (${r.status})`);
  return r.json();
}

export async function deleteBookPronunciation(bookId: string, id: string): Promise<void> {
  const r = await fetch(absoluteApiUrl(`/api/books/${bookId}/pronunciations/${id}`), { method: "DELETE" });
  if (!r.ok) throw new Error(`Could not delete (${r.status})`);
}
