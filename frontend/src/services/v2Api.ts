// Client for the master-build endpoints (backend/routes_v2.py).
import { absoluteApiUrl } from "./apiClient";

async function call<T>(path: string, init: { method?: string; body?: unknown; raw?: BodyInit; keepalive?: boolean } = {}): Promise<T> {
  const headers: Record<string, string> = {};
  let body: BodyInit | undefined = init.raw;
  if (init.body !== undefined) {
    body = JSON.stringify(init.body);
    headers["Content-Type"] = "application/json";
  }
  const resp = await fetch(absoluteApiUrl(path), { method: init.method ?? "GET", headers, body, credentials: "same-origin", keepalive: init.keepalive });
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const j = await resp.json();
      if (typeof j?.detail === "string") detail = j.detail;
    } catch {
      /* keep status */
    }
    throw new Error(detail);
  }
  if (resp.status === 204) return null as T;
  return (await resp.json()) as T;
}

// ---- LAN / devices ----
export interface LanDevice { id: string; name: string; paired_at?: string; last_seen_at?: string; address?: string }
export interface LanStatus {
  enabled: boolean;
  pin_set: boolean;
  pin_created_at?: string | null;
  devices: LanDevice[];
  addresses: string[];
  /** Whether the web app answers on the network; null when not checked. */
  listening?: boolean | null;
  note?: string;
  pin?: string; // present only right after it is generated
}
export const lanWhoami = () => call<{ local: boolean; paired: boolean; lan_enabled: boolean }>("/api/lan/whoami");
export const lanPair = (pin: string, name: string) => call<{ paired: boolean }>("/api/lan/pair", { method: "POST", body: { pin, name } });
export const lanStatus = (port?: string) => call<LanStatus>(`/api/lan/status${port ? `?port=${enc(port)}` : ""}`);
export const lanEnable = (enabled: boolean) => call<LanStatus>("/api/lan/enable", { method: "POST", body: { enabled } });
export const lanNewPin = () => call<LanStatus>("/api/lan/pin", { method: "POST" });
export const lanRevoke = (id: string) => call<LanStatus>(`/api/lan/devices/${encodeURIComponent(id)}`, { method: "DELETE" });
export const lanRevokeAll = () => call<LanStatus>("/api/lan/devices", { method: "DELETE" });

// ---- Backup ----
export const backupExportUrl = () => absoluteApiUrl("/api/backup/export");
export interface BackupReport {
  dry_run: boolean;
  snapshot?: string | null;
  books: Record<string, Record<string, number | string>>;
  skipped_books?: { manga_id: string; title?: string | null; reason?: string }[];
  [k: string]: unknown;
}
export const backupImport = (json: string, dryRun: boolean) =>
  call<BackupReport>(`/api/backup/import?dry_run=${dryRun ? "true" : "false"}`, { method: "POST", raw: json });

// ---- Per-book user data ----
export interface Region { x: number; y: number; w: number; h: number } // normalized 0..1
export interface Bookmark { id: string; page: number; label?: string; region?: Region | null; kind?: string; created_at?: string }
export interface Highlight { id: string; page: number; text?: string; color: string; region?: Region | null; created_at?: string }
export interface Note { id: string; page: number; text: string; anchor_text?: string; region?: Region | null; created_at?: string; updated_at?: string }
export interface Position {
  page: number; chapter_id?: string | null; panel_id?: string | null; segment_index?: number | null;
  reader_mode?: "single" | "double" | "vertical"; direction?: "ltr" | "rtl"; zoom?: number; client_ts?: number;
  /** How far the narration of page `text_page` was heard, in the text `text_check` stands for (lib/heard). */
  text_page?: number; text_offset?: number; text_check?: string;
  /** Vertical: the part (0-1) of the page at the reading line. */
  page_at?: number;
}
export interface BookUserData {
  bookmarks: Bookmark[]; highlights: Highlight[]; notes: Note[];
  position?: Position | null; stats?: { furthest_page?: number; seconds_read?: number };
  story_prefs?: { style?: string; pacing?: string };
  [k: string]: unknown;
}
const enc = encodeURIComponent;
export const getUserData = (id: string) => call<BookUserData>(`/api/userdata/${enc(id)}`);
export const addBookmark = (id: string, b: { page: number; label?: string; region?: Region | null; kind?: string }) =>
  call<Bookmark>(`/api/userdata/${enc(id)}/bookmarks`, { method: "POST", body: b });
export const addHighlight = (id: string, h: { page: number; text?: string; color?: string; region?: Region | null }) =>
  call<Highlight>(`/api/userdata/${enc(id)}/highlights`, { method: "POST", body: h });
export const addNote = (id: string, n: { page: number; text: string; anchor_text?: string; region?: Region | null }) =>
  call<Note>(`/api/userdata/${enc(id)}/notes`, { method: "POST", body: n });
export const updateNote = (id: string, noteId: string, text: string) =>
  call<Note>(`/api/userdata/${enc(id)}/notes/${enc(noteId)}`, { method: "PATCH", body: { text } });
export const deleteUserItem = (id: string, collection: "bookmarks" | "highlights" | "notes", itemId: string) =>
  call<unknown>(`/api/userdata/${enc(id)}/${collection}/${enc(itemId)}`, { method: "DELETE" });
export const savePosition = (id: string, pos: Position, leaving = false) =>
  call<{ accepted: boolean; position: Position }>(`/api/userdata/${enc(id)}/position`, { method: "PUT", body: pos, keepalive: leaving });
export const getPosition = (id: string) =>
  call<{ position: (Position & { legacy?: boolean }) | null; total_pages: number; furthest_page: number }>(`/api/userdata/${enc(id)}/position`);
export const addReadingTime = (id: string, seconds: number, narration = false, newSession = false) =>
  call<unknown>(`/api/userdata/${enc(id)}/time`, { method: "POST", body: { seconds, narration, new_session: newSession } });

// ---- Story intelligence ----
export interface NarrationResult {
  ok: boolean; source: "ai" | "ocr" | "extractive" | "none" | string; narration?: string;
  error?: string; error_code?: string; invented_content: false; [k: string]: unknown;
}
export const narrateRegion = (id: string, page: number, region: Region, lang: string, direction: "ltr" | "rtl", style?: string) =>
  call<NarrationResult>(`/api/story/intel/${enc(id)}/narrate-region`, { method: "POST", body: { page, region, lang, direction, style } });
export const narrateText = (text: string) =>
  call<{ narration: string; removed?: unknown[]; [k: string]: unknown }>("/api/story/narrate-text", { method: "POST", body: { text } });

// ---- Story intelligence: recap, summaries, memory, prefs, pronunciation ----
export interface MemoryItem { text?: string; name?: string; page?: number; pages?: number[]; certainty?: string; [k: string]: unknown }
export interface StoryMemory {
  covered_through_page: number;
  characters: MemoryItem[]; relationships: MemoryItem[]; events: MemoryItem[];
  clues: MemoryItem[]; mysteries: MemoryItem[]; objects_abilities: MemoryItem[];
  world: MemoryItem[]; chapter_summaries: MemoryItem[]; changes: MemoryItem[];
  updated_at?: string | null; edited_by_user?: boolean;
}
export interface IntelResult {
  ok: boolean; available?: boolean; source?: string; error?: string; error_code?: string; note?: string;
  recap?: string; summary?: string; title?: string; bullets?: string[]; pages?: number[];
  memory?: StoryMemory; remaining_pages?: number; boundary?: number; stopped_at_page?: number;
  invented_content: false;
}
export const getBoundary = (id: string) => call<{ furthest_page: number; total_pages: number }>(`/api/story/intel/${enc(id)}/boundary`);
export const getMemory = (id: string) => call<{ memory: StoryMemory; boundary: number }>(`/api/story/intel/${enc(id)}/memory`);
export const updateMemory = (id: string, lang: string) => call<IntelResult>(`/api/story/intel/${enc(id)}/memory/update`, { method: "POST", body: { lang } });
export const editMemory = (id: string, patch: Partial<StoryMemory>) => call<{ memory: StoryMemory }>(`/api/story/intel/${enc(id)}/memory`, { method: "PUT", body: patch });
export const resetMemory = (id: string) => call<{ memory: StoryMemory; note: string }>(`/api/story/intel/${enc(id)}/memory`, { method: "DELETE" });
export const restoreMemory = (id: string) => call<{ memory: StoryMemory }>(`/api/story/intel/${enc(id)}/memory/restore`, { method: "POST" });
export const getRecap = (id: string, lang: string) => call<IntelResult>(`/api/story/intel/${enc(id)}/recap`, { method: "POST", body: { lang } });
export const SUMMARY_KINDS = ["story_so_far", "page", "range", "chapter", "characters", "events", "clues", "mysteries"] as const;
export type SummaryKind = (typeof SUMMARY_KINDS)[number];
export const getSummary = (id: string, body: { kind: SummaryKind; lang: string; detail: "concise" | "detailed"; page_start?: number; page_end?: number }) =>
  call<IntelResult>(`/api/story/intel/${enc(id)}/summary`, { method: "POST", body });

export const STORY_STYLES = ["natural", "cinematic", "suspenseful", "horror", "emotional", "romance", "action", "sad", "comedy", "dramatic", "calm"] as const;
export type StoryStyle = (typeof STORY_STYLES)[number];
export const PACINGS = ["short", "normal", "relaxed"] as const;
export type Pacing = (typeof PACINGS)[number];
export const setStoryPrefs = (id: string, prefs: { style?: StoryStyle; pacing?: Pacing }) =>
  call<{ style?: StoryStyle; pacing?: Pacing }>(`/api/userdata/${enc(id)}/story-prefs`, { method: "PUT", body: prefs });

export interface Pronunciation {
  id: string; term: string; say_as: string; scope?: "book" | "global"; note?: string;
  /** Only in sentences that also contain this word/phrase. */
  context?: string | null;
  /** Only for this narration language's voice (empty: every voice that can say it). */
  voice?: "hi" | "en" | null;
}
export const listPronunciations = (mangaId?: string | null) =>
  call<Pronunciation[]>(`/api/pronunciations${mangaId ? `?manga_id=${enc(mangaId)}` : ""}`);
export const autoPronunciations = (mangaId: string, lang: string) =>
  call<{ entries: Pronunciation[]; reason: string }>(`/api/pronunciations/auto?manga_id=${enc(mangaId)}&lang=${enc(lang)}`);
export const addPronunciation = (p: { term: string; say_as: string; manga_id?: string | null; context?: string | null; voice?: "hi" | "en" | null }) =>
  call<Pronunciation>("/api/pronunciations", { method: "POST", body: p });
export const deletePronunciation = (itemId: string, mangaId?: string | null) =>
  call<unknown>(`/api/pronunciations/${enc(itemId)}${mangaId ? `?manga_id=${enc(mangaId)}` : ""}`, { method: "DELETE" });

// ---- Onboarding ----
export interface OnboardingState { completed?: boolean; skipped?: boolean; tutorial_steps_done?: string[]; tutorial_lang?: string }
export const getOnboarding = () => call<OnboardingState>("/api/onboarding");
export const putOnboarding = (body: { completed?: boolean; skipped?: boolean; step_done?: string; tutorial_lang?: string; reset?: boolean }) =>
  call<OnboardingState>("/api/onboarding", { method: "PUT", body });

// ---- Narration queue ----
export type QueueKind = "page" | "range" | "text" | "region";
export interface QueueItem {
  id: string; kind: QueueKind; page_start: number | null; page_end: number | null;
  region?: Region | null; text: string; label: string;
  status: "pending" | "playing" | "done" | "error"; repeat: boolean; progress: number;
}
export interface QueueState { items: QueueItem[]; index: number; repeat_queue: boolean; updated_at?: string }
export interface SavedQueue { id: string; name: string; items: QueueItem[]; repeat_queue: boolean; created_at: string }
export const getQueue = (id: string) => call<{ queue: QueueState; saved_queues: SavedQueue[] }>(`/api/userdata/${enc(id)}/queue`);
export const putQueue = (id: string, q: QueueState) =>
  call<QueueState>(`/api/userdata/${enc(id)}/queue`, { method: "PUT", body: { items: q.items, index: q.index, repeat_queue: q.repeat_queue } });
export const saveQueueAs = (id: string, name: string) => call<SavedQueue>(`/api/userdata/${enc(id)}/queue/save`, { method: "POST", body: { name } });
export const loadSavedQueue = (id: string, qid: string) => call<QueueState>(`/api/userdata/${enc(id)}/queue/load/${enc(qid)}`, { method: "POST" });
export interface SpeechPage { page: number; source: "ai" | "ocr" | "none"; text: string }
export const getSpeechText = (id: string, pages: number[], lang: string) =>
  call<{ pages: SpeechPage[] }>(`/api/story/intel/${enc(id)}/speech-text`, { method: "POST", body: { pages, lang } });

// ---- Library management, stats, history ----
export const setLibraryFlags = (id: string, f: { favorite?: boolean; hidden?: boolean; title?: string; clear_title?: boolean }) =>
  call<{ favorite?: boolean; hidden?: boolean; custom_title?: string | null }>(`/api/library/${enc(id)}/flags`, { method: "PATCH", body: f });
export interface DeletionImpact {
  title: string; managed_file: boolean; bookmarks: number; highlights: number; notes: number;
  saved_queues: number; ocr_pages_cached: number; has_progress: boolean; story_files: number; note: string;
}
export const getDeletionImpact = (id: string) => call<DeletionImpact>(`/api/library/${enc(id)}/deletion-impact`);

// ---- Recently deleted (trash) and cover ----
export interface TrashItem { kind: "manga" | "book"; manga_id: string; title: string; page_count: number; source_type: string; deleted_at: string }
export const listTrash = () => call<TrashItem[]>("/api/trash");
export const restoreFromTrash = (id: string) => call<{ restored: boolean; title: string }>(`/api/trash/${enc(id)}/restore`, { method: "POST" });
export const deleteForever = (id: string) => call<{ deleted: boolean }>(`/api/trash/${enc(id)}`, { method: "DELETE" });
export const emptyTrash = () => call<{ deleted: number }>("/api/trash", { method: "DELETE" });
export const setCoverFromPage = (id: string, page: number) =>
  call<{ cover_url: string; cover_page: number }>(`/api/library/${enc(id)}/cover`, { method: "POST", body: { page } });
export interface BookStats {
  manga_id: string; title: string; pages: number; pages_viewed: number; furthest_page: number;
  seconds_read: number; narration_seconds: number; sessions: number; completed: boolean; last_opened_at: string | null;
}
export interface StatsResponse {
  totals: { seconds_read: number; narration_seconds: number; pages_viewed: number; books_started: number;
    books_completed: number; bookmarks: number; notes: number; highlights: number };
  books: BookStats[]; note: string;
}
export const getStats = () => call<StatsResponse>("/api/stats");
export interface HistoryEntry { manga_id: string; title: string; page: number; at?: string; [k: string]: unknown }
export const getHistory = (limit = 100) => call<HistoryEntry[]>(`/api/history?limit=${limit}`);

export const putCharacterVoices = (id: string, enabled: boolean, map: Record<string, string>) =>
  call<{ enabled: boolean; map: Record<string, string> }>(`/api/userdata/${enc(id)}/character-voices`, { method: "PUT", body: { enabled, map } });
