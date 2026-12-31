// One line of the story memory, as words. The AI fills these fields, so any of
// them can be missing: what is there is shown, never the raw data.
export interface MemoryLine { text?: string; name?: string; page?: number; pages?: number[]; [k: string]: unknown }

export function memoryLine(it: MemoryLine): string {
  const s = (k: string) => (typeof it[k] === "string" ? (it[k] as string).trim() : "");
  const pair = [s("a"), s("b")].filter(Boolean).join(" & ");
  const parts = [...new Set([s("name") || pair, s("relation"), s("text"), s("description"), s("summary")].filter(Boolean))];
  const pages = it.page ? ` (p.${it.page})` : Array.isArray(it.pages) && it.pages.length ? ` (p.${it.pages.join(", ")})` : "";
  return `${parts.join(" — ") || "(no words)"}${pages}`;
}
