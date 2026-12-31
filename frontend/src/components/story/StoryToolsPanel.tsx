// Story intelligence: recap, summaries, spoiler-safe memory (view / edit /
// reset / restore) and the pronunciation dictionary. Everything is grounded
// in pages the reader has actually reached; sources are always labelled.
import { memoryLine } from "../../lib/memoryLine";
import { useCallback, useEffect, useState } from "react";
import {
  addPronunciation,
  deletePronunciation,
  editMemory,
  getMemory,
  getRecap,
  getSummary,
  listPronunciations,
  autoPronunciations,
  resetMemory,
  restoreMemory,
  SUMMARY_KINDS,
  updateMemory,
  type IntelResult,
  type MemoryItem,
  type Pronunciation,
  type StoryMemory,
  type SummaryKind,
} from "../../services/v2Api";
import { useNarration } from "../../contexts/NarrationContext";
import NarrationQueuePanel from "./NarrationQueuePanel";

type Tab = "queue" | "recap" | "summary" | "memory" | "pronunciation";

const SOURCE_LABEL: Record<string, string> = {
  ai: "AI · from pages you have read",
  extractive: "Real page text (AI unavailable)",
  ocr: "OCR text",
};

const KIND_LABEL: Record<SummaryKind, string> = {
  story_so_far: "Story so far",
  page: "This page",
  range: "Page range",
  chapter: "This chapter",
  characters: "Characters",
  events: "Events",
  clues: "Clues",
  mysteries: "Mysteries",
};

const MEMORY_SECTIONS: (keyof StoryMemory)[] = ["characters", "events", "relationships", "clues", "mysteries", "objects_abilities", "world"];

export default function StoryToolsPanel(props: {
  mangaId: string;
  page: number;
  totalPages: number;
  lang: string;
  onTakeOver?: () => void;
  speak: (text: string) => void;
  onClose: () => void;
  initialTab?: Tab;
}) {
  const { mangaId, page, lang, speak } = props;
  const [tab, setTab] = useState<Tab>(props.initialTab ?? "recap");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<IntelResult | null>(null);
  const [kind, setKind] = useState<SummaryKind>("story_so_far");
  const [detail, setDetail] = useState<"concise" | "detailed">("concise");
  const [rangeStart, setRangeStart] = useState(1);
  const [memory, setMemory] = useState<StoryMemory | null>(null);
  const [boundary, setBoundary] = useState(0);
  const [memNote, setMemNote] = useState<string | null>(null);
  const [prons, setProns] = useState<Pronunciation[]>([]);
  const [autoProns, setAutoProns] = useState<Pronunciation[]>([]);
  const [autoPronsEn, setAutoPronsEn] = useState<Pronunciation[]>([]);
  const [term, setTerm] = useState("");
  const [sayAs, setSayAs] = useState("");
  const [ctx, setCtx] = useState("");
  const [pronVoice, setPronVoice] = useState<"" | "hi" | "en">("");
  const [global, setGlobal] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async <T,>(fn: () => Promise<T>): Promise<T | null> => {
    setBusy(true);
    setError(null);
    try {
      return await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
      return null;
    } finally {
      setBusy(false);
    }
  };

  const loadMemory = useCallback(async () => {
    const r = await run(() => getMemory(mangaId));
    if (r) { setMemory(r.memory); setBoundary(r.boundary); }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mangaId]);
  const { refreshPronunciations } = useNarration();
  const loadProns = useCallback(async () => {
    const r = await run(() => listPronunciations(mangaId));
    if (r) setProns(r);
    try {
      setAutoProns((await autoPronunciations(mangaId, "hi")).entries);
      setAutoPronsEn((await autoPronunciations(mangaId, "en")).entries);
    } catch {
      setAutoProns([]);
      setAutoPronsEn([]);
    }
    void refreshPronunciations(); // spoken narration follows the edit immediately
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mangaId]);

  useEffect(() => {
    setResult(null);
    if (tab === "memory") void loadMemory();
    if (tab === "pronunciation") void loadProns();
  }, [tab, loadMemory, loadProns]);

  const ResultView = ({ r, field }: { r: IntelResult; field: "recap" | "summary" }) => {
    if (!r.ok) return <p className="text-xs text-kin-300">{r.error || "Not available."}</p>;
    const text = (r[field] as string) || "";
    return (
      <div className="space-y-2">
        <span className="inline-block rounded bg-ink-800 px-1.5 py-0.5 text-[10px] text-ink-400">
          {SOURCE_LABEL[r.source ?? ""] ?? r.source}
        </span>
        {r.title && <h4 className="font-semibold text-ink-100">{r.title}</h4>}
        <p className="whitespace-pre-line text-sm text-ink-200">{text}</p>
        {r.bullets && r.bullets.length > 0 && (
          <ul className="list-disc space-y-0.5 pl-5 text-sm text-ink-300">{r.bullets.map((b) => <li key={b}>{b}</li>)}</ul>
        )}
        {r.note && <p className="text-[11px] text-ink-500">{r.note}</p>}
        <button onClick={() => speak([r.title, text, ...(r.bullets ?? [])].filter(Boolean).join(". "))} className="min-h-10 rounded border border-ink-600 px-3 text-xs text-ink-200">
          ▶ Listen
        </button>
      </div>
    );
  };

  const tabBtn = (t: Tab, label: string) => (
    <button
      key={t}
      role="tab"
      aria-selected={tab === t}
      onClick={() => setTab(t)}
      className={`min-h-10 flex-1 rounded px-2 text-xs ${tab === t ? "bg-shu-600 text-white" : "text-ink-300 hover:bg-ink-800"}`}
    >
      {label}
    </button>
  );

  return (
    <aside aria-label="Story tools" className="fixed inset-y-0 right-0 z-40 flex w-96 max-w-[95vw] flex-col border-l border-ink-700 bg-ink-950 shadow-2xl">
      <div className="flex items-center justify-between border-b border-ink-700 px-3 py-2">
        <h2 className="font-semibold text-kin-300">Story tools</h2>
        <button onClick={props.onClose} aria-label="Close" className="min-h-11 min-w-11 rounded text-ink-300 hover:bg-ink-800">✕</button>
      </div>
      <div role="tablist" className="flex gap-1 border-b border-ink-800 p-2">
        {tabBtn("queue", "Queue")}
        {tabBtn("recap", "Recap")}
        {tabBtn("summary", "Summary")}
        {tabBtn("memory", "Memory")}
        {tabBtn("pronunciation", "Say it")}
      </div>
      <div className="flex-1 space-y-3 overflow-y-auto p-3 text-sm">
        <p className="text-[11px] text-ink-500">
          Spoiler-safe: only pages up to the furthest page you have reached are used. Nothing is invented.
        </p>

        {tab === "queue" && (
          <NarrationQueuePanel mangaId={mangaId} page={page} totalPages={props.totalPages} lang={lang} onTakeOver={props.onTakeOver} />
        )}

        {tab === "recap" && (
          <>
            <button disabled={busy} onClick={async () => setResult(await run(() => getRecap(mangaId, lang)))} className="min-h-11 w-full rounded bg-shu-600 text-white disabled:opacity-50">
              {busy ? "Preparing…" : "Recap where I left off"}
            </button>
            {result && <ResultView r={result} field="recap" />}
          </>
        )}

        {tab === "summary" && (
          <>
            <div className="grid grid-cols-2 gap-2">
              <label className="text-xs text-ink-400">
                What
                <select value={kind} onChange={(e) => setKind(e.target.value as SummaryKind)} className="mt-1 w-full rounded border border-ink-600 bg-ink-800 p-2 text-sm">
                  {SUMMARY_KINDS.map((k) => <option key={k} value={k}>{KIND_LABEL[k]}</option>)}
                </select>
              </label>
              <label className="text-xs text-ink-400">
                Detail
                <select value={detail} onChange={(e) => setDetail(e.target.value as "concise" | "detailed")} className="mt-1 w-full rounded border border-ink-600 bg-ink-800 p-2 text-sm">
                  <option value="concise">Concise</option>
                  <option value="detailed">Detailed</option>
                </select>
              </label>
            </div>
            {kind === "range" && (
              <label className="block text-xs text-ink-400">
                From page
                <input type="number" min={1} max={page} value={rangeStart} onChange={(e) => setRangeStart(Math.max(1, Number(e.target.value) || 1))} className="ml-2 w-20 rounded border border-ink-600 bg-ink-800 p-1.5" />
                <span className="ml-2">to {page}</span>
              </label>
            )}
            <button
              disabled={busy}
              onClick={async () =>
                setResult(
                  await run(() =>
                    getSummary(mangaId, {
                      kind,
                      lang,
                      detail,
                      ...(kind === "page" ? { page_start: page, page_end: page } : {}),
                      ...(kind === "range" ? { page_start: Math.min(rangeStart, page), page_end: page } : {}),
                    }),
                  ),
                )
              }
              className="min-h-11 w-full rounded bg-shu-600 text-white disabled:opacity-50"
            >
              {busy ? "Summarising…" : "Summarise"}
            </button>
            {result && <ResultView r={result} field="summary" />}
          </>
        )}

        {tab === "memory" && (
          <>
            <div className="flex flex-wrap gap-2">
              <button
                disabled={busy}
                onClick={async () => {
                  const r = await run(() => updateMemory(mangaId, lang));
                  if (r) {
                    if (r.memory) setMemory(r.memory);
                    setMemNote(r.ok ? r.note ?? null : r.error ?? "Not available.");
                  }
                }}
                className="min-h-10 rounded bg-shu-600 px-3 text-xs text-white disabled:opacity-50"
              >
                {busy ? "Updating…" : "Update from pages read"}
              </button>
              <button
                disabled={busy}
                onClick={async () => {
                  if (!window.confirm("Reset story memory for this book? You can restore it once.")) return;
                  const r = await run(() => resetMemory(mangaId));
                  if (r) { setMemory(r.memory); setMemNote(r.note); }
                }}
                className="min-h-10 rounded border border-red-500/50 px-3 text-xs text-red-300"
              >
                Reset
              </button>
              <button
                disabled={busy}
                onClick={async () => {
                  const r = await run(() => restoreMemory(mangaId));
                  if (r) { setMemory(r.memory); setMemNote("Previous memory restored."); }
                }}
                className="min-h-10 rounded border border-ink-600 px-3 text-xs text-ink-300"
              >
                Restore previous
              </button>
            </div>
            {memNote && <p className="text-[11px] text-ink-400">{memNote}</p>}
            {memory && (
              <p className="text-[11px] text-ink-500">
                Covers pages 1–{memory.covered_through_page} · you have reached page {boundary}
                {memory.edited_by_user ? " · edited by you" : ""}
              </p>
            )}
            {memory &&
              MEMORY_SECTIONS.map((key) => {
                const items = (memory[key] as MemoryItem[]) ?? [];
                if (!items.length) return null;
                return (
                  <section key={key}>
                    <h3 className="mb-1 text-xs font-semibold uppercase text-ink-400">{key.replace("_", " & ")}</h3>
                    <ul className="space-y-1">
                      {items.map((it, i) => (
                        <li key={i} className="flex items-start justify-between gap-2 rounded bg-ink-800/60 px-2 py-1.5 text-xs">
                          <span className="text-ink-200">
                            {memoryLine(it)}
                            {it.certainty && it.certainty !== "confirmed" && <span className="ml-1 text-kin-400">({it.certainty})</span>}
                          </span>
                          <button
                            aria-label="Remove from memory"
                            onClick={async () => {
                              const next = items.filter((_, j) => j !== i);
                              const r = await run(() => editMemory(mangaId, { [key]: next } as Partial<StoryMemory>));
                              if (r) setMemory(r.memory);
                            }}
                            className="min-h-8 min-w-8 rounded text-red-300 hover:bg-red-900/30"
                          >
                            ✕
                          </button>
                        </li>
                      ))}
                    </ul>
                  </section>
                );
              })}
            {memory && MEMORY_SECTIONS.every((k) => !((memory[k] as MemoryItem[]) ?? []).length) && (
              <p className="text-xs text-ink-500">Memory is empty. “Update from pages read” builds it with AI from your pages.</p>
            )}
          </>
        )}

        {tab === "pronunciation" && (
          <>
            <p className="text-[11px] text-ink-400">
              Teach the narrator how to say names. Applied to the spoken text only, never to the page text.
            </p>
            <form
              className="space-y-2"
              onSubmit={async (e) => {
                e.preventDefault();
                if (!term.trim() || !sayAs.trim()) return;
                const r = await run(() => addPronunciation({
                  term: term.trim(), say_as: sayAs.trim(), manga_id: global ? null : mangaId,
                  context: ctx.trim() || null, voice: pronVoice || null,
                }));
                if (r) { setTerm(""); setSayAs(""); setCtx(""); void loadProns(); }
              }}
            >
              <div className="flex gap-2">
                <input value={term} onChange={(e) => setTerm(e.target.value)} placeholder="Written (e.g. Kael)" aria-label="Written word" maxLength={80} className="min-h-10 min-w-0 flex-1 rounded border border-ink-600 bg-ink-800 px-2" />
                <input value={sayAs} onChange={(e) => setSayAs(e.target.value)} placeholder="Say as (e.g. Kay-ell)" aria-label="Say as" maxLength={120} className="min-h-10 min-w-0 flex-1 rounded border border-ink-600 bg-ink-800 px-2" />
              </div>
              <div className="flex gap-2">
                <input value={ctx} onChange={(e) => setCtx(e.target.value)} placeholder="Only when the sentence has… (optional)" aria-label="Context" maxLength={120} data-testid="story-pron-context" className="min-h-10 min-w-0 flex-1 rounded border border-ink-600 bg-ink-800 px-2" />
                <select value={pronVoice} onChange={(e) => setPronVoice(e.target.value as "" | "hi" | "en")} aria-label="For which voice" className="min-h-10 rounded border border-ink-600 bg-ink-800 px-2 text-xs">
                  <option value="">Hindi + English voice</option>
                  <option value="hi">Hindi voice only</option>
                  <option value="en">English voice only</option>
                </select>
              </div>
              <div className="flex items-center justify-between">
                <label className="flex items-center gap-2 text-xs text-ink-400">
                  <input type="checkbox" checked={global} onChange={(e) => setGlobal(e.target.checked)} /> All books
                </label>
                <div className="flex gap-2">
                  <button type="button" disabled={!sayAs.trim()} onClick={() => speak(sayAs)} className="min-h-10 rounded border border-ink-600 px-3 text-xs">▶ Try</button>
                  <button disabled={busy || !term.trim() || !sayAs.trim()} className="min-h-10 rounded bg-shu-600 px-3 text-xs text-white disabled:opacity-50">Add</button>
                </div>
              </div>
            </form>
            <ul className="space-y-1">
              {prons.map((p) => (
                <li key={`${p.scope}-${p.id}`} className="flex items-center justify-between rounded bg-ink-800/60 px-2 py-1.5 text-xs">
                  <span>
                    <b>{p.term}</b> → {p.say_as} <span className="text-ink-500">({p.scope === "global" ? "all books" : "this book"}{p.context ? ` · only with “${p.context}”` : ""}{p.voice ? ` · ${p.voice === "hi" ? "Hindi" : "English"} voice` : ""})</span>
                  </span>
                  <button aria-label={`Edit ${p.term}`} className="ml-auto min-h-8 rounded px-2 underline"
                    onClick={() => { setTerm(p.term); setSayAs(p.say_as); setCtx(p.context ?? ""); setPronVoice(p.voice ?? ""); setGlobal(p.scope === "global"); }}>
                    Edit
                  </button>
                  <button
                    aria-label={`Delete ${p.term}`}
                    onClick={async () => { await run(() => deletePronunciation(p.id, p.scope === "global" ? null : mangaId)); void loadProns(); }}
                    className="min-h-8 min-w-8 rounded text-red-300 hover:bg-red-900/30"
                  >
                    ✕
                  </button>
                </li>
              ))}
              {!prons.length && <li className="text-xs text-ink-500">No pronunciations yet.</li>}
            </ul>
            {autoProns.length > 0 && (
              <div data-testid="auto-prons">
                <p className="mt-2 text-[11px] text-ink-400">
                  Automatic, Hindi voice: character names from this book's narration (Japanese, Chinese or Korean), written
                  in Devanagari so the Hindi voice says them close to the original. Add your own entry for a name to change it.
                </p>
                <ul className="mt-1 flex flex-wrap gap-1">
                  {autoProns.filter((a) => !prons.some((p) => p.term.toLowerCase() === a.term.toLowerCase())).map((a) => (
                    <li key={a.term} className="rounded bg-ink-800/60 px-2 py-1 text-xs">
                      <b>{a.term}</b> → {a.say_as}{" "}
                      <button type="button" onClick={() => speak(a.say_as)} aria-label={`Try ${a.term}`} className="text-ink-400 hover:text-white">▶</button>
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {autoPronsEn.length > 0 && (
              <div data-testid="auto-prons-en">
                <p className="mt-2 text-[11px] text-ink-400">
                  Automatic, English voice: only names English spelling would misread, respelt in English letters (the text
                  on screen is unchanged).
                </p>
                <ul className="mt-1 flex flex-wrap gap-1">
                  {autoPronsEn.filter((a) => !prons.some((p) => p.term.toLowerCase() === a.term.toLowerCase())).map((a) => (
                    <li key={a.term} className="rounded bg-ink-800/60 px-2 py-1 text-xs">
                      <b>{a.term}</b> → {a.say_as}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </>
        )}
        {error && <p className="text-xs text-red-300">{error}</p>}
      </div>
    </aside>
  );
}
