// Narration queue: pages, ranges and custom text played in order with real
// audio completion. Reorder / repeat / remove; progress persists per book, so
// playback resumes at the first unfinished page after a reload.
import { useCallback, useEffect, useRef, useState } from "react";
import { useNarration } from "../../contexts/NarrationContext";
import { useSleepTimer } from "../../hooks/useSleepTimer";
import { advance, itemLabel, itemLength, move, newItem, pageDone, remainingPages, remove, resetAll } from "../../lib/queueModel";
import {
  getQueue,
  getSpeechText,
  loadSavedQueue,
  narrateRegion,
  putQueue,
  saveQueueAs,
  type QueueState,
  type SavedQueue,
} from "../../services/v2Api";
import { isRead } from "../../lib/narrationFlow";
import { SleepTimerControl } from "../SleepTimerControl";

const EMPTY: QueueState = { items: [], index: 0, repeat_queue: false };

export default function NarrationQueuePanel(props: {
  mangaId: string;
  page: number;
  totalPages: number;
  lang: string;
  /** Stop other narration (e.g. Story Mode auto-play) before the queue plays. */
  onTakeOver?: () => void;
}) {
  const { mangaId, page, totalPages, lang } = props;
  const { speak, prefetch, stop, pause, resume, state: narrState } = useNarration();
  const [q, setQ] = useState<QueueState>(EMPTY);
  const [saved, setSaved] = useState<SavedQueue[]>([]);
  // Edits are disabled until the saved queue has loaded, so a quick click
  // can never be overwritten by the late-arriving server copy.
  const [loaded, setLoaded] = useState(false);
  const [playing, setPlaying] = useState(false);
  const [nowLabel, setNowLabel] = useState<string>("");
  const [notice, setNotice] = useState<string | null>(null);
  const [rangeEnd, setRangeEnd] = useState(page);
  const [customText, setCustomText] = useState("");
  const runRef = useRef(0);
  const qRef = useRef(q);
  qRef.current = q;

  // One after the other: two quick changes sent at once could arrive in the
  // wrong order, and a removed item was back after a refresh.
  const savingRef = useRef<Promise<unknown>>(Promise.resolve());
  const persist = useCallback(async (next: QueueState) => {
    setQ(next);
    qRef.current = next;
    try {
      const saved = savingRef.current.then(() => putQueue(mangaId, next));
      savingRef.current = saved.catch(() => undefined);
      await saved;
    } catch (e) {
      setNotice(`Could not save the queue: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [mangaId]);

  const reload = useCallback(async () => {
    try {
      const r = await getQueue(mangaId);
      setQ(r.queue ?? EMPTY);
      qRef.current = r.queue ?? EMPTY;
      setSaved(r.saved_queues ?? []);
      setLoaded(true);
    } catch (e) {
      setNotice(`Could not load the queue: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, [mangaId]);

  useEffect(() => { void reload(); }, [reload]);
  useEffect(() => setRangeEnd((v) => Math.max(v, page)), [page]);

  const halt = useCallback((message?: string) => {
    runRef.current += 1;
    stop();
    setPlaying(false);
    setNowLabel("");
    if (message) setNotice(message);
  }, [stop]);

  const sleep = useSleepTimer(() =>
    halt("Stopped by the sleep timer. Progress is saved — press Play to continue from the unfinished page."),
  );

  useEffect(() => () => { runRef.current += 1; }, []);

  /** Speak one piece and report whether it really finished (not stopped/errored). */
  const say = async (text: string, run: number): Promise<"done" | "cancelled" | "failed"> => {
    const spoken = await speak(text);
    if (runRef.current !== run) return "cancelled";
    return isRead(spoken) ? "done" : "failed";
  };

  const play = async () => {
    props.onTakeOver?.();
    setNotice(null);
    sleep.clearFired();
    const run = ++runRef.current;
    setPlaying(true);
    let cur = qRef.current;
    if (cur.items.length && cur.items.every((x) => x.status === "done")) cur = resetAll(cur);
    try {
      while (runRef.current === run) {
        const it = cur.items[cur.index];
        if (!it) break;
        const pieces: { label: string; text: string }[] = [];
        if (it.kind === "text") {
          pieces.push({ label: itemLabel(it), text: it.text });
        } else if (it.kind === "region" && it.page_start && it.region) {
          const r = await narrateRegion(mangaId, it.page_start, it.region, lang, "ltr");
          pieces.push({ label: itemLabel(it), text: r.ok && r.narration ? r.narration : `The selected area on page ${it.page_start} has no readable text.` });
        } else {
          const pages = remainingPages(it);
          if (pages.length) {
            const res = await getSpeechText(mangaId, pages, lang);
            for (const sp of res.pages) {
              pieces.push({
                label: `Page ${sp.page}`,
                // Never skip silently: a page without text is announced.
                text: sp.text.trim() || `Page ${sp.page} has no readable text yet. Run OCR on it to have it narrated.`,
              });
            }
          }
        }
        if (runRef.current !== run) return;
        for (const [k, piece] of pieces.entries()) {
          setNowLabel(`${itemLabel(it)} · ${piece.label}`);
          prefetch(pieces.slice(k + 1).map((x) => ({ text: x.text }))); // as in every reader
          const outcome = await say(piece.text, run);
          if (outcome === "cancelled") return;
          if (outcome === "failed") {
            halt(`Playback stopped unexpectedly at ${piece.label}. Nothing was skipped — press Play to retry.`);
            return;
          }
          if (it.kind !== "text" && it.kind !== "region") {
            cur = pageDone(cur);
            await persist(cur);
          }
          if (sleep.pageEnded()) return;
        }
        const nxt = advance(cur);
        cur = nxt.state;
        await persist(cur);
        if (!nxt.play) break;
      }
    } catch (e) {
      setNotice(`Queue error: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      if (runRef.current === run) {
        setPlaying(false);
        setNowLabel("");
      }
    }
  };

  const edit = (next: QueueState) => {
    if (playing) halt("Queue changed — playback stopped. Press Play to continue.");
    void persist(next);
  };

  // Always build on the latest queue (two quick clicks must not lose an item).
  const cur = () => qRef.current;
  const add = (it: ReturnType<typeof newItem>) => edit({ ...cur(), items: [...cur().items, it] });
  const doneCount = q.items.filter((x) => x.status === "done").length;

  return (
    <div className="space-y-3 text-sm" data-testid="queue-panel">
      <div className="flex flex-wrap gap-2">
        <button disabled={!loaded} onClick={() => add(newItem({ kind: "page", page_start: page, page_end: page }))} className="min-h-10 rounded border border-ink-600 px-3 text-xs disabled:opacity-50">
          + Page {page}
        </button>
        <span className="inline-flex items-center gap-1 text-xs text-ink-400">
          <button
            disabled={!loaded}
            onClick={() => add(newItem({ kind: "range", page_start: page, page_end: Math.max(page, Math.min(rangeEnd, totalPages)) }))}
            className="min-h-10 rounded border border-ink-600 px-3 text-ink-200"
          >
            + Pages {page}–
          </button>
          <input
            type="number"
            aria-label="Range end page"
            min={page}
            max={totalPages}
            value={rangeEnd}
            onChange={(e) => setRangeEnd(Math.max(page, Math.min(totalPages, Number(e.target.value) || page)))}
            className="w-16 rounded border border-ink-600 bg-ink-800 p-1.5"
          />
        </span>
      </div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!customText.trim()) return;
          add(newItem({ kind: "text", text: customText.trim().slice(0, 4000) }));
          setCustomText("");
        }}
      >
        <input value={customText} onChange={(e) => setCustomText(e.target.value)} placeholder="Add your own text…" aria-label="Custom text to queue" className="min-h-10 min-w-0 flex-1 rounded border border-ink-600 bg-ink-800 px-2" />
        <button disabled={!loaded || !customText.trim()} className="min-h-10 rounded border border-ink-600 px-3 text-xs disabled:opacity-50">Add</button>
      </form>

      <div className="flex flex-wrap items-center gap-2 rounded bg-ink-900 p-2">
        {!playing ? (
          <button onClick={() => void play()} disabled={!q.items.length} aria-label="Play queue" className="min-h-10 rounded bg-shu-600 px-4 text-white disabled:opacity-50">▶ Play</button>
        ) : narrState === "paused" ? (
          <button onClick={resume} aria-label="Resume queue" className="min-h-10 rounded bg-shu-600 px-4 text-white">▶ Resume</button>
        ) : (
          <button onClick={pause} aria-label="Pause queue" className="min-h-10 rounded bg-shu-600 px-4 text-white">⏸ Pause</button>
        )}
        <button onClick={() => halt()} disabled={!playing} aria-label="Stop queue" className="min-h-10 rounded border border-ink-600 px-3 disabled:opacity-50">⏹</button>
        <label className="flex items-center gap-1 text-xs text-ink-300">
          <input type="checkbox" checked={q.repeat_queue} onChange={(e) => edit({ ...cur(), repeat_queue: e.target.checked })} /> Repeat all
        </label>
        <SleepTimerControl timer={sleep} id="queue-sleep" />
      </div>
      {nowLabel && <p className="text-xs text-shu-300" aria-live="polite" data-testid="queue-now">Now: {nowLabel}</p>}
      {notice && <p className="text-xs text-kin-300" data-testid="queue-notice">{notice}</p>}

      <p className="text-[11px] text-ink-500">
        {q.items.length} item(s) · {doneCount} done. Pages use your AI narration when it exists, otherwise the cleaned page text. No AI quota is used.
      </p>
      <ol className="space-y-1" aria-label="Narration queue">
        {q.items.map((it, i) => (
          <li key={it.id} className={`flex items-center gap-1 rounded px-2 py-1.5 text-xs ${i === q.index && playing ? "bg-shu-900/40" : "bg-ink-800/60"}`}>
            <span className="w-5 text-ink-500">{it.status === "done" ? "✓" : i + 1}</span>
            <span className="min-w-0 flex-1 truncate text-ink-200">
              {itemLabel(it)}
              {it.kind === "range" && it.progress > 0 && it.status !== "done" && (
                <span className="ml-1 text-ink-500">({it.progress}/{itemLength(it)})</span>
              )}
            </span>
            <button aria-label={`Repeat ${itemLabel(it)}`} aria-pressed={it.repeat} title="Repeat this item"
              onClick={() => edit({ ...cur(), items: cur().items.map((x, j) => (j === i ? { ...x, repeat: !x.repeat } : x)) })}
              className={`min-h-8 min-w-8 rounded ${it.repeat ? "text-kin-300" : "text-ink-500"}`}>↻</button>
            <button aria-label={`Move ${itemLabel(it)} up`} disabled={i === 0} onClick={() => edit(move(cur(), i, i - 1))} className="min-h-8 min-w-8 rounded disabled:opacity-30">↑</button>
            <button aria-label={`Move ${itemLabel(it)} down`} disabled={i === q.items.length - 1} onClick={() => edit(move(cur(), i, i + 1))} className="min-h-8 min-w-8 rounded disabled:opacity-30">↓</button>
            <button aria-label={`Remove ${itemLabel(it)}`} onClick={() => edit(remove(cur(), i))} className="min-h-8 min-w-8 rounded text-red-300">✕</button>
          </li>
        ))}
        {!q.items.length && (
          <li className="text-xs text-ink-500">{loaded ? "The queue is empty. Add a page, a range or your own text." : "Loading your queue…"}</li>
        )}
      </ol>
      {q.items.length > 0 && (
        <div className="flex flex-wrap gap-2">
          <button onClick={() => edit(resetAll(cur()))} className="min-h-9 rounded border border-ink-600 px-3 text-xs">Restart from top</button>
          <button
            onClick={async () => {
              const name = window.prompt("Name for this queue?");
              if (!name?.trim()) return;
              try { await saveQueueAs(mangaId, name.trim()); await reload(); setNotice(`Saved “${name.trim()}”.`); }
              catch (e) { setNotice(`Could not save: ${e instanceof Error ? e.message : String(e)}`); }
            }}
            className="min-h-9 rounded border border-ink-600 px-3 text-xs"
          >
            Save as…
          </button>
        </div>
      )}
      {saved.length > 0 && (
        <label className="block text-xs text-ink-400">
          Load saved queue
          <select
            defaultValue=""
            onChange={async (e) => {
              const id = e.target.value;
              if (!id) return;
              if (playing) halt();
              try { setQ(await loadSavedQueue(mangaId, id)); } catch (err) { setNotice(String(err)); }
              e.target.value = "";
            }}
            className="ml-2 rounded border border-ink-600 bg-ink-800 p-1.5"
          >
            <option value="">Choose…</option>
            {saved.map((s) => <option key={s.id} value={s.id}>{s.name} ({s.items.length})</option>)}
          </select>
        </label>
      )}
    </div>
  );
}
