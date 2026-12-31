// Manga reader — single / double / vertical modes, zoom, fullscreen, RTL-aware
// keys and swipe, thumbnails, bookmarks / notes / highlights, drag-to-select a
// region to narrate, and exact-position save with a stale-write guard.
import { GeminiQuotaWarning } from "../components/GeminiQuotaWarning";
import { clearProblem, loadProblem, saveProblem } from "../lib/activeProblem";
import { saveLastSession } from "../lib/lastSession";
import { Children, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from "react";
import { useNavigate, Link } from "../router";
import {
  absoluteApiUrl,
  getManga,
  getSettings,
  listChapterPages,
  MangaDetail,
  Page,
} from "../services/apiClient";
import {
  addBookmark,
  addHighlight,
  addNote,
  updateNote,
  addReadingTime,
  deleteUserItem,
  getPosition,
  getUserData,
  narrateRegion,
  savePosition,
  type Position,
  type BookUserData,
  type Region,
  setCoverFromPage,
} from "../services/v2Api";
import { pageAtLine, READ_LINE, ScrollHold } from "../lib/verticalScroll";
import { PLACE_UNREADABLE, readPlace } from "../lib/savedPlace";
import { defaultView, readerRules, type ReaderRules } from "../lib/readerDefaults";
import { Icon } from "../components/ui/Icon";
import { PanelLoader } from "../components/ui/Brand";
import { alignPage, clampPage, turnedTo, keyAction, stepFor, swipeAction, type ReaderMode } from "../lib/readerNav";
import { useNarration, type UpcomingText } from "../contexts/NarrationContext";
import { useToast } from "../components/ui/Toast";
import { EmptyState } from "../components/ui/EmptyState";
import RegionSelector from "../components/reader/RegionSelector";
import { MeaningCard } from "../components/SelectionTools";
import { areaText } from "../services/textApi";
import ThumbnailStrip from "../components/reader/ThumbnailStrip";
import ReaderToolsPanel from "../components/reader/ReaderToolsPanel";
import FullscreenControls from "../components/reader/FullscreenControls";
import { useSleepTimer } from "../hooks/useSleepTimer";
import { useHold } from "../hooks/useHold";
import { isRead } from "../lib/narrationFlow";
import { goOnAt, textCheck } from "../lib/heard";
import { flushOnLeave, PlaceSaver } from "../lib/placeSaver";
import { NO_TEXT_PAGE_DWELL_MS, pageTexts, type PageTexts } from "../lib/pageText";
import NarrationWarnings from "../components/NarrationWarnings";
import { mergeWarnings, warningNote } from "../lib/narrationWarnings";
import { NarrationStage } from "../components/NarrationStage";
import { expectVoice, itemFor, timeline } from "../lib/narrationTimeline";
import { getAiNarration, getStoryPageText, listStorySegments, type AiNarrationSegment, type StorySegment } from "../services/storyApi";
import {
  CONTROLS_HIDE_MS, isTap, loadLockPreference, lockedKeyResult, narrationForPage, nextNarrationPage,
  saveLockPreference, shouldAutoHide,
} from "../lib/readerControls";

export interface ReaderProps {
  mangaId: string;
  chapterId?: string | null;
  page?: number;
  onImport: () => void;
}

type RegionResult = { text: string; source: string; warnings?: string[]; note?: string } | { error: string };

export function ReaderPage({ mangaId, chapterId, page: initialPage, onImport }: ReaderProps) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const { speak, prefetch, stop: stopSpeech, pause: pauseSpeech, resume: resumeSpeech, state: narrationState, lang, setLang, setNarrationPage } = useNarration();
  // Load this book's pronunciation dictionary for region narration.
  useEffect(() => {
    setNarrationPage(mangaId, null);
  }, [mangaId, setNarrationPage]);

  const [manga, setManga] = useState<MangaDetail | null>(null);
  const [pages, setPages] = useState<Page[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  // Reader state
  const [mode, setMode] = useState<ReaderMode>("single");
  const [direction, setDirection] = useState<"ltr" | "rtl">("ltr");
  // A new comic opens at once; its direction is read from the pages in the
  // background. Until then the default is shown and never saved as a choice.
  const [directionPending, setDirectionPending] = useState(false);
  const directionChosenRef = useRef(false);
  // A comic imported before directions were checked: its pages are looked at
  // once, and the other direction is offered. Nothing changes without a click.
  const [directionLooking, setDirectionLooking] = useState(false);
  const [directionOffer, setDirectionOffer] = useState<"ltr" | "rtl" | null>(null);
  const keptDirection = `mangaverse.direction.kept.${mangaId}`;
  const [zoom, setZoom] = useState(1);
  const [pageNum, setPageNum] = useState(1);
  const [showThumbnails, setShowThumbnails] = useState(false);
  const [showTools, setShowTools] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [region, setRegion] = useState<Region | null>(null);
  const [regionBusy, setRegionBusy] = useState(false);
  const [regionResult, setRegionResult] = useState<RegionResult | null>(null);
  const [regionWords, setRegionWords] = useState<{ text: string; error: string } | null>(null);
  useEffect(() => setRegionWords(null), [region]);
  const [userData, setUserData] = useState<BookUserData | null>(null);

  const [resumePrompt, setResumePrompt] = useState<{ page: number } | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);
  // How far a page was heard, and (vertical) which part of a page is at the
  // reading line: saved with the place, and what Narrate goes on from.
  const heardRef = useRef<{ page: number; offset: number; check: string } | null>(null);
  const pageAtRef = useRef<{ page: number; at: number } | null>(null);
  const keepPlaceRef = useRef<() => void>(() => undefined);
  const restoredRef = useRef(false);
  const touchRef = useRef<{ x: number; y: number } | null>(null);

  // Fullscreen: video-player style controls (tap / move shows them, they hide
  // after inactivity), the reader lock, and continuous narration of the pages'
  // SAVED narration (never a new AI request from here).
  const [isFs, setIsFs] = useState(false);
  const [controlsVisible, setControlsVisible] = useState(true);
  const [locked, setLockedState] = useState(false);
  const lockedRef = useRef(false);
  const lastActivityRef = useRef(Date.now());
  const pointerOnControlsRef = useRef(false);
  const barsRef = useRef<HTMLDivElement | null>(null);
  const tapRef = useRef<{ x: number; y: number } | null>(null);
  const [narrating, setNarrating] = useState(false);
  const narratingRef = useRef(false);
  const narrRunRef = useRef(0);
  const narratedPageRef = useRef<number | null>(null);
  /** Page narration could not read: a safe way past it is offered. */
  const [stoppedAt, setStoppedAt] = useState<number | null>(null);
  const ownTextRef = useRef(false); // the listener chose the pages' own text where AI narration is missing
  const [ownTextAt, setOwnTextAt] = useState<number | null>(null);
  useEffect(() => { ownTextRef.current = false; setOwnTextAt(null); }, [mangaId, lang]);
  const [narrationNote, setNarrationNote] = useState<string | null>(null);
  const savedNarrRef = useRef<{ lang: string; ai: AiNarrationSegment[]; plain: StorySegment[] } | null>(null);

  // Page count comes from backend metadata (the PDF's real page count), not
  // from the number of image elements the browser happens to have.
  const totalPages = Math.max(manga?.total_pages ?? 0, pages.length);

  const refreshUserData = useCallback(async () => {
    try {
      setUserData(await getUserData(mangaId));
    } catch {
      /* personal data panel is optional; reading still works */
    }
  }, [mangaId]);

  // Keyboard, autosave and page fitting as chosen in Settings (23 Dec: these
  // switches were saved and did nothing). Known before the first autosave.
  const [rules, setRules] = useState<ReaderRules>(() => readerRules(null));

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      restoredRef.current = false;
      const settingsAsked = getSettings().catch(() => null);
      const m = await getManga(mangaId);
      // Use the chapter id the backend actually reports instead of inventing one.
      const realChapterId = chapterId || m.chapters?.[0]?.chapter_id || `ch-${mangaId.slice(0, 8)}`;
      const pgs = await listChapterPages(mangaId, realChapterId);
      setManga(m);
      // Backend page URLs are relative to the API origin; make them absolute so
      // <img src> does not resolve against the frontend dev server.
      setPages(pgs.map((p) => ({ ...p, image_url: absoluteApiUrl(p.image_url) })));
      if (m.reading_direction) setDirection(m.reading_direction as "ltr" | "rtl");
      directionChosenRef.current = false;
      setDirectionPending(!!m.direction_pending);
      setDirectionLooking(!!m.direction_looking);
      setDirectionOffer(m.direction_suggestion ?? null);

      const backendTotal = Math.max(m.total_pages ?? 0, pgs.length);
      // Exact position (falls back to legacy page progress on the server).
      let restored = initialPage || 1;
      // Universal import: webtoons open in vertical scroll until the reader
      // picks a mode themselves (their saved mode below always wins).
      if (m.recommended_mode === "vertical") setMode("vertical");
      {
        const pos = (await readPlace(() => getPosition(mangaId))).position;
        // Also when a page was asked for: the direction chosen for this book
        // was skipped there, and the next autosave then replaced it.
        if (pos?.direction) {
          setDirection(pos.direction);
          // A legacy record (page only) is not a choice made in this reader.
          if (!pos.legacy) directionChosenRef.current = true;
        }
        if (!pos) {
          // Never opened before: the view chosen in Settings (22 Dec: those
          // settings were saved and never used). A webtoon stays vertical.
          const view = defaultView(await settingsAsked, m.recommended_mode, window.localStorage);
          if (view.mode) setMode(view.mode);
          if (view.zoom) setZoom(view.zoom);
        }
        heardRef.current = pos?.text_page && (!initialPage || initialPage === pos.page) && pos.text_offset && pos.text_check ? { page: pos.text_page, offset: pos.text_offset, check: pos.text_check } : null;
        pageAtRef.current = null;
        if (pos && !initialPage) {
          restored = pos.page;
          if (typeof pos.page_at === "number" && pos.page_at > 0 && pos.page_at <= 1) pageAtRef.current = { page: pos.page, at: pos.page_at };
          if (pos.reader_mode) setMode(pos.reader_mode);
          if (typeof pos.zoom === "number" && pos.zoom > 0) setZoom(pos.zoom);
        }
      }
      setRules(readerRules(await settingsAsked));
      restored = Math.max(1, Math.min(restored, Math.max(1, backendTotal)));
      setPageNum(restored);
      if (restored > 1 && !initialPage) setResumePrompt({ page: restored });
      restoredRef.current = true;
    } catch (e) {
      setError(e instanceof Error && e.message === PLACE_UNREADABLE ? PLACE_UNREADABLE : "Could not load manga.");
      toast({ type: "error", title: "Load failed", message: String(e) });
    } finally {
      setLoading(false);
    }
  }, [mangaId, chapterId, toast, initialPage]);

  useEffect(() => { void load(); void refreshUserData(); }, [load, refreshUserData]);

  // The background direction check: applied when it is done, unless the
  // reader has chosen a direction. Page, zoom and narration are not touched.
  useEffect(() => {
    if (!directionPending) return;
    let stopped = false;
    const t = window.setInterval(() => {
      getManga(mangaId).then((m) => {
        if (stopped || m.direction_pending) return;
        if (!directionChosenRef.current && m.reading_direction) setDirection(m.reading_direction as "ltr" | "rtl");
        setDirectionPending(false);
      }).catch(() => undefined); // asked again at the next tick
    }, 1500);
    return () => { stopped = true; window.clearInterval(t); };
  }, [directionPending, mangaId]);

  useEffect(() => {
    if (!directionLooking) return;
    let stopped = false;
    const t = window.setInterval(() => {
      getManga(mangaId).then((m) => {
        if (stopped || m.direction_looking) return;
        setDirectionOffer(m.direction_suggestion ?? null);
        setDirectionLooking(false);
      }).catch(() => undefined);
    }, 3000);
    return () => { stopped = true; window.clearInterval(t); };
  }, [directionLooking, mangaId]);

  // Navigation (never exits fullscreen — only Esc / the button do that).
  const goToPage = useCallback(
    (p: number) => setPageNum(clampPage(p, totalPages, mode)),
    [totalPages, mode],
  );
  const nextPage = useCallback(
    () => setPageNum((p) => clampPage(Math.min(p + stepFor(mode), totalPages), totalPages, mode)),
    [mode, totalPages],
  );
  const prevPage = useCallback(
    () => setPageNum((p) => clampPage(p - stepFor(mode), totalPages, mode)),
    [mode, totalPages],
  );
  const toggleFullscreen = useCallback(() => {
    if (!document.fullscreenElement) {
      containerRef.current?.requestFullscreen().catch(() => toast({ type: "warn", title: "Fullscreen unavailable" }));
    } else {
      void document.exitFullscreen();
    }
  }, [toast]);

  const setLocked = useCallback((v: boolean) => {
    lockedRef.current = v;
    setLockedState(v);
    saveLockPreference(window.localStorage, v);
    lastActivityRef.current = Date.now();
    setControlsVisible(true);
  }, []);
  const showControls = useCallback(() => {
    lastActivityRef.current = Date.now();
    setControlsVisible(true);
  }, []);

  // Fullscreen state follows the browser (Esc / F11 / our button all count).
  // Leaving fullscreen always unlocks: the lock never outlives fullscreen.
  useEffect(() => {
    const onChange = () => {
      const fs = !!containerRef.current && document.fullscreenElement === containerRef.current;
      setIsFs(fs);
      lockedRef.current = fs ? loadLockPreference(window.localStorage) : false;
      setLockedState(lockedRef.current);
      lastActivityRef.current = Date.now();
      setControlsVisible(true);
    };
    document.addEventListener("fullscreenchange", onChange);
    return () => document.removeEventListener("fullscreenchange", onChange);
  }, []);

  // Narration stopped at the page on screen: the reason and the way on are in
  // the controls, so they come back and stay (22 Dec: they hid after 0.4 s and
  // the reader saw silence without a reason). A tap or a page turn hides them.
  const stopOnScreen = !narrating && stoppedAt !== null
    && (stoppedAt === pageNum || (mode === "double" && stoppedAt === pageNum + 1));
  const stopOnScreenRef = useRef(stopOnScreen);
  stopOnScreenRef.current = stopOnScreen;
  useEffect(() => { if (isFs && stopOnScreen) showControls(); }, [isFs, stopOnScreen, showControls]);

  // Auto-hide the controls after inactivity (never while they are in use).
  useEffect(() => {
    if (!isFs) return;
    const t = window.setInterval(() => {
      const focusIn = !!barsRef.current && !!document.activeElement && barsRef.current.contains(document.activeElement)
        && document.activeElement.tagName === "SELECT";
      if (stopOnScreenRef.current) { lastActivityRef.current = Date.now(); return; }
      if (shouldAutoHide(Date.now(), lastActivityRef.current, pointerOnControlsRef.current, focusIn)) setControlsVisible(false);
    }, Math.min(500, CONTROLS_HIDE_MS));
    return () => window.clearInterval(t);
  }, [isFs]);

  const loadSavedNarration = useCallback(async () => {
    const have = savedNarrRef.current;
    if (have && have.lang === lang) return have;
    const [ai, plain] = await Promise.all([
      getAiNarration(mangaId, lang).catch(() => [] as AiNarrationSegment[]),
      listStorySegments(mangaId, chapterId ?? undefined).catch(() => [] as StorySegment[]),
    ]);
    // Plain page text is only spoken when it is in the narration language;
    // the segment list says which language it is in.
    const fit = plain.filter((x) => !x.language || x.language.slice(0, 2) === lang);
    savedNarrRef.current = { lang, ai, plain: fit };
    return savedNarrRef.current;
  }, [mangaId, chapterId, lang]);

  // Pause while a page's text is being recognised: nothing to pause yet.
  const hold = useHold();
  const textsRef = useRef<PageTexts<StorySegment>>(pageTexts((p) => getStoryPageText(mangaId, p, lang, chapterId)));
  useEffect(() => { textsRef.current = pageTexts((p) => getStoryPageText(mangaId, p, lang, chapterId)); }, [mangaId, lang, chapterId]);
  const stopNarration = useCallback(() => {
    narrRunRef.current += 1;
    narratingRef.current = false;
    narratedPageRef.current = null;
    setNarrating(false);
    hold.set(false);
    stopSpeech();
  }, [stopSpeech, hold]);

  const sleep = useSleepTimer(() => { const was = narratingRef.current; stopNarration(); return was; });
  const { pageEnded: sleepAtPageEnd, clearFired: clearSleepFired } = sleep;

  // The layout of this moment: it can be changed while a page is read aloud.
  const modeRef = useRef(mode);
  modeRef.current = mode;

  // Narrate page n, then carry on page by page (turning pages in fullscreen
  // and while locked). Stops honestly at a page with no saved narration.
  // `exact`: go on from where this page was left; otherwise from its beginning.
  const narratePage = useCallback(async (n: number, exact = false) => {
    const run = ++narrRunRef.current;
    narratedPageRef.current = n;
    setStoppedAt(null);
    clearProblem(`reader:${mangaId}`); // tried again now; a new stop is saved again
    const hadList = savedNarrRef.current?.lang === lang;
    let saved = await loadSavedNarration();
    if (run !== narrRunRef.current) return;
    const goOn = () => {
      if (sleepAtPageEnd()) return; // sleep timer "after this page"
      const next = nextNarrationPage(n, totalPages, 1);
      if (next === null) { narratingRef.current = false; setNarrating(false); setNarrationNote("End of the book."); return; }
      narratedPageRef.current = next;
      // The next page of a two-page spread is already on screen: no page turn.
      setPageNum((cur) => turnedTo(cur, next, totalPages, modeRef.current));
      void narratePageRef.current(next);
    };
    const reading = () => run === narrRunRef.current && narratingRef.current;
    let unread = false; // its text could not be recognised
    // A page's own text, recognised now when that was never done (the same as in
    // Story Mode). Not in a book with AI narration, unless the listener chose it.
    const ownTexts = saved.ai.length === 0 || ownTextRef.current ? textsRef.current : null;
    let item = narrationForPage(n, saved.ai, saved.plain);
    if ((!item || item.source === "ocr") && hadList) {
      // The list was read when narration started; Story Mode may have
      // prepared this page since (local, no AI request).
      savedNarrRef.current = null;
      saved = await loadSavedNarration();
      if (run !== narrRunRef.current) return;
      item = narrationForPage(n, saved.ai, saved.plain);
    }
    if (!item && ownTexts) {
      setNarrationNote(`Page ${n}: getting its text ready…`);
      const own = await ownTexts.get(n);
      if (!(await hold.passed(reading))) return;
      unread = own.state === "not_read";
      if (own.state === "no_text") {
        // Said, and shown for a moment; then reading goes on (as in Story Mode).
        setNarrationNote(`Page ${n} has no text to read.`);
        await new Promise((r) => setTimeout(r, NO_TEXT_PAGE_DWELL_MS));
        if (await hold.passed(reading)) goOn();
        return;
      }
      if (own.state === "text" && own.segment?.text.trim()) item = { text: own.segment.text, script: null, source: "ocr" };
    }
    // The book has AI narration, only this page has none: its raw text is read
    // instead only when the listener asks for that (24 Dec).
    const ownText = item?.source === "ocr" && saved.ai.length > 0;
    if (ownText && !ownTextRef.current) {
      setStoppedAt(n);
      setOwnTextAt(n);
      narratingRef.current = false;
      setNarrating(false);
      const note = `Page ${n} has no AI narration yet. Prepare it in Story Mode, read the page's own text, or go on with the next page.`;
      setNarrationNote(note);
      saveProblem(`reader:${mangaId}`, { kind: "page", at: `${n}|${lang}`, message: note });
      return;
    }
    if (!item) {
      setStoppedAt(n);
      narratingRef.current = false;
      setNarrating(false);
      const note = unread ? `The text of page ${n} could not be recognised, so reading stopped here. Press Narrate to try again, or go on with the next page.`
        : `Page ${n} has no saved narration in this language yet. Prepare it in Story Mode (Story button); the reader never sends pages to AI by itself.`;
      setNarrationNote(note);
      saveProblem(`reader:${mangaId}`, { kind: "page", at: `${n}|${lang}`, message: note });
      return;
    }
    if (!(await hold.passed(reading))) return;
    setNarrationNote(item.source === "ocr" ? `Page ${n}: reading the page's own text (no AI narration saved).` : warningNote(n, item.warnings ?? []));
    expectVoice(itemFor("reader", mangaId, n));
    const check = textCheck(item.text);
    let from = exact && heardRef.current?.page === n ? goOnAt(item.text, heardRef.current) : 0;
    if (from >= item.text.length) { // left exactly at its end
      if (nextNarrationPage(n, totalPages, 1) !== null) { goOn(); return; }
      from = 0;
    }
    heardRef.current = { page: n, offset: from, check };
    keepPlaceRef.current();
    const speaking = speak(item.text, item.script, null, { from, heard: (offset) => {
      if (run !== narrRunRef.current) return;
      heardRef.current = { page: n, offset, check };
      keepPlaceRef.current();
    } });
    const after: UpcomingText[] = [];
    for (let p = n + 1; p <= totalPages && after.length < 40; p++) {
      const x = narrationForPage(p, saved.ai, saved.plain);
      if (!x || (x.source === "ocr" && saved.ai.length > 0 && !ownTextRef.current)) break;
      after.push({ text: x.text, script: x.script, mangaId, pageNumber: p });
    }
    prefetch(after); // the voice of the pages after this one, like every reader
    // The next page's text is recognised while this one is heard.
    if (ownTexts && after.length === 0 && n < totalPages) {
      void ownTexts.get(n + 1).then((x) => {
        if (run === narrRunRef.current && x.state === "text" && x.segment) prefetch([{ text: x.segment.text, mangaId, pageNumber: n + 1 }]);
      });
    }
    const spoken = await speaking;
    if (run !== narrRunRef.current || !narratingRef.current) return; // stopped, or the page was changed
    if (!isRead(spoken)) {
      // Only a page spoken to its end is turned (lib/narrationFlow).
      narratingRef.current = false;
      setNarrating(false);
      setStoppedAt(n);
      const note = `The voice stopped on page ${n} before it was read to the end. Press Narrate to read it again.${spoken.how === "failed" ? ` (${spoken.why})` : ""}`;
      setNarrationNote(note);
      saveProblem(`reader:${mangaId}`, { kind: "voice", at: `${n}|${lang}`, message: note });
      return;
    }
    if (spoken.how === "nothing") { // "...": shown for a moment, like a page without text
      await new Promise((r) => setTimeout(r, NO_TEXT_PAGE_DWELL_MS));
      if (!(await hold.passed(reading))) return;
    }
    if (nextNarrationPage(n, totalPages, 1) === null) heardRef.current = null; // the end: Narrate reads this page again
    goOn();
  }, [loadSavedNarration, speak, prefetch, lang, totalPages, sleepAtPageEnd, hold, mangaId]);
  const narratePageRef = useRef(narratePage);
  narratePageRef.current = narratePage;

  // After a refresh (which leaves fullscreen): say again why narration had
  // stopped, but only while that is still so.
  const [restoredProblem, setRestoredProblem] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    const place = `reader:${mangaId}`;
    const p = loadProblem(place);
    setRestoredProblem(null);
    if (!p) return;
    const [page, l] = p.at.split("|");
    if (l !== lang) return;
    const show = () => { if (alive && !narratingRef.current) setRestoredProblem(p.message); };
    if (p.kind === "voice") show();
    else void loadSavedNarration().then((saved) => {
      if (narrationForPage(Number(page), saved.ai, saved.plain)) clearProblem(place); // prepared meanwhile
      else show();
    });
    return () => { alive = false; };
  }, [mangaId, lang, loadSavedNarration]);
  useEffect(() => { if (narrating) setRestoredProblem(null); }, [narrating]);

  const readOwnText = () => {
    ownTextRef.current = true;
    const n = stoppedAt ?? pageNum;
    setOwnTextAt(null);
    continueFrom(n);
  };
  const continueFrom = (n: number) => {
    narratingRef.current = true;
    narratedPageRef.current = n; // before the page turns, so the turn does not start it a second time
    setNarrating(true);
    setNarrationNote(null);
    clearSleepFired();
    timeline("play_click", itemFor("reader", mangaId, n));
    setPageNum((cur) => turnedTo(cur, n, totalPages, mode));
    void narratePageRef.current(n, true);
  };

  const toggleNarration = useCallback(() => {
    if (narratingRef.current) {
      // Pause also works while a page's text is being recognised.
      if (hold.isHeld()) hold.set(false);
      else if (narrationState === "paused") resumeSpeech();
      else if (narrationState === "playing" || narrationState === "loading") pauseSpeech();
      else hold.set(true);
      return;
    }
    narratingRef.current = true;
    setNarrating(true);
    setNarrationNote(null);
    clearSleepFired();
    // Of two pages on the screen, the one that was being read.
    const heard = heardRef.current?.page;
    const n = mode === "double" && heard === pageNum + 1 ? heard : pageNum;
    timeline("play_click", itemFor("reader", mangaId, n));
    void narratePageRef.current(n, true);
  }, [mangaId, mode, narrationState, pageNum, pauseSpeech, resumeSpeech, clearSleepFired, hold]);

  // The reader moved to another page while narrating (button, key, swipe,
  // slider): narration follows it, like seeking in a video.
  // Another layout is no such move (26 Dec): the right page of a pair was being
  // read, "one page" showed the left one, and that was read a second time.
  const layoutRef = useRef(mode);
  useEffect(() => {
    const otherLayout = layoutRef.current !== mode;
    layoutRef.current = mode;
    const shown = mode === "double" ? [pageNum, pageNum + 1] : [pageNum];
    if (!narratingRef.current) {
      // Turned to another page by hand: that one is read from its beginning.
      if (restoredRef.current && heardRef.current && !shown.includes(heardRef.current.page)) {
        if (otherLayout) setPageNum(clampPage(heardRef.current.page, totalPages, mode));
        else heardRef.current = null;
      }
      return;
    }
    const read = narratedPageRef.current;
    if (read !== null && shown.includes(read)) return;
    if (otherLayout && read !== null) { setPageNum(clampPage(read, totalPages, mode)); return; }
    stopSpeech();
    void narratePageRef.current(pageNum);
  }, [pageNum, mode, stopSpeech, totalPages]);

  // A new narration language: saved narration is reloaded for it.
  useEffect(() => { savedNarrRef.current = null; }, [lang, mangaId]);
  // Leaving the reader stops its narration, the audio too (22 Dec: the current
  // page went on speaking with no control or sleep timer left to stop it).
  const stopNarrationRef = useRef(stopNarration);
  stopNarrationRef.current = stopNarration;
  useEffect(() => () => {
    if (narratingRef.current) stopNarrationRef.current();
    narrRunRef.current += 1;
  }, []);

  // Vertical mode. A page that is asked for (saved place, Next / Prev, page
  // number, thumbnail, narration) is scrolled to and held while the pictures
  // above it load; scrolling by hand changes the page to the one being read.
  // Until 22 Dec nothing scrolled there: page 1 was on screen, was taken for
  // the page being read, and replaced the saved place.
  const stripRef = useRef<HTMLDivElement>(null);
  const holdRef = useRef(new ScrollHold());
  const scrolledToRef = useRef<number | null>(null); // the page last set BY scrolling
  const pageNumRef = useRef(pageNum);
  pageNumRef.current = pageNum;
  const isFsRef = useRef(isFs);
  isFsRef.current = isFs;
  const ratioRef = useRef("2 / 3"); // of the last loaded page: room kept for the others
  const vertical = mode === "vertical" && !loading && !!manga;
  const scrollToPage = useCallback((n: number, smooth: boolean) => {
    const el = stripRef.current?.querySelector(`[data-page="${n}"]`);
    if (!el) return;
    scrolledToRef.current = null;
    holdRef.current.hold(n, performance.now());
    if (pageAtRef.current?.page !== n) pageAtRef.current = null;
    putPage(el, smooth && !pageAtRef.current);
  }, []);
  /** A page at the top; one that was left in the middle, at that place. */
  const putPage = (el: Element, smooth: boolean) => {
    el.scrollIntoView({ block: "start", behavior: smooth ? "smooth" : "instant" });
    const at = pageAtRef.current?.at;
    if (at === undefined) return;
    let box = el.parentElement;
    while (box && !(box.scrollHeight > box.clientHeight + 1 && /auto|scroll/.test(getComputedStyle(box).overflowY))) box = box.parentElement;
    const r = el.getBoundingClientRect();
    // "instant": the page itself scrolls smoothly (index.css), and a smooth move is lost when the next one begins.
    (box ?? document.scrollingElement ?? document.documentElement).scrollBy({ top: r.top + at * r.height - window.innerHeight * READ_LINE, behavior: "instant" });
  };
  const shownBeforeRef = useRef(pageNum);
  useEffect(() => {
    const near = Math.abs(pageNum - shownBeforeRef.current) === 1;
    shownBeforeRef.current = pageNum;
    if (vertical && scrolledToRef.current !== pageNum) scrollToPage(pageNum, near);
  }, [vertical, pageNum, scrollToPage]);
  // Another layout (opened, vertical chosen, fullscreen on or off): same page.
  // Another size of the pictures, too: the strip grows or shrinks above the reader.
  useEffect(() => { if (vertical) scrollToPage(pageNumRef.current, false); }, [vertical, isFs, zoom, scrollToPage]);
  useEffect(() => {
    const strip = stripRef.current;
    if (!vertical || !strip) return;
    const hold = holdRef.current;
    let frame = 0;
    const read = () => {
      frame = 0;
      // Between the browser's fullscreen change and ours the strip jumps.
      if ((document.fullscreenElement === containerRef.current) !== isFsRef.current) return;
      if (!hold.allows(performance.now())) return;
      const boxes = Array.from(strip.children, (el) => {
        const r = el.getBoundingClientRect();
        return { page: Number((el as HTMLElement).dataset.page), top: r.top, bottom: r.bottom };
      });
      const line = window.innerHeight * READ_LINE;
      const p = pageAtLine(boxes, line);
      if (p === null) return;
      const b = boxes.find((x) => x.page === p)!;
      pageAtRef.current = { page: p, at: Math.round(1e4 * Math.max(0, Math.min(1, (line - b.top) / Math.max(1, b.bottom - b.top)))) / 1e4 };
      if (p === pageNumRef.current) { keepPlaceRef.current(); return; }
      scrolledToRef.current = p;
      setPageNum(p);
    };
    const onScroll = () => { if (!frame) frame = requestAnimationFrame(read); };
    const byHand = () => hold.release();
    let width = strip.clientWidth;
    const grown = new ResizeObserver(() => {
      if (strip.clientWidth !== width) { // another window size: the same place, too
        width = strip.clientWidth;
        if (hold.page === null) { hold.hold(pageNumRef.current, performance.now()); scrolledToRef.current = null; }
      }
      if (hold.page === null) return;
      hold.moved(performance.now());
      const el = strip.querySelector(`[data-page="${hold.page}"]`);
      if (el) putPage(el, false);
    });
    grown.observe(strip);
    const hands = ["wheel", "touchmove", "pointerdown", "keydown"] as const;
    document.addEventListener("scroll", onScroll, { capture: true, passive: true });
    for (const h of hands) window.addEventListener(h, byHand, { capture: true, passive: true });
    return () => {
      if (frame) cancelAnimationFrame(frame);
      grown.disconnect();
      document.removeEventListener("scroll", onScroll, { capture: true });
      for (const h of hands) window.removeEventListener(h, byHand, { capture: true });
      hold.release();
    };
  }, [vertical]);

  // Keep spreads aligned when switching into double mode.
  const pairFromRef = useRef<number | null>(null);
  useEffect(() => {
    const to = alignPage(pageNum, totalPages, mode, pairFromRef.current);
    pairFromRef.current = to.from;
    if (to.page !== pageNum) setPageNum(to.page);
  }, [mode, totalPages]); // eslint-disable-line react-hooks/exhaustive-deps -- only when the view changes, not at every page

  // Exact-position autosave (client_ts lets the server reject stale writes
  // from another tab or device).
  // Written at most every 0.8 s, one after the other, and at once when the
  // window is closed or the reader is left.
  const saverRef = useRef<PlaceSaver<Position> | null>(null);
  useEffect(() => {
    const saver = new PlaceSaver<Position>((pos, leaving) => savePosition(mangaId, pos, leaving), 800);
    saverRef.current = saver;
    return flushOnLeave(() => saver.flush());
  }, [mangaId]);
  keepPlaceRef.current = () => {
    if (!manga || !restoredRef.current || pageNum < 1 || !rules.autosave) return;
    saveLastSession({ manga_id: mangaId, title: manga.title, mode: "reader", page: pageNum });
    const heard = heardRef.current, at = pageAtRef.current;
    saverRef.current?.save({
      page: pageNum,
      chapter_id: chapterId || null,
      reader_mode: mode,
      direction: directionPending && !directionChosenRef.current ? undefined : direction,
      zoom,
      ...(heard && (heard.page === pageNum || (mode === "double" && heard.page === pageNum + 1)) ? { text_page: heard.page, text_offset: heard.offset, text_check: heard.check } : {}),
      ...(mode === "vertical" && at?.page === pageNum ? { page_at: at.at } : {}),
      client_ts: Date.now(),
    }, true);
  };
  useEffect(() => { keepPlaceRef.current(); }, [mangaId, chapterId, pageNum, direction, directionPending, mode, zoom, manga, rules.autosave]);

  // Reading-time heartbeat (only while the tab is visible).
  // The first counted interval of each opening starts a new reading session.
  useEffect(() => {
    let first = true;
    const t = setInterval(() => {
      if (document.visibilityState !== "visible") return;
      void addReadingTime(mangaId, 30, false, first).catch(() => undefined);
      first = false;
    }, 30000);
    return () => clearInterval(t);
  }, [mangaId]);

  // Keyboard navigation (RTL-aware arrows).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      const tag = el?.tagName;
      if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || el?.isContentEditable) return;
      if (lockedRef.current) {
        // Locked: keys do nothing except the deliberate unlock (L). Esc is
        // left to the browser, which exits fullscreen (and so unlocks).
        const r = lockedKeyResult(e.key);
        if (r === "unlock") { e.preventDefault(); setLocked(false); }
        else if (r === "ignore" && /^(Arrow|Page|Home|End| $)/.test(e.key)) e.preventDefault();
        return;
      }
      if (document.fullscreenElement) showControls();
      if (!rules.keys && e.key !== "Escape") return;
      if (document.fullscreenElement && (e.key === "l" || e.key === "L")) { e.preventDefault(); setLocked(true); return; }
      if (document.fullscreenElement && (e.key === " " || e.key === "k" || e.key === "K")) { e.preventDefault(); toggleNarration(); return; }
      const action = keyAction(e.key, direction);
      if (action) {
        e.preventDefault();
        if (action === "next") nextPage();
        else prevPage();
        return;
      }
      if (e.key === "f" || e.key === "F") { e.preventDefault(); toggleFullscreen(); }
      else if (e.key === "Escape") { setSelecting(false); setRegion(null); }
      else if (e.key === "1") setMode("single");
      else if (e.key === "2") setMode("double");
      else if (e.key === "3") setMode("vertical");
      else if (e.key === "0") setZoom(1);
      else if (e.key === "b" || e.key === "B") void bookmarkPage();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [direction, nextPage, prevPage, toggleFullscreen, setLocked, showControls, toggleNarration, rules.keys]);

  const bookmarkedPages = useMemo(() => new Set((userData?.bookmarks ?? []).map((b) => b.page)), [userData]);

  const bookmarkPage = async () => {
    try {
      await addBookmark(mangaId, { page: pageNum, kind: "page" });
      toast({ type: "success", title: `Bookmarked page ${pageNum}` });
      void refreshUserData();
    } catch (e) {
      toast({ type: "error", title: "Bookmark failed", message: String(e) });
    }
  };

  const onRegion = (r: Region) => {
    setRegion(r);
    setRegionResult(null);
  };

  const narrateSelected = async () => {
    if (!region) return;
    setRegionBusy(true);
    setRegionResult(null);
    timeline("play_click", itemFor("reader", mangaId, pageNum));
    try {
      const res = await narrateRegion(mangaId, pageNum, region, lang, direction);
      if (res.ok && res.narration) {
        setRegionResult({ text: res.narration, source: res.source, note: res.source !== "ai" && res.error_code && typeof res.note === "string" ? res.note : undefined, warnings: mergeWarnings(res.warnings as unknown[] | undefined) });
        expectVoice(itemFor("reader", mangaId, pageNum));
        void speak(res.narration);
      } else {
        setRegionResult({ error: res.error || "Nothing readable was found in that area." });
      }
    } catch (e) {
      setRegionResult({ error: String(e instanceof Error ? e.message : e) });
    } finally {
      setRegionBusy(false);
    }
  };

  const saveRegionAs = async (kind: "bookmark" | "highlight") => {
    if (!region) return;
    try {
      if (kind === "bookmark") await addBookmark(mangaId, { page: pageNum, region, kind: "selection", label: "Selected area" });
      else await addHighlight(mangaId, { page: pageNum, region, color: "yellow", text: regionResult && "text" in regionResult ? regionResult.text.slice(0, 500) : "" });
      toast({ type: "success", title: kind === "bookmark" ? "Area bookmarked" : "Area highlighted" });
      void refreshUserData();
    } catch (e) {
      toast({ type: "error", title: "Could not save", message: String(e) });
    }
  };

  const closeSelection = () => {
    setRegion(null);
    setRegionResult(null);
    setSelecting(false);
  };

  // Build a display page for any 1-based number. If the chapter page list is
  // shorter than the document (stale cache/metadata), we still request the real
  // image instead of rendering an empty slice (a blank canvas).
  const pageAt = (n: number): Page | null => {
    if (n < 1 || n > totalPages) return null;
    const found = pages[n - 1];
    if (found) return found;
    return {
      page_id: `p-${mangaId}-${n}`,
      chapter_id: chapterId || `ch-${mangaId.slice(0, 8)}`,
      manga_id: mangaId,
      page_number: n,
      absolute_page: n,
      image_url: absoluteApiUrl(`/api/library/${mangaId}/pages/${n}/image`),
      width: null,
      height: null,
      file_size_bytes: 0,
      format: "jpg",
      has_extractable_text: false,
      ocr_cached: false,
      translation_cached: false,
      created_at: null,
    };
  };

  if (loading) {
    return <PanelLoader label="Opening the book…" className="h-[70vh]" />;
  }
  if (error || !manga || pages.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center text-center p-10">
        <EmptyState title={error || "No pages available"} description={error === PLACE_UNREADABLE ? "Nothing was changed: your place is still saved. Try again in a moment." : "This manga has no readable pages or could not be loaded."} action={{ label: "Back to Library", onClick: () => navigate("/library") }} />
        {error && <button onClick={() => void load()} className="mv-btn mv-btn-ghost mb-2">Try again</button>}
        <button onClick={onImport} className="mv-btn mv-btn-ghost">Import Manga</button>
      </div>
    );
  }

  const displayPages = mode === "vertical"
    ? (totalPages > pages.length
        ? Array.from({ length: totalPages }, (_, i) => pageAt(i + 1)).filter((p): p is Page => p !== null)
        : pages)
    : mode === "double"
    ? (direction === "rtl"
        ? [pageAt(pageNum), pageAt(pageNum + 1)].filter((p): p is Page => p !== null).reverse()
        : [pageAt(pageNum), pageAt(pageNum + 1)].filter((p): p is Page => p !== null))
    : [pageAt(pageNum)].filter((p): p is Page => p !== null);

  const lastShown = mode === "double" ? Math.min(pageNum + 1, totalPages) : pageNum;

  return (
    <div className={`relative flex flex-col ${isFs ? "h-screen bg-black" : "h-full min-h-screen overflow-clip rounded-xl border border-[var(--mv-line)] bg-ink-900"}`} ref={containerRef}
      onPointerMove={(e) => { if (isFs && !lockedRef.current && e.pointerType === "mouse") showControls(); }}>
      {/* Toolbar (in fullscreen the overlay controls replace it) */}
      {!isFs && <div className="sticky top-0 z-20 flex flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-[var(--mv-line)] bg-ink-900 px-2 py-1.5 sm:px-3">
        <div className="flex min-w-0 items-center gap-1">
          <Link to="/library" className="mv-icon-btn shrink-0" aria-label="Back to the library" title="Library"><Icon name="back" /></Link>
          <span className="mv-display max-w-[60vw] truncate text-lg text-white sm:max-w-[16rem]" title={manga.title}>{manga.title}</span>
        </div>
        <div className="flex flex-wrap items-center gap-1.5">
          <div className="mv-seg" role="group" aria-label="Page layout">
            <button onClick={() => setMode("single")} id="mode-single" aria-pressed={mode === "single"} aria-label="Single page" title="Single page (1)">1</button>
            <button onClick={() => setMode("double")} id="mode-double" aria-pressed={mode === "double"} aria-label="Double page" className="max-sm:hidden" title="Double page (2)">2</button>
            <button onClick={() => setMode("vertical")} id="mode-vertical" aria-pressed={mode === "vertical"} aria-label="Vertical scroll" title="Vertical scroll (3)">∞</button>
          </div>
          <button onClick={() => { directionChosenRef.current = true; setDirection(direction === "ltr" ? "rtl" : "ltr"); }} data-testid="reader-direction"
            className="mv-icon-btn border border-[var(--mv-line)] px-2.5 text-xs font-semibold" title="Reading direction (arrow keys and swipe follow it)">
            {direction === "rtl" ? "RTL" : "LTR"}
          </button>
          {directionPending && !directionChosenRef.current && (
            <span className="text-xs text-ink-400" role="status" data-testid="direction-pending">checking reading direction…</span>
          )}
          <div className="mv-seg" role="group" aria-label="Page size">
            <button onClick={() => setZoom(Math.max(0.4, +(zoom - 0.2).toFixed(2)))} disabled={zoom <= 0.4} aria-label="Zoom out" title="Smaller">−</button>
            <button onClick={() => setZoom(1)} className="tabular-nums" title="Reset zoom (0)">{Math.round(zoom * 100)}%</button>
            <button onClick={() => setZoom(Math.min(4, +(zoom + 0.2).toFixed(2)))} disabled={zoom >= 4} aria-label="Zoom in" title="Larger">+</button>
          </div>
          <button onClick={toggleFullscreen} className="mv-icon-btn" title="Fullscreen (F)" aria-label="Fullscreen"><Icon name="expand" /></button>
        </div>
        <div className="flex flex-wrap items-center gap-0.5">
          <button
            onClick={() => { if (mode !== "single") setMode("single"); setSelecting((s) => !s); setRegion(null); setRegionResult(null); }}
            aria-pressed={selecting}
            className="mv-icon-btn gap-1.5 px-2.5 text-sm"
            title="Drag over part of the page to narrate, bookmark or highlight it"
          >
            <Icon name="select" className="h-4.5 w-4.5" /> Select area
          </button>
          <button onClick={() => void bookmarkPage()} className={`mv-icon-btn ${bookmarkedPages.has(pageNum) ? "text-kin-300" : ""}`} title="Bookmark this page (B)" aria-label="Bookmark this page"><Icon name="bookmark" filled={bookmarkedPages.has(pageNum)} /></button>
          <button onClick={() => setShowTools((s) => !s)} aria-pressed={showTools} className="mv-icon-btn" title="Bookmarks, notes and highlights" aria-label="Bookmarks, notes and highlights"><Icon name="note" /></button>
          <button onClick={() => setShowThumbnails((s) => !s)} aria-pressed={showThumbnails} className="mv-icon-btn" title="Page thumbnails" aria-label="Page thumbnails"><Icon name="pages" /></button>
          <button onClick={() => navigate(`/story/${mangaId}`)} className="mv-btn mv-btn-primary mv-btn-sm ml-1.5" title="AI Story Mode — narrated, page-by-page storytelling"><Icon name="headphones" className="h-4.5 w-4.5" /> Story</button>
        </div>
      </div>}

      {!isFs && <GeminiQuotaWarning className="mx-3" refreshKey={narrating} />}
      {!isFs && restoredProblem && (
        <div role="alert" data-testid="reader-problem" className="mv-note mv-note-warn mx-3 mt-2 flex flex-wrap items-center gap-2">
          <span className="flex-1">{restoredProblem}</span>
          <button onClick={() => { clearProblem(`reader:${mangaId}`); setRestoredProblem(null); }} className="min-h-9 rounded border border-kin-500/40 px-3">Dismiss</button>
        </div>
      )}
      {directionOffer && directionOffer !== direction && !isFs && localStorage.getItem(keptDirection) !== direction && (
        <div className="mv-note mv-note-warn mx-3 mt-2 text-sm" role="status" data-testid="direction-offer">
          The pages of this comic look {directionOffer === "rtl" ? "right-to-left (manga)" : "left-to-right"}, and it is read {direction === "rtl" ? "right to left" : "left to right"} now.
          Pages already read or narrated keep their order until you re-run OCR.
          <span className="mt-2 flex flex-wrap gap-2">
            <button className="mv-btn mv-btn-primary mv-btn-sm" data-testid="direction-offer-take"
              onClick={() => { directionChosenRef.current = true; setDirection(directionOffer); setDirectionOffer(null); }}>
              Read {directionOffer === "rtl" ? "right to left" : "left to right"}
            </button>
            <button className="mv-btn mv-btn-ghost mv-btn-sm" data-testid="direction-offer-keep"
              onClick={() => { localStorage.setItem(keptDirection, direction); setDirectionOffer(null); }}>Keep as it is</button>
          </span>
        </div>
      )}
      {resumePrompt && !isFs && (
        <div className="mv-note mx-3 mt-2 border-[var(--mv-line-strong)] border-l-shu-500 bg-ink-800 text-ink-200">
          Restored your place at page {resumePrompt.page}.
          <button onClick={() => { goToPage(1); setResumePrompt(null); }} className="ml-3 text-sm text-shu-300 underline">Start from page 1</button>
          <button onClick={() => setResumePrompt(null)} className="ml-2 text-sm text-ink-400">Dismiss</button>
        </div>
      )}

      {selecting && (
        <div className="mv-note mx-3 mt-2 border-[var(--mv-line-strong)] border-l-shu-500 bg-ink-800 text-ink-200">
          {region ? (
            <div className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center gap-2">
                <button disabled={regionBusy} onClick={() => void narrateSelected()} className="mv-btn mv-btn-primary mv-btn-sm">
                  {regionBusy ? "Reading…" : "Narrate area"}
                </button>
                <button disabled={regionBusy} data-testid="region-meaning" title="Reads the words in this area on this computer, then asks Gemini what they mean (text only)" className="mv-btn mv-btn-ghost mv-btn-sm"
                  onClick={() => { const r = region; setRegionWords({ text: "", error: "Reading the words in this area…" });
                    areaText(mangaId, pageNum, r).then(setRegionWords, (e) => setRegionWords({ text: "", error: e instanceof Error ? e.message : String(e) })); }}>Meaning</button>
                <button onClick={() => void saveRegionAs("bookmark")} className="mv-btn mv-btn-ghost mv-btn-sm">Bookmark</button>
                <button onClick={() => void saveRegionAs("highlight")} className="mv-btn mv-btn-ghost mv-btn-sm">Highlight</button>
                <button onClick={() => { stopSpeech(); setRegion(null); setRegionResult(null); }} className="min-h-10 rounded px-3 text-ink-300">Reselect</button>
                <button onClick={() => { stopSpeech(); closeSelection(); }} className="min-h-10 rounded px-3 text-ink-300">Done</button>
              </div>
              {regionWords && (regionWords.text
                ? <MeaningCard text={regionWords.text} context="" lang={lang} />
                : <p className="text-xs text-kin-300" role="status" data-testid="region-words">{regionWords.error}</p>)}
              <NarrationStage item={regionBusy ? itemFor("reader", mangaId, pageNum) : null} what="Selected area" />
              {regionResult && "text" in regionResult && (
                <p className="text-xs text-ink-200">
                  <span className="mr-1 rounded bg-ink-800 px-1.5 py-0.5 text-[10px] uppercase text-ink-400">
                    {regionResult.source === "ai" ? "AI (from this area only)" : "Text found in this area"}
                  </span>
                  {regionResult.text}
                </p>
              )}
              {regionResult && "text" in regionResult && regionResult.note && (
                <p className="text-xs text-kin-300" role="status" data-testid="region-note">{regionResult.note}</p>
              )}
              {regionResult && "text" in regionResult && <NarrationWarnings warnings={regionResult.warnings ?? []} testId="region-warnings" />}
              {regionResult && "error" in regionResult && <p className="text-xs text-kin-300">{regionResult.error}</p>}
            </div>
          ) : (
            <span>Drag a box over a panel, bubble or paragraph. Esc to cancel.</span>
          )}
        </div>
      )}

      {/* Reader body (swipe to turn pages unless selecting) */}
      <div
        className={`flex-1 ${isFs ? "overflow-auto bg-black p-0" : "overflow-x-auto bg-[#08070d] p-2 sm:p-4"}`}
        onPointerDown={(e) => { tapRef.current = { x: e.clientX, y: e.clientY }; }}
        onPointerUp={(e) => {
          // Fullscreen: a tap shows the controls, or hides them when shown.
          const s0 = tapRef.current;
          tapRef.current = null;
          if (!isFs || selecting || lockedRef.current || !s0 || !isTap(e.clientX - s0.x, e.clientY - s0.y)) return;
          // Touch: a tap toggles them. Mouse: moving already shows them, so a
          // click only shows (it never hides what the move just revealed).
          if (controlsVisible && e.pointerType !== "mouse") setControlsVisible(false); else showControls();
        }}
        onTouchStart={(e) => {
          if (selecting || mode === "vertical" || e.touches.length !== 1) return;
          touchRef.current = { x: e.touches[0].clientX, y: e.touches[0].clientY };
        }}
        onTouchEnd={(e) => {
          const s = touchRef.current;
          touchRef.current = null;
          if (!s || zoom > 1.05) return; // when zoomed in, a swipe pans instead
          const t = e.changedTouches[0];
          const action = swipeAction(t.clientX - s.x, t.clientY - s.y, direction);
          if (action === "next") nextPage();
          else if (action === "prev") prevPage();
        }}
      >
        {mode === "vertical" ? (
          <div ref={stripRef} className="flex flex-col items-center gap-4">
            {displayPages.map((p) => (
              <VerticalPage key={p.page_id} page={p} absolutePage={p.absolute_page} total={totalPages} zoom={zoom} fs={isFs} ratio={ratioRef} />
            ))}
          </div>
        ) : mode === "double" ? (
          <div className={`flex gap-2 sm:gap-4 justify-center items-start ${isFs ? "min-h-full" : "min-h-[70vh]"}`}>
            {displayPages.map((p) => (
              <DoublePageItem key={p.page_id} page={p} absolutePage={p.absolute_page} total={totalPages} zoom={zoom} fs={isFs} />
            ))}
          </div>
        ) : (
          <div className={`flex flex-col items-center justify-center gap-4 ${isFs ? "min-h-full" : "min-h-[70vh]"}`}>
            {displayPages.map((p) => (
              <SinglePage key={p.page_id} page={p} absolutePage={p.absolute_page} total={totalPages} zoom={zoom} fs={isFs} fit={rules.fit}>
                {selecting && !region && <RegionSelector onSelect={onRegion} />}
                {selecting && region && (
                  <div
                    className="pointer-events-none absolute z-10 border-2 border-shu-400 bg-shu-400/20"
                    style={{ left: `${region.x * 100}%`, top: `${region.y * 100}%`, width: `${region.w * 100}%`, height: `${region.h * 100}%` }}
                  />
                )}
              </SinglePage>
            ))}
          </div>
        )}
      </div>

      {isFs && (
        <FullscreenControls
          visible={controlsVisible}
          locked={locked}
          title={manga.title}
          page={pageNum}
          lastShown={lastShown}
          total={totalPages}
          direction={direction}
          mode={mode}
          zoom={zoom}
          narrating={narrating}
          narrationState={hold.held ? "paused" : narrating && narrationState !== "playing" && narrationState !== "paused" ? "loading" : narrationState}
          sleepTimer={sleep}
          narrationNote={sleep.fired ? "The sleep timer stopped narration. Your page is saved; press Narrate to go on." : narrationNote}
          onReadOwnText={ownTextAt !== null && ownTextAt === stoppedAt && !narrating ? readOwnText : null}
          onContinuePast={stoppedAt !== null && !narrating && stoppedAt < totalPages ? () => continueFrom(stoppedAt + 1) : null}
          lang={lang}
          barsRef={barsRef}
          onPointerInside={(inside) => { pointerOnControlsRef.current = inside; showControls(); }}
          onExit={() => { void document.exitFullscreen().catch(() => undefined); }}
          onLock={() => setLocked(true)}
          onUnlock={() => setLocked(false)}
          onPrev={() => { showControls(); prevPage(); }}
          onNext={() => { showControls(); nextPage(); }}
          onSeek={(n) => { showControls(); goToPage(n); }}
          onPlayPause={() => { showControls(); toggleNarration(); }}
          onStop={() => { showControls(); stopNarration(); setNarrationNote(null); clearProblem(`reader:${mangaId}`); }}
          onLang={(l) => { showControls(); stopNarration(); setLang(l); }}
          onMode={(m) => { showControls(); setMode(m); }}
          onZoom={(z) => { showControls(); setZoom(z); }}
        />
      )}

      {showThumbnails && !isFs && (
        <ThumbnailStrip mangaId={mangaId} total={totalPages} current={pageNum} bookmarked={bookmarkedPages} direction={direction} onPick={goToPage} />
      )}

      {/* Bottom nav */}
      {!isFs && <div className="sticky bottom-0 z-20 border-t border-[var(--mv-line)] bg-ink-900 max-md:bottom-[calc(3.5rem+env(safe-area-inset-bottom))]">
        <div className="mv-bar rounded-none" dir={direction} aria-hidden="true"><span style={{ width: `${(lastShown / totalPages) * 100}%` }} /></div>
        <div className="flex items-center justify-between gap-2 px-2 py-2 sm:px-3" dir={direction}>
          <button onClick={prevPage} id="reader-prev" disabled={pageNum <= 1} className="mv-btn mv-btn-ghost px-4">
            {direction === "rtl" ? "Prev ▶" : "◀ Prev"}
          </button>
          <div className="flex flex-wrap items-center justify-center gap-x-3 gap-y-1" dir="ltr">
            <span className="flex items-center gap-2">
              <input type="number" id="reader-page-input" aria-label="Page number" min={1} max={totalPages} value={pageNum} onChange={(e) => goToPage(Number(e.target.value) || 1)} className="mv-input min-h-10 w-18 px-2 text-center tabular-nums" />
              <span className="text-sm tabular-nums text-ink-400">
                {lastShown !== pageNum ? `–${lastShown} ` : ""}/ {totalPages} · {Math.round((lastShown / totalPages) * 100)}%
              </span>
            </span>
            <span className="flex items-center gap-1 text-xs max-sm:hidden">
              <button onClick={() => window.dispatchEvent(new CustomEvent("run-ocr", { detail: { mangaId, pageNumber: pageNum } }))} className="min-h-9 rounded px-2 text-ink-400 hover:text-white">OCR this page</button>
              <button onClick={() => navigate(`/ocr/${mangaId}/${pageNum}`)} className="min-h-9 rounded px-2 text-ink-400 hover:text-white">Correction</button>
            </span>
          </div>
          <button onClick={nextPage} id="reader-next" disabled={lastShown >= totalPages} className="mv-btn mv-btn-ghost px-4">
            {direction === "rtl" ? "◀ Next" : "Next ▶"}
          </button>
        </div>
        <div className="flex justify-center gap-2 pb-1 text-xs sm:hidden">
          <button onClick={() => window.dispatchEvent(new CustomEvent("run-ocr", { detail: { mangaId, pageNumber: pageNum } }))} className="min-h-9 rounded px-3 text-ink-400">OCR this page</button>
          <button onClick={() => navigate(`/ocr/${mangaId}/${pageNum}`)} className="min-h-9 rounded px-3 text-ink-400">Correction</button>
        </div>
      </div>}

      {showTools && (
        <ReaderToolsPanel
          data={userData}
          page={pageNum}
          onJump={(p) => { goToPage(p); }}
          onAddBookmark={() => void bookmarkPage()}
          onAddNote={async (text) => {
            try {
              await addNote(mangaId, { page: pageNum, text });
              await refreshUserData();
            } catch (e) {
              toast({ type: "error", title: "Note not saved", message: String(e) });
            }
          }}
          onEditNote={async (id, text) => {
            try {
              await updateNote(mangaId, id, text);
              await refreshUserData();
            } catch (e) {
              toast({ type: "error", title: "Note not changed", message: String(e) });
              throw e;
            }
          }}
          onDelete={async (collection, id) => {
            try {
              await deleteUserItem(mangaId, collection, id);
              await refreshUserData();
            } catch (e) {
              toast({ type: "error", title: "Delete failed", message: String(e) });
            }
          }}
          onSetCover={async () => {
            try {
              await setCoverFromPage(mangaId, pageNum);
              toast({ type: "success", title: "Cover updated", message: `Page ${pageNum} is now the cover.` });
            } catch (e) {
              toast({ type: "error", title: "Cover not changed", message: String(e) });
            }
          }}
          onClose={() => setShowTools(false)}
        />
      )}
    </div>
  );
}

// Shared page image: always renders the real backend URL (absolute) and shows
// the exact failing URL plus the backend's HTTP error when a page cannot load.
function PageImage({
  page,
  alt,
  imgClassName,
  containerClassName,
  children,
  ratio,
}: {
  page: Page;
  alt: string;
  imgClassName: string;
  containerClassName: string;
  children?: ReactNode;
  /** Vertical strip: room kept until the picture is there. Without it all pages
   *  had no height, so all of them were "in view" and loaded at once. */
  ratio?: RefObject<string>;
}) {
  const [loaded, setLoaded] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);

  useEffect(() => {
    setLoaded(false);
    setErr(null);
    // A cached image can finish loading before React attaches onLoad, in which
    // case the event never fires. Check the DOM node directly so a real page is
    // never left invisible.
    const img = imgRef.current;
    if (img && img.complete && img.naturalWidth > 0) setLoaded(true);
  }, [page.image_url]);

  const handleError = async () => {
    const fallback = `Failed to load page ${page.page_number}: ${page.image_url}`;
    setErr(fallback);
    try {
      const resp = await fetch(page.image_url);
      let detail = `${resp.status} ${resp.statusText}`;
      try {
        const body = await resp.json();
        if (body && typeof body.detail === "string") detail = body.detail;
      } catch {
        /* not JSON - keep the status line */
      }
      setErr(`Failed to load page ${page.page_number} (HTTP ${resp.status}): ${detail}`);
    } catch {
      /* network/CORS failure: the URL-only message above stays */
    }
  };

  return (
    <div className={containerClassName} style={ratio && !loaded ? { aspectRatio: ratio.current } : undefined}>
      <img
        ref={imgRef}
        src={page.image_url}
        alt={alt}
        className={`${imgClassName} transition-opacity duration-300 ${loaded ? "opacity-100" : "opacity-0"}`}
        loading="lazy"
        decoding="async"
        draggable={false}
        onLoad={(e) => {
          const { naturalWidth: w, naturalHeight: h } = e.currentTarget;
          if (ratio && w && h) ratio.current = `${w} / ${h}`;
          setLoaded(true);
        }}
        onError={handleError}
      />
      {Children.toArray(children).length > 0 && <OverPicture img={imgRef}>{children}</OverPicture>}
      {!loaded && !err && (
        <div className="absolute inset-0 flex items-center justify-center text-ink-500 text-sm">
          <PanelLoader label={`Loading page ${page.page_number}…`} />
        </div>
      )}
      {err && (
        <div className="absolute inset-0 flex items-center justify-center bg-black/70 text-red-300 text-sm p-4 text-center">
          {err}
        </div>
      )}
    </div>
  );
}

/** Exactly over the picture. The frame around a narrow page is wider than the
 *  page, so an area measured on the frame was cut out at another place. */
function OverPicture({ img, children }: { img: RefObject<HTMLImageElement | null>; children: ReactNode }) {
  const [box, setBox] = useState<{ left: number; top: number; width: number; height: number } | null>(null);
  useLayoutEffect(() => {
    const el = img.current;
    if (!el) return;
    const measure = () => setBox({ left: el.offsetLeft, top: el.offsetTop, width: el.offsetWidth, height: el.offsetHeight });
    measure();
    const seen = new ResizeObserver(measure);
    seen.observe(el);
    if (el.parentElement) seen.observe(el.parentElement);
    return () => seen.disconnect();
  }, [img]);
  return box && <div className="absolute" style={box}>{children}</div>;
}

const VerticalPage = memo(function VerticalPage({ page, absolutePage, total, zoom, fs, ratio }: { page: Page; absolutePage: number; total: number; zoom: number; fs?: boolean; ratio: RefObject<string> }) {
  return (
    <div data-page={page.page_number} className={`flex w-full max-w-full flex-col items-center gap-2 ${fs ? "" : "scroll-mt-28 sm:scroll-mt-16"}`} style={{ zoom }}>
      <PageImage
        page={page}
        alt={`Page ${absolutePage}`}
        imgClassName="w-full h-auto object-contain"
        containerClassName="relative w-full max-w-[900px] overflow-hidden rounded-sm bg-ink-900"
        ratio={ratio}
      />
      {!fs && <div className="text-xs text-ink-500">{absolutePage} / {total}</div>}
    </div>
  );
});

function DoublePageItem({ page, absolutePage, total, zoom, fs }: { page: Page; absolutePage: number; total: number; zoom: number; fs?: boolean }) {
  return (
    <div className="flex min-w-0 flex-1 flex-col items-center gap-2" style={{ zoom }}>
      <PageImage
        page={page}
        alt={`Page ${absolutePage}`}
        imgClassName={fs ? "w-full max-h-screen h-auto object-contain" : "w-full max-w-[450px] h-auto object-contain"}
        containerClassName="relative overflow-hidden rounded-sm bg-ink-900 shadow-cover"
      />
      {!fs && <div className="text-xs text-ink-500">{absolutePage} / {total}</div>}
    </div>
  );
}

function SinglePage({ page, absolutePage, total, zoom, fs, fit, children }: { page: Page; absolutePage: number; total: number; zoom: number; fs?: boolean; fit: boolean; children?: ReactNode }) {
  return (
    <div className="flex max-w-full flex-col items-center gap-2" style={{ zoom }}>
      <PageImage
        page={page}
        alt={`Page ${absolutePage}`}
        imgClassName={fs ? "block max-w-full max-h-screen object-contain" : `block max-w-full sm:max-w-[900px] object-contain ${fit ? "max-h-[80vh]" : ""}`}
        containerClassName="relative flex min-w-0 items-center justify-center overflow-hidden rounded-sm bg-ink-900 shadow-cover sm:min-w-[400px]"
      >
        {children}
      </PageImage>
      {!fs && <div className="text-xs text-ink-500">{absolutePage} / {total}</div>}
    </div>
  );
}
