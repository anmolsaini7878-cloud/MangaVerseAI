// Books Reader "Say it" panel: how character names are spoken, per voice.
// Automatic names come from the book's own text: Devanagari for the Hindi
// voice, English-letter respellings for the English voice (only where English
// spelling would misread them). The owner can correct any of them — for one
// voice or both — or keep the original spelling. Owner entries always win.
import { useCallback, useEffect, useState } from "react";
import {
  addBookPronunciation,
  deleteBookPronunciation,
  getBookPronunciations,
  type BookPronEntry,
  type BookPronunciations,
} from "../services/booksApi";

const LANG = { ja: "Japanese", zh: "Chinese", ko: "Korean" } as Record<string, string>;
type Voice = "hi" | "en" | null;
const VOICE_LABEL: Record<string, string> = { hi: "Hindi voice", en: "English voice", both: "both voices" };

export function BookNames({ bookId, onChanged }: { bookId: string; onChanged: () => void }) {
  const [data, setData] = useState<BookPronunciations | null>(null);
  const [term, setTerm] = useState("");
  const [sayAs, setSayAs] = useState("");
  const [voice, setVoice] = useState<Voice>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(() => {
    getBookPronunciations(bookId).then(setData).catch((e) => setError(String(e.message ?? e)));
  }, [bookId]);
  useEffect(load, [load]);

  const save = async (t: string, s: string, v: Voice) => {
    setError(null);
    try {
      await addBookPronunciation(bookId, t, s, v);
      setTerm("");
      setSayAs("");
      setVoice(null);
      load();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };
  const remove = async (id: string) => {
    try {
      await deleteBookPronunciation(bookId, id);
      load();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    }
  };

  // An owner entry overrides the automatic one for its voice (no voice = both,
  // except a Devanagari spelling, which only the Hindi voice uses).
  const owns = (t: string, v: "hi" | "en") =>
    (data?.user ?? []).some((e) => e.term.toLowerCase() === t.toLowerCase() &&
      (e.voice ? e.voice === v : v === "hi" || !/[ऀ-ॿ]/.test(e.say_as)));

  const autoList = (list: BookPronEntry[], v: "hi" | "en", testid: string) => (
    <details open>
      <summary className="cursor-pointer text-xs text-ink-400">
        Automatic names for the {VOICE_LABEL[v]} ({list.length})
      </summary>
      <ul className="mt-1 grid gap-x-4 sm:grid-cols-2" data-testid={testid}>
        {list.map((e) => {
          const own = owns(e.term, v);
          return (
            <li key={e.term} className="flex items-center gap-2 py-0.5">
              <span className={`flex-1 ${own ? "line-through opacity-50" : ""}`}>{e.term} → {e.say_as}</span>
              {!own && (
                <>
                  <button onClick={() => { setTerm(e.term); setSayAs(e.say_as); setVoice(v); }} className="text-xs underline">Correct</button>
                  <button onClick={() => void save(e.term, e.term, v)} className="text-xs underline">Keep original</button>
                </>
              )}
            </li>
          );
        })}
      </ul>
    </details>
  );

  return (
    <section className="mx-3 mt-2 rounded border border-ink-700 bg-ink-900 p-3 text-sm" data-testid="book-names">
      <h3 className="mb-1 font-semibold">How names are spoken</h3>
      <p className="mb-2 text-xs text-ink-400">{data?.note}</p>
      {data && (
        <p className="mb-2 text-xs text-ink-300" data-testid="book-names-origin">
          {data.source_language
            ? `Names look ${LANG[data.source_language] ?? data.source_language}: ${data.evidence.join("; ")}.`
            : `No automatic names: ${data.evidence.join("; ") || "origin unknown"}. Add your own below.`}
        </p>
      )}
      <form className="mb-3 flex flex-wrap gap-2" onSubmit={(e) => { e.preventDefault(); if (term.trim() && sayAs.trim()) void save(term.trim(), sayAs.trim(), voice); }}>
        <input value={term} onChange={(e) => setTerm(e.target.value)} placeholder="Name in the text (e.g. Fang Yue)"
          aria-label="Name in the text" className="min-h-9 flex-1 rounded border border-ink-600 bg-ink-800 px-2" />
        <input value={sayAs} onChange={(e) => setSayAs(e.target.value)} placeholder="Say it as (e.g. फ़ांग युए or Fahng Yoo-eh)"
          aria-label="Say it as" className="min-h-9 flex-1 rounded border border-ink-600 bg-ink-800 px-2" />
        <select value={voice ?? "both"} onChange={(e) => setVoice(e.target.value === "both" ? null : (e.target.value as Voice))}
          aria-label="For which voice" data-testid="book-names-voice" className="min-h-9 rounded border border-ink-600 bg-ink-800 px-2">
          <option value="both">Both voices</option>
          <option value="hi">Hindi voice</option>
          <option value="en">English voice</option>
        </select>
        <button type="submit" className="min-h-9 rounded bg-shu-600 px-3 text-white" data-testid="book-names-add">Save</button>
      </form>
      {error && <p role="alert" className="mb-2 text-red-300">{error}</p>}
      {(data?.user.length ?? 0) > 0 && (
        <ul className="mb-3" data-testid="book-names-user">
          {data!.user.map((e) => (
            <li key={e.id} className="flex items-center gap-2 py-0.5">
              <span className="flex-1">
                {e.term} → <strong>{e.say_as === e.term ? "(kept as written)" : e.say_as}</strong>
                <span className="ml-1 text-xs text-ink-400">({VOICE_LABEL[e.voice ?? "both"]})</span>
              </span>
              <button onClick={() => { setTerm(e.term); setSayAs(e.say_as); setVoice((e.voice as Voice) ?? null); }} className="text-xs underline">Edit</button>
              <button onClick={() => void remove(e.id!)} className="text-xs text-red-300 underline">Remove</button>
            </li>
          ))}
        </ul>
      )}
      {(data?.auto.length ?? 0) > 0 && autoList(data!.auto, "hi", "book-names-auto")}
      {(data?.auto_en?.length ?? 0) > 0 && autoList(data!.auto_en!, "en", "book-names-auto-en")}
    </section>
  );
}
