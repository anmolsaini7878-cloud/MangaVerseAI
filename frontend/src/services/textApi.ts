// Notes in text (Books, Magic) and the meaning of selected words
// (backend/text_marks.py, understand.py).
import { absoluteApiUrl } from "./apiClient";
import type { Region } from "./v2Api";

async function call<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  const r = await fetch(absoluteApiUrl(path), {
    method, headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const j = await r.json().catch(() => null);
  if (!r.ok) throw new Error(typeof j?.detail === "string" ? j.detail : `${r.status} ${r.statusText}`);
  return j as T;
}

export type MarkKind = "book" | "magic";
export interface Mark {
  id: string; type: "bookmark" | "highlight" | "note"; section: number; anchor: string;
  quote: string; text: string; color: string; created_at: string;
}
const at = (kind: MarkKind, id: string) => `/api/marks/${kind}/${encodeURIComponent(id)}`;
export const listMarks = async (kind: MarkKind, id: string) => (await call<{ marks: Mark[] }>(at(kind, id))).marks;
export const addMark = (kind: MarkKind, id: string, m: Pick<Mark, "type" | "section" | "anchor"> & Partial<Mark>) => call<Mark>(at(kind, id), "POST", m);
export const editMark = (kind: MarkKind, id: string, markId: string, text: string) => call<Mark>(`${at(kind, id)}/${markId}`, "PATCH", { text });
export const deleteMark = (kind: MarkKind, id: string, markId: string) => call<unknown>(`${at(kind, id)}/${markId}`, "DELETE");

export interface Meaning {
  ok: boolean; text: string; translation?: string; meaning?: string; uncertain?: boolean; doubt?: string; cached?: boolean; error?: string;
}
export const askMeaning = (text: string, context: string, target_lang: string, book_id?: string) =>
  call<Meaning>("/api/understand", "POST", { text, context, target_lang, book_id });
export const areaText = (manga_id: string, page: number, region: Region) =>
  call<{ text: string; error: string }>("/api/understand/area", "POST", { manga_id, page, region });
