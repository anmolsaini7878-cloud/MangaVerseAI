import type { ScriptPart } from "../lib/delivery";
import type { PageText } from "../lib/pageText";
// Story mode API client — page-synchronized narration built from actual OCR text.
// No AI/LLM provider; every segment retains its source page reference.
// When an LLM/VLM provider is configured, AI-generated story segments are available.

import { joinApiUrl } from "../lib/url";

const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ?? ""; // same-origin via the Vite /api proxy

export interface AIStorySegment {
  segment_id: string;
  manga_id: string;
  chapter_id: string | null;
  page_number: number;
  panel_id: string | null;
  panel_box: { left: number; top: number; right: number; bottom: number } | null;
  title: string;
  narration: string;
  dialogue: string;
  characters: any[];
  actions: any[];
  expressions: any[];
  scene_transition: boolean;
  important_objects: any[];
  source: string;
  language: string;
  order: number;
  duration_seconds: number | null;
  created_at: string | null;
  updated_at: string | null;
  model_id: string | null;
  generation_config: any;
}

export interface AiStoryStatus {
  available: boolean;
  name: string;
  description: string;
  providerType: string;
  notes: string[];
}

export async function request(
  path: string,
  { method = "GET", body, keepalive }: { method?: string; body?: any; keepalive?: boolean } = {},
): Promise<Response> {
  const init: RequestInit = { method, keepalive, headers: { "Content-Type": "application/json" } };
  if (body !== undefined) {
    init.body = JSON.stringify(body);
  }
  return fetch(resolveApiUrl(path), init);
}

/**
 * Build a backend URL exactly once.
 *
 * Callers pass either a backend-relative path ("/api/story/...") or an already
 * absolute URL ("http://127.0.0.1:8000/api/..."). Prepending API_BASE to an
 * absolute URL produced "http://127.0.0.1:8000http://127.0.0.1:8000/..."
 * which is what made Story Mode requests 404.
 */
export function resolveApiUrl(path: string): string {
  return joinApiUrl(API_BASE, path);
}

export async function asJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const body = await resp.json();
      if (body && typeof body.detail === "string") detail = body.detail;
      else if (body && body.detail) detail = JSON.stringify(body.detail);
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  if (resp.status === 204) return null as unknown as T;
  return (await resp.json()) as T;
}

export interface StorySegment {
  /** Saved narration-order warnings for this page (AI narration only). */
  order_check?: string[];
  /** Every check saved with this page's narration (backend warning_list). */
  warnings?: string[];
  segment_id: string;
  manga_id: string;
  chapter_id: string | null;
  page_number: number;
  panel_id: string | null;
  panel_box: { left: number; top: number; right: number; bottom: number } | null;
  text: string;
  source: string;
  language: string;
  order: number;
  duration_seconds: number | null;
  created_at: string | null;
  updated_at: string | null;
  // Optional AI-narration extras (populated when source === "ai").
  dialogue?: string;
  characters?: string[];
  /** Narrator/dialogue parts for performed playback (AI narration only). */
  script?: ScriptPart[];
  style?: string;
  /** Why reading stopped at this page (set in this window only). */
  why?: string;
  /** Its text could not be recognised (it may work the next time). */
  unread?: boolean;
}

export interface StoryMemory {
  manga_id: string;
  characters: any[];
  events: any[];
  timeline: any[];
  important_objects: any[];
  updated_at: string | null;
}

export interface StoryProgress {
  manga_id: string;
  chapter_id: string | null;
  current_segment: number;
  current_page?: number | null;
  total_segments: number;
  completed: boolean;
  last_segment_at: string | null;
  /** How far current_page's text was heard, and which text that was (lib/heard). */
  text_offset?: number | null;
  text_check?: string | null;
  client_ts?: number | null;
}

export interface AiStorySegment {
  segment_id: string;
  manga_id: string;
  chapter_id: string | null;
  page_number: number;
  panel_id: string | null;
  panel_box: { left: number; top: number; right: number; bottom: number } | null;
  title: string;
  narration: string;
  dialogue: string;
  characters: any[];
  actions: any[];
  expressions: any[];
  scene_transition: boolean;
  important_objects: any[];
  source: string;
  language: string;
  order: number;
  duration_seconds: number | null;
  created_at: string | null;
  updated_at: string | null;
  model_id: string | null;
  generation_config: any;
}

export async function listStorySegments(
  mangaId: string,
  chapterId?: string | null,
): Promise<StorySegment[]> {
  const url = chapterId
    ? `${API_BASE}/api/story/session/${mangaId}/segments?chapter_id=${encodeURIComponent(chapterId)}`
    : `${API_BASE}/api/story/session/${mangaId}/segments`;
  return asJson<StorySegment[]>(await request(url));
}

/** One page's own text for reading without AI; recognised now (on this PC) when
 *  that was never done. See backend story_page_text. */
export async function getStoryPageText(mangaId: string, page: number, lang: string, chapterId?: string | null): Promise<PageText<StorySegment>> {
  const q = `lang=${encodeURIComponent(lang)}${chapterId ? `&chapter_id=${encodeURIComponent(chapterId)}` : ""}`;
  return asJson<PageText<StorySegment>>(await request(`${API_BASE}/api/story/session/${mangaId}/page-text/${page}?${q}`, { method: "POST" }));
}

export async function getStorySegment(
  mangaId: string,
  pageNumber: number,
): Promise<StorySegment | null> {
  try {
    return asJson<StorySegment>(
      await request(`${API_BASE}/api/story/session/${mangaId}/segments/${pageNumber}`),
    );
  } catch {
    return null;
  }
}

export async function generateStorySegments(
  mangaId: string,
  { chapterId, lang = "en" }: { chapterId?: string | null; lang?: string } = {},
): Promise<StorySegment[]> {
  const url = `${API_BASE}/api/story/session/${mangaId}/segments/generate?lang=${encodeURIComponent(
    lang,
  )}${chapterId ? `&chapter_id=${encodeURIComponent(chapterId)}` : ""}`;
  return asJson<StorySegment[]>(await request(url, { method: "POST" }));
}

export async function getStoryProgress(mangaId: string): Promise<StoryProgress | null> {
  // A failure is thrown, not returned as "no place saved" (lib/savedPlace.ts).
  return asJson<StoryProgress | null>(await request(`${API_BASE}/api/story/progress/${mangaId}`));
}

export async function saveStoryProgress(
  mangaId: string,
  progress: StoryProgress,
  leaving = false,
): Promise<StoryProgress> {
  return asJson<StoryProgress>(
    await request(`${API_BASE}/api/story/progress/${mangaId}`, { method: "POST", body: progress, keepalive: leaving }),
  );
}

export async function getStoryMemory(mangaId: string): Promise<StoryMemory | null> {
  try {
    return asJson<StoryMemory>(await request(`${API_BASE}/api/story/memory/${mangaId}`));
  } catch {
    return null;
  }
}

export async function rebuildStoryMemory(mangaId: string): Promise<{
  manga_id: string;
  page_count: number;
  rebuilt_at: string | null;
  source_note: string;
}> {
  return asJson(
    await request(`${API_BASE}/api/story/memory/${mangaId}/rebuild`, { method: "POST" }),
  );
}

// ---- AI Story endpoints ----

export async function getAiStoryStatus(): Promise<AiStoryStatus> {
  try {
    // The backend speaks snake_case (`provider_type`); normalise it into the
    // camelCase shape the frontend context consumes.
    const raw = await asJson<
      Partial<AiStoryStatus> & { provider_type?: string }
    >(await request(`${API_BASE}/api/story/ai/status`));
    return {
      available: raw.available === true,
      name: raw.name ?? "unavailable",
      description: raw.description ?? "AI story status unavailable.",
      providerType: raw.providerType ?? raw.provider_type ?? "unknown",
      notes: raw.notes ?? [],
    };
  } catch {
    return {
      available: false,
      name: "error",
      description: "Failed to check AI story status.",
      providerType: "unknown",
      notes: ["Could not connect to backend to check AI status."],
    };
  }
}

export async function aiRebuildStoryMemory(
  mangaId: string,
): Promise<{
  success: boolean;
  message: string;
  rebuilt_segments: number;
  source_note: string;
}> {
  try {
    return asJson<{
      success: boolean;
      message: string;
      rebuilt_segments: number;
      source_note: string;
    }>(
      await request(
        `${API_BASE}/api/story/ai/rebuild-memory?manga_id=${encodeURIComponent(mangaId)}`,
        { method: "POST" },
      ),
    );
  } catch {
    return {
      success: false,
      message: "Failed to rebuild AI story memory.",
      rebuilt_segments: 0,
      source_note: "",
    };
  }
}

export async function getAiChapterContext(
  mangaId: string,
  chapterId: string,
): Promise<{
  manga_id: string;
  chapter_id: string;
  page_count: number;
  pages: Record<number, string>;
  segment_count: number;
  source: string;
  note: string;
}> {
  try {
    return asJson<{
      manga_id: string;
      chapter_id: string;
      page_count: number;
      pages: Record<number, string>;
      segment_count: number;
      source: string;
      note: string;
    }>(await request(`${API_BASE}/api/story/ai/chapter-context/${mangaId}/${chapterId}`));
  } catch {
    return {
      manga_id: mangaId,
      chapter_id: chapterId,
      page_count: 0,
      pages: {},
      segment_count: 0,
      source: "error",
      note: "Failed to fetch chapter context.",
    };
  }
}

// Generate a single AI story segment for a page
export async function generateAiStorySegment(
  mangaId: string,
  chapterId: string | null,
  pageNumber: number,
  lang: string = "en",
): Promise<AiStorySegment> {
  try {
    // Backend contract: ids are query parameters, page_number/lang are body fields.
    const query = new URLSearchParams({ manga_id: mangaId });
    if (chapterId) query.set("chapter_id", chapterId);
    return asJson<AiStorySegment>(
      await request(`${API_BASE}/api/story/ai/generate-segment?${query.toString()}`, {
        method: "POST",
        body: {
          page_number: pageNumber,
          lang,
        },
      }),
    );
  } catch {
    // Return fallback segment marking AI unavailable
    return {
      segment_id: crypto.randomUUID(),
      manga_id: mangaId,
      chapter_id: chapterId,
      page_number: pageNumber,
      panel_id: null,
      panel_box: null,
      title: "",
      narration:
        "AI story understanding unavailable — no LLM provider configured. " +
        "This page's story cannot be generated without an AI provider.",
      dialogue: "",
      characters: [],
      actions: [],
      expressions: [],
      scene_transition: false,
      important_objects: [],
      source: "ocr",
      language: lang,
      order: 0,
      duration_seconds: null,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      model_id: null,
      generation_config: {},
    };
  }
}

// ---- Continuous AI page narration (human-like, in page order) ----

export interface AiNarrationSegment {
  order_check?: string[];
  warnings?: string[];
  segment_id: string;
  manga_id: string;
  chapter_id: string | null;
  page_number: number;
  order: number;
  narration: string;
  dialogue: string;
  characters: string[];
  scene_transition: boolean;
  source: string;
  language: string;
  model_id: string | null;
  created_at: string | null;
  updated_at: string | null;
  generation_config?: { summary?: string; dialogue_lines?: string[] };
  script?: ScriptPart[];
  style?: string;
}

export interface AiNarrationResponse {
  ok: boolean;
  /** Asked with `beyond`: there was no group to prepare. */
  nothing?: boolean;
  segments: AiNarrationSegment[];
  count: number;
  total_pages?: number;
  start_page?: number;
  end_page?: number;
  model?: string;
  lang?: string;
  error?: string | null;
  detail?: string | null;
  /** Plain explanation and next step for a Gemini failure. */
  error_title?: string | null;
  error_message?: string | null;
  error_solution?: string | null;
  failed_page?: number | null;
  error_code?: string | null;
  /** Temporary trouble: seconds until asking again makes sense. */
  retry_after_s?: number | null;
  /** Held back in MangaVerse: Gemini was not asked for the page. */
  not_sent?: boolean;
  /** Parsed 429 details (quota type, Google's RetryInfo delay), when Gemini sent them. */
  quota?: { quota_type?: string | null; retry_after_seconds?: number | null } | null;
  note?: string;
  /** Measured backend stage times (ms). */
  timings?: { ocr_clean_ms: number; total_ms: number; pages: { page: number; cached: boolean; gemini_ms?: number }[] };
}

// Hindi narration comes in two varieties: "hinglish" (natural Hindi-English
// mix, the original Hindi mode, cached as "hi") and "hindi" (simple everyday
// spoken Hindi). The voice stays Hindi for both; only the AI wording differs.
export type HindiVariant = "hinglish" | "hindi";
const HINDI_VARIANT_KEY = "mv-hindi-variant";
export function getHindiVariant(): HindiVariant {
  try { return localStorage.getItem(HINDI_VARIANT_KEY) === "hindi" ? "hindi" : "hinglish"; } catch { return "hinglish"; }
}
export function setHindiVariant(v: HindiVariant): void {
  try { localStorage.setItem(HINDI_VARIANT_KEY, v); } catch { /* ignore */ }
}
/** The language code sent to the AI story backend. */
export function aiLang(lang: string): string {
  return lang === "hi" && getHindiVariant() === "hindi" ? "hindi" : lang;
}

/** One playback session of a reader (from Play to Stop). */
export const newSessionId = (): string => Math.random().toString(36).slice(2, 12).padEnd(10, "0") + Date.now().toString(36);

/** A reader was left or stopped: its Gemini requests that were not sent yet are
 *  dropped. `session`: only those of this playback session. */
export function cancelWaitingGemini(kind: "story" | "book" | "magic", id: string, session?: string): void {
  void fetch(`${API_BASE}/api/ai/gemini/cancel-waiting`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ kind, id, ...(session ? { session } : {}) }), keepalive: true }).catch(() => undefined);
}

/** Generate a continuous, human-like narration for the pages, in order. */
export async function generateAiNarration(
  mangaId: string,
  {
    chapterId,
    lang = "en",
    startPage = 1,
    endPage,
    force = false,
    style = null,
    priority = "now",
    session,
    group = 1,
    beyond = false,
    slow = false,
  }: {
    chapterId?: string | null;
    lang?: string;
    startPage?: number;
    endPage?: number | null;
    force?: boolean;
    style?: string | null;
    /** "ahead" = read-ahead (the backend serves waited-for pages first). */
    priority?: import("../lib/geminiRecovery").AskPriority;
    /** The playback session it belongs to (cancelWaitingGemini). */
    session?: string;
    /** Up to this many pages may share the request (startPage = endPage). */
    group?: number;
    /** The next group after the request that is running for startPage. */
    beyond?: boolean;
    /** Beside two running ones, because Gemini is slow. */
    slow?: boolean;
  } = {},
): Promise<AiNarrationResponse> {
  try {
    return await asJson<AiNarrationResponse>(
      await request(`${API_BASE}/api/story/ai/narrate/${encodeURIComponent(mangaId)}`, {
        method: "POST",
        body: {
          chapter_id: chapterId ?? null,
          lang: aiLang(lang),
          start_page: startPage,
          end_page: endPage ?? null,
          ...(group > 1 ? { group } : {}),
          ...(beyond ? { beyond } : {}),
          ...(slow ? { slow } : {}),
          force,
          ...(style && style !== "natural" ? { style } : {}),
          ...(priority === "now" ? {} : { priority }),
          ...(session ? { session } : {}),
        },
      }),
    );
  } catch (e) {
    return {
      ok: false,
      segments: [],
      count: 0,
      error: "request_failed",
      detail: String(e),
    };
  }
}

/** Fetch any cached AI narration for this manga/language, in page order. */
export async function getAiNarration(
  mangaId: string,
  lang: string = "en",
  style: string | null = null,
): Promise<AiNarrationSegment[]> {
  try {
    const raw = await asJson<{ segments?: AiNarrationSegment[] }>(
      await request(
        `${API_BASE}/api/story/ai/narration/${encodeURIComponent(mangaId)}?lang=${encodeURIComponent(aiLang(lang))}${style && style !== "natural" ? `&style=${encodeURIComponent(style)}` : ""}`,
      ),
    );
    return Array.isArray(raw.segments) ? raw.segments : [];
  } catch {
    return [];
  }
}
