// ✨ Magic Copy-Paste — a page of its own (not the Manga or Books reader).
//
// A. Capture: paste a whole chapter (Ctrl+V or the Paste button). What the
//    browser really gave is summarised; nothing is claimed before the local
//    backend has stored it. Large pastes go in parts with real progress.
// B. Chapter info: only what the captured content states.
// C. Reconstruction: original vs reconstructed order, every flag explained,
//    small corrections (skip / move / direction / layout).
// D. Reading: the chapter in its reconstructed order, with Hindi/English
//    narration (the shared narrator) moving through it, Auto or Manual.
// Pasted HTML is never rendered: text is shown as plain text only.
import { languageName } from "../lib/languageName";
import { PageHeader } from "../components/ui/PageHeader";
import { Icon } from "../components/ui/Icon";
import { VoiceWave } from "../components/ui/Brand";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "../router";
import { useNarration, type UpcomingText } from "../contexts/NarrationContext";
import { useLanguage } from "../contexts/LanguageContext";
import { paragraphScript } from "../lib/bookScript";
import { goOnAt, textCheck } from "../lib/heard";
import { flushOnLeave, PlaceSaver } from "../lib/placeSaver";
import { isRead } from "../lib/narrationFlow";
import { summarizeClipboard, planParts, summaryLine, type ClipboardInput } from "../lib/magicCapture";
import type { PastedFile } from "../lib/pasteDetect";
import { OPEN_PASTE_EVENT } from "../components/MagicPaste";
import { MAGIC_CAPTURED_EVENT } from "../components/CaptureWatcher";
import { cancelWaitingGemini, getAiStoryStatus, newSessionId } from "../services/storyApi";
import { besideLane, prepareInBackground, STARVED_S } from "../lib/prepareLoop";
import { VoiceBufferNote } from "../components/VoiceBufferNote";
import { Marked, MarksPanel } from "../components/MarksPanel";
import { SelectionTools } from "../components/SelectionTools";
import { useMarks } from "../hooks/useMarks";
import { around } from "../lib/marks";
import type { Mark } from "../services/textApi";
import { aheadNow, MAX_PICTURES_AHEAD, PICTURE_GROUP, readySeconds } from "../lib/prepareAhead";
import { followArriving, untilReady } from "../lib/arriving";
import { firstPictureEarly, nextPictureToPrepare, nextSpokenText, notSpokenSummary, pageOf, pageStarts, pageUnits, pictureGroupFor, pictureWidth, type Fit } from "../lib/magicPages";
import { AiStatusBar } from "../components/AiStatusBar";
import { GeminiQuotaWarning } from "../components/GeminiQuotaWarning";
import { clearProblem, isSharedProblem, loadProblem, saveProblem } from "../lib/activeProblem";
import ReaderVoicePanel from "../components/ReaderVoicePanel";
import { loadLastPlace, saveLastPlace } from "../lib/lastSession";
import { useFullscreen } from "../hooks/useFullscreen";
import { APP_LANGUAGES, isAppLanguage, LANGUAGE_INFO, type AppLanguage } from "../lib/languages";
import { SleepFiredNotice, SleepTimerControl } from "../components/SleepTimerControl";
import { useSleepTimer } from "../hooks/useSleepTimer";
import { timeouts, withTimeout } from "../lib/timeouts";
import { askWithRecovery, joinedAheadHint, recoveryKind, type AskPriority, type RecoveryWait } from "../lib/geminiRecovery";
import { RecoveryNotice } from "../components/RecoveryNotice";
import { NarrationStage } from "../components/NarrationStage";
import { useHold } from "../hooks/useHold";
import { readingStatus, readingStatusText } from "../lib/readingStatus";
import { expectVoice, itemFor, timeline } from "../lib/narrationTimeline";
import { mergeWarnings } from "../lib/narrationWarnings";
import NarrationWarnings from "../components/NarrationWarnings";
import {
  correctMagic, createMagicSession, getMagicSession, listMagicLibrary, setMagicGrouping, magicImageUrl, narrateMagicImage,
  AUTO_OCR, chapterOcrLang, pictureOcrLang, needsAi, OCR_LANG_OPTIONS, arrivedMagicText, prepareMagicText, prepareMagicPictures, stopMagicPictures, saveMagicProgress, sendCapturePart, deleteMagicSession,
  analysePicture, setMagicAnalysis, askAiOrder,
  type MagicBlock, type MagicSession, type MagicSessionSummary, type MagicSeriesGroup, type TextPrep, type PictureAnalysis, type ImageNarration,
} from "../services/magicApi";

const PART_BYTES = 48 * 1024 * 1024;
// Pictures are asked for in groups (one request at a time) and prepared by
// seconds of speech, not by number: lib/prepareAhead.ts.
const PERMISSION_HELP = "Click inside the paste area and press Ctrl+V.";
/** The paste summary survives the move to the new chapter's own address. */
let carriedNotice: string | null = null;

const ROLE_LABEL: Record<string, string> = {
  dialogue: "dialogue", thought: "thought", caption: "caption", sfx: "sound effect", narration: "narration",
};
const STATUS_LABEL: Record<string, string> = {
  complete_as_far_as_known: "Complete as far as can be told",
  possibly_incomplete: "Possibly incomplete",
  incomplete: "Incomplete",
};

async function fromDataTransfer(dt: DataTransfer): Promise<ClipboardInput> {
  const files: PastedFile[] = [];
  for (const f of Array.from(dt.files)) files.push({ name: f.name, type: f.type, bytes: new Uint8Array(await f.arrayBuffer()) });
  return { files, html: dt.getData("text/html") || "", text: dt.getData("text/plain") || "" };
}

async function fromClipboardApi(): Promise<ClipboardInput> {
  const files: PastedFile[] = [];
  let html = "";
  let text = "";
  const items = await navigator.clipboard.read();
  for (const [i, item] of items.entries()) {
    for (const type of item.types) {
      const blob = await item.getType(type);
      if (type.startsWith("image/")) files.push({ name: `clipboard image ${i + 1}`, type, bytes: new Uint8Array(await blob.arrayBuffer()) });
      else if (type === "text/html") html += await blob.text();
      else if (type === "text/plain") text += await blob.text();
    }
  }
  return { files, html, text };
}

function isEditable(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  return !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.tagName === "SELECT" || el.isContentEditable);
}

export function MagicCopyPastePage({ sessionId }: { sessionId?: string }) {
  const navigate = useNavigate();
  const [session, setSession] = useState<MagicSession | null>(null);
  const [sessions, setSessions] = useState<MagicSessionSummary[]>([]);
  const [series, setSeries] = useState<MagicSeriesGroup[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(() => { const n = carriedNotice; carriedNotice = null; return n; });
  const [upload, setUpload] = useState<{ done: number; total: number; label: string } | null>(null);
  const [showOriginal, setShowOriginal] = useState(false);
  const busy = upload !== null;

  const refreshList = useCallback(async () => {
    try {
      const lib = await listMagicLibrary();
      setSessions(lib.sessions);
      setSeries(lib.series);
    } catch {
      /* backend offline: the error shows when something is attempted */
    }
  }, []);

  useEffect(() => {
    setError(null);
    if (!sessionId) {
      setSession(null);
      void refreshList();
      return;
    }
    getMagicSession(sessionId).then(setSession).catch((e) => setError(String(e instanceof Error ? e.message : e)));
  }, [sessionId, refreshList]);

  // A chapter sent by the browser extension: refresh what is shown.
  useEffect(() => {
    const on = (e: Event) => {
      const id = (e as CustomEvent<{ id: string }>).detail?.id;
      if (sessionId && id === sessionId) void getMagicSession(sessionId).then(setSession);
      else void refreshList();
    };
    window.addEventListener(MAGIC_CAPTURED_EVENT, on);
    return () => window.removeEventListener(MAGIC_CAPTURED_EVENT, on);
  }, [sessionId, refreshList]);

  const ingest = useCallback(async (input: ClipboardInput) => {
    setError(null);
    setNotice(null);
    const s = summarizeClipboard(input);
    if (s.kind === "empty") {
      setError(s.rejected.length
        ? `Nothing usable was pasted: ${s.rejected.map((r) => `${r.name} (${r.reason})`).join("; ")}.`
        : "The clipboard is empty, or holds nothing usable. Copy the chapter on the website (select it, Ctrl+C), then paste here.");
      return;
    }
    const line = summaryLine(s) + (s.rejected.length ? ` Not used: ${s.rejected.map((r) => `${r.name} (${r.reason})`).join("; ")}.` : "");
    setNotice(line);
    try {
      let id = sessionId;
      if (!id) id = (await createMagicSession("")).id;
      const parts = planParts(s.images, PART_BYTES);
      let op: number | undefined;
      let last: MagicSession | null = null;
      for (const [n, part] of parts.entries()) {
        setUpload({ done: n, total: parts.length, label: parts.length > 1 ? `Saving part ${n + 1} of ${parts.length}…` : "Saving and reconstructing…" });
        const manifest: Record<string, unknown> = n === 0
          ? { html: input.html, text: input.text, file_count: s.images.length, title: "", part: { final: part.final } }
          : { part: { op, final: part.final } };
        const files = part.files.map((i) => ({ ...s.images[i], index: i }));
        const res = await sendCapturePart(id, manifest, files);
        op = res.op;
        last = res.session;
      }
      setUpload(null);
      if (last) setSession(last);
      if (id !== sessionId) {
        carriedNotice = line;
        navigate(`/magic-paste/${id}`);
      }
    } catch (e) {
      setUpload(null);
      setError(`The paste was not saved: ${e instanceof Error ? e.message : String(e)}. Nothing was lost on the website — paste again.`);
    }
  }, [sessionId, navigate]);

  const onPasteButton = useCallback(async () => {
    setError(null);
    if (!navigator.clipboard?.read) {
      setError(`This browser does not let pages read the clipboard from a button. ${PERMISSION_HELP}`);
      return;
    }
    try {
      await ingest(await fromClipboardApi());
    } catch (e) {
      setError(e instanceof DOMException && (e.name === "NotAllowedError" || e.name === "SecurityError")
        ? `The browser did not allow reading the clipboard. ${PERMISSION_HELP}`
        : `Could not read the clipboard (${e instanceof Error ? e.message : String(e)}). ${PERMISSION_HELP}`);
    }
  }, [ingest]);

  // Ctrl+V anywhere on this page (outside text fields), and the header's Paste button.
  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (isEditable(e.target) || !e.clipboardData || busy) return;
      e.preventDefault();
      const dt = e.clipboardData;
      void fromDataTransfer(dt).then(ingest);
    };
    const onButton = () => void onPasteButton();
    window.addEventListener("paste", onPaste);
    window.addEventListener(OPEN_PASTE_EVENT, onButton);
    return () => {
      window.removeEventListener("paste", onPaste);
      window.removeEventListener(OPEN_PASTE_EVENT, onButton);
    };
  }, [ingest, onPasteButton, busy]);

  const correct = async (action: string, args: { id?: string; before?: string | null; value?: string } = {}) => {
    if (!session) return;
    try {
      setSession(await correctMagic(session.id, action, args));
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    }
  };

  return (
    <div className="mx-auto max-w-6xl space-y-5 text-ink-100" data-testid="magic-page">
      <PageHeader title="Magic Copy-Paste" jp="転写" actions={
        sessionId && (
          <button className="mv-btn mv-btn-ghost mv-btn-sm" onClick={() => navigate("/magic-paste")} data-testid="magic-all">
            All pasted chapters
          </button>
        )}>
        {sessionId ? null : "Bring a chapter from the web, put it in order, and have it read to you."}
      </PageHeader>

      {/* A. Capture */}
      <section
        className={`rounded-xl border-2 border-dashed border-shu-500/45 bg-shu-950/25 focus:border-shu-400 ${sessionId ? "p-4" : "p-6 text-center sm:p-10 [&>div]:justify-center"}`}
        tabIndex={0}
        aria-label="Paste area"
        data-testid="magic-zone"
      >
        {!sessionId && <Icon name="magic" className="mx-auto mb-3 h-12 w-12 text-shu-400" />}
        <h2 className="mv-display text-2xl text-white sm:text-3xl">{session ? "Add more of this chapter" : "Paste Entire Chapter"}</h2>
        <p className="mt-1 text-sm text-ink-300">
          On the chapter's page, select everything (Ctrl+A) and copy (Ctrl+C). Then click here and press <kbd className="rounded bg-ink-700 px-1">Ctrl+V</kbd>.
          {session ? " New content is added to this chapter; parts already captured are recognised and not added twice." : ""}
        </p>
        <div className="mt-3 flex flex-wrap items-center gap-2">
          <button className="mv-btn mv-btn-primary px-7" onClick={() => void onPasteButton()} disabled={busy} data-testid="magic-paste-button">
            Paste
          </button>
          <span className="max-w-xl text-left text-xs text-ink-400">
            Websites often put only image <em>links</em> on the clipboard, not the images. Those are shown as “not captured”; the MangaVerse browser extension can capture them.
          </span>
        </div>
        {upload && (
          <div className="mt-3" data-testid="magic-upload">
            <div className="text-sm">{upload.label}</div>
            <div className="mv-bar mt-2"><div style={{ width: `${Math.round((upload.done / upload.total) * 100)}%` }} /></div>
          </div>
        )}
        {notice && !error && <p className="mt-2 text-sm text-ink-200" data-testid="magic-notice">{notice}</p>}
        {error && <p className="mt-2 rounded bg-red-900/40 p-2 text-sm text-red-200" role="alert" data-testid="magic-error">{error}</p>}
      </section>

      <CaptureGuide open={!sessionId} />

      {!sessionId && <SessionList sessions={sessions} series={series} onRegroup={() => void refreshList()} onOpen={(id) => navigate(`/magic-paste/${id}`)} onRemove={async (id) => { await deleteMagicSession(id); void refreshList(); }} />}

      {session && (
        <>
          <ChapterInfo s={session} />
          <Workspace s={session} showOriginal={showOriginal} setShowOriginal={setShowOriginal} correct={correct} setSession={setSession} />
          <ReadingWorkspace s={session} correct={correct} />
        </>
      )}
    </div>
  );
}

function SessionList({ sessions, series, onOpen, onRemove, onRegroup }: {
  sessions: MagicSessionSummary[]; series: MagicSeriesGroup[]; onOpen: (id: string) => void; onRemove: (id: string) => void; onRegroup: () => void;
}) {
  const [editing, setEditing] = useState<string | null>(null);
  const byId = new Map(sessions.map((x) => [x.id, x]));
  // Series -> chapters (from the backend). Any chapter not in a group is
  // still listed (in "Not grouped") - nothing is ever hidden.
  const grouped = new Set(series.flatMap((g) => g.chapters));
  const groups: MagicSeriesGroup[] = [...series.map((g) => ({ ...g, chapters: g.chapters.filter((id) => byId.has(id)) })),
    ...(sessions.some((x) => !grouped.has(x.id)) ? [{ series: "Not grouped", known: false, notes: [], chapters: sessions.filter((x) => !grouped.has(x.id)).map((x) => x.id) }] : [])]
    .filter((g) => g.chapters.length);
  // The chapter read last (it still exists): one click back to its saved place.
  const lp = loadLastPlace();
  const last = lp?.kind === "magic" ? sessions.find((x) => x.id === lp.id) : undefined;
  if (!sessions.length) {
    return <p className="text-sm text-ink-400" data-testid="magic-empty">No pasted chapters yet. Paste one above — it is saved on this computer and can be continued later.</p>;
  }
  return (
    <section data-testid="magic-sessions">
      {last && (
        <div className="mv-panel mb-5 flex flex-wrap items-center gap-3 border-l-4 border-l-shu-500 p-4" data-testid="magic-continue">
          <span className="flex-1 text-sm">Continue <b>{last.title}</b>{lp?.detail ? ` · ${lp.detail}` : ""}</span>
          <button className="mv-btn mv-btn-primary" onClick={() => onOpen(last.id)} data-testid="magic-continue-open">▶ Continue</button>
        </div>
      )}
      <h2 className="mv-display mb-3 text-2xl text-white">Pasted chapters</h2>
      {groups.map((g) => (
      <div key={g.series} className="mb-3" data-testid="magic-series" data-series={g.series}>
        <h3 className="mb-2 text-base font-semibold text-kin-300">
          {g.series} <span className="font-normal text-ink-400">· {g.chapters.length} chapter{g.chapters.length === 1 ? "" : "s"}</span>
        </h3>
        {!g.known && <p className="mb-1 text-xs text-ink-400">The titles of these chapters do not say clearly which series they belong to. Use “Series…” to set it.</p>}
        {g.notes.length > 0 && <p className="mb-1 text-xs text-kin-300" data-testid="magic-series-notes">{g.notes.join(" · ")}</p>}
      <ul className="mv-panel divide-y divide-[var(--mv-line)]">
        {g.chapters.map((cid) => byId.get(cid)!).map((x) => (
          <li key={x.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
            {x.grouping?.chapter_number && <span className="rounded bg-ink-700 px-1.5 text-xs" title={x.grouping.why}>Ch. {x.grouping.chapter_number}</span>}
            <button className="text-left font-semibold text-ink-100 hover:text-shu-300" onClick={() => onOpen(x.id)} data-testid="magic-session-open">
              {x.title}
            </button>
            <span className="text-xs text-ink-400">
              {x.counts ? `${x.counts.images} images · ${x.counts.text_blocks} text blocks` : "empty"}
              {x.progress?.block ? " · reading in progress" : ""}
              {x.receiving ? " · a paste was interrupted" : ""}
            </span>
            <button className="ml-auto text-xs text-ink-400 hover:text-red-300" onClick={() => { if (confirm(`Remove "${x.title}" from this list? (It is moved to data/magic_paste/_removed, not erased.)`)) onRemove(x.id); }}>
              Remove
            </button>
            <button className="text-xs text-ink-400 hover:text-kin-200" onClick={() => setEditing(editing === x.id ? null : x.id)} data-testid="magic-regroup">
              Series…
            </button>
            {editing === x.id && <GroupingEditor s={x} onDone={() => { setEditing(null); onRegroup(); }} />}
          </li>
        ))}
      </ul>
      </div>
      ))}
    </section>
  );
}

/** The owner's own series / chapter number for one chapter (wins over the title). */
function GroupingEditor({ s, onDone }: { s: MagicSessionSummary; onDone: () => void }) {
  const [name, setName] = useState(s.grouping?.series ?? "");
  const [num, setNum] = useState(s.grouping?.chapter_number ?? "");
  const [err, setErr] = useState<string | null>(null);
  const saveIt = async (n: string, c: string) => {
    try { await setMagicGrouping(s.id, n, c); onDone(); } catch (e) { setErr(e instanceof Error ? e.message : String(e)); }
  };
  return (
    <div className="flex w-full flex-wrap items-center gap-2 text-xs" data-testid="magic-grouping-editor">
      <input className="rounded bg-ink-900 px-2 py-1" value={name} onChange={(e) => setName(e.target.value)} placeholder="Series name" aria-label="Series name" />
      <input className="w-20 rounded bg-ink-900 px-2 py-1" value={num} onChange={(e) => setNum(e.target.value)} placeholder="Chapter" aria-label="Chapter number" inputMode="decimal" />
      <button className="rounded bg-shu-600 px-2 py-1 text-white" onClick={() => void saveIt(name, num)}>Save</button>
      {s.grouping?.by === "owner" && <button className="rounded px-2 py-1 text-ink-300" onClick={() => void saveIt("", "")}>Use the title's</button>}
      <span className="text-ink-400">{s.grouping ? `Now: ${s.grouping.by === "owner" ? "set by you" : s.grouping.why}` : ""}</span>
      {err && <span className="text-red-300">{err}</span>}
    </div>
  );
}

function ChapterInfo({ s }: { s: MagicSession }) {
  const c = s.counts;
  const lay = s.layout;
  const row = (k: string, v: string | null | undefined) => (
    <div className="flex gap-2"><dt className="w-36 shrink-0 text-ink-400">{k}</dt><dd>{v || <span className="text-ink-500">not stated in the capture</span>}</dd></div>
  );
  return (
    <section className="mv-panel p-4 sm:p-5" data-testid="magic-info">
      <h2 className="mv-display mb-3 text-2xl text-white">Chapter</h2>
      <dl className="grid gap-1 text-sm md:grid-cols-2">
        {row("Title", s.info?.title || s.title)}
        {row("Series", s.info?.series)}
        {row("Chapter number", s.info?.chapter_number)}
        {row("Source site", s.info?.site)}
        {row("Language", s.language ? `${languageName(s.language)} (detected from the text)` : null)}
        {row("Content type", lay?.kind_label ? `${lay.kind_label}${lay.confidence != null ? ` (confidence ${Math.round(lay.confidence * 100)}%)` : ""}` : null)}
        {row("Images", c ? `${c.images} captured${c.image_links_not_captured ? `, ${c.image_links_not_captured} not captured (links only)` : ""}` : null)}
        {row("Text blocks", c ? `${c.text_blocks} (${c.text_chars.toLocaleString("en")} characters)` : null)}
        <div className="flex gap-2" data-testid="magic-completeness">
          <dt className="w-36 shrink-0 text-ink-400">Completeness</dt>
          <dd className={s.completeness?.status === "complete_as_far_as_known" ? "text-green-300" : "text-kin-300"}>
            {STATUS_LABEL[s.completeness?.status ?? ""] ?? "unknown"}
          </dd>
        </div>
      </dl>
      {lay?.reason && <p className="mt-2 text-xs text-ink-400">Layout evidence: {lay.reason}</p>}
      <CaptureReport s={s} />
    </section>
  );
}

const MISSING_LABEL: Record<string, string> = {
  not_loaded: "had not loaded on the page", broken: "missing or broken on the site", http_error: "refused by the site",
  placeholder: "only an empty placeholder was shown", blocked_cross_site: "blocked (from another site)", canvas_protected: "protected canvas", canvas_empty: "empty canvas",
  frame_other_site: "inside a frame from another site", too_large: "larger than 30 MB", not_image: "not an image",
  stopped: "capture stopped first", over_limit: "over the size limit", reference_only: "link only (not the picture itself)",
  unavailable: "unavailable", other: "could not be read", timeout: "download too slow", network: "network problem",
  needs_interaction: "needs a click on the website", no_permission: "capture permission unavailable",
  unknown: "could not be read (reason unknown)",
};
// Plain words that never suggest more than was checked: "no missing pages
// detected" is not "every page captured" (the website's page total is unknown).
const SITE_LABEL: Record<string, string> = { compatible: "No restrictions seen", partially_compatible: "Some pictures restricted", restricted: "Pictures restricted" };
const CHAPTER_LABEL: Record<string, string> = { complete: "No missing pages detected (the website's page total is not known)",
  incomplete: "Pages missing", possibly_incomplete: "Some pages may be missing" };
const STATUS_COLOUR: Record<string, string> = {
  compatible: "text-green-300", complete: "text-green-300", partially_compatible: "text-kin-300", incomplete: "text-kin-300",
  possibly_incomplete: "text-kin-300", restricted: "text-red-300",
};
const positions = (p: number[]) => `${p.slice(0, 20).join(", ")}${p.length > 20 ? ", …" : ""}`;

/** Website compatibility + chapter completeness as observed, each problem
 *  with its reason and what to do, and how to retry the missing pictures. */
function CompatibilityReport({ s }: { s: MagicSession }) {
  const r = s.compatibility;
  if (!r) return null;
  const http = /^https?:\/\//i.test(s.source_url ?? "") ? s.source_url! : null;
  return (
    <div className="mt-2 rounded border border-ink-700 p-2 text-sm" data-testid="magic-compat" data-site={r.site} data-chapter={r.chapter}>
      <p>
        Capture finished · Website access: <b className={STATUS_COLOUR[r.site]}>{SITE_LABEL[r.site] ?? r.site}</b>
        {" · "}Pages: <b className={STATUS_COLOUR[r.chapter]}>{CHAPTER_LABEL[r.chapter] ?? r.chapter}</b>
        {r.images_screen > 0 && <span className="text-ink-400"> · {r.images_screen} picture(s) copied from the screen (as displayed)</span>}
      </p>
      {r.headline && <p className="mt-1 text-kin-200" data-testid="magic-compat-headline">{r.headline}</p>}
      {r.images_unique != null && (
        <p className="mt-1 text-ink-300" data-testid="magic-compat-counts">
          {r.images_detected} pictures found · {r.images_captured - r.images_screen} captured as original data · {r.images_screen} copied from the screen
          {" · "}{r.images_unique} different pictures stored{r.repeats_kept ? ` · ${r.repeats_kept} shown again in the chapter (kept)` : ""}
          {r.accidental_removed ? ` · ${r.accidental_removed} accidental duplicate record(s) removed` : ""}
          {r.needs_user_action ? ` · ${r.needs_user_action} need a click on the website` : ""}
          {r.images_restricted ? ` · ${r.images_restricted} blocked by the website or browser` : ""}
          {r.images_blank ? ` · ${r.images_blank} empty (a placeholder or blank area — not counted as captured)` : ""}
        </p>
      )}
      {r.images_missing > 0 && (
        <p className="mt-1" data-testid="magic-missing-positions">
          {r.images_missing} of {r.images_detected} pictures are missing — picture {positions(r.missing_positions)}. They keep their places in the chapter (shown as “not captured”).
        </p>
      )}
      {r.problems.length > 0 && (
        <ul className="mt-1 space-y-1">
          {r.problems.map((p) => (
            <li key={p.code} data-problem={p.code}>
              <b>{p.title}{p.count ? ` (${p.count})` : ""}:</b> {p.why}
              <div className="text-ink-300">What to do: {p.suggestion}</div>
            </li>
          ))}
        </ul>
      )}
      {r.images_missing > 0 && (
        <p className="mt-1 text-ink-300" data-testid="magic-retry-help">
          To retry only the missing pictures: open {http ? <a className="underline" href={http} target="_blank" rel="noopener noreferrer">the chapter page</a> : "the chapter page"} in Chrome,
          {" "}click the MangaVerse icon in the toolbar and press “Retry missing images”. Pictures already captured are kept; each recovered picture fills its own place.
        </p>
      )}
      <p className="mt-1 text-xs text-ink-400">{r.note}</p>
      <CaptureDetails s={s} />
    </div>
  );
}

const METHOD_LABEL: Record<string, string> = { original: "original file", page_copy: "copy of the displayed picture",
  screen: "copied from the screen", converted: "converted to PNG" };

/** Per picture, in chapter order: how it was captured and what the capture
 *  recorded (position in the page, layers merged, size, content fingerprint). */
function CaptureDetails({ s }: { s: MagicSession }) {
  const by = new Map(s.blocks.map((b) => [b.id, b]));
  const pics = (s.reconstruction?.order ?? []).map((id) => by.get(id)).filter((b): b is MagicBlock => !!b && (b.kind === "image" || b.kind === "image_ref"));
  if (!pics.length) return null;
  return (
    <details className="mt-1 text-xs text-ink-300" data-testid="magic-capture-details">
      <summary className="cursor-pointer text-ink-400">Capture details for each picture</summary>
      <ol className="mt-1 list-decimal space-y-0.5 pl-6">
        {pics.map((b) => {
          const d = b.capture_diag;
          const im = b.image;
          return (
            <li key={b.id} data-capture-row={b.id}>
              {im ? (b.blank ? "empty (placeholder or blank area)" : METHOD_LABEL[b.capture_method ?? "original"] ?? b.capture_method)
                : `missing — ${MISSING_LABEL[b.missing_reason ?? ""] ?? b.missing_reason ?? "not captured"}`}
              {im && ` · ${im.w}×${im.h} · ${im.sha.slice(0, 10)}`}
              {d?.doc && ` · at ${d.doc[1]} px down the page`}
              {d?.layers ? ` · ${d.layers} stacked layer(s) merged` : ""}
              {d?.vanished ? " · the website had removed it from the page (found by its position)" : ""}
              {d?.shot ? ` · screen copy in ${d.shot.slices} slice(s) at ${d.shot.scale}× ` : ""}
            </li>
          );
        })}
      </ol>
    </details>
  );
}

/** Before capturing: what tends to work, what may not, and what to do.
 *  General guidance only - no website is named as compatible (none is
 *  claimed without being tested). */
function CaptureGuide({ open }: { open: boolean }) {
  return (
    <details className="rounded-lg bg-ink-800/60 p-3 text-sm" open={open} data-testid="magic-guide">
      <summary className="cursor-pointer font-semibold">Which websites work? (read before capturing)</summary>
      <div className="mt-2 grid gap-3 md:grid-cols-3">
        <div>
          <h3 className="font-medium text-green-300">What works best</h3>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-ink-300">
            <li>Public manga, manhwa, manhua and comic readers where the pages are shown normally in the browser.</li>
            <li>Pages that load as ordinary pictures in the page.</li>
            <li>Chapters where scrolling loads the next pages and they stay visible long enough to be captured.</li>
            <li>Websites that do not block access to their pictures or copying what is shown on screen.</li>
          </ul>
        </div>
        <div>
          <h3 className="font-medium text-kin-300">Possible limitations</h3>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-ink-300">
            <li>Websites that refuse picture requests (for example HTTP 403) or block image access.</li>
            <li>DRM-protected or encrypted readers, paywalled or login-only content.</li>
            <li>Readers inside frames from another site, protected canvases or restricted image delivery.</li>
            <li>Pages that never finish loading or are never shown in the browser.</li>
            <li>Readers that remove pages before they can be captured.</li>
          </ul>
        </div>
        <div>
          <h3 className="font-medium text-shu-200">Practical advice</h3>
          <ul className="mt-1 list-disc space-y-0.5 pl-5 text-ink-300">
            <li>Try a free, public reader with normally displayed pages and ordinary scrolling first.</li>
            <li>Open the extension from Chrome's toolbar icon with the chapter tab in front, and keep it in front until it says “Sent”.</li>
            <li>If a website blocks capture, try another permitted reader — MangaVerse never bypasses a website's restrictions.</li>
          </ul>
        </div>
      </div>
      <p className="mt-2 text-xs text-ink-400">
        “Copied from the screen” means the pixels your browser displayed were captured, so quality depends on how large and sharp the page was shown.
        Compatibility varies by website and even by chapter; no extension can guarantee that every website or every page will work.
        “Capture finished” means the capture ran to the end — it is not proof that every page of the chapter was captured.
      </p>
    </details>
  );
}

/** What the capture actually delivered: pictures as data vs. only a link /
 *  blocked / missing, duplicates, reading-order confidence, capture status. */
function CaptureReport({ s }: { s: MagicSession }) {
  const c = s.counts;
  if (!c || c.images_detected == null) return null;
  const missing = Object.entries(c.images_missing_by_reason ?? {}).filter(([, n]) => n > 0);
  const ops = s.ops ?? [];
  const interrupted = ops.some((o) => o.status === "receiving");
  const cap = ops.map((o) => o.capture).filter(Boolean);
  const furniture = cap.reduce((n, x) => n + (x?.furniture ?? 0), 0);
  const conf = s.reconstruction?.order_confidence;
  return (
    <div className="mt-3 rounded bg-ink-900/50 p-2 text-sm" data-testid="magic-capture-report">
      <h3 className="mb-1 font-semibold">Capture report</h3>
      <ul className="grid gap-0.5 md:grid-cols-2">
        <li data-count="detected">Images detected: {c.images_detected}</li>
        <li data-count="as-data" className={c.images_as_data === c.images_detected ? "text-green-300" : ""}>
          Captured as actual image data: {c.images_as_data}{c.images_reencoded ? ` (${c.images_reencoded} copied from the displayed picture)` : ""}
        </li>
        {missing.map(([k, n]) => (
          <li key={k} className="text-kin-300" data-count={`missing-${k}`}>Not captured — {MISSING_LABEL[k] ?? k}: {n}</li>
        ))}
        {(c.duplicates ?? 0) > 0 && <li data-count="duplicates">Repeated pictures (kept, flagged): {c.duplicates}</li>}
        <li data-count="text">Text blocks: {c.text_blocks}</li>
        {conf != null && <li data-count="order">Reading-order confidence: {Math.round(conf * 100)}%</li>}
        {furniture > 0 && <li className="text-ink-400">Page furniture left out (menus, ads, comments…): {furniture}</li>}
        <li data-count="status" className={interrupted ? "text-kin-300" : ""}>
          Capture status: {interrupted ? "interrupted — some parts never arrived (capture again or press Resume in the extension)" : `complete (${ops.length} capture${ops.length === 1 ? "" : "s"})`}
        </li>
        {(c.images_screen ?? 0) > 0 && <li data-count="screen">Copied from the screen (as displayed): {c.images_screen}</li>}
        {(c.images_recovered ?? 0) > 0 && <li data-count="recovered">Recovered by “Retry missing images”: {c.images_recovered}</li>}
      </ul>
      <CompatibilityReport s={s} />
    </div>
  );
}

function blockLabel(b: MagicBlock): string {
  if (b.kind === "heading") return `Heading: ${b.text}`;
  if (b.kind === "text") return b.text ?? "";
  if (b.kind === "image") return `Image ${b.image?.w ?? "?"}×${b.image?.h ?? "?"}${b.image?.name ? ` · ${b.image.name}` : ""}`;
  return `Image not captured${b.url ? ` · ${b.url}` : ""}`;
}

const pct = (x: number | null | undefined) => (x == null ? "?" : `${Math.round(x * 100)}%`);
const DIR_LABEL: Record<string, string> = { rtl: "right to left", ltr: "left to right", ttb: "top to bottom" };

/** Analyse every captured picture (OCR + inside order), one at a time with
 *  real progress. Results are cached by image, so stopping and starting again
 *  continues where it left off. */
function AnalysePictures({ s, setSession }: { s: MagicSession; setSession: (x: MagicSession) => void }) {
  const images = s.blocks.filter((b) => b.kind === "image");
  const [langChoice, setLang] = useState<string | null>(null);
  const lang = langChoice ?? pictureOcrLang(s);
  const [prog, setProg] = useState<{ done: number; total: number } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const stopRef = useRef(false);
  if (!images.length) return null;
  const run = async () => {
    stopRef.current = false;
    setErr(null);
    try {
      await setMagicAnalysis(s.id, lang); // remembers the language (a checkpoint)
      for (let i = 0; i < images.length; i++) {
        if (stopRef.current) break;
        setProg({ done: i, total: images.length });
        await analysePicture(s.id, images[i].id, lang);
      }
      setProg({ done: images.length, total: images.length });
      setSession(await setMagicAnalysis(s.id, lang));
    } catch (e) {
      setErr(`Picture analysis stopped: ${e instanceof Error ? e.message : String(e)}. Press Analyse again to continue (finished pictures are kept).`);
    } finally {
      setProg(null);
    }
  };
  return (
    <div className="mb-3 flex flex-wrap items-center gap-2 text-sm" data-testid="magic-analyse-box">
      <button className="rounded bg-ink-700 px-2 py-1 hover:bg-ink-600 disabled:opacity-50" disabled={!!prog} onClick={() => void run()} data-testid="magic-analyse">
        {s.analysis ? "Analyse pictures again" : "Analyse pictures"} (local OCR, reading order inside each picture)
      </button>
      <select className="rounded bg-ink-700 px-1" value={lang} onChange={(e) => setLang(e.target.value)} aria-label="Text language inside the pictures" data-testid="magic-analyse-lang">
        <option value={AUTO_OCR}>Automatic (each picture)</option>
        {(lang === AUTO_OCR || OCR_LANG_OPTIONS.some((o) => o.value === lang) ? OCR_LANG_OPTIONS : [{ value: lang, label: "several languages" }, ...OCR_LANG_OPTIONS]).map((o) => (
            <option key={o.value} value={o.value}>{o.label}</option>))}
      </select>
      {prog && (
        <span className="flex items-center gap-2" data-testid="magic-analyse-progress">
          {prog.done} of {prog.total} pictures…
          <button className="rounded bg-ink-700 px-2" onClick={() => { stopRef.current = true; }}>Stop</button>
        </span>
      )}
      {s.analysis && !prog && <span className="text-xs text-ink-400">analysed ({s.analysis.ocr_lang === AUTO_OCR ? "automatic" : s.analysis.ocr_lang})</span>}
      {err && <span className="text-kin-300" role="alert">{err}</span>}
    </div>
  );
}

/** What is inside one picture: OCR blocks in reading order, numbered on the
 *  picture, with kinds and confidences. An uncertain order can be checked by
 *  AI (one targeted request; the answer may only reorder these blocks). */
function PictureInside({ s, b, aiAvailable, setSession }: { s: MagicSession; b: MagicBlock; aiAvailable: boolean | null; setSession: (x: MagicSession) => void }) {
  const lang = pictureOcrLang(s);
  const [d, setD] = useState<PictureAnalysis | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [aiMsg, setAiMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const load = useCallback(() => analysePicture(s.id, b.id, lang).then(setD).catch((e) => setErr(String(e instanceof Error ? e.message : e))), [s.id, b.id, lang]);
  useEffect(() => { void load(); }, [load]);
  if (err) return <p className="text-sm text-kin-300">{err}</p>;
  if (!d) return <p className="text-sm text-ink-400" data-testid="magic-inside-loading">Reading the picture…</p>;
  const lay = d.layout;
  const blocks = lay?.blocks ?? [];
  const ai = d.ai_order;
  const shown = ai?.accepted ? ai.order.map((n) => blocks.find((x) => x.order === n)!).filter(Boolean) : blocks;
  const uncertain = !!lay && (lay.order_confidence < 0.6 || lay.uncertain.length > 0);
  const W = b.image?.w || 1;
  const H = b.image?.h || 1;
  return (
    <div className="mt-2 grid gap-3 rounded bg-ink-900/60 p-2 md:grid-cols-[minmax(0,240px)_1fr]" data-testid="magic-inside">
      <div className="relative">
        <img src={magicImageUrl(s.id, b.image!.sha)} alt="" className="block w-full rounded" />
        {shown.map((x, i) => (
          <span key={x.order} className="absolute rounded border border-shu-400 bg-shu-600/80 px-1 text-[10px] font-bold text-white"
            style={{ left: `${(x.box[0] / W) * 100}%`, top: `${(x.box[1] / H) * 100}%` }}>{i + 1}</span>
        ))}
      </div>
      <div className="text-sm">
        {!lay || !blocks.length ? <p className="text-ink-400">No text found in this picture{d.notes?.length ? ` (${d.notes[0]})` : ""}.</p> : (
          <>
            <p className="mb-1 text-xs text-ink-400" data-testid="magic-inside-summary">
              {blocks.length} text block{blocks.length === 1 ? "" : "s"} · {lay.method} · order confidence {pct(lay.order_confidence)}
              {lay.vertical_text_blocks ? ` · ${lay.vertical_text_blocks} vertical` : ""} · order: {d.order_source === "ai" ? "checked by AI" : "local analysis"}
            </p>
            <ol className="space-y-0.5">
              {shown.map((x, i) => (
                <li key={x.order} className="flex gap-2"><span className="w-5 text-right text-ink-500">{i + 1}</span>
                  <span className="flex-1">{x.text}</span>
                  <span className="shrink-0 text-xs text-ink-500" title={x.kind_reason}>{ROLE_LABEL[x.kind] ?? x.kind} {pct(x.kind_confidence)}</span></li>
              ))}
            </ol>
            {lay.uncertain.map((u, i) => <p key={i} className="mt-1 text-xs text-kin-300">⚠ blocks {u.blocks.join(", ")}: {u.why}</p>)}
            {ai && <p className="mt-1 text-xs text-ink-300" data-testid="magic-ai-order-result">AI check ({pct(ai.confidence)}): {ai.why || "no reason given"} — {ai.accepted ? (ai.changed ? "order changed" : "order confirmed") : "not used (confidence too low); the local order is kept"}</p>}
            {uncertain && !ai && (
              <button className="mt-2 rounded bg-shu-700 px-2 py-1 text-xs hover:bg-shu-600 disabled:opacity-50" disabled={busy || aiAvailable === false}
                onClick={async () => {
                  setBusy(true); setAiMsg(null);
                  try {
                    const r = await askAiOrder(s.id, b.id, lang);
                    if (!r.ok) setAiMsg(r.error ?? r.error_code ?? "failed");
                    else { await load(); setSession(await getMagicSession(s.id)); }
                  } catch (e) { setAiMsg(String(e instanceof Error ? e.message : e)); } finally { setBusy(false); }
                }} data-testid="magic-ai-order">
                {aiAvailable === false ? "AI not set up" : "Ask AI to check this order (sends this picture to Gemini)"}
              </button>
            )}
            {aiMsg && <p className="mt-1 text-xs text-kin-300" role="alert">{aiMsg}</p>}
          </>
        )}
      </div>
    </div>
  );
}

function Workspace({ s, showOriginal, setShowOriginal, correct, setSession }: {
  s: MagicSession; showOriginal: boolean; setShowOriginal: (v: boolean) => void;
  correct: (action: string, args?: { id?: string; before?: string | null; value?: string }) => void;
  setSession: (x: MagicSession) => void;
}) {
  const rec = s.reconstruction;
  const by = useMemo(() => new Map(s.blocks.map((b) => [b.id, b])), [s.blocks]);
  const [inside, setInside] = useState<string | null>(null);
  const [aiAvailable, setAiAvailable] = useState<boolean | null>(null);
  useEffect(() => { void getAiStoryStatus().then((st) => setAiAvailable(st.available)); }, []);
  if (!rec) return null;
  const assoc = rec.associations ?? {};
  const pos = new Map(rec.order.map((id, i) => [id, i + 1]));
  const lay = rec.layout;
  const skipped = new Set(rec.skipped);
  const flagsFor = new Map<string, string[]>();
  for (const f of rec.flags) for (const id of f.blocks) flagsFor.set(id, [...(flagsFor.get(id) ?? []), f.why]);
  const order = showOriginal ? s.blocks.map((b) => b.id) : rec.order;
  const ops = s.ops ?? [];
  return (
    <section className="mv-panel p-4 sm:p-5" data-testid="magic-workspace">
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <h2 className="mv-display text-2xl text-white">Reconstruction</h2>
        <label className="ml-auto flex items-center gap-1 text-sm">
          <input type="checkbox" checked={showOriginal} onChange={(e) => setShowOriginal(e.target.checked)} data-testid="magic-original" />
          show original captured order
        </label>
      </div>
      {ops.length > 0 && (
        <ul className="mb-2 space-y-0.5 text-xs text-ink-400" data-testid="magic-ops">
          {ops.map((o) => (
            <li key={o.op}>
              Paste {o.op} ({o.via}): {o.counts.added} added{o.counts.already_captured ? `, ${o.counts.already_captured} already captured (not added twice)` : ""}
              {o.counts.links_filled ? `, ${o.counts.links_filled} missing image(s) filled in` : ""}
              {o.lazy_not_loaded ? `, ${o.lazy_not_loaded} image(s) had not loaded on the page` : ""}
              {o.status === "receiving" ? " — interrupted: paste again to add the rest" : ""}
              {o.notes.map((n) => ` · ${n}`)}
            </li>
          ))}
        </ul>
      )}
      {rec.flags.length > 0 ? (
        <ul className="mb-3 space-y-1 text-sm" data-testid="magic-flags">
          {rec.flags.map((f, i) => (
            <li key={i} className={f.severity === "warn" ? "text-kin-300" : "text-ink-300"} data-flag={f.type}>
              {f.severity === "warn" ? "⚠ " : "ℹ "}{f.why}{f.blocks.length ? ` (${f.blocks.length} item${f.blocks.length === 1 ? "" : "s"})` : ""}
              {(f.type === "duplicate_exact" || f.type === "duplicate_similar") && f.blocks[1] && (
                // The user decides: an intentional repeat (cover, recap) or an accidental one.
                <button className="ml-2 rounded bg-ink-700 px-1.5 text-xs hover:bg-ink-600" data-testid="magic-dup-toggle"
                  onClick={() => correct(skipped.has(f.blocks[1]) ? "unskip" : "skip", { id: f.blocks[1] })}>
                  {skipped.has(f.blocks[1]) ? "Keep the repeat" : "Skip the repeat"}
                </button>
              )}
            </li>
          ))}
        </ul>
      ) : (
        <p className="mb-3 text-sm text-ink-400">No problems found.</p>
      )}
      <details className="mb-3 rounded bg-ink-900/40 p-2 text-sm" data-testid="magic-order-evidence" open={(rec.order_confidence ?? 1) < 0.6}>
        <summary className="cursor-pointer">
          Reading order: confidence {pct(rec.order_confidence)} · direction {DIR_LABEL[lay.direction] ?? lay.direction}
          {lay.direction_set_by_user ? " (set by you)" : lay.direction_confidence != null ? ` (${pct(lay.direction_confidence)})` : ""}
        </summary>
        <ul className="mt-1 space-y-0.5 text-xs text-ink-300">
          {(rec.order_evidence ?? []).map((e, i) => (
            <li key={i} data-basis={e.basis}>{e.blocks.length ? `${pct(e.confidence)} · ${e.basis}: ${e.why} (${e.blocks.length} item${e.blocks.length === 1 ? "" : "s"})` : `ℹ ${e.why}`}</li>
          ))}
          {(lay.direction_evidence ?? []).map((e, i) => (
            <li key={`d${i}`} className="text-ink-400" data-direction-source={e.source}>direction · {e.source} → {DIR_LABEL[e.says] ?? e.says}: {e.why}</li>
          ))}
          {!(rec.order_evidence ?? []).length && !(lay.direction_evidence ?? []).length && <li>The captured order is used; nothing contradicts it.</li>}
        </ul>
      </details>
      <AnalysePictures s={s} setSession={setSession} />
      <div className="mb-2 flex flex-wrap gap-2 text-sm">
        <label>Layout{" "}
          <select className="rounded bg-ink-700 px-1" value={rec.layout.view} onChange={(e) => correct("view", { value: e.target.value })} data-testid="magic-view">
            <option value="flow">text with pictures</option>
            <option value="strip">vertical strip (webtoon)</option>
            <option value="pages">one page at a time</option>
          </select>
        </label>
        <label>Page order{" "}
          <select className="rounded bg-ink-700 px-1" value={rec.layout.direction} onChange={(e) => correct("direction", { value: e.target.value })} data-testid="magic-direction">
            <option value="ltr">left to right</option>
            <option value="rtl">right to left (manga)</option>
          </select>
        </label>
        {(s.corrections.moves.length > 0 || s.corrections.skipped.length > 0) && (
          <button className="rounded bg-ink-700 px-2 hover:bg-ink-600" onClick={() => correct("reset")}>Undo my corrections</button>
        )}
      </div>
      <ol className="max-h-80 space-y-1 overflow-y-auto text-sm" data-testid="magic-blocks">
        {order.map((id, i) => {
          const b = by.get(id);
          if (!b) return null;
          return (
            <li key={id} className={`flex items-start gap-2 rounded p-1 ${skipped.has(id) ? "opacity-40" : ""} ${b.kind === "image_ref" ? "bg-kin-900/20" : "bg-ink-900/40"}`} data-block={id} data-kind={b.kind}>
              <span className="w-8 shrink-0 text-right text-ink-500">{i + 1}</span>
              {b.kind === "image" && b.image && <img src={magicImageUrl(s.id, b.image.sha)} alt="" className="h-12 w-10 shrink-0 rounded object-cover" loading="lazy" />}
              <div className="min-w-0 flex-1">
                <div className="truncate">{blockLabel(b)}</div>
                <div className="text-xs text-ink-500">
                  {b.kind === "text" && b.role ? `${ROLE_LABEL[b.role] ?? b.role}${b.speaker_in_text ? ` (${b.speaker_in_text}, named in the text)` : ""} · ${b.role_reason} (confidence ${pct(b.role_confidence)})` : ""}
                  {assoc[id] ? <span data-testid="magic-assoc"> · with picture {pos.get(assoc[id])}</span> : null}
                  {b.note ? ` ${b.note}` : ""}
                  {(flagsFor.get(id) ?? []).map((w) => ` · ${w}`)}
                </div>
              </div>
              {!showOriginal && (
                <span className="flex shrink-0 gap-1">
                  <button title="Move up" className="rounded bg-ink-700 px-1.5 hover:bg-ink-600 disabled:opacity-30" disabled={i === 0} onClick={() => correct("move", { id, before: order[i - 1] })}>↑</button>
                  <button title="Move down" className="rounded bg-ink-700 px-1.5 hover:bg-ink-600 disabled:opacity-30" disabled={i >= order.length - 1} onClick={() => correct("move", { id, before: order[i + 2] ?? null })}>↓</button>
                  {b.kind === "image" && (
                    <button className="rounded bg-ink-700 px-1.5 text-xs hover:bg-ink-600" onClick={() => setInside(inside === id ? null : id)} data-testid="magic-inside-btn">inside</button>
                  )}
                  <button className="rounded bg-ink-700 px-1.5 text-xs hover:bg-ink-600" onClick={() => correct(skipped.has(id) ? "unskip" : "skip", { id })} data-testid="magic-skip">
                    {skipped.has(id) ? "keep" : "skip"}
                  </button>
                </span>
              )}
            </li>
          );
        })}
      </ol>
      {inside && by.get(inside)?.kind === "image" && (
        <PictureInside key={`${inside}|${s.analysis?.ocr_lang ?? ""}`} s={s} b={by.get(inside)!} aiAvailable={aiAvailable} setSession={setSession} />
      )}
    </section>
  );
}

type Unit = MagicBlock;

function ReadingWorkspace({ s }: { s: MagicSession; correct: unknown }) {
  const { speak, stop, pause, resume, state, lang, setLang, engine, prefetch, voiceSeconds, setNarrationPage, setMagicPronunciations } = useNarration();
  // Not a library book: no other book's page, pronunciations or character
  // voices apply here (as in Books), and the voice prepared ahead below is
  // asked for in exactly the context it is later spoken in.
  // Names in this chapter are said the way their language says them, by the
  // same pronunciation layer every reader uses (refreshed as narration arrives).
  useEffect(() => {
    setNarrationPage(null, null);
    void setMagicPronunciations(s.id);
  }, [setNarrationPage, setMagicPronunciations, s.id]);
  const { language, setLanguage } = useLanguage();
  // Same rule as Books and Story Mode: browser narration follows the app language.
  useEffect(() => {
    if (engine === "browser" && lang !== language) setLang(language);
  }, [engine, language, lang, setLang]);
  const rec = s.reconstruction;
  const units: Unit[] = useMemo(() => {
    if (!rec) return [];
    const by = new Map(s.blocks.map((b) => [b.id, b]));
    const skip = new Set(rec.skipped);
    return rec.order.filter((id) => !skip.has(id)).map((id) => by.get(id)).filter((b): b is Unit => !!b);
  }, [s.blocks, rec]);
  const [current, setCurrent] = useState<string | null>(s.progress?.block ?? null);
  const [mode, setMode] = useState<"auto" | "manual">(s.progress?.mode ?? "auto");
  // The listener's own choice for this chapter; null = not chosen. Then AI is
  // used when it is set up and allowed (key and picture consent in Settings) and
  // the chapter can only be read aloud after translation (25 Dec: it was off, and
  // a Chinese chapter ran past 22 pages without a word). Same language: off, its
  // own text is read, free and local, as before.
  const [aiChoice, setAiChoice] = useState<boolean | null>(s.progress && s.progress.ai_chosen !== false ? s.progress.ai : null);
  const [aiAvailable, setAiAvailable] = useState<boolean | null>(null);
  const [reading, setReading] = useState(false);
  const [status, setStatus] = useState<string | null>(null);
  // Where narration stopped because a step failed (translation, reading a
  // picture with AI, or the voice): Retry continues from exactly there.
  // ``shared`` = a problem of Gemini, the key or the connection: it goes away
  // as soon as that is over, and after a refresh the AI status says whether it
  // still is one. The others (this picture, the voice) are kept in this
  // browser until they are solved.
  type Failure = { stage: "translation" | "picture" | "audio"; at: string; message: string; shared?: boolean };
  const problemPlace = `magic:${s.id}`;
  const [failure, setFailureState] = useState<Failure | null>(() => {
    const p = loadProblem(problemPlace);
    if (!p) return null;
    const u = units.find((x) => x.id === p.at);
    if (!u) { clearProblem(problemPlace); return null; }
    return { stage: p.kind === "voice" ? "audio" : u.kind === "image" ? "picture" : "translation", at: p.at, message: p.message };
  });
  const setFailure = useCallback((f: Failure | null) => {
    if (f && !f.shared) saveProblem(problemPlace, { kind: f.stage === "audio" ? "voice" : "page", at: f.at, message: f.message });
    else clearProblem(problemPlace);
    setFailureState(f);
  }, [problemPlace]);
  const geminiCleared = () => { if (failure?.shared) setFailure(null); };
  // A temporary Gemini problem being waited out (place kept, asked again by itself).
  const [recovery, setRecovery] = useState<RecoveryWait | null>(null);
  // What the listener is waiting for right now (shown with its real stage).
  const [waitingFor, setWaitingFor] = useState<{ item: string; what: string } | null>(null);
  const onWaitFor = (item: string) => (w: RecoveryWait | null) => {
    setRecovery(w);
    if (w) timeline("retry_wait", item, { seconds: (w.until - Date.now()) / 1000, code: w.held ? "not_sent" : w.code });
  };
  const [notSpoken, setNotSpoken] = useState<{ id: string; why: string }[]>([]);
  const [spokenNow, setSpokenNow] = useState<string | null>(null);
  // Checks saved with the picture being spoken (backend warning_list).
  const [checksNow, setChecksNow] = useState<string[]>([]);
  // The user's own choice (here, or Analyse pictures) is kept; otherwise every picture is read in
  // the language found in it. The chapter's language only says whether AI is needed at all.
  const [ocrChoice, setOcrLang] = useState<string | null>(null);
  const ocrLang = ocrChoice ?? pictureOcrLang(s);
  const target: AppLanguage = isAppLanguage(lang) ? lang : "en";
  const translationNeeded = needsAi(target, ocrLang === AUTO_OCR ? chapterOcrLang({ ...s, analysis: null }) : ocrLang, units.some((u) => u.kind === "text" || u.kind === "heading") ? s.language : null,
    units.some((u) => u.kind === "image"));
  const ai = aiChoice ?? (translationNeeded && aiAvailable === true);
  // Reading stands at a part that only AI could read aloud, and AI is off.
  const [aiNeeded, setAiNeeded] = useState<{ at: string; why: string } | null>(null);
  const passUnreadRef = useRef(false); // the listener chose to go on without those parts
  useEffect(() => { setAiNeeded(null); passUnreadRef.current = false; }, [target, ocrLang]);
  // Local picture preparation (text recognition + layout, no AI) in the
  // background from the current place, so a picture's narration does not wait
  // ~1-2 s for it. Follows the place (debounced) and stops when leaving.
  const prepFrom = useMemo(() => {
    const i = Math.max(0, units.findIndex((u) => u.id === current));
    return units.slice(i).find((u) => u.kind === "image")?.id ?? null;
  }, [units, current]);
  const hasPictures = units.some((u) => u.kind === "image");
  useEffect(() => {
    if (!hasPictures) return;
    const t = window.setTimeout(() => { void prepareMagicPictures(s.id, ocrLang, prepFrom, ai ? target : null).catch(() => undefined); }, 400);
    return () => window.clearTimeout(t);
  }, [s.id, ocrLang, prepFrom, hasPictures, ai, target]);
  useEffect(() => () => stopMagicPictures(s.id), [s.id]);
  // Page display like the Manga Reader's single page: the picture fits the
  // screen space left under the (sticky) controls, keeps its shape, is never
  // enlarged beyond its own size, and can be zoomed (40-400 %, remembered).
  const barRef = useRef<HTMLDivElement | null>(null);
  // Phones: the choices made once per chapter fold away, so the picture gets the room.
  const [optionsOpen, setOptionsOpen] = useState(false);
  const opt = optionsOpen ? "" : "max-md:hidden";
  const [barH, setBarH] = useState(0);
  useEffect(() => {
    const el = barRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => setBarH(Math.round(el.getBoundingClientRect().height)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const [zoom, setZoomState] = useState<number>(() => {
    const z = Number(localStorage.getItem("mv.magic.zoom"));
    return z >= 0.4 && z <= 4 ? z : 1;
  });
  const setZoom = (z: number) => { const v = Math.min(4, Math.max(0.4, +z.toFixed(2))); setZoomState(v); localStorage.setItem("mv.magic.zoom", String(v)); };
  const fit: Fit = { maxH: `max(360px, calc(100vh - ${barH}px - 1.5rem))`, zoom };
  const runRef = useRef(0);
  const prepRef = useRef<{ key: string; prep: TextPrep } | null>(null);
  // Pictures read ahead in the background (one request at a time, in reading
  // order, as far as lib/prepareAhead says), shared with
  // playback: a picture is never requested twice at a time. A read-ahead that
  // failed never decides about narration: when narration reaches that picture
  // it asks for it itself (22 Dec: it used to stop there on the old failure,
  // without asking, and read-ahead never started again).
  type PicEntry = { p: Promise<ImageNarration>; run: number; settled: boolean; failed: boolean; ahead: boolean; value?: ImageNarration; drop?: () => void };
  const picsRef = useRef<{ key: string; map: Map<string, PicEntry> }>({ key: "", map: new Map() });
  const curIdxRef = useRef(0);
  const firstDoneRef = useRef(false); // something was read since Play: a wait is now for the NEXT page
  const aheadRunRef = useRef(0);
  // The playback session its requests belong to. When it ends (Stop, another
  // page, leaving), those not sent yet are dropped - only this window's. The
  // next start has a new one, so a late cancel can never reach it.
  const sessionRef = useRef(newSessionId());
  const endSession = useCallback(() => {
    cancelWaitingGemini("magic", s.id, sessionRef.current);
    sessionRef.current = newSessionId();
    // Pictures without an answer yet are asked for again when reading goes on:
    // one already on its way is joined in the backend, never sent twice.
    const map = picsRef.current.map;
    for (const [k, e] of [...map]) if (!e.settled) { map.delete(k); e.drop?.(); } // frees the browser's connection
  }, [s.id]);
  const answerTimesRef = useRef<number[]>([]); // seconds each real answer took (not saved ones)
  const answersRef = useRef(0); // pictures answered: tells a resting read-ahead that Gemini works again
  const [aheadNote, setAheadNote] = useState<string | null>(null);
  const picKey = `${s.id}|${s.updated_at}|${target}|${ai}|${ocrLang}`;
  const getPicture = (u: Unit, run: number, group = 1, priority: AskPriority = "now"): { entry: PicEntry; fresh: boolean } => {
    if (picsRef.current.key !== picKey) picsRef.current = { key: picKey, map: new Map() };
    const map = picsRef.current.map;
    const old = map.get(u.id);
    if (old && !old.failed) return { entry: old, fresh: false };
    const entry: PicEntry = { p: Promise.resolve({ ok: false }), run, settled: false, failed: false, ahead: priority === "ahead" };
    // Bounded: a request that never answers is stopped (the backend still
    // finishes and saves it; Retry then gets that saved answer through the
    // same per-picture lock, never a second Gemini request).
    const limits = timeouts();
    const asked = Date.now();
    const ctl = new AbortController();
    entry.drop = () => ctl.abort(); // only this wait ends: the backend finishes and saves what was sent
    entry.p = withTimeout(narrateMagicImage(s.id, u.id, target, ai, ocrLang, ctl.signal, group, priority, sessionRef.current), limits.pictureMs,
      "Reading this picture", () => ctl.abort())
      .then(async (r) => {
        // New AI narration may name new characters: learn them before this
        // picture's voice is prepared, so it is said right the first time.
        // (Bounded too; names never block narration.)
        if (r.ok && r.source === "ai" && !r.cached) {
          await withTimeout(setMagicPronunciations(s.id), limits.namesMs, "Loading the names").catch(() => undefined);
        }
        entry.settled = true; entry.value = r; entry.failed = !r.ok && r.error_code !== "needs_ai";
        if (r.ok) answersRef.current++;
        if (r.ok && r.source === "ai" && !r.cached) answerTimesRef.current = [...answerTimesRef.current.slice(-9), (Date.now() - asked) / 1000];
        return r;
      })
      // Any failure (request, timeout, or a step after the answer) leaves the
      // picture FAILED - never half-settled - so Retry asks again.
      .catch((e: unknown) => { entry.settled = true; entry.failed = true; throw e; });
    entry.p.catch(() => undefined); // handled where it is awaited
    map.set(u.id, entry);
    return { entry, fresh: true };
  };
  const runAhead = async (run: number) => {
    if (aheadRunRef.current === run) return;
    aheadRunRef.current = run;
    const alive = () => runRef.current === run;
    const entries = () => (picsRef.current.key === picKey ? picsRef.current.map : new Map<string, PicEntry>());
    const unit = (id: string) => units.find((x) => x.id === id)!;
    const pictures = units.filter((x) => x.kind === "image" || x.kind === "image_ref");
    // What can be said without a gap after the part being read: written
    // narration, its length measured where the voice exists (lib/voiceStore).
    const readyNow = (leave?: ReadonlySet<string>) => readySeconds(units.slice(curIdxRef.current + 1).filter((x) => x.kind === "image").map((x) => {
      const e = entries().get(x.id);
      return e?.settled && !e.failed ? voiceSeconds(e.value?.spoken) : leave?.has(x.id) ? 0 : null;
    }));
    const during = besideLane({ alive });
    try {
      await prepareInBackground({
        alive,
        answers: () => answersRef.current,
        next: (leave) => {
          const map = entries();
          const requested = new Set([...map.entries()].filter(([, e]) => !e.failed).map(([k]) => k));
          leave.forEach((k) => requested.add(k));
          return nextPictureToPrepare(units, curIdxRef.current, requested, aheadNow(readyNow(leave), answerTimesRef.current, MAX_PICTURES_AHEAD));
        },
        // The picture narration is standing at is narration's own request
        // (askWithRecovery): two loops asking for it would double it.
        narrations: (id) => Boolean(entries().get(id)?.failed) && units.indexOf(unit(id)) <= curIdxRef.current,
        note: (id) => setAheadNote(id ? `preparing picture ${pictures.indexOf(unit(id)) + 1} in the background` : null),
        ask: async (id) => {
          // Priority: the picture being read now (or already passed) is "now";
          // later pictures are read-ahead and yield to it in the shared gate.
          const { entry } = getPicture(unit(id), run, pictureGroupFor(ai, PICTURE_GROUP), units.indexOf(unit(id)) <= curIdxRef.current ? "now" : "ahead");
          const group = pictureGroupFor(ai, PICTURE_GROUP);
          const r = await during(entry.p, () => group > 1 && !hold.isHeld() && units.indexOf(unit(id)) - curIdxRef.current <= MAX_PICTURES_AHEAD - PICTURE_GROUP
            && aheadNow(readyNow(), answerTimesRef.current, 1) > 0,
            (slow) => narrateMagicImage(s.id, id, target, ai, ocrLang, undefined, group, "ahead", sessionRef.current, true, slow),
            () => readyNow() < STARVED_S).catch(() => null);
          return { ok: !entry.failed, code: r ? r.error_code : "timeout", retryAfterS: r?.retry_after_s, notSent: r?.not_sent };
        },
      });
    } finally {
      if (aheadRunRef.current === run) { aheadRunRef.current = 0; setAheadNote(null); }
    }
  };

  useEffect(() => { void getAiStoryStatus().then((st) => setAiAvailable(st.available), () => setAiAvailable(false)); }, []);
  // Stop reading when the page is left - only then. (Depending on `stop` here
  // cancelled a running narration whenever the narration settings finished
  // loading and `stop` became a new function: Play then silently did nothing.)
  const stopRef = useRef(stop);
  stopRef.current = stop;
  const endSessionRef = useRef(endSession);
  endSessionRef.current = endSession;
  useEffect(() => () => { runRef.current++; stopRef.current(); endSessionRef.current(); }, []);

  // Visual sync: the current unit is highlighted and kept in view.
  useEffect(() => {
    if (current) showCurrent("smooth");
  }, [current]);

  // How far the part was heard: saved with the place, and where Resume goes on.
  const heardRef = useRef(s.progress?.block && s.progress.offset && s.progress.check ? { block: s.progress.block, offset: s.progress.offset, check: s.progress.check } : null);
  const saverRef = useRef<PlaceSaver<Parameters<typeof saveMagicProgress>[1]> | null>(null);
  useEffect(() => {
    // A chapter's file is larger than a book's place: written less often while a part is read.
    const saver = new PlaceSaver<Parameters<typeof saveMagicProgress>[1]>((p, leaving) => saveMagicProgress(s.id, p, leaving), 4000);
    saverRef.current = saver;
    return flushOnLeave(() => saver.flush());
  }, [s.id]);
  const save = useCallback((block: string | null, soon = false) => {
    if (heardRef.current?.block !== block) heardRef.current = null;
    const h = heardRef.current;
    saverRef.current?.save({ block, lang: target, ai, mode, ai_chosen: aiChoice !== null, ...(h?.offset ? { offset: h.offset, check: h.check } : {}), client_ts: Date.now() }, soon);
  }, [s.id, target, ai, mode, aiChoice]);

  // `why` goes into the timeline (22 Dec: a stop the listener did not make
  // was logged without its reason, so it could not be explained).
  const hold = useHold();
  const [ended, setEnded] = useState(false); // stopped by the listener or a timer (not by a problem)
  const stopReading = (why = "stop_button") => {
    runRef.current++;
    if (reading) endSession();
    stop();
    hold.set(false);
    if (reading) setEnded(true);
    setReading(false);
    setSpokenNow(null);
    setRecovery(null);
    setStatus(null);
    setWaitingFor(null);
    if (reading) timeline("stopped", itemFor("magic", s.id, current ?? "start"), { code: why });
  };
  // Pause also works while nothing is playing yet: the picture's answer is
  // kept, and neither the voice nor another request starts before Continue.
  const pauseReading = () => {
    timeline("paused", itemFor("magic", s.id, current ?? "start"));
    if (state === "playing") pause(); else hold.set(true);
  };
  const resumeReading = () => {
    timeline("resumed", itemFor("magic", s.id, current ?? "start"));
    hold.set(false);
    if (state === "paused") resume();
  };
  // Paused while the voice was being prepared: it pauses at its first sound.
  useEffect(() => { if (hold.held && state === "playing") { hold.set(false); pause(); } }, [hold, state, pause]);

  // Sleep timer: after some minutes, or when this page (a picture with its
  // text) has been read. The place is saved at every part.
  const sleep = useSleepTimer(() => { stopReading("sleep_timer"); return reading; });

  const compat = s.compatibility;
  const missingNow = compat && compat.chapter === "incomplete" ? compat.images_missing : 0;
  const ackKey = `mv-magic-incomplete-ok:${s.id}:${missingNow}`;
  const [gate, setGate] = useState<{ from: string | null; one: boolean } | null>(null);

  // Play waits until it is known whether AI may be used, or until the switch
  // that was just pressed is in effect: one start, with the right setting.
  const [startWhen, setStartWhen] = useState<{ from: string | null; one: boolean; ai: boolean | null } | null>(null);
  useEffect(() => {
    if (!startWhen || (startWhen.ai === null ? aiChoice === null && aiAvailable === null : ai !== startWhen.ai)) return;
    setStartWhen(null);
    void play(startWhen.from, startWhen.one);
  });

  const play = async (fromId: string | null, onlyOne: boolean) => {
    if (translationNeeded && aiChoice === null && aiAvailable === null) {
      setStartWhen({ from: fromId, one: onlyOne, ai: null });
      return;
    }
    // Never narrate an incomplete chapter as if it were complete: the user is
    // told what is missing and decides (asked again if more goes missing).
    if (missingNow > 0 && sessionStorage.getItem(ackKey) !== "1") {
      setGate({ from: fromId, one: onlyOne });
      return;
    }
    setGate(null);
    sleep.clearFired();
    const run = ++runRef.current;
    hold.set(false);
    setEnded(false);
    setReading(true);
    setStatus(null);
    setWaitingFor(null);
    setFailure(null);
    setRecovery(null);
    setNotSpoken([]);
    setAiNeeded(null);
    const alive = () => runRef.current === run;
    let start = Math.max(0, units.findIndex((u) => u.id === fromId));
    if (start < 0) start = 0;
    curIdxRef.current = start;
    firstDoneRef.current = false;
    timeline("play_click", itemFor("magic", s.id, units[start]?.id ?? "start"));
    const key = `${s.id}|${s.updated_at}|${target}|${ai}`;
    // A failed translation is never kept: the next Play / Retry asks again
    // (the backend already retried a busy Gemini a few times with pauses).
    // The first picture is asked for NOW, while the chapter's text is being
    // prepared, instead of after it (20 Dec: the first picture waited for the
    // translation of every text block, website text included). Only when no
    // text comes before it, so its narration has the same context as before;
    // the loop below reuses this same request (one per picture, never two).
    // The next pictures come along (24 Dec): its own part arrives first all the
    // same, and alone it cost one more request per chapter.
    if (firstPictureEarly(units, start)) getPicture(units[start], run, onlyOne ? 1 : pictureGroupFor(ai, PICTURE_GROUP), "user");
    //
    // The text is used part by part (26 Dec): reading starts with its first
    // finished part, or with the picture it starts at, and the rest of the
    // translation goes on meanwhile.
    let prep: TextPrep = { ok: true, units: {}, translated: 0, needs_translation: 0 };
    let textDone = false;
    let textError: string | null = null;
    const textWait = () => {
      setStatus("getting the chapter's text ready");
      if (ai) setWaitingFor({ item: itemFor("magic", s.id, "text"), what: "The chapter's text" });
    };
    const translationFailed = () => textDone && (textError !== null || (ai && !prep.ok));
    const getText = async () => {
      try {
        const got = await askWithRecovery("The chapter's text", (tries) => {
          const ctl = new AbortController();
          return withTimeout(prepareMagicText(s.id, target, ai, ctl.signal, tries ? "now" : "user", sessionRef.current), timeouts().textPrepMs, "Preparing the text", () => ctl.abort());
        }, (r) => ({ ok: r.ok || !ai, code: r.error_code, retryAfterS: r.retry_after_s, notSent: r.not_sent }), { alive, held: hold.isHeld, onWait: onWaitFor(itemFor("magic", s.id, "text")) });
        if (!got || !alive()) return; // stopped meanwhile
        setRecovery(null);
        prepRef.current = { key, prep: got };
        // A part that has arrived is good even when the rest failed.
        prep = got.ok ? got : { ...got, units: { ...got.units, ...Object.fromEntries(Object.entries(prep.units).filter(([, v]) => v.spoken)) } };
      } catch (e) {
        if (!alive()) return;
        setRecovery(null);
        textError = e instanceof Error ? e.message : String(e);
      }
      textDone = true;
    };
    const saved = prepRef.current;
    let begun = false; // reading began before the whole text was there
    if (saved && saved.key === key && saved.prep.ok) {
      prep = saved.prep;
      textDone = true;
    } else {
      textWait();
      const first = units[start];
      const whole = getText();
      if (ai) {
        void followArriving({ alive, done: () => textDone, look: () => arrivedMagicText(s.id, target), use: (t) => { prep = { ...prep, units: t.units }; } });
      }
      // A picture after some text waits for a sign that the text step works: when
      // that fails at once, narration stops here before anything is said.
      const works = () => Object.values(prep.units).some((x) => x.source === "translation" && x.spoken);
      const mayBegin = () => ai && (first?.kind === "image" ? firstPictureEarly(units, start) || works() : Boolean(prep.units[first?.id ?? ""]?.spoken));
      if (!(await untilReady(() => textDone || mayBegin(), alive))) return;
      setStatus(null);
      setWaitingFor(null);
      if (textError !== null) {
        setFailure({ stage: "translation", at: units[start]?.id ?? "", message: textError, shared: true });
        setReading(false);
        return;
      }
      begun = !textDone;
      if (begun) {
        void whole.then(async () => {
          if (!alive() || !textDone) return;
          await setMagicPronunciations(s.id).catch(() => undefined); // names of the later parts
          if (alive() && !translationFailed()) void runAhead(run);
        });
      }
    }
    // Names in the translated text (bounded: never blocks narration).
    await withTimeout(setMagicPronunciations(s.id), timeouts().namesMs, "Loading the names").catch(() => undefined);
    if (runRef.current !== run) return;
    // Pictures are read ahead once the text step has worked (instant when its
    // translation is already saved). After a failed translation nothing else is
    // sent: a busy Gemini is not given more requests.
    if (begun ? Object.values(prep.units).some((x) => x.source === "translation" && x.spoken) : !translationFailed()) void runAhead(run);
    // The voice of what comes NEXT is generated while the current part is
    // read (the Manga Reader's next-page preparation, same narrator API), so
    // the next part starts at once instead of after a fresh generation. Only
    // final, validated text is prepared (translated text; a picture's checked
    // narration), never a guess past a part that is not ready yet.
    const voiceAhead = (i: number) => {
      const map = picsRef.current.key === picKey ? picsRef.current.map : null;
      // Everything that is written, up to the first picture still on its way
      // (24 Dec: only the one next text before).
      const list: UpcomingText[] = [];
      const textOf = (u: Unit) => {
        if (u.kind === "text" || u.kind === "heading") {
          return prep.units[u.id]?.spoken || (!textDone || translationFailed() ? undefined : null);
        }
        if (u.kind !== "image") return null;
        const e = map?.get(u.id);
        if (!e || !e.settled || e.failed || !e.value) return undefined;
        if (e.value.ok) return e.value.spoken || null;
        return e.value.error_code === "needs_ai" ? null : undefined;
      };
      let next = nextSpokenText(units, i, textOf as Parameters<typeof nextSpokenText>[2]);
      while (next && "text" in next && list.length < 40) {
        const { id, text } = next;
        list.push({ text, script: map?.get(id)?.value?.script as UpcomingText["script"] });
        next = nextSpokenText(units, units.findIndex((x) => x.id === id), textOf as Parameters<typeof nextSpokenText>[2]);
      }
      prefetch(onlyOne ? [] : list);
      if (onlyOne || !next || "text" in next) return;
      const e = map?.get(next.wait);
      if (e && !e.settled) {
        void e.p.then(() => { if (runRef.current === run && curIdxRef.current === i) voiceAhead(i); }, () => undefined);
      }
    };
    for (let i = start; i < units.length; i++) {
      if (!(await hold.passed(alive))) return;
      const u = units[i];
      curIdxRef.current = i;
      setCurrent(u.id);
      save(u.id);
      let text: string | null = null;
      let script: { speaker: string | null; text: string; kind?: string }[] | null = null;
      // The narration's story style, passed to the voice exactly as the Manga
      // Reader passes a page's style (21 Dec). It sets the overall pace only;
      // the listener's speed and volume settings are unchanged.
      let style: string | null = null;
      if (u.kind === "text" || u.kind === "heading") {
        setChecksNow([]);
        if (!textDone && !prep.units[u.id]?.spoken) {
          textWait();
          if (!(await untilReady(() => textDone || Boolean(prep.units[u.id]?.spoken), alive))) return;
          setStatus(null);
          setWaitingFor(null);
        }
        const p = prep.units[u.id];
        text = p?.spoken ?? null;
        if (!text && translationFailed()) {
          // Never read on past text that could not be translated: stop here,
          // say why, and let the user retry from this very place.
          setFailure({ stage: "translation", at: u.id, message: textError ?? prep.error ?? "the translation did not succeed", shared: textError !== null || isSharedProblem(prep.error_code) });
          break;
        }
        if (!text) {
          const why = `text was read, but speaking it in ${LANGUAGE_INFO[target].english} needs translation and AI narration is off`;
          if (ai) { // translated, but this part came back without words
            setFailure({ stage: "translation", at: u.id, message: "the translation has no text for this part" });
            break;
          }
          if (!passUnreadRef.current) { setAiNeeded({ at: u.id, why }); timeline("gave_up", itemFor("magic", s.id, u.id), { code: "needs_ai" }); break; }
          setNotSpoken((x) => [...x, { id: u.id, why }]);
        }
      } else if (u.kind === "image") {
        // Asked again after a temporary failure, its own or the read-ahead's:
        // the next pictures go along in the same request (23 Dec: picture 33
        // was asked for alone while Gemini took a minute per answer, for 8 s of
        // speech). That is one request less, not more; after an unusable reply
        // the picture is asked for alone.
        const before = picsRef.current.key === picKey ? picsRef.current.map.get(u.id) : undefined;
        let joined = false; // this answer was read-ahead's: its long pause is not narration's
        let alone = !(before?.failed && before.value && recoveryKind(before.value.error_code) === "outage");
        try {
          const r = await askWithRecovery(`Picture ${i + 1}`, (tries) => {
            const { entry, fresh } = getPicture(u, run, alone || !ai || onlyOne ? 1 : PICTURE_GROUP, i === start && !tries ? "user" : "now");
            joined = !fresh && entry.ahead;
            if (!entry.settled) {
              setStatus(`getting picture ${i + 1} ready`);
              if (ai) setWaitingFor({ item: itemFor("magic", s.id, u.id), what: `Picture ${i + 1}` });
            }
            return entry.p;
          }, (x) => {
            alone = recoveryKind(x.error_code) !== "outage";
            return { ok: x.ok, code: x.error_code, retryAfterS: joined ? joinedAheadHint(x.error_code, x.retry_after_s) : x.retry_after_s, notSent: x.not_sent };
          }, { alive, held: hold.isHeld, onWait: onWaitFor(itemFor("magic", s.id, u.id)) });
          if (!r) return; // stopped, or reading went on from another place
          setRecovery(null);
          setStatus(null);
          setWaitingFor(null);
          if (r.ok && r.spoken) {
            if (r.source === "ai" && !onlyOne && !translationFailed()) void runAhead(run); // Gemini works: the next pictures need not wait for the text
            text = r.spoken;
            script = r.script && r.script.length ? r.script : null;
            style = r.style ?? null;
            setChecksNow(mergeWarnings(r.warnings));
          } else if (r.error_code === "needs_ai" && (r.reason === "translation_required" || r.reason === "not_sure" || translationNeeded) && !passUnreadRef.current) {
            // Never run past it (25 Dec: 22 pages in 19 s without a word): the
            // place is kept and the listener decides. Only a picture without
            // text in a chapter read in its own language goes by, with a note.
            setAiNeeded({ at: u.id, why: r.error ?? "it needs translation" });
            timeline("gave_up", itemFor("magic", s.id, u.id), { code: "needs_ai" });
            break;
          } else if (r.error_code === "needs_ai") {
            setNotSpoken((x) => [...x, { id: u.id, why: r.error ?? "needs AI" }]);
          } else {
            // Not temporary, or it outlasted every automatic try: said here,
            // with Retry (this picture) and Continue (the next one).
            setFailure({ stage: "picture", at: u.id, message: r.error ?? r.error_code ?? "unknown error", shared: isSharedProblem(r.error_code) });
            timeline("gave_up", itemFor("magic", s.id, u.id), { code: r.error_code ?? undefined });
            break;
          }
        } catch (e) {
          if (runRef.current !== run) return;
          setRecovery(null);
          setStatus(null);
          setWaitingFor(null);
          setFailure({ stage: "picture", at: u.id, message: e instanceof Error ? e.message : String(e), shared: true });
          break;
        }
      }
      if (!(await hold.passed(alive))) return; // paused while the picture was being prepared
      if (text) {
        setSpokenNow(text);
        expectVoice(itemFor("magic", s.id, u.id));
        const check = textCheck(text);
        let from = i === start ? goOnAt(text, heardRef.current) : 0;
        const left = from >= text.length && i < units.length - 1; // left exactly at its end: on to the next part
        if (from >= text.length) from = 0;
        if (!left) heardRef.current = { block: u.id, offset: from, check };
        const speaking = left ? Promise.resolve({ how: "finished" } as const) : speak(text, (script as never) ?? paragraphScript(text), style, { from, heard: (offset) => {
          if (runRef.current !== run) return;
          heardRef.current = { block: u.id, offset, check };
          save(u.id, true);
        } });
        voiceAhead(i);
        const spoken = await speaking;
        if (runRef.current !== run) return;
        // Only a part spoken to its end is passed (lib/narrationFlow).
        if (!isRead(spoken)) {
          setFailure({ stage: "audio", at: u.id, message: spoken.how === "failed" ? spoken.why : "the voice stopped before this part was read" });
          break;
        }
        firstDoneRef.current = true;
        // Only "..." in it: a picture stays on the screen a moment, like a silent one.
        if (spoken.how === "nothing" && u.kind === "image") await new Promise((r) => setTimeout(r, 900));
      } else if (u.kind !== "image_ref") {
        await new Promise((r) => setTimeout(r, 900)); // a silent picture stays on screen a moment
      } else {
        setNotSpoken((x) => [...x, { id: u.id, why: `a picture is missing here (${MISSING_LABEL[u.missing_reason ?? ""] ?? "not captured"})` }]);
      }
      // Page read to its end: "after this page" stops here, the place moves on.
      if ((i === units.length - 1 || pageOf(starts, i + 1) !== pageOf(starts, i)) && sleep.pageEnded()) {
        const next = units[i + 1];
        if (next) { setCurrent(next.id); save(next.id); } else save(null);
        return;
      }
      if (onlyOne) {
        const next = units[i + 1];
        if (next) { setCurrent(next.id); save(next.id); }
        break;
      }
      if (i === units.length - 1) save(null);
    }
    if (runRef.current === run) { setReading(false); setSpokenNow(null); }
  };

  const idx = Math.max(0, units.findIndex((u) => u.id === current));
  // Text that belongs to a picture keeps that picture highlighted while it is read.
  const linked = rec?.associations?.[units[idx]?.id ?? ""] ?? null;
  const linkedUnit = linked ? units.find((u) => u.id === linked) ?? null : null;
  const go = (d: number) => {
    stopReading("page_change");
    const n = units[Math.min(units.length - 1, Math.max(0, idx + d))];
    if (n) { setCurrent(n.id); save(n.id); }
  };
  const now = readingStatus({ reading, audio: state, held: hold.held, recovering: recovery !== null,
    waiting: status !== null || waitingFor !== null, first: !firstDoneRef.current, problem: failure !== null || aiNeeded !== null });
  const view = rec?.layout.view ?? "flow";
  const rtl = rec?.layout.direction === "rtl";
  // Pages: one per picture (its text with it). Moving page during automatic
  // narration stops the old audio first (nothing queued from the old page
  // plays) and reads on from the new page; in manual mode it only moves.
  const starts = useMemo(() => pageStarts(units), [units]);
  const page = pageOf(starts, idx);
  const shownUnits = pageUnits(units, starts, page);
  const marks = useMarks("magic", s.id);
  const [notesOpen, setNotesOpen] = useState(false);
  const marksOf = (id: string | undefined) => marks.marks.filter((m) => m.anchor === id);
  const placeOf = (node: Node) => {
    const el = (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>("[data-unit],[data-testid=magic-spoken]");
    const i = el ? (el.dataset.unit ? units.findIndex((u) => u.id === el.dataset.unit) : idx) : -1;
    if (i < 0) return null;
    return { at: units[i].id, context: [around(units.map((u) => u.text ?? ""), i), spokenNow && i === idx ? `(Read aloud here:)\n${spokenNow}` : ""].filter(Boolean).join("\n\n") };
  };
  const fsRef = useRef<HTMLElement | null>(null);
  const fullscreen = useFullscreen(fsRef);
  /** Brings the current unit into view; in full screen a picture higher than the room under the controls from its top. */
  const showCurrent = (behavior: ScrollBehavior) => {
    const el = document.querySelector(`[data-unit="${current}"]`);
    const tall = fullscreen.on && el !== null && el.getBoundingClientRect().height > window.innerHeight - barH;
    el?.scrollIntoView({ block: tall ? "start" : "center", behavior });
  };
  // Full screen on or off is another scrolling box, begun at another place, and Play there may go on with the
  // unit that was current already: the one being read is shown again. (Only then: a scroll by hand is left alone.)
  const wasFullRef = useRef(false);
  useEffect(() => {
    const changed = wasFullRef.current !== fullscreen.on;
    wasFullRef.current = fullscreen.on;
    if (reading && (changed || fullscreen.on)) showCurrent("instant");
  }, [fullscreen.on, reading]);
  // "Continue where you left off" (Dashboard / Magic list) returns here.
  useEffect(() => {
    saveLastPlace({ kind: "magic", id: s.id, title: s.title, detail: `page ${page + 1} of ${starts.length}` });
  }, [s.id, s.title, page, starts.length]);
  const goPage = (p: number) => {
    if (p < 0 || p >= starts.length) return;
    const readOn = reading && mode === "auto";
    stopReading("page_change");
    const id = units[starts[p]]?.id;
    if (!id) return;
    setCurrent(id);
    save(id);
    curIdxRef.current = starts[p];
    if (readOn) setTimeout(() => void play(id, false), 0);
  };
  const goPageRef = useRef(goPage);
  goPageRef.current = goPage;
  const pageRef = useRef(page);
  pageRef.current = page;
  const flip = rtl && view === "pages"; // right-to-left books: the left arrow turns forward
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || isEditable(e.target)) return;
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const forward = (e.key === "ArrowRight") !== flip;
      e.preventDefault();
      goPageRef.current(pageRef.current + (forward ? 1 : -1));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [flip]);

  if (!rec || !units.length) return null;

  return (
    <section ref={fsRef} className={`mv-panel p-3 ${fullscreen.on ? "overflow-auto rounded-none bg-ink-950" : ""}`} style={fullscreen.on ? { scrollPaddingTop: barH } : undefined} data-testid="magic-reader">
      <div ref={barRef} className="sticky top-0 z-10 -mx-3 -mt-3 mb-3 flex flex-wrap items-center gap-2 rounded-t-xl border-b border-[var(--mv-line)] bg-ink-900 px-3 py-2.5 text-sm [&_button]:min-h-9 [&_select]:min-h-9 [&_select]:max-w-full max-md:[&>select]:flex-1 max-md:[&>select]:basis-[45%]">
        <h2 className={`mv-display mr-2 text-2xl text-white ${opt}`}>Read</h2>
        <select className={`rounded bg-ink-700 px-1 ${opt}`} value={target} onChange={(e) => { stopReading("language_change"); const v = e.target.value as AppLanguage; setLanguage(v); if (engine !== "browser") setLang(v); }} data-testid="magic-lang" aria-label="Narration language">
          {APP_LANGUAGES.map((l) => {
            const noVoice = engine === "mithi" && l !== "hi" && l !== "en";
            return <option key={l} value={l} disabled={noVoice}>{LANGUAGE_INFO[l].english}{noVoice ? " (needs the browser voice)" : ""}</option>;
          })}
        </select>
        <label className={`flex items-center gap-1 ${opt}`} title={aiAvailable === false ? "Gemini is not set up (Settings → AI)." : "Gemini translates and narrates text/images that are not in the narration language."}>
          <input type="checkbox" checked={ai} disabled={aiAvailable === false && !ai} onChange={(e) => { stopReading("ai_switch"); setAiChoice(e.target.checked); setAiNeeded(null); passUnreadRef.current = false; }} data-testid="magic-ai"
            data-ai-status={aiAvailable === null ? "loading" : aiAvailable ? "available" : "unavailable"} />
          AI narration{aiAvailable === false ? " (not set up)" : ""}
        </label>
        <select className={`rounded bg-ink-700 px-1 ${opt}`} value={mode} onChange={(e) => setMode(e.target.value as "auto" | "manual")} data-testid="magic-mode" aria-label="Progression">
          <option value="auto">Auto: read on</option>
          <option value="manual">Manual: one at a time</option>
        </select>
        <select className={`rounded bg-ink-700 px-1 ${opt}`} value={ocrLang} onChange={(e) => setOcrLang(e.target.value)} aria-label="Text language inside the images" title="Text language inside the images (for reading them)">
          <option value={AUTO_OCR}>image text: automatic</option>
          {(ocrLang === AUTO_OCR || OCR_LANG_OPTIONS.some((o) => o.value === ocrLang) ? OCR_LANG_OPTIONS : [{ value: ocrLang, label: "several languages" }, ...OCR_LANG_OPTIONS]).map((o) => (
            <option key={o.value} value={o.value}>image text: {o.label}</option>))}
        </select>
        <span className="flex flex-wrap items-center gap-1.5 max-md:w-full max-md:justify-between md:ml-auto">
          <button className="rounded bg-ink-700 px-2 py-1 hover:bg-ink-600" onClick={() => go(-1)} aria-label="Previous" data-testid="magic-prev">{rtl && view === "pages" ? "→" : "←"}</button>
          {!reading && <button className="rounded bg-shu-600 px-5 py-1 font-semibold text-white hover:bg-shu-500" onClick={() => void play(current, mode === "manual")} data-testid="magic-play">▶ {current && idx > 0 ? "Resume" : "Play"}</button>}
          {reading && !hold.held && state !== "paused" && <button className="rounded bg-ink-700 px-3 py-1" onClick={pauseReading} data-testid="magic-pause">⏸ Pause</button>}
          {reading && (hold.held || state === "paused") && <button className="rounded bg-ink-700 px-3 py-1" onClick={resumeReading} data-testid="magic-resume">▶ Continue</button>}
          {reading && <button className="rounded bg-ink-700 px-3 py-1" onClick={() => stopReading()} data-testid="magic-stop">⏹ Stop</button>}
          {/* Phones: under Options, unless a timer is running (then always in view). */}
          <span className={`max-md:order-last max-md:w-full ${sleep.state.mode === "off" ? opt : ""}`}><SleepTimerControl timer={sleep} id="magic-sleep" /></span>
          <button className="rounded border border-ink-600 px-2 py-1 md:hidden" aria-expanded={optionsOpen} onClick={() => setOptionsOpen((v) => !v)} data-testid="magic-options">Options</button>
          <button className="rounded bg-ink-700 px-2 py-1 hover:bg-ink-600" onClick={() => go(1)} aria-label="Next" data-testid="magic-next">{rtl && view === "pages" ? "←" : "→"}</button>
        </span>
        <div className="flex w-full flex-wrap items-center justify-center gap-2 max-md:justify-between" data-testid="magic-pages">
          <button className="rounded bg-ink-700 px-3 py-1 hover:bg-ink-600 disabled:opacity-40" disabled={page <= 0}
            onClick={() => goPage(page - 1)} data-testid="magic-page-prev" aria-label="Previous page">◀ Previous<span className="max-md:hidden"> page</span></button>
          {/* Jump to any page: only the reading place moves (same goPage as the
              buttons) - the session, its pictures and pasted text are untouched. */}
          <select className="rounded bg-ink-700 px-2 py-1" value={page} onChange={(e) => goPage(Number(e.target.value))}
            data-testid="magic-page-select" aria-label="Go to page">
            {starts.map((st, i) => (
              <option key={units[st]?.id ?? i} value={i}>
                Page {i + 1}{units[st]?.kind === "image_ref" ? " (picture not captured)" : ""}
              </option>
            ))}
          </select>
          <span className="min-w-[4rem] text-center max-md:sr-only" data-testid="magic-page-label" aria-live="polite">Page {page + 1} of {starts.length}</span>
          <button className="rounded bg-ink-700 px-3 py-1 hover:bg-ink-600 disabled:opacity-40" disabled={page >= starts.length - 1}
            onClick={() => goPage(page + 1)} data-testid="magic-page-next" aria-label="Next page">Next<span className="max-md:hidden"> page</span> ▶</button>
          <span className="text-xs text-ink-400 max-md:hidden">({mode === "auto" ? "Auto: reads on page after page" : "Manual: one part per Play"} · ← → keys)</span>
          <span className={`ml-auto flex items-center gap-1 ${opt}`} aria-label="Picture size">
            <button className="rounded bg-ink-700 px-2 py-0.5 hover:bg-ink-600 disabled:opacity-40" onClick={() => setZoom(zoom - 0.2)} disabled={zoom <= 0.4} aria-label="Zoom out" data-testid="magic-zoom-out">−</button>
            <button className="w-12 text-center text-xs text-ink-300" onClick={() => setZoom(1)} title="Fit to the screen (100 %)" data-testid="magic-zoom-reset">{Math.round(zoom * 100)}%</button>
            <button className="rounded bg-ink-700 px-2 py-0.5 hover:bg-ink-600 disabled:opacity-40" onClick={() => setZoom(zoom + 0.2)} disabled={zoom >= 4} aria-label="Zoom in" data-testid="magic-zoom-in">+</button>
            <button className="ml-1 rounded bg-ink-700 px-2 py-0.5 hover:bg-ink-600" onClick={fullscreen.toggle} title="Full screen (F)" aria-label="Full screen" aria-pressed={fullscreen.on} data-testid="magic-fullscreen">⛶</button>
          </span>
          <button className={`rounded bg-ink-700 px-2 py-0.5 hover:bg-ink-600 ${opt}`} onClick={() => setNotesOpen((v) => !v)} aria-expanded={notesOpen} data-testid="magic-notes-toggle"
            title="Bookmarks, highlights and notes">Notes{marks.marks.length ? ` (${marks.marks.length})` : ""}</button>
          {fullscreen.problem && <span className="text-xs text-kin-300" role="status">{fullscreen.problem}</span>}
        </div>
        {(s.language || "").toLowerCase().startsWith("zh") && (
          <div className={`w-full text-xs text-ink-400 ${opt}`} data-testid="magic-zh-script" data-variant={s.chinese_script?.variant ?? "unknown"}>
            {s.chinese_script
              ? `Chinese script: ${s.chinese_script.variant === "traditional" ? "Traditional" : "Simplified"}, found automatically (${s.chinese_script.detail}).`
              : "Chinese: read with both scripts, Simplified and Traditional, automatically. Nothing to choose."}
          </div>
        )}
        {s.info?.recovered && (
          <div className="w-full text-xs text-kin-300" data-testid="magic-session-recovered">
            This chapter's save file was {s.info.recovered.problem} and was restored from its previous saved version
            {s.info.recovered.saved_at ? ` (saved ${s.info.recovered.saved_at.replace("T", " ").replace("Z", " UTC")})` : ""}. The damaged file was kept, not deleted.
            Changes made after that moment may need to be repeated.
          </div>
        )}
        <div className={`w-full ${opt}`}><ReaderVoicePanel /></div>
        <div className="w-full text-xs text-ink-400" data-testid="magic-progress">
          {reading && <VoiceWave on={state === "playing" && !hold.held} className="mr-2" />}{idx + 1} of {units.length}{reading || ended || failure || aiNeeded ? <> · <span data-testid="narration-status" data-status={now}>{readingStatusText(now)}</span></> : ""}{status ? ` · ${status}` : ""}{aheadNote && !waitingFor ? ` · ${aheadNote}` : ""} <VoiceBufferNote on={reading} />
          {ai && mode === "auto" && reading && !hold.held && (now === "waiting" || now === "recovering") && (
            <span className="block" data-testid="magic-buffer-tip">Pictures here are read aloud faster than Gemini answers. Press Pause for a while: the next pictures (up to {MAX_PICTURES_AHEAD}) are still prepared, then Continue reads them without these waits.</span>
          )}
        </div>
        <SleepFiredNotice timer={sleep} onResume={() => void play(current, mode === "manual")} />
        {ai ? <AiStatusBar className={`w-full ${optionsOpen ? "" : "max-md:[&>p]:hidden"}`} refreshKey={`${failure?.at}|${reading}`} onCleared={geminiCleared} />
          : <GeminiQuotaWarning className="w-full" refreshKey={reading} onCleared={geminiCleared} />}
      </div>
      {notesOpen && (
        <MarksPanel marks={marks} onClose={() => setNotesOpen(false)}
          where={(m) => { const i = units.findIndex((u) => u.id === m.anchor); return i < 0 ? "no longer in this chapter" : `page ${pageOf(starts, i) + 1}`; }}
          onBookmark={() => marks.add({ type: "bookmark", section: 0, anchor: units[idx].id, text: (units[idx].text ?? "").slice(0, 80) })}
          onJump={(m) => { if (!units.some((u) => u.id === m.anchor)) return; stopReading("page_change"); setCurrent(m.anchor); save(m.anchor); }} />
      )}
      <SelectionTools within={fsRef} place={placeOf} lang={target}
        onHighlight={(id, quote) => marks.add({ type: "highlight", section: 0, anchor: id, quote })}
        onNote={(id, quote, text) => marks.add({ type: "note", section: 0, anchor: id, quote, text })} />
      {/* What narration waits for or why it stopped stays in sight under the controls, also with the page
          scrolled down to a picture (29 Dec: the sticky controls covered it and only silence was left). */}
      <div className="sticky z-[9] max-h-[45vh] overflow-y-auto bg-ink-900" style={{ top: barH }} data-testid="magic-notices">
        <RecoveryNotice wait={hold.held ? null : recovery} className="mb-2" onNow={() => void play(current, mode === "manual")} />
        <NarrationStage wait={recovery} item={waitingFor?.item ?? null} what={waitingFor?.what ?? ""} className="mb-2" />
        {aiNeeded && !reading && (
          <div className="mv-note mv-note-warn mb-2" role="alert" data-testid="magic-needs-ai" data-at={aiNeeded.at}>
            <p className="font-semibold">Reading stopped at part {units.findIndex((x) => x.id === aiNeeded.at) + 1}: it cannot be read aloud in {LANGUAGE_INFO[target].english} without AI narration.</p>
            <p className="mt-1 text-ink-200">{aiNeeded.why}</p>
            <p className="mt-1 text-ink-400">Your place is kept and nothing was skipped.{aiAvailable === false ? " AI narration is not set up: add a Gemini key and allow pictures in Settings → AI, then press Play." : ""}</p>
            {aiAvailable !== false && (
              <button className="mt-2 rounded bg-shu-600 px-3 py-1 hover:bg-shu-500" data-testid="magic-needs-ai-on"
                onClick={() => { const at = aiNeeded.at; setCurrent(at); setAiChoice(true); setStartWhen({ from: at, one: mode === "manual", ai: true }); }}>
                Turn on AI narration and read on
              </button>
            )}
            <button className="ml-2 mt-2 rounded border border-ink-500 px-3 py-1 hover:bg-ink-800" data-testid="magic-needs-ai-pass"
              onClick={() => { passUnreadRef.current = true; void play(aiNeeded.at, mode === "manual"); }}>
              Go on without the parts that need AI
            </button>
          </div>
        )}
        {failure && !reading && (
          <div className="mv-note mv-note-error mb-2" role="alert" data-testid="magic-narration-failure" data-stage={failure.stage}>
            <p className="font-semibold">
              {failure.stage === "translation" ? "Translation failed — narration stopped here so no text is skipped."
                : failure.stage === "picture" ? `Reading picture ${units.findIndex((x) => x.id === failure.at) + 1} with Gemini failed — narration stopped here.`
                : "The voice could not play this part — narration stopped here."}
            </p>
            <p className="mt-1 text-ink-200">{failure.message}</p>
            <p className="mt-1 text-ink-400">Your place is kept. Nothing was skipped or marked as translated. No other AI provider is used instead.</p>
            <button className="mt-2 rounded bg-shu-600 px-3 py-1 hover:bg-shu-500" data-testid="magic-narration-retry"
              onClick={() => { setCurrent(failure.at); void play(failure.at, mode === "manual"); }}>
              ↻ Retry from here
            </button>
            {failure.stage !== "translation" && units.findIndex((x) => x.id === failure.at) + 1 < units.length && (
              <button className="ml-2 mt-2 rounded border border-ink-500 px-3 py-1 hover:bg-ink-800" data-testid="magic-narration-skip"
                onClick={() => { const next = units[units.findIndex((x) => x.id === failure.at) + 1]; setCurrent(next.id); void play(next.id, mode === "manual"); }}>
                Continue with the next part
              </button>
            )}
          </div>
        )}
        {gate && compat && (
          <div className="mv-note mv-note-warn mb-2" role="alertdialog" data-testid="magic-incomplete-warning">
            <p className="font-semibold">This chapter is incomplete: {compat.images_missing} of {compat.images_detected} pictures are missing (picture {positions(compat.missing_positions)}).</p>
            {compat.headline && <p className="mt-1">{compat.headline}</p>}
            {compat.problems[0] && <p className="mt-1 text-ink-300">What to do: {compat.problems[0].suggestion}</p>}
            <p className="mt-1 text-ink-300">Missing pictures are not narrated and nothing is invented for them. You can retry them with “Retry missing images” in the extension, or read on with the chapter as it is.</p>
            <div className="mt-2 flex gap-2">
              <button className="rounded bg-shu-600 px-3 py-1 hover:bg-shu-500" data-testid="magic-continue-incomplete"
                onClick={() => { sessionStorage.setItem(ackKey, "1"); const g = gate; setGate(null); void play(g.from, g.one); }}>
                Continue with the incomplete chapter
              </button>
              <button className="rounded bg-ink-700 px-3 py-1" onClick={() => setGate(null)} data-testid="magic-cancel-incomplete">Cancel</button>
            </div>
          </div>
        )}
      </div>
      {notSpoken.length > 0 && (
        <p className="mb-2 text-xs text-kin-300" data-testid="magic-not-spoken">
          {notSpoken.length} item{notSpoken.length === 1 ? " was" : "s were"} not read aloud: {notSpokenSummary(notSpoken)}.
        </p>
      )}
      {spokenNow && <p className="mv-inset mb-3 border-l-2 border-l-shu-500 p-3 text-base leading-relaxed text-ink-100" data-testid="magic-spoken"><Marked text={spokenNow} marks={marksOf(units[idx]?.id)} /></p>}
      {spokenNow && <div className="mb-2"><NarrationWarnings warnings={checksNow} testId="magic-checks" /></div>}

      {view === "pages" ? (
        <div className="mx-auto max-w-3xl space-y-3" data-testid="magic-page-view">
          {/* The whole page: its picture with the text that belongs to it. */}
          {linkedUnit && !shownUnits.includes(linkedUnit) && <UnitView s={s} u={linkedUnit} marks={marksOf(linkedUnit.id)} active={false} linked fit={fit} />}
          {shownUnits.map((u) => (
            <UnitView key={u.id} s={s} u={u} marks={marksOf(u.id)} active={u.id === units[idx]?.id} linked={u.id === linked} fit={fit} />
          ))}
        </div>
      ) : (
        <div className={view === "strip" ? "mx-auto max-w-2xl" : "mx-auto max-w-3xl space-y-3"}>
          {units.map((u) => (
            <div key={u.id} onDoubleClick={() => { stopReading("page_change"); setCurrent(u.id); save(u.id); }}>
              <UnitView s={s} u={u} marks={marksOf(u.id)} active={u.id === units[idx]?.id} linked={u.id === linked} strip={view === "strip"} fit={fit} />
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

function UnitView({ s, u, marks, active, strip, linked, fit }: { s: MagicSession; u: Unit; marks: Mark[]; active: boolean; strip?: boolean; linked?: boolean; fit?: Fit }) {
  const ring = active ? "ring-2 ring-shu-400" : linked ? "ring-2 ring-sky-400/70" : "";
  // A captured picture this browser could not load is said, never left as an empty place.
  const [broken, setBroken] = useState<string | null>(null);
  const [tries, setTries] = useState(0);
  if (u.kind === "heading") return <h3 data-unit={u.id} className={`rounded p-1 text-xl font-bold ${ring}`}><Marked text={u.text ?? ""} marks={marks} /></h3>;
  if (u.kind === "text") {
    const cls = u.role === "dialogue" ? "pl-3 border-l-2 border-sky-500/60" : u.role === "thought" ? "italic text-ink-300" : u.role === "sfx" ? "font-bold tracking-wide" : u.role === "caption" ? "text-sm text-ink-300" : "";
    return <p data-unit={u.id} className={`whitespace-pre-wrap rounded p-1 leading-relaxed ${cls} ${ring}`}><Marked text={u.text ?? ""} marks={marks} /></p>;
  }
  if (u.kind === "image" && u.image && broken === u.id) {
    return (
      <div data-unit={u.id} role="alert" data-testid="magic-picture-failed" className={`rounded border border-dashed border-red-500/60 p-4 text-sm text-red-300 ${ring}`}>
        This captured picture could not be loaded from this computer just now. It is still part of the chapter.
        <button className="ml-3 rounded bg-ink-700 px-3 py-1 text-ink-100 hover:bg-ink-600" onClick={() => { setTries((n) => n + 1); setBroken(null); }}>↻ Try again</button>
      </div>
    );
  }
  if (u.kind === "image" && u.image) {
    // Strip (webtoon): full column width, as the Manga Reader's vertical mode.
    // Pages: fit the space under the controls, like its single-page view.
    const z = fit?.zoom ?? 1;
    return (
      <div className={z > 1 ? "overflow-x-auto" : undefined} data-testid="magic-picture-frame">
        <img
          data-unit={u.id}
          data-linked={linked ? "1" : undefined}
          data-zoom={z}
          src={magicImageUrl(s.id, u.image.sha) + (tries ? `?try=${tries}` : "")}
          onError={() => setBroken(u.id)}
          alt={u.alt || ""}
          width={u.image.w ?? undefined}
          height={u.image.h ?? undefined}
          className={`mx-auto block h-auto max-w-none ${strip ? "" : "rounded"} ${ring}`}
          style={{ width: pictureWidth(u.image.w, u.image.h, strip, fit) }}
          loading="lazy"
          draggable={false}
        />
      </div>
    );
  }
  return (
    <div data-unit={u.id} className={`rounded border border-dashed border-kin-500/60 p-3 text-sm text-kin-200 ${ring}`}>
      Image not captured{u.alt ? ` (“${u.alt}”)` : ""}. {u.note || "The browser gave only a link."}
    </div>
  );
}
