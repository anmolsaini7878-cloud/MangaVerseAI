// MangaVerse Capture - background worker. Runs a chapter capture that the
// user started in the popup, so closing the popup does not stop it. It talks
// only to the paired MangaVerse app (this computer / home network) and to the
// chapter tab the user captured. No timers, alarms or listeners act on their
// own: everything starts from a click in the popup.
import {
  buildChapterCapture, buildRetryCapture, cleanSourceUrl, hostPatterns, matchMissing, MAX_IMAGE_BYTES, base64ToBytes,
  SCREEN_RETRY, slicePiece, uploadParts, groupLayers, resolveLayers, looksEmpty,
} from "./lib.js";
import { walkChapter, readPictures, requestStop, shotBegin, shotPos, shotWhere, shotEnd } from "./inpage.js";

const JOB = "job";
let running = null; // { id, tabId, stop }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

const setJob = async (patch) => {
  const cur = (await chrome.storage.session.get(JOB))[JOB] || {};
  const next = { ...cur, ...patch, updated: Date.now() };
  await chrome.storage.session.set({ [JOB]: next });
  return next;
};

// A worker that was stopped by the browser mid-capture says so (Resume is offered).
void chrome.storage.session.get(JOB).then(async (s) => {
  const j = s[JOB];
  if (j && j.status === "running" && (!running || running.id !== j.id)) {
    await setJob({ status: "interrupted", message: "The capture was interrupted (the browser stopped the extension). Press Resume: what was already sent is kept and only the rest is added." });
  }
});

async function conn() {
  const s = await chrome.storage.local.get(["app", "token"]);
  if (!s.app || !s.token) throw Object.assign(new Error("Not connected to MangaVerse. Open the extension and connect first."), { retry: false });
  return s;
}

async function post(manifest, fileIdx, files) {
  const c = await conn();
  const fd = new FormData();
  fd.append("manifest", JSON.stringify(manifest));
  fd.append("file_index", JSON.stringify(fileIdx));
  for (const i of fileIdx) fd.append("files", new Blob([files[i].bytes]), files[i].name);
  let r;
  try {
    r = await fetch(`${c.app}/api/capture/chapter`, { method: "POST", body: fd, credentials: "omit", headers: { Authorization: `Bearer ${c.token}` } });
  } catch (e) {
    throw new Error(`MangaVerse could not be reached (${e.message}). Is the app running?`);
  }
  let body = null;
  try { body = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) {
    const d = body && body.detail;
    const err = new Error((d && (d.message || (typeof d === "string" ? d : ""))) || `HTTP ${r.status}`);
    err.retry = r.status >= 500 || r.status === 429 || r.status === 408;
    throw err;
  }
  return body;
}

const keepAlive = () => setInterval(() => { void chrome.runtime.getPlatformInfo(); }, 20000);

/** Chrome's own refusal to run on a page, in plain words. */
function pageError(e) {
  const m = String((e && e.message) || e || "");
  if (/cannot access|cannot be scripted|chrome:\/\/|edge:\/\/|extensions gallery|missing host permission|webstore/i.test(m)) {
    return "Capture permission is unavailable on this page: Chrome does not let extensions read it (Chrome's own pages, the Web Store and some protected pages). Open the chapter on its website and try again.";
  }
  return `Could not capture this page: ${m}`;
}

// ---- Screen copy: the last fallback for a picture that is visible but that
// the page may not read. Chrome allows it only for the tab the user opened the
// extension on (activeTab), at most about 2 screenshots a second.
const SHOT_GAP_MS = 600;
let lastShot = 0;

/** Nearly one flat colour (an empty area or a placeholder)? */
function flat(canvas) {
  try {
    const c = new OffscreenCanvas(48, 96);
    const x = c.getContext("2d");
    x.drawImage(canvas, 0, 0, 48, 96);
    return looksEmpty(x.getImageData(0, 0, 48, 96).data);
  } catch { return false; }
}

const sameBytes = (x, y) => {
  if (!x || !y || x.length !== y.length) return false;
  for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return false;
  return true;
};

/** The window as it is now, or null when the chapter's tab is no longer in
 *  front (checked after the wait: never a picture of another tab). */
async function screenshot(tabId, windowId, url0) {
  const wait = lastShot + SHOT_GAP_MS - Date.now();
  if (wait > 0) await sleep(wait);
  const tab = await chrome.tabs.get(tabId);
  if (!tab.active || tab.url !== url0) return null;
  const dataUrl = await chrome.tabs.captureVisibleTab(windowId, { format: "png" });
  lastShot = Date.now();
  return createImageBitmap(await (await fetch(dataUrl)).blob());
}

/** This part of a screenshot, small, to compare two screenshots. */
function look(bmp, pc) {
  const x = new OffscreenCanvas(96, 192).getContext("2d");
  x.drawImage(bmp, pc.sx, pc.sy, pc.sw, pc.sh, 0, 0, 96, 192);
  return x.getImageData(0, 0, 96, 192).data;
}

/** `seen.bmp`: the screenshot before this one. */
async function shootOne(tabId, windowId, url0, el, seen) {
  let y = 0;
  let canvas = null;
  let moved = 0;
  let again = false;
  for (let n = 0; n < 80; n++) {
    const [r] = await chrome.scripting.executeScript({ target: { tabId }, func: shotPos, args: [el, y] });
    const pos = r && r.result;
    if (!pos || !pos.ok) return { why: (pos && pos.why) === "not_loaded" ? "it had not loaded" : "it is no longer on the page" };
    if (pos.covered) return { why: "something on the page covers it" };
    const bmp = await screenshot(tabId, windowId, url0);
    if (!bmp) return { why: "the chapter tab was not in front" };
    // The picture must still be exactly where it was measured (the page or the
    // reader did not scroll during the screenshot); otherwise take it again.
    const [w2] = await chrome.scripting.executeScript({ target: { tabId }, func: shotWhere, args: [el] });
    const now = w2 && w2.result;
    if (!now || Math.abs(now.top - pos.rect.top) > 1 || Math.abs(now.left - pos.rect.left) > 1) {
      bmp.close();
      if (++moved > 2) return { why: "the page kept moving while it was being copied" };
      continue;
    }
    const before = seen.bmp;
    seen.bmp = bmp;
    if (!bmp.width || !bmp.height) return { why: "the screenshot was empty" };
    // The screenshot covers the whole window width (scrollbar included).
    const pc = slicePiece(pos, (bmp.width * pos.vw) / (pos.iw || pos.vw), y);
    if (pc.error) { before?.close(); return { why: pc.error }; }
    // Exactly what was here before scrolling: a busy computer may not have
    // redrawn the screen yet. Taken once more; still the same = really the same.
    const same = !again && before && before.width === bmp.width && before.height === bmp.height && sameBytes(look(before, pc), look(bmp, pc));
    before?.close();
    if (same) { again = true; await sleep(300); continue; }
    again = false;
    if (!canvas) {
      if (pc.outH > 32000 || pc.outW * pc.outH > 268e6) return { why: "it is too tall to copy from the screen" };
      canvas = new OffscreenCanvas(pc.outW, pc.outH);
    }
    canvas.getContext("2d").drawImage(bmp, pc.sx, pc.sy, pc.sw, pc.sh, 0, pc.dy, pc.sw, pc.sh);
    if (pc.done) {
      const blob = await canvas.convertToBlob({ type: "image/png" });
      return { bytes: new Uint8Array(await blob.arrayBuffer()), reencoded: true, method: "screen", blank: flat(canvas),
        w: canvas.width, h: canvas.height, shot: { slices: n + 1, scale: Math.round(pc.scale * 100) / 100, top: Math.round(pos.rect.top) } };
    }
    y = pc.next;
  }
  return { why: "it is too tall to copy from the screen" };
}

/** todo: [{key, el}] -> Map key -> {bytes, reencoded, method:"screen"} | {why, permission?} */
async function screenCopy(tabId, todo, me) {
  const res = new Map();
  if (!todo.length) return res;
  let tab;
  try { tab = await chrome.tabs.get(tabId); } catch { return res; }
  if (!tab || !tab.active) {
    for (const t of todo) res.set(t.key, { why: "the chapter tab was not in front" });
    return res;
  }
  try {
    await chrome.scripting.executeScript({ target: { tabId }, func: shotBegin });
  } catch { return res; }
  let prev = null;
  // The screen before the first scroll: the first picture is compared with it
  // (it had nothing to be compared with, and an old screen was stored as it).
  const seen = { bmp: null };
  try { seen.bmp = await screenshot(tabId, tab.windowId, tab.url); } catch { /* the first picture says why */ }
  try {
    for (const [i, t] of todo.entries()) {
      if (me.stop) break;
      await setJob({ phase: "screen", done: i, total: todo.length, message: `Copying picture ${i + 1} of ${todo.length} as displayed on screen…` });
      try {
        let r = await shootOne(tabId, tab.windowId, tab.url, t.el, seen);
        // Exactly the same pixels as the previous copy (of another place): the
        // screen may not have been redrawn yet. Taken once more after a pause.
        // Still the same: a page the chapter really shows twice - kept (the
        // app flags it as a repeat; the position was checked around each shot).
        if (r.bytes && prev && sameBytes(prev, r.bytes)) {
          await sleep(700);
          const again = await shootOne(tabId, tab.windowId, tab.url, t.el, seen);
          if (again.bytes) r = { ...again, retaken: true };
        }
        if (r.bytes) prev = r.bytes;
        res.set(t.key, r);
      } catch (e) {
        const m = String((e && e.message) || e);
        if (/activeTab|all_urls|permission/i.test(m)) {
          for (const r of todo.slice(i)) res.set(r.key, { why: "Chrome did not allow copying the screen", permission: true });
          break;
        }
        res.set(t.key, { why: m.slice(0, 100) });
      }
    }
  } finally {
    seen.bmp?.close();
    await chrome.scripting.executeScript({ target: { tabId }, func: shotEnd }).catch(() => {});
  }
  return res;
}

/**
 * Picture bytes for `todo` ([{key, el, url, source}]), best first:
 * 1. read through the page (its own rules), a batch at a time;
 * 2. pictures from another site the user has allowed: fetched by the
 *    extension, without cookies;
 * 3. still missing but visible: copied from the screen.
 * Returns {got, blocked, screenDenied}; got: Map key -> {bytes,reencoded,method} | {error_code, detail}.
 */
async function readAll(tabId, todo, me) {
  const r = await readOriginals(tabId, todo, me);
  if (me.stop) return { ...r, screenDenied: false };
  const screenDenied = await screenFallback(tabId, todo, r.got, me);
  return { ...r, screenDenied };
}

/** Steps 1-2 of readAll (no screen copy). */
async function readOriginals(tabId, todo, me) {
  const got = new Map();
  let n = 0;
  while (n < todo.length) {
    if (me.stop) break;
    await setJob({ phase: "reading", done: n, total: todo.length, message: `Reading pictures ${n + 1}–${Math.min(todo.length, n + 8)} of ${todo.length}…` });
    const [r] = await chrome.scripting.executeScript({ target: { tabId }, func: readPictures, args: [todo.slice(n, n + 8), MAX_IMAGE_BYTES, 40 * 1024 * 1024, 20000] });
    const list = (r && r.result) || [];
    if (!list.length) break;
    for (const x of list) {
      got.set(x.key, x.b64 ? { bytes: base64ToBytes(x.b64), reencoded: x.reencoded, method: x.method, w: x.w, h: x.h, blank: !!x.blank }
        : { error_code: x.error_code, detail: x.detail, displayed: x.displayed });
    }
    n += list.length;
  }
  for (const t of todo.slice(n)) got.set(t.key, { error_code: "stopped" });
  if (me.stop) return { got, blocked: [] };

  const blocked = todo.filter((t) => got.get(t.key)?.error_code === "blocked_cross_site" && /^https?:/i.test(t.url));
  for (const t of blocked) {
    const [origin] = hostPatterns([t.url]);
    if (!origin || !(await chrome.permissions.contains({ origins: [origin] }))) continue;
    try {
      const r = await fetch(t.url, { credentials: "omit", cache: "force-cache" });
      if (r.ok) got.set(t.key, { bytes: new Uint8Array(await r.arrayBuffer()), method: "original" });
      else got.set(t.key, { error_code: r.status === 404 ? "broken" : "http_error", detail: `HTTP ${r.status}`, displayed: got.get(t.key).displayed });
    } catch { /* stays blocked */ }
  }

  return { got, blocked };
}

/**
 * Step 3: copy from the screen each listed picture that is visible but was
 * not read, or that came back empty (a placeholder). An empty screen copy
 * never replaces anything. Returns true when Chrome refused screen copies.
 */
async function screenFallback(tabId, todo, got, me) {
  const visible = todo.filter((t) => {
    const g = got.get(t.key);
    return g && ((!g.bytes && g.displayed && SCREEN_RETRY.has(g.error_code)) || (g.bytes && g.blank));
  });
  let screenDenied = false;
  if (!visible.length || me.stop) return false;
  const shots = await screenCopy(tabId, visible, me);
  for (const t of visible) {
    const s = shots.get(t.key);
    const g = got.get(t.key);
    if (!s) continue;
    if (s.bytes && !s.blank) { got.set(t.key, s); continue; }
    if (s.permission) screenDenied = true;
    if (g.bytes) continue; // an empty picture stays what it is
    const why = s.bytes ? "only an empty area was on the screen there" : s.why;
    got.set(t.key, { ...g, detail: `${g.detail ? `${g.detail}; ` : ""}copying it from the screen did not work: ${why}` });
  }
  return screenDenied;
}

async function capture({ tabId, tabUrl, scroll, continueSession }) {
  const id = `${Date.now()}`;
  const me = { id, tabId, stop: false };
  running = me;
  const ka = keepAlive();
  const stopNow = () => me.stop;
  await chrome.storage.session.set({ [JOB]: { id, kind: "capture", status: "running", phase: "starting", done: 0, total: 0, tabId,
    source_url: cleanSourceUrl(tabUrl), message: "Starting…", started: Date.now() } });
  try {
    // 1. Read the chapter in the tab (scrolling if pictures still need to load).
    let res;
    try {
      [res] = await chrome.scripting.executeScript({
        target: { tabId }, func: walkChapter,
        args: [{ scroll: scroll || "auto", maxChars: 8 * 1024 * 1024, maxBlocks: 20000, timeBudgetMs: 300000, jobId: id }],
      });
    } catch (e) {
      return setJob({ status: "failed", message: pageError(e) });
    }
    const w = res && res.result;
    if (me.stop || (w && w.stopped)) return setJob({ status: "stopped", message: "Stopped. Nothing was sent." });
    if (!w || !w.blocks.length) {
      return setJob({ status: "done", phase: "empty", message: "No chapter content was found on this page. Is the chapter open in this tab?" });
    }

    // 2. Picture bytes (page, allowed image sites, screen copy).
    const pics = w.blocks.filter((b) => b.kind === "image" && !b.lazy && !b.broken && !b.error_code);
    for (const b of pics) if (/^https?:/i.test(b.url)) b.key = b.url; // the same picture twice is read once
    const todo = [...new Map(pics.map((b) => [b.key, { key: b.key, el: b.el, url: b.url, source: b.source, vanished: !!b.vanished,
      seen: !!b.vanished || (b.source !== "canvas" && !!b.w) }])).values()];
    const { got, blocked } = await readOriginals(tabId, todo, me);
    if (me.stop) return setJob({ status: "stopped", message: "Stopped before anything was sent." });
    // Pictures stacked on one spot are one place in the chapter; only the
    // chosen picture of each place is copied from the screen if needed.
    const { blocks: placed, stats: layerStats } = resolveLayers(groupLayers(w.blocks), got);
    const chosen = new Set(placed.filter((b) => b.kind === "image").map((b) => b.key || b.url));
    const screenDenied = await screenFallback(tabId, todo.filter((t) => chosen.has(t.key)), got, me);
    if (me.stop) return setJob({ status: "stopped", message: "Stopped before anything was sent." });
    for (const b of placed) {
      // A stack that showed only placeholders: the page itself never appeared.
      const g = b.kind === "image" && b.layers_merged ? got.get(b.key || b.url) : null;
      if (g && g.bytes && g.blank) got.set(b.key || b.url, { error_code: "placeholder", displayed: true });
    }

    // 3. Build and send in parts.
    const cap = buildChapterCapture(placed, got);
    const notes = [];
    if (w.truncated) notes.push("the page was very long; only the first 8 MB of text was captured");
    if (w.frames_other_site) notes.push(`${w.frames_other_site} embedded frame(s) from another site could not be read`);
    if (w.scroll_incomplete) notes.push("scrolling stopped before the end of the page (time limit): pages further down may be missing");
    const first = {
      blocks: cap.blocks, title: (w.title || "").slice(0, 200), source_url: cleanSourceUrl(tabUrl), file_count: cap.files.length,
      // The page's own declared language (<html lang>), only if it is a plain language tag.
      ...(/^[a-z]{2,3}(?:[-_][a-z0-9]{2,8}){0,2}$/i.test(w.page_lang || "") ? { page_lang: w.page_lang } : {}),
      lazy_not_loaded: cap.stats.missing.not_loaded || 0, notes,
      capture: { scrolled: w.scrolled, scroller: w.scroller, icons: w.icons, furniture: w.furniture, link_thumbs: w.link_thumbs,
        reencoded: cap.stats.reencoded, missing: cap.stats.missing, images: cap.stats.images, as_data: cap.stats.as_data,
        accidental_removed: (cap.stats.accidental || 0) + layerStats.accidental + (w.same_element || 0), screen: cap.stats.screen || 0,
        layers_merged: layerStats.layers, placeholders: layerStats.placeholders, blank: cap.stats.blank || 0, vanished: w.vanished || 0,
        site_extras: w.site_extras || 0, scroll_incomplete: !!w.scroll_incomplete, unfilled: !!w.unfilled },
      extension_version: chrome.runtime.getManifest().version,
      ...(w.load_more ? { load_more: w.load_more } : {}),
      ...(continueSession ? { continue_session: continueSession } : {}),
    };
    const up = await uploadParts(cap, first, (m, idx) => post(m, idx, cap.files), {
      stop: stopNow,
      progress: ({ part, parts, attempt }) => void setJob({ phase: "sending", done: part - 1, total: parts,
        message: parts > 1 ? `Sending part ${part} of ${parts}${attempt > 1 ? ` (try ${attempt})` : ""}…` : `Sending${attempt > 1 ? ` (try ${attempt})` : ""}…` }),
    });
    const stillBlocked = blocked.filter((t) => got.get(t.key)?.error_code === "blocked_cross_site").map((t) => t.url);
    if (up.session) await chrome.storage.local.set({ lastSession: { id: up.session, source_url: cleanSourceUrl(tabUrl), at: Date.now() } });
    const summary = { as_data: cap.stats.as_data, files: cap.files.length, images: cap.stats.images, text: cap.blocks.filter((b) => b.kind !== "image").length,
      missing: cap.stats.missing, reencoded: cap.stats.reencoded, screen: cap.stats.screen || 0, icons: w.icons, furniture: w.furniture, scrolled: w.scrolled,
      accidental: (cap.stats.accidental || 0) + layerStats.accidental + (w.same_element || 0), load_more: w.load_more || "",
      placeholders: layerStats.placeholders, blank: cap.stats.blank || 0 };
    const common = { session: up.session, summary, report: up.report || null, screenDenied };
    if (up.error) {
      return setJob({ status: "failed", ...common, blockedUrls: stillBlocked,
        message: `Sending stopped at part ${up.sentParts + 1}: ${up.error}. Press Resume to send the rest (what arrived is kept).` });
    }
    if (up.stopped) {
      return setJob({ status: "stopped", ...common, message: "Stopped. What was sent is kept in MangaVerse; the rest is marked as not arrived. Press Resume to add it." });
    }
    return setJob({ status: "done", phase: "done", ...common, blockedUrls: stillBlocked, blockedHosts: hostPatterns(stillBlocked), message: "" });
  } catch (e) {
    return setJob({ status: "failed", message: pageError(e) });
  } finally {
    clearInterval(ka);
    if (running === me) running = null;
  }
}

/**
 * Retry missing images: only the pictures of the saved chapter that are
 * still missing are read again from this tab; each fills its own place in the
 * chapter (nothing already captured is sent or changed again).
 */
async function retryMissing({ tabId, tabUrl, scroll, session }) {
  const id = `${Date.now()}`;
  const me = { id, tabId, stop: false };
  running = me;
  const ka = keepAlive();
  await chrome.storage.session.set({ [JOB]: { id, kind: "retry", status: "running", phase: "starting", done: 0, total: 0, tabId,
    session, source_url: cleanSourceUrl(tabUrl), message: "Looking up the missing pictures…", started: Date.now() } });
  try {
    const c = await conn();
    let list;
    try {
      // POST: Chrome always sends the extension's Origin with it (the app checks it).
      const r = await fetch(`${c.app}/api/capture/chapter/${encodeURIComponent(session)}/missing`, { method: "POST", credentials: "omit", headers: { Authorization: `Bearer ${c.token}` } });
      if (!r.ok) throw new Error(r.status === 404 ? "this chapter is no longer in MangaVerse" : `HTTP ${r.status}`);
      list = await r.json();
    } catch (e) {
      return setJob({ status: "failed", message: `Could not ask MangaVerse which pictures are missing: ${e.message}` });
    }
    if (!list.items.length) {
      return setJob({ status: "done", phase: "retry", summary: null, retry: { recovered: 0, screen: 0, still: {}, notFound: 0, total: 0 },
        message: "Nothing is missing in this chapter." });
    }
    const here = cleanSourceUrl(tabUrl);
    const items = list.items.filter((i) => !i.source_url || i.source_url === here);
    if (!items.length) {
      return setJob({ status: "failed", message: `Open the chapter page this capture came from, then press “Retry missing images” again:\n${(list.source_urls || []).slice(0, 3).join("\n")}` });
    }
    let res;
    try {
      [res] = await chrome.scripting.executeScript({ target: { tabId }, func: walkChapter,
        args: [{ scroll: scroll || "auto", maxChars: 8 * 1024 * 1024, maxBlocks: 20000, timeBudgetMs: 300000, jobId: id }] });
    } catch (e) {
      return setJob({ status: "failed", message: pageError(e) });
    }
    const w = res && res.result;
    if (me.stop || !w || w.stopped) return setJob({ status: "stopped", message: "Stopped. Nothing was changed." });
    const matches = matchMissing(items, w.blocks, tabUrl);
    const readable = matches.map((m) => m.block).filter((b) => !b.lazy && !b.broken && !b.error_code);
    for (const b of readable) if (/^https?:/i.test(b.url)) b.key = b.url;
    const todo = [...new Map(readable.map((b) => [b.key, { key: b.key, el: b.el, url: b.url, source: b.source }])).values()];
    const { got, screenDenied } = await readAll(tabId, todo, me);
    if (me.stop) return setJob({ status: "stopped", message: "Stopped. Nothing was changed." });
    const rc = buildRetryCapture(matches, got);
    const up = rc.blocks.length
      ? await uploadParts(rc, { blocks: rc.blocks, title: "", source_url: here, file_count: rc.files.length, continue_session: session },
        (m, idx) => post(m, idx, rc.files), { stop: () => me.stop,
          progress: ({ part, parts }) => void setJob({ phase: "sending", done: part - 1, total: parts, message: `Sending the recovered pictures (${part}/${parts})…` }) })
      : { report: null };
    const retry = { recovered: rc.stats.recovered, screen: rc.stats.screen, still: rc.stats.still, notFound: items.length - matches.length, total: items.length };
    if (up.error) return setJob({ status: "failed", retry, message: `Could not send the recovered pictures: ${up.error}. Press “Retry missing images” again.` });
    return setJob({ status: "done", phase: "retry", session, retry, report: up.report || null, screenDenied, summary: null,
      message: `Recovered ${retry.recovered} of ${retry.total} missing picture(s)` +
        (retry.screen ? ` (${retry.screen} copied from the screen)` : "") +
        (retry.total - retry.recovered ? `; ${retry.total - retry.recovered} still missing${retry.notFound ? ` (${retry.notFound} not found on this page now)` : ""}` : "") + "." });
  } catch (e) {
    return setJob({ status: "failed", message: pageError(e) });
  } finally {
    clearInterval(ka);
    if (running === me) running = null;
  }
}

/** After the user allowed the image site(s): fetch those pictures without
 *  cookies and add them to the same chapter (they fill their placeholders). */
async function addBlocked() {
  const j = (await chrome.storage.session.get(JOB))[JOB];
  if (!j || !j.session || !j.blockedUrls?.length) return;
  await setJob({ status: "running", phase: "sending", message: "Reading the allowed pictures…" });
  const files = [];
  const blocks = [];
  const left = [];
  for (const url of j.blockedUrls) {
    try {
      const r = await fetch(url, { credentials: "omit", cache: "force-cache" });
      if (!r.ok) { left.push(url); continue; }
      const bytes = new Uint8Array(await r.arrayBuffer());
      blocks.push({ kind: "image", file: files.length, url, name: (url.split(/[?#]/)[0].split("/").pop() || "image").slice(0, 120) });
      files.push({ bytes, name: blocks.at(-1).name });
    } catch { left.push(url); }
  }
  try {
    let report = j.report || null;
    if (blocks.length) {
      const r = await post({ blocks, source_url: j.source_url, continue_session: j.session, file_count: files.length, part: { final: true } },
        files.map((_, i) => i), files);
      report = (r && r.report) || report;
    }
    await setJob({ status: "done", blockedUrls: left, blockedHosts: hostPatterns(left), report,
      message: `${blocks.length} picture(s) added to the chapter${left.length ? `; ${left.length} still could not be read (the site refuses)` : ""}.` });
  } catch (e) {
    await setJob({ status: "failed", message: `Could not add the pictures: ${e.message}` });
  }
}

chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (!msg || typeof msg !== "object") return false;
  if (msg.type === "mv-progress") {
    // Only from the tab being captured.
    if (running && sender.tab && sender.tab.id === running.tabId && msg.jobId === running.id) {
      void setJob({ phase: msg.phase, done: msg.done, total: msg.total, message: String(msg.text || "").slice(0, 200) });
    }
    return false;
  }
  if (sender.id !== chrome.runtime.id || sender.tab && !String(sender.url || "").startsWith(`chrome-extension://${chrome.runtime.id}/`)) return false;
  if (msg.type === "mv-capture" || msg.type === "mv-retry") {
    if (running) { reply({ ok: false, error: "A capture is already running." }); return false; }
    if (msg.type === "mv-retry" && !/^[0-9a-f]{32}$/.test(String(msg.session || ""))) { reply({ ok: false, error: "There is no captured chapter to retry." }); return false; }
    void (msg.type === "mv-capture" ? capture(msg) : retryMissing(msg));
    reply({ ok: true });
    return false;
  }
  if (msg.type === "mv-stop") {
    if (running) {
      running.stop = true;
      void chrome.scripting.executeScript({ target: { tabId: running.tabId }, func: requestStop }).catch(() => {});
      void setJob({ message: "Stopping…" });
    }
    reply({ ok: true });
    return false;
  }
  if (msg.type === "mv-add-blocked") {
    void addBlocked();
    reply({ ok: true });
    return false;
  }
  return false;
});
