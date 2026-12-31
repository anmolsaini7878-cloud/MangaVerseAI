// "Continue where I left off": a tiny record of the last place the user was
// (which book, Reader or Story Mode, which page). Detailed state is restored by
// each view from the backend (reader position, story progress, AI pages);
// this only remembers WHERE to go. Backend reading history is the fallback
// when this browser has no record (cleared storage, other browser).

export type SessionMode = "reader" | "story";
export interface LastSession {
  manga_id: string;
  title?: string;
  mode: SessionMode;
  page: number;
  at: number;
}

const KEY = "mv-last-session";

export function saveLastSession(s: Omit<LastSession, "at">): void {
  if (!s.manga_id || !(s.page >= 1)) return;
  try {
    localStorage.setItem(KEY, JSON.stringify({ ...s, at: Date.now() }));
  } catch {
    /* storage full or disabled: the backend history still works */
  }
}

export function loadLastSession(): LastSession | null {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || "null");
    if (v && typeof v.manga_id === "string" && v.page >= 1 && (v.mode === "reader" || v.mode === "story")) return v;
  } catch {
    /* corrupt entry: ignore */
  }
  return null;
}

export function clearLastSession(): void {
  try { localStorage.removeItem(KEY); } catch { /* ignore */ }
}

/** Where the Continue button should go, and what to honestly tell the user. */
export function resumeTarget(
  local: LastSession | null,
  history: { manga_id: string; page: number; at?: string }[],
  existing: Set<string>,
): { manga_id: string; mode: SessionMode; page: number; exact: boolean } | null {
  const hist = history.find((h) => existing.has(h.manga_id));
  const histAt = hist?.at ? Date.parse(hist.at) : 0;
  if (local && existing.has(local.manga_id) && (!hist || local.at >= histAt - 60_000 || hist.manga_id === local.manga_id)) {
    return { manga_id: local.manga_id, mode: local.mode, page: local.page, exact: true };
  }
  if (hist) return { manga_id: hist.manga_id, mode: "reader", page: hist.page, exact: false };
  return null;
}

// ---- Books and Magic Copy-Paste -------------------------------------------
// Each keeps its exact place itself (Books: section + paragraph on the
// backend; Magic: the picture/paragraph in its chapter session). This only
// remembers WHICH book or Magic chapter was open last, so "Continue" can take
// the user straight back.

export type PlaceKind = "book" | "magic";
export interface LastPlace { kind: PlaceKind; id: string; title?: string; detail?: string; at: number }

const PLACE_KEY = "mv-last-place";

export function saveLastPlace(p: Omit<LastPlace, "at">): void {
  if (!p.id || (p.kind !== "book" && p.kind !== "magic")) return;
  try {
    localStorage.setItem(PLACE_KEY, JSON.stringify({ ...p, at: Date.now() }));
  } catch { /* storage full or disabled: each reader still restores its own place */ }
}

export function loadLastPlace(): LastPlace | null {
  try {
    const v = JSON.parse(localStorage.getItem(PLACE_KEY) || "null");
    if (v && (v.kind === "book" || v.kind === "magic") && typeof v.id === "string" && v.id && typeof v.at === "number") return v;
  } catch { /* corrupt entry: ignore */ }
  return null;
}

/** The Books/Magic place to offer on the Dashboard: only when it is newer
 *  than the manga place and still exists (never a deleted book/chapter). */
export function placeToOffer(place: LastPlace | null, manga: LastSession | null, exists: boolean): LastPlace | null {
  if (!place || !exists) return null;
  if (manga && manga.at > place.at) return null;
  return place;
}

export function placePath(p: LastPlace): string {
  return p.kind === "book" ? `/books/${p.id}` : `/magic-paste/${p.id}`;
}
