// Magic Copy-Paste page checks (R4): what can honestly be said about pasted
// page images before they are imported. Pure functions; nothing is changed
// except the ORDER, and only when every image carries a page number.
//
// - Incomplete images: a file cut off before its end marker (an interrupted
//   download or copy) is reported, never silently imported as a full page.
// - Order: copying several files in Windows Explorer puts them on the
//   clipboard in SELECTION order, not page order. When every image name holds
//   a distinct page number, the numbered order is used (and said so).
// - Missing pages: gaps in that numbering ("page 4 is missing").
// - Odd sizes: a page much narrower/wider than the rest (often an ad, a
//   credit banner or a cropped page) is pointed out, not removed.
import type { ImageType } from "./pasteDetect.ts";

export interface CheckImage {
  name: string;
  type: ImageType;
  bytes: Uint8Array;
}

export interface PasteCheck {
  order: number[];              // indexes into the input, in the order to import
  reordered: boolean;
  missingNumbers: number[];
  incomplete: string[];         // names of cut-off images
  oddSize: string[];            // names of pages far from the usual width
  sizes: ({ w: number; h: number } | null)[];
}

/** Does the file end where its format says it must? */
export function isComplete(type: ImageType, b: Uint8Array): boolean {
  if (type === "image/jpeg") {
    let end = b.length;
    while (end > 2 && b[end - 1] === 0) end--;          // some tools pad with zeros
    return end >= 4 && b[end - 2] === 0xff && b[end - 1] === 0xd9;
  }
  if (type === "image/png") {
    const n = b.length;
    return n >= 12 && b[n - 8] === 0x49 && b[n - 7] === 0x45 && b[n - 6] === 0x4e && b[n - 5] === 0x44; // IEND
  }
  if (type === "image/gif") return b.length > 13 && b[b.length - 1] === 0x3b;
  if (type === "image/webp") {
    const size = (b[4] | (b[5] << 8) | (b[6] << 16) | (b[7] << 24)) >>> 0;
    return b.length >= size + 8;
  }
  if (type === "image/bmp") {
    const size = (b[2] | (b[3] << 8) | (b[4] << 16) | (b[5] << 24)) >>> 0;
    return b.length >= size;
  }
  return true;
}

const u16be = (b: Uint8Array, i: number) => (b[i] << 8) | b[i + 1];
const u16le = (b: Uint8Array, i: number) => b[i] | (b[i + 1] << 8);
const u32be = (b: Uint8Array, i: number) => ((b[i] << 24) | (b[i + 1] << 16) | (b[i + 2] << 8) | b[i + 3]) >>> 0;
const u32le = (b: Uint8Array, i: number) => (b[i] | (b[i + 1] << 8) | (b[i + 2] << 16) | (b[i + 3] << 24)) >>> 0;

/** Pixel size from the header (no decoding), or null. */
export function imageSize(type: ImageType, b: Uint8Array): { w: number; h: number } | null {
  try {
    if (type === "image/png" && b.length >= 24) return { w: u32be(b, 16), h: u32be(b, 20) };
    if (type === "image/gif" && b.length >= 10) return { w: u16le(b, 6), h: u16le(b, 8) };
    if (type === "image/bmp" && b.length >= 26) return { w: u32le(b, 18), h: Math.abs(u32le(b, 22) | 0) };
    if (type === "image/webp" && b.length >= 30) {
      const fourcc = String.fromCharCode(b[12], b[13], b[14], b[15]);
      if (fourcc === "VP8X") return { w: 1 + (b[24] | (b[25] << 8) | (b[26] << 16)), h: 1 + (b[27] | (b[28] << 8) | (b[29] << 16)) };
      if (fourcc === "VP8L") {
        const v = u32le(b, 21);
        return { w: (v & 0x3fff) + 1, h: ((v >> 14) & 0x3fff) + 1 };
      }
      if (fourcc === "VP8 ") return { w: u16le(b, 26) & 0x3fff, h: u16le(b, 28) & 0x3fff };
    }
    if (type === "image/jpeg") {
      let i = 2;
      while (i + 9 < b.length) {
        if (b[i] !== 0xff) { i++; continue; }
        const m = b[i + 1];
        if (m >= 0xc0 && m <= 0xcf && m !== 0xc4 && m !== 0xc8 && m !== 0xcc) return { h: u16be(b, i + 5), w: u16be(b, i + 7) };
        if (m === 0xd8 || m === 0x01 || (m >= 0xd0 && m <= 0xd7)) { i += 2; continue; }
        i += 2 + u16be(b, i + 2);
      }
    }
  } catch {
    /* unreadable header */
  }
  return null;
}

/** The page number in a file name: "page-012.png" -> 12, "Ch5_03.jpg" -> 3, "cover.png" -> null. */
export function pageNumber(name: string): number | null {
  const base = name.replace(/\.[a-z0-9]{2,5}$/i, "");
  const m = /(\d{1,5})(?!.*\d)/.exec(base);
  return m ? Number(m[1]) : null;
}

export function checkPages(images: CheckImage[]): PasteCheck {
  const n = images.length;
  let order = images.map((_, i) => i);
  const nums = images.map((im) => pageNumber(im.name));
  let reordered = false;
  let missingNumbers: number[] = [];
  const allNumbered = n >= 2 && nums.every((x) => x !== null) && new Set(nums).size === n;
  if (allNumbered) {
    const sorted = [...order].sort((a, b) => (nums[a] as number) - (nums[b] as number));
    reordered = sorted.some((v, i) => v !== order[i]);
    order = sorted;
    const vals = sorted.map((i) => nums[i] as number);
    for (let k = 1; k < vals.length; k++) {
      for (let x = vals[k - 1] + 1; x < vals[k] && missingNumbers.length < 50; x++) missingNumbers.push(x);
    }
    if (vals[vals.length - 1] - vals[0] > 3 * n) missingNumbers = []; // not a page sequence (e.g. ids)
  }
  const incomplete = images.filter((im) => !isComplete(im.type, im.bytes)).map((im) => im.name);
  const sizes = images.map((im) => imageSize(im.type, im.bytes));
  const widths = sizes.filter((s): s is { w: number; h: number } => !!s && s.w > 0).map((s) => s.w).sort((a, b) => a - b);
  const oddSize: string[] = [];
  if (widths.length >= 3) {
    const median = widths[Math.floor(widths.length / 2)];
    images.forEach((im, i) => {
      const s = sizes[i];
      if (s && (s.w < median * 0.6 || s.w > median * 1.6)) oddSize.push(im.name);
    });
  }
  return { order, reordered, missingNumbers, incomplete, oddSize, sizes };
}
