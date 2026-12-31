// Translation Studio — side-by-side source/target, provider-based translation,
// honest unavailable state, persistent history and page (OCR) translation.
//
// Provider policy: Gemini is the only cloud provider and is used only when the
// reader has saved a key and enabled it. Only *text* is ever sent — never a
// manga page image.
import { useWhenBack } from "../hooks/useWhenBack";
import { PageHeader } from "../components/ui/PageHeader";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "../router";
import {
  translateText,
  translatePage,
  listTranslationProviders,
  getTranslationStatus,
  listTranslationHistory,
  clearTranslationHistory,
  getCachedOcr,
  getPageTranslation,
  listLibrary,
  ProviderInfo,
  TranslationHistoryItem,
  TranslationStatus,
  MangaItem,
} from "../services/apiClient";
import { useToast } from "../components/ui/Toast";
import { Skeleton } from "../components/ui/Skeleton";
import { APP_LANGUAGES, LANGUAGE_INFO, isAppLanguage } from "../lib/languages";
import { useLanguage, languageLabel } from "../contexts/LanguageContext";
import { LanguageSelect } from "../components/LanguageSelect";
import { NO_ANSWER, translationProblem } from "../lib/translationResult";

type Mode = "text" | "page";

export function TranslationStudioPage() {
  const { toast } = useToast();
  const { language } = useLanguage();

  const [mode, setMode] = useState<Mode>("text");
  const [sourceText, setSourceText] = useState("");
  const [translatedText, setTranslatedText] = useState("");
  const [sourceLang, setSourceLang] = useState("auto");
  const [targetLang, setTargetLang] = useState<string>(language);
  const [translating, setTranslating] = useState(false);
  const [result, setResult] = useState<{
    provider: string;
    /** Why there is no translation; null = there is one. */
    problem: string | null;
    cached?: boolean;
  } | null>(null);
  const [providers, setProviders] = useState<ProviderInfo[]>([]);
  const [status, setStatus] = useState<TranslationStatus | null>(null);
  const [history, setHistory] = useState<TranslationHistoryItem[]>([]);
  const [loading, setLoading] = useState(true);

  // Page mode
  const [mangaList, setMangaList] = useState<MangaItem[]>([]);
  const [mangaId, setMangaId] = useState("");
  const [pageNumber, setPageNumber] = useState(1);
  const [totalPages, setTotalPages] = useState<number | null>(null);
  const [ocrText, setOcrText] = useState<string | null>(null);
  const [ocrLoading, setOcrLoading] = useState(false);

  // Follow the global response language when it changes.
  useEffect(() => {
    setTargetLang(language);
  }, [language]);

  const refreshStatus = useCallback(async () => {
    try {
      const [ps, st] = await Promise.all([listTranslationProviders(), getTranslationStatus()]);
      setProviders(ps);
      setStatus(st);
    } catch {
      setProviders([]);
      setStatus(null);
    }
  }, []);

  const loadAll = useCallback(async () => {
      setLoading(true);
      await refreshStatus();
      try {
        setHistory(await listTranslationHistory());
      } catch {
        setHistory([]);
      }
      try {
        const lib = await listLibrary();
        setMangaList(lib);
        if (lib.length > 0) {
          setMangaId((prev) => prev || lib[0].manga_id);
          setTotalPages(lib[0].total_pages ?? null);
          setPageNumber((p) => Math.max(1, Math.min(p, lib[0].total_pages || 1)));
        }
      } catch {
        setMangaList([]);
      }
      setLoading(false);
  }, [refreshStatus]);
  useEffect(() => { void loadAll(); }, [loadAll]);
  useWhenBack(!loading && status === null, loadAll);

  const active = providers.find((p) => p.available);
  const unavailable = !status?.available;

  // Load cached OCR (and an already cached translation, if any) whenever the
  // page selection or target language changes. No provider call happens here.
  useEffect(() => {
    let cancelled = false;
    setOcrText(null);
    if (mode !== "page" || !mangaId) return;
    // A different page/language: never show the previous page's translation.
    setTranslatedText("");
    setResult(null);
    setOcrLoading(true);
    getCachedOcr(mangaId, pageNumber)
      .then(async (ocr) => {
        if (cancelled) return;
        setOcrText(ocr.text || "");
        if (!ocr.text?.trim()) return;
        const cachedTranslation = await getPageTranslation(mangaId, pageNumber, targetLang);
        if (cancelled || !cachedTranslation?.translated_text) return;
        setTranslatedText(cachedTranslation.translated_text);
        setResult({
          provider: cachedTranslation.provider_id,
          problem: translationProblem(cachedTranslation),
          cached: true,
        });
      })
      .catch(() => {
        if (!cancelled) setOcrText(null);
      })
      .finally(() => {
        if (!cancelled) setOcrLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mode, mangaId, pageNumber, targetLang]);

  // What is on the screen now: an answer for another language, page or text is
  // saved by the backend, but never shown under the wrong heading.
  const asked = `${mode}|${mangaId}|${pageNumber}|${sourceLang}|${targetLang}|${mode === "text" ? sourceText : ""}`;
  const askedRef = useRef(asked);
  askedRef.current = asked;
  // Own text: the translation belongs to the language it was made in.
  useEffect(() => {
    if (mode !== "text") return;
    setTranslatedText("");
    setResult(null);
  }, [mode, sourceLang, targetLang]);

  const handleTranslate = useCallback(async () => {
    if (mode === "text" && !sourceText.trim()) return;
    if (mode === "page" && !mangaId) return;
    setTranslating(true);
    setResult(null);
    const mine = askedRef.current;
    try {
      const r =
        mode === "page"
          ? await translatePage(mangaId, pageNumber, targetLang)
          : await translateText({ text: sourceText, source_lang: sourceLang, target_lang: targetLang });
      if (askedRef.current === mine) {
        setTranslatedText(r.translated_text);
        setResult({
          provider: r.provider_id,
          problem: translationProblem(r),
          cached: r.cached,
        });
      }
      if (r.available && r.translated_text) {
        // Refresh the persisted history from the backend so it survives reloads.
        try {
          setHistory(await listTranslationHistory());
        } catch {
          /* history is best-effort */
        }
      }
    } catch (e) {
      toast({ type: "error", title: "Translation failed", message: String(e) });
    } finally {
      setTranslating(false);
    }
  }, [mode, sourceText, sourceLang, targetLang, mangaId, pageNumber, toast]);

  const handleCopy = useCallback(() => {
    navigator.clipboard.writeText(translatedText);
    toast({ type: "success", title: "Copied", message: "Translated text copied to clipboard." });
  }, [translatedText, toast]);

  const handleClearHistory = useCallback(async () => {
    if (!window.confirm("Delete the list of recent translations? This cannot be undone.")) return;
    try {
      await clearTranslationHistory();
      setHistory([]);
    } catch (e) {
      // Still there: an empty list here would not be true.
      toast({ type: "error", title: "The list was not deleted", message: String(e) });
    }
  }, [toast]);

  const displayedSource = mode === "page" ? ocrText ?? "" : sourceText;
  const canTranslate = mode === "text" ? !!sourceText.trim() : !!mangaId && !!ocrText?.trim();

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <PageHeader title="Translation Studio" jp="翻訳" actions={<LanguageSelect id="translation-language" label="Translate to" />}>Translate extracted manga text. Only text is sent — never a page image.</PageHeader>

      {/* Provider status */}
      <div className="mv-panel px-4 py-3">
        {unavailable ? (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-kin-400">●</span>
            <span className="font-semibold text-kin-300">Translation unavailable</span>
            <span className="text-xs text-kin-200/80">
              {status ? status.reason || "No translation provider is configured." : loading ? "Checking…" : NO_ANSWER}
            </span>
            <Link to="/settings" className="ml-auto text-xs text-shu-400 underline">Open Settings</Link>
          </div>
        ) : (
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-green-400">●</span>
            <span className="font-semibold text-green-300">{active?.name || status?.provider_name}</span>
            <span className="text-xs text-ink-500">
              Provider: {active?.id || status?.provider_id} · cloud (opt-in) · text only
            </span>
          </div>
        )}
      </div>

      {loading && <div className="text-center py-4"><Skeleton className="w-48 h-4 mx-auto" /></div>}

      {/* Mode tabs */}
      <div className="flex gap-1 rounded-lg border border-ink-700/40 bg-ink-900/40 p-1 w-fit">
        {(
          [
            { id: "text", label: "Typed / pasted text" },
            { id: "page", label: "Manga page (OCR)" },
          ] as { id: Mode; label: string }[]
        ).map((t) => (
          <button
            key={t.id}
            onClick={() => setMode(t.id)}
            className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
              mode === t.id ? "bg-shu-600 text-white" : "text-ink-400 hover:text-ink-200"
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {mode === "page" && (
        <div className="flex flex-wrap items-end gap-3 mv-panel p-4">
          <label className="text-sm text-ink-300">
            Manga
            <select
              value={mangaId}
              onChange={(e) => {
                const id = e.target.value;
                setMangaId(id);
                const m = mangaList.find((x) => x.manga_id === id);
                setTotalPages(m?.total_pages ?? null);
                const p = Math.max(1, m?.current_page || 1);
                setPageNumber(m?.total_pages ? Math.min(p, m.total_pages) : p);
              }}
              className="mt-1 block min-w-[16rem] mv-input"
            >
              <option value="">Select a manga…</option>
              {mangaList.map((m) => (
                <option key={m.manga_id} value={m.manga_id}>
                  {m.title}
                </option>
              ))}
            </select>
          </label>
          <label className="text-sm text-ink-300">
            Page
            <div className="mt-1 flex items-center gap-2">
              <input
                type="number"
                min={1}
                max={totalPages ?? undefined}
                value={pageNumber}
                onChange={(e) => {
                  const n = Math.max(1, Number(e.target.value) || 1);
                  setPageNumber(totalPages ? Math.min(n, totalPages) : n);
                }}
                className="w-24 mv-input"
              />
              {totalPages ? <span className="text-xs text-ink-500">of {totalPages}</span> : null}
            </div>
          </label>
          <div className="text-xs text-ink-500">
            {ocrLoading
              ? "Loading cached OCR…"
              : ocrText
                ? `${ocrText.length} chars from local OCR`
                : mangaId
                  ? "No cached OCR for this page — run OCR in OCR & Correction first."
                  : ""}
          </div>
        </div>
      )}

      {/* Side-by-side */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <label className="flex items-center gap-2 text-sm font-medium text-ink-300">
              Source {mode === "page" ? "(OCR text)" : ""}
              {mode === "text" && (
                <select
                  value={sourceLang}
                  onChange={(e) => setSourceLang(e.target.value)}
                  className="ml-2 px-2 py-1 rounded bg-ink-800 border border-ink-600 text-sm text-ink-200"
                >
                  <option value="auto">Auto-detect</option>
                  <option value="en">English</option>
                  <option value="ja">Japanese</option>
                  <option value="ko">Korean</option>
                  <option value="zh-Hans">Chinese (Simplified)</option>
                  <option value="zh-Hant">Chinese (Traditional)</option>
                  <option value="hi">Hindi</option>
                </select>
              )}
            </label>
            <span className="text-xs text-ink-500">local</span>
          </div>
          <div className="relative">
            {mode === "page" ? (
              <textarea
                value={displayedSource}
                readOnly
                className="w-full min-h-[300px] rounded bg-ink-800/60 border border-ink-600/60 text-ink-200 p-3 font-mono text-sm focus:outline-none resize-y"
                placeholder="Cached OCR text appears here. Run OCR first if empty."
                spellCheck={false}
              />
            ) : (
              <textarea
                value={sourceText}
                onChange={(e) => setSourceText(e.target.value)}
                className="w-full min-h-[300px] rounded bg-ink-800 border border-ink-600 text-ink-200 p-3 font-mono text-sm focus:outline-none focus:border-shu-500 resize-y"
                placeholder="Paste extracted dialogue here…"
                spellCheck={false}
              />
            )}
            <div className="absolute bottom-1 right-2 text-xs text-ink-500">
              {displayedSource.length} chars
            </div>
          </div>
        </div>

        <div className="flex flex-col gap-2">
          <div className="flex items-center justify-between">
            <label className="flex items-center gap-2 text-sm font-medium text-ink-300">
              Target language
              <select
                value={targetLang}
                onChange={(e) => setTargetLang(e.target.value)}
                data-testid="studio-target"
                className="ml-2 px-2 py-1 rounded bg-ink-800 border border-ink-600 text-sm text-ink-200"
              >
                {APP_LANGUAGES.map((l) => (
                  <option key={l} value={l}>{LANGUAGE_INFO[l].label}</option>
                ))}
              </select>
            </label>
            <span className="text-xs text-ink-500">
              {targetLang === language ? `reader language: ${languageLabel(language)}` : "custom target"}
            </span>
          </div>
          <div className="relative flex-1">
            <textarea
              value={translatedText}
              readOnly
              className="w-full min-h-[300px] rounded bg-ink-800/50 border border-ink-600/50 text-shu-300 p-3 font-mono text-sm focus:outline-none resize-y"
              placeholder="Translation appears here…"
              spellCheck={false}
            />
            <div className="absolute bottom-1 right-2 flex items-center gap-2 text-xs text-ink-500">
              {translatedText.length} chars
              {translatedText && (
                <button onClick={handleCopy} className="hover:text-shu-400">Copy</button>
              )}
            </div>
          </div>
          <button
            onClick={handleTranslate}
            disabled={translating || unavailable || !canTranslate}
            className="mt-3 px-5 py-2.5 rounded bg-shu-600 text-white font-medium hover:bg-shu-500 disabled:opacity-50 disabled:cursor-not-allowed transition"
          >
            {unavailable
              ? "Configure a provider"
              : translating
                ? "Translating…"
                : mode === "page"
                  ? `Translate page → ${isAppLanguage(targetLang) ? LANGUAGE_INFO[targetLang].label : targetLang}`
                  : "Translate"}
          </button>
        </div>
      </div>

      {/* Result status */}
      {result && (
        <div
          data-testid="studio-result" role={result.problem ? "alert" : "status"}
          className={`rounded-lg border px-4 py-3 text-sm ${
            !result.problem
              ? "bg-green-900/20 border-green-500/30 text-green-200"
              : "bg-kin-900/20 border-kin-500/30 text-kin-200"
          }`}
        >
          {!result.problem ? (
            `Translated via ${result.provider}${result.cached ? " (cached)" : ""}.`
          ) : (
            <div className="flex flex-wrap items-center gap-3">
              <span>Not translated. {result.problem}</span>
              <button
                onClick={handleTranslate}
                disabled={translating || !canTranslate}
                className="rounded border border-kin-400/40 px-2 py-1 text-xs text-kin-200 hover:bg-kin-900/30 disabled:opacity-50"
              >
                Retry
              </button>
            </div>
          )}
        </div>
      )}

      {/* History */}
      <div className="mv-panel">
        <div className="flex items-center justify-between px-4 py-3 border-b border-ink-700/30">
          <h3 className="text-sm font-semibold text-white">Recent translations</h3>
          {history.length > 0 && <button onClick={handleClearHistory} className="text-xs text-ink-500 hover:text-white">Clear</button>}
        </div>
        {history.length === 0 ? (
          <div className="p-6 text-center text-ink-500 text-sm">No translations yet.</div>
        ) : (
          <div className="divide-y divide-ink-700/30">
            {history.map((h) => (
              <div key={h.id} className="p-3 text-sm">
                <div className="flex justify-between text-xs text-ink-500 mb-1">
                  <span>
                    {h.source_lang} → {h.target_lang}
                    {h.page_number ? ` · page ${h.page_number}` : ""}
                  </span>
                  <span>{h.provider_id}</span>
                  <span>{new Date(h.created_at).toLocaleString()}</span>
                </div>
                <div className="text-ink-300 mb-1 max-w-xl truncate">“{h.source_text}”</div>
                <div className="text-shu-300 font-mono max-w-xl truncate">“{h.translated_text}”</div>
              </div>
            ))}
          </div>
        )}
      </div>

      {unavailable && status && (
        <div className="rounded-lg border border-kin-500/30 bg-kin-900/20 p-4">
          <h3 className="text-sm font-semibold text-kin-300 mb-1">No translation provider configured</h3>
          <p className="text-xs text-kin-200 mb-3">
            Translation runs through the Gemini provider. Add a free Gemini API key in
            Settings → AI Provider (free tier, with consent). Without a provider, translation
            stays unavailable and nothing is fabricated.
          </p>
          <Link to="/settings" className="text-xs text-shu-400 underline">Open Settings</Link>
        </div>
      )}

      <p className="text-[11px] text-ink-500">
        Local: OCR text, history, storage · Cloud (opt-in, consent): Gemini text translation.
        Only text is transmitted; page images are never sent for translation.
      </p>
    </div>
  );
}
