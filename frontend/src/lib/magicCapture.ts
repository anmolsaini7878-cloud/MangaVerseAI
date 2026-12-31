// Magic Copy-Paste: what the clipboard really holds, and how it is sent to the
// local backend (pure, tested). Nothing is removed here: duplicates and
// doubtful images are kept and flagged by the server's reconstruction, so the
// user sees them. Files that are not images (by their real signature) are
// reported, never sent as images.

import { sniffImage, type PastedFile } from "./pasteDetect.ts";

export interface ClipboardInput {
  files: PastedFile[];
  html: string;
  text: string;
}

export interface ClipboardSummary {
  kind: "text" | "images" | "mixed" | "links-only" | "empty";
  images: PastedFile[];
  rejected: { name: string; reason: string }[];
  embeddedImages: number;
  imageLinks: number;
  textChars: number;
  hasHtml: boolean;
}

const IMG_TAG = /<img\b[^>]*>/gi;

/** Count the image references in copied HTML without rendering it. */
export function countHtmlImages(html: string): { embedded: number; links: number } {
  let embedded = 0;
  let links = 0;
  for (const tag of html.match(IMG_TAG) ?? []) {
    if (/\bsrc\s*=\s*["']?\s*data:image\//i.test(tag)) embedded++;
    else if (/\b(src|data-src|data-lazy-src|data-original|srcset)\s*=/i.test(tag)) links++;
  }
  return { embedded, links };
}

/** Visible text of copied HTML, roughly (for the summary only). */
function htmlTextLength(html: string): number {
  return html
    .replace(/<(script|style|noscript|template)[\s\S]*?<\/\1>/gi, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&[a-z#0-9]+;/gi, " ")
    .replace(/\s+/g, " ")
    .trim().length;
}

export function summarizeClipboard(input: ClipboardInput): ClipboardSummary {
  const images: PastedFile[] = [];
  const rejected: { name: string; reason: string }[] = [];
  for (const f of input.files) {
    if (sniffImage(f.bytes)) images.push(f);
    else rejected.push({ name: f.name || "file", reason: f.type ? `not a supported image (${f.type})` : "not a supported image" });
  }
  const { embedded, links } = countHtmlImages(input.html || "");
  const textChars = Math.max(input.html ? htmlTextLength(input.html) : 0, (input.text || "").trim().length);
  const pics = images.length + embedded;
  const kind: ClipboardSummary["kind"] =
    pics && textChars ? "mixed" : pics ? "images" : textChars ? (links ? "mixed" : "text") : links ? "links-only" : "empty";
  return { kind, images, rejected, embeddedImages: embedded, imageLinks: links, textChars, hasHtml: !!input.html };
}

export interface UploadPart {
  /** Indexes into summary.images sent in this request. */
  files: number[];
  final: boolean;
}

/**
 * Split one paste into requests of at most ``maxBytes`` of image data. The
 * first part carries the description (HTML/text); later parts only files.
 * Every image is sent exactly once, in order.
 */
export function planParts(images: { bytes: Uint8Array }[], maxBytes: number, maxFiles = 40): UploadPart[] {
  const parts: UploadPart[] = [];
  let cur: number[] = [];
  let size = 0;
  images.forEach((im, i) => {
    if (cur.length && (size + im.bytes.length > maxBytes || cur.length >= maxFiles)) {
      parts.push({ files: cur, final: false });
      cur = [];
      size = 0;
    }
    cur.push(i);
    size += im.bytes.length;
  });
  parts.push({ files: cur, final: true });
  return parts;
}

/** Message for the paste area; never claims success before the server answers. */
export function summaryLine(s: ClipboardSummary): string {
  const bits: string[] = [];
  if (s.images.length) bits.push(`${s.images.length} image file${s.images.length === 1 ? "" : "s"}`);
  if (s.embeddedImages) bits.push(`${s.embeddedImages} embedded image${s.embeddedImages === 1 ? "" : "s"}`);
  if (s.imageLinks) bits.push(`${s.imageLinks} image link${s.imageLinks === 1 ? "" : "s"} (no image data)`);
  if (s.textChars) bits.push(`${s.textChars.toLocaleString("en")} characters of text`);
  if (!bits.length) return "The clipboard holds nothing that can be used (no text, no images).";
  const what = { text: "Text only", images: "Images only", mixed: "Text and images", "links-only": "Only image links", empty: "" }[s.kind];
  return `${what}: ${bits.join(", ")}.`;
}
