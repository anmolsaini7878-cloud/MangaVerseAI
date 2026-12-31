import * as pdfjsLib from "pdfjs-dist";

// PDF.js worker (bundled locally; no CDN). Vite resolves this URL.
pdfjsLib.GlobalWorkerOptions.workerSrc = new URL(
  "pdfjs-dist/build/pdf.worker.min.mjs",
  import.meta.url,
).toString();

export { pdfjsLib };

export type PdfDocument = Awaited<ReturnType<typeof pdfjsLib.getDocument>["promise"]>;
export type PdfPage = Awaited<ReturnType<PdfDocument["getPage"]>>;

export async function loadPdfFromArrayBuffer(data: ArrayBuffer): Promise<PdfDocument> {
  const task = pdfjsLib.getDocument({ data });
  return task.promise;
}

/** Extract selectable text from a page with PDF.js (no OCR). */
export async function pdfJsPageText(doc: PdfDocument, pageNumber: number): Promise<string> {
  const page = await doc.getPage(pageNumber);
  const content = await page.getTextContent();
  const parts: string[] = [];
  for (const item of content.items) {
    if (item && typeof (item as { str?: unknown }).str === "string") {
      parts.push((item as { str: string }).str);
    }
  }
  return parts.join(" ").replace(/\s+/g, " ").trim();
}

/** Render a page to a canvas element (for display or OCR). */
export async function renderPageToCanvas(
  doc: PdfDocument,
  pageNumber: number,
  canvas: HTMLCanvasElement,
  scale: number,
): Promise<void> {
  const page = await doc.getPage(pageNumber);
  const viewport = page.getViewport({ scale });
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("Could not get 2D canvas context");
  canvas.width = Math.floor(viewport.width);
  canvas.height = Math.floor(viewport.height);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  await page.render({ canvas, viewport }).promise;
}

/** Render a page to an offscreen canvas and return a PNG Blob (for OCR upload). */
export async function renderPageToPngBlob(doc: PdfDocument, pageNumber: number, scale = 2): Promise<Blob> {
  const canvas = document.createElement("canvas");
  await renderPageToCanvas(doc, pageNumber, canvas, scale);
  return await new Promise<Blob>((resolve, reject) => {
    canvas.toBlob((b) => (b ? resolve(b) : reject(new Error("canvas.toBlob returned null"))), "image/png");
  });
}
