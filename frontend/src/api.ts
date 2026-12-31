// Backend API client. Local-first; no keys; honest error propagation.

export const API_BASE: string =
  (import.meta.env.VITE_API_BASE as string | undefined) ?? ""; // same-origin via the Vite /api proxy

export interface HealthInfo {
  status: string;
  app: string;
  version: string;
  pypdf_version: string;
  pillow_version: string | null;
  tesseract_available: boolean;
  tesseract_version: string | null;
  tesseract_languages: string[];
  ocr_supported_languages: string[];
  local_only: boolean;
  ai_story_engine: boolean;
}

export interface DocumentInfo {
  doc_id: string;
  original_filename: string;
  size_bytes: number;
  page_count: number;
  title: string | null;
  author: string | null;
  pdf_version: string | null;
  encrypted: boolean;
  file_url: string | null;
}

export interface PageTextResult {
  doc_id: string;
  page_number: number;
  text: string;
  source: "pypdf" | "ocr" | "none";
  ocr_used: boolean;
  ocr_lang: string | null;
  notes: string[];
}

async function asJson<T>(resp: Response): Promise<T> {
  if (!resp.ok) {
    let detail = `${resp.status} ${resp.statusText}`;
    try {
      const body = await resp.json();
      if (body && typeof body.detail === "string") detail = body.detail;
      else if (body && body.detail) detail = JSON.stringify(body.detail);
    } catch {
      /* keep status text */
    }
    throw new Error(detail);
  }
  return (await resp.json()) as T;
}

export async function getHealth(): Promise<HealthInfo> {
  return asJson<HealthInfo>(await fetch(`${API_BASE}/api/health`));
}

export async function uploadPdf(file: File): Promise<DocumentInfo> {
  const fd = new FormData();
  fd.append("file", file, file.name);
  return asJson<DocumentInfo>(await fetch(`${API_BASE}/api/pdfs/upload`, { method: "POST", body: fd }));
}

export async function getPageText(
  docId: string,
  pageNumber: number,
  lang = "auto",
  ocr: "auto" | "always" | "never" = "auto",
): Promise<PageTextResult> {
  const url = `${API_BASE}/api/pdfs/${docId}/pages/${pageNumber}/text?ocr=${ocr}&lang=${encodeURIComponent(lang)}`;
  return asJson<PageTextResult>(await fetch(url));
}

export async function ocrImageBlob(blob: Blob, lang = "auto", filename = "page.png"): Promise<string> {
  const fd = new FormData();
  fd.append("file", blob, filename);
  const resp = await fetch(`${API_BASE}/api/ocr?lang=${encodeURIComponent(lang)}`, { method: "POST", body: fd });
  const r = await asJson<{ text: string }>(resp);
  return r.text ?? "";
}

export async function getOcrLanguages(): Promise<{ available: string[]; supported: string[]; tesseract_available: boolean }> {
  return asJson(await fetch(`${API_BASE}/api/ocr/languages`));
}

export function pdfFileUrl(docId: string): string {
  return `${API_BASE}/api/pdfs/${docId}/file`;
}
