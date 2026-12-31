// OCR Correction page — view OCR text with bounding-box overlays, edit & save.
import { PageHeader } from "../components/ui/PageHeader";
import { useCallback, useEffect, useState } from "react";
import { ocrChoices } from "../lib/ocrLanguages";
import { bookLanguageInstalled, bookLanguageStatus, pageLanguageStatus, type BookLanguageState, type PageLanguageState } from "../lib/bookLanguage";
import {
  getCachedOcr,
  getOriginalOcr,
  getOcrLanguages,
  runOcrPage,
  correctOcr,
  OcrPageResult,
  getManga,
  MangaDetail,
  getBookLanguage,
  setBookLanguage,
  getPageLanguage,
  setPageLanguage,
} from "../services/apiClient";
import { API_BASE } from "../services/apiClient";
import { useToast } from "../components/ui/Toast";
import { EmptyState } from "../components/ui/EmptyState";
import { PanelLoader } from "../components/ui/Brand";

export interface OCRCorrectionProps {
  mangaId: string;
  pageNumber: number;
  onBack: () => void;
}

export function OCRCorrectionPage({ mangaId, pageNumber, onBack }: OCRCorrectionProps) {
  const { toast } = useToast();
  const [ocr, setOcr] = useState<OcrPageResult | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false); // text recognition is running, not only loading
  const [pictureFailed, setPictureFailed] = useState(false);
  useEffect(() => setPictureFailed(false), [mangaId, pageNumber]);
  const [manga, setManga] = useState<MangaDetail | null>(null);
  const [edited, setEdited] = useState("");
  const [corrected, setCorrected] = useState(false);
  const [original, setOriginal] = useState<OcrPageResult | null>(null);
  const [ocrLang, setOcrLang] = useState("auto");
  const [installedLangs, setInstalledLangs] = useState<string[]>([]);
  const [bookLang, setBookLang] = useState<BookLanguageState | null>(null);
  useEffect(() => {
    let cancelled = false;
    getBookLanguage(mangaId).then((s) => { if (!cancelled) setBookLang(s); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [mangaId]);
  const [pageLang, setPageLang] = useState<PageLanguageState | null>(null);
  useEffect(() => {
    let cancelled = false;
    setPageLang(null);
    getPageLanguage(mangaId, pageNumber).then((s) => { if (!cancelled) setPageLang(s); }).catch(() => undefined);
    return () => { cancelled = true; };
  }, [mangaId, pageNumber, bookLang]);
  const changePageLang = useCallback(async (code: string) => {
    try {
      setPageLang(await setPageLanguage(mangaId, pageNumber, code || null));
      toast({ type: "success", title: code ? "Page language saved" : "Page language cleared", message: code ? "OCR and narration of this page now use it; other pages keep the book language." : "This page follows the book language again." });
    } catch (e) {
      toast({ type: "error", title: "Page language not saved", message: e instanceof Error ? e.message : String(e) });
    }
  }, [mangaId, pageNumber, toast]);
  const changeBookLang = useCallback(async (code: string) => {
    try {
      setBookLang(await setBookLanguage(mangaId, code || null));
      toast({ type: "success", title: code ? "Book language saved" : "Book language cleared", message: code ? "Automatic and Re-run OCR now use it for this book." : "Each page's language is found automatically again." });
    } catch (e) {
      toast({ type: "error", title: "Book language not saved", message: e instanceof Error ? e.message : String(e) });
    }
  }, [mangaId, toast]);
  useEffect(() => {
    let cancelled = false;
    getOcrLanguages()
      .then((r) => {
        if (!cancelled) setInstalledLangs(r.available || []);
      })
      .catch(() => undefined);
    return () => {
      cancelled = true;
    };
  }, []);

  const load = useCallback(async () => {
    try {
      setLoading(true);
      setLoadError(null);
      const [m, cached, orig] = await Promise.all([
        getManga(mangaId),
        getCachedOcr(mangaId, pageNumber),
        getOriginalOcr(mangaId, pageNumber),
      ]);
      setManga(m);
      setOcr(cached);
      setOriginal(orig);
      setEdited(cached.text);
      setCorrected(cached.notes.some((n) => n.includes("User-corrected")));
    } catch (e) {
      // Not read yet (the server says so): offer to run it. Anything else is a
      // fault, said as one: "No OCR data" over a saved correction looked like a loss.
      setOcr(null);
      setOriginal(null);
      setEdited("");
      setCorrected(false);
      const why = e instanceof Error ? e.message : String(e);
      if (!/no (cached )?ocr/i.test(why)) setLoadError(why);
    } finally {
      setLoading(false);
    }
  }, [mangaId, pageNumber]);

  useEffect(() => { load(); }, [load]);

  // Reading the page again replaces text written by hand: asked first, in the page.
  const [askReplace, setAskReplace] = useState(false);
  useEffect(() => setAskReplace(false), [mangaId, pageNumber]);
  const runOcr = useCallback(async (sure = false) => {
    if (!sure && (corrected || (ocr !== null && edited !== ocr.text))) { setAskReplace(true); return; }
    setAskReplace(false);
    try {
      setLoading(true);
      setBusy(true);
      // force=true so "Re-OCR" genuinely re-runs Tesseract instead of returning
      // the existing cache.
      const result = await runOcrPage(mangaId, pageNumber, { lang: ocrLang, force: true, exact: ocrLang !== "auto", replaceCorrection: sure });
      setOcr(result);
      setEdited(result.text);
      setCorrected(false);
    } catch (e) {
      toast({ type: "error", title: "OCR failed", message: String(e) });
    } finally {
      setBusy(false);
      setLoading(false);
    }
  }, [mangaId, pageNumber, ocrLang, toast, corrected, edited, ocr]);

  const saveCorrection = useCallback(async () => {
    if (!edited.trim()) return;
    setSaving(true);
    try {
      const result = await correctOcr(mangaId, pageNumber, edited);
      setOcr(result);
      setCorrected(true);
      // The backend preserves the first raw extraction; refresh it for display.
      setOriginal(await getOriginalOcr(mangaId, pageNumber));
      toast({ type: "success", title: "Saved", message: "Corrected text saved." });
    } catch (e) {
      toast({ type: "error", title: "Save failed", message: String(e) });
    } finally {
      setSaving(false);
    }
  }, [mangaId, pageNumber, edited, toast]);

  if (loading) return <PanelLoader label={busy ? `Reading the text on page ${pageNumber}, on this computer…` : "Loading…"} className="h-96" />;
  if (error) return (
    <div data-testid="ocr-load-error">
      <EmptyState title="This page's text could not be loaded" description={`${error}. Nothing was changed; saved text and corrections stay as they are.`} action={{ label: "Try again", onClick: () => void load() }} />
      <div className="text-center"><button onClick={onBack} className="mv-btn mv-btn-ghost">Back</button></div>
    </div>
  );

  return (
    <div className="mx-auto max-w-7xl space-y-5">
      <PageHeader title={`OCR Correction — Page ${pageNumber}`} jp="文字">
        {manga?.title || "Manga"} · {(ocr?.lang || "language found automatically")}
        <span className="block text-xs text-ink-500" data-testid="book-language-status">{bookLanguageStatus(bookLang)}</span>
        {pageLang && <span className="block text-xs text-ink-500" data-testid="page-language-status">{pageLanguageStatus(pageLang)}</span>}
      </PageHeader>
      <div>
        <div className="flex flex-wrap gap-2">
          {bookLang && (
            <select
              value={bookLang.choice ?? ""}
              onChange={(e) => changeBookLang(e.target.value)}
              aria-label="Book language"
              className="mv-input min-w-0 max-w-full text-sm"
              title="What this whole book is written in. Auto OCR and Re-run OCR use it."
            >
              <option value="">Book language: not set</option>
              {bookLang.options.map((o) => (
                <option key={o.code} value={o.code} disabled={installedLangs.length > 0 && !bookLanguageInstalled(o, installedLangs)}>
                  Book: {o.label}
                </option>
              ))}
            </select>
          )}
          {pageLang && (
            <select
              value={pageLang.choice ?? ""}
              onChange={(e) => changePageLang(e.target.value)}
              aria-label="Page language"
              className="mv-input min-w-0 max-w-full text-sm"
              title="Only for books that mix languages: what this one page is written in. OCR and narration of this page use it."
            >
              <option value="">This page: same as book</option>
              {pageLang.options.map((o) => (
                <option key={o.code} value={o.code} disabled={installedLangs.length > 0 && !bookLanguageInstalled(o, installedLangs)}>
                  This page: {o.label}
                </option>
              ))}
            </select>
          )}
          <select
            value={ocrLang}
            onChange={(e) => setOcrLang(e.target.value)}
            className="mv-input min-w-0 max-w-full text-sm"
            title="Tesseract language data installed on this machine"
          >
            {ocrChoices(installedLangs).map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
          {!ocr && (
            <button onClick={() => void runOcr()} disabled={loading} className="mv-btn mv-btn-primary">
              {loading ? "Running OCR…" : "Run OCR on page"}
            </button>
          )}
          {ocr && (
            <>
              <button onClick={() => void runOcr()} disabled={loading || saving} className="mv-btn mv-btn-ghost">Re-OCR</button>
              <button onClick={saveCorrection} disabled={saving || !corrected && edited === (ocr?.text || "")} className="mv-btn mv-btn-primary">
                {saving ? "Saving…" : "Save correction"}
              </button>
            </>
          )}
          <button onClick={onBack} className="px-4 py-2 rounded border border-ink-600 text-ink-300 hover:bg-ink-800">Back</button>
        </div>
      </div>

      {askReplace && (
        <div className="mv-note mv-note-warn" role="alert" data-testid="ocr-replace">
          Reading this page again replaces {corrected ? "the text you corrected by hand" : "the changes you have not saved"}.
          <span className="mt-2 flex flex-wrap gap-2">
            <button className="mv-btn mv-btn-primary mv-btn-sm" onClick={() => setAskReplace(false)} data-testid="ocr-replace-no">Keep my text</button>
            <button className="mv-btn mv-btn-ghost mv-btn-sm" onClick={() => void runOcr(true)} data-testid="ocr-replace-yes">Read again and replace it</button>
          </span>
        </div>
      )}

      {!ocr && (
        <EmptyState title="No OCR data for this page" description="Run OCR to extract text from this page image, then correct it here." action={{ label: "Run OCR", onClick: () => void runOcr() }} />
      )}

      {ocr && (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
          {/* Image with bounding boxes */}
          <div className="border border-ink-700/30 rounded-xl p-2 bg-ink-900 relative">
            <div className="absolute top-2 left-2 text-xs bg-ink-900/80 px-2 py-1 rounded border border-ink-600 text-ink-300">
              Page {pageNumber} · {ocr.words.length} text box(es)
            </div>
            <div className="relative w-full aspect-[0.7] bg-ink-900 rounded-lg overflow-hidden border border-ink-700 flex items-center justify-center">
              <img
                src={`${API_BASE}/api/library/${mangaId}/pages/${pageNumber}/image`}
                alt={`Page ${pageNumber}`}
                className="w-full h-full object-contain"
                hidden={pictureFailed}
                onError={() => setPictureFailed(true)}
              />
              {pictureFailed && <p role="alert" className="p-4 text-sm text-red-300">The picture of this page could not be loaded. Its text is still here.</p>}
              <div className="absolute bottom-1 left-1 text-[10px] text-ink-500 bg-black/60 px-1 rounded">
                {ocr.confidence != null ? `Avg confidence: ${ocr.confidence.toFixed(1)}` : "Confidence: n/a"}
              </div>
            </div>
            <div className="mt-3 flex gap-2 text-xs text-ink-400">
              <span>Source: {ocr.source}</span>
              <span>·</span>
              <span>{ocr.cached ? "Cached" : "Fresh"}</span>
              <span>·</span>
              <span>{corrected ? "Corrected" : "Raw OCR"}</span>
            </div>
          </div>

          {/* Text editor */}
          <div className="border border-ink-700/30 rounded-xl p-4 bg-ink-900 flex flex-col">
            <div className="flex items-center justify-between mb-3">
              <h3 className="text-sm font-semibold text-white">Extracted text</h3>
              <span className="text-xs text-ink-500">{ocr.text.length} characters</span>
            </div>
            <textarea aria-label="Extracted text"
              value={edited}
              onChange={(e) => setEdited(e.target.value)}
              className="w-full h-64 rounded bg-ink-800 border border-ink-600 text-ink-200 p-3 font-mono text-sm focus:outline-none focus:border-shu-500 resize-y"
              spellCheck={false}
            />
            <div className="mt-3 flex items-center gap-3 text-xs text-ink-400">
              <span>{ocr.notes.join(" · ") || "No notes"}</span>
              {ocr.confidence != null && <span>· Low-confidence words may be inaccurate</span>}
            </div>
            {original && corrected && (
              <details className="mt-2 rounded border border-ink-700/50 bg-ink-950/60 p-2 text-xs text-ink-400">
                <summary className="cursor-pointer select-none text-ink-300">
                  Original OCR preserved — view or restore
                </summary>
                <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap text-[11px] text-ink-400">
                  {original.text}
                </pre>
                <button
                  onClick={() => setEdited(original.text)}
                  className="mt-2 rounded border border-ink-600 px-2 py-1 text-[11px] text-kin-300 hover:bg-kin-900/20"
                >
                  Restore original text into the editor
                </button>
              </details>
            )}
            <p className="text-xs text-ink-500 mt-2">Edit the text above, then click Save correction. The corrected version replaces the OCR cache for this page.</p>
          </div>
        </div>
      )}
    </div>
  );
}
