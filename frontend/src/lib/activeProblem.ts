// Page-level problems that are still true after a refresh (22 Dec, owner's
// rule: a refresh keeps an active warning, drops a solved one, and never makes
// one up). Problems of Gemini itself (busy, quota, key) are NOT kept here: the
// backend knows whether they are active (/api/ai/gemini/quota-status). Here:
// "this page could not be read" and "the voice stopped here", in this browser.
import { recoveryKind } from "./geminiRecovery.ts";

export interface SavedProblem {
  kind: "page" | "voice";
  /** Where: a page number, a picture id, "section:paragraph". */
  at: string;
  message: string;
  time: number;
}

interface Store { getItem(k: string): string | null; setItem(k: string, v: string): void; removeItem(k: string): void }

/** A voice problem is about this browser at that moment: later it is history.
 *  A page that could not be read stays so until it is read. */
export const VOICE_ACTIVE_MS = 15 * 60_000;

const keyOf = (place: string) => `mv.problem.${place}`;
const store = (s?: Store): Store | null => {
  try { return s ?? window.localStorage; } catch { return null; }
};

/** Is this failure about Gemini, the key or the connection (known to the
 *  backend), rather than about one page? */
export function isSharedProblem(code: string | null | undefined): boolean {
  return ["outage", "rate", "fatal"].includes(recoveryKind(code));
}

export function saveProblem(place: string, p: Omit<SavedProblem, "time">, now = Date.now(), s?: Store): void {
  try { store(s)?.setItem(keyOf(place), JSON.stringify({ ...p, time: now })); } catch { /* shown now, not after a refresh */ }
}

/** The problem is solved, or is being tried again. */
export function clearProblem(place: string, s?: Store): void {
  try { store(s)?.removeItem(keyOf(place)); } catch { /* ignore */ }
}

/** The saved problem if it is still active; an outdated one is removed. */
export function loadProblem(place: string, now = Date.now(), s?: Store): SavedProblem | null {
  try {
    const raw = store(s)?.getItem(keyOf(place));
    if (!raw) return null;
    const p = JSON.parse(raw) as SavedProblem;
    const ok = (p?.kind === "page" || p?.kind === "voice") && typeof p.at === "string" && typeof p.message === "string"
      && typeof p.time === "number" && (p.kind === "page" || (now - p.time < VOICE_ACTIVE_MS && p.time <= now + 60_000));
    if (ok) return p;
  } catch { /* damaged: not a problem we can vouch for */ }
  clearProblem(place, s);
  return null;
}
