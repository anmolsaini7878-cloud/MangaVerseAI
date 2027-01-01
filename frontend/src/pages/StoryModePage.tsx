// Immersive Story Mode — page-synchronized narration.
//
// Reads actual OCR-extracted text aloud via browser SpeechSynthesis while
// displaying the corresponding manga page. AI-generated story segments
// (when LLM/VLM provider configured) provide natural narration, character
// descriptions, dialogue, and scene context. Browser SpeechSynthesis is
// the fallback narration engine when no AI provider is available.
//
// Modes: Auto (pages advance when narration completes) and Manual (user-controlled).
//
// Honest limitations: When no LLM provider is configured, features clearly
// report unavailable with no fabricated content. Narration via SpeechSynthesis
// uses actual browser voices. AI-generated story is grounded in OCR text.
//
// TTS: Browser SpeechSynthesis is the only implemented narration engine and is
// used by default. External engines (Edge TTS, pyttsx3) are not bundled with
// this app.

import { previousStoryPage } from "../lib/storyPages";
import { PanelLoader, VoiceWave } from "../components/ui/Brand";
import { useCallback, useEffect, useRef, useState } from "react";
import VoiceControls from "../components/VoiceControls";
import { MithiVoicePicker } from "../components/ReaderVoicePanel";
import { useNavigate, Link } from "../router";
import { PLACE_UNREADABLE } from "../lib/savedPlace";
import { isMissingPage, isNoTextPage, isPendingPage, isReadingPage, rememberStoryMode, useStory } from "../contexts/StoryContext";

/** How long an Auto-mode page with no usable text stays on screen. */
import { useNarration } from "../contexts/NarrationContext";
import { useToast } from "../components/ui/Toast";
import { EmptyState } from "../components/ui/EmptyState";
import { Skeleton } from "../components/ui/Skeleton";
import { nothingRead, whyNothingRead } from "../lib/nothingRead";
import { API_BASE, getManga, getOcrModels, MangaDetail } from "../services/apiClient";
import { useLanguage, languageLabel } from "../contexts/LanguageContext";
import { LanguageSelect } from "../components/LanguageSelect";
import StoryToolsPanel from "../components/story/StoryToolsPanel";
import { addHighlight, addNote, addReadingTime } from "../services/v2Api";
import { SelectionTools } from "../components/SelectionTools";
import { saveLastSession } from "../lib/lastSession";
import { StoryIntroCard, useStoryIntro } from "../components/story/StoryIntroCard";
import { STORY_STYLES, type StoryStyle } from "../services/v2Api";
import { getHindiVariant, setHindiVariant, type HindiVariant } from "../services/storyApi";
import { LANGUAGE_INFO, voiceMatches, type AppLanguage } from "../lib/languages";
import { rankVoices, voiceTier } from "../lib/voiceQuality";
import { SleepTimerControl } from "../components/SleepTimerControl";
import { useSleepTimer } from "../hooks/useSleepTimer";
import { NO_TEXT_PAGE_DWELL_MS } from "../lib/pageText";
import { GeminiQuotaWarning } from "../components/GeminiQuotaWarning";
import { clearProblem, loadProblem, saveProblem } from "../lib/activeProblem";
import { AiStatusBar } from "../components/AiStatusBar";
import { readingStatus, readingStatusText } from "../lib/readingStatus";
import { RecoveryNotice } from "../components/RecoveryNotice";
import { NarrationStage } from "../components/NarrationStage";
import { VoiceBufferNote } from "../components/VoiceBufferNote";
import { expectVoice, itemFor, timeline } from "../lib/narrationTimeline";
import NarrationWarnings from "../components/NarrationWarnings";
import { mergeWarnings } from "../lib/narrationWarnings";

export interface StoryModePageProps {
  mangaId: string;
  chapterId?: string | null;
}

export function StoryModePage({ mangaId, chapterId }: StoryModePageProps) {
  const navigate = useNavigate();
  const { toast } = useToast();
  const {
    mangaId: storyMangaId,
    mode,
    segments,
    currentSegment,
    currentPage,
    totalPages,
    isPlaying,
    isPaused,
    isCompleted,
    hasText,
    error,
    loading,
    aiStatus,
    narrationSource,
    isGeneratingNarration,
    generateAiNarration,
    preparingPage,
    waitingForNextPage,
    recovery,
    halt,
    haltedPageReady,
    askNow,
    readOwnText,
    cancelStart,
    hushAudio,
    aiPrepareError,
    aiStopped,
    geminiProblemOver,
    regenerateCurrentPage,
    regeneratingPage,
    setMode,
    advance,
    sync,
    doPause,
    turning,
    doResume,
    doStop,
    replay,
    read,
    pagesRead,
    startOwnText,
    startingOwnText,
    anyPageText,
    rebuildMemory,
    refreshAiStatus,
    style: storyStyle,
    setStyle: setStoryStyle,
  } = useStory();

  const {
    supported,
    voices,
    selectedVoice,
    lang,
    setSelectedVoice,
    setLang,
    state: narrationState,
    speak,
    error: narrationError,
    clearError: clearNarrationError,
    notice: narrationNotice,
    clearNotice: clearNarrationNotice,
    engine,
    setEngine,
    mithiStatus,
    mithiStatusError,
    refreshMithiStatus,
    installMithi,
    installing,
    mithiVoices,
    mithiVoice,
    mithiLanguage,
    setMithiLanguage,
    previewing,
    setNarrationPage,
  } = useNarration();

  const [manga, setManga] = useState<MangaDetail | null>(null);
  const wordsRef = useRef<HTMLDivElement | null>(null);
  // Which picture has arrived (or failed), by its own address. A yes/no that was
  // put back after every page turn came too late for a picture out of the
  // browser's cache: the loader then stayed over a page that was there.
  const [pictureNow, setPictureNow] = useState<{ url: string; ok: boolean } | null>(null);
  const [toolsOpen, setToolsOpen] = useState(false);
  // Listening-time stats: count only seconds where narration is really playing.
  const listenRef = useRef({ pending: 0, first: true });
  const narrPlayingRef = useRef(false);
  narrPlayingRef.current = narrationState === "playing";
  // A voice that stopped is said again after a refresh, until it is retried,
  // plays, or is dismissed.
  const voicePlace = `story-voice:${storyMangaId}`;
  const [savedVoiceError, setSavedVoiceError] = useState<string | null>(null);
  useEffect(() => { setSavedVoiceError(loadProblem(voicePlace)?.message ?? null); }, [voicePlace]);
  useEffect(() => { if (narrationError) saveProblem(voicePlace, { kind: "voice", at: "page", message: narrationError }); }, [narrationError, voicePlace]);
  const voiceProblemOver = useCallback(() => { clearNarrationError(); clearProblem(voicePlace); setSavedVoiceError(null); }, [clearNarrationError, voicePlace]);
  useEffect(() => { if (narrationState === "playing") { clearProblem(voicePlace); setSavedVoiceError(null); } }, [narrationState, voicePlace]);
  const voiceProblem = narrationError ?? savedVoiceError;
  const narrationStateRef = useRef(narrationState);
  narrationStateRef.current = narrationState;
  useEffect(() => {
    const flush = () => {
      const st = listenRef.current;
      const secs = Math.floor(st.pending);
      if (secs < 1) return;
      st.pending -= secs;
      void addReadingTime(mangaId, secs, true, st.first).catch(() => undefined);
      st.first = false;
    };
    const tick = setInterval(() => {
      if (narrPlayingRef.current) listenRef.current.pending += 5;
      if (listenRef.current.pending >= 30) flush();
    }, 5000);
    return () => { clearInterval(tick); flush(); };
  }, [mangaId]);
  // Sleep timer: "minutes" stops the audio when time is up; "after this page"
  // switches to Manual so the current page finishes and nothing auto-advances.
  const [sleepResumeMode, setSleepResumeMode] = useState<"auto" | "manual" | null>(null);
  const sleepTimer = useSleepTimer(() => {
    void doStop();
  });
  const sleepMode = sleepTimer.state.mode;
  useEffect(() => {
    if (sleepMode === "end_of_page" && mode === "auto") {
      setSleepResumeMode("auto");
      setMode("manual");
    }
  }, [sleepMode, mode, setMode]);
  // A page was read to its end: honour "after this page".
  const pagesHeardRef = useRef(pagesRead);
  useEffect(() => {
    if (pagesHeardRef.current === pagesRead) return;
    pagesHeardRef.current = pagesRead;
    sleepTimer.pageEnded();
  }, [pagesRead, sleepTimer]);
  const resumeAfterSleep = () => {
    sleepTimer.clearFired();
    if (sleepResumeMode) setMode(sleepResumeMode);
    setSleepResumeMode(null);
    void doResume();
  };
  const { language, setLanguage } = useLanguage();

  const loadManga = useCallback(async () => {
    try {
      setManga(await getManga(mangaId));
    } catch (e) {
      toast({ type: "error", title: "Load failed", message: String(e) });
    }
  }, [mangaId, toast]);

  useEffect(() => {
    loadManga();
  }, [loadManga]);

  // Browser narration follows the answer language. Mithi keeps its own saved
  // narration language, so the voice and language stay user-controlled.
  useEffect(() => {
    if (engine === "browser" && lang !== language) setLang(language);
  }, [engine, language, lang, setLang]);

  const intro = useStoryIntro();
  const [hindiVariant, setHindiVariantState] = useState<HindiVariant>(getHindiVariant);

  // Remember where the user is, for "Continue where I left off".
  useEffect(() => {
    const page = currentSegment?.page_number;
    if (page) saveLastSession({ manga_id: mangaId, title: manga?.title, mode: "story", page });
  }, [mangaId, manga?.title, currentSegment?.page_number]);

  // Give Mithi the real page identity so its audio cache is keyed by manga+page.
  useEffect(() => {
    setNarrationPage(mangaId, currentSegment?.page_number ?? null);
  }, [mangaId, currentSegment?.page_number, setNarrationPage]);

  useEffect(() => {
    refreshMithiStatus();
  }, [refreshMithiStatus]);

  // Leaving Story Mode stops its audio: its controls and its sleep timer go
  // with the page. The place is already saved.
  const leaveRef = useRef(doStop);
  leaveRef.current = doStop;
  useEffect(() => () => {
    if (narrationStateRef.current !== "idle" && narrationStateRef.current !== "stopped") void leaveRef.current();
  }, []);

  useEffect(() => {
    refreshAiStatus();
  }, [refreshAiStatus]);

  useEffect(() => {
    if (!currentSegment) return;
    // Speak the segment's text. For AI narration this is the human-like prose
    // generated for this page; for OCR mode it is the extracted text.
    const text = currentSegment.text || "";
    if (!text.trim()) {
      // Nothing to read here: the previous page's audio must not keep playing
      // over this page (its end would otherwise turn the page again).
      if (narrationStateRef.current !== "idle" && narrationStateRef.current !== "stopped") void hushAudio();
      return;
    }
    // Right after a refresh the browser refuses sound until something is
    // clicked. Trying anyway only made a red warning out of nothing (22 Dec):
    // the page waits for Play instead.
    if (navigator.userActivation && !navigator.userActivation.hasBeenActive) return;
    expectVoice(itemFor("story", storyMangaId, currentSegment.page_number));
    void read(currentSegment, true); // a voice that fails is shown through NarrationContext
  }, [currentSegment, read]);

  // Auto mode on a page with no usable text (no AI narration, no OCR): show
  // the honest "no text" state briefly, then continue to the next page. No
  // words are invented. Cancelled by any page change, Manual mode, Pause or Stop.
  useEffect(() => {
    if (mode !== "auto" || halt || !isNoTextPage(currentSegment)) return;
    // Not when the AI story has stopped: page after page would go by unheard
    // (22 Dec: 11 pages in 30 s after the quota ran out). The place is kept
    // here, beside the message and its Retry; Next still turns the page.
    if (narrationSource === "ai" && aiStopped) return;
    const timer = setTimeout(() => { void advance(); }, NO_TEXT_PAGE_DWELL_MS);
    return () => clearTimeout(timer);
  }, [mode, halt, currentSegment, advance, narrationSource, aiStopped]);

  const pageUrl = currentSegment
    ? `${API_BASE}/api/library/${storyMangaId}/pages/${currentSegment.page_number}/image`
    : "";

  const imgLoaded = pictureNow?.url === pageUrl && pictureNow.ok;
  const pageImageError = pictureNow?.url === pageUrl && !pictureNow.ok;

  const currentSegmentIndex = currentSegment ? segments.findIndex((x) => x.page_number === currentSegment.page_number) : -1;

  const handleNext = useCallback(() => {
    if (isCompleted) return;
    // advance() moves by segment, so pages without OCR text are skipped
    // instead of leaving the page stuck on an empty segment.
    void advance();
  }, [advance, isCompleted]);

  const prevPage = previousStoryPage(currentSegment);
  const handlePrev = useCallback(() => {
    if (prevPage !== null) sync(prevPage);
  }, [prevPage, sync]);

  const handleRestart = useCallback(() => {
    if (segments.length === 0) return;
    const first = segments[0];
    if (currentSegment?.segment_id === first.segment_id) void replay();
    else sync(first.page_number);
  }, [segments, currentSegment, sync, replay]);

  const percent = totalPages > 0 ? Math.round((100 * currentPage) / totalPages) : 0;

  const voicesForLang = rankVoices(voices, lang).filter(
    (v) =>
      voiceMatches(lang, v.lang),
  );

  if (loading) {
    return (
      <div className="flex flex-col items-center justify-center h-96">
        <Skeleton className="w-64 h-8" />
        <Skeleton className="w-48 h-4 mt-2" />
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-col items-center justify-center text-center p-10">
        <EmptyState title="Story mode unavailable" description={error.includes(PLACE_UNREADABLE) ? `${PLACE_UNREADABLE}. Nothing was changed; it is still saved.` : error}
          action={{ label: "Try again", onClick: () => window.location.reload() }} />
        <button onClick={() => navigate("/library")} className="mt-4 px-4 py-2 rounded bg-shu-600 text-white hover:bg-shu-500">
          Back to library
        </button>
      </div>
    );
  }

  if (!manga) {
    return (
      <div className="flex flex-col items-center justify-center h-96">
        <Skeleton className="w-64 h-8" />
        <Skeleton className="w-48 h-4 mt-2" />
      </div>
    );
  }

  if (segments.length === 0) {
    return (
      <div className="flex flex-col items-center justify-center text-center p-10 h-full">
        <EmptyState
          title="Ready when you are"
          description={
            aiStatus.available
              ? "Gemini can narrate every page like a storyteller. Or listen to the pages' own text, which is recognised on this PC."
              : "Listen to the pages' own text: it is recognised on this PC, page by page while you listen. For a storyteller who also describes the pictures, add your own free Gemini key in Settings → AI Provider."
          }
        />
        {aiStatus.available && (
          <button
            onClick={() => void generateAiNarration(false)}
            disabled={isGeneratingNarration}
            className="mv-btn mv-btn-primary mt-4"
          >
            {isGeneratingNarration ? `Preparing page ${preparingPage ?? ""}…` : "✨ AI narrate story"}
          </button>
        )}
        {aiStatus.available && isGeneratingNarration && (
          <button onClick={cancelStart} data-testid="stop-start" className="mv-btn mv-btn-ghost mt-3">Stop</button>
        )}
        {!isGeneratingNarration && (
          <button onClick={() => void startOwnText()} disabled={startingOwnText} data-testid="start-own-text" className={`mv-btn ${aiStatus.available ? "mv-btn-ghost" : "mv-btn-primary"} mt-3`}
            title="Recognises the text on this PC, page by page while you listen. No AI, nothing is sent.">
            {startingOwnText ? "Reading page 1…" : "Read the pages' own text (no AI)"}
          </button>
        )}
        <RecoveryNotice wait={recovery} className="mt-3 max-w-xl text-left" onNow={askNow} />
        <NarrationStage wait={recovery} item={isGeneratingNarration && preparingPage ? itemFor("story", storyMangaId, preparingPage) : null}
          what={`Page ${preparingPage ?? ""}`} className="mt-3 max-w-xl text-left" />
        {aiPrepareError && !isGeneratingNarration && (
          <p role="alert" data-testid="ai-prepare-error" className="mt-3 max-w-xl rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-left text-xs text-kin-200">
            {aiPrepareError}
          </p>
        )}
        <GeminiQuotaWarning className="mt-3 max-w-xl text-left" refreshKey={isGeneratingNarration} onCleared={geminiProblemOver} />
        <button
          onClick={() => navigate("/library")}
          className="mv-btn mv-btn-ghost mt-3"
        >
          Back to library
        </button>
      </div>
    );
  }

  // Its key keeps it (and an answer it waits for) when the story ends meanwhile: the end screen took it away (31 Dec).
  const storyTools = toolsOpen && storyMangaId ? (
    <StoryToolsPanel
      key="story-tools"
      mangaId={storyMangaId}
      totalPages={totalPages}
      onTakeOver={() => {
        void doStop();
        setMode("manual");
      }}
      page={currentSegment?.page_number ?? segments[segments.length - 1]?.page_number ?? 1}
      lang={language}
      speak={(t) => void speak(t)}
      onClose={() => setToolsOpen(false)}
    />
  ) : null;

  if (isCompleted) {
    const silent = nothingRead(segments) && !anyPageText();
    return (
      <div className="flex flex-col items-center justify-center text-center p-10 h-full">
        {silent ? <NothingRead /> : <EmptyState title="End of story" description="You have reached the last page of this manga." />}
        <div className="mt-4 flex flex-wrap justify-center gap-2">
          <button
            onClick={() => segments[0] && sync(segments[0].page_number)}
            className="px-4 py-2 rounded bg-shu-600 text-white hover:bg-shu-500"
          >
            ↺ Start again from page 1
          </button>
          <button
            onClick={() => navigate("/library")}
            className="px-4 py-2 rounded border border-ink-600 text-shu-300 hover:bg-ink-700/50"
          >
            Back to library
          </button>
        </div>
        {storyTools}
      </div>
    );
  }

  if (!currentSegment) {
    return (
      <div className="flex flex-col items-center justify-center h-96">
        <Skeleton className="w-64 h-8" />
        <Skeleton className="w-48 h-4 mt-2" />
      </div>
    );
  }

  const segmentIndex = currentSegmentIndex + 1;

  const mithiReady = Boolean(mithiStatus?.available);
  const mithiInstallState = mithiStatus?.install?.state ?? "idle";
  const mithiPercent = mithiStatus?.install?.percent ?? 0;

  // The page is still being prepared (AI narration in progress): Play stays
  // usable and just makes sure it is read the moment it arrives.
  const pagePending = isPendingPage(currentSegment);
  // The page the listener is waiting for (not one prepared in the background).
  const waitedPage = isGeneratingNarration ? preparingPage
    : waitingForNextPage ? currentSegment.page_number + 1 : pagePending && preparingPage === currentSegment.page_number ? preparingPage : null;

  const readingText = isReadingPage(currentSegment); // its text is being recognised on this PC
  const isWaiting = waitedPage !== null || waitingForNextPage || pagePending || readingText;
  // A page without text is shown for a moment, then the next one: Pause and Stop work then too.
  const passingBy = mode === "auto" && isNoTextPage(currentSegment);
  const status = readingStatus({
    reading: isWaiting || isPlaying || isPaused || narrationState === "loading" || halt === "paused",
    audio: narrationState, held: halt !== null, recovering: recovery !== null && isWaiting,
    waiting: halt ? !haltedPageReady : isWaiting, first: isGeneratingNarration || pagePending, problem: aiStopped || voiceProblem !== null,
  });
  const shownStatus = halt === "stopped" && !isPlaying ? "stopped" : status;

  const handlePlay = () => {
    // One Play click starts continuous narration (every engine): each page
    // flows into the next without pressing Play again.
    if (mode !== "auto") setMode("auto");
    timeline("play_click", itemFor("story", storyMangaId, currentSegment.page_number));
    if (narrationText.trim()) expectVoice(itemFor("story", storyMangaId, currentSegment.page_number));
    void replay();
  };

  const pageNow = currentSegment.page_number;
  const isAiSource = narrationSource === "ai";
  const noAiReading = !isAiSource && !aiPrepareError && !halt && isMissingPage(currentSegment);

  const sourceLabelClass = isAiSource
    ? "bg-kin-900/30 text-kin-300"
    : "bg-green-900/30 text-green-400";

  const narrationText = currentSegment.text || "";
  const dialogueText = (currentSegment.dialogue || "").trim();

  const displayContent = (
    <div ref={wordsRef} className="flex-1 min-h-0 mv-inset mb-4 max-h-[50vh] overflow-y-auto p-4 text-base leading-relaxed text-ink-100">
      {hasText ? (
        narrationText
      ) : (
        <p className="text-ink-500 italic">
          {currentSegment.why ?? (isMissingPage(currentSegment) ? "This page has no AI narration yet."
            : readingText ? "Getting this page's text ready…" : "No text available on this page. Nothing to narrate.")}
        </p>
      )}
      {isAiSource && dialogueText && (
        <div className="mt-3 pt-3 border-t border-ink-700/40">
          <p className="mb-1 text-xs font-semibold text-kin-300/80">Dialogue on this page</p>
          <p className="whitespace-pre-line text-xs text-ink-300">{dialogueText}</p>
        </div>
      )}
      {!aiStatus.available && (
        <p className="mt-3 text-xs text-ink-500 italic">
          AI narration unavailable — no Gemini key configured. The text recognised
          on the page is read aloud.
        </p>
      )}
    </div>
  );

  return (
    <div className="flex h-full flex-col overflow-clip rounded-xl border border-[var(--mv-line)] bg-ink-900 text-ink-100">
      <div className="z-20 flex flex-col gap-3 border-b border-[var(--mv-line)] bg-ink-900 px-4 py-3 md:tall:sticky md:tall:top-0">
        <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-3">
          <div className="min-w-0 max-w-full">
            <Link to="/library" className="text-xs text-ink-400 hover:text-white">
              {"← "}{" Library"}
            </Link>
            <h1 className="mv-display break-words text-2xl text-white">{manga.title}
              <button onClick={intro.show} className="ml-2 align-middle text-xs font-normal text-ink-400 hover:text-white" title="How Story Mode works" aria-label="How Story Mode works">ⓘ</button>
            </h1>
            <p className="text-xs text-ink-400">
              Story Mode{chapterId ? " · Chapter" : ""}{" · "}{currentSegment.page_number}/{totalPages}
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {/* The language that is heard, as in Books (29 Dec: it said English while Mithi read Hindi). */}
            <LanguageSelect id="story-language" label="Narration" value={engine === "mithi" ? mithiLanguage as AppLanguage : language}
              onPick={(l) => { setLanguage(l); if (engine === "mithi" && (l === "hi" || l === "en")) void setMithiLanguage(l); }}
              noVoice={engine === "mithi" ? (l) => l !== "hi" && l !== "en" : undefined} />
            {aiStatus.available && (engine === "mithi" ? mithiLanguage : language) === "hi" && (
              <label className="inline-flex items-center gap-1 text-xs text-ink-300" title="Wording of the AI story. Hinglish mixes everyday English words; Hindi uses simple spoken Hindi.">
                Hindi as
                <select
                  aria-label="Hindi or Hinglish"
                  value={hindiVariant}
                  onChange={(e) => {
                    const v = e.target.value as HindiVariant;
                    setHindiVariant(v);
                    setHindiVariantState(v);
                    toast({ type: "info", title: v === "hindi" ? "Simple spoken Hindi" : "Hinglish", message: "Press “AI narrate story” (or “Continue AI story from here”) to tell the story this way." });
                  }}
                  className="min-h-9 rounded border border-ink-600 bg-ink-800 px-1.5"
                >
                  <option value="hinglish">Hinglish</option>
                  <option value="hindi">Hindi</option>
                </select>
              </label>
            )}
            {aiStatus.available && (
              <label className="inline-flex items-center gap-1 text-xs text-ink-300" title="How the storyteller sounds. Changes delivery only, never the story.">
                Style
                <select
                  aria-label="Storytelling style"
                  value={storyStyle}
                  onChange={(e) => void setStoryStyle(e.target.value as StoryStyle)}
                  className="min-h-9 rounded border border-ink-600 bg-ink-800 px-1.5"
                >
                  {STORY_STYLES.map((st) => (
                    <option key={st} value={st}>{st[0].toUpperCase() + st.slice(1)}</option>
                  ))}
                </select>
              </label>
            )}
            {aiStatus.available && (
              <button
                onClick={() => void generateAiNarration(false)}
                disabled={isGeneratingNarration}
                className="mv-btn mv-btn-primary mv-btn-sm"
                title="Starts narrating this page as soon as it is ready; the next pages are prepared with Gemini while you listen"
              >
                {isGeneratingNarration
                  ? `Preparing page ${preparingPage ?? ""}…`
                  : isAiSource
                    ? "↻ Continue AI story from here"
                    : "✨ AI narrate story"}
              </button>
            )}
            <button
              onClick={() => { const m = mode === "auto" ? "manual" : "auto"; rememberStoryMode(m); setMode(m); }}
              className={`px-3 py-1.5 rounded text-sm border ${
                mode === "auto"
                  ? "border-shu-500/50 bg-shu-900/30 text-shu-300"
                  : "border-ink-600 text-ink-300"
              }`}
              title={
                mode === "auto"
                  ? "Auto: pages advance when narration finishes"
                  : "Manual: you turn pages yourself"
              }
            >
              {mode === "auto" ? "Auto ▸" : "Manual"}
            </button>
            <SleepTimerControl timer={sleepTimer} id="story-sleep" />
            <button
              onClick={() => setToolsOpen(true)}
              className="px-3 py-1.5 rounded text-sm border border-ink-600 text-ink-300 hover:text-white"
              title="Recap, summaries, story memory and pronunciation"
            >
              Story tools
            </button>
            <button
              onClick={() => navigate("/library")}
              className="text-xs text-ink-400 hover:text-white"
            >
              Exit Story
            </button>
          </div>
        </div>

        <div className="flex flex-wrap items-center justify-between gap-x-5 gap-y-2">
          <div className="min-w-0 flex-1 basis-72">
            <div className="flex flex-wrap items-center gap-x-2 text-xs text-ink-400">
              <span>Page {currentSegment.page_number} / {totalPages}</span>
              <span>·</span>
              {segmentIndex > 0 && <span>Scene {segmentIndex} / {segments.length}</span>}
              <span>·</span>
              <span>{percent}%</span>
              <span>·</span>
              <span>{mode === "auto" ? "auto-advance" : "manual"}</span>
              <span>·</span>
              <span data-testid="narration-status" data-status={shownStatus}>{readingStatusText(shownStatus)}</span>
            </div>
            <div className="mv-bar mt-1.5">
              <div style={{ width: `${percent}%` }} />
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <span className="text-ink-400">Voice:</span>
            <span className="text-ink-200">
              {engine === "mithi"
                ? `${mithiVoices.find((v) => v.id === mithiVoice)?.name ?? mithiVoice} · ${languageLabel(mithiLanguage)} · local`
                : languageLabel(language)}
            </span>
            <span className="text-ink-400">· Source:</span>
            <span className={sourceLabelClass}>
              {isAiSource && currentSegment.source === "ai" ? "AI narration" : "OCR"}
            </span>
            <NarrationWarnings
              testId="order-check"
              warnings={mergeWarnings(currentSegment.warnings, currentSegment.order_check)}
            />
            {isAiSource && currentSegment.source === "ai" && (
              <button
                data-testid="regenerate-page"
                onClick={() => void regenerateCurrentPage()}
                disabled={regeneratingPage !== null}
                aria-busy={regeneratingPage !== null}
                title="Ask Gemini again for this page only (one request). Other pages, audio and your place are kept; if it fails, the current narration stays."
                className="min-h-8 rounded border border-shu-500/50 px-2 text-shu-200 hover:bg-shu-900/30 disabled:cursor-wait disabled:opacity-60"
              >
                {regeneratingPage !== null ? `Regenerating page ${regeneratingPage}…` : "↻ Regenerate This Page"}
              </button>
            )}
          </div>
        </div>
      </div>

      {intro.open && <StoryIntroCard onClose={intro.close} />}

      {voiceProblem && (
        <div role="alert" data-testid="narration-error" className="mv-note mv-note-error mx-3 mt-2 flex flex-wrap items-center gap-2">
          <span className="flex-1">{voiceProblem}</span>
          {currentSegment?.text?.trim() && (
            <button
              onClick={() => { voiceProblemOver(); void replay(); }}
              className="min-h-9 rounded bg-red-700 px-3 text-white"
            >↻ Retry this page</button>
          )}
          {engine === "browser" && mithiStatus?.available && (language === "hi" || language === "en") && (
            <button onClick={() => { voiceProblemOver(); void setEngine("mithi"); }} className="min-h-9 rounded border border-red-500/40 px-3">Use Mithi local voice</button>
          )}
          <button onClick={voiceProblemOver} className="min-h-9 rounded border border-red-500/40 px-3">Dismiss</button>
        </div>
      )}

      {narrationNotice && !voiceProblem && (
        <div role="status" data-testid="narration-notice" className="mx-3 mt-2 flex items-center gap-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
          <span className="flex-1">{narrationNotice}</span>
          <button onClick={clearNarrationNotice} className="min-h-9 rounded border border-kin-500/40 px-3">OK</button>
        </div>
      )}

      <RecoveryNotice wait={halt ? null : recovery} className="mx-3 mt-2" onNow={isWaiting ? askNow : undefined} />
      <VoiceBufferNote on={isPlaying || isPaused || isWaiting} className="mx-3 mt-1 block" />
      <NarrationStage wait={recovery} item={waitedPage === null ? null : itemFor("story", storyMangaId, waitedPage)} what={`Page ${waitedPage ?? ""}`} className="mx-3 mt-2" />
      {isAiSource && !recovery && !halt && (preparingPage !== null || waitingForNextPage) && !(waitedPage !== null && !waitingForNextPage) && !aiPrepareError && (
        <div role="status" data-testid="ai-preparing" className="mx-3 mt-2 flex items-center gap-2 rounded border border-ink-600 bg-ink-800 px-3 py-2 text-xs text-ink-300">
          <span className="inline-block h-3 w-3 animate-spin rounded-full border-2 border-kin-400 border-t-transparent" aria-hidden />
          {waitingForNextPage
            ? `Narration continues with page ${(currentSegment?.page_number ?? 0) + 1} as soon as it is ready.`
            : `Preparing page ${preparingPage} in the background.`}
        </div>
      )}

      {isAiSource && !aiPrepareError && <AiStatusBar className="mx-3 mt-2" refreshKey={preparingPage} onCleared={geminiProblemOver} />}
      {!isAiSource && !aiPrepareError && <GeminiQuotaWarning className="mx-3" refreshKey={preparingPage} />}
      {/* While the page's narration is being made, reading has not stopped. */}
      {(aiPrepareError || (isMissingPage(currentSegment) && !isGeneratingNarration)) && (
        <div role="alert" data-testid="ai-prepare-error" className="mx-3 mt-2 flex flex-wrap items-center gap-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
          <span className="flex-1">{currentSegment.why ?? aiPrepareError ?? `Page ${currentSegment.page_number} has no AI narration.`}{isMissingPage(currentSegment) ? " Reading stopped here; your place is saved." : ""}</span>
          {/* Reading without AI: "Retry" would have sent the page to Gemini, which nobody asked for. */}
          {noAiReading ? aiStatus.available && <button data-testid="ask-ai" onClick={() => void generateAiNarration(false)} className="min-h-9 rounded border border-kin-500/40 px-3">Narrate with AI (Gemini)</button>
            : <button data-testid="ai-prepare-retry" onClick={() => void (halt ? doResume() : generateAiNarration(false))} className="min-h-9 rounded bg-shu-600 px-3 text-white">↻ Retry</button>}
          {isMissingPage(currentSegment) && <>
            <button data-testid="read-own-text" onClick={() => { if (mode !== "auto") setMode("auto"); readOwnText(); }} title="Reads the text recognised on the page, here and wherever AI narration is missing in this reading. No AI." className="min-h-9 rounded border border-kin-500/40 px-3">{noAiReading && currentSegment.unread ? "↻ Try again" : "Read the page's own text"}</button>
            {currentSegment.page_number < totalPages && <button data-testid="skip-missing" onClick={() => void advance()} className="min-h-9 rounded border border-kin-500/40 px-3">Go on with page {currentSegment.page_number + 1}</button>}
          </>}
          <div className="basis-full"><GeminiQuotaWarning refreshKey={aiPrepareError} onCleared={geminiProblemOver} /></div>
        </div>
      )}

      {engine === "mithi" && language !== "hi" && language !== "en" && (
        <div role="alert" className="mx-3 mt-2 flex flex-wrap items-center gap-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
          The Mithi local voice speaks only Hindi and English, so it can't read {LANGUAGE_INFO[language].english}.
          <button onClick={() => void setEngine("browser")} className="min-h-9 rounded bg-shu-600 px-3 text-white">Use browser voice</button>
        </div>
      )}

      {isAiSource && (currentSegment.style ?? "natural") !== storyStyle && (
        <div role="status" className="mx-3 mt-2 rounded border border-ink-600 bg-ink-800 px-3 py-2 text-xs text-ink-300">
          This narration was made in the “{currentSegment.style ?? "natural"}” style. Press “Continue AI story from here” to
          hear it as “{storyStyle}”.
        </div>
      )}

      {sleepTimer.fired && (
        <div role="status" data-testid="sleep-banner" className="mx-3 mt-2 flex flex-wrap items-center gap-2 rounded border border-kin-500/40 bg-kin-900/20 px-3 py-2 text-xs text-kin-200">
          The sleep timer stopped narration on page {currentSegment.page_number}. Your place is saved.
          <button onClick={resumeAfterSleep} className="min-h-9 rounded bg-shu-600 px-3 text-white">▶ Resume</button>
          <button onClick={() => sleepTimer.clearFired()} className="min-h-9 rounded border border-kin-500/40 px-3">Dismiss</button>
        </div>
      )}

      {storyTools}

      {error && (
        <div className="mv-note mv-note-error m-3">
          {error}
        </div>
      )}

      <div className="flex flex-1 flex-col lg:flex-row">
        <div className="flex min-w-0 flex-1 flex-col items-center bg-[#08070d] p-3 sm:p-6">
          <div className="relative flex h-[56vh] w-full items-center justify-center overflow-hidden rounded-sm sm:h-[68vh]">
            {pageImageError ? (
              <div role="alert" data-testid="story-picture-failed" className="absolute inset-0 flex flex-col items-center justify-center gap-3 bg-ink-800/80 text-sm text-red-300">
                The picture of this page could not be loaded.
                <button onClick={() => setPictureNow(null)} className="mv-btn mv-btn-ghost mv-btn-sm">↻ Try again</button>
              </div>
            ) : (
              <img
                src={pageUrl}
                alt={`Page ${currentSegment.page_number}`}
                className="w-full h-full object-contain"
                onLoad={() => setPictureNow({ url: pageUrl, ok: true })}
                onError={() => setPictureNow({ url: pageUrl, ok: false })}
              />
            )}
            {pageUrl && !imgLoaded && !pageImageError && (
              <div className="absolute inset-0 flex items-center justify-center bg-ink-800/60">
                <PanelLoader />
              </div>
            )}
          </div>
          <div className="mt-3 text-xs text-ink-400">
            Page {currentSegment.page_number} — {manga.format.toUpperCase()}
          </div>
        </div>

        <div className="flex w-full flex-col border-[var(--mv-line)] bg-ink-900 p-4 max-lg:border-t sm:p-6 lg:w-[26rem] lg:border-l">
          <h2 className="mv-display mb-4 flex items-center gap-3 text-2xl text-white">Narration <VoiceWave on={isPlaying && !isPaused} className="text-base" /></h2>
          {displayContent}
          <SelectionTools within={wordsRef} place={() => ({ at: pageNow, context: [narrationText, dialogueText].filter(Boolean).join("\n\n") })} lang={language}
            onHighlight={async (page, text) => { await addHighlight(storyMangaId!, { page, text, color: "yellow" }); toast({ type: "success", title: "Highlighted", message: "It is listed under Notes in the reader." }); }}
            onNote={async (page, quote, text) => { await addNote(storyMangaId!, { page, text, anchor_text: quote }); toast({ type: "success", title: "Note saved", message: "It is listed under Notes in the reader." }); }} />

          <div className="flex flex-col gap-2">
            <div className="grid grid-cols-3 items-stretch gap-2 sm:grid-cols-5 lg:grid-cols-3 2xl:grid-cols-5 [&>button]:min-h-11">
              <button
                onClick={handlePrev}
                disabled={prevPage === null}
                className="rounded border border-ink-600 px-2 py-2 text-xs text-shu-300 hover:bg-ink-700/50 disabled:opacity-40"
                title="Previous page/scene"
              >
                ◀ Prev
              </button>
              <button
                onClick={
                  halt
                    ? doResume
                    : isPaused
                    ? doResume
                    : isPlaying
                      ? doPause
                      : turning
                        ? doPause
                      : narrationState === "loading"
                        ? () => void doStop()
                        : isWaiting || passingBy
                          ? doPause
                          : handlePlay
                }
                disabled={!hasText && !isWaiting && !passingBy && !halt}
                className={`rounded bg-shu-600 py-2 font-medium text-white hover:bg-shu-500 disabled:opacity-40 ${narrationState === "loading" && !(turning && !halt) ? "px-0.5 text-[11px]" : "whitespace-nowrap px-1 text-[13px]"}`}
                title={
                  turning && !isPlaying && !isPaused && !halt
                    ? "Pause narration"
                  : narrationState === "loading"
                    ? "Generating audio… (click to stop)"
                    : halt
                      ? "Go on from here"
                    : passingBy ? "No text on this page; the next one follows (click to pause)"
                    : isWaiting
                      ? "Waiting for the page; it plays as soon as it is ready (click to pause)"
                    : isPaused
                      ? "Resume narration"
                      : isPlaying
                        ? "Pause narration"
                        : "Play narration"
                }
              >
                {turning && !isPlaying && !isPaused && !halt
                  ? "⏸ Pause"
                  : narrationState === "loading"
                  ? "Preparing…"
                  : halt
                    ? "▶ Continue"
                  : (isWaiting || passingBy) && !isPlaying && !isPaused
                    ? "⏸ Pause"
                  : isPaused
                    ? "▶ Resume"
                    : isPlaying
                      ? "⏸ Pause"
                      : "▶ Play"}
              </button>
              <button
                onClick={handleNext}
                disabled={isCompleted}
                className="rounded border border-ink-600 px-2 py-2 text-xs text-shu-300 hover:bg-ink-700/50 disabled:opacity-40"
                title="Next page/scene"
              >
                Next ▶
              </button>
              <button
                onClick={() => void doStop()}
                data-testid="story-stop"
                disabled={(narrationState === "idle" || narrationState === "stopped") && (!(isWaiting || passingBy) || halt === "stopped") && halt !== "paused"}
                className="rounded border border-ink-600 px-2 py-2 text-xs text-red-300 hover:bg-ink-700/50 disabled:opacity-40"
                title="Stop narration"
              >
                ⏹ Stop
              </button>
              <button
                onClick={handleRestart}
                className="rounded border border-ink-600 px-2 py-2 text-xs text-ink-300 hover:bg-ink-700/50"
                title="Restart from the first page"
              >
                ⟲ Restart
              </button>
            </div>

            <div className="flex items-center gap-2 mt-2">
              <span className="text-xs text-ink-400">Engine:</span>
              <select
                id="tts-engine"
                value={engine}
                onChange={(e) => void setEngine(e.target.value as "browser" | "mithi")}
                className="flex-1 px-2 py-1.5 rounded bg-ink-800 border border-ink-600 text-xs text-ink-200"
                title="Browser Speech needs no download; Mithi runs offline on this machine after the model is installed."
              >
                <option value="browser">Browser Speech (default)</option>
                <option value="mithi">Mithi v2 Flash (Local)</option>
              </select>
            </div>

            {engine === "browser" ? (
              <>
                <div className="flex items-center gap-3 mt-2">
                  <span className="text-xs text-ink-400">Voice:</span>
                  <select aria-label="Browser voice"
                    value={selectedVoice ?? ""}
                    onChange={(e) => setSelectedVoice(e.target.value === "" ? null : e.target.value)}
                    disabled={!supported}
                    className="flex-1 px-2 py-1.5 rounded bg-ink-800 border border-ink-600 text-xs text-ink-200 disabled:opacity-50"
                  >
                    <option value="">
                      {voicesForLang[0] ? `Automatic — most natural (${voicesForLang[0].name.replace(/^Microsoft |^Google /, "").split(" - ")[0]})` : "Automatic"}
                    </option>
                    {voicesForLang.map((v) => (
                      <option key={v.voiceURI + v.name} value={v.name}>
                        {voiceTier(v) === "natural" ? "✨ " : ""}{v.name} ({v.lang}){v.localService ? " · offline" : " · online"}
                      </option>
                    ))}
                  </select>
                </div>

                <VoiceControls />

                {!supported && (
                  <div className="mt-2 p-2 rounded bg-red-900/20 border border-red-500/30 text-red-300 text-xs">
                    SpeechSynthesis not available in this browser.
                  </div>
                )}
                {voicesForLang.length === 0 ? (
                  <div data-testid="no-voice-warning" className="mt-1 p-2 rounded bg-kin-900/20 border border-kin-500/30 text-kin-300 text-xs">
                    No {LANGUAGE_INFO[lang].english} voice is available in this browser, so {LANGUAGE_INFO[lang].english} narration
                    cannot be spoken here. The story text is still shown.
                    {lang === "hi" && " For offline Hindi, use the Mithi local voice."}
                  </div>
                ) : !voicesForLang.some((v) => voiceTier(v) === "natural") ? (
                  <div data-testid="robotic-voice-tip" className="mt-1 p-2 rounded bg-shu-900/20 border border-shu-500/30 text-shu-200 text-[11px]">
                    The voices in this browser sound robotic. For human-like narration, open MangaVerse in
                    <b> Microsoft Edge</b> (free natural voices, online)
                    {lang === "hi" || lang === "en" ? <>, or use the <b>Mithi</b> local voice (offline)</> : null}.
                  </div>
                ) : voicesForLang.every((v) => !v.localService) ? (
                  <div className="mt-1 p-2 rounded bg-ink-800 border border-ink-600 text-ink-300 text-[11px]">
                    {LANGUAGE_INFO[lang].english} voices here are <b>online</b> browser voices: free, but they need internet
                    and the browser sends the spoken text to its speech service.
                  </div>
                ) : null}
              </>
            ) : (
              <div className="mt-2 flex flex-col gap-2">
                <div className="rounded border border-ink-700/60 bg-ink-900/40 p-2 text-[11px] leading-relaxed text-ink-300">
                  <div className="flex items-center justify-between gap-2">
                    <span className="font-semibold text-ink-200">Mithi v2 Flash · local</span>
                    <span
                      className={
                        mithiReady
                          ? "text-green-400"
                          : mithiInstallState === "downloading"
                            ? "text-shu-300"
                            : "text-kin-300"
                      }
                    >
                      {mithiReady
                        ? "Ready"
                        : mithiInstallState === "downloading"
                          ? `Downloading ${mithiPercent.toFixed(0)}%`
                          : mithiStatus?.installed
                            ? "Installed"
                            : "Not downloaded"}
                    </span>
                  </div>
                  <div className="mt-1 text-ink-500">
                    {mithiStatus
                      ? `${mithiStatus.model_id} · ${mithiStatus.license} · ${
                          mithiStatus.engine_device ?? mithiStatus.preferred_device
                        } · local only (no cloud TTS)`
                      : mithiStatusError
                        ? "Status unavailable."
                        : "Checking model status…"}
                  </div>
                  {mithiStatus?.missing_dependencies?.length ? (
                    <div className="mt-1 text-red-300">
                      Missing Python packages: {mithiStatus.missing_dependencies.join(", ")}. The button below installs them too; two are under the GPL-3.0.
                    </div>
                  ) : null}
                  {mithiInstallState === "downloading" && (
                    <div className="mt-2">
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-ink-700">
                        <div className="h-full bg-shu-500" style={{ width: `${mithiPercent}%` }} />
                      </div>
                      <div className="mt-1 text-ink-500">
                        {mithiStatus?.install.current_file ?? "…"} ·{" "}
                        {(mithiStatus?.install.bytes_done ?? 0) / (1024 * 1024) < 1
                          ? "0"
                          : (
                              (mithiStatus?.install.bytes_done ?? 0) /
                              (1024 * 1024)
                            ).toFixed(0)}
                        {" / "}
                        {((mithiStatus?.install.bytes_total ?? 0) / (1024 * 1024)).toFixed(0)} MB
                      </div>
                    </div>
                  )}
                  {mithiInstallState === "error" && (
                    <div className="mt-1 text-red-300">{mithiStatus?.install.error}</div>
                  )}
                  {(!mithiStatus?.installed || Boolean(mithiStatus.missing_dependencies?.length)) && mithiInstallState !== "downloading" && (
                    <button
                      onClick={() => void installMithi(false)}
                      disabled={installing}
                      className="mt-2 w-full rounded bg-shu-600 px-2 py-1.5 text-xs font-medium text-white hover:bg-shu-500 disabled:opacity-50"
                      title="Downloads the voice model into the app's models folder. Only when you ask."
                    >
                      {mithiInstallState === "error" ? "Retry download" : `Download model (≈${Math.round((mithiStatus?.download_bytes_total ?? 435e6) / 1e6)} MB)`}
                    </button>
                  )}
                  {mithiStatus?.installed && !mithiReady && mithiStatus.reasons.length > 0 && (
                    <div className="mt-1 text-kin-300">{mithiStatus.reasons.join(" ")}</div>
                  )}
                </div>

                <div className="flex items-center gap-2">
                  <span className="text-xs text-ink-400">Language:</span>
                  <select
                    id="mithi-language"
                    value={mithiLanguage}
                    onChange={(e) => void setMithiLanguage(e.target.value as "hi" | "en")}
                    className="flex-1 px-2 py-1.5 rounded bg-ink-800 border border-ink-600 text-xs text-ink-200"
                    title="Mithi speech language. Saved separately from the UI and AI answer language."
                  >
                    <option value="hi">हिन्दी (Hindi)</option>
                    <option value="en">English</option>
                  </select>
                </div>

                <MithiVoicePicker />
                {previewing && (
                  <div className="text-[11px] text-ink-400">
                    Preparing a local sample… the first preview loads the model.
                  </div>
                )}

                <VoiceControls />

                <div className="text-[11px] text-ink-500">
                  Local: Mithi model, generated WAV cache, storage. No text or audio
                  is sent to a cloud speech service.
                </div>
              </div>
            )}

          </div>

          <div className="mt-4 pt-4 border-t border-ink-700/30">
            <button
              onClick={rebuildMemory}
              className="w-full px-3 py-1.5 rounded text-xs text-shu-400 hover:text-shu-300 underline"
            >
              Rebuild story memory from OCR
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

/** Every page went by without a word: said, with the likely reason. */
function NothingRead() {
  const [installed, setInstalled] = useState<string[] | null>(null);
  useEffect(() => { getOcrModels().then((m) => setInstalled(m.installed), () => undefined); }, []);
  return <EmptyState title="Nothing could be read aloud" description={whyNothingRead(installed)} />;
}
