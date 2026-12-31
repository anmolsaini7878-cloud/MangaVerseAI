// Functions injected INTO the chapter tab (chrome.scripting.executeScript),
// only after the user clicks "Capture Entire Chapter". Each is self-contained
// (Chrome serialises it). They read the page's visible main content and the
// pictures it shows; never cookies, storage, passwords or form fields.
// The page is not modified (no attributes added, no scripts run in it), except
// that a screen copy scrolls it and hides fixed bars for a moment, and puts
// both back afterwards. State lives in the extension's isolated world
// (globalThis.__mv).

/** Stop request from the popup / background (checked between steps). */
export function requestStop() {
  globalThis.__mvStop = true;
  return true;
}

/**
 * Find the chapter's main content, load lazy pictures when needed, and list
 * text + pictures in reading order. Progress is reported with
 * chrome.runtime.sendMessage({type:"mv-progress"}).
 * opts: {scroll: "auto"|"always"|"never", maxChars, maxBlocks, timeBudgetMs, jobId}
 */
export async function walkChapter(opts) {
  globalThis.__mvStop = false;
  const say = (phase, done, total, text) => {
    try { chrome.runtime.sendMessage({ type: "mv-progress", jobId: opts.jobId, phase, done, total, text }); } catch { /* popup/background gone */ }
  };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const stopped = () => globalThis.__mvStop === true;
  const t0 = Date.now();
  const outOfTime = () => Date.now() - t0 > (opts.timeBudgetMs || 240000);

  // ---- 1. Main content: the element holding most of the reading (big
  //      pictures + paragraph text), not menus, comments or recommendations.
  const SKIP = new Set(["SCRIPT", "STYLE", "NOSCRIPT", "TEMPLATE", "NAV", "FOOTER", "ASIDE", "FORM", "BUTTON", "SELECT",
    "TEXTAREA", "INPUT", "SVG", "VIDEO", "AUDIO", "HEADER", "DIALOG", "OBJECT", "EMBED"]);
  const NOISE = /(^|[\s_-])(ads?|advert\w*|sponsor\w*|promo\w*|banner|related|recommend\w*|suggest\w*|similar|popular|trending|comments?|disqus|repl(y|ies)|share|sharing|social|sidebar|widget|breadcrumbs?|pagination|pager|menu|navbar|nav|cookie\w*|consent|popup|modal|newsletter|subscribe|rating|login|signup|register|footer|masthead)([\s_-]|$)/i;
  const NOISE_ROLES = new Set(["navigation", "complementary", "banner", "contentinfo", "search", "dialog"]);
  const bigImgs = (el) => [...el.querySelectorAll("img, canvas")].filter((i) => {
    const r = i.getBoundingClientRect();
    return (i.naturalWidth || i.width || r.width) >= 300 || (i.naturalHeight || i.height || r.height) >= 300 ||
      i.getAttribute("data-src") || i.getAttribute("data-lazy-src") || i.getAttribute("loading") === "lazy";
  }).length;
  const paraText = (el) => [...el.querySelectorAll("p")].reduce((n, p) => n + (p.innerText || "").length, 0) || (el.innerText || "").length * 0.3;
  const score = (el) => paraText(el) + 3000 * bigImgs(el);
  const cands = [...document.querySelectorAll("article, main, [role=main], #content, .content, .chapter, .chapter-content, " +
    ".reading-content, .reader, .reader-area, .entry-content, .post-content, .container-chapter-reader, .viewer, #viewer, .webtoon")];
  let root = cands.sort((x, y) => score(y) - score(x))[0] || document.body;
  if (score(root) < score(document.body) * 0.3) root = document.body;
  // A picture chapter inside a page full of other text (real case 20 Dec,
  // Naver Webtoon: the viewer has no known class name, so the whole page
  // became "the chapter" and its menus, tags, like counts and episode list
  // were captured as story text around the 80 pictures): the chapter is the
  // smallest element holding all its large pictures - used only when that
  // element carries most of the content, so a text chapter with a few
  // illustrations keeps its text.
  let narrowed = null;
  const pictureRoot = () => {
    const big = [...root.querySelectorAll("img, canvas")].filter((i) => {
      const r = i.getBoundingClientRect();
      return (r.width >= 300 && r.height >= 150) || ((i.naturalWidth || 0) >= 300 && (i.naturalHeight || 0) >= 150);
    });
    if (big.length < 3) return null;
    let lca = big[0].parentElement;
    while (lca && !big.every((p) => lca.contains(p))) lca = lca.parentElement;
    if (!lca || lca === root || lca === document.body || lca === document.documentElement || !root.contains(lca)) return null;
    return score(lca) >= 0.6 * score(root) ? lca : null;
  };
  try { narrowed = pictureRoot(); } catch { narrowed = null; }
  if (narrowed) root = narrowed;
  const rootScore = Math.max(1, score(root));
  const marker = (el) => [typeof el.className === "string" ? el.className : (el.className && el.className.baseVal) || "",
    el.id || "", el.getAttribute("data-type") || "", el.getAttribute("aria-label") || ""].join(" ");
  // A container counts as page furniture only if it does not hold the chapter.
  const isNoise = (el) => el !== root && (NOISE_ROLES.has(el.getAttribute("role") || "") || el.getAttribute("aria-hidden") === "true" ||
    NOISE.test(marker(el))) && score(el) < rootScore * 0.4;

  // ---- 2. Lazy pictures: scroll only when something is still unloaded.
  const pending = () => [...root.querySelectorAll("img")].filter((i) => {
    if (i.complete && i.naturalWidth) return false;
    if (i.complete && !i.naturalWidth && i.currentSrc && !i.getAttribute("data-src")) return false; // broken, not lazy
    const r = i.getBoundingClientRect();
    return r.width >= 100 || r.height >= 100 || i.getAttribute("data-src") || i.getAttribute("data-srcset") ||
      i.getAttribute("data-lazy-src") || i.getAttribute("data-original") || i.getAttribute("loading") === "lazy";
  });
  const scroller = (() => {
    const de = document.scrollingElement || document.documentElement;
    if (de.scrollHeight > window.innerHeight + 50) return null; // the window scrolls
    for (let e = root; e && e !== document.body; e = e.parentElement) {
      const cs = getComputedStyle(e);
      if (/(auto|scroll)/.test(cs.overflowY) && e.scrollHeight > e.clientHeight + 50) return e;
    }
    for (const e of root.querySelectorAll("*")) {
      const cs = getComputedStyle(e);
      if (/(auto|scroll)/.test(cs.overflowY) && e.scrollHeight > e.clientHeight + 200) return e;
    }
    return null;
  })();
  // Position in the document (or in the inner scroller): the same for a
  // picture whatever the scroll position when it was measured.
  const docBox = (el) => {
    const r = el.getBoundingClientRect();
    if (scroller) {
      const sr = scroller.getBoundingClientRect();
      return [Math.round(r.left - sr.left + scroller.scrollLeft), Math.round(r.top - sr.top + scroller.scrollTop), Math.round(r.width), Math.round(r.height)];
    }
    return [Math.round(r.left + scrollX), Math.round(r.top + scrollY), Math.round(r.width), Math.round(r.height)];
  };
  // Pictures seen while scrolling. Some readers keep only the pages near the
  // screen in the page and remove (or reuse) the others: a picture seen here
  // that is gone when the chapter is read keeps its place by its position.
  const seenWhileScrolling = new Map(); // element -> [{src, box, loaded, ...}]
  let seenCount = 0;
  const inChapter = (el) => {
    for (let e = el.parentElement; e && e !== root; e = e.parentElement) {
      if (SKIP.has(e.tagName) || isNoise(e)) return false;
    }
    return root.contains(el);
  };
  const harvest = () => {
    for (const el of root.querySelectorAll("img, canvas")) {
      if (seenCount > 5000) return;
      const r = el.getBoundingClientRect();
      if (r.width < 200 || r.height < 200 || r.bottom < -200 || r.top > innerHeight + 200) continue;
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden" || !inChapter(el)) continue;
      const isImg = el.tagName === "IMG";
      const loaded = isImg ? !!(el.complete && el.naturalWidth) : true;
      if (isImg && loaded && el.naturalWidth < 160 && el.naturalHeight < 160) continue;
      const src = isImg ? (loaded ? el.currentSrc || el.src : el.getAttribute("data-src") || el.currentSrc || el.src) || "" : "";
      if (isImg && !src) continue;
      const list = seenWhileScrolling.get(el) || [];
      const last = list[list.length - 1];
      const rec = { src, box: docBox(el), loaded, source: isImg ? (el.closest("picture") ? "picture" : "img") : "canvas",
        alt: isImg ? el.alt || "" : "", w: isImg ? el.naturalWidth : el.width, h: isImg ? el.naturalHeight : el.height };
      if (last && last.src === src) Object.assign(last, rec); // the same picture, newest look
      else { list.push(rec); seenCount++; }                    // new, or the element now shows another picture
      seenWhileScrolling.set(el, list);
    }
  };
  const getY = () => (scroller ? scroller.scrollTop : window.scrollY);
  const setY = (y) => (scroller ? (scroller.scrollTop = y) : window.scrollTo(0, y));
  const height = () => (scroller ? scroller.scrollHeight : (document.scrollingElement || document.documentElement).scrollHeight);
  const view = () => (scroller ? scroller.clientHeight : window.innerHeight);
  const visibleLoaded = async (ms) => {
    const until = Date.now() + ms;
    while (Date.now() < until) {
      const vis = pending().filter((i) => { const r = i.getBoundingClientRect(); return r.bottom > -50 && r.top < window.innerHeight + 50; });
      if (!vis.length) return;
      await sleep(120);
    }
  };
  let scrolled = false;
  const start = getY();
  const initialPending = pending().length;
  // Readers that create pages only near the screen leave no "still loading"
  // picture behind: their far pages simply do not exist yet. Seen as large
  // empty stretches between the pictures, or before/after them inside the
  // reader's own container.
  const unfilled = (() => {
    const big = [...root.querySelectorAll("img, canvas")].filter((e) => {
      const r = e.getBoundingClientRect();
      return r.width >= 200 && r.height >= 200;
    });
    if (!big.length) return false;
    const v = Math.max(200, view());
    const boxes = big.map(docBox).sort((a, b) => a[1] - b[1]);
    for (let k = 1; k < boxes.length; k++) {
      if (boxes[k][1] - (boxes[k - 1][1] + boxes[k - 1][3]) > 1.5 * v) return true;
    }
    let lca = big[0].parentElement;
    while (lca && !big.every((p) => lca.contains(p))) lca = lca.parentElement;
    if (!lca || lca === document.body || lca === document.documentElement) return false;
    const cb = docBox(lca);
    const top = boxes[0][1];
    const bottom = Math.max(...boxes.map((b) => b[1] + b[3]));
    return cb[1] + cb[3] - bottom > 2 * v || top - cb[1] > 2 * v;
  })();
  let scrollIncomplete = false;
  const mode = opts.scroll || "auto";
  if (mode === "always" || (mode === "auto" && (initialPending > 0 || unfilled))) {
    scrolled = true;
    const step = Math.max(300, Math.floor(view() * 0.85));
    let y = 0;
    let lastH = height();
    let grew = 0;
    let reachedEnd = false;
    setY(0);
    await visibleLoaded(1500);
    harvest();
    while (!stopped() && !outOfTime() && y < 600000) {
      y += step;
      setY(y);
      await sleep(180);
      await visibleLoaded(2500);
      harvest();
      const h = height();
      say("scrolling", Math.min(y, h), h, `Scrolling through the chapter so every picture loads… (${pending().length} still loading)`);
      if (y + view() >= h) {
        reachedEnd = true;
        // Bottom reached: wait once for more content (infinite loading).
        await sleep(900);
        if (height() > h && grew < 40) { grew++; lastH = height(); continue; }
        break;
      }
      lastH = Math.max(lastH, h);
    }
    // Ran out of time (or the page never ended) before the bottom: said, never hidden.
    if (!reachedEnd && !stopped()) scrollIncomplete = true;
    // Second, targeted pass: each picture that is still unloaded, once.
    const left = pending().slice(0, 60);
    for (const [n, i] of left.entries()) {
      if (stopped() || outOfTime()) break;
      i.scrollIntoView({ block: "center" });
      say("scrolling", n + 1, left.length, `Waiting for ${left.length - n} picture(s) that had not loaded…`);
      const until = Date.now() + 2500;
      while (Date.now() < until && !(i.complete && i.naturalWidth)) await sleep(120);
      harvest();
    }
    await sleep(300);
    setY(start);
    // Let the reader react to being scrolled back (some remove far pages now).
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    await sleep(400);
  }

  // ---- 3. Walk the content in reading order.
  say("reading", 0, 0, "Reading the chapter's text and pictures…");
  const reg = (globalThis.__mv = { els: [], srcs: [], docs: [], scroller });
  const out = [];
  let chars = 0;
  const counts = { icons: 0, furniture: 0, frames_other_site: 0, link_thumbs: 0, same_element: 0 };
  const seenEls = new Set();
  const BLOCK = "p,h1,h2,h3,h4,h5,h6,li,blockquote,figcaption,pre,div,section,article,figure,table,ul,ol,img,picture,canvas,iframe";
  // (opacity is not used: lazy pictures often fade in from opacity 0 and must not be skipped)
  const hidden = (el) => { const cs = getComputedStyle(el); return cs.display === "none" || cs.visibility === "hidden"; };
  const abs = (u) => { try { return new URL(u, document.baseURI).href; } catch { return u || ""; } };
  const context = (el) => {
    const words = [];
    let italic = false;
    let caption = false;
    for (let e = el; e && e !== root.parentElement && words.length < 40; e = e.parentElement) {
      if (e.nodeType !== 1) continue;
      words.push(marker(e));
      if (/^(EM|I|CITE)$/.test(e.tagName)) italic = true;
      if (e.tagName === "FIGCAPTION") caption = true;
    }
    const only = el.children && el.children.length === 1 ? el.children[0] : null;
    if (only && /^(EM|I|CITE)$/.test(only.tagName) && only.textContent.trim() === el.textContent.trim()) italic = true;
    return { ctx: words.filter(Boolean).join(" ").slice(0, 300), italic, caption };
  };
  const pushText = (kind, t, level, el) => {
    for (const line of String(t || "").split(/\n+/)) {
      const x = line.replace(/\s+/g, " ").trim();
      if (!x || chars > opts.maxChars) continue;
      chars += x.length;
      out.push(kind === "heading" ? { kind, text: x, level } : { kind, text: x, ...(el ? context(el) : {}) });
    }
  };
  const seqAttrs = (el) => {
    const a = {};
    for (const k of ["data-index", "data-page", "data-num", "data-order", "data-sequence", "data-page-number", "data-p", "id", "alt", "title"]) {
      const v = el.getAttribute && el.getAttribute(k);
      if (v) a[k] = v.slice(0, 80);
    }
    return a;
  };
  const bestSrcset = (ss) => {
    let best = null; let bs = -1;
    for (const part of String(ss || "").split(/,\s+(?=\S)/)) {
      const [u, d] = part.trim().split(/\s+/);
      if (!u) continue;
      const m = /^(\d+(?:\.\d+)?)([wx])$/.exec(d || "1x");
      const sc = m ? Number(m[1]) * (m[2] === "x" ? 1000 : 1) : 1000;
      if (sc > bs) { best = u; bs = sc; }
    }
    return best;
  };
  const addImage = (el, block) => {
    // The same element reached twice (shadow DOM + light DOM, nested walks): one record.
    if (seenEls.has(el)) { counts.same_element++; return; }
    seenEls.add(el);
    reg.els.push(el);
    reg.srcs.push(el.tagName === "IMG" ? el.currentSrc || el.src || "" : "");
    reg.docs.push(docBox(el));
    const r = el.getBoundingClientRect();
    // Where it is on screen (one snapshot): two records of the same picture
    // stacked on top of each other are one picture shown twice by accident.
    const rect = [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)];
    out.push({ ...block, key: `e${reg.els.length - 1}`, el: reg.els.length - 1, attrs: seqAttrs(el), rect, doc: reg.docs[reg.els.length - 1] });
  };
  // Site graphics that are not chapter pictures: logos, avatars, badges...
  // (named so in the picture's own attributes), and standard ad sizes inside a link.
  const SITE_GRAPHIC = /(^|[\s_\-/.])(logo|avatar|emoji|badge|sprite|favicon|banner-ad|adsbygoogle)([\s_\-/.]|$)/i;
  const AD_SIZES = [[300, 250], [728, 90], [160, 600], [320, 50], [300, 600], [970, 250], [468, 60], [320, 100], [336, 280], [970, 90]];
  const siteGraphic = (el) => {
    const own = [el.alt, el.id, typeof el.className === "string" ? el.className : "", (el.currentSrc || el.src || "").split(/[?#]/)[0].split("/").pop()].join(" ");
    if (SITE_GRAPHIC.test(own)) return true;
    if (!(el.closest && el.closest("a[href]"))) return false;
    const r = el.getBoundingClientRect();
    return AD_SIZES.some(([w, h]) => Math.abs(r.width - w) <= 2 && Math.abs(r.height - h) <= 2);
  };
  const inLinkThumb = (el) => {
    const a = el.closest && el.closest("a[href]");
    if (!a) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.width < 250 && r.height < 400;
  };
  // A "click to load / tap to view" control right next to a picture that never
  // loaded: the site waits for a user action (only said when such a control is seen).
  const GATE_TEXT = /\b(click|tap|press|touch)\b.{0,20}\b(load|show|view|see|reveal|display)\b|\b(load|show|view|reveal)\s+(the\s+)?(image|picture|page)s?\b/i;
  const GATE_CLASS = /click[-_]?to[-_]?load|tap[-_]?to[-_]?(load|view)|load[-_]?on[-_]?click|reveal|spoiler/i;
  const clickGate = (el) => {
    const r = el.getBoundingClientRect();
    const near = (c) => {
      const q = c.getBoundingClientRect();
      const dy = Math.max(0, q.top - r.bottom, r.top - q.bottom);
      const dx = Math.max(0, q.left - r.right, r.left - q.right);
      return dy < 120 && dx < 120;
    };
    for (let e = el, d = 0; e && d < 2; e = e.parentElement, d++) {
      if (GATE_CLASS.test(String(e.className && e.className.baseVal !== undefined ? e.className.baseVal : e.className || ""))) return true;
    }
    // Only a control right next to the picture, inside its own small container.
    const box = el.parentElement;
    if (!box || box.querySelectorAll("img, canvas").length > 2) return false;
    for (const c of box.querySelectorAll("button, a, [role=button], [onclick]")) {
      if (c.contains(el) || !near(c)) continue;
      if (GATE_TEXT.test((c.innerText || c.getAttribute("aria-label") || "").slice(0, 80))) return true;
    }
    return false;
  };
  const img = (el) => {
    const lazySrc = el.getAttribute("data-src") || el.getAttribute("data-lazy-src") || el.getAttribute("data-original") || el.getAttribute("data-url") || "";
    const lazySet = el.getAttribute("data-srcset") || el.getAttribute("data-lazy-srcset") || "";
    if (el.complete && !el.naturalWidth && el.currentSrc && !lazySrc && !lazySet) {
      return addImage(el, { kind: "image", url: abs(el.currentSrc), source: "img", broken: true, alt: el.alt });
    }
    if (!el.complete || !el.naturalWidth) {
      const url = abs(lazySrc || bestSrcset(lazySet) || el.currentSrc || el.src);
      if (url && !url.startsWith("data:")) {
        addImage(el, clickGate(el) ? { kind: "image", url, source: "img", error_code: "needs_interaction", alt: el.alt }
          : { kind: "image", url, source: "img", lazy: true, alt: el.alt });
      }
      return;
    }
    if (el.naturalWidth < 160 && el.naturalHeight < 160) { counts.icons++; return; }
    if (inLinkThumb(el)) { counts.link_thumbs++; return; }
    if (siteGraphic(el)) { counts.furniture++; return; }
    // The picture as shown (currentSrc is the srcset choice); a larger srcset
    // candidate is not fetched instead: it is not what the page displayed.
    addImage(el, { kind: "image", url: abs(el.currentSrc || el.src), source: el.closest("picture") ? "picture" : "img",
      alt: el.alt, w: el.naturalWidth, h: el.naturalHeight });
  };
  const bgImage = (el) => {
    if (el.tagName === "IMG" || el.querySelector("img, canvas")) return false;
    const bg = getComputedStyle(el).backgroundImage;
    const m = bg && bg !== "none" ? /url\(["']?([^"')]+)["']?\)/.exec(bg) : null;
    if (!m) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 200 || r.height < 200) return false;
    addImage(el, { kind: "image", url: abs(m[1]), source: "css-background", w: Math.round(r.width), h: Math.round(r.height) });
    return true;
  };
  const canvas = (el) => {
    const r = el.getBoundingClientRect();
    if (Math.max(el.width, r.width) < 200 || Math.max(el.height, r.height) < 200) { counts.icons++; return; }
    addImage(el, { kind: "image", url: "", source: "canvas", w: el.width, h: el.height });
  };
  const frame = (el) => {
    const r = el.getBoundingClientRect();
    let doc = null;
    try { doc = el.contentDocument; } catch { doc = null; }
    if (doc && doc.body) { walk(doc.body); return; }
    if (r.width >= 300 && r.height >= 300) {
      counts.frames_other_site++;
      out.push({ kind: "image", url: "", source: "frame", error_code: "frame_other_site",
        detail: (() => { try { return new URL(el.src).hostname; } catch { return ""; } })(), attrs: {} });
    }
  };
  const walk = (el) => {
    if (out.length > opts.maxBlocks || stopped()) return;
    if (SKIP.has(el.tagName)) return;
    if (el !== root && hidden(el)) return;
    if (isNoise(el)) { counts.furniture++; return; }
    if (el.tagName === "IMG") return img(el);
    if (el.tagName === "CANVAS") return canvas(el);
    if (el.tagName === "IFRAME") return frame(el);
    const m = /^H([1-6])$/.exec(el.tagName);
    if (m) return pushText("heading", el.innerText, Number(m[1]));
    if (bgImage(el)) { if (el.innerText && el.innerText.trim()) pushText("text", el.innerText, null, el); return; }
    const kids = el.shadowRoot ? [...el.shadowRoot.childNodes, ...el.childNodes] : [...el.childNodes];
    if (!el.shadowRoot && !el.querySelector(BLOCK) && ![...el.querySelectorAll("*")].some((x) => getComputedStyle(x).backgroundImage !== "none")) {
      return pushText("text", el.innerText, null, el);
    }
    for (const n of kids) {
      if (n.nodeType === 3 && n.textContent.trim()) pushText("text", n.textContent, null, el);
      else if (n.nodeType === 1) {
        if (/^(B|I|EM|STRONG|SPAN|A|SMALL|SUP|SUB|FONT|U|MARK|RUBY|BR)$/.test(n.tagName) && !n.querySelector(BLOCK) &&
            getComputedStyle(n).backgroundImage === "none") {
          if (n.tagName !== "BR" && !hidden(n)) pushText("text", n.innerText, null, n);
        } else walk(n);
      }
    }
  };
  walk(root);
  // Pictures seen while scrolling that are no longer in the page (or whose
  // element now shows another picture): back in their place, by position.
  const walked = out.filter((b) => b.kind === "image" && b.doc);
  const near = (a, b) => Math.abs(a[1] - b[1]) < 40 && Math.abs(a[0] - b[0]) < 40;
  const vanished = [];
  for (const [el, list] of seenWhileScrolling) {
    const nowSrc = el.tagName === "IMG" ? el.currentSrc || el.src || "" : "";
    for (const rec of list) {
      if (el.isConnected && (el.tagName !== "IMG" || nowSrc === rec.src) && (seenEls.has(el) || !rec.loaded)) continue; // still there
      if (el.isConnected && el.tagName !== "IMG") continue;
      const absSrc = rec.src ? abs(rec.src) : "";
      const dupe = (b) => near(b.doc, rec.box) && (b.url === absSrc || (!absSrc && b.source === rec.source));
      if (walked.some(dupe) || vanished.some(dupe)) continue; // the same picture, shown again by a new element
      if (el.tagName === "IMG" && (siteGraphic(el) || inLinkThumb(el))) continue;
      reg.els.push(el);
      reg.srcs.push(rec.src);
      reg.docs.push(rec.box);
      vanished.push({ kind: "image", url: absSrc, source: rec.source, alt: rec.alt, w: rec.w, h: rec.h, vanished: true,
        ...(rec.loaded ? {} : { lazy: true }), key: `e${reg.els.length - 1}`, el: reg.els.length - 1, attrs: {}, rect: null, doc: rec.box });
    }
  }
  vanished.sort((a, b) => a.doc[1] - b.doc[1] || a.doc[0] - b.doc[0]);
  // Share of the smaller box covered by both (same rule as overlapShare in lib.js).
  const overlap = (a, b) => {
    const w = Math.min(a[0] + a[2], b[0] + b[2]) - Math.max(a[0], b[0]);
    const h = Math.min(a[1] + a[3], b[1] + b[3]) - Math.max(a[1], b[1]);
    return w <= 0 || h <= 0 ? 0 : (w * h) / Math.max(1, Math.min(a[2] * a[3], b[2] * b[3]));
  };
  for (const v of vanished) {
    // On the same spot as a picture already listed (the reader drew that page
    // again with new elements): right after it, so both form one stack.
    let same = -1;
    out.forEach((b, k) => { if (b.kind === "image" && b.doc && overlap(b.doc, v.doc) >= 0.6) same = k; });
    if (same >= 0) { out.splice(same + 1, 0, v); continue; }
    const at = out.findIndex((b) => b.kind === "image" && b.doc && (b.doc[1] > v.doc[1] + 1 || (Math.abs(b.doc[1] - v.doc[1]) <= 1 && b.doc[0] > v.doc[0])));
    if (at < 0) {
      const lastImg = out.map((b) => b.kind === "image" && !!b.doc).lastIndexOf(true);
      out.splice(lastImg < 0 ? out.length : lastImg + 1, 0, v);
    } else out.splice(at, 0, v);
  }
  // A "Load more" / "Next page" control after the last picture: the chapter
  // continues only after the user clicks it (it is never clicked for them).
  const LOAD_MORE = /^\s*((load|show|see|view|read)\s+(more|all|the rest|next)|continue\s+reading|next\s+page|load\s+(next|remaining))\b/i;
  let loadMore = "";
  const lastPic = [...reg.els].reverse().find((e) => e && e.isConnected);
  const lastTop = lastPic ? lastPic.getBoundingClientRect().top : -Infinity;
  for (const c of document.querySelectorAll("button, a[href], [role=button], input[type=button], input[type=submit]")) {
    const t = (c.innerText || c.value || c.getAttribute("aria-label") || "").trim();
    if (!t || t.length > 60 || !LOAD_MORE.test(t) || /chapter|episode/i.test(t) || hidden(c)) continue;
    if (c.getBoundingClientRect().top + 1 < lastTop) continue;
    loadMore = t.replace(/\s+/g, " ");
    break;
  }
  // Pictures shown much smaller than the chapter's pages, before its first or
  // after its last page (recommended series, small banners): not chapter pages.
  let siteExtras = 0;
  const pagesBig = out.filter((b) => b.kind === "image" && b.doc && b.doc[2] >= 300 && b.doc[3] >= 300);
  if (pagesBig.length >= 3) {
    const med = (xs) => xs.sort((a, b) => a - b)[Math.floor(xs.length / 2)];
    const mw = med(pagesBig.map((b) => b.doc[2]));
    const mh = med(pagesBig.map((b) => b.doc[3]));
    const first = Math.min(...pagesBig.map((b) => b.doc[1]));
    const last = Math.max(...pagesBig.map((b) => b.doc[1] + b.doc[3]));
    for (let k = out.length - 1; k >= 0; k--) {
      const b = out[k];
      // Only pictures that loaded: a broken or not-yet-loaded picture's box says nothing about its real size.
      if (b.kind !== "image" || !b.doc || b.error_code || b.lazy || b.broken || !b.w) continue;
      const small = b.doc[2] < 0.3 * mw && b.doc[3] < 0.3 * mh;
      const outside = b.doc[1] + b.doc[3] <= first || b.doc[1] >= last;
      if (small && outside) { out.splice(k, 1); siteExtras++; counts.furniture++; }
    }
  }
  const h1 = document.querySelector("h1");
  if (h1 && !root.contains(h1) && h1.innerText.trim()) out.unshift({ kind: "heading", text: h1.innerText.trim(), level: 1 });
  return {
    title: document.title, page_lang: (document.documentElement.getAttribute("lang") || "").slice(0, 20), blocks: out, truncated: chars > opts.maxChars, stopped: stopped(), scrolled, load_more: loadMore,
    lazy_left: out.filter((b) => b.lazy).length, vanished: vanished.length, scroll_y: Math.round(start),
    unfilled, scroll_incomplete: scrollIncomplete, picture_root: !!narrowed, site_extras: siteExtras, initial_pending: initialPending, scroller: scroller ? "inner" : "window",
    ...counts,
  };
}

/**
 * Read picture bytes for the listed items (from the last walk), in the page's
 * own context: its request rules apply, nothing is bypassed. Order of tries:
 * the canvas itself; download of the address (time limit, one retry for a
 * passing network or server error); a format MangaVerse cannot store
 * (AVIF, SVG...) is converted to PNG; else the displayed picture drawn to a
 * canvas (only when the browser allows it). The reason for a failure is the
 * one actually observed; "unknown" when it cannot be told.
 * items: [{key, el, url, source}] ->
 *   [{key, b64, reencoded, method, w, h, blank} | {key, error_code, detail, displayed, rect}]
 * blank: the picture is (nearly) one flat colour - a loading placeholder or an
 * empty area, never counted as a captured page.
 */
export async function readPictures(items, maxBytes, budget, timeoutMs = 20000) {
  const reg = globalThis.__mv || { els: [] };
  const out = [];
  let used = 0;
  const toB64 = (buf) => {
    let bin = "";
    for (let i = 0; i < buf.length; i += 0x8000) bin += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
    return btoa(bin);
  };
  const fromCanvas = async (c) => {
    const blob = await new Promise((res, rej) => { try { c.toBlob((b) => res(b), "image/png"); } catch (e) { rej(e); } });
    return blob ? new Uint8Array(await blob.arrayBuffer()) : null;
  };
  const blank = (c) => {
    try {
      const x = c.getContext("2d");
      if (!x) return false;
      const d = x.getImageData(0, 0, Math.min(c.width, 64), Math.min(c.height, 64)).data;
      for (let i = 3; i < d.length; i += 4) if (d[i] !== 0) return false;
      return true;
    } catch { return false; }
  };
  const storable = (b) => b.length > 12 && (
    (b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4e && b[3] === 0x47) || (b[0] === 0xff && b[1] === 0xd8 && b[2] === 0xff) ||
    (b[0] === 0x47 && b[1] === 0x49 && b[2] === 0x46) || (b[0] === 0x42 && b[1] === 0x4d) ||
    (b[0] === 0x52 && b[1] === 0x49 && b[2] === 0x46 && b[3] === 0x46 && b[8] === 0x57 && b[9] === 0x45 && b[10] === 0x42 && b[11] === 0x50));
  const sameOrigin = (u) => { try { return new URL(u, location.href).origin === location.origin; } catch { return false; } };
  const pause = (ms) => new Promise((r) => setTimeout(r, ms));
  // One download: {bytes} | {status} | {failure: "timeout" | "failed"}
  const download = async (url) => {
    const ac = new AbortController();
    const t = setTimeout(() => ac.abort(), timeoutMs);
    try {
      const r = await fetch(url, { cache: "force-cache", signal: ac.signal });
      if (!r.ok) return { status: r.status };
      return { bytes: new Uint8Array(await r.arrayBuffer()) };
    } catch (e) {
      return { failure: e && e.name === "AbortError" ? "timeout" : "failed" };
    } finally { clearTimeout(t); }
  };
  const shown = (el) => {
    if (!el || !el.isConnected) return false;
    const r = el.getBoundingClientRect();
    if (r.width < 2 || r.height < 2) return false;
    const cs = getComputedStyle(el);
    if (cs.display === "none" || cs.visibility === "hidden") return false;
    return el.tagName === "IMG" ? !!(el.complete && el.naturalWidth) : true;
  };
  const drawn = async (el) => {
    const c = document.createElement("canvas");
    c.width = el.naturalWidth;
    c.height = el.naturalHeight;
    c.getContext("2d").drawImage(el, 0, 0);
    return fromCanvas(c); // throws SecurityError when the browser forbids reading it
  };
  const convert = async (bytes) => {
    // A picture in a format MangaVerse cannot store: decoded by the browser, saved as PNG.
    try {
      const bmp = await createImageBitmap(new Blob([bytes]));
      const c = document.createElement("canvas");
      c.width = bmp.width;
      c.height = bmp.height;
      c.getContext("2d").drawImage(bmp, 0, 0);
      bmp.close();
      return await fromCanvas(c);
    } catch { return null; }
  };
  // Size and flatness of the picture (decoded from its own bytes: never refused).
  const inspect = async (bytes) => {
    try {
      const bmp = await createImageBitmap(new Blob([bytes]));
      const w = bmp.width;
      const h = bmp.height;
      const c = document.createElement("canvas");
      c.width = 48;
      c.height = 96;
      const x = c.getContext("2d", { willReadFrequently: true });
      x.drawImage(bmp, 0, 0, 48, 96);
      bmp.close();
      const d = x.getImageData(0, 0, 48, 96).data;
      // Same rule as looksEmpty() in lib.js (this function runs in the page, alone).
      let n = 0, lo = 255, hi = 0, tint = 0, lum = 0;
      const sum = [0, 0, 0], sq = [0, 0, 0];
      for (let i = 0; i + 3 < d.length; i += 4) {
        const al = d[i + 3] / 255;
        const c = [d[i] * al + 255 * (1 - al), d[i + 1] * al + 255 * (1 - al), d[i + 2] * al + 255 * (1 - al)];
        for (let k = 0; k < 3; k++) { sum[k] += c[k]; sq[k] += c[k] * c[k]; }
        const v = 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2];
        n++; lum += v;
        if (v < lo) lo = v;
        if (v > hi) hi = v;
        tint = Math.max(tint, Math.max(...c) - Math.min(...c));
      }
      const sd = Math.max(...[0, 1, 2].map((k) => Math.sqrt(Math.max(0, sq[k] / n - (sum[k] / n) ** 2))));
      return { w, h, blank: sd < 3 || (hi - lo <= 24 && lum / n >= 225 && tint <= 12) };
    } catch { return {}; }
  };
  for (const it of items) {
    if (globalThis.__mvStop === true) { out.push({ key: it.key, error_code: "stopped" }); continue; }
    if (used > budget) break;
    let el = reg.els[it.el];
    // An element the reader removed, or that now shows another picture, is
    // not copied from: only its address is used (and the screen, later).
    const nowSrc = el && el.tagName === "IMG" ? el.currentSrc || el.src || "" : "";
    if (el && el.tagName === "IMG" && reg.srcs && reg.srcs[it.el] && nowSrc !== reg.srcs[it.el]) el = null;
    const fail = (error_code, detail) => out.push({ key: it.key, error_code, ...(detail ? { detail } : {}),
      // Shown when listed but removed (or reused) by the reader since: still a
      // picture the user can see by scrolling there - found again by position.
      displayed: shown(el) || ((!el || !el.isConnected) && !!it.seen && !it.lazy) });
    try {
      let bytes = null;
      let reencoded = false;
      let method = "original";
      if (it.source === "canvas") {
        if (!el) { fail("canvas_empty"); continue; }
        try {
          if (blank(el)) { fail("canvas_empty"); continue; }
          bytes = await fromCanvas(el);
          reencoded = true; // a copy of what the canvas shows, not an original file
          method = "page_copy";
        } catch {
          fail("canvas_protected");
          continue;
        }
      } else {
        let got = await download(it.url);
        if (got.failure === "failed" || got.status >= 500 || got.status === 429 || got.status === 408) {
          await pause(600); // a passing network / server hiccup: one more try
          got = await download(it.url);
        }
        bytes = got.bytes || null;
        if (bytes && !storable(bytes)) {
          const conv = await convert(bytes);
          if (conv) { bytes = conv; reencoded = true; method = "converted"; }
          else bytes = null;
          if (!bytes) got = { unsupported: true };
        }
        if (!bytes && el && el.tagName === "IMG" && el.complete && el.naturalWidth) {
          // The picture is on screen: copy what is displayed (re-encoded as
          // PNG). The browser refuses this for protected cross-site pictures.
          try {
            bytes = await drawn(el);
            reencoded = !!bytes;
            method = "page_copy";
          } catch {
            bytes = null;
            if (!got.status && !got.unsupported && got.failure !== "timeout") got = { ...got, tainted: true };
          }
        }
        if (!bytes) {
          const st = got.status;
          if (st === 404 || st === 410) fail("broken", `HTTP ${st}`);
          else if (st) fail("http_error", `HTTP ${st}`);
          else if (got.unsupported) fail("not_image");
          else if (got.failure === "timeout") fail("timeout", `no answer within ${Math.round(timeoutMs / 1000)} s`);
          // Seen: the browser blocked reading a picture from another site.
          else if (got.tainted || (!sameOrigin(it.url) && shown(el))) fail("blocked_cross_site");
          else if (sameOrigin(it.url)) fail("network", "the download failed");
          else fail("unknown");
          continue;
        }
      }
      if (!bytes || !bytes.length) { fail("canvas_empty"); continue; }
      if (bytes.length > maxBytes) { fail("too_large"); continue; }
      used += bytes.length;
      out.push({ key: it.key, b64: toB64(bytes), reencoded, method, ...(await inspect(bytes)) });
    } catch (e) {
      fail("unknown", String(e && e.message || "").slice(0, 80));
    }
  }
  return out;
}

/**
 * Screen copy (the last fallback for a picture that is visible but cannot be
 * read): the extension takes a picture of the visible tab - what the user
 * sees - and cuts this element out. These helpers run in the page:
 * shotBegin hides fixed/sticky bars that could cover pictures and remembers
 * the scroll position; shotPos scrolls so that `y` (CSS px from the element's
 * top) is at the top of the window and reports where the element is;
 * shotEnd puts everything back.
 */
export function shotBegin() {
  const st = { x: scrollX, y: scrollY, hidden: [] };
  for (const e of document.querySelectorAll("body *")) {
    const p = getComputedStyle(e).position;
    if (p === "fixed" || p === "sticky") {
      st.hidden.push([e, e.style.getPropertyValue("visibility"), e.style.getPropertyPriority("visibility")]);
      e.style.setProperty("visibility", "hidden", "important");
    }
  }
  globalThis.__mvShot = st;
  return st.hidden.length;
}

export async function shotPos(elIndex, y) {
  const reg = globalThis.__mv || { els: [] };
  let el = reg.els[elIndex];
  const frame = () => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  const want = reg.srcs && reg.srcs[elIndex];
  const reused = el && el.tagName === "IMG" && want && (el.currentSrc || el.src) !== want;
  if ((!el || !el.isConnected || reused) && reg.docs && reg.docs[elIndex]) {
    // The reader removed (or reused) the element: scroll to where the picture
    // was and find the element now showing it there.
    const [dl, dt, dw, dh] = reg.docs[elIndex];
    const sc = reg.scroller && reg.scroller.isConnected ? reg.scroller : null;
    const toTop = dt + Math.max(0, y);
    if (sc) sc.scrollTop = toTop; else window.scrollTo(scrollX, toTop);
    const origin = () => (sc ? (() => { const r = sc.getBoundingClientRect(); return [r.left - sc.scrollLeft, r.top - sc.scrollTop]; })() : [-scrollX, -scrollY]);
    const until = Date.now() + 3000;
    el = null;
    while (!el && Date.now() < until) {
      await frame();
      const [ox, oy] = origin();
      const box = [dl + ox, dt + oy, dw, dh];
      const vh = innerHeight;
      const cy = Math.min(vh - 2, Math.max(1, Math.max(box[1], 0) + 40));
      const cands = document.elementsFromPoint(Math.min(innerWidth - 2, Math.max(1, box[0] + box[2] / 2)), cy)
        .filter((e) => e.tagName === "IMG" || e.tagName === "CANVAS");
      const same = (e) => { const r = e.getBoundingClientRect(); return Math.abs(r.left - box[0]) < 3 && Math.abs(r.top - box[1]) < 3 && Math.abs(r.width - dw) < 3 && Math.abs(r.height - dh) < 3; };
      el = cands.find((e) => same(e) && (!want || (e.currentSrc || e.src) === want) && (e.tagName !== "IMG" || (e.complete && e.naturalWidth))) ||
        (!want ? cands.find((e) => same(e)) : null) || null;
      if (!el) await new Promise((r) => setTimeout(r, 150));
    }
    if (!el) return { ok: false, why: "gone" };
    reg.els[elIndex] = el; // later steps (and the movement check) use it
  }
  if (!el || !el.isConnected) return { ok: false, why: "gone" };
  // Scroll the element's own scroller(s) and the window so `y` is at the top.
  el.scrollIntoView({ block: "start", inline: "nearest" });
  if (y > 0) {
    let s = el.parentElement;
    while (s && s !== document.body && !(s.scrollHeight > s.clientHeight + 4 && /(auto|scroll)/.test(getComputedStyle(s).overflowY))) s = s.parentElement;
    if (s && s !== document.body) s.scrollTop += y;
    else window.scrollBy(0, y);
  }
  await frame();
  if (el.tagName === "IMG" && !(el.complete && el.naturalWidth)) return { ok: false, why: "not_loaded" };
  const r = el.getBoundingClientRect();
  const vw = document.documentElement.clientWidth || innerWidth;
  const vh = document.documentElement.clientHeight || innerHeight;
  // Something else on top of the picture (a dialog, a cover): not copied.
  const cx = Math.min(vw - 1, Math.max(0, r.left + r.width / 2));
  const cy = Math.min(vh - 1, Math.max(0, (Math.max(r.top, 0) + Math.min(r.bottom, vh)) / 2));
  const hit = document.elementFromPoint(cx, cy);
  // A layer of the same size on the picture (a transparent guard, the other
  // half of a stacked page) is part of what the reader sees: not "covering".
  const sameSize = (e) => { const q = e.getBoundingClientRect(); return Math.abs(q.left - r.left) < 4 && Math.abs(q.top - r.top) < 4 && Math.abs(q.width - r.width) < 4 && Math.abs(q.height - r.height) < 4; };
  const covered = !!hit && hit !== el && !el.contains(hit) && !sameSize(hit) &&
    !((el.tagName === "IMG" || el.tagName === "CANVAS") ? false : hit.contains(el));
  return { ok: true, rect: { left: r.left, top: r.top, width: r.width, height: r.height }, vw, vh, iw: innerWidth, covered };
}

/** Where the element is now, without scrolling (to check that nothing moved during a screenshot). */
export function shotWhere(elIndex) {
  const el = (globalThis.__mv || { els: [] }).els[elIndex];
  if (!el || !el.isConnected) return null;
  const r = el.getBoundingClientRect();
  return { left: r.left, top: r.top, width: r.width, height: r.height };
}

export function shotEnd() {
  const st = globalThis.__mvShot;
  if (!st) return false;
  for (const [e, v, pr] of st.hidden) {
    if (v) e.style.setProperty("visibility", v, pr); else e.style.removeProperty("visibility");
  }
  scrollTo(st.x, st.y);
  globalThis.__mvShot = null;
  return true;
}
