// Fullscreen reader controls: video-player style overlay, auto-hide and the
// reader lock. Pure logic only (tested in readerControls.test.ts); the React
// overlay is components/reader/FullscreenControls.tsx.
import type { ScriptPart } from "./delivery.ts";
import { mergeWarnings } from "./narrationWarnings.ts";

/** Controls hide after this much inactivity (pointer, touch or key). */
export const CONTROLS_HIDE_MS = 3000;
/** The unlock button must be held this long: a brushed touch never unlocks. */
export const UNLOCK_HOLD_MS = 800;
/** A touch that moves less than this is a tap (shows/hides the controls). */
export const TAP_SLOP_PX = 12;

export const LOCK_PREF_KEY = "mangaverse.reader.lock";

type KV = Pick<Storage, "getItem" | "setItem">;

/** The remembered lock choice (applied when fullscreen starts). Default off. */
export function loadLockPreference(store: KV | null | undefined): boolean {
  try {
    return store?.getItem(LOCK_PREF_KEY) === "1";
  } catch {
    return false;
  }
}

export function saveLockPreference(store: KV | null | undefined, locked: boolean): void {
  try {
    store?.setItem(LOCK_PREF_KEY, locked ? "1" : "0");
  } catch {
    /* private mode / storage full: the lock still works, it is just not remembered */
  }
}

/**
 * What a key does while the reader is locked. Locked means accidental input
 * does nothing, so page and layout keys are ignored. Still allowed:
 * - "l" / "L": the deliberate keyboard unlock;
 * - Escape: the browser's own fullscreen exit is never blocked (the reader
 *   never traps the user).
 */
export function lockedKeyResult(key: string): "unlock" | "browser" | "ignore" {
  if (key === "l" || key === "L") return "unlock";
  if (key === "Escape") return "browser";
  return "ignore";
}

/** A touch or click that barely moved is a tap, not a swipe or a pan. */
export function isTap(dx: number, dy: number): boolean {
  return Math.hypot(dx, dy) < TAP_SLOP_PX;
}

/** Should the controls hide now? Never while the pointer is over them or a
 *  control has focus (e.g. the language list is open). */
export function shouldAutoHide(now: number, lastActivity: number, pointerOnControls: boolean, focusInControls: boolean): boolean {
  if (pointerOnControls || focusInControls) return false;
  return now - lastActivity >= CONTROLS_HIDE_MS;
}

export interface SavedPageNarration {
  text: string;
  script: ScriptPart[] | null;
  source: "ai" | "ocr";
  /** Checks saved with an AI page (only present when there are any). */
  warnings?: string[];
}

/**
 * The narration the reader plays for a page: saved AI narration first, then
 * the page's own text segments (OCR / PDF text) joined in order. Nothing is
 * generated here - a page without saved narration reports null and the
 * reader says so (it never makes an AI request behind the user's back).
 */
export function narrationForPage(
  page: number,
  ai: { page_number: number; narration?: string; text?: string; script?: unknown; warnings?: unknown; order_check?: unknown }[],
  plain: { page_number: number; text: string; order?: number }[],
): SavedPageNarration | null {
  const a = ai.find((x) => x.page_number === page);
  const aiText = (a?.narration ?? a?.text ?? "").trim();
  if (a && aiText) {
    const script = Array.isArray(a.script) && a.script.length ? (a.script as SavedPageNarration["script"]) : null;
    const warnings = mergeWarnings(a.warnings as unknown[] | undefined, a.order_check as unknown[] | undefined);
    return warnings.length ? { text: aiText, script, source: "ai", warnings } : { text: aiText, script, source: "ai" };
  }
  const parts = plain
    .filter((s) => s.page_number === page && s.text.trim())
    .sort((x, y) => (x.order ?? 0) - (y.order ?? 0))
    .map((s) => s.text.trim());
  return parts.length ? { text: parts.join("\n\n"), script: null, source: "ocr" } : null;
}

/** The page continuous narration moves to after `page`, or null at the end. */
export function nextNarrationPage(page: number, total: number, step: number): number | null {
  const n = page + Math.max(1, step);
  return n <= total ? n : null;
}
