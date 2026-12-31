// The Auto / Manual choice of Story Mode and Books, as those pages keep it.
const KEYS = ["mv-story-mode", "mv.books.progression"] as const;

/** True unless one of them was set to Manual (Auto is what both start with). */
export function readAutoAdvance(store?: Pick<Storage, "getItem">): boolean {
  try {
    const s = store ?? window.localStorage;
    return KEYS.every((k) => s.getItem(k) !== "manual");
  } catch { return true; }
}

export function writeAutoAdvance(on: boolean, store?: Pick<Storage, "setItem">): void {
  try {
    const s = store ?? window.localStorage;
    for (const k of KEYS) s.setItem(k, on ? "auto" : "manual");
  } catch { /* storage switched off: both stay on Auto */ }
}
