// How a book opens the first time: the view chosen in Settings. A saved place
// (mode and zoom of that book) always wins, and so does a recognised webtoon.
import type { ReaderMode } from "./readerNav";

/** Set when the reader's zoom is chosen in Settings. The stored default (120 %)
 *  was never used before, so on its own it is not a choice anybody made. */
export const ZOOM_CHOSEN_KEY = "mv-default-zoom-chosen";

/** Settings that hold in the Reader for every book. Missing = as always. */
export interface ReaderRules { keys: boolean; autosave: boolean; fit: boolean }
export function readerRules(s: { keyboard_nav?: boolean; autosave_progress?: boolean; fit_to_screen?: boolean } | null): ReaderRules {
  return { keys: s?.keyboard_nav !== false, autosave: s?.autosave_progress !== false, fit: s?.fit_to_screen !== false };
}

export function defaultView(
  settings: { reader_mode?: string; default_zoom?: number } | null,
  recommended: string | null | undefined,
  store: Pick<Storage, "getItem">,
): { mode?: ReaderMode; zoom?: number } {
  if (!settings) return {};
  const out: { mode?: ReaderMode; zoom?: number } = {};
  const m = settings.reader_mode;
  if (recommended !== "vertical" && (m === "single" || m === "double" || m === "vertical")) out.mode = m;
  let chosen = false;
  try { chosen = store.getItem(ZOOM_CHOSEN_KEY) === "1"; } catch { /* storage switched off */ }
  const z = settings.default_zoom;
  if (chosen && typeof z === "number" && z >= 0.4 && z <= 4) out.zoom = z;
  return out;
}
