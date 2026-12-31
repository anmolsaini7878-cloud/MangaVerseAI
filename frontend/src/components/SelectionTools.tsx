// Select a word or sentence: a small bar offers its meaning, a highlight or a
// note. Nothing is asked or sent before "Meaning" is pressed, nothing is shown
// without a selection, and the text itself is never changed.
import { useCallback, useEffect, useRef, useState, type RefObject } from "react";
import { nearby } from "../lib/marks";
import { isAppLanguage, LANGUAGE_INFO } from "../lib/languages";
import { askMeaning, type Meaning } from "../services/textApi";

export function MeaningCard({ text, context, lang, bookId }: { text: string; context: string; lang: string; bookId?: string }) {
  const [res, setRes] = useState<Meaning | null>(null);
  const [run, setRun] = useState(0);
  useEffect(() => {
    let gone = false;
    setRes(null);
    askMeaning(text, context, lang, bookId).then((r) => { if (!gone) setRes(r); },
      (e) => { if (!gone) setRes({ ok: false, text, error: e instanceof Error ? e.message : String(e) }); });
    return () => { gone = true; };
  }, [text, context, lang, bookId, run]);
  return (
    <div className="space-y-2 text-sm text-ink-100" data-testid="meaning" aria-live="polite">
      <p className="max-h-24 overflow-y-auto border-l-2 border-ink-500 pl-2 text-ink-300" data-testid="meaning-original">{text}</p>
      {!res && <p className="text-xs text-ink-400" role="status">Asking Gemini (one request, then it is saved)…</p>}
      {res?.ok && <>
        {res.translation && <p className="font-semibold text-white" data-testid="meaning-translation">{res.translation}</p>}
        <p data-testid="meaning-text">{res.meaning}</p>
        {res.uncertain && <p className="mv-note mv-note-warn text-xs" data-testid="meaning-uncertain">Not certain{res.doubt ? `: ${res.doubt}` : ": the lines around it do not settle this."}</p>}
        <p className="text-[11px] text-ink-500">{isAppLanguage(lang) ? LANGUAGE_INFO[lang].english : lang} · explained by AI from these lines{res.cached ? " · saved answer" : ""}</p>
      </>}
      {res && !res.ok && (
        <p className="mv-note mv-note-error text-xs" role="alert" data-testid="meaning-error">{res.error}
          <button className="ml-2 underline" onClick={() => setRun((n) => n + 1)}>Try again</button></p>
      )}
    </div>
  );
}

interface Place<T> { at: T; context: string }
interface Picked<T> extends Place<T> { quote: string; whole: boolean; rect: { left: number; top: number; bottom: number } }

export function SelectionTools<T>({ within, place, lang, bookId, onHighlight, onNote, disabled }: {
  within: RefObject<HTMLElement | null>;
  /** The place a node belongs to; null = not part of the text. ``at`` must be a plain value. */
  place: (node: Node) => Place<T> | null;
  lang: string; bookId?: string; disabled?: boolean;
  onHighlight?: (at: T, quote: string) => Promise<void>;
  onNote?: (at: T, quote: string, text: string) => Promise<void>;
}) {
  const [picked, setPicked] = useState<Picked<T> | null>(null);
  const [open, setOpen] = useState<"meaning" | "note" | null>(null);
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const box = useRef<HTMLDivElement | null>(null);
  const [pos, setPos] = useState({ left: 8, top: 8 });
  const openRef = useRef(open);
  openRef.current = open;
  const placeRef = useRef(place);
  placeRef.current = place;

  // The words are let go too: a drag that begins on marked words would move them instead of selecting.
  const close = useCallback(() => { window.getSelection()?.removeAllRanges(); setPicked(null); setOpen(null); setNote(""); setError(null); }, []);

  useEffect(() => {
    if (disabled) return;
    let t = 0;
    const look = () => {
      if (openRef.current) return; // a card is open: it keeps its own words
      const s = window.getSelection();
      const r = s && s.rangeCount && !s.isCollapsed ? s.getRangeAt(0) : null;
      const quote = s?.toString().trim() ?? "";
      const root = within.current;
      if (!r || !quote || quote.length > 800 || !root?.contains(r.startContainer) || !root.contains(r.endContainer)) { setPicked(null); return; }
      const a = placeRef.current(r.startContainer), b = placeRef.current(r.endContainer);
      if (!a) { setPicked(null); return; }
      const c = r.getBoundingClientRect();
      setPicked({ ...a, quote, whole: b !== null && b.at === a.at, rect: { left: c.left, top: c.top, bottom: c.bottom } });
    };
    const later = () => { window.clearTimeout(t); t = window.setTimeout(look, 180); };
    document.addEventListener("selectionchange", later);
    return () => { window.clearTimeout(t); document.removeEventListener("selectionchange", later); };
  }, [within, disabled]);

  useEffect(() => {
    if (!picked) return;
    const el = box.current;
    const fit = () => { if (el) setPos(nearby(picked.rect, { w: el.offsetWidth, h: el.offsetHeight }, { w: window.innerWidth, h: window.innerHeight })); };
    fit();
    const seen = new ResizeObserver(fit);
    if (el) seen.observe(el);
    // Closing the card must not also leave full screen or a page mode.
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
    const scroll = (e: Event) => { if (!openRef.current && !el?.contains(e.target as Node)) setPicked(null); };
    window.addEventListener("keydown", key, true);
    window.addEventListener("scroll", scroll, true);
    return () => { seen.disconnect(); window.removeEventListener("keydown", key, true); window.removeEventListener("scroll", scroll, true); };
  }, [picked, open, close]);

  if (!picked) return null;
  const run = async (fn: () => Promise<void>) => {
    try { await fn(); close(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  const btn = "min-h-9 rounded px-3 text-sm text-ink-100 hover:bg-ink-700";
  return (
    <div ref={box} style={pos} data-testid="selection-tools" role={open ? "dialog" : "toolbar"} aria-label="Selected text"
      className={`fixed z-50 rounded-lg border border-ink-600 bg-ink-900 p-1 shadow-2xl ${open ? "w-[min(24rem,calc(100vw-1rem))]" : ""}`}>
      {open === null ? (
        <div className="flex" onPointerDown={(e) => e.preventDefault()} onMouseDown={(e) => e.preventDefault()}>
          <button className={btn} onClick={() => setOpen("meaning")} data-testid="selection-meaning" title="What it means here. One Gemini request; the answer is saved.">Meaning</button>
          {onHighlight && picked.whole && <button className={btn} data-testid="selection-highlight" onClick={() => void run(() => onHighlight(picked.at, picked.quote))}>Highlight</button>}
          {onNote && picked.whole && <button className={btn} data-testid="selection-note" onClick={() => setOpen("note")}>Note</button>}
        </div>
      ) : (
        <div className="max-h-[60vh] overflow-y-auto p-2">
          <div className="mb-1 flex items-center justify-between">
            <h3 className="text-xs font-semibold uppercase text-ink-400">{open === "meaning" ? "Meaning" : "Note"}</h3>
            <button onClick={close} aria-label="Close" data-testid="selection-close" className="min-h-9 min-w-9 rounded text-ink-300 hover:bg-ink-800">✕</button>
          </div>
          {open === "meaning" && <MeaningCard text={picked.quote} context={picked.context} lang={lang} bookId={bookId} />}
          {open === "note" && onNote && (
            <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); if (note.trim()) void run(() => onNote(picked.at, picked.quote, note.trim())); }}>
              <p className="max-h-16 overflow-y-auto border-l-2 border-ink-500 pl-2 text-xs text-ink-300">{picked.quote}</p>
              <textarea autoFocus rows={3} maxLength={10000} value={note} onChange={(e) => setNote(e.target.value)} aria-label="Your note" data-testid="selection-note-text"
                className="w-full rounded border border-ink-600 bg-ink-800 p-2 text-sm text-ink-100" />
              <button className="mv-btn mv-btn-primary mv-btn-sm" disabled={!note.trim()} data-testid="selection-note-save">Save note</button>
            </form>
          )}
        </div>
      )}
      {error && <p role="alert" className="p-2 text-xs text-red-300">{error}</p>}
    </div>
  );
}
