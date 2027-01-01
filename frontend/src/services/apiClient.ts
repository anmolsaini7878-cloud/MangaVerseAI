// Extended API client for MangaVerseAI manga platform.
// Local-first; no keys; honest error propagation.

import { joinApiUrl } from "../lib/url";

export const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ?? ""; // same-origin via the Vite /api proxy

/** Make a backend-relative URL absolute so <img src> works from the app origin. */
export function absoluteApiUrl(path: string): string {
  return joinApiUrl(API_BASE, path);
}

async function asJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const body = await resp.json();
      if (body && typeof body.detail === "string") detail = body.detail;
      else if (body && body.detail && typeof body.detail.message === "string") detail = body.detail.message;
      else if (body && body.detail) detail = JSON.stringify(body.detail);
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  if (resp.status === 204) return null as unknown as T;
  return (await resp.json()) as T;
}

async function request(
  path: string,
  { method = "GET", body, headers }: { method?: string; body?: any; headers?: Record<string, string> } = {},
): Promise<Response> {
  const init: RequestInit = { method, headers: { ...(headers ?? {}) } };
  if (body !== undefined) {
    if (body instanceof FormData) {
      init.body = body;
    } else {
      init.body = JSON.stringify(body);
      (init.headers as Record<string, string>)["Content-Type"] = "application/json";
    }
  }
  return fetch(absoluteApiUrl(path), init);
}

// ---------- Library ----------
export interface MangaItem {
  manga_id: string;
  title: string;
  format: string;
  cover_url: string | null;
  total_pages: number;
  total_chapters: number;
  reading_direction: string;
  status: string;
  progress_percent: number;
  current_page: number;
  last_opened_at: string | null;
  created_at: string | null;
  file_size_bytes: number;
}

export interface Chapter {
  chapter_id: string;
  manga_id: string;
  title: string;
  chapter_number: number | null;
  volume: string | null;
  page_count: number;
  start_page: number;
  end_page: number;
  reading_order: number;
  created_at: string | null;
}

export interface Page {
  page_id: string;
  chapter_id: string;
  manga_id: string;
  page_number: number;
  absolute_page: number;
  image_url: string;
  width: number | null;
  height: number | null;
  file_size_bytes: number;
  format: string | null;
  has_extractable_text: boolean;
  ocr_cached: boolean;
  translation_cached: boolean;
  created_at: string | null;
}

export interface MangaDetail {
  /** Universal import: what the content was recognised as, and how to read it. */
  content_kind?: string | null;
  recommended_mode?: "paged" | "vertical" | "text" | null;
  /** The reading direction is still being read from the pages (background). */
  direction_pending?: boolean;
  /** An older comic's pages show the other direction: offered to the reader, never applied. */
  direction_suggestion?: "ltr" | "rtl" | null;
  direction_looking?: boolean;
  manga_id: string;
  title: string;
  author: string | null;
  artist: string | null;
  genre: string | null;
  description: string | null;
  format: string;
  source_path: string | null;
  cover_url: string | null;
  total_pages: number;
  total_chapters: number;
  file_size_bytes: number;
  reading_direction: string;
  status: string;
  rating: number | null;
  user_notes: string | null;
  created_at: string | null;
  updated_at: string | null;
  last_read_at: string | null;
  chapters: Chapter[];
  pages: Page[];
  progress_percent: number;
  current_page: number;
}

export interface ImportResult {
  manga_id: string;
  title: string;
  format: string;
  total_pages: number;
  total_chapters: number;
  cover_url: string | null;
  file_size_bytes: number;
  chapters: Chapter[];
  pages: Page[];
}

export async function listLibrary(): Promise<MangaItem[]> {
  return asJson<MangaItem[]>(await request("/api/library"));
}

export async function getManga(mangaId: string): Promise<MangaDetail> {
  return asJson<MangaDetail>(await request(`/api/library/${mangaId}`));
}

export async function listChapters(mangaId: string): Promise<Chapter[]> {
  return asJson<Chapter[]>(await request(`/api/library/${mangaId}/chapters`));
}

export async function listChapterPages(mangaId: string, chapterId: string): Promise<Page[]> {
  return asJson<Page[]>(await request(`/api/library/${mangaId}/chapters/${chapterId}/pages`));
}

/** The same file(s) are already in the library (HTTP 409). Nothing was imported. */
export class DuplicateImportError extends Error {
  constructor(public duplicateOf: string, public existingTitle: string, message: string) {
    super(message);
    this.name = "DuplicateImportError";
  }
}

/** Upload with byte progress (fetch cannot report upload progress). */
function uploadWithProgress(url: string, fd: FormData, onProgress: (sent: number, total: number) => void): Promise<Response> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) onProgress(e.loaded, e.total); };
    xhr.onload = () => resolve(new Response(xhr.responseText, {
      status: xhr.status, statusText: xhr.statusText, headers: { "Content-Type": "application/json" },
    }));
    xhr.onerror = () => reject(new TypeError("Network error while uploading — is the MangaVerse backend running?"));
    xhr.send(fd);
  });
}

export async function importManga(
  files: File[],
  allowDuplicate = false,
  onUploadProgress?: (sent: number, total: number) => void,
  importId?: string,
): Promise<ImportResult> {
  const fd = new FormData();
  for (const f of files) fd.append("files", f, f.name);
  const q = new URLSearchParams();
  if (allowDuplicate) q.set("allow_duplicate", "true");
  if (importId) q.set("import_id", importId);
  const path = `/api/library/import${q.toString() ? `?${q}` : ""}`;
  const resp = onUploadProgress
    ? await uploadWithProgress(absoluteApiUrl(path), fd, onUploadProgress)
    : await request(path, { method: "POST", body: fd });
  if (resp.status === 409) {
    const body = await resp.clone().json().catch(() => null);
    const d = body?.detail;
    if (d && d.error === "duplicate" && typeof d.duplicate_of === "string") {
      throw new DuplicateImportError(d.duplicate_of, String(d.title ?? ""), String(d.message ?? "Already in your library."));
    }
  }
  return asJson<ImportResult>(resp);
}

/** Universal import: the backend looks at the content and picks the reader. */
export interface UniversalImportResult {
  reader: "manga" | "books";
  id: string;
  title: string;
  created: boolean;
  classification: ContentClassification;
  other_reader_available: boolean;
  /** Page pictures that are cut off or damaged in the file. */
  damaged_pages?: number[];
  /** Switch only: the other view already existed and was reused. */
  reused?: boolean;
}

export interface ClassificationEvidence { family: string; signal: string; detail: string; supports: string; weight: number }

export interface ContentClassification {
  kind: string | null;
  kind_label?: string;
  reading_mode?: "paged" | "vertical" | "text";
  direction?: "rtl" | "ltr" | "ttb" | null;
  confidence?: number;
  level: "high" | "medium" | "low";
  auto_selected?: boolean;
  recommendation?: string | null;
  reason: string;
  evidence?: ClassificationEvidence[];
}

export async function importAny(
  files: File[],
  allowDuplicate = false,
  onUploadProgress?: (sent: number, total: number) => void,
  importId?: string,
  asKind?: "manga" | "book",
): Promise<UniversalImportResult> {
  const fd = new FormData();
  for (const f of files) fd.append("files", f, f.name);
  const q = new URLSearchParams();
  if (allowDuplicate) q.set("allow_duplicate", "true");
  if (importId) q.set("import_id", importId);
  if (asKind) q.set("as_kind", asKind);
  const path = `/api/import${q.toString() ? `?${q}` : ""}`;
  const resp = onUploadProgress
    ? await uploadWithProgress(absoluteApiUrl(path), fd, onUploadProgress)
    : await request(path, { method: "POST", body: fd });
  if (resp.status === 409) {
    const body = await resp.clone().json().catch(() => null);
    const d = body?.detail;
    if (d && d.error === "duplicate" && typeof d.duplicate_of === "string") {
      throw new DuplicateImportError(d.duplicate_of, String(d.title ?? ""), String(d.message ?? "Already in your library."));
    }
  }
  return asJson<UniversalImportResult>(resp);
}

export async function switchReader(kind: "manga" | "book", itemId: string): Promise<UniversalImportResult> {
  return asJson<UniversalImportResult>(await request("/api/import/switch", {
    method: "POST",
    body: { kind, item_id: itemId },
  }));
}

/** Remembered for the "Open in the other reader" banner (this tab only). */
export const READER_SWITCH_KEY = "mv-reader-switch";

export function rememberImportRoute(r: UniversalImportResult): void {
  try {
    const c = r.classification;
    sessionStorage.setItem(READER_SWITCH_KEY, JSON.stringify({
      id: r.id, reader: r.reader, reason: c.reason, level: c.level, kindLabel: c.kind_label ?? null,
      mode: c.reading_mode ?? null, direction: c.direction ?? null, auto: c.auto_selected ?? c.level === "high",
      recommendation: c.recommendation ?? null, evidence: (c.evidence ?? []).slice(0, 10).map((e) => e.detail),
      other: r.other_reader_available,
    }));
  } catch { /* private mode: no banner */ }
}

export function routeFor(r: { reader: "manga" | "books"; id: string }): string {
  return r.reader === "books" ? `/books/${r.id}` : `/reader/${r.id}`;
}

export interface ImportProgress {
  stage: "checking" | "saving_file" | "extracting" | "rendering" | "saving" | "done" | "failed" | "unknown";
  message?: string;
  done?: number;
  total?: number;
  manga_id?: string;
}
/** What the server is doing for an import (in-memory on the server only). */
export async function getImportProgress(importId: string): Promise<ImportProgress | null> {
  try {
    return await asJson<ImportProgress>(await request(`/api/library/import/progress/${encodeURIComponent(importId)}`));
  } catch {
    return null;
  }
}

/** Tells Home, Library and the sidebar that the library changed. */
export const LIBRARY_CHANGED_EVENT = "mv-library-changed";

/** Moves the book to Recently deleted (restorable). Throws if the server refused. */
export async function deleteManga(mangaId: string): Promise<void> {
  await asJson<null>(await request(`/api/library/${mangaId}`, { method: "DELETE" }));
}

export async function getPageImageUrl(mangaId: string, pageNumber: number): Promise<string> {
  return `${API_BASE}/api/library/${mangaId}/pages/${pageNumber}/image`;
}

export async function getCoverUrl(mangaId: string): Promise<string> {
  return `${API_BASE}/api/library/${mangaId}/cover`;
}

// ---------- OCR ----------
export interface OcrWord {
  text: string;
  confidence: number;
  left: number;
  top: number;
  width: number;
  height: number;
}

export interface OcrPageResult {
  page_number: number;
  text: string;
  source: string;
  lang: string | null;
  confidence: number | null;
  words: OcrWord[];
  notes: string[];
  cached: boolean;
}

export async function runOcrPage(
  mangaId: string,
  pageNumber: number,
  { lang = "auto", force = false, exact = false, replaceCorrection = false }: { lang?: string; force?: boolean; exact?: boolean; replaceCorrection?: boolean } = {},
): Promise<OcrPageResult> {
  // exact: the user picked this language on purpose; the server then never
  // swaps Simplified/Traditional Chinese from the book's evidence.
  const url = `${API_BASE}/api/library/${mangaId}/pages/${pageNumber}/ocr?lang=${encodeURIComponent(lang)}&force=${force}${exact ? "&exact=true" : ""}${replaceCorrection ? "&replace_correction=true" : ""}`;
  return asJson<OcrPageResult>(await request(url, { method: "POST" }));
}

export async function getCachedOcr(mangaId: string, pageNumber: number): Promise<OcrPageResult> {
  return asJson<OcrPageResult>(await request(`/api/library/${mangaId}/pages/${pageNumber}/ocr`));
}

/** Preserved pre-correction OCR text for a page (null when none exists). */
export async function getOriginalOcr(
  mangaId: string,
  pageNumber: number,
): Promise<OcrPageResult | null> {
  try {
    return await asJson<OcrPageResult>(
      await request(`/api/library/${mangaId}/pages/${pageNumber}/ocr/original`),
    );
  } catch {
    return null;
  }
}

export interface OcrLanguages {
  available: string[];
  supported: string[];
  tesseract_available: boolean;
}

/** Installed models Tesseract cannot open (damaged files); checked once per file. */
export async function getOcrModels(): Promise<{ installed: string[]; unusable: string[]; missing: string[] }> {
  return asJson(await request("/api/ocr/models"));
}

/** The parts that are not in the source: OCR data, the comic line reader, the offline voice (backend/parts.py). */
export interface AppPart {
  id: string; title: string; what: string; licence: string; source: string;
  installed: boolean; download_bytes: number; missing: string[]; problem: string | null;
}
export interface PartsJob {
  state: "idle" | "running" | "done" | "error" | "stopped";
  part: string | null; message: string; bytes_done: number; bytes_total: number; errors: Record<string, string>;
}
export interface PartsStatus { parts: AppPart[]; complete: boolean; tesseract: boolean; job: PartsJob }

export async function getParts(): Promise<PartsStatus> {
  return asJson(await request("/api/parts"));
}
export async function installParts(parts: string[]): Promise<PartsJob> {
  return asJson(await request("/api/parts/install", { method: "POST", body: { parts } }));
}
export async function cancelParts(): Promise<PartsJob> {
  return asJson(await request("/api/parts/cancel", { method: "POST" }));
}

/** Newer versions of the app (backend/updater.py). */
export interface UpdateStatus {
  version: string; clone: boolean; daily: boolean; looked_at: number | null; look_error: string | null;
  newer: { version: string; notes: string; page: string; size: number | null; backup_advised: boolean | null; installable: boolean; why_not: string } | null;
  ready: string | null; can_go_back_to: string | null; going_back: boolean; copies: string;
  last: { what: string; from?: string; to?: string; why?: string } | null;
  job: { state: "idle" | "running" | "done" | "error" | "stopped"; bytes_done: number; bytes_total: number; error: string | null };
}
export async function getUpdates(): Promise<UpdateStatus> {
  return asJson(await request("/api/updates"));
}
export async function doUpdate(what: "check" | "fetch" | "cancel" | "back" | "daily-on" | "daily-off"): Promise<UpdateStatus> {
  return asJson(await request(`/api/updates/${what}`, { method: "POST" }));
}

/** The book's source language (see backend/book_language.py). */
export async function getBookLanguage(mangaId: string): Promise<import("../lib/bookLanguage").BookLanguageState> {
  return asJson(await request(`/api/library/${encodeURIComponent(mangaId)}/language`));
}

export async function setBookLanguage(mangaId: string, language: string | null): Promise<import("../lib/bookLanguage").BookLanguageState> {
  return asJson(await request(`/api/library/${encodeURIComponent(mangaId)}/language`, { method: "PUT", body: { language } }));
}

/** One page's source language, for books that mix languages. */
export async function getPageLanguage(mangaId: string, page: number): Promise<import("../lib/bookLanguage").PageLanguageState> {
  return asJson(await request(`/api/library/${encodeURIComponent(mangaId)}/pages/${page}/language`));
}

export async function setPageLanguage(mangaId: string, page: number, language: string | null): Promise<import("../lib/bookLanguage").PageLanguageState> {
  return asJson(await request(`/api/library/${encodeURIComponent(mangaId)}/pages/${page}/language`, { method: "PUT", body: { language } }));
}

export async function getOcrLanguages(): Promise<OcrLanguages> {
  return asJson<OcrLanguages>(await request("/api/ocr/languages"));
}

export async function correctOcr(
  mangaId: string,
  pageNumber: number,
  correctedText: string,
): Promise<OcrPageResult> {
  return asJson<OcrPageResult>(
    await request(`/api/library/${mangaId}/pages/${pageNumber}/ocr/correct`, {
      method: "POST",
      body: { corrected_text: correctedText },
    }),
  );
}

// ---------- Progress ----------
export interface Progress {
  manga_id: string;
  chapter_id: string | null;
  page_number: number;
  percent: number;
  reading_direction: string;
  completed: boolean;
  last_read_at: string | null;
  updated_at: string | null;
}

export interface ProgressUpsert {
  chapter_id?: string | null;
  page_number: number;
  percent?: number;
  reading_direction?: string;
  completed?: boolean;
}

export async function upsertProgress(mangaId: string, body: ProgressUpsert): Promise<Progress> {
  return asJson<Progress>(await request(`/api/progress/${mangaId}`, { method: "POST", body }));
}

export async function getProgress(mangaId: string): Promise<Progress | null> {
  try {
    return asJson<Progress>(await request(`/api/progress/${mangaId}`));
  } catch {
    return null;
  }
}

// ---------- Translation ----------
export interface TranslateRequest {
  text?: string;
  source_lang?: string;
  target_lang?: string;
  manga_id?: string | null;
  page_number?: number | null;
}

export interface TranslateResponse {
  id: string | null;
  translated_text: string;
  source_text: string;
  source_lang: string;
  target_lang: string;
  provider_id: string;
  available: boolean;
  error: string | null;
  source?: "text" | "ocr";
  cached?: boolean;
  manga_id?: string | null;
  page_number?: number | null;
  context_used?: boolean;
}

export interface ProviderInfo {
  id: string;
  name: string;
  available: boolean;
}

export async function translateText(body: TranslateRequest): Promise<TranslateResponse> {
  return asJson<TranslateResponse>(await request("/api/translate", { method: "POST", body }));
}

/** Translate a page's cached OCR text (no page image is ever sent). */
export async function translatePage(
  mangaId: string,
  pageNumber: number,
  targetLang: string,
): Promise<TranslateResponse> {
  return asJson<TranslateResponse>(
    await request("/api/translate", {
      method: "POST",
      body: { manga_id: mangaId, page_number: pageNumber, target_lang: targetLang, source_lang: "auto" },
    }),
  );
}

/** Return a cached translation for a page (404 when none exists yet). */
export async function getPageTranslation(
  mangaId: string,
  pageNumber: number,
  targetLang: string,
): Promise<TranslateResponse | null> {
  try {
    return await asJson<TranslateResponse>(
      await request(
        `/api/library/${mangaId}/pages/${pageNumber}/translation?target_lang=${encodeURIComponent(targetLang)}`,
      ),
    );
  } catch {
    return null;
  }
}

export async function listTranslationProviders(): Promise<ProviderInfo[]> {
  return asJson<ProviderInfo[]>(await request("/api/translate/providers"));
}

export interface TranslationStatus {
  available: boolean;
  provider_id: string;
  provider_name: string;
  reason: string | null;
}

/** Honest translation capability + why it is unavailable. */
export async function getTranslationStatus(): Promise<TranslationStatus> {
  return asJson<TranslationStatus>(await request("/api/translate/status"));
}

export interface TranslationHistoryItem {
  id: string;
  manga_id: string | null;
  page_number: number | null;
  source_text: string;
  translated_text: string;
  source_lang: string;
  target_lang: string;
  provider_id: string;
  created_at: string;
}

/** Persisted translation history (most recent first). */
export async function listTranslationHistory(
  mangaId?: string | null,
): Promise<TranslationHistoryItem[]> {
  const q = mangaId ? `?manga_id=${encodeURIComponent(mangaId)}` : "";
  return asJson<TranslationHistoryItem[]>(await request(`/api/translate/history${q}`));
}

export async function clearTranslationHistory(mangaId?: string | null): Promise<number> {
  const q = mangaId ? `?manga_id=${encodeURIComponent(mangaId)}` : "";
  const r = await asJson<{ deleted: number }>(
    await request(`/api/translate/history${q}`, { method: "DELETE" }),
  );
  return r.deleted;
}

// ---------- AI / chat ----------
export interface ChatRequest {
  manga_id: string;
  chapter_id?: string | null;
  page_number?: number | null;
  message: string;
  context?: string;
  /** What the reader wrote about the story; kept apart from the page's text. */
  note?: string;
  /** Preferred answer language (en | hi) — independent of the manga language. */
  language?: string | null;
}

export interface ChatResponse {
  id: string | null;
  answer: string;
  question: string;
  provider_id: string;
  available: boolean;
  error: string | null;
  source_pages: number[];
  invented_content: boolean;
  vision_used: boolean;
  image_consent: boolean;
}

export async function aiChat(body: ChatRequest): Promise<ChatResponse> {
  return asJson<ChatResponse>(await request("/api/ai/chat", { method: "POST", body }));
}

export async function listAIProviders(): Promise<ProviderInfo[]> {
  return asJson<ProviderInfo[]>(await request("/api/ai/providers"));
}

// ---------- Settings ----------
export interface ModelStatus {
  text_verified?: boolean;
  vision_verified?: boolean;
  status?: string;
  error?: string;
  last_tested?: string;
  /** Where the last failure came from (backend test_outcome). */
  origin?: string;
  ms?: number | null;
}

export interface Settings {
  interface_language: string;
  ocr_language: string;
  narration_language: string;
  /** Reader's preferred AI answer/translation language (en | hi). */
  response_language: string;
  reading_direction: string;
  reading_direction_chosen?: boolean;
  reader_mode: string;
  default_zoom: number;
  fit_to_screen: boolean;
  fullscreen: boolean;
  keyboard_nav: boolean;
  autosave_progress: boolean;
  ocr_confidence_min: number;
  ocr_reprocess_on_open: boolean;
  narration_rate: number;
  narration_voice_name: string | null;
  narration_auto_progression: boolean;
  /** Speak drawn sound effects when a page is read aloud without AI. */
  narrate_sound_effects: boolean;
  /** Narration engine: browser SpeechSynthesis (default) or local Mithi. */
  tts_engine: string;
  /** Mithi voice language — independent of UI and AI answer language. */
  mithi_language: string;
  mithi_voice: string;
  mithi_gender_filter: string;
  translation_provider: string;
  theme: string;
  show_toasts: boolean;
  // AI provider (masked — raw keys are never returned)
  ai_provider: string;
  gemini_provider: string;
  gemini_enabled: boolean;
  gemini_model: string;
  gemini_model_status: Record<string, ModelStatus>;
  supported_gemini_models: string[];
  gemini_api_key_set: boolean;
  gemini_api_key_masked: string;
  grok_provider: string;
  grok_enabled: boolean;
  grok_model: string;
  grok_api_key_set: boolean;
  grok_api_key_masked: string;
  consent_mode: string;
  secure_storage: boolean;
  analysis_cache_size: number;
}

export async function getSettings(): Promise<Settings> {
  return asJson<Settings>(await request("/api/settings"));
}

export async function getSetting(key: string): Promise<{ key: string; value: any; set?: boolean }> {
  return asJson<{ key: string; value: any; set?: boolean }>(await request(`/api/settings/${key}`));
}

export async function setSetting(key: string, value: any): Promise<{ key: string; value: any; set?: boolean }> {
  return asJson<{ key: string; value: any; set?: boolean }>(
    await request(`/api/settings/${key}`, { method: "PUT", body: { key, value } }),
  );
}

export async function saveGeminiKey(apiKey: string): Promise<{ key: string; value: string; set?: boolean }> {
  return asJson<{ key: string; value: string; set?: boolean }>(
    await request(`/api/settings/gemini_api_key`, {
      method: "PUT",
      body: { key: "gemini_api_key", value: apiKey },
    }),
  );
}

export async function removeGeminiKey(): Promise<{ ok: boolean; set: boolean }> {
  return asJson<{ ok: boolean; set: boolean }>(
    await request(`/api/settings/gemini_api_key`, { method: "DELETE" }),
  );
}

export interface AiStatus {
  provider: string;
  model: string;
  supported_models: string[];
  model_status: Record<string, ModelStatus>;
  selected_model_status: ModelStatus;
  /** Per model: Gemini's last real answer (request journal). */
  last_answers?: Record<string, import("../lib/modelStatus").LastAnswer>;
  selected_model_verified: boolean;
  selected_model_vision_verified: boolean;
  api_key_set: boolean;
  secure_storage: boolean;
  sdk_installed: boolean;
  consent_granted: boolean;
  consent_mode: string;
  grok_enabled: boolean;
  configured: boolean;
  vision_ready: boolean;
  note: string;
}

export async function getAiStatus(): Promise<AiStatus> {
  return asJson<AiStatus>(await request("/api/ai/status"));
}

export interface VerifyModelResult {
  model: string;
  text_verified: boolean;
  vision_verified: boolean;
  status: string;
  reply?: string;
  vision_detail?: string;
  temporary?: boolean;
  title?: string;
  message?: string;
  error?: string;
  recorded?: ModelStatus;
}

export async function verifyGeminiModel(
  model: string,
  mangaId?: string | null,
  pageNumber: number = 1,
): Promise<VerifyModelResult> {
  return asJson<VerifyModelResult>(
    await request("/api/ai/gemini/verify-model", {
      method: "POST",
      body: {
        model,
        manga_id: mangaId || null,
        page_number: pageNumber,
      },
    }),
  );
}

export interface GeminiTestResult {
  ok: boolean;
  status: string;
  model?: string;
  reply?: string;
  error?: string;
  note?: string;
  ms?: number;
  origin?: "google" | "no_answer" | "network" | "app";
  http?: number | null;
  /** A passing problem: an earlier verification still stands. */
  temporary?: boolean;
  text_verified?: boolean;
  title?: string;
  message?: string;
  solution?: string;
}

export async function testGeminiConnection(): Promise<GeminiTestResult> {
  return asJson<GeminiTestResult>(await request("/api/ai/gemini/test", { method: "POST" }));
}

export interface GeminiVisionResult {
  ok: boolean;
  vision_verified: boolean;
  status: string;
  model?: string;
  page_number?: number;
  error?: string;
  ms?: number;
  origin?: GeminiTestResult["origin"];
  http?: number | null;
  temporary?: boolean;
  title?: string;
  message?: string;
  solution?: string;
  analysis?: any;
}

export async function testGeminiVision(mangaId: string, pageNumber = 1): Promise<GeminiVisionResult> {
  return asJson<GeminiVisionResult>(
    await request("/api/ai/gemini/test-vision", {
      method: "POST",
      body: { manga_id: mangaId, page_number: pageNumber },
    }),
  );
}

export interface StorageInfo {
  local_only: boolean;
  manga_count: number;
  library_bytes: number;
  manga_bytes: number;
  uploads_dir: string | null;
  data_dir: string | null;
  external_uploads: boolean;
}

export async function getStorageInfo(): Promise<StorageInfo> {
  return asJson<StorageInfo>(await request("/api/settings/storage"));
}

// ---------- Local Mithi v2 Flash TTS ----------
export interface MithiVoice {
  id: string;
  name: string;
  gender: "male" | "female" | string;
}

export interface MithiInstallState {
  state: "idle" | "downloading" | "ready" | "error" | string;
  model_id: string;
  model_dir: string;
  files_done: number;
  files_total: number;
  bytes_done: number;
  bytes_total: number;
  percent: number;
  current_file: string | null;
  started_at: number | null;
  finished_at: number | null;
  error: string | null;
  message: string;
}

export interface MithiStatus {
  engine: "mithi";
  label: string;
  model_id: string;
  model_version: string;
  model_dir: string;
  license: string;
  installed: boolean;
  installed_bytes: number;
  download_bytes_total: number;
  dependencies: { module: string; label: string; installed: boolean }[];
  dependencies_ready: boolean;
  missing_dependencies: string[];
  install: MithiInstallState;
  engine_loaded: boolean;
  engine_device: string | null;
  engine_load_seconds: number | null;
  engine_error: string | null;
  preferred_device: string;
  torch: {
    installed: boolean;
    version?: string | null;
    cuda_available: boolean;
    cuda_device?: string | null;
    cuda_total_memory_mb?: number | null;
  };
  benchmark: any | null;
  last_generation: MithiAudio | null;
  sample_rate: number;
  voices: MithiVoice[];
  languages: { id: string; name: string; native: string }[];
  all_model_languages: string[];
  speed_supported: boolean;
  speed_note: string;
  local_only: boolean;
  cloud_tts: boolean;
  available: boolean;
  reasons: string[];
  acknowledgements: string[];
}

export interface MithiAudio {
  audio_id: string;
  audio_url: string;
  voice: string;
  voice_name: string;
  language: string;
  manga_id: string | null;
  page_number: number | null;
  duration_seconds: number;
  sample_rate: number;
  format: string;
  chars: number;
  text_hash?: string;
  cached: boolean;
  generation_ms?: number;
  device?: string | null;
  model_id: string;
  local_only: boolean;
  created_at?: string;
}

export async function getMithiStatus(): Promise<MithiStatus> {
  return asJson<MithiStatus>(await request("/api/tts/mithi/status"));
}

export async function installMithiModel(reset = false): Promise<MithiStatus> {
  return asJson<MithiStatus>(
    await request(`/api/tts/mithi/install?reset=${reset ? "true" : "false"}`, { method: "POST" }),
  );
}

export async function getMithiInstallStatus(): Promise<{
  installed: boolean;
  installed_bytes: number;
  install: MithiInstallState;
  dependencies_ready: boolean;
  missing_dependencies: string[];
  available: boolean;
  reasons: string[];
}> {
  return asJson(await request("/api/tts/mithi/install/status"));
}

export async function synthesizeMithi(body: {
  text: string;
  language: "hi" | "en";
  voice: string;
  manga_id?: string | null;
  page_number?: number | null;
  force?: boolean;
}): Promise<MithiAudio> {
  return asJson<MithiAudio>(
    await request("/api/tts/mithi/synthesize", { method: "POST", body }),
  );
}

export async function previewMithi(body: {
  language: "hi" | "en";
  voice: string;
}): Promise<MithiAudio> {
  return asJson<MithiAudio>(
    await request("/api/tts/mithi/preview", { method: "POST", body }),
  );
}

export async function benchmarkMithi(device: "cpu" | "cuda", sentences = 3): Promise<any> {
  return asJson(await request("/api/tts/mithi/benchmark", { method: "POST", body: { device, sentences } }));
}

// ---- Provider-independent TTS registry ----------------------------------
export type TtsCost = "free-offline" | "free-browser" | "limited-free" | "paid";
export interface TtsProviderInfo {
  id: string;
  name?: string;
  cost?: TtsCost;
  cost_label?: string;
  runs_on?: "client" | "server";
  offline?: boolean | "depends-on-device";
  license?: string;
  available: boolean;
  installed?: boolean;
  default?: boolean;
  controls?: { speed: boolean; pitch: boolean; volume: boolean };
  voices?: { id: string; name: string; gender?: string | null; accent?: string }[];
  notes?: string[];
  reasons?: string[];
}

export async function listTtsProviders(): Promise<TtsProviderInfo[]> {
  const data = await asJson<{ providers: TtsProviderInfo[] }>(await request("/api/tts/providers"));
  return data.providers;
}


// ---------- System capacity (measured on the computer running the backend) ----------
export interface SystemCapacity {
  measured: {
    disk_free_bytes: number; disk_total_bytes: number;
    ram_total_bytes: number | null; ram_available_bytes: number | null; cpu_cores: number | null;
  };
  unknown: string[];
  mode: "low" | "medium" | "high";
  ai_pages_ahead: number;
  largest_archive_import_bytes: number;
  notes: string[];
}
export async function getSystemCapacity(): Promise<SystemCapacity | null> {
  try {
    return await asJson<SystemCapacity>(await request("/api/system/capacity"));
  } catch {
    return null;
  }
}

/** The Gemini problem active now, if any (no Gemini request is made to read it). */
export interface GeminiQuotaStatus {
  /** The problem active now for the selected model; "ok" = none. */
  state: "ok" | "exhausted" | "overloaded" | "blocked";
  reason?: "busy" | "timeout" | "network" | "invalid_key" | "model_unavailable";
  /** Problems active now, per model ("*" = the key or the connection). */
  problems?: Record<string, Pick<GeminiQuotaStatus, "state" | "reason" | "quota_type" | "model" | "reset_at">>;
  quota_type?: "RPD" | "RPM" | "TPM" | null;
  /** Requests as MangaVerse counted them today (UTC day); null if unknown. */
  today?: { requests: number; failed: number; rate_limited: number; cache_hits: number; retries: number;
    timeouts?: number; abandoned?: number; cancelled?: number; held_busy?: number;
    /** Sent and not answered yet (in no other number). */
    running?: number } | null;
  /** Google does not tell apps how much quota is left: always false. */
  remaining_known?: boolean;
  model?: string | null;
  model_from_error?: boolean;
  detected_at?: string;
  /** UTC instant; null = the API error did not give enough information. */
  reset_at?: string | null;
  reset_basis?: "estimate_pacific_midnight" | "retry_info" | null;
  retry_after_seconds?: number | null;
}

/** Where the preparation of an item is now (backend/narration_log.py; only reads). */
export async function getNarrationStage(item: string): Promise<import("../lib/narrationTimeline").LiveStage> {
  return asJson(await fetch(absoluteApiUrl(`/api/narration/live?item=${encodeURIComponent(item)}`)));
}

/** A moment only the browser knows, for data/narration_timeline.jsonl. Never waited for. */
export function postNarrationEvent(event: string, item: string, more: { seconds?: number; code?: string }): void {
  void fetch(absoluteApiUrl("/api/narration/event"), {
    method: "POST", headers: { "Content-Type": "application/json" }, keepalive: true, body: JSON.stringify({ event, item, at_ms: Date.now(), ...more }),
  }).catch(() => undefined);
}

export async function getGeminiQuotaStatus(): Promise<GeminiQuotaStatus> {
  return asJson<GeminiQuotaStatus>(await fetch(absoluteApiUrl("/api/ai/gemini/quota-status")));
}

/** Book-level "Re-run OCR" job (see backend/ocr_rerun.py). */
export interface OcrRerunJob {
  state: "none" | "running" | "interrupted" | "completed" | "completed_with_errors" | "cancelled" | "error";
  total?: number;
  done_pages?: number[];
  skipped_corrected?: number[];
  kept_old?: number[];
  failed?: Record<string, string>;
  current_page?: number | null;
  message?: string;
  /** What a run uses (read before starting; nothing is changed). */
  plan?: { lang: string; direction: string; japanese_likely: boolean; jpn_configured: boolean; jpn_installed: boolean; automatic?: boolean };
}

export async function getOcrRerun(mangaId: string): Promise<OcrRerunJob> {
  return asJson<OcrRerunJob>(await fetch(absoluteApiUrl(`/api/library/${encodeURIComponent(mangaId)}/ocr/rerun`)));
}

export async function startOcrRerun(mangaId: string, resume = false): Promise<OcrRerunJob> {
  return asJson<OcrRerunJob>(await fetch(
    absoluteApiUrl(`/api/library/${encodeURIComponent(mangaId)}/ocr/rerun?resume=${resume}`), { method: "POST" }));
}

export async function cancelOcrRerun(mangaId: string): Promise<void> {
  await fetch(absoluteApiUrl(`/api/library/${encodeURIComponent(mangaId)}/ocr/rerun/cancel`), { method: "POST" });
}
