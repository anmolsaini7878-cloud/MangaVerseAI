// Reading Assistant — contextual assistant panel tied to the current manga/page.
// Delegates to real services; reports honest availability.
//
// The assistant can be opened with a manga in context (/assistant/:mangaId) or
// standalone (/assistant), in which case the reader picks a manga + page here.
// Provider availability comes from the backend's single Gemini configuration.
//
// Answer language: the reader chooses English or Hindi with the selector. This
// is the reader's language, not the manga's source language — Gemini translates
// its own answer, it is never asked to invent content.
import { useWhenBack } from "../hooks/useWhenBack";
import { PageHeader } from "../components/ui/PageHeader";
import { useCallback, useState, useEffect, useRef, useMemo } from "react";
import { Link } from "../router";
import {
  getCachedOcr,
  OcrPageResult,
  aiChat,
  getManga,
  getPageImageUrl,
  listAIProviders,
  listLibrary,
  ProviderInfo,
  MangaItem,
  translateText,
} from "../services/apiClient";
import { useToast } from "../components/ui/Toast";
import { Skeleton } from "../components/ui/Skeleton";
import { useLanguage, languageLabel } from "../contexts/LanguageContext";
import { LanguageSelect } from "../components/LanguageSelect";
import { NO_ANSWER, translationProblem } from "../lib/translationResult";

export interface ReadingAssistantProps {
  mangaId?: string | null;
  pageNumber?: number | null;
}

interface HistoryEntry {
  q: string;
  a: string;
  at: string;
  provider?: string;
  vision?: boolean;
  kind?: "chat" | "translation";
  sourceText?: string;
  targetLang?: string;
  unavailable?: boolean;
}

// One-tap questions. The prompt is written in English; the backend appends the
// reader's chosen answer language to the model instructions.
const QUICK_ACTIONS: { label: string; prompt: string }[] = [
  { label: "Explain this page", prompt: "Explain what happens on this page in a few clear sentences." },
  { label: "Summarize scene", prompt: "Summarize this scene briefly." },
  { label: "Describe characters", prompt: "Describe the characters visible on this page: who they appear to be, their expressions and body language. Only use what is actually visible." },
  { label: "Explain dialogue", prompt: "Explain the dialogue on this page and what each line means in context. Use only text that is actually readable." },
  { label: "Actions & background", prompt: "Describe the actions, movements and background details visible on this page." },
  { label: "Difficult dialogue", prompt: "Point out any difficult or ambiguous dialogue on this page and explain why it is hard to read." },
];

export function ReadingAssistantPage({ mangaId, pageNumber }: ReadingAssistantProps) {
  const { toast } = useToast();
  const { language } = useLanguage();
  const [query, setQuery] = useState("");
  const [asking, setAsking] = useState(false);
  const [pageText, setPageText] = useState<OcrPageResult | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [history, setHistory] = useState<HistoryEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [totalPages, setTotalPages] = useState<number | null>(null);
  const [pageImageUrl, setPageImageUrl] = useState<string | null>(null);
  const [imageBroken, setImageBroken] = useState(false);
  // Guards against a double click / Enter key submitting the same question twice.
  const inFlightRef = useRef(false);

  // Standalone mode: the reader picks a manga + page here.
  const [mangaList, setMangaList] = useState<MangaItem[]>([]);
  const [pickedManga, setPickedManga] = useState<string>(mangaId ?? "");
  const [pickedPage, setPickedPage] = useState<number>(pageNumber ?? 1);

  const effectiveMangaId = mangaId ?? (pickedManga || null);
  const requestedPage = pageNumber ?? pickedPage;
  // Never send a page the document does not have (that used to surface as
  // "the page image could not be rendered" for pages beyond a stale count).
  const effectivePage =
    totalPages && totalPages > 0
      ? Math.min(Math.max(1, requestedPage), totalPages)
      : Math.max(1, requestedPage);
  const pageClamped = totalPages != null && totalPages > 0 && requestedPage > totalPages;

  const [noAnswer, setNoAnswer] = useState(false); // the app itself could not be asked
  const loadProviders = useCallback(async () => {
    try {
      const ps = await listAIProviders();
      setProviders(ps);
      setNoAnswer(false);
    } catch {
      setProviders([]);
      setNoAnswer(true);
    }
  }, []);

  const loadAll = useCallback(async () => {
    await loadProviders();
    if (!mangaId) {
      try {
        setMangaList(await listLibrary());
      } catch {
        setMangaList([]);
        setNoAnswer(true);
      }
    }
    setLoading(false);
  }, [mangaId, loadProviders]);
  useEffect(() => { void loadAll(); }, [loadAll]);
  useWhenBack(noAnswer, loadAll);

  // Learn the real page count so the page selector and the request agree with
  // the document (the backend also reconciles it, but the UI should not offer
  // page numbers that do not exist).
  useEffect(() => {
    let cancelled = false;
    setTotalPages(null);
    if (!effectiveMangaId) return;
    getManga(effectiveMangaId)
      .then((m) => {
        if (!cancelled) setTotalPages(m.total_pages ?? null);
      })
      .catch(() => {
        if (!cancelled) setTotalPages(null);
      });
    return () => {
      cancelled = true;
    };
  }, [effectiveMangaId]);

  // Load cached OCR for whichever manga/page is in context.
  useEffect(() => {
    let cancelled = false;
    setPageText(null);
    if (effectiveMangaId && effectivePage) {
      getCachedOcr(effectiveMangaId, effectivePage)
        .then((ocr) => {
          if (!cancelled) setPageText(ocr);
        })
        .catch(() => {
          /* no cached ocr yet */
        });
    }
    return () => {
      cancelled = true;
    };
  }, [effectiveMangaId, effectivePage]);

  // Show the actual page the assistant is reasoning about (served by the local
  // backend — this is a local request, not an upload).
  useEffect(() => {
    let cancelled = false;
    setImageBroken(false);
    if (!effectiveMangaId) {
      setPageImageUrl(null);
      return;
    }
    getPageImageUrl(effectiveMangaId, effectivePage)
      .then((url) => {
        if (!cancelled) setPageImageUrl(url);
      })
      .catch(() => {
        if (!cancelled) setPageImageUrl(null);
      });
    return () => {
      cancelled = true;
    };
  }, [effectiveMangaId, effectivePage]);

  const activeProvider = providers.find((p) => p.available);
  const unavailable = providers.length === 0 || providers.every((p) => !p.available);
  const noManga = !effectiveMangaId;
  const langLabel = languageLabel(language);

  const addEntry = useCallback((entry: HistoryEntry) => {
    setHistory((prev) => [entry, ...prev].slice(0, 30));
  }, []);

  const handleAsk = useCallback(
    async (textOverride?: string) => {
      const text = (textOverride ?? query).trim();
      if (!text) return;
      if (noManga) {
        toast({ type: "warn", title: "No manga selected", message: "Pick a manga above before asking." });
        return;
      }
      if (inFlightRef.current) return; // ignore duplicate submits
      inFlightRef.current = true;
      const ctx = pageText?.text ? `Page text:\n${pageText.text}\n\n` : "";
      setAsking(true);
      // The question stays in the box, and the reason stays on the page (a notice alone was gone after seconds).
      const failed = (why: string) =>
        addEntry({ q: text, a: `No answer. ${why}`, at: new Date().toLocaleTimeString(), kind: "chat", unavailable: true });
      try {
        const r = await aiChat({
          manga_id: effectiveMangaId as string,
          chapter_id: undefined,
          page_number: effectivePage || undefined,
          message: text,
          context: ctx,
          language,
        });
        if (!r.available) {
          setQuery(text);
          failed(r.error || "The configured provider is not usable.");
          return;
        }
        if (!r.answer.trim()) {
          setQuery(text);
          failed(r.error || "The provider returned an empty answer. Nothing was invented.");
          return;
        }
        // Exactly one history entry per response (it renders both bubbles).
        addEntry({
          q: text,
          a: r.answer,
          at: new Date().toLocaleTimeString(),
          provider: r.provider_id,
          vision: r.vision_used,
          kind: "chat",
        });
        setQuery("");
      } catch (e) {
        setQuery(text);
        failed(e instanceof Error ? e.message : String(e));
      } finally {
        inFlightRef.current = false;
        setAsking(false);
      }
    },
    [query, effectiveMangaId, effectivePage, pageText, toast, noManga, language, addEntry],
  );

  const handleTranslate = useCallback(async () => {
    if (!pageText?.text?.trim()) {
      toast({
        type: "warn",
        title: "Nothing to translate",
        message: "Run local OCR on this page first, then translate.",
      });
      return;
    }
    setAsking(true);
    try {
      const r = await translateText({
        text: pageText.text,
        source_lang: "auto",
        target_lang: language,
      });
      const problem = translationProblem(r);
      if (problem) {
        addEntry({
          q: `Translate page text → ${langLabel}`,
          a: problem,
          at: new Date().toLocaleTimeString(),
          kind: "translation",
          unavailable: true,
        });
        return;
      }
      addEntry({
        q: `Translate page text → ${langLabel}`,
        a: r.translated_text,
        at: new Date().toLocaleTimeString(),
        provider: r.provider_id,
        kind: "translation",
        sourceText: r.source_text || pageText.text,
        targetLang: langLabel,
      });
    } catch (e) {
      toast({ type: "error", title: "Translation failed", message: String(e) });
    } finally {
      setAsking(false);
    }
  }, [pageText, language, langLabel, addEntry, toast]);

  const quickDisabled = unavailable || noManga || asking;
  const noOcr = !pageText?.text?.trim();
  const contextSummary = useMemo(() => {
    if (noManga) return "Select a manga";
    return `Page ${effectivePage || "—"}${totalPages ? ` of ${totalPages}` : ""}`;
  }, [noManga, effectivePage, totalPages]);

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <PageHeader title="Reading Assistant" jp="相談" actions={<LanguageSelect id="assistant-language" />}>Ask about the current page. Answers come back in your chosen language.</PageHeader>

      <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_16rem]">
        <div className="mv-panel p-4">
          <div className="flex flex-wrap items-center gap-3 mb-3">
            <span className="text-xs font-semibold text-ink-300">Context</span>
            <span className="text-xs text-ink-500">Manga</span>
            <span className="text-xs text-ink-500">{contextSummary}</span>
            {pageClamped && (
              <span className="text-xs text-kin-400">
                (this manga has {totalPages} page{totalPages === 1 ? "" : "s"})
              </span>
            )}
            {pageText && <span className="text-xs text-ink-500">· {pageText.words.length} OCR text boxes</span>}
            {pageText?.confidence != null && (
              <span className="text-xs text-ink-500">· confidence {pageText.confidence.toFixed(1)}</span>
            )}
            {activeProvider ? (
              <span className="ml-auto rounded-full border border-green-500/40 bg-green-900/30 px-2 py-0.5 text-[11px] text-green-300">
                {activeProvider.name} · answer: {langLabel}
              </span>
            ) : (
              <span className="ml-auto rounded-full border border-kin-500/40 bg-kin-900/30 px-2 py-0.5 text-[11px] text-kin-300">
                no AI provider
              </span>
            )}
          </div>

          {!mangaId && (
            <div className="mb-3 flex flex-wrap items-center gap-2">
              <select aria-label="Manga"
                value={pickedManga}
                onChange={(e) => {
                  setPickedManga(e.target.value);
                  setPickedPage(1);
                }}
                className="min-w-[16rem] mv-input"
              >
                <option value="">Select a manga…</option>
                {mangaList.map((m) => (
                  <option key={m.manga_id} value={m.manga_id}>
                    {m.title}
                  </option>
                ))}
              </select>
              <input
                type="number"
                min={1}
                max={totalPages ?? undefined}
                value={pickedPage}
                onChange={(e) => setPickedPage(Math.max(1, Number(e.target.value) || 1))}
                className="w-24 mv-input"
                aria-label="Page number"
              />
              {totalPages ? <span className="text-xs text-ink-500">of {totalPages}</span> : null}
              {mangaList.length === 0 && (
                <span className="text-xs text-ink-500">{noAnswer ? "The list of your manga could not be loaded." : "No manga in the library yet — import one first."}</span>
              )}
            </div>
          )}

          {!pageText && (
            <div className="text-xs text-ink-500 mb-3">
              No OCR text for this page yet. The assistant can still analyse the
              actual page image when external image consent is granted; otherwise
              run local OCR first.
            </div>
          )}

          {pageText?.text ? (
            <details className="text-xs text-ink-400">
              <summary className="cursor-pointer text-ink-400 hover:text-ink-200">
                Show OCR text for this page
              </summary>
              <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap rounded bg-ink-950/70 p-2 text-[11px] leading-relaxed text-ink-300">
                {pageText.text}
              </pre>
            </details>
          ) : null}
        </div>

        <div className="mv-panel p-2">
          <div className="mb-1 flex items-center justify-between px-1">
            <span className="text-[11px] text-ink-500">Page preview</span>
            <span className="text-[11px] text-ink-500">local</span>
          </div>
          {effectiveMangaId && pageImageUrl && !imageBroken ? (
            <img
              src={pageImageUrl}
              alt={`Page ${effectivePage}`}
              className="max-h-72 w-full rounded object-contain bg-black/40"
              onError={() => setImageBroken(true)}
            />
          ) : (
            <div className="flex h-40 items-center justify-center rounded bg-ink-950/60 text-xs text-ink-500">
              {imageBroken ? "Page preview unavailable" : "No page in context"}
            </div>
          )}
        </div>
      </div>

      {loading ? (
        <div className="text-center py-4">
          <Skeleton className="w-48 h-4 mx-auto" />
        </div>
      ) : null}

      {/* Chat */}
      <div className="flex-1 min-h-0 mv-panel overflow-y-auto p-4 space-y-4">
        {history.length === 0 ? (
          <div className="text-center text-ink-500 text-sm mt-10">Ask about this page to begin.</div>
        ) : (
          history.map((h, i) => (
            <div key={`${h.at}-${i}`} className="space-y-3">
              <div className="flex gap-3">
                <div className="flex-shrink-0 w-6 h-6 rounded-full bg-ink-700 flex items-center justify-center text-xs text-ink-300">U</div>
                <div className="flex-1">
                  <div className="text-xs text-ink-500 mb-1">You</div>
                  <div className="rounded-lg bg-ink-800 p-3 text-ink-200 text-sm max-w-[90%]">{h.q}</div>
                </div>
              </div>
              <div className="flex gap-3">
                <div className="flex-shrink-0 w-6 h-6 rounded-full bg-shu-900/50 flex items-center justify-center text-xs text-shu-400">A</div>
                <div className="flex-1">
                  <div className="text-xs text-ink-500 mb-1">
                    {h.kind === "translation" ? "Translation" : "Assistant"}
                    {h.provider ? ` · ${h.provider}` : ""}
                    {h.vision ? " · page image" : ""}
                    {h.targetLang ? ` · ${h.targetLang}` : ""}
                  </div>
                  {h.kind === "translation" && h.sourceText && !h.unavailable ? (
                    <div className="grid max-w-[95%] gap-2 md:grid-cols-2">
                      <div className="rounded-lg border border-ink-700/60 bg-ink-950/70 p-3">
                        <div className="mb-1 text-[11px] uppercase tracking-wide text-ink-500">Source (OCR)</div>
                        <div className="whitespace-pre-wrap text-sm text-ink-300">{h.sourceText}</div>
                      </div>
                      <div className="rounded-lg border border-kin-500/30 bg-kin-950/20 p-3">
                        <div className="mb-1 text-[11px] uppercase tracking-wide text-kin-400/80">
                          {h.targetLang ?? "Translation"}
                        </div>
                        <div className="whitespace-pre-wrap text-sm text-kin-100">{h.a}</div>
                      </div>
                    </div>
                  ) : (
                    <div
                      className={`rounded-lg p-3 text-sm max-w-[90%] ${
                        h.unavailable
                          ? "border border-kin-500/30 bg-kin-900/20 text-kin-200"
                          : "bg-ink-800 text-ink-200"
                      }`}
                    >
                      {h.a}
                    </div>
                  )}
                </div>
              </div>
            </div>
          ))
        )}
      </div>

      <div className="border-t border-ink-700/30 p-3 bg-ink-900/50">
        <div className="flex gap-2">
          <textarea
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) {
                e.preventDefault();
                handleAsk();
              }
            }}
            className="flex-1 rounded bg-ink-800 border border-ink-600 text-ink-200 p-3 text-sm focus:outline-none focus:border-shu-500 resize-none"
            placeholder={
              noAnswer
                ? "The app is not answering…"
                : unavailable
                ? "No AI provider configured…"
                : noManga
                  ? "Select a manga above to ask…"
                  : `Ask about this page (answer in ${langLabel})…`
            }
            rows={2}
            disabled={unavailable || asking}
          />
          <button
            onClick={() => handleAsk()}
            disabled={!query.trim() || unavailable || noManga || asking}
            className="px-5 py-3 rounded bg-shu-600 text-white font-medium hover:bg-shu-500 disabled:opacity-50 transition"
          >
            {asking ? "Asking…" : "Ask"}
          </button>
        </div>
        <div className="flex flex-wrap gap-2 mt-2">
          {QUICK_ACTIONS.map((a) => (
            <button
              key={a.label}
              onClick={() => handleAsk(a.prompt)}
              disabled={quickDisabled}
              className="text-xs px-3 py-1.5 rounded border border-ink-600 text-ink-300 hover:bg-ink-800 disabled:opacity-40"
            >
              {a.label}
            </button>
          ))}
          <button
            onClick={handleTranslate}
            disabled={noOcr || asking || noManga}
            className="text-xs px-3 py-1.5 rounded border border-kin-500/40 text-kin-300 hover:bg-kin-900/20 disabled:opacity-40"
            title={noOcr ? "Run OCR on this page first" : `Translate the OCR text into ${langLabel}`}
          >
            Translate page → {langLabel}
          </button>
        </div>
      </div>

      {noAnswer && <div role="alert" className="mv-note mv-note-warn">{NO_ANSWER}</div>}
      {unavailable && !noAnswer && (
        <div className="rounded-lg border border-kin-500/30 bg-kin-900/20 p-4">
          <h3 className="text-sm font-semibold text-kin-300 mb-1">No AI provider configured</h3>
          <p className="text-xs text-kin-200 mb-3">
            The reading assistant requires an LLM provider. Without it, questions cannot be answered
            and nothing is invented.
          </p>
          <Link to="/settings" className="text-xs text-shu-400 underline">Configure in Settings</Link>
        </div>
      )}

      <p className="text-[11px] text-ink-500">
        Local: OCR text, page preview, storage · Cloud (opt-in, consent): Gemini answers.
        Nothing is invented when OCR does not support it.
      </p>
    </div>
  );
}
