// MangaVerse Capture: pure helpers (no browser APIs), unit-tested with node.

export const MAX_IMAGES = 500;
export const MAX_IMAGE_BYTES = 30 * 1024 * 1024;
export const MAX_TOTAL_BYTES = 1024 * 1024 * 1024;
export const MIN_PAGE_SIDE = 300; // smaller images are icons, avatars, ads
export const TOKEN_RE = /^mvp_[A-Za-z0-9_-]{20,100}$/;

/** The app address: only this computer or a private (home/office) network. */
export function normalizeAppUrl(input) {
  let u;
  try {
    u = new URL(String(input || "").trim());
  } catch {
    throw new Error("Enter the app address, e.g. http://127.0.0.1:8000");
  }
  if (u.protocol !== "http:" && u.protocol !== "https:") throw new Error("The address must start with http://");
  if (u.username || u.password) throw new Error("The address must not contain a user name or password.");
  const h = u.hostname;
  const loopback = h === "127.0.0.1" || h === "localhost" || h === "[::1]";
  const m = /^(\d+)\.(\d+)\.(\d+)\.(\d+)$/.exec(h);
  const priv = m && (m[1] === "10" || (m[1] === "192" && m[2] === "168") ||
    (m[1] === "172" && Number(m[2]) >= 16 && Number(m[2]) <= 31));
  if (!loopback && !priv) throw new Error("For safety the extension only talks to MangaVerse on this computer or your home network.");
  return u.origin;
}

export function isLoopback(origin) {
  const h = new URL(origin).hostname;
  return h === "127.0.0.1" || h === "localhost" || h === "[::1]";
}

/** Page images in document order: big enough, loaded, no repeats. */
export function pickPageImages(found, minSide = MIN_PAGE_SIDE) {
  const seen = new Set();
  const out = [];
  for (const im of found || []) {
    if (!im || typeof im.src !== "string") continue;
    if (!/^(https?:|blob:|data:image\/)/i.test(im.src)) continue;
    if (!(im.w >= minSide && im.h >= minSide)) continue;
    if (seen.has(im.src)) continue;
    seen.add(im.src);
    out.push(im);
    if (out.length >= MAX_IMAGES) break;
  }
  return out;
}

/** Real image type from the bytes (the app checks again). */
export function sniffImage(b) {
  if (b.length >= 8 && b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) return "png";
  if (b.length >= 3 && b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) return "jpg";
  if (b.length >= 12 && b[0] === 0x52 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x46 &&
      b[8] === 0x57 && b[9] === 0x45 && b[10] === 0x42 && b[11] === 0x50) return "webp";
  if (b.length >= 4 && b[0] === 0x47 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x38) return "gif";
  if (b.length >= 2 && b[0] === 0x42 && b[1] === 0x4d) return "bmp";
  return null;
}

/** Host-permission patterns for the http(s) images that failed in the page. */
export function hostPatterns(srcs) {
  const set = new Set();
  for (const s of srcs) {
    try {
      const u = new URL(s);
      if (u.protocol === "https:" || u.protocol === "http:") set.add(`${u.protocol}//${u.hostname}/*`);
    } catch { /* ignore */ }
  }
  return [...set];
}

export function base64ToBytes(b64) {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

/** Check a list of {bytes} against the limits; returns {ok, skipped, reason}. */
export function checkCapture(items) {
  const ok = [];
  const skipped = [];
  let total = 0;
  for (const it of items) {
    const type = sniffImage(it.bytes);
    if (!type) { skipped.push({ src: it.src, reason: "not a PNG, JPEG, WebP, GIF or BMP image" }); continue; }
    if (it.bytes.length > MAX_IMAGE_BYTES) { skipped.push({ src: it.src, reason: "larger than 30 MB" }); continue; }
    if (total + it.bytes.length > MAX_TOTAL_BYTES) { skipped.push({ src: it.src, reason: "capture over 1 GB" }); continue; }
    total += it.bytes.length;
    ok.push({ ...it, type });
  }
  return { ok, skipped, total };
}

// ---- Magic Copy-Paste chapter capture (pure helpers, tested)

export const MAX_CHAPTER_BLOCKS = 20000;
export const CHAPTER_PART_BYTES = 48 * 1024 * 1024;
export const MAX_CHAPTER_BYTES = 1024 * 1024 * 1024;

/** Why an image is not captured as data. The app shows these per image and
 *  counts them; the words here are what the user reads. */
export const MISSING_REASONS = {
  not_loaded: "had not loaded on the page (scroll to it, or use automatic scrolling, and capture again)",
  broken: "failed to load on the page itself (missing or broken image)",
  http_error: "the site refused to give this image",
  placeholder: "only an empty placeholder was shown in its place (the page itself had not appeared)",
  blocked_cross_site: "it comes from another site that does not let the page read it (you can allow that image site and add it)",
  canvas_protected: "it is drawn on a canvas the site protects; it cannot be read",
  canvas_empty: "the canvas on the page was empty (not drawn yet)",
  frame_other_site: "it is inside an embedded frame from another site, which cannot be read",
  too_large: "larger than 30 MB",
  not_image: "not a supported image format",
  stopped: "the capture was stopped before this image was read",
  over_limit: "the chapter is over the 1 GB capture limit",
  timeout: "it took too long to download (check your connection and retry)",
  network: "the download failed (network problem; retry)",
  needs_interaction: "the website shows it only after a click (click it on the page, then retry)",
  no_permission: "Chrome did not allow the capture (open the extension from its toolbar button, then retry)",
  unknown: "it could not be read; the exact reason could not be determined",
};
// Failures where a copy of the picture as displayed on screen can still help.
export const SCREEN_RETRY = new Set(["blocked_cross_site", "http_error", "canvas_protected", "timeout", "network", "unknown", "not_image", "placeholder"]);

/** The largest candidate of a srcset (by w, else by x density). */
export function bestFromSrcset(srcset) {
  let best = null;
  let bestScore = -1;
  for (const part of String(srcset || "").split(/,\s+(?=\S)/)) {
    const [url, desc] = part.trim().split(/\s+/);
    if (!url) continue;
    const m = /^(\d+(?:\.\d+)?)([wx])$/.exec(desc || "1x");
    const score = m ? Number(m[1]) * (m[2] === "x" ? 1000 : 1) : 1000;
    if (score > bestScore) { best = url; bestScore = score; }
  }
  return best;
}

/** A short reason for a failed fetch, from the HTTP status or the exception. */
export function fetchFailure(status) {
  if (status === 404 || status === 410) return { code: "broken", detail: `HTTP ${status}` };
  if (status) return { code: "http_error", detail: `HTTP ${status}` };
  return { code: "blocked_cross_site", detail: "" };
}

/** The page address without query or fragment (they can hold session data). */
export function cleanSourceUrl(url) {
  try {
    const u = new URL(url);
    if (!/^https?:$/.test(u.protocol)) return "";
    return u.origin + u.pathname;
  } catch {
    return "";
  }
}

/** What the capture saw for one picture (numbers only; no page content):
 *  element number, document position, layers merged, decoded size, screen copy. */
export function diagOf(b, g) {
  const n = (v) => (Number.isFinite(v) ? Math.round(v) : null);
  const d = { el: Number.isInteger(b.el) ? b.el : null, doc: Array.isArray(b.doc) ? b.doc.slice(0, 4).map(n) : null };
  if (b.vanished) d.vanished = true;
  if (b.layers_merged) d.layers = b.layers_merged;
  if (g && g.w) { d.w = n(g.w); d.h = n(g.h); }
  if (g && g.shot) d.shot = g.shot;
  return d;
}

const reasonText = (code, detail) => (MISSING_REASONS[code] || code) + (detail ? ` (${detail})` : "");

/**
 * Ordered chapter blocks from the in-page walk + the image bytes that could be
 * read. Every image keeps its place: read ones point at a file, the others
 * carry a reason code + the words for it. Returns {blocks, files, parts, stats}.
 * got: Map(key -> {bytes, reencoded, source} | {error_code, detail}); key = b.key || b.url.
 * parts: lists of file indexes, each at most maxBytes (one file may exceed it alone).
 */
export function buildChapterCapture(walk, got, maxBytes = CHAPTER_PART_BYTES) {
  const blocks = [];
  const files = [];
  const seen = new Map();
  const stats = { images: 0, as_data: 0, missing: {}, reencoded: 0, bytes: 0 };
  const miss = (b, code, detail) => {
    stats.missing[code] = (stats.missing[code] || 0) + 1;
    blocks.push({ kind: "image", url: /^https?:/i.test(b.url || "") ? b.url : "", attrs: b.attrs || {}, source: b.source || "img",
      error_code: code, error: reasonText(code, detail), ordinal, diag: diagOf(b, got.get(b.key || b.url)) });
  };
  let ordinal = -1;
  let prev = null; // the previous picture, if no text came after it
  stats.accidental = 0;
  for (const b of walk.slice(0, MAX_CHAPTER_BLOCKS)) {
    if (b.kind === "image") {
      ordinal++;
      // The same picture stacked on the same spot right after itself (a
      // placeholder under the real picture, a duplicated element): one
      // picture shown twice by accident - one record. A repeat elsewhere in
      // the chapter (cover, recap) is kept.
      if (prev && accidentalRepeat(prev, b, got)) { stats.accidental++; continue; }
      prev = b;
    } else if ((b.kind === "text" || b.kind === "heading") && (b.text || "").trim()) prev = null;
    if (b.kind === "text" || b.kind === "heading") {
      if ((b.text || "").trim()) {
        const extra = b.kind === "text" ? { ctx: (b.ctx || "").slice(0, 300), italic: !!b.italic, caption: !!b.caption } : {};
        blocks.push({ kind: b.kind, text: b.text.slice(0, 20000), level: b.level ?? null, ...extra });
      }
      continue;
    }
    if (b.kind !== "image") continue;
    stats.images++;
    if (b.error_code) { miss(b, b.error_code, b.detail); continue; }
    if (b.broken) { miss(b, "broken"); continue; }
    if (b.lazy) { miss(b, "not_loaded"); continue; }
    const g = got.get(b.key || b.url);
    if (!g || !g.bytes) { miss(b, (g && g.error_code) || "blocked_cross_site", g && g.detail); continue; }
    if (g.blank) stats.blank = (stats.blank || 0) + 1;
    const ext = sniffImage(g.bytes);
    if (!ext) { miss(b, "not_image"); continue; }
    if (g.bytes.length > MAX_IMAGE_BYTES) { miss(b, "too_large"); continue; }
    const k = b.key || b.url;
    let idx = seen.get(k);
    if (idx === undefined) {
      if (stats.bytes + g.bytes.length > MAX_CHAPTER_BYTES) { miss(b, "over_limit"); continue; }
      idx = files.length;
      seen.set(k, idx);
      stats.bytes += g.bytes.length;
      // The image's own file name (page numbers in it help ordering).
      const own = /^https?:/i.test(b.url || "") ? (b.url.split(/[?#]/)[0].split("/").pop() || "").slice(0, 120) : "";
      files.push({ bytes: g.bytes, name: fileName(own, ext, `image-${idx + 1}`), ext });
      if (g.reencoded) stats.reencoded++;
      if (g.method === "screen") stats.screen = (stats.screen || 0) + 1;
    }
    if (!g.blank) stats.as_data++;
    blocks.push({ kind: "image", file: idx, url: /^https?:/i.test(b.url || "") ? b.url : "", alt: (b.alt || "").slice(0, 300),
      name: files[idx].name, attrs: b.attrs || {}, source: b.source || "img", ordinal, method: g.method || "original",
      ...(g.reencoded ? { reencoded: true } : {}), ...(g.blank ? { blank: true } : {}), diag: diagOf(b, g) });
  }
  const parts = [];
  let cur = [];
  let size = 0;
  files.forEach((f, i) => {
    if (cur.length && size + f.bytes.length > maxBytes) { parts.push(cur); cur = []; size = 0; }
    cur.push(i);
    size += f.bytes.length;
  });
  parts.push(cur);
  return { blocks, files, parts, stats };
}

/**
 * Layers: pictures placed one on top of the other on the same spot of the
 * page, with no text between (a loading placeholder under the real page, a
 * transparent guard, two copies of one element). Each stack becomes the
 * first block with `layers: [blocks]`. Positions are document positions
 * (`doc`), or screen boxes (`rect`) from older walks.
 */
export function groupLayers(walk) {
  const out = [];
  let head = null;
  for (const b of walk) {
    if (b.kind === "image") {
      const box = b.doc || b.rect;
      if (head && box && head.layers.some((l) => overlapShare(l.doc || l.rect, box) >= 0.6)) { head.layers.push(b); continue; }
      head = { ...b, layers: [b] };
      out.push(head);
      continue;
    }
    if ((b.kind === "text" || b.kind === "heading") && (b.text || "").trim()) head = null;
    out.push(b);
  }
  return out;
}

/**
 * One chapter position per stack, chosen from what was read:
 * - one real picture among the layers (others: placeholders, copies, failed
 *   layers) -> that picture;
 * - no real picture -> the layer with the picture's own address (copied from
 *   the screen later, which shows what the reader sees), else the top placeholder;
 * - two different real pictures (or two different failed addresses) on one
 *   spot -> not layers of one page (a slider, side-by-side pages): each keeps
 *   its own place (exact copies still count once).
 * got: Map key -> {bytes, blank, ...} | {error_code, ...}. Returns {blocks, stats}.
 */
export function resolveLayers(grouped, got) {
  const blocks = [];
  const stats = { layers: 0, placeholders: 0, accidental: 0 };
  const res = (b) => got.get(b.key || b.url);
  const plain = (b) => { const { layers, ...x } = b; return x; };
  for (const s of grouped) {
    if (!s.layers) { blocks.push(s); continue; }
    const L = s.layers;
    if (L.length === 1) { blocks.push(plain(L[0])); continue; }
    const good = [];
    const blank = [];
    const failed = [];
    for (const b of L) {
      const g = res(b);
      if (g && g.bytes) (g.blank ? blank : good).push(b);
      else failed.push(b);
    }
    const distinct = [];
    for (const b of good) {
      if (!distinct.some((d) => (d.key || d.url) === (b.key || b.url) || sameBytes(res(d).bytes, res(b).bytes))) distinct.push(b);
    }
    const failedUrls = new Set(failed.filter((b) => /^https?:/i.test(b.url || "") && !b.lazy).map((b) => b.url));
    if (distinct.length >= 2 || (!distinct.length && failedUrls.size >= 2)) {
      let prev = null;
      for (const b of L) {
        if (prev && accidentalRepeat(prev, b, got)) { stats.accidental++; continue; }
        blocks.push(plain(b));
        prev = b;
      }
      continue;
    }
    let pick;
    if (distinct.length) pick = distinct[0];
    else if (failed.length) pick = failed.find((b) => /^https?:/i.test(b.url || "") && res(b)) || failed.find((b) => /^https?:/i.test(b.url || "")) || failed[0];
    else pick = blank[blank.length - 1];
    stats.accidental += Math.max(0, good.length - (distinct.length ? 1 : 0));
    stats.placeholders += blank.filter((b) => b !== pick).length;
    stats.layers += failed.filter((b) => b !== pick).length;
    blocks.push({ ...plain(pick), layers_merged: L.length - 1 });
  }
  return { blocks, stats };
}

/**
 * "Empty" picture (RGBA pixels of a small copy): a flat area of one colour
 * (almost no variation), or a light grey low-contrast pattern - the usual
 * loading placeholder. Coloured or contrasted pictures are never empty.
 */
export function looksEmpty(d) {
  let n = 0, lo = 255, hi = 0, tint = 0, lum = 0;
  const sum = [0, 0, 0], sq = [0, 0, 0];
  for (let i = 0; i + 3 < d.length; i += 4) {
    const a = d[i + 3] / 255;
    const c = [d[i] * a + 255 * (1 - a), d[i + 1] * a + 255 * (1 - a), d[i + 2] * a + 255 * (1 - a)];
    for (let k = 0; k < 3; k++) { sum[k] += c[k]; sq[k] += c[k] * c[k]; }
    const v = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2];
    n++; lum += v;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
    tint = Math.max(tint, Math.max(...c) - Math.min(...c));
  }
  if (!n) return false;
  // Variation of each colour channel (two colours of equal brightness still differ).
  const sd = Math.max(...[0, 1, 2].map((k) => Math.sqrt(Math.max(0, sq[k] / n - (sum[k] / n) ** 2))));
  return sd < 3 || (hi - lo <= 24 && lum / n >= 225 && tint <= 12);
}

/** The picture's own file name, with the extension of the data actually sent
 *  (a converted AVIF is "page.png", not "page.avif"). */
export function fileName(own, ext, fallback) {
  const m = /^(.+)\.([a-z0-9]{2,5})$/i.exec(own || "");
  if (!m) return `${fallback}.${ext}`;
  const same = m[2].toLowerCase() === ext || (ext === "jpg" && m[2].toLowerCase() === "jpeg");
  return same ? own : `${m[1]}.${ext}`;
}

/** Overlap of two on-screen boxes [x, y, w, h] as a share of the smaller one. */
export function overlapShare(a, b) {
  if (!a || !b) return 0;
  const w = Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]);
  const h = Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]);
  if (w <= 0 || h <= 0) return 0;
  return (w * h) / Math.max(1, Math.min(a[2] * a[3], b[2] * b[3]));
}

function sameBytes(x, y) {
  if (!x || !y || x.length !== y.length) return false;
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
}

/** Two walk records of one picture shown twice on the same spot by accident. */
export function accidentalRepeat(a, b, got) {
  if (overlapShare(a.rect, b.rect) < 0.6) return false;
  const ka = a.key || a.url;
  const kb = b.key || b.url;
  if (ka && ka === kb) return true;
  if (a.url && a.url === b.url) return true;
  const ga = got.get(ka);
  const gb = got.get(kb);
  return !!(ga && gb && ga.bytes && gb.bytes && sameBytes(ga.bytes, gb.bytes));
}

/**
 * Send a built capture in parts. post(manifest, fileIndexes) -> response JSON
 * (throws on failure; err.retry=false for errors that must not be retried).
 * Each part is tried up to `tries` times with a growing pause. A part sent
 * twice is harmless (the app ignores files it already has).
 * Returns {session, op, sentParts, stopped, error}.
 */
export async function uploadParts(cap, first, post, { tries = 3, pause = (ms) => new Promise((r) => setTimeout(r, ms)), stop = () => false, progress = () => {} } = {}) {
  let session = null;
  let op = null;
  let report = null;
  for (const [n, part] of cap.parts.entries()) {
    const last = n === cap.parts.length - 1;
    if (n > 0 && stop()) {
      // Close the operation honestly: images not sent are marked as not arrived.
      try { await post({ part: { session, op, final: true } }, []); } catch { /* the app marks it interrupted */ }
      return { session, op, sentParts: n, stopped: true, report };
    }
    const manifest = n === 0 ? { ...first, part: { final: last } } : { part: { session, op, final: last } };
    let lastErr = null;
    for (let t = 1; t <= tries; t++) {
      try {
        progress({ part: n + 1, parts: cap.parts.length, attempt: t });
        const r = await post(manifest, part);
        session = r.session_id;
        op = r.op;
        if (r.report) report = r.report;
        lastErr = null;
        break;
      } catch (e) {
        lastErr = e;
        if (e && e.retry === false) break;
        if (t < tries) await pause(800 * t * t);
      }
    }
    if (lastErr) return { session, op, sentParts: n, stopped: false, error: lastErr.message || String(lastErr), report };
  }
  return { session, op, sentParts: cap.parts.length, stopped: false, report };
}

/**
 * Retry missing images: find each missing picture of the saved chapter on the
 * page again - by its own address, or (pictures without one, like a canvas)
 * by its number among the page's pictures when this is the same page.
 * items: from /api/capture/chapter/{id}/missing; walk: blocks of a new walk.
 * Returns [{item, block}] (pictures not found on the page are left out).
 */
export function matchMissing(items, walk, pageUrl) {
  const imgs = walk.filter((b) => b.kind === "image");
  const byUrl = new Map();
  for (const b of imgs) if (/^https?:/i.test(b.url || "") && !byUrl.has(b.url)) byUrl.set(b.url, b);
  const here = cleanSourceUrl(pageUrl);
  const out = [];
  for (const it of items) {
    let b = it.url ? byUrl.get(it.url) : null;
    if (!b && Number.isInteger(it.ordinal) && (!it.source_url || it.source_url === here)) {
      const cand = imgs[it.ordinal];
      if (cand && (!it.url || cand.url === it.url) && (cand.source || "img") === (it.source || cand.source || "img")) b = cand;
    }
    if (b) out.push({ item: it, block: b });
  }
  return out;
}

/** Blocks for a retry: each fills its placeholder (`fills`); a picture still
 *  not captured sends its newest reason. got: Map key -> {bytes,...}|{error_code}. */
export function buildRetryCapture(matches, got) {
  const blocks = [];
  const files = [];
  const stats = { recovered: 0, still: {}, screen: 0 };
  for (const { item, block } of matches) {
    const g = got.get(block.key || block.url);
    const ext = g && g.bytes ? sniffImage(g.bytes) : null;
    if (!g || !g.bytes || !ext || g.bytes.length > MAX_IMAGE_BYTES || g.blank) {
      const code = !g ? (block.error_code || (block.lazy ? "not_loaded" : block.broken ? "broken" : "unknown"))
        : g.bytes ? (g.blank ? "placeholder" : ext ? "too_large" : "not_image") : g.error_code || "unknown";
      stats.still[code] = (stats.still[code] || 0) + 1;
      blocks.push({ kind: "image", url: item.url || "", fills: item.id, error_code: code, error: reasonText(code, g && g.detail) });
      continue;
    }
    const own = /^https?:/i.test(item.url || "") ? (item.url.split(/[?#]/)[0].split("/").pop() || "").slice(0, 120) : "";
    const name = fileName(own, ext, `image-${item.position}`);
    blocks.push({ kind: "image", file: files.length, url: item.url || "", fills: item.id, name, method: g.method || "original",
      ...(g.reencoded ? { reencoded: true } : {}) });
    files.push({ bytes: g.bytes, name, ext });
    stats.recovered++;
    if (g.method === "screen") stats.screen++;
  }
  const parts = [];
  let cur = [];
  let size = 0;
  files.forEach((f, i) => {
    if (cur.length && size + f.bytes.length > CHAPTER_PART_BYTES) { parts.push(cur); cur = []; size = 0; }
    cur.push(i);
    size += f.bytes.length;
  });
  parts.push(cur);
  return { blocks, files, parts, stats };
}

/**
 * Screen copy geometry. pos: {rect:{left,top,width,height}, vw, vh} from the
 * page (CSS px) for a screenshot `shotW` device pixels wide; y: how far down
 * the element (CSS px) the copy has got. Returns the piece to cut from this
 * screenshot and where it goes, or {error}.
 */
export function slicePiece(pos, shotW, y) {
  const { rect, vw, vh } = pos;
  if (!rect || !(rect.width > 1) || !(rect.height > 1) || !(vw > 0) || !(shotW > 0)) return { error: "nothing visible" };
  if (rect.left < -0.5 || rect.left + rect.width > vw + 0.5) return { error: "wider than the window" };
  const scale = shotW / vw;
  const top = Math.max(0, -rect.top); // first visible CSS row of the element
  const bottom = Math.min(rect.height, vh - rect.top);
  const from = Math.max(top, y);
  // The part still needed must be on screen (top > y: a gap would be left).
  if (top > y + 0.5 || bottom - from < 1) return { error: "could not scroll to it" };
  const px = (v) => Math.round(v * scale);
  return {
    scale, sx: px(rect.left), sy: px(rect.top + from), sw: px(rect.width), sh: px(bottom) - px(from), dy: px(from),
    outW: px(rect.width), outH: px(rect.height), next: bottom, done: bottom >= rect.height - 0.5,
  };
}

/** "1.2.0" > "1.1.9"? (numbers only; anything else is not newer). */
export function isNewerVersion(a, b) {
  const p = (v) => (/^\d+(\.\d+){0,3}$/.test(String(v || "")) ? String(v).split(".").map(Number) : null);
  const x = p(a);
  const y = p(b);
  if (!x || !y) return false;
  for (let i = 0; i < 4; i++) {
    if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  }
  return false;
}
