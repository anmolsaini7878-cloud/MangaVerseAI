// Story context — page-synchronized narration state for Immersive Story Mode.
//
// Narration segments are derived from actual OCR/extracted text only.
// When an LLM/VLM provider is configured, AI-generated story segments
// augment the OCR-based segments. Nothing is ever fabricated.
//
// Auto mode advances pages when narration completes; Manual mode lets the
// user control page turns.
//
// Story mode features honest unavailable state: when no LLM provider is
// configured, features clearly report unavailable with no fabricated content.
//
// TTS: Browser SpeechSynthesis is the only implemented narration engine and is
// used by default. External engines (Edge TTS, pyttsx3) are not bundled with
// this app.

import { clearProblem, loadProblem, saveProblem } from "../lib/activeProblem";
import { isRead } from "../lib/narrationFlow";
import { goOnAt, textCheck } from "../lib/heard";
import { flushOnLeave, PlaceSaver } from "../lib/placeSaver";
import { NO_TEXT_PAGE_DWELL_MS, pageTexts, type PageText, type PageTexts } from "../lib/pageText";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  ReactNode,
} from "react";
import { useNarration, type UpcomingText } from "../contexts/NarrationContext";
import {
  listStorySegments,
  generateStorySegments,
  saveStoryProgress,
  type StoryProgress,
  getStoryProgress,
  getStoryPageText,
  StorySegment,
} from "../services/storyApi";
import { getAiStoryStatus, aiRebuildStoryMemory } from "../services/storyApi";
import { getManga, getSystemCapacity } from "../services/apiClient";
import {
  cancelWaitingGemini,
  newSessionId,
  generateAiNarration as generateAiNarrationApi,
  getAiNarration,
  AiNarrationSegment,
} from "../services/storyApi";
import {
  ttsService,
  TtsEngine,
  TtsProviderConfig,
  DEFAULT_TTS_CONFIG,
  BrowserTtsProvider,
} from "../services/ttsService";
import { useToast } from "../components/ui/Toast";
import { now, recordAiPageReady } from "../narration/metrics";
import { createPageRegenerator } from "../lib/pageRegenerator";
import { nextAiPageToPrepare } from "../lib/aiPrefetch";
import { besideLane, STARVED_S } from "../lib/prepareLoop";
import { aheadNow, PAGES_PER_STEP, PICTURE_GROUP, readySeconds } from "../lib/prepareAhead";
import { placeToResume } from "../lib/storyPlace";
import { itemFor, timeline } from "../lib/narrationTimeline";
import { readPlace } from "../lib/savedPlace";
import { askWithRecovery, maxTries, MAX_AUTO_WAIT_S, MAX_WAITED_PAUSE_S, heldWaitIn, joinedAheadHint, nextTryIn, recoveryKind, waitWhile, type AskPriority, type RecoveryWait } from "../lib/geminiRecovery";
import { getUserData, setStoryPrefs, type StoryStyle } from "../services/v2Api";

interface StoryContextValue {
  mangaId: string;
  chapterId: string | null;
  mode: "manual" | "auto";
  segments: StorySegment[];
  currentSegment: StorySegment | null;
  currentPage: number;
  totalPages: number;
  isPlaying: boolean;
  isPaused: boolean;
  isCompleted: boolean;
  hasText: boolean;
  error: string | null;
  loading: boolean;
  narrationSource: "ocr" | "ai";
  /** Chosen storytelling style (used for the next AI narration). */
  style: StoryStyle;
  setStyle: (s: StoryStyle) => Promise<void>;
  isGeneratingNarration: boolean;
  generateAiNarration: (force?: boolean) => Promise<void>;
  /** Page the AI story is preparing in the background right now (or null). */
  preparingPage: number | null;
  /** Narration finished a page whose successor is still being prepared. */
  waitingForNextPage: boolean;
  /** A temporary Gemini problem being waited out (asked again by itself). */
  recovery: RecoveryWait | null;
  /** The listener paused or stopped while nothing was playing yet. */
  halt: "paused" | "stopped" | null;
  /** The page it was halted on is ready to be read. */
  haltedPageReady: boolean;
  /** One request now instead of at the end of the pause. */
  askNow: () => void;
  /** The listener's own choice at a page without AI narration: read its
   *  recognised text, here and wherever AI narration is missing in this reading. */
  readOwnText: () => void;
  cancelStart: () => void;
  /** Silence without ending the wait for a page (a page without text is shown). */
  hushAudio: () => Promise<void>;
  /** Why background preparation stopped (null while healthy). */
  aiPrepareError: string | null;
  /** AI preparation stopped for a reason every page shares (quota, key, long outage), until Retry. */
  aiStopped: boolean;
  geminiProblemOver: () => void;
  /** Regenerate the AI narration of the page on screen only (one Gemini request). */
  regenerateCurrentPage: () => Promise<void>;
  /** Page whose narration is being regenerated, or null. */
  regeneratingPage: number | null;
  aiStatus: {
    available: boolean;
    name: string;
    description: string;
    providerType: string;
    notes: string[];
  };
  ttsStatus: {
    available: boolean;
    engine: TtsEngine;
    voices: { name: string; lang: string }[];
    currentVoice: string | null;
  };
  setMode: (mode: "manual" | "auto") => void;
  /** Speak a page; read to its end in Auto mode, the next page follows. */
  read: (seg: StorySegment, byItself?: boolean) => Promise<void>;
  /** Pages read to their end since the story was opened. */
  pagesRead: number;
  /** Start screen: read the pages' own text (recognised on this PC), without AI. */
  startOwnText: () => Promise<void>;
  startingOwnText: boolean;
  /** Was any text recognised on the pages, in whatever language? */
  anyPageText: () => boolean;
  advance: () => Promise<void>;
  sync: (pageNumber: number) => void;
  doPause: () => void;
  /** Between two pages of continuous reading: the next page's voice has not begun yet. */
  turning: boolean;
  doResume: () => void;
  doStop: () => Promise<void>;
  replay: () => Promise<void>;
  rebuildMemory: () => Promise<void>;
  refreshAiStatus: () => Promise<void>;
  setTtsEngine: (engine: TtsEngine, config: TtsProviderConfig) => void;
  setVoice: (voiceName: string) => void;
}

const StoryContext = createContext<StoryContextValue | null>(null);

/** How many pages the AI story prepares ahead of the page being narrated.
 *  Small on purpose: each page is one free-tier Gemini request. */
export const AI_PREFETCH_PAGES = 3;

/** Pages in the story: the book's pages with text, not only the AI pages that
 *  happen to be saved already (a partly prepared AI story must not "end" at
 *  its last saved page). */
function storyPageCount(shown: StorySegment[], ocr: StorySegment[]): number {
  const pages = [...shown, ...ocr].map((s) => s.page_number);
  return pages.length ? Math.max(...pages) : 0;
}

/** An AI story can narrate every page of the book (it reads the page image),
 *  so it is as long as the book, not only its pages that already have text. */
async function bookPageCount(mangaId: string): Promise<number> {
  try {
    return (await getManga(mangaId)).total_pages ?? 0;
  } catch {
    return 0;
  }
}

/** A page with no AI narration and no OCR text: it can still be shown and
 *  navigated (the page says there is no text to narrate); nothing is invented. */
const STORY_MODE_KEY = "mv-story-mode";
function storedStoryMode(): "manual" | "auto" {
  try {
    return localStorage.getItem(STORY_MODE_KEY) === "manual" ? "manual" : "auto";
  } catch {
    return "auto";
  }
}

/** "Page 1: empty_narration — Gemini returned …" without the page (said before
 *  it) and the machine's own word. */
const plainDetail = (d: string): string => d.replace(/^Page \d+: /, "").replace(/^[a-z]+(_[a-z]+)+ — /, "");

/** Remember the user's own Auto/Manual choice (not temporary switches). */
export function rememberStoryMode(m: "manual" | "auto"): void {
  try {
    localStorage.setItem(STORY_MODE_KEY, m);
  } catch {
    /* private mode: the choice still applies to this session */
  }
}

/** A page the user moved to while its AI narration is still being prepared. */
function pendingPageSegment(mangaId: string, chapterId: string | null, page: number): StorySegment {
  return { ...emptyPageSegment(mangaId, chapterId, page), segment_id: `pending-${page}` };
}

/** True for the "no usable text" page (nothing to narrate, nothing pending). */
export function isNoTextPage(seg: StorySegment | null | undefined): boolean {
  return Boolean(seg && seg.segment_id.startsWith("empty-") && !seg.text?.trim());
}

/** Reading stopped at this page: it has no AI narration. Its raw text is read
 *  only when the listener asks for that (owner's rule, 24 Dec). */
export function isMissingPage(seg: StorySegment | null | undefined): boolean {
  return Boolean(seg && seg.segment_id.startsWith("missing-"));
}
function missingPageSegment(mangaId: string, chapterId: string | null, page: number, why?: string): StorySegment {
  return { ...emptyPageSegment(mangaId, chapterId, page), segment_id: `missing-${page}`, why };
}

/** The page's own text cannot be read here: another language, or it was not recognised. */
function unreadablePage(mangaId: string, chapterId: string | null, page: number, state: PageText<StorySegment>["state"]): StorySegment {
  return state === "other_language" ? missingPageSegment(mangaId, chapterId, page, OTHER_LANGUAGE(page))
    : { ...missingPageSegment(mangaId, chapterId, page, `The text of page ${page} could not be recognised.`), unread: true };
}

/** The page's own text is being recognised (on this PC); it is read when it is there. */
export function isReadingPage(seg: StorySegment | null | undefined): boolean {
  return Boolean(seg && seg.segment_id.startsWith("reading-"));
}

export function isPendingPage(seg: StorySegment | null | undefined): boolean {
  return Boolean(seg && seg.segment_id.startsWith("pending-"));
}

/** Page text in another language is never given to this language's voice unasked
 *  (25 Dec): that page says it has no narration, with its choices. */
const inLanguage = (x: StorySegment, lang: string) => !x.language || x.language.slice(0, 2) === lang.slice(0, 2);
function ownLanguageText(list: StorySegment[], mangaId: string, chapterId: string | null, lang: string): StorySegment[] {
  return list.map((x) => (inLanguage(x, lang) ? x : missingPageSegment(mangaId, chapterId, x.page_number, OTHER_LANGUAGE(x.page_number))));
}
const OTHER_LANGUAGE = (page: number) => `Page ${page} has no AI narration, and its own text is in another language.`;

/** A story moves page by page: several saved parts of one page are one text. */
function onePerPage(list: StorySegment[]): StorySegment[] {
  const pages = new Map<number, StorySegment>();
  for (const x of [...list].sort((a, b) => a.page_number - b.page_number || a.order - b.order)) {
    const have = pages.get(x.page_number);
    pages.set(x.page_number, have ? { ...have, text: [have.text, x.text].filter((s) => s?.trim()).join("\n\n") } : x);
  }
  return [...pages.values()];
}

function emptyPageSegment(mangaId: string, chapterId: string | null, page: number): StorySegment {
  return {
    segment_id: `empty-${page}`, manga_id: mangaId, chapter_id: chapterId, page_number: page,
    panel_id: null, panel_box: null, text: "", source: "none", language: "", order: page,
    duration_seconds: null, created_at: null, updated_at: null,
  };
}

/** Map an AI narration item to the StorySegment shape used for playback. */
function aiNarrationToSegment(a: AiNarrationSegment): StorySegment {
  return {
    segment_id: a.segment_id,
    manga_id: a.manga_id,
    chapter_id: a.chapter_id ?? null,
    page_number: a.page_number,
    panel_id: null,
    panel_box: null,
    text: (a.narration || "").trim(),
    source: "ai",
    language: a.language || "en",
    order: a.order ?? 0,
    duration_seconds: null,
    created_at: a.created_at ?? null,
    updated_at: a.updated_at ?? null,
    dialogue: a.dialogue || "",
    characters: a.characters || [],
    script: Array.isArray(a.script) ? a.script : [],
    style: a.style,
    order_check: Array.isArray(a.order_check) ? a.order_check : [],
    warnings: Array.isArray(a.warnings) ? a.warnings : [],
  };
}

export function StoryProvider({
  mangaId,
  chapterId,
  children,
}: {
  mangaId: string;
  chapterId?: string | null;
  children: ReactNode;
}) {
  const {
    speak: narrateSpeak,
    pause: narratePause,
    resume: narrateResume,
    stop: narrateStop,
    state: narrationState,
    lang,
    prefetch: narratePrefetch,
    voiceSeconds,
    prepareOpening: narratePrepareOpening,
    engine: narrationEngine,
  } = useNarration();
  const { toast } = useToast();

  // Auto by default: opening a story starts reading and keeps turning pages.
  // A deliberate switch to Manual (the Auto/Manual button) is remembered.
  const [mode, setModeState] = useState<"manual" | "auto">(storedStoryMode);
  const [segments, setSegments] = useState<StorySegment[]>([]);
  const [currentSegment, setCurrentSegment] = useState<StorySegment | null>(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [totalPages, setTotalPages] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [narrationSource, setNarrationSource] = useState<"ocr" | "ai">("ocr");
  const [style, setStyleState] = useState<StoryStyle>("natural");
  const styleRef = useRef<StoryStyle>("natural");
  // Cached AI narration for the chosen style, else the natural-style cache
  // (each segment carries the style it was really generated with).
  const loadAiCache = async (mid: string, l: string, wanted: () => boolean): Promise<AiNarrationSegment[]> => {
    try {
      const prefs = await getUserData(mid);
      const st = (prefs.story_prefs?.style as StoryStyle) || "natural";
      if (!wanted()) return [];
      styleRef.current = st;
      setStyleState(st);
    } catch {
      /* prefs unavailable: keep current style */
    }
    const st = styleRef.current;
    const styled = st !== "natural" ? await getAiNarration(mid, l, st) : [];
    return styled.length ? styled : getAiNarration(mid, l);
  };
  const [isGeneratingNarration, setIsGeneratingNarration] = useState(false);
  // Incremental AI story: pages are generated one at a time, the current page
  // first, then as many as lib/prepareAhead wants ready.
  const [preparingPage, setPreparingPage] = useState<number | null>(null);
  const [waitingForNextPage, setWaitingForNextPage] = useState(false);
  const [aiPrepareError, setAiPrepareError] = useState<string | null>(null);
  const [aiStopped, setAiStopped] = useState(false);
  const [recovery, setRecovery] = useState<RecoveryWait | null>(null);
  // Pages Gemini could not narrate (an unusable reply twice): read from their
  // own text, and never the end of the preparation of the pages after them.
  // The page the shown warning is about (null: a problem of Gemini itself,
  // which is over as soon as the shared AI status says so).
  const problemPageRef = useRef<number | null>(null);
  const skippedRef = useRef<Set<number>>(new Set());
  // Preparation gave up on a long outage: turning a page tries once more.
  const outageStopRef = useRef(false);
  const aiRunRef = useRef(0);
  const aiPagesRef = useRef<Map<number, StorySegment>>(new Map());
  /** Reopening a book whose AI story was started: keep its saved pages and
   *  continue preparing ahead in the background (set below, once the worker
   *  exists). */
  const adoptAiStoryRef = useRef<(pages: StorySegment[], total: number) => void>(() => undefined);
  const waitingRef = useRef(false);
  // Pause / Stop while narration waits for a page (22 Dec: Stop was greyed out
  // there, and Pause did not keep the page from starting to speak). While
  // halted nothing is asked and nothing starts; an answer on its way is kept.
  const heldTurnRef = useRef(false); // paused there: the page on the screen is read from its beginning on Continue
  const haltRef = useRef<"paused" | "stopped" | null>(null);
  const [halt, setHaltState] = useState<"paused" | "stopped" | null>(null);
  const setHalt = useCallback((h: "paused" | "stopped" | null) => { haltRef.current = h; if (h !== "paused") heldTurnRef.current = false; setHaltState(h); }, []);
  // One page has ended and the next one's voice has not begun (a breath, or its
  // voice is being made): still reading, so the button is Pause. 29 Dec: it was
  // "Play" and "Preparing…" for a moment, and a Pause pressed then was lost.
  const [turning, setTurningState] = useState(false);
  const turningRef = useRef(false); // at once: a press may come before the screen knows
  const quietRef = useRef(false); // the page before has fallen silent on the screen too
  const setTurning = useCallback((on: boolean) => { turningRef.current = on; quietRef.current = false; setTurningState(on); }, []);
  const wantedNextRef = useRef(false); // stopped while waiting for the next page: Play goes on there, not back
  const releaseHaltRef = useRef<() => boolean>(() => false);

  // Stop ends a playback session (23 Dec: pressed while a page was spoken, it
  // only silenced the voice, and the next pages were still asked for). Until
  // playback starts again nothing is asked; requests that were not sent yet are
  // dropped, and only this session's: another window, or a page being
  // regenerated on purpose, keeps its own.
  const windowIdRef = useRef(newSessionId());
  const playSessionRef = useRef(newSessionId());
  const prepStoppedRef = useRef(false);
  const stopPreparing = useCallback(() => {
    prepStoppedRef.current = true;
    if (mangaId && (generatingRef.current || narrationSourceRef.current === "ai")) cancelWaitingGemini("story", mangaId, playSessionRef.current);
    playSessionRef.current = newSessionId(); // a late cancel can never reach the next start's requests
  }, [mangaId]);

  const [aiStatus, setAiStatus] = useState<{
    available: boolean;
    name: string;
    description: string;
    providerType: string;
    notes: string[];
  }>({
    available: false,
    name: "unavailable",
    description: "AI story generation unavailable — no LLM provider configured. " +
      "Configure an LLM provider in Settings to enable AI-generated story narration.",
    providerType: "unavailable",
    notes: [
      "No AI/LLM provider is available until a Gemini API key is saved.",
      "To enable: add a free Google Gemini API key in Settings → AI Provider.",
      "Until configured, all story features honestly report unavailable.",
      "No story details, dialogue, or characters are ever fabricated.",
    ],
  });

  const [ttsStatus, setTtsStatus] = useState<{
    available: boolean;
    engine: TtsEngine;
    voices: { name: string; lang: string }[];
    currentVoice: string | null;
  }>({
    available: false,
    engine: "browser",
    voices: [],
    currentVoice: null,
  });

  const [ttsConfig, setTtsConfig] = useState<TtsProviderConfig>(DEFAULT_TTS_CONFIG);

  const autoRef = useRef(storedStoryMode() === "auto");
  // How far the page was heard: saved with the place, and where Play goes on.
  const heardRef = useRef<{ page: number; offset: number; check: string } | null>(null);
  const saverRef = useRef<PlaceSaver<StoryProgress> | null>(null);
  useEffect(() => {
    if (!mangaId) return;
    const saver = new PlaceSaver<StoryProgress>((p, leaving) => saveStoryProgress(mangaId, p, leaving));
    saverRef.current = saver;
    return flushOnLeave(() => saver.flush());
  }, [mangaId]);
  const readRunRef = useRef(0); // which page is being spoken: only its own end turns the page
  const narrationActiveRef = useRef(false);
  narrationActiveRef.current = narrationState === "playing" || narrationState === "paused" || narrationState === "loading";
  const ownTextRef = useRef(false); // the listener chose the pages' own text where AI narration is missing
  const textsRef = useRef<PageTexts<StorySegment>>(pageTexts(() => Promise.reject(new Error("no book"))));
  // The page's own OCR text, used when an AI story page is missing and nothing
  // is preparing it (Gemini failed / unavailable), so navigation never dead-ends.
  const ocrSegmentsRef = useRef<StorySegment[]>([]);
  // Run id of the AI preparation loop while it is running (0 = not running).
  const aiPrefetchActiveRef = useRef(0);
  const startedRef = useRef(false);                  // the listener is reading (not just looking at an opened page)
  const openedAtRef = useRef<number | null>(null);
  const savePlaceRef = useRef<(page: number | null, soon?: boolean) => void>(() => undefined);
  const handleAdvanceRef = useRef<() => Promise<void>>(async () => undefined);
  const syncRef = useRef<(page: number) => void>(() => undefined);
  // How many AI pages to prepare ahead: from the backend's measured capacity
  // (low 1 / medium 2 / high 3); AI_PREFETCH_PAGES until it is known.
  const aiAheadRef = useRef(AI_PREFETCH_PAGES * PAGES_PER_STEP);
  const answerTimesRef = useRef<number[]>([]); // seconds each real answer took
  useEffect(() => {
    void getSystemCapacity()
      .then((c) => { if (c && c.ai_pages_ahead >= 1) aiAheadRef.current = c.ai_pages_ahead * PAGES_PER_STEP; })
      .catch(() => undefined);
  }, []);
  const currentSegmentRef = useRef(currentSegment);
  currentSegmentRef.current = currentSegment;
  const currentPageRef = useRef(currentPage);
  currentPageRef.current = currentPage;
  const segmentsRef = useRef(segments);
  segmentsRef.current = segments;
  const totalPagesRef = useRef(totalPages);
  totalPagesRef.current = totalPages;
  const narrationSourceRef = useRef(narrationSource);
  narrationSourceRef.current = narrationSource;

  // Stop background AI preparation when the book changes or the page closes.
  useEffect(() => () => {
    aiRunRef.current += 1;
    outageStopRef.current = false;
    skippedRef.current = new Set();
    setRecovery(null);
    prepStoppedRef.current = false;
    if (!mangaId) return;
    cancelWaitingGemini("story", mangaId, playSessionRef.current);
    cancelWaitingGemini("story", mangaId, windowIdRef.current);
  }, [mangaId]);

  // One loader for opening a story and for changing its book, chapter or language.
  // Only the newest one may show anything: an answer for what was open before
  // never lands in what is open now, and neither does a page still being prepared
  // for it (25 Dec: a chapter change had a second copy of this without the check).
  useEffect(() => {
    if (!mangaId) return;
    let current = true;
    const cid = chapterId ?? null;
    // Requests of the reading before that were not sent yet are dropped.
    if (aiPrefetchActiveRef.current || generatingRef.current) cancelWaitingGemini("story", mangaId, playSessionRef.current);
    playSessionRef.current = newSessionId();
    prepStoppedRef.current = false;
    aiRunRef.current += 1;
    aiPrefetchActiveRef.current = 0;
    aiPagesRef.current = new Map();
    generatingRef.current = false;
    setIsGeneratingNarration(false);
    setPreparingPage(null);
    setRecovery(null);
    waitingRef.current = false;
    setWaitingForNextPage(false);
    wantedNextRef.current = false;
    setHalt(null);
    setTurning(false);
    ownTextRef.current = false;
    skippedRef.current = new Set();
    readRunRef.current += 1; // the end of what is still being spoken turns no page here
    if (narrationActiveRef.current) void narrateStop();
    const texts = pageTexts((p) => getStoryPageText(mangaId, p, lang, cid));
    textsRef.current = texts;
    void (async () => {
      setLoading(true);
      setError(null);
      try {
        // All asked for together (one after the other before).
        const [status, own, cachedAi, pageCount] = await Promise.all([
          getAiStoryStatus(),
          // No saved parts yet: from recognised / extracted text (nothing is invented).
          listStorySegments(mangaId, cid ?? undefined)
            .then((segs) => (segs.length > 0 ? segs : generateStorySegments(mangaId, { chapterId, lang }))).then(onePerPage),
          // Cached AI narration (human-like, in page order) is preferred when present.
          loadAiCache(mangaId, lang, () => current),
          bookPageCount(mangaId),
        ]);
        if (!current) return;
        setAiStatus(status);
        const usingAi = cachedAi.length > 0;
        const resolved = usingAi ? cachedAi.map(aiNarrationToSegment) : ownLanguageText(own, mangaId, cid, lang);
        // The whole book, not only its pages with text: a page without any is
        // shown and says so, also at the end.
        const total = Math.max(storyPageCount(resolved, own), pageCount);
        // Where the reader stopped before.
        const progress = resolved.length ? await readPlace(() => getStoryProgress(mangaId)) : null;
        if (!current) return;
        const saved = progress && !progress.completed && (progress.chapter_id ?? null) === cid ? progress : null;
        ocrSegmentsRef.current = own;
        narrationSourceRef.current = usingAi ? "ai" : "ocr";
        segmentsRef.current = resolved;
        totalPagesRef.current = total;
        setNarrationSource(narrationSourceRef.current);
        setSegments(resolved);
        setTotalPages(total);
        if (usingAi) adoptAiStoryRef.current(resolved, total);
        if (resolved.length > 0) {
          // Without a saved place the pages' own text is read from page 1, not from
          // the first page that happens to have been recognised already.
          const at = resolved[saved ? placeToResume(saved, resolved.map((x) => x.page_number)) : 0];
          const page = saved?.current_page && saved.current_page <= total ? saved.current_page
            : usingAi || saved ? at.page_number : 1;
          heardRef.current = saved?.current_page === page && saved.text_offset && saved.text_check
            ? { page, offset: saved.text_offset, check: saved.text_check } : null;
          // A page the AI story has not reached (its own text was read there, or Gemini
          // was away): that page, not the last narrated one before it. Opening it asks
          // Gemini nothing; Play does.
          const asks = usingAi && page !== at.page_number && status.available;
          show(page === at.page_number ? at : asks ? pendingPageSegment(mangaId, cid, page) : pageForRef.current(page), page);
          if (asks) setHalt("stopped");
        } else {
          show(null, 1);
        }
      } catch (e) {
        if (!current) return;
        setError(String(e));
        void getAiStoryStatus().then((s) => { if (current) setAiStatus(s); }, () => undefined);
      } finally {
        if (current) setLoading(false);
      }
    })();
    return () => { current = false; };
    // narrateStop, setHalt and show are stable
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mangaId, chapterId, lang]);

  const setMode = useCallback((m: "manual" | "auto") => {
    setModeState(m);
    autoRef.current = m === "auto";
  }, []);

  /** Put a page on the screen. The refs change now, not on the next render: a
   *  second quick Next, or the end of the page before, counts from THIS page. */
  const show = useCallback((seg: StorySegment | null, page: number) => {
    currentSegmentRef.current = seg;
    currentPageRef.current = page;
    setCurrentSegment(seg);
    setCurrentPage(page);
  }, []);

  /** The place, for Resume and after a refresh: always by page number. */
  const savePlace = useCallback((page: number | null, soon = false) => {
    if (!mangaId) return;
    const list = segmentsRef.current;
    const heard = heardRef.current;
    if (heard && heard.page !== page) heardRef.current = null;
    saverRef.current?.save({
      manga_id: mangaId,
      chapter_id: chapterId ?? null,
      current_segment: Math.max(0, page === null ? list.length - 1 : list.findIndex((x) => x.page_number === page)),
      ...(page === null ? {} : { current_page: page }),
      total_segments: list.length,
      completed: page === null, // only at the end screen: a page opened is not yet read
      last_segment_at: new Date().toISOString(),
      ...(heard && heard.page === page && heard.offset ? { text_offset: heard.offset, text_check: heard.check } : {}),
      client_ts: Date.now(),
    }, soon);
  }, [mangaId, chapterId]);

  // A page's own text, recognised now if that was never done (lib/pageText). The
  // page is shown meanwhile; reading starts when the text is there.
  const textPage = (page: number): StorySegment => {
    const cid = chapterId ?? null;
    const known = ocrSegmentsRef.current.find((x) => x.page_number === page);
    if (known) return inLanguage(known, lang) || ownTextRef.current ? known : missingPageSegment(mangaId, cid, page, OTHER_LANGUAGE(page));
    const wait: StorySegment = { ...emptyPageSegment(mangaId, cid, page), segment_id: `reading-${page}` };
    const texts = textsRef.current;
    void texts.get(page).then(async (r) => {
      if (texts !== textsRef.current) return; // another book, chapter or language
      keepText(r.segment);
      const here = () => texts === textsRef.current && currentSegmentRef.current === wait;
      while (haltRef.current && here()) await new Promise((x) => setTimeout(x, 150));
      if (!here()) return;
      if (r.segment?.text?.trim() && (r.state === "text" || ownTextRef.current)) setTurning(true);
      show(r.state === "no_text" ? emptyPageSegment(mangaId, cid, page)
        : r.segment && (r.state === "text" || ownTextRef.current) ? r.segment
          : unreadablePage(mangaId, cid, page, r.state), page);
    });
    return wait;
  };
  /** Text recognised while reading belongs to the story from now on. */
  const keepText = (seg: StorySegment | null) => {
    if (!seg?.text?.trim() || ocrSegmentsRef.current.some((x) => x.page_number === seg.page_number)) return;
    ocrSegmentsRef.current = onePerPage([...ocrSegmentsRef.current, seg]);
    if (narrationSourceRef.current === "ai") return;
    segmentsRef.current = ownLanguageText(ocrSegmentsRef.current, mangaId, chapterId ?? null, lang);
    setSegments(segmentsRef.current);
  };
  // What page ``page`` shows now. In an AI story a page without AI narration is
  // never replaced by its raw text unasked (owner's rule, 24 Dec).
  const pageForRef = useRef<(page: number) => StorySegment>(() => missingPageSegment("", null, 0));
  pageForRef.current = (page) => {
    if (narrationSourceRef.current !== "ai") return textPage(page);
    const ready = aiPagesRef.current.get(page);
    if (ready) return ready;
    if (aiPrefetchActiveRef.current && !skippedRef.current.has(page)) return pendingPageSegment(mangaId, chapterId ?? null, page);
    return ownTextRef.current ? textPage(page) : missingPageSegment(mangaId, chapterId ?? null, page);
  };
  const readOwnText = useCallback(() => {
    ownTextRef.current = true;
    const page = currentSegmentRef.current?.page_number ?? currentPageRef.current;
    show(textPageRef.current(page), page);
  }, [show]);
  const textPageRef = useRef(textPage);
  textPageRef.current = textPage;

  // The next page's text is recognised while this one is heard.
  useEffect(() => {
    const next = currentPage + 1;
    if (narrationState !== "playing" || next > totalPages || (narrationSource === "ai" && !ownTextRef.current)) return;
    if (aiPagesRef.current.has(next) || ocrSegmentsRef.current.some((x) => x.page_number === next)) return;
    const texts = textsRef.current;
    void texts.get(next).then((r) => { if (texts === textsRef.current) keepTextRef.current(r.segment); });
  }, [narrationState, currentPage, totalPages, narrationSource]);
  const keepTextRef = useRef(keepText);
  keepTextRef.current = keepText;

  const anyPageText = useCallback(() => ocrSegmentsRef.current.some((x) => x.text?.trim()), []);
  const [startingOwnText, setStartingOwnText] = useState(false);
  const startOwnText = useCallback(async () => {
    if (startingOwnText) return;
    setStartingOwnText(true);
    const texts = textsRef.current;
    const r = await texts.get(1);
    setStartingOwnText(false);
    if (texts !== textsRef.current || segmentsRef.current.length) return;
    if (r.segment) ocrSegmentsRef.current = [r.segment];
    const total = await bookPageCount(mangaId);
    if (texts !== textsRef.current || segmentsRef.current.length) return;
    const cid = chapterId ?? null;
    ownTextRef.current = true; // asked for by hand: also when it is in another language than the narration (29 Dec: it stopped and asked the same again)
    const first = r.state === "no_text" ? emptyPageSegment(mangaId, cid, 1) : r.segment ? r.segment
      : unreadablePage(mangaId, cid, 1, r.state);
    segmentsRef.current = [first];
    setSegments([first]);
    totalPagesRef.current = Math.max(1, total);
    setTotalPages(totalPagesRef.current);
    show(first, 1);
    savePlace(1);
  }, [mangaId, chapterId, show, savePlace, startingOwnText]);

  const sync = useCallback(
    (pageNumber: number) => {
      if (pageNumber < 1 || pageNumber > totalPagesRef.current) return;
      // A jump: what is still being spoken no longer turns the page (its end is
      // not the end of the page on the screen).
      readRunRef.current += 1;
      prepStoppedRef.current = false;
      setHalt(null);
      wantedNextRef.current = false;
      waitingRef.current = false;
      setWaitingForNextPage(false);
      heardRef.current = null; // chosen by hand: from its beginning
      setTurning(false);
      show(pageForRef.current(pageNumber), pageNumber);
      savePlace(pageNumber);
    },
    [setHalt, show, savePlace, setTurning],
  );

  // Speak a page. Read to its end in Auto mode, the next page follows; whatever
  // else happened (Stop, a jump, a failed voice, other speech in between: a
  // pronunciation tried out, a recap) turns no page (lib/narrationFlow).
  const [pagesRead, setPagesRead] = useState(0);
  const read = useCallback(async (seg: StorySegment, byItself = false) => {
    if (heldTurnRef.current && byItself) return; // paused while the page was turning
    if (heldTurnRef.current) setHalt(null);
    const run = ++readRunRef.current;
    const here = () => run === readRunRef.current && currentSegmentRef.current?.segment_id === seg.segment_id;
    // Going on after Stop, or after "Continue": from the sentence it had reached.
    const page = seg.page_number, check = textCheck(seg.text);
    let from = heardRef.current?.page === page ? goOnAt(seg.text, heardRef.current) : 0;
    if (from >= seg.text.length && seg.text) { // left exactly at its end: the next page, if there is one; else it is read again
      if (autoRef.current && page < totalPagesRef.current) { void handleAdvanceRef.current(); return; }
      from = 0;
    }
    heardRef.current = { page, offset: from, check };
    const spoken = await narrateSpeak(seg.text, seg.script, seg.style, { from, heard: (offset) => {
      if (!here()) return;
      heardRef.current = { page, offset, check };
      savePlaceRef.current(page, true);
    } });
    if (!isRead(spoken) || !here()) return;
    if (spoken.how === "nothing") { // "...": shown for a moment, like a page without text
      await new Promise((r) => setTimeout(r, NO_TEXT_PAGE_DWELL_MS));
      while (haltRef.current && here()) await new Promise((r) => setTimeout(r, 150));
      if (!here()) return;
    }
    setPagesRead((n) => n + 1);
    if (autoRef.current) void handleAdvanceRef.current();
  }, [narrateSpeak, setHalt]);

  // On to the next page, always by page number: a page that is not ready, has no
  // text or was jumped to never changes which one that is (25 Dec: it was the
  // place in the list of pages with text, so after a jump to a page without any
  // the story went back). Its narration is started by the story page's effect,
  // so it is never spoken twice.
  const handleAdvance = useCallback(async () => {
    if (segmentsRef.current.length === 0) return;
    prepStoppedRef.current = false;
    const next = (currentSegmentRef.current?.page_number ?? currentPageRef.current) + 1;
    const seg = next > totalPagesRef.current ? null : pageForRef.current(next);
    if (isPendingPage(seg)) {
      // Not prepared yet: wait; it is spoken the moment it arrives. (A page
      // nothing prepares opens and says so, with Retry, its own text and the
      // next page to choose from.)
      waitingRef.current = true;
      setWaitingForNextPage(true);
      return;
    }
    waitingRef.current = false;
    setWaitingForNextPage(false);
    show(seg, next);
    if (seg?.text?.trim()) setTurning(true);
    savePlace(seg ? next : null);
  }, [show, savePlace, setTurning]);

  handleAdvanceRef.current = handleAdvance;
  savePlaceRef.current = savePlace;
  syncRef.current = sync;

  /** The Next button (and a page without text): shows the page at once, also one
   *  that is still being prepared. */
  const advance = useCallback(() => {
    const next = (currentSegmentRef.current?.page_number ?? currentPageRef.current) + 1;
    if (next > totalPagesRef.current) return handleAdvance();
    sync(next);
    return Promise.resolve();
  }, [handleAdvance, sync]);

  const doPause = useCallback(async () => {
    // Pause only pauses audio; Auto mode stays armed so resuming continues the
    // page-by-page flow.
    const place = itemFor("story", mangaId, currentSegmentRef.current?.page_number ?? currentPageRef.current);
    timeline("paused", place);
    if (turningRef.current) {
      // Nothing of this page was heard yet: its voice does not begin.
      setTurning(false);
      heldTurnRef.current = true;
      setHalt("paused");
      await narrateStop();
    } else if (narrationState === "playing" || narrationState === "loading") await narratePause();
    else setHalt("paused");
  }, [narratePause, narrationState, narrateStop, mangaId, setHalt, setTurning]);

  // The turn is over when the page's voice is heard, or when none came.
  useEffect(() => {
    if (!turning) return;
    if (narrationState !== "playing") quietRef.current = true;
    if (narrationState === "loading") return;
    if (narrationState === "playing" && quietRef.current) { setTurning(false); return; }
    const t = setTimeout(() => setTurning(false), 1500);
    return () => clearTimeout(t);
  }, [turning, narrationState, setTurning]);

  const doResume = useCallback(async () => {
    if (!currentSegment) return;
    timeline("resumed", itemFor("story", mangaId, currentSegment.page_number));
    prepStoppedRef.current = false;
    if (heldTurnRef.current) { await read(currentSegment); return; }
    if (releaseHaltRef.current()) return;
    if (narrationState === "paused") {
      // Continue the paused utterance from where it stopped.
      narrateResume();
      return;
    }
    await read(currentSegment);
  }, [currentSegment, narrationState, narrateResume, read, mangaId]);

  const hushAudio = useCallback(async () => {
    // Stopped while waiting for the next page: it must not start speaking by
    // itself when it arrives.
    waitingRef.current = false;
    setWaitingForNextPage(false);
    await narrateStop();
    // Keep the current segment/page visible — Stop only stops the audio.
  }, [narrateStop]);

  const doStop = useCallback(async () => {
    timeline("stopped", itemFor("story", mangaId, currentSegmentRef.current?.page_number ?? currentPageRef.current));
    stopPreparing();
    setTurning(false);
    if (heldTurnRef.current) setHalt(null);
    if (generatingRef.current) {
      // The first page is being prepared: its answer is saved by the backend,
      // but it no longer starts to speak.
      aiRunRef.current += 1;
      generatingRef.current = false;
      setIsGeneratingNarration(false);
      setPreparingPage(null);
      setHalt(null);
    } else if (waitingRef.current || wantedNextRef.current || isPendingPage(currentSegmentRef.current)
      || isReadingPage(currentSegmentRef.current) || isNoTextPage(currentSegmentRef.current)) {
      wantedNextRef.current = waitingRef.current || wantedNextRef.current;
      setHalt("stopped");
    }
    setRecovery(null);
    await hushAudio();
  }, [hushAudio, mangaId, setHalt, setTurning, stopPreparing]);

  const replay = useCallback(async () => {
    if (!currentSegment) return;
    prepStoppedRef.current = false;
    if (heldTurnRef.current) { await read(currentSegment); return; }
    if (releaseHaltRef.current()) return;
    heardRef.current = null; // the whole page again
    await read(currentSegment);
  }, [currentSegment, read]);

  const setStyle = useCallback(async (st: StoryStyle) => {
    styleRef.current = st;
    setStyleState(st);
    if (mangaId) {
      try {
        await setStoryPrefs(mangaId, { style: st });
      } catch {
        /* the choice still applies to this session */
      }
    }
  }, [mangaId]);

  const rebuildMemory = useCallback(async () => {
    if (!mangaId) return;
    try {
      const result = await aiRebuildStoryMemory(mangaId);
      if (!result.success) {
        // Show the message from the service
        toast({
          type: "error",
          title: "Memory rebuild unavailable",
          message: result.message,
        });
      } else {
        toast({
          type: "success",
          title: "Memory rebuilt",
          message: result.message,
        });
      }
    } catch (e) {
      toast({
        type: "error",
        title: "Rebuild failed",
        message: String(e),
      });
    }
  }, [mangaId, toast]);

  const refreshAiStatus = useCallback(async () => {
    const status = await getAiStoryStatus();
    setAiStatus(status);
  }, []);

  // AI story, incrementally: generate the page being read FIRST and start
  // narrating it immediately; a single background worker then prepares the
  // following pages (as far as lib/prepareAhead says after the page being
  // narrated), one Gemini request at a time, in page order. Each request
  // still carries the "story so far" from the pages before it (the backend
  // seeds it from the saved narration), so continuity is unchanged.
  const requestAiPage = useCallback(
    async (page: number, force: boolean, priority: AskPriority = "now", session = playSessionRef.current) => {
      const res = await generateAiNarrationApi(mangaId, {
        chapterId,
        lang,
        force,
        startPage: page,
        endPage: page,
        style: styleRef.current,
        priority,
        session,
        // The pages after it that are not narrated yet come with the same answer.
        group: force ? 1 : PICTURE_GROUP,
      });
      const item = res.ok ? res.segments.find((x) => x.page_number === page) : undefined;
      return { res, seg: item ? aiNarrationToSegment(item) : null };
    },
    [mangaId, chapterId, lang],
  );

  // The group after the running request, beside it, while too little is ready
  // (lib/prepareLoop.besideLane; Magic Copy-Paste uses the same).
  const besideRef = useRef<{ run: number; during: ReturnType<typeof besideLane> } | null>(null);
  const besideIt = useCallback(<T,>(run: number, page: number, force: boolean, main: Promise<T>): Promise<T> => {
    if (besideRef.current?.run !== run) besideRef.current = { run, during: besideLane({ alive: () => run === aiRunRef.current }) };
    return besideRef.current.during(main, () => !force && !haltRef.current && !prepStoppedRef.current && startedRef.current
      && page - (currentSegmentRef.current?.page_number ?? currentPageRef.current) <= aiAheadRef.current
      && aheadNow(speechReadyRef.current(), answerTimesRef.current, 1) > 0,
    (slow) => generateAiNarrationApi(mangaId, { chapterId, lang, startPage: page, endPage: page, style: styleRef.current,
      priority: "ahead", session: playSessionRef.current, group: PICTURE_GROUP, beyond: true, slow }),
    () => speechReadyRef.current() < STARVED_S);
  }, [mangaId, chapterId, lang]);

  const publishAiPages = useCallback(() => {
    const list = [...aiPagesRef.current.values()].sort((a, b) => a.page_number - b.page_number);
    segmentsRef.current = list;
    setSegments(list);
    return list;
  }, []);

  const speechReadyRef = useRef<() => number>(() => 0);
  // Regenerate ONE page (the one on screen): one forced request for that page
  // only. The page, progress and other pages are left as they are; the new
  // narration replaces the old one only on success (its audio is new too: the
  // audio cache is keyed by the exact text, so old audio never plays for it).
  const regenRef = useRef(createPageRegenerator<StorySegment>());
  const generatingRef = useRef(false);
  const [regeneratingPage, setRegeneratingPage] = useState<number | null>(null);
  const regenerateCurrentPage = useCallback(async () => {
    if (narrationSourceRef.current !== "ai" || regenRef.current.busy) return;
    const page = currentSegmentRef.current?.page_number ?? currentPageRef.current;
    if (!page || page < 1 || page > totalPagesRef.current) return;
    setRegeneratingPage(page);
    const result = await regenRef.current.run(
      page,
      async (p, force) => {
        const { res, seg } = await requestAiPage(p, force, "user", windowIdRef.current); // Stop does not drop it
        const why = res.error_message
          ? `${res.error_message} ${res.error_solution ?? ""}`.trim()
          : plainDetail(res.detail || res.error || "No narration was returned.");
        return { seg, message: seg ? null : String(why) };
      },
      (seg) => {
        aiPagesRef.current.set(page, seg);
        publishAiPages();
        if ((currentSegmentRef.current?.page_number ?? currentPageRef.current) === page) {
          // Stop the old narration (which turns no page), then show the new
          // one: Story Mode speaks it straight away, as for any page.
          void Promise.resolve(narrateStop()).finally(() => setCurrentSegment(seg));
        }
      },
    );
    setRegeneratingPage(null);
    if (result.ok) {
      toast({ type: "success", title: `Page ${page} regenerated`, message: "The new narration is saved and plays now." });
    } else if (result.reason === "failed") {
      toast({
        type: "error",
        title: `Page ${page} could not be regenerated`,
        message: `${result.message ?? ""} The previous narration is kept.`.trim(),
      });
    }
  }, [requestAiPage, publishAiPages, narrateStop, toast]);

  // The usual way through a story narrated for the first time: the page was waited
  // for. Its place is saved like any other (23 Dec: page 8 read, page 4 saved).
  const showAiPage = useCallback((seg: StorySegment) => {
    show(seg, seg.page_number);
    savePlace(seg.page_number);
  }, [show, savePlace]);

  /** Show (and so speak) the prepared page narration stands at or waits for. */
  const deliverPage = useCallback(() => {
    if (haltRef.current) return; // paused or stopped: kept until Play
    const cur = currentSegmentRef.current?.page_number ?? currentPageRef.current;
    const here = aiPagesRef.current.get(cur);
    const after = aiPagesRef.current.get(cur + 1);
    if (here && (!currentSegmentRef.current || isPendingPage(currentSegmentRef.current) || isMissingPage(currentSegmentRef.current))) {
      setTurning(true);
      showAiPage(here); // the reader jumped to a page that was not ready yet
    } else if (waitingRef.current && after) {
      waitingRef.current = false;
      setWaitingForNextPage(false);
      setTurning(true);
      showAiPage(after); // narration was waiting for exactly this page
    }
  }, [showAiPage, setTurning]);

  speechReadyRef.current = () => {
    const at = currentSegmentRef.current?.page_number ?? currentPageRef.current;
    const after = Array.from({ length: Math.max(0, totalPagesRef.current - at) }, (_, k) => at + 1 + k);
    return readySeconds(after.map((p) => (aiPagesRef.current.has(p) ? voiceSeconds(aiPagesRef.current.get(p)!.text, mangaId, p) : skippedRef.current.has(p) ? 0 : null)));
  };

  const runAiPrefetch = useCallback(
    async (run: number, force: boolean, maxOutage?: number, clicked = false) => {
      const alive = () => run === aiRunRef.current;
      aiPrefetchActiveRef.current = run;
      outageStopRef.current = false;
      setAiStopped(false);
      // Temporary trouble (Gemini busy, no answer, no connection, per-minute
      // limits) is waited out and asked again a bounded number of times
      // (lib/geminiRecovery). Daily quota, key and consent problems stop here
      // with Retry offered, so Gemini is never called while it cannot help.
      const triesFor = new Map<string, number>(); // page and kind of problem
      const heldFor = new Map<number, number>(); // held back unsent, in a row: no try of the page (23 Dec)
      try {
      while (alive()) {
        if (prepStoppedRef.current) setPreparingPage(null); // nothing is being prepared, so nothing says so
        if (haltRef.current || prepStoppedRef.current) { await new Promise((r) => setTimeout(r, 200)); continue; } // nothing is asked while halted
        // Seconds of speech ready after the page being read (all readers share
        // the rule: lib/prepareAhead). Before 24 Dec it was a number of pages.
        const next = nextAiPageToPrepare({
          currentPage: currentSegmentRef.current?.page_number ?? currentPageRef.current,
          totalPages: totalPagesRef.current,
          prepared: { has: (p) => aiPagesRef.current.has(p) || skippedRef.current.has(p) },
          ahead: aheadNow(speechReadyRef.current(), answerTimesRef.current, aiAheadRef.current),
        });
        if (next === "done") break;
        if (next === "wait") {
          await new Promise((r) => setTimeout(r, 400));
          continue;
        }
        // Opening or refreshing a story sends nothing for the pages after the
        // one on screen until the listener plays or turns a page (22 Dec: a
        // refresh alone sent a request for a page nobody was reading yet).
        if (!startedRef.current && !waitingRef.current && next > (currentSegmentRef.current?.page_number ?? currentPageRef.current)) {
          await new Promise((r) => setTimeout(r, 400));
          continue;
        }
        setPreparingPage(next);
        const t0 = now();
        // The page on screen, or the next one narration is waiting for, is
        // "now"; pages further ahead yield to it in the backend's Gemini gate.
        const needed = () => {
          const curP = currentSegmentRef.current?.page_number ?? currentPageRef.current;
          return next <= curP || (waitingRef.current && next === curP + 1);
        };
        const pri = needed() ? "now" : "ahead";
        const { res, seg } = await besideIt(run, next, force, requestAiPage(next, force, clicked ? "user" : pri));
        clicked = false; // only the first request after a click is the click's
        if (!alive()) return;
        const code = seg ? null : res.error_code ?? res.error ?? null;
        // Stop: dropped before it was sent, or failed for now after it. Not a
        // problem to report; the page is asked for when playback starts again.
        if (code === "cancelled" || (!seg && prepStoppedRef.current && !["page", "fatal"].includes(recoveryKind(code)))) {
          setPreparingPage(null);
          continue;
        }
        if (!seg) {
          const tryKey = `${next}|${recoveryKind(code)}`;
          const tries = triesFor.get(tryKey) ?? 0;
          const held = Boolean(res.not_sent);
          const told = res.retry_after_s ?? res.quota?.retry_after_seconds;
          // Narration reached this page while its read-ahead was on its way.
          const hint = pri === "ahead" && needed() ? joinedAheadHint(code, told) : told;
          const longest = needed() ? MAX_WAITED_PAUSE_S : MAX_AUTO_WAIT_S;
          const wait = held ? (maxOutage === 0 ? null : heldWaitIn(code, heldFor.get(next) ?? 0, hint, longest))
            : nextTryIn(code, tries, hint, maxOutage, longest);
          if (wait === null && !needed() && maxOutage === undefined && (code === "tries_used" || recoveryKind(code) === "outage")) {
            // Read-ahead rests in long trouble until narration stands at a page
            // that is not ready; that page then waits for Gemini itself. (22
            // Dec: preparation ended here for good, and the story went on with
            // raw page text or stopped, although Gemini came back.)
            triesFor.delete(tryKey);
            setRecovery(null);
            setPreparingPage(null);
            while (alive() && !waitingRef.current && !isPendingPage(currentSegmentRef.current)) await new Promise((r) => setTimeout(r, 300));
            continue;
          }
          if (wait !== null) {
            if (held) heldFor.set(next, (heldFor.get(next) ?? 0) + 1);
            else { triesFor.set(tryKey, tries + 1); heldFor.delete(next); }
            setRecovery({ what: `Page ${next}`, code: code ?? "", until: Date.now() + wait * 1000, attempt: held ? tries : tries + 1, of: maxTries(code), held });
            timeline("retry_wait", itemFor("story", mangaId, next), { seconds: wait, code: held ? "not_sent" : code ?? undefined });
            const ahead = !needed();
            // Narration reached this page meanwhile (it is then asked as the page
            // waited for; the backend still keeps the common pause), or went to
            // another page: look again what is needed now.
            await waitWhile(wait, () => alive() && needed() === !ahead && haltRef.current !== "stopped" && !prepStoppedRef.current);
            if (!alive()) return;
            if (ahead && needed()) triesFor.delete(tryKey);
            continue; // pages already prepared stay as they are; nothing is regenerated
          }
        }
        setRecovery(null);
        const kind = recoveryKind(code);
        const pageOnly = !seg && (kind === "page" || kind === "once");
        if (pageOnly) skippedRef.current.add(next);
        // The tries are used up while narration waits for this page: it halts
        // here (owner's rule, 24 Dec). The place and every prepared page are
        // kept, no raw page text is read instead, and only a click asks again.
        const halts = !seg && (code === "tries_used" || kind === "outage") && maxOutage === undefined
          && (waitingRef.current || isPendingPage(currentSegmentRef.current));
        outageStopRef.current = !seg && kind === "outage" && !halts;
        setAiStopped(!seg && !pageOnly);
        if (halts) {
          wantedNextRef.current = waitingRef.current;
          setHalt("stopped");
        }
        if (!seg) {
          // Do not strand the reader: if narration was waiting for this page,
          // or the reader is on its "preparing" placeholder, the page opens and
          // says that it has no narration, with the choices (runs after this
          // loop has ended, so preparation no longer counts as active).
          const curNow = currentSegmentRef.current?.page_number ?? currentPageRef.current;
          const wasWaiting = waitingRef.current;
          const onPlaceholder = isPendingPage(currentSegmentRef.current);
          const stopped = prepStoppedRef.current;
          if (!halts) setTimeout(async () => {
            // Stopped meanwhile: the page starts when playback does, not by itself.
            while (stopped && prepStoppedRef.current && alive()) await new Promise((r) => setTimeout(r, 200));
            if (stopped && !alive()) return;
            if (wasWaiting) void handleAdvanceRef.current();
            else if (onPlaceholder && (currentSegmentRef.current?.page_number ?? currentPageRef.current) === curNow) syncRef.current(curNow);
          }, 0);
          const why = res.error_message
            ? `${res.error_message} ${res.error_solution ?? ""}`.trim()
            : kind === "once" ? "Gemini's reply for this page could not be used, twice."
              : plainDetail(res.detail || res.error || "No narration was returned.");
          const problem = `Page ${next} could not be prepared: ${why}`;
          setAiPrepareError(problem);
          problemPageRef.current = pageOnly ? next : null;
          if (pageOnly) saveProblem(`story:${mangaId}`, { kind: "page", at: `${next}|${lang}`, message: problem }); // still there after a refresh
          setPreparingPage(null);
          waitingRef.current = false;
          setWaitingForNextPage(false);
          if (pageOnly) {
            toast({ type: "warn", title: `Page ${next} has no AI narration`, message: `${why} Reading stops there and asks you what to do.` });
            continue; // the pages after it are still prepared
          }
          toast({ type: "warn", title: `AI story paused before page ${next}`, message: String(why) });
          return;
        }
        recordAiPageReady(now() - t0, `page ${next}`);
        if (now() - t0 > 1000) answerTimesRef.current = [...answerTimesRef.current.slice(-9), (now() - t0) / 1000]; // not a saved one
        aiPagesRef.current.set(next, seg);
        triesFor.clear();
        heldFor.clear();
        if (problemPageRef.current === next) { problemPageRef.current = null; clearProblem(`story:${mangaId}`); } // solved
        if (!skippedRef.current.size && problemPageRef.current === null) setAiPrepareError(null);
        publishAiPages();
        deliverPage();
      }
      if (alive()) setPreparingPage(null);
      } finally {
        if (aiPrefetchActiveRef.current === run) { aiPrefetchActiveRef.current = 0; setRecovery(null); }
      }
    },
    [requestAiPage, publishAiPages, deliverPage, toast, mangaId, lang, setHalt],
  );

  // Play / Continue after a halt. True: the wait goes on (or the page starts).
  releaseHaltRef.current = () => {
    if (!haltRef.current) return false;
    prepStoppedRef.current = false;
    setHalt(null);
    if (wantedNextRef.current) {
      wantedNextRef.current = false;
      waitingRef.current = true;
      setWaitingForNextPage(true);
    }
    startedRef.current = true;
    if (generatingRef.current) return true;
    deliverPage();
    const missing = waitingRef.current || (isPendingPage(currentSegmentRef.current) && !aiPagesRef.current.has(currentPageRef.current));
    if (missing && !aiPrefetchActiveRef.current) {
      if (problemPageRef.current === null) setAiPrepareError(null); // it is asked for again now
      void runAiPrefetch(++aiRunRef.current, false, undefined, true);
    }
    return true;
  };

  const askNow = useCallback(() => {
    prepStoppedRef.current = false;
    if (generatingRef.current) void generateRef.current();
    else void runAiPrefetch(++aiRunRef.current, false, undefined, true);
  }, [runAiPrefetch]);
  const generateRef = useRef<() => Promise<void>>(async () => undefined);

  // The story is being read: narration plays, or another page was turned to.
  useEffect(() => {
    if (narrationState === "playing") startedRef.current = true;
    if (narrationSource !== "ai" || currentPage < 1) return;
    if (openedAtRef.current === null) openedAtRef.current = currentPage;
    else if (openedAtRef.current !== currentPage) startedRef.current = true;
  }, [narrationState, currentPage, narrationSource]);

  /** Gemini works again (or its last failure is history): a warning about
   *  Gemini itself goes; one about a single page stays until that page is read. */
  const geminiProblemOver = useCallback(() => { if (problemPageRef.current === null) setAiPrepareError(null); }, []);

  // Preparation gave up on a long outage: each page turn asks once more, so AI narration comes back by
  // itself when Gemini does.
  useEffect(() => {
    if (!outageStopRef.current || narrationSourceRef.current !== "ai" || aiPrefetchActiveRef.current) return;
    void runAiPrefetch(++aiRunRef.current, false, 0);
  }, [currentPage, runAiPrefetch]);

  adoptAiStoryRef.current = (pages: StorySegment[], total: number) => {
    aiPagesRef.current = new Map(pages.map((x) => [x.page_number, x]));
    narrationSourceRef.current = "ai";
    totalPagesRef.current = total;
    segmentsRef.current = pages;
    const run = ++aiRunRef.current;
    startedRef.current = false;
    openedAtRef.current = null;
    // A page that could not be read before the refresh is said again only
    // while it is still without AI narration in this language.
    const saved = loadProblem(`story:${mangaId}`);
    const [page, savedLang] = (saved?.at ?? "").split("|");
    const open = saved !== null && savedLang === lang && !aiPagesRef.current.has(Number(page));
    if (saved && savedLang === lang && !open) clearProblem(`story:${mangaId}`);
    problemPageRef.current = open ? Number(page) : null;
    setAiPrepareError(open ? saved.message : null);
    // Only when AI is really available (key + consent); never an error banner
    // just for opening the book.
    void getAiStoryStatus()
      .then((st) => {
        if (st.available && run === aiRunRef.current) void runAiPrefetch(run, false);
      })
      .catch(() => undefined);
  };

  const generateAiNarration = useCallback(
    async (force = false) => {
      if (!mangaId) return;
      const run = ++aiRunRef.current;
      startedRef.current = true;
      setHalt(null);
      wantedNextRef.current = false;
      generatingRef.current = true;
      prepStoppedRef.current = false;
      setAiPrepareError(null);
      problemPageRef.current = null;
      clearProblem(`story:${mangaId}`); // asked again now; a new failure is saved again
      setRecovery(null);
      outageStopRef.current = false;
      skippedRef.current = new Set();
      ownTextRef.current = false;
      waitingRef.current = false;
      setWaitingForNextPage(false);
      const startPage = Math.max(1, currentSegmentRef.current?.page_number ?? currentPageRef.current ?? 1);
      setIsGeneratingNarration(true);
      timeline("play_click", itemFor("story", mangaId, startPage));
      setPreparingPage(startPage);
      try {
        // Reuse pages already narrated for this language AND the chosen style
        // (no new Gemini call). Unlike display, generation never falls back to
        // the natural-style pages: after a style change the story continues in
        // the new style. A forced regeneration starts from scratch.
        const pages = new Map<number, StorySegment>();
        if (!force) {
          try {
            for (const a of await getAiNarration(mangaId, lang, styleRef.current)) pages.set(a.page_number, aiNarrationToSegment(a));
          } catch {
            /* cache is best-effort */
          }
        }
        if (run !== aiRunRef.current) return;
        let first = pages.get(startPage) ?? null;
        const saved = first !== null; // then the click's own request is the next page's
        let total = totalPagesRef.current;
        const t0 = now();
        if (!first) {
          const got = await askWithRecovery(`Page ${startPage}`, (tries) => besideIt(run, startPage, force, requestAiPage(startPage, force, tries ? "now" : "user")),
            (x) => ({ ok: Boolean(x.seg), code: x.res.error_code ?? x.res.error, retryAfterS: x.res.retry_after_s ?? x.res.quota?.retry_after_seconds, notSent: x.res.not_sent }),
            { alive: () => run === aiRunRef.current, held: () => haltRef.current !== null, onWait: (w) => {
              setRecovery(w);
              if (w) timeline("retry_wait", itemFor("story", mangaId, startPage), { seconds: (w.until - Date.now()) / 1000, code: w.held ? "not_sent" : w.code });
            } });
          if (!got) return;
          setRecovery(null);
          const { res, seg } = got;
          if (!seg) {
            const why = res.error_message
              ? `${res.error_message} ${res.error_solution ?? ""}`.trim()
              : plainDetail(res.detail || res.error || "No narration was generated. Check your Gemini key and image consent.");
            toast({ type: "error", title: "AI narration unavailable", message: why });
            // It stays on screen as well (23 Dec: only the 4 s notification
            // said it, then the start screen looked as if nothing had happened).
            const problem = `Page ${startPage} could not be prepared: ${why}`;
            const kind = recoveryKind(res.error_code ?? res.error);
            const pageOnly = kind === "page" || kind === "once";
            setAiPrepareError(problem);
            problemPageRef.current = pageOnly ? startPage : null;
            if (pageOnly) saveProblem(`story:${mangaId}`, { kind: "page", at: `${startPage}|${lang}`, message: problem });
            setPreparingPage(null);
            return;
          }
          first = seg;
          total = res.total_pages ?? total;
          recordAiPageReady(now() - t0, `first page ${startPage}`);
        }
        // Paused meanwhile: the page is kept and starts with Continue.
        while (haltRef.current && run === aiRunRef.current) await new Promise((r) => setTimeout(r, 150));
        if (run !== aiRunRef.current) return;
        pages.set(startPage, first);
        aiPagesRef.current = pages;
        if (total > 0) {
          totalPagesRef.current = total;
          setTotalPages(total);
        }
        setNarrationSource("ai");
        narrationSourceRef.current = "ai";
        const list = publishAiPages();
        segmentsRef.current = list;
        // Flow through the story automatically: each page advances to the
        // next when its narration really ends.
        autoRef.current = true;
        setModeState("auto");
        showAiPage(first);
        setPreparingPage(null);
        toast({
          type: "success",
          title: "AI story started",
          message: `Narrating page ${startPage}. The next pages are prepared while you listen.`,
        });
        void runAiPrefetch(run, force, undefined, saved);
      } catch (e) {
        toast({ type: "error", title: "AI narration failed", message: String(e) });
        setPreparingPage(null);
      } finally {
        if (run === aiRunRef.current) { generatingRef.current = false; setIsGeneratingNarration(false); }
      }
    },
    // loadAiCache is a stable helper defined in this component
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [mangaId, lang, toast, requestAiPage, publishAiPages, showAiPage, runAiPrefetch],
  );
  generateRef.current = () => generateAiNarration(false);

  /** Stop on the start screen, before any page is there (Pause and Stop come
   *  with the first page). A request already sent is not repeated: its answer
   *  is saved and used at the next start. */
  const cancelStart = useCallback(() => {
    if (segmentsRef.current.length > 0) return;
    stopPreparing();
    aiRunRef.current += 1;
    generatingRef.current = false;
    setIsGeneratingNarration(false);
    setPreparingPage(null);
    setRecovery(null);
  }, [stopPreparing]);

  // The voice of every page that is ready after this one, in order (24 Dec: only
  // the next page before), up to the first page without narration.
  useEffect(() => {
    if (!currentSegment) return;
    const byPage = new Map(segments.map((x) => [x.page_number, x]));
    const next: UpcomingText[] = [];
    for (let p = currentSegment.page_number + 1; byPage.has(p) && next.length < 40; p++) {
      const x = byPage.get(p)!;
      next.push({ text: x.text ?? "", script: x.script, mangaId, pageNumber: p });
    }
    narratePrefetch(next);
  }, [currentSegment, segments, mangaId, narratePrefetch]);

  // Nothing plays: the page on the screen, so Play is heard at once. A short
  // rest first: pages that are only turned past are not prepared.
  useEffect(() => {
    if (narrationEngine !== "mithi" || !currentSegment?.text?.trim() || (narrationState !== "idle" && narrationState !== "stopped")) return;
    const t = setTimeout(() => narratePrepareOpening(currentSegment.text, mangaId, currentSegment.page_number), 700);
    return () => clearTimeout(t);
  }, [currentSegment, narrationState, narrationEngine, mangaId, narratePrepareOpening]);

  // When segment changes (auto advance or manual sync), update hasText
  const hasText = Boolean(currentSegment?.text?.trim());

  // Set TTS engine and configuration
  const setTtsEngine = useCallback(async (engine: TtsEngine, config: TtsProviderConfig) => {
    setTtsConfig(config);
    ttsService.setProvider(new BrowserTtsProvider(), config);
    const available = await ttsService.isAvailable();
    const voices = await ttsService.getVoices(lang);
    setTtsStatus({
      available,
      engine,
      voices,
      currentVoice: available ? voices[0]?.name || null : null,
    });
  }, []);

  // Set voice selection
  const setVoice = useCallback((voiceName: string) => {
    // Voice selection is handled through the TTS config
    // This just updates the config's voice preference
    setTtsConfig(prev => ({ ...prev, voice: voiceName }));
  }, []);

  // Initial TTS status check
  useEffect(() => {
    ;(async () => {
      const available = await ttsService.isAvailable();
      const voices = await ttsService.getVoices(lang);
      setTtsStatus({
        available,
        engine: ttsConfig.engine,
        voices,
        currentVoice: available ? voices[0]?.name || null : null,
      });
    })();
  }, [lang]);

  // When AI status changes, update TTS-related UI
  useEffect(() => {
    ;(async () => {
      const voices = await ttsService.getVoices(lang);
      setTtsStatus(prev => ({
        ...prev,
        voices,
      }));
    })();
  }, [lang, aiStatus]);

  return (
    <StoryContext.Provider
      value={{
        mangaId,
        chapterId: chapterId ?? null,
        mode,
        segments,
        currentSegment,
        currentPage,
        totalPages,
        isPlaying: narrationState === "playing",
        isPaused: narrationState === "paused",
        isCompleted:
          currentSegment === null &&
          segments.length > 0 &&
          currentPage > totalPages,
        hasText,
        error,
        loading,
        narrationSource,
        style,
        setStyle,
        isGeneratingNarration,
        generateAiNarration,
        preparingPage,
        waitingForNextPage,
        recovery,
        halt,
        haltedPageReady: halt !== null && !isGeneratingNarration
          && segments.some((x) => x.page_number === (wantedNextRef.current || waitingForNextPage ? currentPage + 1 : currentPage)),
        askNow,
        readOwnText,
        cancelStart,
        hushAudio,
        aiPrepareError,
        aiStopped,
        geminiProblemOver,
        regenerateCurrentPage,
        regeneratingPage,
        aiStatus,
        ttsStatus,
        setMode,
        read,
        pagesRead,
        startOwnText,
        startingOwnText,
        anyPageText,
        advance,
        sync,
        doPause,
        turning,
        doResume,
        doStop,
        replay,
        rebuildMemory,
        refreshAiStatus,
        setTtsEngine,
        setVoice,
      }}
    >
      {children}
    </StoryContext.Provider>
  );
}

export function useStory() {
  const ctx = useContext(StoryContext);
  if (!ctx) throw new Error("useStory must be used within StoryProvider");
  return ctx;
}

// Helper type for AI-enhanced segments
export interface AiEnhancedSegment extends StorySegment {
  // Additional AI-generated fields
  aiGenerated: boolean;
}