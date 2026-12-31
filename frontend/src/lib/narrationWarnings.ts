// Checker warnings saved with a narration (backend narration_checks.warning_list,
// plus older pages' order_check). Shown to the reader; never change playback.

/** One list, in order, without repeats or blanks. */
export function mergeWarnings(...lists: (readonly unknown[] | null | undefined)[]): string[] {
  const out: string[] = [];
  const seen = new Set<string>();
  for (const list of lists) {
    if (!Array.isArray(list)) continue;
    for (const w of list) {
      const s = typeof w === "string" ? w.trim() : "";
      if (s && !seen.has(s)) { seen.add(s); out.push(s); }
    }
  }
  return out;
}

/** Short status line for a page: "Page 3: ⚠ 2 checks - first warning". */
export function warningNote(page: number, warnings: readonly string[]): string | null {
  if (!warnings.length) return null;
  const first = warnings[0].length > 160 ? `${warnings[0].slice(0, 157)}...` : warnings[0];
  return `Page ${page}: ⚠ ${warnings.length} check${warnings.length > 1 ? "s" : ""} - ${first}`;
}
