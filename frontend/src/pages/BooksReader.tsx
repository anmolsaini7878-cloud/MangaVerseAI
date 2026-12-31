// Books Reader: books in their own layout, separate from the manga Library and Reader.
//
// Reads the book's own text paragraph by paragraph with the existing narrator
// (browser voices or Mithi), highlights the paragraph being read, continues
// into the next chapter, and remembers the position. When the book is not in
// the narration language (Hindi/English), sections can be translated with Gemini
// (cached per section, one section ahead while reading); the original stays
// visible under each paragraph. Nothing is invented.
import { PageHeader } from "../components/ui/PageHeader";
import { EmptyState } from "../components/ui/EmptyState";
import { PanelLoader, VoiceWave } from "../components/ui/Brand";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "../router";
import { useNarration } from "../contexts/NarrationContext";
import { useLanguage } from "../contexts/LanguageContext";
import {
  coverUrl,
  deleteBook,
  getBook,
  getChapter,
  getChapterView,
  getLayout,
  listBooks,
  saveBookProgress,
  type BookPlace,
  arrivedParagraphs,
  translateSection,
  type BookDetail,
  type BookSummary,
  type SectionTranslation,
} from "../services/booksApi";
import { importAny, LIBRARY_CHANGED_EVENT, rememberImportRoute, routeFor } from "../services/apiClient";
import { ACCEPT_ATTRIBUTE, BOOK_FORMATS } from "../lib/importFiles";
import { GAP, loadLook, pageCount, pageOf, percentAt, placeAt, saveLook, SIZE, type BookLayout, type ChapterView, type Look } from "../lib/bookView";
import { BookPage } from "../components/books/BookPage";
import { PdfPages } from "../components/books/PdfPages";
import { BookSidebar, type Side } from "../components/books/BookSidebar";
import { LookPanel } from "../components/books/LookPanel";
import { Icon } from "../components/ui/Icon";
import { paragraphScript } from "../lib/bookScript";
import { isRead } from "../lib/narrationFlow";
import { goOnAt, lettersOf, sentenceAt, textCheck } from "../lib/heard";
import { flushOnLeave, PlaceSaver } from "../lib/placeSaver";
import { firstLetter, letterRect, lettersIn } from "../lib/pagePlace";
import { followArriving, readyFrom, untilReady } from "../lib/arriving";
import { cancelWaitingGemini, newSessionId } from "../services/storyApi";
import { askWithRecovery, type RecoveryWait } from "../lib/geminiRecovery";
import { aheadNow, MAX_SECTIONS_AHEAD, readySeconds } from "../lib/prepareAhead";
import { prepareInBackground } from "../lib/prepareLoop";
import { RecoveryNotice } from "../components/RecoveryNotice";
import { NarrationStage } from "../components/NarrationStage";
import { VoiceBufferNote } from "../components/VoiceBufferNote";
import { expectVoice, itemFor, timeline } from "../lib/narrationTimeline";
import { RecentlyDeleted, type RecentlyDeletedHandle } from "../components/RecentlyDeleted";
import { useToast } from "../components/ui/Toast";
import { BookNames } from "../components/BookNames";
import { Marked, MarksPanel } from "../components/MarksPanel";
import { SelectionTools } from "../components/SelectionTools";
import { useMarks } from "../hooks/useMarks";
import { around } from "../lib/marks";
import ReaderVoicePanel from "../components/ReaderVoicePanel";
import { loadLastPlace, saveLastPlace } from "../lib/lastSession";
import { useFullscreen } from "../hooks/useFullscreen";
import { APP_LANGUAGES, isAppLanguage, LANGUAGE_INFO, type AppLanguage } from "../lib/languages";
import { languageName } from "../lib/languageName";
import { SleepFiredNotice, SleepTimerControl } from "../components/SleepTimerControl";
import { useHold } from "../hooks/useHold";
import { readingStatus, readingStatusText } from "../lib/readingStatus";
import { useSleepTimer } from "../hooks/useSleepTimer";
import { AiStatusBar } from "../components/AiStatusBar";
import { GeminiQuotaWarning } from "../components/GeminiQuotaWarning";
import { clearProblem, isSharedProblem, loadProblem, saveProblem } from "../lib/activeProblem";

export function BooksPage({ bookId }: { bookId?: string }) {
  const navigate = useNavigate();
  return bookId ? (
    <BookView bookId={bookId} onBack={() => navigate("/books")} />
  ) : (
    <BookList onOpen={(id) => navigate(`/books/${id}`)} />
  );
}

function BookList({ onOpen }: { onOpen: (id: string) => void }) {
  const navigate = useNavigate();
  const [books, setBooks] = useState<BookSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const { toast } = useToast();
  const trash = useRef<RecentlyDeletedHandle>(null);
  const [deleting, setDeleting] = useState<BookSummary | null>(null);
  const [removing, setRemoving] = useState(false);
  const askedFrom = useRef<HTMLElement | null>(null);
  const closeDelete = () => { setDeleting(null); askedFrom.current?.focus(); };
  const remove = async (b: BookSummary) => {
    setRemoving(true);
    try {
      await deleteBook(b.book_id);
      setBooks((prev) => prev?.filter((x) => x.book_id !== b.book_id) ?? null);
      toast({ type: "success", title: "Moved to Recently deleted", message: `${b.title} — you can restore it below.` });
      void trash.current?.load();
    } catch (e) {
      toast({ type: "error", title: "The book was not deleted", message: e instanceof Error ? e.message : String(e) });
    } finally {
      setRemoving(false);
      setDeleting(null);
    }
  };

  const load = useCallback(() => {
    listBooks().then(setBooks).catch((e) => setError(String(e.message ?? e)));
  }, []);
  useEffect(load, [load]);
  // Refresh when something arrives from elsewhere (browser-extension capture, paste).
  useEffect(() => {
    window.addEventListener(LIBRARY_CHANGED_EVENT, load);
    return () => window.removeEventListener(LIBRARY_CHANGED_EVENT, load);
  }, [load]);

  const onFile = async (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      // Same universal import as the main Import dialog: the content decides.
      const r = await importAny([file]);
      rememberImportRoute(r);
      if (r.reader === "books") {
        load();
        onOpen(r.id);
      } else {
        window.dispatchEvent(new CustomEvent(LIBRARY_CHANGED_EVENT, { detail: { mangaId: r.id } }));
        navigate(routeFor(r));
      }
    } catch (e) {
      setError(`${file.name}: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  };

  return (
    <div className="mx-auto max-w-6xl text-ink-100">
      <PageHeader title="Books" jp="小説" actions={<>
        <input ref={input} type="file" accept={ACCEPT_ATTRIBUTE} className="hidden"
          data-testid="book-file" onChange={(e) => void onFile(e.target.files?.[0])} />
        <button onClick={() => input.current?.click()} disabled={busy}
          className="mv-btn mv-btn-primary">
          {busy ? "Importing…" : "+ Import book"}
        </button>
        <button onClick={() => window.dispatchEvent(new Event("mv-open-paste"))} data-testid="books-paste"
          title="Paste a copied web chapter or text (Ctrl+V works too)"
          className="mv-btn mv-btn-ghost">
          Paste chapter
        </button>
      </>}>
        {BOOK_FORMATS}, without copy protection — or paste a chapter (Paste / Ctrl+V).
        Picture books (comics, manga EPUBs, scanned pages) open in the Manga Reader automatically. Books stay on
        this computer, separate from your manga Library.
      </PageHeader>
      {error && <div role="alert" className="mv-note mv-note-error mb-4">{error}</div>}
      {books === null && !error && <PanelLoader label="Loading…" className="py-16" />}
      {books?.length === 0 && <EmptyState title="No books yet" description="Import a book or paste a chapter to start reading." action={{ label: "+ Import book", onClick: () => input.current?.click() }} />}
      {(() => {
        // The book read last (still in the list): straight back to its saved place.
        const lp = loadLastPlace();
        const last = lp?.kind === "book" ? books?.find((x) => x.book_id === lp.id) : undefined;
        return last ? (
          <div className="mv-panel mb-5 flex flex-wrap items-center gap-3 border-l-4 border-l-shu-500 p-4" data-testid="book-continue">
            <span className="flex-1 text-sm">Continue <b>{last.title}</b>{last.progress ? ` · section ${last.progress.chapter + 1}, paragraph ${last.progress.paragraph + 1}` : ""}</span>
            <button className="mv-btn mv-btn-primary" onClick={() => onOpen(last.book_id)} data-testid="book-continue-open">▶ Continue</button>
          </div>
        ) : null;
      })()}
      <ul className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
        {books?.map((b) => (
          <li key={b.book_id} className="relative">
            <button onClick={() => onOpen(b.book_id)} data-testid="book-card"
              className="mv-panel group flex h-full w-full overflow-hidden text-left hover:border-shu-500/70">
              {/* A cloth spine, and the book's own cover when it has one. */}
              <span className="w-3 shrink-0 bg-shu-700 transition-colors group-hover:bg-shu-500" aria-hidden="true" />
              {b.format !== "text" && b.format !== "txt" && <img src={coverUrl(b.book_id)} alt="" loading="lazy" onError={(e) => { e.currentTarget.style.display = "none"; }}
                className="w-24 shrink-0 self-stretch bg-ink-800 object-cover" />}
              <span className="min-w-0 flex-1 p-5">
              <div className="mv-display line-clamp-2 pr-8 text-2xl text-white">{b.title}</div>
              <div className="mt-2 text-sm text-ink-400">{b.author || "Unknown author"} · {b.chapter_count} sections · {b.word_count.toLocaleString()} words · {b.format.toUpperCase()}</div>
              {b.progress && <div className="mt-3 text-xs text-shu-300">Continue at section {b.progress.chapter + 1}{b.percent != null ? ` · ${b.percent}% read` : ""}</div>}
              {b.progress && <div className="mv-bar mt-2"><span style={{ width: `${b.percent ?? 0}%` }} /></div>}
              </span>
            </button>
            <button onClick={(e) => { askedFrom.current = e.currentTarget; setDeleting(b); }} aria-label={`Delete ${b.title}`} title="Delete this book…"
              className="absolute right-2 top-2 grid h-9 w-9 place-items-center rounded text-ink-400 hover:bg-red-900/40 hover:text-red-300">
              <Icon name="trash" className="h-4.5 w-4.5" />
            </button>
          </li>
        ))}
      </ul>
      <RecentlyDeleted ref={trash} kind="book" onRestored={load} />
      {deleting && (
        <div className="mv-overlay" role="dialog" aria-modal="true" aria-labelledby="del-book" onKeyDown={(e) => { if (e.key === "Escape" && !removing) closeDelete(); }}>
          <div className="mv-dialog max-w-md">
            <h2 id="del-book" className="mv-display mb-3 text-2xl text-white">Delete “{deleting.title}”?</h2>
            <p className="mb-2 text-sm text-ink-300">The book moves to <b>Recently deleted</b> with its place, bookmarks, notes, highlights and translations. You can restore it at the bottom of this page.</p>
            <p className="mb-4 text-xs text-ink-500">The file you imported from elsewhere on your computer is not touched.</p>
            <div className="flex flex-wrap justify-end gap-2">
              <button autoFocus onClick={closeDelete} disabled={removing} className="mv-btn mv-btn-ghost">Cancel</button>
              <button onClick={() => void remove(deleting)} disabled={removing} className="mv-btn mv-btn-danger" data-testid="book-delete-confirm">{removing ? "Moving…" : "Move to Recently deleted"}</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

type Translations = Record<number, string[]>;
const NONE: Translations = {};

function BookView({ bookId, onBack }: { bookId: string; onBack: () => void }) {
  const { speak, prefetch, voiceSeconds, prepareOpening, stop, pause, resume, state, error: voiceError, lang, setLang, engine, setMithiLanguage, setNarrationPage, setBookPronunciations } = useNarration();
  const [recovery, setRecovery] = useState<RecoveryWait | null>(null);
  const hold = useHold();
  const [ended, setEnded] = useState(false);
  const startedAtRef = useRef(-1); // section Play was pressed on, until something of it was read
  const [namesOpen, setNamesOpen] = useState(false);
  const { language, setLanguage } = useLanguage();
  // Same rule as Story Mode: browser narration follows the app language;
  // Mithi keeps its own saved narration language.
  useEffect(() => {
    if (engine === "browser" && lang !== language) setLang(language);
  }, [engine, language, lang, setLang]);
  const [book, setBook] = useState<BookDetail | null>(null);
  const [chapter, setChapter] = useState(0);
  const [paragraphs, setParagraphs] = useState<string[]>([]);
  const [current, setCurrent] = useState(0);
  const [reading, setReading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Translated narration (only when the book is not in the narration language).
  // They belong to ONE language: after a change nothing of the old one is
  // shown or read, also when its answer arrives late (it is saved on disk).
  const [translated, setTranslated] = useState<{ lang: string | null; sections: Translations }>({ lang: null, sections: NONE });
  const translations = translated.lang === lang ? translated.sections : NONE;
  const [useTranslated, setUseTranslated] = useState(true);
  const [translating, setTranslating] = useState<number | null>(null);
  const translationsRef = useRef<Translations>({});
  // The section being translated while it is already read: what is finished.
  const [arriving, setArriving] = useState<{ chapter: number; list: (string | null)[] } | null>(null);
  translationsRef.current = translations;
  const runRef = useRef(0);
  // How the book is laid out (lib/bookView). Its words and their numbers are
  // always those of the paragraphs; without a layout they are shown plainly.
  const [layout, setLayout] = useState<BookLayout | null>(null);
  const layoutRef = useRef<BookLayout | null>(null);
  const layoutAsked = useRef<Promise<BookLayout | null> | null>(null);
  const [view, setView] = useState<ChapterView | null>(null);
  const [look, setLookState] = useState<Look>(loadLook);
  const [side, setSide] = useState<Side | null>(null);
  const [backTo, setBackTo] = useState<{ chapter: number; paragraph: number } | null>(null);
  const [find, setFind] = useState<{ chapter: number; paragraph: number; quote: string } | null>(null);
  const [titleNow, setTitleNow] = useState(false); // the section's title is being read
  const [pageAt, setPageAt] = useState({ no: 0, count: 1 });
  // The place in the book: what is saved, and what Read aloud goes on from.
  // A new place (a click, another section) begins at its paragraph; how far it
  // was heard and what stood at the top of the page belong to one place only.
  const hereRef = useRef<BookPlace | null>(null);
  const saverRef = useRef<PlaceSaver<BookPlace & { client_ts: number }> | null>(null);
  useEffect(() => {
    const saver = new PlaceSaver<BookPlace & { client_ts: number }>((p, leaving) => saveBookProgress(bookId, p, leaving));
    saverRef.current = saver;
    return flushOnLeave(() => saver.flush());
  }, [bookId]);
  const keep = useCallback((place: BookPlace, soon = false) => {
    hereRef.current = place;
    saverRef.current?.save({ ...place, client_ts: Date.now() }, soon);
  }, []);
  const columnsRef = useRef<HTMLDivElement | null>(null);
  const quietRef = useRef(false); // the place changed because the reader scrolled there: do not scroll back
  const loadSeq = useRef(0);

  const bookLang = (book?.language || "").slice(0, 2).toLowerCase();
  const target = isAppLanguage(lang) ? lang : null;
  const restricted = !!book?.accessibility_only;
  // Accessibility-only text never leaves this computer (no online translation).
  const canTranslate = !!book && !restricted && !!target && !!bookLang && bookLang !== target;
  const translatedMode = canTranslate && useTranslated;
  const textRef = useRef<HTMLElement | null>(null);
  // Keyboard copy/cut fire at the focused element or <body>, not at the text,
  // so the guard sits on the document: any selection touching the restricted
  // text is refused, and the selection is cleared.
  useEffect(() => {
    if (!restricted) return;
    const guard = (e: Event) => {
      const el = textRef.current;
      const sel = document.getSelection();
      if (!el || !sel || sel.rangeCount === 0) return;
      for (let i = 0; i < sel.rangeCount; i++) {
        if (sel.getRangeAt(i).intersectsNode(el)) {
          e.preventDefault();
          sel.removeAllRanges();
          return;
        }
      }
    };
    document.addEventListener("copy", guard, true);
    document.addEventListener("cut", guard, true);
    return () => {
      document.removeEventListener("copy", guard, true);
      document.removeEventListener("cut", guard, true);
    };
  }, [restricted]);
  const targetName = target ? LANGUAGE_INFO[target].english : "";

  const loadChapter = useCallback(async (index: number, paragraph = 0) => {
    const seq = ++loadSeq.current;
    layoutAsked.current ??= getLayout(bookId).then((l) => { layoutRef.current = l; setLayout(l); return l; }, () => null);
    const [c, v] = await Promise.all([getChapter(bookId, index), layoutAsked.current.then((l) =>
      l?.kind === "epub" || l?.kind === "content" ? getChapterView(bookId, index).catch(() => null) : null)]);
    if (seq !== loadSeq.current) return c.paragraphs; // another section was opened meanwhile
    setChapter(index);
    setParagraphs(c.paragraphs);
    setView(v?.pages.length ? v : null);
    setCurrent(Math.max(0, Math.min(paragraph, c.paragraphs.length - 1)));
    return c.paragraphs;
  }, [bookId]);

  /** Translated paragraphs for a section (cache first; Gemini only if allowed). */
  // "now": someone is waiting for it - a temporary Gemini problem is waited
  // out and asked again by itself (bounded). "ahead": the next section, asked
  // once and quietly; reading asks for it itself when it gets there. A request
  // already running for the section is joined, never sent twice.
  const runningRef = useRef(new Map<string, Promise<SectionTranslation>>());
  const geminiErrorRef = useRef(false); // the shown error is Gemini's own problem: over as soon as Gemini works
  // The playback session its requests belong to (as in Story Mode): when it
  // ends, those not sent yet are dropped - only this window's.
  const sessionRef = useRef(newSessionId());
  const endSession = useCallback(() => {
    cancelWaitingGemini("book", bookId, sessionRef.current);
    sessionRef.current = newSessionId();
  }, [bookId]);
  const targetRef = useRef<string | null>(target);
  targetRef.current = target;
  // The sections after the one being read, prepared by the loop all readers
  // share (24 Dec: before, they were asked for once per section, and a busy
  // Gemini meant silence at the next section although there was time to ask again).
  const aheadFromRef = useRef(0);
  const aheadRunRef = useRef(0);
  const answersRef = useRef(0); // sections translated: Gemini works again
  const lastReplyRef = useRef<SectionTranslation | null>(null);
  const answerTimesRef = useRef<number[]>([]);
  const prepareSections = async (run: number, count: number) => {
    if (aheadRunRef.current === run) return;
    aheadRunRef.current = run;
    try {
      await prepareInBackground({
        alive: () => runRef.current === run,
        answers: () => answersRef.current,
        next: (leave) => {
          const from = aheadFromRef.current;
          const after = Array.from({ length: Math.max(0, count - from - 1) }, (_, k) => from + 1 + k);
          if (!after.some((x) => !translationsRef.current[x] && !leave.has(String(x)))) return "done";
          const ready = readySeconds(after.map((x) => {
            const t = translationsRef.current[x];
            return t ? t.reduce((n, p) => n + voiceSeconds(p), 0) : leave.has(String(x)) ? 0 : null;
          }));
          const window = after.slice(0, Math.max(1, aheadNow(ready, answerTimesRef.current, MAX_SECTIONS_AHEAD)));
          const todo = window.find((x) => !translationsRef.current[x] && !leave.has(String(x)));
          return todo === undefined ? "wait" : String(todo);
        },
        ask: async (id) => {
          const t0 = Date.now();
          lastReplyRef.current = null;
          const text = await ensureRef.current(Number(id), "ahead");
          const r = lastReplyRef.current as SectionTranslation | null;
          if (text) { answersRef.current += 1; answerTimesRef.current = [...answerTimesRef.current.slice(-9), (Date.now() - t0) / 1000]; }
          return { ok: Boolean(text), code: r ? r.error_code : "request_failed", retryAfterS: r?.retry_after_s, notSent: r?.not_sent };
        },
      });
    } finally { if (aheadRunRef.current === run) aheadRunRef.current = 0; }
  };

  const ensureTranslation = useCallback(async (index: number, how: "cached" | "now" | "ahead",
    alive: () => boolean = () => true, clicked = false): Promise<string[] | null> => {
    if (!target || targetRef.current !== target) return null;
    const have = translationsRef.current[index];
    if (have) return have;
    const waiting = how === "now";
    const key = `${bookId}|${target}|${index}`;
    const ask = async (tries = 0): Promise<SectionTranslation> => {
      if (how === "cached") return translateSection(bookId, index, target, true);
      const running = runningRef.current.get(key);
      if (running) {
        const r = await running.catch(() => null);
        if (r?.ok || !waiting) return r ?? { ok: false };
      }
      const p = translateSection(bookId, index, target, false, !waiting ? "ahead" : clicked && !tries ? "user" : "now", sessionRef.current);
      runningRef.current.set(key, p);
      try { return await p; } finally { if (runningRef.current.get(key) === p) runningRef.current.delete(key); }
    };
    if (waiting) setTranslating(index);
    try {
      const r = waiting
        ? await askWithRecovery(`Section ${index + 1}`, ask, (x) => ({ ok: x.ok, code: x.error_code, retryAfterS: x.retry_after_s, notSent: x.not_sent }),
          { alive: () => alive() && targetRef.current === target, held: hold.isHeld, onWait: (w) => { // (another language: this one is not asked again)
            setRecovery(w);
            if (w) timeline("retry_wait", itemFor("book", bookId, index), { seconds: (w.until - Date.now()) / 1000, code: w.held ? "not_sent" : w.code });
          } })
        : await ask();
      if (how === "ahead") lastReplyRef.current = r;
      if (!r) return null; // stopped, or reading moved on
      if (targetRef.current !== target) return null; // another language was chosen meanwhile
      if (waiting) setRecovery(null);
      if (r.ok && r.paragraphs) {
        translationsRef.current = { ...translationsRef.current, [index]: r.paragraphs }; // at once: the loop looks again before the next render
        setTranslated((t) => ({ lang: target, sections: { ...(t.lang === target ? t.sections : NONE), [index]: r.paragraphs! } }));
        const p = loadProblem(`book:${bookId}`);
        if (p?.kind === "page" && p.at === `${index}|${target}`) { clearProblem(`book:${bookId}`); setError(null); } // this section is translated now
        return r.paragraphs;
      }
      if (waiting) {
        const message = `Section ${index + 1} could not be translated: ${r.error ?? "unknown error"} Your place is kept: Read aloud asks again, Next › goes on with the next section.`;
        geminiErrorRef.current = isSharedProblem(r.error_code);
        if (!geminiErrorRef.current) saveProblem(`book:${bookId}`, { kind: "page", at: `${index}|${target}`, message });
        setError(message);
      }
      return null;
    } catch (e) {
      if (waiting && alive() && targetRef.current === target) {
        setRecovery(null);
        geminiErrorRef.current = true;
        setError(`Section ${index + 1} could not be translated: ${e instanceof Error ? e.message : String(e)}`);
      }
      return null;
    } finally {
      if (waiting && targetRef.current === target) setTranslating((x) => (x === index ? null : x));
    }
  }, [bookId, target, hold.isHeld]);
  /** Where Read aloud begins in `text`, the words spoken for a paragraph: after
   *  what was heard of it; else, scrolled into it, at the sentence on top. */
  const startIn = (ch: number, i: number, text: string): number => {
    const h = hereRef.current;
    if (h?.chapter !== ch || h.paragraph !== i) return 0;
    const top = h.view?.paragraph === i && h.view.page === undefined && h.view.of === lettersOf(text).length ? h.view.at : 0;
    return goOnAt(text, h) || (top ? sentenceAt(text, top) : 0);
  };
  const startInRef = useRef(startIn);
  startInRef.current = startIn;
  // Nothing plays: the voice for the paragraph Play starts with (as in Story Mode).
  useEffect(() => {
    const line = (translatedMode ? translations[chapter] : paragraphs)?.[current];
    const from = line ? startIn(chapter, current, line) : 0;
    const titled = current === 0 && !from && !translatedMode && layout?.titled[chapter] ? book?.chapters[chapter]?.title : null;
    const text = titled ?? line?.slice(from);
    if (engine !== "mithi" || !text || (state !== "idle" && state !== "stopped")) return;
    const t = setTimeout(() => prepareOpening(text, null, null), 700);
    return () => clearTimeout(t);
  }, [engine, state, translatedMode, translations, chapter, paragraphs, current, prepareOpening, layout, book]);
  const ensureRef = useRef(ensureTranslation);
  ensureRef.current = ensureTranslation;

  useEffect(() => {
    setNarrationPage(null, null); // book audio is not tied to a manga page
    void setBookPronunciations(bookId); // this book's names for the voice
    let cancelled = false;
    getBook(bookId)
      .then(async (b) => {
        if (cancelled) return;
        setBook(b);
        const section = b.progress?.chapter ?? 0;
        hereRef.current = b.progress ?? null;
        await loadChapter(section, b.progress?.paragraph ?? 0);
        if (cancelled) return;
        // A refresh keeps a problem that is still there: the voice that stopped
        // in this section, or a section Gemini's reply was no use for. A solved
        // one has been removed (ensureTranslation, play).
        const p = loadProblem(`book:${bookId}`);
        if (p?.kind === "voice") {
          const [c, i] = p.at.split(":").map(Number);
          if (c === section) setVoiceStopped(i);
          else clearProblem(`book:${bookId}`);
        } else if (p && p.at.endsWith(`|${targetRef.current}`)) setError(p.message);
      })
      .catch((e) => setError(String(e.message ?? e)));
    return () => {
      cancelled = true;
      runRef.current++; // leaving the book stops its reading loop
      endSession();
      void setBookPronunciations(null);
    };
  }, [bookId, loadChapter, setNarrationPage, setBookPronunciations, endSession]);

  // A saved translation of the open section is shown for free (no request).
  useEffect(() => {
    if (canTranslate) void ensureTranslation(chapter, "cached");
  }, [canTranslate, chapter, ensureTranslation]);

  // Stop audio when leaving the page.
  useEffect(() => () => stop(), [stop]);

  // ------------------------------------------------------- the page on screen
  const pdf = layout?.kind === "pdf" && look.view === "original" && !restricted;
  const visual = !pdf && view !== null && look.view === "original";
  const paged = !pdf && look.mode !== "scroll" && !(visual && view?.fixed);
  const translatedNow = translatedMode && Boolean(translations[chapter]); // two texts on the page instead of one
  const [more, setMore] = useState(false); // phones: the less used controls
  const setLook = (l: Partial<Look>) => setLookState((o) => { const n = { ...o, ...l }; saveLook(n); return n; });
  const elementOf = (i: number, ch = chapter) =>
    textRef.current?.querySelector<HTMLElement>(pdf ? `[data-para="${i}"][data-ch="${ch}"] > span` : `[data-para="${i}"]`) ?? null;

  /** The app's own scrolling: never taken for the reader's (28 Dec: a check
   *  left over from the scrolling before it ran in the middle of the way and
   *  made another paragraph the place). */
  const move = (box: HTMLElement, to: { top?: number; left?: number }, behavior: ScrollBehavior) => {
    const end = to.left !== undefined ? box.scrollWidth - box.clientWidth : box.scrollHeight - box.clientHeight;
    byAppRef.current = true;
    movingRef.current = { box, side: to.left !== undefined, to: Math.max(0, Math.min(end, to.left ?? to.top ?? 0)), at: -1 };
    box.scrollTo({ ...to, behavior });
    onScrolled();
  };
  const toStart = (behavior: ScrollBehavior = "auto") => { if (paged) toPage(0); else if (textRef.current) move(textRef.current, { top: 0 }, behavior); };
  const toPage = (no: number, behavior: ScrollBehavior = "auto") => {
    const box = columnsRef.current;
    if (!box) return;
    // Two pages side by side: an odd last page gets an empty one beside it.
    const end = box.lastElementChild as HTMLElement, twin = Number(getComputedStyle(box).columnCount) === 2;
    end.style.display = "none";
    if (twin && Math.round((2 * (box.scrollWidth + GAP)) / (box.clientWidth + GAP)) % 2) end.style.display = "block";
    const count = pageCount(box.scrollWidth, box.clientWidth);
    const n = Math.max(0, Math.min(count - 1, no));
    move(box, { left: n * (box.clientWidth + GAP) }, behavior);
    setPageAt({ no: n, count });
  };
  const pageOfElement = (el: HTMLElement) => {
    const box = columnsRef.current!;
    return pageOf((el.getClientRects()[0] ?? el.getBoundingClientRect()).left - box.getBoundingClientRect().left + box.scrollLeft, box.clientWidth);
  };
  /** Moves only the book's own page, never the app around it. */
  const scrollTo = (el: Element, block: "start" | "center", behavior: ScrollBehavior = "auto") => {
    const root = textRef.current;
    if (!root) return;
    const a = root.getBoundingClientRect(), r = el.getBoundingClientRect();
    move(root, { top: root.scrollTop + r.top - a.top - (block === "center" ? (a.height - r.height) / 2 : 12) }, behavior);
  };
  const showElement = (el: HTMLElement | null, behavior: ScrollBehavior, i = -1) => {
    if (!el) return;
    // Read aloud up to here: that line, when the paragraph is longer than the page.
    const h = hereRef.current, heard = h?.chapter === placeRef.current && h.paragraph === i && h.offset && h.check;
    const words = heard ? shownTextRef.current(i) : "";
    if (words && goOnAt(words, h) && !pdf && (paged ? el.getClientRects().length > 1 : el.getBoundingClientRect().height > (textRef.current?.clientHeight ?? 0) * 0.8)) {
      // Begun at the words on top of a page: that page, although their sentence begins before it.
      const top = h!.view?.paragraph === i && h!.view.page === undefined ? h!.view.at : 0;
      const r = letterRect(partsOf(i), Math.max(top, lettersOf(words.slice(0, h!.offset)).length));
      if (r) { showRect(r, behavior); return; }
    }
    if (paged && columnsRef.current) { toPage(pageOfElement(el), behavior); return; }
    scrollTo(el, el.getBoundingClientRect().height > (textRef.current?.clientHeight ?? 0) * 0.8 ? "start" : "center", behavior);
  };
  const showPlace = (i: number, behavior: ScrollBehavior = "smooth", ch = chapter) => {
    if (pdf) {
      const el = elementOf(i, ch);
      if (el) { showElement(el, behavior); return; }
      // The words of a far page are not laid out yet: the page first, then the line.
      const page = textRef.current?.querySelector(`[data-page="${layoutRef.current?.starts?.[ch]?.[i] ?? 0}"]`);
      if (page) scrollTo(page, "start");
      let n = 0;
      const t = setInterval(() => { const e = elementOf(i, ch); if (e || ++n > 20) { clearInterval(t); if (e && placeRef.current === ch && currentRef.current === i && !viewHere()) showElement(e, "auto"); } }, 100);
      return;
    }
    const title = titleNow ? textRef.current?.querySelector<HTMLElement>("[data-title]") : null;
    if (title) { showElement(title, behavior); return; }
    const h = hereRef.current;
    if (i === 0 && !reading && !(h?.chapter === ch && h.paragraph === 0 && h.offset)) { toStart(behavior); return; } // with its title and pictures
    showElement(elementOf(i), behavior, i);
  };
  const partsOf = (i: number) => [...(textRef.current?.querySelectorAll<HTMLElement>(`[data-para="${i}"]`) ?? [])];
  const shownTextRef = useRef<(i: number) => string>(() => "");
  /** Brings a line to the top of the page (or the page it is on). */
  const showRect = (r: DOMRect, behavior: ScrollBehavior = "auto") => {
    const root = textRef.current, box = columnsRef.current;
    if (paged && box) { toPage(pageOf(r.left - box.getBoundingClientRect().left + box.scrollLeft, box.clientWidth), behavior); return; }
    if (!root) return;
    move(root, { top: root.scrollTop + r.top - root.getBoundingClientRect().top - 12 }, behavior);
  };
  /** The saved top of the page, while it belongs to the place on the screen. */
  const viewHere = () => {
    const h = hereRef.current;
    return !readingRef.current && h?.view && h.chapter === placeRef.current && h.paragraph === currentRef.current && (h.view.page !== undefined) === pdf ? h.view : null;
  };
  /** The voice went on from one place of a paragraph to another: over the end of
   *  the page the page turns with it - unless the reader looks at another one. */
  const followVoice = (i: number, line: string, from: number, to: number) => {
    const box = columnsRef.current;
    if (!paged || !box || shownTextRef.current(i) !== line) return;
    const els = partsOf(i), page = (offset: number) => {
      const r = letterRect(els, lettersOf(line.slice(0, offset)).length);
      return r ? pageOf(r.left - box.getBoundingClientRect().left + box.scrollLeft, box.clientWidth) : 0;
    };
    const next = page(to);
    if (next > page(from) && page(from) === pageOf(box.scrollLeft + GAP, box.clientWidth)) toPage(next);
  };
  const followRef = useRef(followVoice);
  followRef.current = followVoice;
  /** The same words at the top again, whatever the letters look like now. */
  const showView = (v: NonNullable<BookPlace["view"]>) => {
    const root = textRef.current;
    if (!root) return;
    if (v.page !== undefined) {
      const page = root.querySelector(`[data-page="${v.page}"]`);
      if (!page) return;
      const r = page.getBoundingClientRect();
      move(root, { top: root.scrollTop + r.top - root.getBoundingClientRect().top + (r.height * v.at) / v.of }, "auto");
      return;
    }
    const chosen = elementOf(currentRef.current);
    // Other letters or a smaller window: the words on top must not push the place itself off the page.
    const keepPlace = () => { if (v.paragraph !== currentRef.current && chosen && !inView(chosen)) showElement(chosen, "auto", currentRef.current); };
    if (!v.of) { toStart(); keepPlace(); return; }
    // The first paragraph, chosen: with the title and pictures before it, when they fit on the page.
    if (!paged && !v.paragraph && !v.at && chosen && chosen.getBoundingClientRect().bottom - root.getBoundingClientRect().top + root.scrollTop < root.clientHeight) { toStart(); return; }
    const els = partsOf(v.paragraph), all = lettersIn(els);
    // Far paragraphs are only laid out when they are near: there first, then the line.
    if (els[0] && !paged) scrollTo(els[0], "start");
    const r = letterRect(els, Math.min(all - 1, v.of === all ? v.at : Math.round((v.at / v.of) * all)));
    if (r) showRect(r);
    keepPlace();
  };
  /** Any line of it can be seen. */
  const inView = (el: Element) => {
    const box = (paged ? columnsRef.current : textRef.current)?.getBoundingClientRect();
    return !!box && [...el.getClientRects()].some((r) => paged ? r.right > box.left + 2 && r.left < box.right - 2 : r.bottom > box.top + 8 && r.top < box.bottom - 8);
  };
  /** A paragraph the reader chose. The first one is not the same as the start
   *  of the section: a cover or a title page may come before it. */
  const chosenPlace = (i: number): BookPlace => (i === 0 && !pdf && partsOf(0).length ? { chapter, paragraph: 0, view: { paragraph: 0, at: 0, of: Math.max(1, lettersIn(partsOf(0))) } } : { chapter, paragraph: i });
  /** What the reader scrolled to: the first words in view. */
  const topOfPage = (): BookPlace["view"] => {
    const root = textRef.current;
    if (!root) return null;
    const box = (paged ? columnsRef.current ?? root : root).getBoundingClientRect();
    if (pdf) {
      const page = [...root.querySelectorAll<HTMLElement>("[data-page]")].find((x) => x.getBoundingClientRect().bottom > box.top + 1);
      if (!page) return null;
      const r = page.getBoundingClientRect();
      return { paragraph: 0, page: Number(page.dataset.page), at: Math.max(0, Math.round((10000 * (box.top - r.top)) / r.height)), of: 10000 };
    }
    if (paged ? (columnsRef.current?.scrollLeft ?? 0) < 4 : root.scrollTop < 4) return { paragraph: 0, at: 0, of: 0 };
    const reached = (r: DOMRect) => (paged ? r.left > box.left - 2 : r.bottom > box.top + 8);
    const all = [...root.querySelectorAll<HTMLElement>("[data-para]")];
    const k = all.findIndex((el) => [...el.getClientRects()].some(reached));
    if (k < 0) return null;
    let i = Number(all[k].dataset.para), els = partsOf(i), of = lettersIn(els), at = firstLetter(els, of, reached);
    const r = letterRect(els, at);
    // A picture fills the page: the last words before it, so that it is not passed.
    if (r && k > 0 && (paged ? r.left > box.right : r.top > box.top + box.height * 0.4)) { i = Number(all[k - 1].dataset.para); els = partsOf(i); of = lettersIn(els); at = Math.max(0, of - 1); }
    return of ? { paragraph: i, at, of } : null;
  };
  const byAppRef = useRef(false); // the last scrolling was the app's own ...
  const movingRef = useRef<{ box: HTMLElement; side: boolean; to: number; at: number } | null>(null); // ... and where it goes
  /** Read by hand: the words on top belong to the saved place. */
  const noteTop = () => {
    if (readingRef.current || !paragraphs.length) return;
    const h = hereRef.current, view = topOfPage();
    if (!view) return;
    const place: BookPlace = h?.chapter === placeRef.current && h.paragraph === currentRef.current ? { ...h, view } : { chapter: placeRef.current, paragraph: currentRef.current, view };
    if (h && h.view && JSON.stringify(h.view) === JSON.stringify(view) && h.paragraph === place.paragraph && h.chapter === place.chapter) return;
    // Scrolled away from the line the voice had reached: reading goes on where the reader is.
    if (place.offset && !pdf) {
      const words = shownTextRef.current(place.paragraph), box = (paged ? columnsRef.current : textRef.current)?.getBoundingClientRect();
      const r = goOnAt(words, place) ? letterRect(partsOf(place.paragraph), lettersOf(words.slice(0, place.offset)).length) : null;
      if (r && box && (paged ? r.right < box.left || r.left > box.right : r.bottom < box.top || r.top > box.bottom)) { delete place.offset; delete place.check; }
    }
    keep(place);
  };
  /** The place on the screen again: as it was left, else its paragraph. */
  const showHere = (i: number, behavior: ScrollBehavior = "smooth", ch = chapter) => {
    const v = viewHere();
    if (v) showView(v); else showPlace(i, behavior, ch);
  };
  const showRef = useRef(showHere);
  showRef.current = showHere;
  const currentRef = useRef(current);
  currentRef.current = current;

  useEffect(() => {
    if (quietRef.current) { quietRef.current = false; return; }
    showRef.current(current);
  }, [current, chapter, titleNow]);
  // Another look, another size of the window: the same words stay in view.
  useEffect(() => { const t = setTimeout(() => showRef.current(currentRef.current, "auto"), 30); return () => clearTimeout(t); }, [look, view, layout, side, translatedNow]);
  useEffect(() => {
    const el = textRef.current;
    if (!el) return;
    let first = true, t = 0;
    const ro = new ResizeObserver(() => {
      if (first) { first = false; return; }
      clearTimeout(t);
      t = window.setTimeout(() => showRef.current(currentRef.current, "auto"), 120);
    });
    ro.observe(el);
    return () => { clearTimeout(t); ro.disconnect(); };
  }, []);

  // The paragraph being read, shown on the page without building it again.
  useEffect(() => {
    const root = textRef.current;
    if (!root || !visual) return;
    root.querySelectorAll("[data-current]").forEach((x) => x.removeAttribute("data-current"));
    root.querySelectorAll(titleNow ? "[data-title]" : `[data-para="${current}"]`).forEach((x) => x.setAttribute("data-current", ""));
  });

  // Scrolling is reading, too: the first paragraph in view becomes the place
  // (never while the voice leads, never when the place is still in view).
  const scrolledRef = useRef(0);
  const placeInView = () => {
    const root = textRef.current;
    if (!root || reading || !paragraphs.length) return;
    const box = (paged ? columnsRef.current ?? root : root).getBoundingClientRect();
    const seen = (el: Element) => { const r = el.getClientRects()[0] ?? el.getBoundingClientRect(); return paged ? r.right > box.left + 2 && r.left < box.right - 2 : r.bottom > box.top + 8 && r.top < box.bottom - 8; };
    if (pdf) {
      const l = layoutRef.current!;
      const mid = box.top + box.height * 0.3;
      const now = root.querySelector(`[data-page="${l.starts?.[chapter]?.[current] ?? 0}"]`);
      if (now && seen(now)) return;
      const page = [...root.querySelectorAll<HTMLElement>("[data-page]")].find((x) => x.getBoundingClientRect().bottom > mid);
      const at = page && l.firsts?.[Number(page.dataset.page)];
      if (!at) return;
      quietRef.current = true;
      if (at[0] === chapter) { if (at[1] === current) quietRef.current = false; setCurrent(at[1]); } else void loadChapter(at[0], at[1]);
      keep({ chapter: at[0], paragraph: at[1], view: topOfPage() });
      return;
    }
    const mine = elementOf(current);
    if (mine && inView(mine)) return;
    const first = [...root.querySelectorAll<HTMLElement>("[data-para]")].find(seen);
    if (!first) return;
    const i = Number(first.dataset.para);
    if (i === current) return;
    quietRef.current = true;
    setCurrent(i);
    currentRef.current = i;
    keep({ chapter, paragraph: i });
  };
  const placeInViewRef = useRef(placeInView);
  placeInViewRef.current = () => {
    const m = movingRef.current;
    if (byAppRef.current && m) {
      const at = m.side ? m.box.scrollLeft : m.box.scrollTop;
      const there = Math.abs(at - m.to) <= 2 || !m.box.isConnected;
      if (!there && at !== m.at) { m.at = at; onScrolled(); return; } // still on its way
      byAppRef.current = false;
      if (there) return;
      // It stopped somewhere else: the reader has scrolled on meanwhile.
    }
    placeInView();
    noteTop();
  };
  const byHand = () => { byAppRef.current = false; };
  const onScrolled = () => { clearTimeout(scrolledRef.current); scrolledRef.current = window.setTimeout(() => placeInViewRef.current(), 350); };
  useEffect(() => () => clearTimeout(scrolledRef.current), []);

  /** One page on or back; at the end of a section into the next one. */
  const turn = (d: 1 | -1) => {
    const box = columnsRef.current;
    if (!box) return;
    const no = pageOf(box.scrollLeft + GAP, box.clientWidth) + d;
    if (no >= 0 && no < pageCount(box.scrollWidth, box.clientWidth)) { toPage(no); byHand(); onScrolled(); }
    else if (d > 0) void goChapter(chapter + 1);
    else if (chapter > 0) void goChapter(chapter - 1).then(() => setTimeout(() => { toPage(1e6); byHand(); onScrolled(); }, 80));
  };
  // A paragraph that goes on over the page: the page turns when the voice gets there.
  useEffect(() => {
    const box = columnsRef.current, el = paged && reading && state === "playing" && !titleNow ? elementOf(current) : null;
    if (!box || !el) return;
    const per = new Map<number, number>();
    for (const r of el.getClientRects()) {
      const n = pageOf(r.left - box.getBoundingClientRect().left + box.scrollLeft, box.clientWidth);
      per.set(n, (per.get(n) ?? 0) + r.height);
    }
    const all = [...per.values()].reduce((a, b) => a + b, 0), seconds = voiceSeconds((shown?.[current] ?? paragraphs[current]) || "");
    // Going on in the middle (Continue, after a pause): from the page and the time of that line.
    const said = shownTextRef.current(current), h0 = hereRef.current, from = h0?.chapter === chapter && h0.paragraph === current ? goOnAt(said, h0) / (said.length || 1) : 0;
    const pages = [...per.entries()].sort((a, b) => a[0] - b[0]);
    let before = 0, at = pages[0]?.[0] ?? 0;
    const timers = pages.slice(0, -1).flatMap(([n, h]) => {
      before += h;
      if (before / all <= from) { at = n + 1; return []; }
      return [setTimeout(() => toPage(n + 1), 1000 * seconds * (before / all - from))];
    });
    if (from && at > pageOf(box.scrollLeft + GAP, box.clientWidth)) toPage(at);
    return () => timers.forEach(clearTimeout);
  }, [paged, reading, state, current, titleNow]); // eslint-disable-line react-hooks/exhaustive-deps

  // Auto: reading flows on into the next section (as before). Manual: one
  // section at a time, like the Manga Reader's Manual mode. Remembered.
  const [progression, setProgressionState] = useState<"auto" | "manual">(() => {
    try { return localStorage.getItem("mv.books.progression") === "manual" ? "manual" : "auto"; } catch { return "auto"; }
  });
  const [voiceStopped, setVoiceStopped] = useState<number | null>(null);
  useEffect(() => { if (reading) setVoiceStopped(null); }, [reading, current]);
  const stopAtVoice = (section: number, i: number) => {
    setVoiceStopped(i);
    saveProblem(`book:${bookId}`, { kind: "voice", at: `${section}:${i}`, message: "voice" });
  };
  const geminiCleared = () => { if (geminiErrorRef.current) { geminiErrorRef.current = false; setError(null); } };
  const progressionRef = useRef(progression);
  progressionRef.current = progression;
  const setProgression = (v: "auto" | "manual") => {
    setProgressionState(v);
    try { localStorage.setItem("mv.books.progression", v); } catch { /* not remembered */ }
  };

  const spokenRef = useRef("");
  const placeRef = useRef(0);
  placeRef.current = chapter;
  const readingRef = useRef(false);
  readingRef.current = reading;
  // Set while the narration language changes: where reading goes on after it.
  const goOnRef = useRef<{ lang: AppLanguage; chapter: number; at: number } | null>(null);
  const stopReading = useCallback((why = "stop_button") => {
    goOnRef.current = null; // Stop, another section or leaving also ends that
    if (readingRef.current) { timeline("stopped", itemFor("book", bookId, placeRef.current), { code: why }); setEnded(true); endSession(); }
    else if (runningRef.current.size) endSession(); // a section asked for with the button and left
    runRef.current++;
    stop();
    hold.set(false);
    setTitleNow(false);
    setReading(false);
    setRecovery(null);
  }, [stop, hold.set, bookId, endSession]);
  // Pause also works while a section is being translated (22 Dec: the button
  // was there, but reading started anyway when the translation arrived).
  const pauseReading = () => {
    timeline("paused", itemFor("book", bookId, chapter));
    if (state === "playing") pause(); else hold.set(true);
  };
  const resumeReading = () => {
    timeline("resumed", itemFor("book", bookId, chapter));
    hold.set(false);
    if (state === "paused") resume();
  };
  useEffect(() => { if (hold.held && state === "playing") { hold.set(false); pause(); } }, [hold, state, pause]);

  // Sleep timer: after some minutes, or when this section has been read. The
  // place is saved at every paragraph, so Resume starts where it stopped.
  const sleep = useSleepTimer(() => { stopReading("sleep_timer"); return reading; });
  const { pageEnded, clearFired } = sleep;

  // `goOn`: from where the paragraph was left (Read aloud, Continue, trying
  // again). Without it (a paragraph chosen by hand) from its beginning.
  const play = useCallback(async (fromChapter: number, fromParagraph: number, withTitle = fromParagraph === 0, goOn = false) => {
    if (!book) return;
    clearFired();
    const run = ++runRef.current;
    setTitleNow(false);
    clearProblem(`book:${bookId}`); // tried again now; if it fails again, it is saved again
    setError(null);
    setRecovery(null);
    hold.set(false);
    setEnded(false);
    startedAtRef.current = fromChapter;
    setReading(true);
    timeline("play_click", itemFor("book", bookId, fromChapter));
    let voiceFor = -1; // the section whose first sound is logged
    let ch = fromChapter;
    let i = fromParagraph;
    let paras: string[] | null = null; // the section's own text: how many paragraphs there are
    // What is spoken: the own text, or its translation as far as it has arrived.
    let words: (string | null)[] = [];
    let whole = true;
    let exact = goOn;
    let title = withTitle && !(exact && hereRef.current?.chapter === ch && hereRef.current.paragraph === i && hereRef.current.offset); // the section's own title is read before its first paragraph
    while (runRef.current === run) {
      if (paras === null) {
        // The text to narrate: the translation in translated mode (the
        // original stays on screen), otherwise the book's own text.
        let original: string[];
        try {
          original = ch === fromChapter && paragraphs.length ? paragraphs : await loadChapter(ch, 0);
        } catch (e) {
          setError(String(e instanceof Error ? e.message : e));
          break;
        }
        if (runRef.current !== run) return;
        paras = original;
        words = original;
        whole = true;
        const have = translatedMode ? translationsRef.current[ch] : undefined;
        if (translatedMode && target) {
          const section = ch;
          const here = () => runRef.current === run && ch === section;
          words = have ?? [];
          whole = Boolean(have);
          if (!have) {
            // Reading starts with the first finished paragraph (26 Dec); the
            // whole answer, checked once more, takes over when it is there.
            void ensureTranslation(section, "now", here, section === fromChapter).then((tr) => {
              if (!here()) return;
              if (tr) { words = tr; answersRef.current += 1; void prepareSections(run, book.chapter_count); }
              whole = true;
              setArriving(null);
            });
            void followArriving({ alive: here, done: () => whole, look: () => arrivedParagraphs(bookId, section, target),
              use: (list) => { words = list.map((p, k) => p ?? words[k] ?? null); setArriving({ chapter: section, list: words }); } });
          } else {
            answersRef.current += 1;
          }
          aheadFromRef.current = ch;
          if (have) void prepareSections(run, book.chapter_count);
        }
      }
      if (i >= paras.length) {
        if (pageEnded()) { // "after this section": resume with the next one
          if (ch + 1 < book.chapter_count) { void loadChapter(ch + 1, 0); keep({ chapter: ch + 1, paragraph: 0 }); }
          return;
        }
        if (ch + 1 >= book.chapter_count) break; // end of the book
        if (progressionRef.current === "manual") break; // Manual: this section only
        ch += 1;
        i = 0;
        title = true;
        paras = null;
        continue;
      }
      if (title && i === 0) {
        title = false;
        const words0 = book.chapters[ch]?.title;
        // Only a title printed in the book, and only in the book's own language: it is not translated.
        if (!translatedMode && words0 && layoutRef.current?.titled[ch]) {
          setCurrent(0);
          setTitleNow(true);
          if (!(await hold.passed(() => runRef.current === run))) return;
          if (voiceFor !== ch) { voiceFor = ch; expectVoice(itemFor("book", bookId, ch)); }
          spokenRef.current = `${ch}:title`;
          const saying = speak(words0, paragraphScript(words0));
          prefetch(paras.slice(0, 60).map((text) => ({ text, script: paragraphScript(text) })));
          const said = await saying;
          if (runRef.current !== run) return;
          setTitleNow(false);
          if (!isRead(said)) { stopAtVoice(ch, 0); break; }
        }
      }
      if (!words[i] && !whole && !(await untilReady(() => Boolean(words[i]) || whole, () => runRef.current === run))) return;
      const line = words[i];
      if (!line) break; // not translated: honest stop, never silently another language
      let from = exact ? startInRef.current(ch, i, line) : 0;
      exact = false;
      if (from >= line.length) { // left exactly at its end: the next one, if there is one
        if (i + 1 < paras.length || (ch + 1 < book.chapter_count && progressionRef.current === "auto")) { i += 1; continue; }
        from = 0;
      }
      const check = textCheck(line), at = { chapter: ch, paragraph: i };
      setCurrent(i);
      const h = hereRef.current, view = from && h?.chapter === ch && h.paragraph === i ? h.view : null;
      keep(from ? { ...at, offset: from, check, ...(view ? { view } : {}) } : at);
      let last = from;
      if (!(await hold.passed(() => runRef.current === run))) return;
      // Narration and quoted dialogue as separate parts: natural pauses and
      // pace changes with browser voices (words unchanged, no speakers guessed).
      if (voiceFor !== ch) { voiceFor = ch; expectVoice(itemFor("book", bookId, ch)); }
      spokenRef.current = `${ch}:${i}`;
      const speaking = speak(line, paragraphScript(line), null, { from, heard: (offset) => {
        if (runRef.current !== run) return;
        keep({ ...at, offset, check }, true);
        followRef.current(i, line, last, offset);
        last = offset;
      } });
      // The next paragraph's voice is prepared while this one is heard
      // (22 Dec, Mithi: 0.7-4.5 s of silence between paragraphs before).
      // And all that follow it, into the next section (24 Dec: one paragraph
      // before). Only text that is really there.
      const list = (l: string[]) => l.slice(0, 60).map((text) => ({ text, script: paragraphScript(text) }));
      const rest = readyFrom(words, i + 1);
      prefetch(list(rest));
      if (whole && rest.length < 8 && ch + 1 < book.chapter_count && progressionRef.current === "auto") {
        const at = i;
        const more = translatedMode ? Promise.resolve(translationsRef.current[ch + 1]) : getChapter(bookId, ch + 1).then((c) => c.paragraphs);
        void more.then((p) => { if (p?.length && runRef.current === run && spokenRef.current === `${ch}:${at}`) prefetch(list([...rest, ...p])); }).catch(() => undefined);
      }
      const spoken = await speaking;
      if (runRef.current !== run) return;
      // Only a paragraph spoken to its end is passed (lib/narrationFlow).
      if (!isRead(spoken)) { stopAtVoice(ch, i); break; }
      startedAtRef.current = -1;
      if (i === paras.length - 1) keep(at); // nothing may follow: another Read aloud reads it again
      i += 1;
    }
    if (runRef.current === run) setReading(false);
  }, [book, bookId, loadChapter, speak, prefetch, paragraphs, translatedMode, target, ensureTranslation, pageEnded, clearFired, hold, keep]);

  const playRef = useRef(play);
  playRef.current = play;

  // Narration language, chosen right here (26 Dec, the owner's request). It is
  // the app's one saved narration language, not the language of the book. The
  // place stays; what was being read goes on from the same paragraph.
  const chooseLanguage = (next: AppLanguage) => {
    if (next === target) return;
    const goOn = reading && state !== "paused" && !hold.held;
    stopReading("language_change");
    setVoiceStopped(null);
    setError(null);
    setArriving(null);
    setTranslating(null);
    setUseTranslated(true); // somebody who picks Hindi wants to hear Hindi
    goOnRef.current = goOn ? { lang: next, chapter, at: current } : null;
    setLanguage(next);
    if (engine === "mithi") void setMithiLanguage(next as "hi" | "en");
  };
  useEffect(() => {
    const go = goOnRef.current;
    if (!go || go.lang !== target || go.chapter !== chapter) return;
    goOnRef.current = null;
    void play(go.chapter, go.at, undefined, true); // another text: from the start of its paragraph
  }, [target, chapter, play]);
  useEffect(() => { if (!readingRef.current) { setRecovery(null); setTranslating(null); } }, [target]); // what waited was for the language before

  const goChapter = async (index: number, paragraph = 0) => {
    if (!book || index < 0 || index >= book.chapter_count) return;
    stopReading("page_change");
    setVoiceStopped(null);
    setError(null);
    clearProblem(`book:${bookId}`);
    try {
      await loadChapter(index, paragraph);
      keep({ chapter: index, paragraph });
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    }
  };

  /** One paragraph back or forward: reading goes on from there, or only the
   *  saved place moves when nothing is being read. */
  const goParagraph = (i: number) => {
    if (i < 0 || i >= paragraphs.length) return;
    setCurrent(i);
    if (reading) void play(chapter, i);
    else keep(chosenPlace(i));
  };

  /** Contents, search, links, notes: straight to a place; "Back" returns. */
  const goPlace = async (ch: number, i: number, to: { id?: string; quote?: string; page?: number; back?: boolean } = {}) => {
    if (to.back !== false) setBackTo({ chapter, paragraph: current });
    setFind(to.quote ? { chapter: ch, paragraph: i, quote: to.quote } : null);
    if (ch !== chapter) await goChapter(ch, i);
    else {
      if (reading) stopReading("page_change");
      setCurrent(i);
      keep(chosenPlace(i));
    }
    setTimeout(() => {
      const root = textRef.current;
      if (to.page !== undefined && pdf) { const page = root?.querySelector(`[data-page="${to.page}"]`); if (page) { scrollTo(page, "start"); byHand(); } return; }
      const el = to.id && !pdf ? root?.querySelector<HTMLElement>(`#${CSS.escape(to.id)}`) : null;
      if (!root || !el) { showRef.current(i, "auto", ch); return; }
      if (paged) showElement(el, "auto"); else scrollTo(el, "start");
      const all = [...root.querySelectorAll<HTMLElement>("[data-para]")];
      const at = el.closest<HTMLElement>("[data-para]") ?? all.find((x) => el.contains(x) || (el.compareDocumentPosition(x) & Node.DOCUMENT_POSITION_FOLLOWING) !== 0);
      if (at && Number(at.dataset.para) !== currentRef.current) {
        quietRef.current = true;
        setCurrent(Number(at.dataset.para));
        // At once: another timer may show the place again before the page is built anew (28 Dec: back to the top of the section).
        currentRef.current = Number(at.dataset.para);
        keep({ chapter: ch, paragraph: Number(at.dataset.para) });
      }
    }, 80);
  };
  const goPlaceRef = useRef(goPlace);
  goPlaceRef.current = goPlace;
  const onLink = useCallback((ch: number, id?: string) => void goPlaceRef.current(ch, 0, { id }), []);

  const now = readingStatus({ reading, audio: state, held: hold.held, recovering: recovery !== null, waiting: translating !== null,
    first: startedAtRef.current >= 0, problem: error !== null || voiceStopped !== null });
  shownTextRef.current = (i) => (translatedMode ? translations[chapter]?.[i] : null) ?? paragraphs[i] ?? "";
  const shown = translatedMode ? translations[chapter] ?? (reading && arriving?.chapter === chapter ? arriving.list : undefined) : undefined;

  // "Continue where you left off" (Dashboard / Books list) returns here; the
  // exact paragraph is the book's own saved progress.
  useEffect(() => {
    if (book) saveLastPlace({ kind: "book", id: bookId, title: book.title, detail: `section ${chapter + 1} of ${book.chapter_count}` });
  }, [bookId, book, chapter]);

  const marks = useMarks("book", bookId);
  const [notesOpen, setNotesOpen] = useState(false);
  const here = useMemo(() => marks.marks.filter((m) => m.section === chapter), [marks.marks, chapter]);
  const found = useMemo(() => (find?.chapter === chapter ? { paragraph: find.paragraph, quote: find.quote } : null), [find, chapter]);
  const sectionRef = useRef(chapter); // of the words selected (a PDF shows all sections at once)
  const placeOf = (node: Node) => {
    const el = (node instanceof Element ? node : node.parentElement)?.closest<HTMLElement>("[data-para]");
    if (!el) return null;
    const i = Number(el.dataset.para);
    sectionRef.current = el.dataset.ch ? Number(el.dataset.ch) : chapter;
    if (sectionRef.current !== chapter) return { at: i, context: el.textContent ?? "" };
    return { at: i, context: around(paragraphs, i) + (shown?.[i] ? `\n\n(Shown translation of this paragraph:)\n${shown[i]}` : "") };
  };

  const fsRef = useRef<HTMLDivElement | null>(null);
  const fullscreen = useFullscreen(fsRef);
  // Full screen: the controls lie over the page and go away while nobody needs them.
  const chromeRef = useRef<HTMLDivElement | null>(null);
  const [idle, setIdle] = useState(false);
  const needed = side !== null || namesOpen || notesOpen || error !== null || voiceStopped !== null || recovery !== null;
  useEffect(() => {
    if (!fullscreen.on) { setIdle(false); return; }
    let t = 0;
    const wake = () => { setIdle(false); clearTimeout(t); t = window.setTimeout(() => { if (!chromeRef.current?.matches(":hover, :focus-within")) setIdle(true); }, 3000); };
    wake();
    const el = fsRef.current;
    const kinds = ["pointermove", "pointerdown", "keydown"] as const;
    kinds.forEach((k) => el?.addEventListener(k, wake));
    return () => { clearTimeout(t); kinds.forEach((k) => el?.removeEventListener(k, wake)); };
  }, [fullscreen.on]);
  const swipe = useRef<{ x: number; y: number } | null>(null);
  const wheelRef = useRef(0);

  // Keyboard, like the Manga Reader and Magic: ← / → change section (never
  // while typing in a field).
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      if (paged && ["ArrowLeft", "ArrowRight", "PageUp", "PageDown"].includes(e.key)) { e.preventDefault(); turn(e.key === "ArrowLeft" || e.key === "PageUp" ? -1 : 1); return; }
      if ((e.key === "+" || e.key === "=" || e.key === "-") && !pdf) { e.preventDefault(); setLook({ size: Math.max(SIZE.min, Math.min(SIZE.max, look.size + (e.key === "-" ? -SIZE.step : SIZE.step))) }); return; }
      if (e.key === "ArrowLeft" && chapter > 0) { e.preventDefault(); void goChapter(chapter - 1); }
      if (e.key === "ArrowRight" && book && chapter < book.chapter_count - 1) { e.preventDefault(); void goChapter(chapter + 1); }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [chapter, book, goChapter, stopReading]);

  const percent = book ? percentAt(book.chapters, chapter, paragraphs, current) : 0;
  const pdfPage = pdf ? layout?.starts?.[chapter]?.[current] ?? 0 : 0;
  const plain = paragraphs.map((p, i) => (
    <p key={`${chapter}-${i}`} data-para={i}
      className={`mb-4 cursor-pointer rounded px-2 py-1 [content-visibility:auto] [contain-intrinsic-size:auto_6rem] ${i === current && !titleNow ? "bg-shu-500/15 ring-1 ring-shu-500/50" : "hover:bg-shu-500/5"}`}>
      <Marked text={shown?.[i] ?? p} marks={here.filter((m) => m.anchor === String(i))} />
      {here.some((m) => m.type === "bookmark" && m.anchor === String(i)) && <span className="ml-2 text-shu-400" title="Bookmark" aria-label="Bookmark">◆</span>}
      {shown?.[i] && <span className="mt-1 block text-[0.8em] opacity-65" data-testid="book-original"><Marked text={p} marks={here.filter((m) => m.anchor === String(i))} /></span>}
    </p>
  ));
  const sheet = visual && view
    ? <BookPage view={view} title={book?.chapters[chapter]?.title ?? ""} look={look} shown={shown} marks={here} find={found} onGo={onLink} />
    : <><h2 data-title="" className={`mv-display mb-7 rounded px-2 text-3xl ${titleNow ? "bg-shu-500/15 ring-1 ring-shu-500/50" : ""}`}>{book?.chapters[chapter]?.title}</h2>{plain}</>;
  const sheetStyle = { fontSize: `${(1.16 * look.size) / 100}rem`, lineHeight: look.line || 1.8,
    ...(look.align !== "book" ? { textAlign: look.align } : {}), ...(look.font !== "book" && !visual ? { fontFamily: look.font === "serif" ? "Georgia, serif" : "system-ui, sans-serif" } : {}) };

  return (
    <div ref={fsRef} className={`relative flex flex-col bg-ink-900 text-ink-100 ${fullscreen.on ? "h-full" : "mv-book-view overflow-clip rounded-xl border border-[var(--mv-line)]"}`}>
      <div ref={chromeRef} data-testid="book-chrome" data-more={more || undefined} className={`mv-book-chrome ${fullscreen.on ? "mv-book-chrome-over" : ""}`} hidden={fullscreen.on && idle && !needed}>
      <div className="flex flex-wrap items-center gap-2 border-b border-[var(--mv-line)] p-3 text-sm">
        <button onClick={() => { stopReading("left_page"); onBack(); }} className="mv-btn mv-btn-ghost mv-btn-sm">← Books</button>
        <div className="min-w-32 flex-1">
          <div className="mv-display truncate text-lg text-white">{book?.title ?? (error ? "Book not opened" : "Loading…")}</div>
          <div className="truncate text-xs text-ink-400">{book?.author}</div>
        </div>
        <button onClick={() => void goChapter(chapter - 1)} disabled={chapter <= 0}
          className="mv-book-more mv-btn mv-btn-ghost mv-btn-sm">‹ Prev</button>
        <select aria-label="Chapter" value={chapter} onChange={(e) => void goChapter(Number(e.target.value))} data-testid="book-chapter"
          className="mv-book-more min-h-9 max-w-[16rem] rounded border border-ink-600 bg-ink-800 px-2 text-sm">
          {book?.chapters.map((c) => <option key={c.index} value={c.index}>{c.index + 1}. {c.title}</option>)}
        </select>
        <button onClick={() => void goChapter(chapter + 1)} disabled={!book || chapter >= book.chapter_count - 1}
          className="mv-book-more mv-btn mv-btn-ghost mv-btn-sm">Next ›</button>
        {reading && (state === "paused" || hold.held ? (
          <button onClick={resumeReading} data-testid="book-resume" className="mv-btn mv-btn-primary mv-btn-sm">▶ Resume</button>
        ) : (
          <button onClick={pauseReading} data-testid="book-pause" className="mv-btn mv-btn-ghost mv-btn-sm">⏸ Pause</button>
        ))}
        {reading ? (
          <button onClick={() => stopReading()} data-testid="book-stop" className="mv-btn mv-btn-ghost mv-btn-sm">■ Stop</button>
        ) : (
          <button onClick={() => void play(chapter, current, undefined, true)} disabled={!paragraphs.length}
            data-testid="book-play" className="mv-btn mv-btn-primary mv-btn-sm">▶ Read aloud</button>
        )}
        <select value={target ?? ""} onChange={(e) => chooseLanguage(e.target.value as AppLanguage)} data-testid="book-lang"
          aria-label="Narration language" title="The language you hear. A book in another language is translated for it; your place stays."
          className="mv-book-more min-h-9 rounded border border-ink-600 bg-ink-800 px-2 text-sm">
          {target === null && <option value="" disabled>Language</option>}
          {APP_LANGUAGES.map((l) => {
            const noVoice = engine === "mithi" && l !== "hi" && l !== "en";
            return <option key={l} value={l} disabled={noVoice}>{LANGUAGE_INFO[l].english}{noVoice ? " (needs the browser voice)" : ""}</option>;
          })}
        </select>
        <select value={progression} onChange={(e) => setProgression(e.target.value as "auto" | "manual")} data-testid="book-progression"
          aria-label="Progression" title="Auto reads on into the next section; Manual reads one section, then stops."
          className="mv-book-more min-h-9 rounded border border-ink-600 bg-ink-800 px-2 text-sm">
          <option value="auto">Auto</option>
          <option value="manual">Manual</option>
        </select>
        <span className="mv-book-more inline-flex gap-1">
          <button onClick={() => goParagraph(current - 1)} disabled={current <= 0} data-testid="book-para-prev"
            title="Previous paragraph" aria-label="Previous paragraph" className="mv-btn mv-btn-ghost mv-btn-sm">‹ ¶</button>
          <button onClick={() => goParagraph(current + 1)} disabled={current >= paragraphs.length - 1} data-testid="book-para-next"
            title="Next paragraph" aria-label="Next paragraph" className="mv-btn mv-btn-ghost mv-btn-sm">¶ ›</button>
        </span>
        <span className="inline-flex gap-1">
          <button onClick={() => setSide((s) => (s === "contents" ? null : "contents"))} data-testid="book-contents" aria-pressed={side === "contents"} title="Contents" aria-label="Contents" className="mv-icon-btn"><Icon name="menu" /></button>
          <button onClick={() => setSide((s) => (s === "search" ? null : "search"))} data-testid="book-find" aria-pressed={side === "search"} title="Search in this book" aria-label="Search in this book" className="mv-icon-btn"><Icon name="search" /></button>
          <button onClick={() => setSide((s) => (s === "look" ? null : "look"))} data-testid="book-look" aria-pressed={side === "look"} title="Text size, font and layout" aria-label="Text size, font and layout" className="mv-icon-btn"><span className="mv-display text-lg" aria-hidden="true">Aa</span></button>
        </span>
        <span className="mv-book-more contents"><SleepTimerControl timer={sleep} id="book-sleep" unit="section" /></span>
        <button onClick={() => setNamesOpen((v) => !v)} data-testid="book-names-toggle" aria-expanded={namesOpen}
          className="mv-book-more mv-btn mv-btn-ghost mv-btn-sm">Say it</button>
        <button onClick={() => setNotesOpen((v) => !v)} data-testid="book-notes-toggle" aria-expanded={notesOpen} title="Bookmarks, highlights and notes"
          className="mv-book-more mv-btn mv-btn-ghost mv-btn-sm">Notes{marks.marks.length ? ` (${marks.marks.length})` : ""}</button>
        <button onClick={fullscreen.toggle} data-testid="book-fullscreen" aria-pressed={fullscreen.on} title="Full screen (F)" aria-label="Full screen"
          className="mv-btn mv-btn-ghost mv-btn-sm">⛶</button>
        <button onClick={() => setMore((v) => !v)} data-testid="book-more" aria-expanded={more} title="More controls" aria-label="More controls" className="mv-btn mv-btn-ghost mv-btn-sm sm:hidden">⋯</button>
        {fullscreen.problem && <span className="text-xs text-kin-300" role="status">{fullscreen.problem}</span>}
        <SleepFiredNotice timer={sleep} onResume={() => void play(chapter, current, undefined, true)} />
        {book && (
          <div className="w-full text-xs text-ink-400" data-testid="book-position">
            {reading && <VoiceWave on={state === "playing" && !hold.held} className="mr-2" />}Section {chapter + 1} of {book.chapter_count}
            {paragraphs.length ? ` · paragraph ${Math.min(current, paragraphs.length - 1) + 1} of ${paragraphs.length}` : ""}
            {reading || ended || error || voiceStopped !== null
              ? <> · <span data-testid="narration-status" data-status={now}>{readingStatusText(now)}</span></> : ""} · {percent}% of the book · your place is saved
          </div>
        )}
      </div>
      {/* First of all notes: a small window shows only the upper ones without scrolling. */}
      {error && <div role="alert" className="mv-note mv-note-error mx-3 mt-2">{error}</div>}
      <RecoveryNotice wait={hold.held ? null : recovery} className="mx-3 mt-2" onNow={reading ? () => void play(chapter, current, undefined, true) : undefined} />
      {voiceStopped !== null && !reading && (
        <div role="alert" data-testid="book-voice-stopped" className="mv-note mv-note-error mx-3 mt-2 flex flex-wrap items-center gap-2">
          <span className="flex-1">The voice stopped at paragraph {voiceStopped + 1}, so nothing was skipped.{voiceError ? ` ${voiceError}` : ""}</span>
          <button onClick={() => void play(chapter, voiceStopped, undefined, true)} className="min-h-9 rounded bg-red-700 px-3 text-white">↻ Read it again</button>
          {voiceStopped + 1 < paragraphs.length && (
            <button onClick={() => void play(chapter, voiceStopped + 1)} className="min-h-9 rounded border border-ink-500 px-3">Continue with the next paragraph</button>
          )}
        </div>
      )}
      <div className="mv-book-more mx-3 mt-2"><ReaderVoicePanel /></div>
      {canTranslate && (
        <div className="mv-note mx-3 mt-2 flex flex-wrap items-center gap-2 border-[var(--mv-line-strong)] border-l-shu-500 bg-ink-800 text-ink-200">
          <span className="flex-1">
            This book is in {languageName(book?.language)}. Narration language: {targetName}.
            {translatedMode
              ? shown?.some(Boolean)
                ? ` Showing the ${targetName} translation (original below each paragraph).`
                : ` Reading aloud translates each section with Gemini (about 1–2 requests per section, saved for next time).`
              : " Reading the original text."}
          </span>
          <button data-testid="book-mode" onClick={() => { stopReading("language_change"); setUseTranslated((v) => !v); }}
            className="min-h-8 rounded border border-shu-400/50 px-2">
            {useTranslated ? "Read original instead" : `Read in ${targetName}`}
          </button>
          {translatedMode && !shown && (
            <button data-testid="book-translate" disabled={translating !== null}
              onClick={() => { setError(null); const run = runRef.current; void ensureTranslation(chapter, "now", () => runRef.current === run, true); }}
              className="min-h-8 rounded bg-shu-600 px-2 text-white disabled:opacity-60">
              {translating === chapter ? "Translating…" : "Translate this section"}
            </button>
          )}
          {translatedMode && <AiStatusBar className="basis-full" refreshKey={`${translating}|${error}`} onCleared={geminiCleared} />}
        </div>
      )}
      {!translatedMode && <GeminiQuotaWarning className="mx-3" refreshKey={reading} onCleared={geminiCleared} />}
      <VoiceBufferNote on={reading} className="mx-3 mt-1 block" />
      <NarrationStage wait={recovery} item={translating === null || state === "playing" ? null : itemFor("book", bookId, translating)} what={`Section ${(translating ?? 0) + 1}`} className="mx-3 mt-2" />
      {namesOpen && <BookNames bookId={bookId} onChanged={() => void setBookPronunciations(bookId)} />}
      {notesOpen && (
        <MarksPanel marks={marks} where={(m) => `section ${m.section + 1}, paragraph ${Number(m.anchor) + 1}`} onClose={() => setNotesOpen(false)}
          onBookmark={() => marks.add({ type: "bookmark", section: chapter, anchor: String(current), quote: "", text: (paragraphs[current] ?? "").slice(0, 80) })}
          onJump={(m) => void goPlace(m.section, Number(m.anchor))} />
      )}
      {restricted && (
        <div className="mx-3 mt-2 rounded border border-kin-500/40 bg-kin-900/20 p-2 text-xs text-kin-100"
          role="note" data-testid="book-accessibility-only">
          Accessibility text: this PDF allows its text to be used only for accessible reading. You can read it and
          have it read aloud here; copying, exporting and online translation are turned off.
        </div>
      )}
      </div>
      <div className="relative flex min-h-0 flex-1">
      {side && (
        <BookSidebar side={side} bookId={bookId} layout={layout} titles={book?.chapters.map((c) => c.title) ?? []} chapter={chapter} paragraph={current}
          onEntry={(e) => { void goPlace(e.chapter, e.paragraph ?? 0, { id: e.id, page: e.page }); if (window.innerWidth < 900) setSide(null); }}
          onHit={(h) => { void goPlace(h.chapter, h.paragraph, { quote: h.match, back: backTo === null }); if (window.innerWidth < 900) setSide(null); }}
          onSide={setSide} onClose={() => setSide(null)} restricted={restricted}>
          <LookPanel look={look} set={setLook} pdf={layout?.kind === "pdf" && !restricted} original={view !== null || (layout?.kind === "pdf" && !restricted)} fixed={!!view?.fixed}
            notes={[...(view?.note ? [view.note] : []), ...(layout?.limits ?? [])]} />
        </BookSidebar>
      )}
      <article className={`mv-book-paper min-w-0 flex-1 ${paged ? "overflow-hidden" : "overflow-auto"} ${pdf ? "p-3" : paged ? "px-5 py-6 sm:px-12" : "px-5 py-10"} ${restricted ? "select-none" : ""}`}
        data-theme={look.theme} data-paged={paged || undefined} data-testid="book-text" ref={textRef} tabIndex={-1}
        onScroll={onScrolled} onPointerDown={byHand} onTouchMove={byHand} onKeyDown={byHand}
        onWheel={!paged ? byHand : (e) => { if (Date.now() - wheelRef.current > 250 && Math.abs(e.deltaY) > 8) { wheelRef.current = Date.now(); turn(e.deltaY > 0 ? 1 : -1); } }}
        onTouchStart={paged ? (e) => { swipe.current = { x: e.touches[0].clientX, y: e.touches[0].clientY }; } : undefined}
        onTouchEnd={paged ? (e) => {
          const s = swipe.current, dx = s ? e.changedTouches[0].clientX - s.x : 0, dy = s ? e.changedTouches[0].clientY - s.y : 0;
          if (Math.abs(dx) > 50 && Math.abs(dx) > 2 * Math.abs(dy) && !window.getSelection()?.toString()) turn(dx < 0 ? 1 : -1);
        } : undefined}
        onClick={pdf ? undefined : (e) => {
          const t = e.target as HTMLElement;
          if (window.getSelection()?.toString() || t.closest("a[href], [role=link], img, button")) return; // words were selected, not a place chosen
          const el = t.closest<HTMLElement>("[data-para]");
          if (!el) return;
          const i = Number(el.dataset.para);
          setCurrent(i);
          if (reading) void play(chapter, i, false); else keep(chosenPlace(i));
        }}
        onCopy={restricted ? (e) => e.preventDefault() : undefined}
        onCut={restricted ? (e) => e.preventDefault() : undefined}
        onDragStart={restricted ? (e) => e.preventDefault() : undefined}>
        {pdf && layout
          ? <PdfPages bookId={bookId} layout={layout} zoom={look.zoom} two={look.mode === "two"} now={{ chapter, paragraph: current }} marks={marks.marks} find={found?.quote ?? ""}
              onPara={(c, p) => { if (reading) { void (c === chapter ? play(c, p, false) : loadChapter(c, p).then(() => playRef.current(c, p, false))); return; }
                quietRef.current = c !== chapter || p !== current; if (c === chapter) setCurrent(p); else void loadChapter(c, p); keep({ chapter: c, paragraph: p }); }} />
          : paged
            ? <div ref={columnsRef} className="mv-book-columns h-full" data-pages={look.mode} style={{ ...sheetStyle, columnGap: GAP }}>{sheet}<div aria-hidden="true" style={{ display: "none", breakBefore: "column", height: 1 }} /></div>
            : <div className="mx-auto w-full" style={{ ...sheetStyle, maxWidth: visual && view?.fixed ? "70rem" : { narrow: "34rem", normal: "48rem", wide: "66rem" }[look.width] }}>{sheet}</div>}
      </article>
      {paged && <>
        <button className="mv-book-turn left-1" onClick={() => turn(-1)} disabled={chapter <= 0 && pageAt.no <= 0} aria-label="Previous page" data-testid="book-page-prev">‹</button>
        <button className="mv-book-turn right-1" onClick={() => turn(1)} disabled={!!book && chapter >= book.chapter_count - 1 && pageAt.no >= pageAt.count - 1} aria-label="Next page" data-testid="book-page-next">›</button>
      </>}
      {backTo && (
        <button className="mv-btn mv-btn-primary mv-btn-sm absolute bottom-3 left-1/2 z-10 -translate-x-1/2 shadow-lg" data-testid="book-back"
          onClick={() => { const b = backTo; setBackTo(null); void goPlace(b.chapter, b.paragraph, { back: false }); }}>↩ Back to where you were</button>
      )}
      </div>
      {pdf && shown && <p className="max-h-32 overflow-y-auto border-t border-[var(--mv-line)] px-4 py-2 text-sm text-ink-100" data-testid="book-caption">{shown[current]}</p>}
      <div className="flex items-center gap-3 border-t border-[var(--mv-line)] px-3 py-1.5 text-xs tabular-nums text-ink-400" data-testid="book-foot" hidden={fullscreen.on && idle && !needed}>
        <span data-testid="book-page-no">{pdf ? `Page ${pdfPage + 1} of ${layout?.sizes?.length ?? 1}` : paged ? `Page ${pageAt.no + 1} of ${pageAt.count} in this section` : `Section ${chapter + 1}`}</span>
        <input type="range" min={0} max={100} value={percent} aria-label="Place in the book" data-testid="book-seek" className="min-w-0 flex-1 accent-shu-500"
          onChange={(e) => { if (!book) return; const at = placeAt(book.chapters, Number(e.target.value)); void goPlace(at.chapter, at.paragraph, { back: backTo === null }); }} />
        <span>{percent}%</span>
      </div>
      <SelectionTools within={textRef} place={placeOf} lang={target ?? lang} bookId={bookId} disabled={restricted}
        onHighlight={(i, quote) => marks.add({ type: "highlight", section: sectionRef.current, anchor: String(i), quote })}
        onNote={(i, quote, text) => marks.add({ type: "note", section: sectionRef.current, anchor: String(i), quote, text })} />
    </div>
  );
}
