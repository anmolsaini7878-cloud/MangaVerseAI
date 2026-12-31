// Magic Copy-Paste: analyse what the clipboard ACTUALLY contains (pure, tested).
//
// - Image files on the clipboard, and images embedded in pasted HTML as data:
//   URIs, are used, in clipboard order. Each is identified by its real file
//   signature (magic bytes), never by its name or claimed MIME type.
// - Exact duplicates (same bytes) are removed and counted.
// - Ordinary image LINKS in pasted HTML are only listed: nothing is downloaded
//   from websites here (the browser extension does user-initiated capture).
// - Plain text is kept for the Books reader (e.g. a web-novel chapter).
// Nothing missing is invented; the counts are reported as found.

export type ImageType = "image/png" | "image/jpeg" | "image/webp" | "image/gif" | "image/bmp";

export interface PastedFile {
  name: string;
  type: string;
  bytes: Uint8Array;
}

export interface PasteInput {
  files: PastedFile[];
  html: string;
  text: string;
}

export interface PastedImage {
  name: string;
  type: ImageType;
  bytes: Uint8Array;
  hash: string;
}

export interface PasteAnalysis {
  images: PastedImage[];
  duplicates: number;
  rejected: { name: string; reason: string }[];
  imageLinks: string[];
  text: string;
  /** The clipboard's HTML (kept so a pasted web chapter keeps its structure). */
  html: string;
  kind: "images" | "text" | "mixed" | "links-only" | "empty";
}

export const MAX_PASTE_IMAGES = 1000;
export const MAX_IMAGE_BYTES = 50 * 1024 * 1024;
export const MAX_PASTE_BYTES = 1024 * 1024 * 1024;
export const MIN_BOOK_TEXT = 200; // shorter text is not offered as a book

export const EXT: Record<ImageType, string> = {
  "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif", "image/bmp": "bmp",
};

/** Real image type from the first bytes, or null. */
export function sniffImage(b: Uint8Array): ImageType | null {
  if (b.length >= 8 && b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) return "image/png";
  if (b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return "image/jpeg";
  if (b.length >= 12 && b[0] === 0x52 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x46 &&
      b[8] === 0x57 && b[9] === 0x45 && b[10] === 0x42 && b[11] === 0x50) return "image/webp";
  if (b.length >= 6 && b[0] === 0x47 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x38) return "image/gif";
  if (b.length >= 2 && b[0] === 0x42 && b[1] === 0x4d) return "image/bmp";
  return null;
}

/** Content fingerprint for duplicate detection (works without crypto.subtle,
 *  which is unavailable on plain-http LAN pages). Two FNV-1a passes + length. */
export function fingerprint(b: Uint8Array): string {
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193 ^ b.length;
  for (let i = 0; i < b.length; i++) {
    h1 = Math.imul(h1 ^ b[i], 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ b[b.length - 1 - i], 0x5bd1e995) >>> 0;
  }
  return `${b.length.toString(16)}-${h1.toString(16)}-${h2.toString(16)}`;
}

function decodeBase64(s: string): Uint8Array | null {
  try {
    const bin = atob(s.replace(/\s+/g, ""));
    const out = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
    return out;
  } catch {
    return null;
  }
}

const IMG_SRC = /<img\b[^>]*?\bsrc\s*=\s*("([^"]*)"|'([^']*)'|([^\s>]+))/gi;

/** <img src> values from pasted HTML, in document order. */
export function imageSources(html: string): string[] {
  const out: string[] = [];
  for (const m of html.matchAll(IMG_SRC)) {
    const v = (m[2] ?? m[3] ?? m[4] ?? "").trim();
    if (v) out.push(v.replace(/&amp;/g, "&"));
  }
  return out;
}

export function analyzePaste(input: PasteInput): PasteAnalysis {
  const images: PastedImage[] = [];
  const rejected: { name: string; reason: string }[] = [];
  const seen = new Set<string>();
  const imageLinks: string[] = [];
  let duplicates = 0;
  let total = 0;

  const add = (name: string, bytes: Uint8Array) => {
    const type = sniffImage(bytes);
    if (!type) return rejected.push({ name, reason: "not a supported image (PNG, JPEG, WebP, GIF, BMP)" });
    if (bytes.length > MAX_IMAGE_BYTES) return rejected.push({ name, reason: "larger than 50 MB" });
    const hash = fingerprint(bytes);
    if (seen.has(hash)) {
      duplicates++;
      return;
    }
    if (images.length >= MAX_PASTE_IMAGES) return rejected.push({ name, reason: `more than ${MAX_PASTE_IMAGES} images` });
    if (total + bytes.length > MAX_PASTE_BYTES) return rejected.push({ name, reason: "the paste is larger than 1 GB" });
    seen.add(hash);
    total += bytes.length;
    images.push({ name, type, bytes, hash });
  };

  for (const f of input.files) add(f.name || "pasted image", f.bytes);
  let n = 0;
  for (const src of imageSources(input.html || "")) {
    const m = /^data:(image\/[a-z0-9.+-]+);base64,(.*)$/is.exec(src);
    if (m) {
      const bytes = decodeBase64(m[2]);
      if (bytes) add(`embedded image ${++n}`, bytes);
      else rejected.push({ name: `embedded image ${++n}`, reason: "damaged image data" });
    } else if (/^https?:\/\//i.test(src) && !imageLinks.includes(src)) {
      imageLinks.push(src);
    }
  }
  const text = (input.text || "").replace(/\r\n?/g, "\n").trim();
  const hasText = text.length >= MIN_BOOK_TEXT;
  const kind: PasteAnalysis["kind"] =
    images.length && hasText ? "mixed"
      : images.length ? "images"
        : hasText ? "text"
          : imageLinks.length ? "links-only" : "empty";
  return { images, duplicates, rejected, imageLinks, text, html: input.html || "", kind };
}

/** Archive entry names that keep the clipboard order (page-0001.png, ...). */
export function pageNames(images: PastedImage[]): string[] {
  const width = Math.max(4, String(images.length).length);
  return images.map((im, i) => `page-${String(i + 1).padStart(width, "0")}.${EXT[im.type]}`);
}
