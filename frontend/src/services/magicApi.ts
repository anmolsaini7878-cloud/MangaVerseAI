// Magic Copy-Paste API (local backend only; no keys ever pass through here).
import type { AppLanguage } from "../lib/languages";
import { API_BASE } from "./apiClient";

export interface MagicImage { sha: string; ext: string; w: number | null; h: number | null; bytes: number; complete: boolean; name: string | null; url: string | null }
/** What a capture observed (not a security audit of the website). */
export interface MagicCompatibility {
  site: "compatible" | "partially_compatible" | "restricted";
  chapter: "complete" | "incomplete" | "possibly_incomplete";
  headline: string | null;
  images_detected: number; images_captured: number; images_screen: number; images_reencoded: number;
  images_missing: number; images_restricted: number; missing_positions: number[]; duplicates: number;
  images_unique?: number; repeats_kept?: number; accidental_removed?: number; needs_user_action?: number; images_blank?: number;
  text_blocks: number; order_confidence: number | null;
  problems: { code: string; count: number; group: string; title: string; why: string; suggestion: string }[];
  note: string;
}

export interface MagicBlock {
  id: string;
  op: number;
  pos: number;
  kind: "heading" | "text" | "image" | "image_ref";
  text?: string;
  level?: number | null;
  role?: string;
  role_confidence?: number;
  role_reason?: string;
  role_evidence?: { role: string; weight: number; why: string }[];
  hints?: string[];
  seq?: number | null;
  speaker_in_text?: string;
  image?: MagicImage;
  missing_reason?: string;
  capture_method?: "original" | "page_copy" | "screen" | "converted";
  recovered_from?: string;
  /** Nearly one flat colour (a placeholder or blank area): shown, never counted as a captured page. */
  blank?: boolean;
  /** What the capture recorded for this picture (numbers only). */
  capture_diag?: { el?: number; doc?: number[]; vanished?: boolean; layers?: number; w?: number; h?: number;
    shot?: { slices?: number; scale?: number; top?: number } };
  url?: string | null;
  alt?: string | null;
  note?: string | null;
  position_unknown?: boolean;
}
export interface MagicFlag { type: string; severity: "info" | "warn"; blocks: string[]; why: string; numbers?: number[] }
export interface MagicLayout {
  view: "flow" | "strip" | "pages";
  direction: "ltr" | "rtl";
  kind: string | null;
  kind_label: string | null;
  confidence: number | null;
  reason: string | null;
  reading_mode: string | null;
  direction_set_by_user?: boolean;
  direction_confidence?: number;
  direction_evidence?: { source: string; says: string; weight: number; why: string }[];
}
export interface OrderEvidence { blocks: string[]; basis: string; confidence: number; why: string }
export interface MagicCounts {
  images: number; image_links_not_captured: number; text_blocks: number; headings: number; text_chars: number;
  images_detected?: number; images_as_data?: number; images_reencoded?: number; images_reference_only?: number;
  images_missing_by_reason?: Record<string, number>; duplicates?: number;
  images_screen?: number; images_recovered?: number; missing_positions?: number[];
}
export interface MagicProgress { block: string | null; lang: AppLanguage; ai: boolean; mode: "auto" | "manual"; at: string; /** false: `ai` was the app's default, not the listener's choice. */ ai_chosen?: boolean; /** How far this part was heard, in the text `check` stands for (lib/heard). */ offset?: number; check?: string }
export interface MagicOp {
  op: number; via: string; at: string; status: string; expected_files: number; received_files: number;
  counts: { received: number; added: number; already_captured: number; links_filled: number };
  notes: string[]; lazy_not_loaded: number; failed_images: { url: string; reason: string }[];
  parts?: number; capture?: { icons?: number; furniture?: number; link_thumbs?: number; reencoded?: number; scrolled?: boolean; scroller?: string } | null;
}
export interface MagicGrouping {
  series: string | null;
  chapter_number: string | null;
  chapter_title?: string | null;
  confidence: number;
  by: "owner" | "capture";
  why: string;
}

export interface MagicSessionSummary {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  info: { title?: string | null; series?: string | null; chapter_number?: string | null; site?: string | null;
    /** Set when the session file was unreadable and its previous saved version was used. */
    recovered?: { from: string; problem: string; at: string; saved_at?: string | null } };
  language: string | null;
  chinese_script?: ChineseScript | null;
  /** Pictures clearly in different languages (e.g. ["en", "ja"]). */
  mixed_languages?: string[] | null;
  source_url: string | null;
  counts: MagicCounts | null;
  layout: MagicLayout | null;
  completeness: { status: string; reasons: string[] } | null;
  compatibility?: MagicCompatibility | null;
  progress: MagicProgress | null;
  receiving: boolean;
  /** Series / chapter for the list, from the capture or set by the owner. */
  grouping?: MagicGrouping | null;
}
export interface MagicSession extends MagicSessionSummary {
  blocks: MagicBlock[];
  reconstruction: {
    order: string[]; skipped: string[]; flags: MagicFlag[]; layout: MagicLayout; counts: MagicCounts;
    order_evidence?: OrderEvidence[]; associations?: Record<string, string>; order_confidence?: number;
  } | null;
  analysis?: { ocr_lang: string; at: string; script?: string | null } | null;
  ops: MagicOp[];
  corrections: { moves: { id: string; before: string | null }[]; skipped: string[]; direction?: string; view?: string };
}

async function json<T>(r: Response): Promise<T> {
  if (!r.ok) {
    let detail = `${r.status} ${r.statusText}`;
    try {
      const b = await r.json();
      if (typeof b?.detail === "string") detail = b.detail;
    } catch {
      /* keep status */
    }
    throw new Error(detail);
  }
  return (await r.json()) as T;
}

const base = `${API_BASE}/api/magic/sessions`;
const post = (url: string, body: unknown, signal?: AbortSignal) =>
  fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });

/** Local-only preparation (text recognition + layout) of the pictures from
 *  ``fromBlock`` on, in the background while the reader looks at the chapter.
 *  ``narratedIn``: AI narration in this language is on, so the pictures are also
 *  looked at for its requests. Never an AI request. A later call (new place) replaces the earlier one. */
export async function prepareMagicPictures(id: string, ocrLang: string, fromBlock: string | null, narratedIn: string | null = null): Promise<void> {
  await fetch(`${base}/${id}/prepare-pictures`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ ocr_lang: ocrLang, from_block: fromBlock, ...(narratedIn ? { narrated_in: narratedIn } : {}) }) });
}
/** Leaving the chapter: stop its background preparation (works while the page unloads). */
export function stopMagicPictures(id: string): void {
  void fetch(`${base}/${id}/prepare-pictures`, { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ stop: true }), keepalive: true }).catch(() => undefined);
}

export async function listMagicSessions(): Promise<MagicSessionSummary[]> {
  return (await listMagicLibrary()).sessions;
}
/** Series -> chapters, as the backend groups them (view only). */
export interface MagicSeriesGroup { series: string; known: boolean; notes: string[]; chapters: string[] }
export async function listMagicLibrary(): Promise<{ sessions: MagicSessionSummary[]; series: MagicSeriesGroup[] }> {
  const r = await json<{ sessions: MagicSessionSummary[]; series?: MagicSeriesGroup[] }>(await fetch(base));
  return { sessions: r.sessions, series: r.series ?? [] };
}
/** The owner's own series name / chapter number (empty values clear it). */
export async function setMagicGrouping(id: string, series: string, chapterNumber: string): Promise<MagicGrouping | null> {
  const r = await fetch(`${base}/${id}/grouping`, {
    method: "PUT", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ series, chapter_number: chapterNumber }),
  });
  return (await json<{ grouping: MagicGrouping | null }>(r)).grouping;
}
export async function createMagicSession(title = ""): Promise<MagicSession> {
  return json(await post(base, { title }));
}
export async function getMagicSession(id: string): Promise<MagicSession> {
  return json(await fetch(`${base}/${id}`));
}
export async function deleteMagicSession(id: string): Promise<void> {
  await json(await fetch(`${base}/${id}`, { method: "DELETE" }));
}

export interface CapturePartResult { session: MagicSession; op: number; final: boolean }
export async function sendCapturePart(
  id: string,
  manifest: Record<string, unknown>,
  files: { name: string; type: string; bytes: Uint8Array; index: number }[],
): Promise<CapturePartResult> {
  const fd = new FormData();
  fd.append("manifest", JSON.stringify(manifest));
  fd.append("file_index", JSON.stringify(files.map((f) => f.index)));
  for (const f of files) fd.append("files", new Blob([f.bytes as BlobPart], { type: f.type || "application/octet-stream" }), f.name || `image-${f.index + 1}`);
  return json(await fetch(`${base}/${id}/capture`, { method: "POST", body: fd }));
}

export async function correctMagic(id: string, action: string, args: { id?: string; before?: string | null; value?: string } = {}): Promise<MagicSession> {
  return json(await post(`${base}/${id}/corrections`, { action, ...args }));
}
export async function saveMagicProgress(id: string, p: Omit<MagicProgress, "at"> & { client_ts: number }, leaving = false): Promise<void> {
  await fetch(`${base}/${id}/progress`, { method: "PUT", keepalive: leaving, headers: { "Content-Type": "application/json" }, body: JSON.stringify(p) });
}
export function magicImageUrl(id: string, sha: string): string {
  return `${base}/${id}/images/${sha}`;
}

export interface TextPrep {
  ok: boolean;
  units: Record<string, { spoken: string | null; source: "original" | "translation" | "needs_translation" }>;
  translated: number;
  needs_translation: number;
  error_code?: string;
  error?: string;
  retry_after_s?: number | null;
  /** Held back in MangaVerse: Gemini was not asked. */
  not_sent?: boolean;
}
export async function prepareMagicText(id: string, lang: string, ai: boolean, signal?: AbortSignal, priority: AskPriority = "now", session?: string): Promise<TextPrep> {
  return json(await post(`${base}/${id}/narration/text`, { lang, ai, ...(priority === "now" ? {} : { priority }), ...(session ? { session } : {}) }, signal));
}
/** The parts of the text that can be spoken already while the rest is being
 *  translated. Only looks: no Gemini request. */
export async function arrivedMagicText(id: string, lang: string): Promise<Pick<TextPrep, "units">> {
  return json(await fetch(`${base}/${id}/narration/text/arrived?lang=${encodeURIComponent(lang)}`));
}
import type { AskPriority } from "../lib/geminiRecovery";

export interface ImageNarration {
  ok: boolean;
  spoken?: string;
  source?: "ai" | "ocr";
  script?: { speaker: string | null; text: string; kind: string }[] | null;
  /** Story style the narration was made in (sets the overall pace, as in the Reader). */
  style?: string;
  cached?: boolean;
  /** Every check saved with this picture's narration (shown, never spoken). */
  warnings?: string[];
  error_code?: string;
  /** needs_ai: "translation_required" (text was read), "not_sure" (only wrong letters were read) or "no_text". */
  reason?: string;
  error?: string;
  /** Temporary trouble: seconds until asking again makes sense. */
  retry_after_s?: number | null;
  /** Held back in MangaVerse: Gemini was not asked. */
  not_sent?: boolean;
}
/** `group` (1-3): read-ahead may let the backend read this picture and the next
 *  ones not narrated yet in ONE Gemini request (each is saved on its own). */
export async function narrateMagicImage(id: string, block: string, lang: string, ai: boolean, ocrLang: string, signal?: AbortSignal, group = 1,
  priority: AskPriority = "now", session?: string, beyond = false, slow = false): Promise<ImageNarration & { nothing?: boolean }> {
  // "ahead" (read-ahead): the backend's shared Gemini gate serves pictures
  // someone is waiting for first.
  return json(await post(`${base}/${id}/blocks/${block}/narration`,
    { lang, ai, ocr_lang: ocrLang, ...(group > 1 ? { group } : {}), ...(priority === "now" ? {} : { priority }), ...(session ? { session } : {}), ...(beyond ? { beyond } : {}), ...(slow ? { slow } : {}) }, signal));
}

/** OCR language for the images, from the chapter's detected language. */
export { AUTO_OCR, chapterOcrLang, needsAi, ocrLangFor, OCR_LANG_OPTIONS, pictureOcrLang, type ChineseScript } from "../lib/magicOcrLang";
import type { ChineseScript } from "../lib/magicOcrLang";

export interface PictureBlock {
  order: number; text: string; box: [number, number, number, number]; panel: number | null;
  kind: string; kind_confidence: number; kind_reason: string; order_confidence: number;
}
export interface AiOrder { order: number[]; confidence: number; direction: string | null; why: string; accepted: boolean; changed: boolean }
export interface PictureAnalysis {
  text: string; lang: string; notes: string[]; order_source: "local" | "ai"; cached: boolean;
  layout: { blocks: PictureBlock[]; method: string; order_confidence: number; uncertain: { blocks: number[]; why: string }[];
    direction: string; vertical_text_blocks?: number } | null;
  ai_order?: AiOrder | null;
}
export async function analysePicture(id: string, block: string, lang: string): Promise<PictureAnalysis> {
  return json(await fetch(`${base}/${id}/blocks/${block}/ocr?lang=${encodeURIComponent(lang)}`, { method: "POST" }));
}
export async function setMagicAnalysis(id: string, ocrLang: string): Promise<MagicSession> {
  return json(await post(`${base}/${id}/analysis`, { ocr_lang: ocrLang }));
}
export interface AiOrderResult extends Partial<AiOrder> { ok: boolean; cached?: boolean; error_code?: string; error?: string }
export async function askAiOrder(id: string, block: string, lang: string): Promise<AiOrderResult> {
  return json(await post(`${base}/${id}/blocks/${block}/ai-order`, { lang }));
}

/** Names in this chapter's narration, said the way their language says them
 *  (for the voice only; read from saved narration, no AI request). */
export async function getMagicAutoNames(id: string, lang: "hi" | "en"): Promise<{ term: string; say_as: string }[]> {
  const r = await fetch(`${base}/${encodeURIComponent(id)}/pronunciations/auto?lang=${lang}`);
  if (!r.ok) throw new Error(`names ${r.status}`);
  return ((await r.json()) as { entries: { term: string; say_as: string }[] }).entries;
}
