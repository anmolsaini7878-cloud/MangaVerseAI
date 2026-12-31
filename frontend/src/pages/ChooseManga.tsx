// Chooser used by the sidebar entries that need a manga context.
//
// The sidebar links to /reader, /ocr, /assistant and /story without an id;
// those routes used to fall through to the app's 404 page. This page lets the
// reader pick a manga (and page) and then opens the real, id-based route.
import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "../router";
import { absoluteApiUrl, listLibrary, MangaItem } from "../services/apiClient";
import { Skeleton } from "../components/ui/Skeleton";
import { EmptyState } from "../components/ui/EmptyState";
import { useWhenBack } from "../hooks/useWhenBack";
import { PageHeader } from "../components/ui/PageHeader";

export type ChooseMode = "reader" | "ocr" | "story" | "assistant";

const COPY: Record<ChooseMode, { title: string; jp: string; blurb: string; cta: string }> = {
  reader: {
    jp: "漫画",
    title: "Reader",
    blurb: "Pick a manga to open in the reader. It resumes at your last page.",
    cta: "Open reader",
  },
  ocr: {
    jp: "文字",
    title: "OCR & Correction",
    blurb: "Pick a manga and page to extract text locally with Tesseract, then edit and save corrections.",
    cta: "Open OCR correction",
  },
  story: {
    jp: "語り",
    title: "Story Mode",
    blurb: "Pick a manga to play page-synchronized narration (AI or OCR narration).",
    cta: "Open story mode",
  },
  assistant: {
    jp: "相談",
    title: "Reading Assistant",
    blurb: "Pick a manga and page to ask about the scene, characters or difficult dialogue.",
    cta: "Open assistant",
  },
};

export function ChooseMangaPage({ mode }: { mode: ChooseMode }) {
  const navigate = useNavigate();
  const [manga, setManga] = useState<MangaItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string>("");
  const [page, setPage] = useState(1);

  const [run, setRun] = useState(0);
  useWhenBack(error !== null, useCallback(() => setRun((n) => n + 1), []));
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const items = await listLibrary();
        if (cancelled) return;
        setError(null);
        setManga(items);
        if (items.length > 0) {
          setSelected(items[0].manga_id);
          setPage(Math.max(1, items[0].current_page || 1));
        }
      } catch (e) {
        if (!cancelled) setError(String(e));
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [run]);

  const active = manga?.find((m) => m.manga_id === selected) ?? null;
  const maxPage = Math.max(1, active?.total_pages ?? 1);

  const open = useCallback(() => {
    if (!selected) return;
    const p = Math.min(Math.max(1, page), maxPage);
    if (mode === "reader") navigate(`/reader/${selected}`);
    else if (mode === "ocr") navigate(`/ocr/${selected}/${p}`);
    else if (mode === "story") navigate(`/story/${selected}`);
    else navigate(`/assistant/${selected}/${p}`);
  }, [mode, navigate, selected, page, maxPage]);

  const copy = COPY[mode];

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <PageHeader title={copy.title} jp={copy.jp}>{copy.blurb}</PageHeader>

      {error && (
        <div className="rounded-lg border border-red-500/30 bg-red-900/20 p-4 text-sm text-red-200">
          Could not load the library: {error}
        </div>
      )}

      {manga === null && !error && (
        <div className="space-y-2">
          <Skeleton className="h-6 w-48" />
          <Skeleton className="h-10 w-full" />
        </div>
      )}

      {manga !== null && manga.length === 0 && (
        <EmptyState
          title="No manga in the library yet"
          description="Import a PDF, CBZ, ZIP or image set to get started."
        />
      )}

      {manga !== null && manga.length > 0 && (
        <div className="mv-panel grid items-center gap-7 p-5 sm:grid-cols-[13rem_1fr] sm:p-7">
          <div className="mv-cover mx-auto w-40 sm:w-full">
            {active?.cover_url && <img key={active.manga_id} src={absoluteApiUrl(active.cover_url)} alt="" />}
          </div>
          <div className="min-w-0 space-y-5">
          <label className="block text-sm font-medium text-ink-300">
            Manga
            <select
              value={selected}
              onChange={(e) => {
                const id = e.target.value;
                setSelected(id);
                const m = manga.find((x) => x.manga_id === id);
                setPage(Math.max(1, m?.current_page || 1));
              }}
              className="mv-input mt-1.5 w-full"
            >
              {manga.map((m) => (
                <option key={m.manga_id} value={m.manga_id}>
                  {m.title} · {m.total_pages} page{m.total_pages === 1 ? "" : "s"}
                </option>
              ))}
            </select>
          </label>

          {mode !== "reader" && mode !== "story" && (
            <label className="block text-sm font-medium text-ink-300">
              Page
              <div className="mt-1 flex items-center gap-2">
                <input
                  type="number"
                  min={1}
                  max={maxPage}
                  value={page}
                  onChange={(e) => setPage(Math.max(1, Math.min(maxPage, Number(e.target.value) || 1)))}
                  className="mv-input w-28"
                />
                <span className="text-xs text-ink-500">of {maxPage}</span>
              </div>
            </label>
          )}

          <button
            onClick={open}
            disabled={!selected}
            className="mv-btn mv-btn-primary"
          >
            {copy.cta}
          </button>
          </div>
        </div>
      )}
    </div>
  );
}
