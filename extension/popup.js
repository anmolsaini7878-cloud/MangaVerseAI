// MangaVerse Capture popup. Everything happens only after a click here.
import {
  base64ToBytes, checkCapture, hostPatterns, isLoopback, isNewerVersion, normalizeAppUrl, pickPageImages, TOKEN_RE,
} from "./lib.js";

const $ = (id) => document.getElementById(id);
const show = (el, on) => el.classList.toggle("hidden", !on);
const say = (el, text, cls = "") => { el.textContent = text; el.className = `msg ${cls}`; };

let conn = null; // { app, token }
let found = [];  // [{src, w, h}]
let captured = new Map(); // src -> {src, bytes}
let failed = []; // srcs that the page could not give us

// ---- Functions run INSIDE the captured tab (self-contained; injected only on click).

function collectPageImages() {
  const images = [];
  for (const img of document.images) {
    const src = img.currentSrc || img.src;
    if (!src || !img.complete || !img.naturalWidth) continue;
    images.push({ src, w: img.naturalWidth, h: img.naturalHeight });
  }
  return { title: document.title, images };
}

async function fetchInPage(srcs, maxBytes) {
  const out = [];
  for (const src of srcs) {
    try {
      // The page's own request rules apply (same as it showed the image);
      // nothing is bypassed and no cookie or storage is read.
      const r = await fetch(src, { cache: "force-cache" });
      if (!r.ok) { out.push({ src, error: `HTTP ${r.status}` }); continue; }
      const buf = new Uint8Array(await r.arrayBuffer());
      if (buf.length > maxBytes) { out.push({ src, error: "larger than 30 MB" }); continue; }
      let bin = "";
      for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
      out.push({ src, b64: btoa(bin) });
    } catch {
      out.push({ src, error: "the site does not allow this image to be read" });
    }
  }
  return out;
}

function collectArticleText(maxChars) {
  // The main reading area the user sees: <article>, <main>, or the element
  // holding the most paragraph text. Only visible page content is read.
  const pick = () => {
    const cands = [...document.querySelectorAll("article, main, [role=main]")];
    if (cands.length) return cands.sort((a, b) => b.innerText.length - a.innerText.length)[0];
    let best = document.body, bestLen = 0;
    for (const el of document.querySelectorAll("div, section")) {
      const len = [...el.querySelectorAll(":scope > p")].reduce((n, p) => n + p.innerText.length, 0);
      if (len > bestLen) { best = el; bestLen = len; }
    }
    return best;
  };
  const el = pick();
  const heading = document.querySelector("h1");
  const html = (heading && !el.contains(heading) ? heading.outerHTML : "") + el.innerHTML;
  return { title: document.title, html: html.slice(0, maxChars), text: el.innerText.slice(0, maxChars),
           truncated: html.length > maxChars };
}

// ---- App connection

async function api(path, init = {}) {
  const r = await fetch(conn.app + path, {
    ...init,
    credentials: "omit",
    headers: { ...(init.headers || {}), Authorization: `Bearer ${conn.token}` },
  });
  let body = null;
  try { body = await r.json(); } catch { /* not JSON */ }
  if (!r.ok) {
    const d = body && body.detail;
    throw new Error((d && (d.message || (typeof d === "string" ? d : ""))) || `HTTP ${r.status}`);
  }
  return body;
}

/** Installed version, and whether the MangaVerse folder holds a newer one.
 *  "Update now" restarts the extension from that same folder (Chrome reloads
 *  an unpacked extension from disk): pairing and settings are kept. */
const CAPTURE_API = 4; // what this extension sends; older MangaVerse servers drop parts of it
function showVersion(onDisk, serverApi) {
  const mine = chrome.runtime.getManifest().version;
  const newer = isNewerVersion(onDisk, mine);
  // MangaVerse still running older code (it was not restarted after an update):
  // captures would lose information. Said plainly; capturing is still possible.
  say($("serverOld"), !(serverApi >= CAPTURE_API) ? "MangaVerse is still running an older version. Close its window and start it again " +
    "(RUN_MANGAVERSE), then reconnect — until then, captures can lose screen copies and retry information." : "", "warn");
  show($("serverOld"), !(serverApi >= CAPTURE_API));
  say($("version"), newer ? `Version ${mine} · update available: ${onDisk} (in your MangaVerse folder). Your pairing and settings are kept.`
    : `Version ${mine}${onDisk ? " · up to date" : ""}`, newer ? "warn" : "muted");
  show($("updateBtn"), newer);
}
$("updateBtn").addEventListener("click", () => chrome.runtime.reload());

async function connect(app, token, quiet = false) {
  conn = { app, token };
  try {
    const hi = await api("/api/capture/hello", { method: "POST" });
    await chrome.storage.local.set({ app, token, web: typeof hi.web_url === "string" ? hi.web_url : "" });
    showVersion(hi.extension_version, hi.capture_api);
    say($("connectMsg"), "Connected to MangaVerse.", "ok");
    show($("capture"), true);
    show($("forgetBtn"), true);
    return true;
  } catch (e) {
    conn = null;
    if (!quiet) say($("connectMsg"), `Could not connect: ${e.message}\nIs MangaVerse running, and is the pairing code current?`, "err");
    show($("capture"), false);
    return false;
  }
}

$("connectBtn").addEventListener("click", () => {
  let app;
  try {
    app = normalizeAppUrl($("app").value);
  } catch (e) {
    say($("connectMsg"), e.message, "err");
    return;
  }
  const token = $("token").value.trim();
  if (!TOKEN_RE.test(token)) {
    say($("connectMsg"), "Paste the pairing code from MangaVerse → Settings → Browser extension.", "err");
    return;
  }
  // A home-network app address needs the user's permission for that one address.
  const ready = isLoopback(app) ? Promise.resolve(true) : chrome.permissions.request({ origins: [`${app}/*`] });
  void ready.then((granted) => {
    if (!granted) return say($("connectMsg"), "Permission for that address was not given.", "err");
    void connect(app, token);
  });
});

$("forgetBtn").addEventListener("click", async () => {
  await chrome.storage.local.remove(["app", "token"]);
  conn = null;
  $("token").value = "";
  show($("capture"), false);
  show($("forgetBtn"), false);
  say($("connectMsg"), "Disconnected. The pairing code was removed from this browser.");
});

// ---- Capture

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

$("findBtn").addEventListener("click", async () => {
  captured = new Map();
  failed = [];
  show($("allowBtn"), false);
  $("thumbs").textContent = "";
  say($("sendMsg"), "");
  const tab = await activeTab();
  if (!tab || !/^https?:/i.test(tab.url || "")) {
    say($("findMsg"), "Open the chapter page (a normal website tab) first.", "err");
    return;
  }
  try {
    const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: collectPageImages });
    const all = (res && res.result && res.result.images) || [];
    found = pickPageImages(all);
    $("title").value = ((res && res.result && res.result.title) || "Captured chapter").slice(0, 120);
    if (!found.length) {
      say($("findMsg"), `No page images found (${all.length} small or unloaded images ignored). Scroll through the chapter so the pages load, then try again.`, "warn");
      show($("sendBox"), false);
      return;
    }
    say($("findMsg"), `${found.length} page image${found.length === 1 ? "" : "s"} found, in page order${all.length > found.length ? ` (${all.length - found.length} icons, small images or repeats ignored)` : ""}.`, "ok");
    show($("sendBox"), true);
  } catch (e) {
    say($("findMsg"), `This page cannot be captured: ${e.message}`, "err");
  }
});

async function gatherInPage(srcs) {
  const tab = await activeTab();
  for (let i = 0; i < srcs.length; i += 8) {
    const batch = srcs.slice(i, i + 8);
    say($("sendMsg"), `Reading images ${i + 1}–${i + batch.length} of ${srcs.length}…`);
    const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: fetchInPage, args: [batch, 30 * 1024 * 1024] });
    for (const r of (res && res.result) || []) {
      if (r.b64) captured.set(r.src, { src: r.src, bytes: base64ToBytes(r.b64) });
      else failed.push(r.src);
    }
  }
}

async function gatherDirect(srcs) {
  // Only after the user allowed these image sites: no cookies are sent.
  for (const src of srcs) {
    try {
      const r = await fetch(src, { credentials: "omit", cache: "force-cache" });
      if (r.ok) captured.set(src, { src, bytes: new Uint8Array(await r.arrayBuffer()) });
    } catch { /* stays failed */ }
  }
  failed = srcs.filter((s) => !captured.has(s));
}

async function send() {
  const ordered = found.map((f) => captured.get(f.src)).filter(Boolean);
  const { ok, skipped } = checkCapture(ordered);
  if (!ok.length) {
    say($("sendMsg"), "No usable images to send.", "err");
    return;
  }
  const thumbs = $("thumbs");
  thumbs.textContent = "";
  for (const it of ok.slice(0, 12)) {
    const img = document.createElement("img");
    img.src = URL.createObjectURL(new Blob([it.bytes], { type: `image/${it.type === "jpg" ? "jpeg" : it.type}` }));
    thumbs.appendChild(img);
  }
  const fd = new FormData();
  ok.forEach((it, i) => fd.append("files", new Blob([it.bytes]), `page-${String(i + 1).padStart(4, "0")}.${it.type}`));
  fd.append("title", $("title").value.trim());
  say($("sendMsg"), `Sending ${ok.length} pages…`);
  try {
    const res = await api("/api/capture/import", { method: "POST", body: fd });
    const notes = [];
    if (res.duplicates_removed) notes.push(`${res.duplicates_removed} repeated image(s) removed`);
    if (skipped.length) notes.push(`${skipped.length} skipped (${skipped[0].reason})`);
    if (failed.length) notes.push(`${failed.length} could not be read from the site`);
    say($("sendMsg"), `Imported “${res.title}” with ${res.total_pages} pages. Open the MangaVerse Library to read it.${notes.length ? `\n${notes.join("; ")}.` : ""}`, "ok");
  } catch (e) {
    say($("sendMsg"), /already in your library/i.test(e.message) ? e.message : `Import failed: ${e.message}`, /already/i.test(e.message) ? "warn" : "err");
  }
}

$("sendBtn").addEventListener("click", async () => {
  $("sendBtn").disabled = true;
  try {
    if (!captured.size) await gatherInPage(found.map((f) => f.src));
    if (failed.length) {
      const hosts = hostPatterns(failed);
      say($("sendMsg"), `${failed.length} image(s) could not be read through the page${hosts.length ? `. You can allow MangaVerse Capture to read images from ${hosts.map((h) => h.replace(/\/\*$/, "")).join(", ")} (no cookies are sent) and retry, or send the ${captured.size} that worked.` : "."}`, "warn");
      show($("allowBtn"), hosts.length > 0);
      if (captured.size && !$("sendBtn").dataset.partialOk) {
        $("sendBtn").dataset.partialOk = "1";
        $("sendBtn").textContent = `Send the ${captured.size} that worked`;
        return;
      }
      if (!captured.size) return;
    }
    await send();
  } finally {
    $("sendBtn").disabled = false;
  }
});

$("allowBtn").addEventListener("click", () => {
  const origins = hostPatterns(failed);
  // Must be called directly in the click (Chrome shows its own prompt).
  void chrome.permissions.request({ origins }).then(async (granted) => {
    if (!granted) return say($("sendMsg"), "Not allowed. You can still send the images that worked.", "warn");
    await gatherDirect([...failed]);
    show($("allowBtn"), failed.length > 0 && hostPatterns(failed).length > 0);
    delete $("sendBtn").dataset.partialOk;
    $("sendBtn").textContent = "Send to MangaVerse";
    say($("sendMsg"), failed.length ? `${failed.length} image(s) still could not be read (the site blocks it).` : "All images read.", failed.length ? "warn" : "ok");
  });
});

$("textBtn").addEventListener("click", async () => {
  $("textBtn").disabled = true;
  try {
    const tab = await activeTab();
    if (!tab || !/^https?:/i.test(tab.url || "")) return say($("textMsg"), "Open the chapter page (a normal website tab) first.", "err");
    const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: collectArticleText, args: [6 * 1024 * 1024] });
    const got = res && res.result;
    if (!got || (got.text || "").trim().length < 200) return say($("textMsg"), "Not enough chapter text found on this page.", "warn");
    say($("textMsg"), "Sending the chapter text…");
    const book = await api("/api/capture/text", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ title: (got.title || "").slice(0, 120), html: got.html, text: got.text }),
    });
    say($("textMsg"), `${book.created ? "Added" : "Already in Books:"} “${book.title}” (${book.chapter_count} chapter${book.chapter_count === 1 ? "" : "s"}). It opens in the MangaVerse Books Reader.${got.truncated ? "\nThe page was very long; only the first 6 MB were sent." : ""}`, "ok");
  } catch (e) {
    say($("textMsg"), `Could not capture the text: ${e.message}`, "err");
  } finally {
    $("textBtn").disabled = false;
  }
});

// ---- Capture Entire Chapter (runs in the background worker; this window
// only starts it and shows its progress, so it may be closed).

const REASON_LABEL = {
  not_loaded: "had not loaded", broken: "missing on the site", http_error: "refused by the site",
  blocked_cross_site: "blocked (another site)", canvas_protected: "protected canvas", canvas_empty: "empty canvas",
  frame_other_site: "in a frame from another site", too_large: "over 30 MB", not_image: "not an image",
  stopped: "not read (stopped)", over_limit: "over the 1 GB limit", timeout: "download too slow", network: "network problem",
  needs_interaction: "needs a click on the site", no_permission: "capture not permitted", unknown: "reason unknown",
};
// Plain words that never suggest more than was checked: "no missing pages
// detected" is not "every page captured" (the website's page total is unknown).
const SITE_LABEL = { compatible: "No restrictions seen", partially_compatible: "Some pictures restricted", restricted: "Pictures restricted" };
const CHAPTER_LABEL = { complete: "No missing pages detected (the website's page total is not known)", incomplete: "Pages missing",
  possibly_incomplete: "Some pages may be missing" };

/** The app's compatibility report (what the capture observed + what to do), as safe DOM. */
function renderReport(r, screenDenied) {
  const box = $("compat");
  box.textContent = "";
  if (!r) { show(box, false); return; }
  const line = (...parts) => {
    const d = document.createElement("div");
    for (const p of parts) d.append(p);
    box.append(d);
    return d;
  };
  const badge = (cls, text) => { const b = document.createElement("b"); b.className = cls; b.textContent = text; return b; };
  line("Capture finished · Website access: ", badge(r.site, SITE_LABEL[r.site] || r.site), " · Pages: ", badge(r.chapter, CHAPTER_LABEL[r.chapter] || r.chapter));
  if (r.headline) line(r.headline);
  const pos = r.missing_positions || [];
  line(`Pictures: ${r.images_detected} found · ${r.images_captured} captured` +
    (r.images_screen ? ` (${r.images_screen} copied from the screen)` : r.images_reencoded ? ` (${r.images_reencoded} copied from the displayed picture)` : "") +
    (r.images_missing ? ` · ${r.images_missing} missing (picture ${pos.slice(0, 12).join(", ")}${pos.length > 12 ? ", …" : ""})` : "") +
    (r.images_blank ? ` · ${r.images_blank} empty (placeholder or blank area, not counted as captured)` : ""));
  for (const p of r.problems || []) {
    const d = line(badge("", `${p.title}${p.count ? ` (${p.count})` : ""}: `), p.why);
    d.dataset.problem = p.code;
    const s = document.createElement("div");
    s.className = "muted";
    s.textContent = `What to do: ${p.suggestion}`;
    d.append(s);
  }
  if (screenDenied) line("Copying pictures from the screen was not allowed: click the MangaVerse icon in Chrome's toolbar while the chapter tab is in front, then press “Retry missing images”.");
  if (r.images_unique != null) {
    line(`Different pictures stored: ${r.images_unique}` + (r.repeats_kept ? ` · shown again in the chapter (kept): ${r.repeats_kept}` : "") +
      (r.accidental_removed ? ` · accidental duplicate records removed: ${r.accidental_removed}` : "") +
      (r.needs_user_action ? ` · need a click on the website: ${r.needs_user_action}` : "") +
      (r.images_restricted ? ` · blocked by the website or browser: ${r.images_restricted}` : ""));
  }
  line(`Text blocks: ${r.text_blocks}${r.order_confidence != null ? ` · reading-order confidence: ${Math.round(r.order_confidence * 100)}%` : ""}`);
  const n = line(r.note);
  n.className = "muted";
  show(box, true);
}

function renderJob(j) {
  const running = j && j.status === "running";
  $("chapterBtn").disabled = !!running;
  show($("stopBtn"), !!running);
  show($("progress"), !!running);
  show($("chapterReport"), false);
  show($("openBtn"), false);
  show($("allowChapterBtn"), false);
  show($("resumeBtn"), false);
  show($("retryBtn"), false);
  renderReport(null);
  if (!j) return;
  $("progressFill").style.width = j.total ? `${Math.min(100, Math.round((100 * j.done) / j.total))}%` : "15%";
  if (running) return say($("chapterMsg"), j.message || "Working…");
  if (j.report) renderReport(j.report, j.screenDenied);
  show($("retryBtn"), !!(j.session && j.report && j.report.images_missing > 0));
  if (j.kind === "retry" && j.status === "done") {
    say($("chapterMsg"), j.message, j.retry && j.retry.recovered === j.retry.total ? "ok" : "warn");
    show($("openBtn"), !!j.session);
    return;
  }
  const s = j.summary;
  if (j.status === "done" && s) {
    const missing = Object.entries(s.missing || {}).filter(([, n]) => n);
    say($("chapterMsg"), `Sent: ${s.files ?? s.as_data} image(s) and ${s.text} text block(s). Open ✨ Magic Copy-Paste in MangaVerse.` +
      (missing.length ? `\n${missing.reduce((a, [, n]) => a + n, 0)} image(s) could not be captured (shown as “not captured” in the app${s.missing.not_loaded ? "; some had not loaded — try “Always scroll”" : ""})` : "") +
      (s.icons ? `; ${s.icons} small icon(s) ignored` : "") + (missing.length || s.icons ? "." : "") + (j.message ? `\n${j.message}` : ""),
      missing.length ? "warn" : "ok");
    const lines = [
      `Pictures found: ${s.images} · captured as data: ${s.as_data}${s.files != null && s.files < s.as_data ? ` (${s.files} different, ${s.as_data - s.files} shown again)` : ""}${s.reencoded ? ` (${s.reencoded} copied from the displayed picture)` : ""}`,
      ...missing.map(([k, n]) => `Not captured — ${REASON_LABEL[k] || k}: ${n}`),
      `Text blocks: ${s.text}${s.furniture ? ` · page furniture left out: ${s.furniture}` : ""}${s.scrolled ? " · page was scrolled to load pictures" : ""}`,
    ];
    $("chapterReport").textContent = lines.join("\n");
    show($("chapterReport"), true);
    show($("openBtn"), !!j.session);
    show($("allowChapterBtn"), !!(j.blockedHosts && j.blockedHosts.length));
    return;
  }
  say($("chapterMsg"), j.message || j.status, j.status === "failed" ? "err" : "warn");
  show($("openBtn"), !!j.session);
  show($("resumeBtn"), j.status === "failed" || j.status === "stopped" || j.status === "interrupted");
}

chrome.storage.onChanged.addListener((ch, area) => { if (area === "session" && ch.job) renderJob(ch.job.newValue); });
void chrome.storage.session.get("job").then((s) => renderJob(s.job));

async function startCapture(resume) {
  const tab = await activeTab();
  if (!tab || !/^https?:/i.test(tab.url || "")) return say($("chapterMsg"), "Open the chapter page (a normal website tab) first.", "err");
  let continueSession = null;
  if (resume) continueSession = (await chrome.storage.session.get("job")).job?.session || null;
  else if ($("continueLast").checked) {
    const last = (await chrome.storage.local.get("lastSession")).lastSession;
    if (!last) return say($("chapterMsg"), "There is no earlier capture to add to.", "warn");
    continueSession = last.id;
  }
  const r = await chrome.runtime.sendMessage({ type: "mv-capture", tabId: tab.id, tabUrl: tab.url, scroll: $("scrollMode").value, continueSession });
  if (!r || !r.ok) say($("chapterMsg"), (r && r.error) || "Could not start.", "err");
}

$("chapterBtn").addEventListener("click", () => void startCapture(false));
$("resumeBtn").addEventListener("click", () => void startCapture(true));
$("retryBtn").addEventListener("click", async () => {
  const tab = await activeTab();
  if (!tab || !/^https?:/i.test(tab.url || "")) return say($("chapterMsg"), "Open the chapter page (a normal website tab) first.", "err");
  const job = (await chrome.storage.session.get("job")).job;
  const session = (job && job.session) || (await chrome.storage.local.get("lastSession")).lastSession?.id;
  const r = await chrome.runtime.sendMessage({ type: "mv-retry", tabId: tab.id, tabUrl: tab.url, scroll: $("scrollMode").value, session });
  if (!r || !r.ok) say($("chapterMsg"), (r && r.error) || "Could not start.", "err");
});
$("stopBtn").addEventListener("click", () => void chrome.runtime.sendMessage({ type: "mv-stop" }));
$("openBtn").addEventListener("click", async () => {
  const [{ job }, { web }] = await Promise.all([chrome.storage.session.get("job"), chrome.storage.local.get("web")]);
  if (!job || !/^[0-9a-f]{32}$/.test(job.session || "")) return;
  let base = web;
  try { base = normalizeAppUrl(web); } catch { base = null; }
  if (!base) return say($("chapterMsg"), "Open MangaVerse and go to ✨ Magic Copy-Paste: the chapter is at the top of the list.", "warn");
  void chrome.tabs.create({ url: `${base}/magic-paste/${job.session}` });
});
$("allowChapterBtn").addEventListener("click", () => {
  void chrome.storage.session.get("job").then(({ job }) => {
    const origins = (job && job.blockedHosts) || [];
    // Chrome shows its own prompt; nothing is read without the user's yes.
    void chrome.permissions.request({ origins }).then((granted) => {
      if (!granted) return say($("chapterMsg"), "Not allowed. The chapter keeps those pictures as “not captured”.", "warn");
      void chrome.runtime.sendMessage({ type: "mv-add-blocked" });
    });
  });
});

// ---- Restore a saved connection quietly.
void chrome.storage.local.get(["app", "token"]).then(async (s) => {
  if (s.app) $("app").value = s.app;
  if (s.app && s.token) {
    $("token").value = s.token;
    if (!(await connect(s.app, s.token, true))) say($("connectMsg"), "Saved pairing no longer works. Create a new code in MangaVerse Settings.", "warn");
  }
});
