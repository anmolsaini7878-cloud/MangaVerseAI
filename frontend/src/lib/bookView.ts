// The visual Books Reader: pure helpers (page tree, look settings, places).

export interface BookNode {
  t: string;
  a?: Record<string, unknown> & { style?: Record<string, string>; colour?: Record<string, string>; class?: string; id?: string };
  c?: BookChild[];
  /** The paragraph (as narrated, marked and saved) these words belong to. */
  p?: number;
  /** The section's title. */
  h?: 1;
  /** Marks on these words. */
  m?: string[];
}
export type BookChild = string | BookNode;

export interface TocEntry { title: string; depth: number; chapter: number; id?: string; paragraph?: number; page?: number }

export interface BookLayout {
  kind: "epub" | "content" | "pdf" | "text";
  toc: TocEntry[];
  /** Per section: its title is printed in the book (not a name MangaVerse gave). */
  titled: boolean[];
  limits: string[];
  fixed?: boolean;
  sizes?: [number, number][];
  /** PDF: the page each paragraph begins on. */
  starts?: number[][];
  /** PDF: the first [section, paragraph] of each page. */
  firsts?: [number, number][];
}

export interface ChapterView {
  kind: string;
  pages: { nodes: BookChild[]; size?: [number, number] }[];
  css: string;
  colours: string;
  fixed?: boolean;
  note?: string;
}

export interface PdfLine { x: number; y: number; w: number; h: number; text?: string; c?: number; p?: number }

// ------------------------------------------------------------------ the look
export interface Look {
  view: "original" | "text";
  mode: "scroll" | "one" | "two";
  theme: "dark" | "sepia" | "light";
  font: "book" | "serif" | "sans";
  size: number; // %
  line: number; // 0 = the book's own
  width: "narrow" | "normal" | "wide";
  align: "book" | "left" | "justify";
  zoom: number; // PDF pages, %
}
export const DEFAULT_LOOK: Look = { view: "original", mode: "scroll", theme: "dark", font: "book", size: 100, line: 0, width: "normal", align: "book", zoom: 100 };
export const SIZE = { min: 70, max: 220, step: 10 };
export const ZOOM = { min: 50, max: 300, step: 25 };
const KEY = "mv.books.look";
const CHOICES: { [K in keyof Look]?: readonly Look[K][] } = {
  view: ["original", "text"], mode: ["scroll", "one", "two"], theme: ["dark", "sepia", "light"], font: ["book", "serif", "sans"],
  width: ["narrow", "normal", "wide"], align: ["book", "left", "justify"], line: [0, 1.4, 1.6, 1.8, 2, 2.2],
};
const clamp = (n: number, r: { min: number; max: number }) => Math.max(r.min, Math.min(r.max, n));

/** Saved settings, piece by piece: anything unknown falls back to the default. */
export function readLook(raw: string | null): Look {
  let saved: Partial<Record<keyof Look, unknown>> = {};
  try { const x = JSON.parse(raw || "{}"); if (x && typeof x === "object") saved = x; } catch { /* defaults */ }
  const out = { ...DEFAULT_LOOK } as Record<string, unknown>;
  for (const [k, all] of Object.entries(CHOICES)) if ((all as unknown[]).includes(saved[k as keyof Look])) out[k] = saved[k as keyof Look];
  if (typeof saved.size === "number") out.size = clamp(saved.size, SIZE);
  if (typeof saved.zoom === "number") out.zoom = clamp(saved.zoom, ZOOM);
  return out as unknown as Look;
}
export function loadLook(): Look { try { return readLook(localStorage.getItem(KEY)); } catch { return DEFAULT_LOOK; } }
export function saveLook(l: Look) { try { localStorage.setItem(KEY, JSON.stringify(l)); } catch { /* not remembered */ } }

/** The reader's own choices, laid over the book's style; each one can be taken back. */
export function lookCss(l: Look): string {
  const out: string[] = [];
  const fonts = { serif: `Georgia, "Noto Serif", "Nirmala UI", "Yu Mincho", serif`, sans: `"Segoe UI", system-ui, "Nirmala UI", "Yu Gothic", sans-serif` };
  if (l.font !== "book") out.push(`.mv-bk, .mv-bk :not(code):not(pre):not(math *) { font-family: ${fonts[l.font]} !important; }`);
  if (l.line) out.push(`.mv-bk, .mv-bk :is(p, div, li, blockquote, dd, td) { line-height: ${l.line} !important; }`);
  if (l.align !== "book") out.push(`.mv-bk :is(p, li, blockquote, dd) { text-align: ${l.align} !important; }`);
  return out.join("\n");
}

// ------------------------------------------------------------------ the tree
const squeeze = (s: string) => s.replace(/\s+/g, "");

export function hasTitle(nodes: BookChild[]): boolean {
  return nodes.some((n) => typeof n !== "string" && (n.h === 1 || hasTitle(n.c ?? [])));
}

/** The words of one paragraph of a page, in order. */
function leaves(nodes: BookChild[], p: number, own: number | undefined, out: string[]): string[] {
  for (const n of nodes) {
    if (typeof n === "string") { if (own === p) out.push(n); }
    else leaves(n.c ?? [], p, n.p ?? own, out);
  }
  return out;
}

/** The tree with <mark> nodes around marked words. Words are found without
 *  regard to spaces, since a selection and the file may break lines differently. */
export function withMarks(nodes: BookChild[], marks: { id: string; quote: string; p: number }[]): BookChild[] {
  const byP = new Map<number, { id: string; from: number; to: number }[]>();
  for (const m of marks) {
    const q = squeeze(m.quote);
    if (!q) continue;
    const from = squeeze(leaves(nodes, m.p, undefined, []).join("")).indexOf(q);
    if (from >= 0) byP.set(m.p, [...(byP.get(m.p) ?? []), { id: m.id, from, to: from + q.length }]);
  }
  if (!byP.size) return nodes;
  const at = new Map<number, number>();
  const walk = (list: BookChild[], own: number | undefined): BookChild[] => list.flatMap((n): BookChild[] => {
    if (typeof n !== "string") return n.c ? [{ ...n, c: walk(n.c, n.p ?? own) }] : [n];
    const found = own === undefined ? undefined : byP.get(own);
    if (!found) return [n];
    const start = at.get(own!) ?? 0;
    const out: BookChild[] = [];
    let k = start, text = "", now = "";
    const flush = () => { if (text) out.push(now ? { t: "mark", m: now.split(" "), c: [text] } : text); text = ""; };
    for (const ch of n) {
      const blank = /\s/.test(ch);
      const ids = found.filter((f) => (blank ? f.from < k : f.from <= k) && f.to > k).map((f) => f.id).join(" ");
      if (ids !== now) { flush(); now = ids; }
      text += ch;
      if (!blank) k += ch.length;
    }
    flush();
    at.set(own!, k);
    return out;
  });
  return walk(nodes, undefined);
}

// ------------------------------------------------------------------- places
export interface SectionSize { chars?: number; paragraph_count: number }

/** How far into the book a place is, 0-100, counted in letters. */
export function percentAt(sections: SectionSize[], chapter: number, paragraphs: string[], paragraph: number): number {
  const total = sections.reduce((n, c) => n + (c.chars ?? 0), 0);
  if (!total) return 0;
  if (chapter >= sections.length - 1 && paragraph >= paragraphs.length - 1) return 100;
  const before = sections.slice(0, chapter).reduce((n, c) => n + (c.chars ?? 0), 0);
  return Math.min(99, Math.floor((100 * (before + paragraphs.slice(0, paragraph).reduce((n, p) => n + p.length, 0))) / total));
}

/** The place a percentage stands for. */
export function placeAt(sections: SectionSize[], percent: number): { chapter: number; paragraph: number } {
  const total = sections.reduce((n, c) => n + (c.chars ?? 0), 0);
  let left = (total * percent) / 100;
  for (let i = 0; i < sections.length; i++) {
    const size = sections[i].chars ?? 0;
    if (left < size || i === sections.length - 1) {
      return { chapter: i, paragraph: Math.max(0, Math.min(sections[i].paragraph_count - 1, Math.floor((left / Math.max(1, size)) * sections[i].paragraph_count))) };
    }
    left -= size;
  }
  return { chapter: 0, paragraph: 0 };
}

export const GAP = 56;
/** Pages of a section laid out in columns: how many, and which one a place is on. */
export function pageCount(scrollWidth: number, width: number): number { return Math.max(1, Math.round((scrollWidth + GAP) / (width + GAP))); }
export function pageOf(x: number, width: number): number { return Math.max(0, Math.floor((x + 1) / (width + GAP))); }

/** The entry of the contents list the reader is in. */
export function tocHere(toc: TocEntry[], chapter: number, paragraph: number): number {
  let best = -1;
  toc.forEach((e, i) => { if (e.chapter < chapter || (e.chapter === chapter && (e.paragraph ?? 0) <= paragraph && (!e.id || best < 0 || toc[best].chapter < chapter))) best = i; });
  return best;
}

/** Picture width to ask for: enough for the screen, in steps so it is reused. */
export function pictureWidth(css: number, ratio: number): number {
  return [800, 1200, 1600, 2400, 3200].find((w) => w >= css * Math.min(2, ratio || 1)) ?? 3200;
}
