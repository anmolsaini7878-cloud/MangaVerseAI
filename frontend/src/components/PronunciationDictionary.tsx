// Settings → Narration: words the voice says in your way in every reader
// (Manga, Story, Books, Magic). One book's own words are under "Say it" there
// and win over these. The text on the page never changes.
import { useCallback, useState } from "react";
import { useNarration } from "../contexts/NarrationContext";
import { addPronunciation, deletePronunciation, listPronunciations, type Pronunciation } from "../services/v2Api";

type Draft = { id?: string; term: string; say_as: string; voice: "" | "hi" | "en"; context?: string | null };
const EMPTY: Draft = { term: "", say_as: "", voice: "" };

export default function PronunciationDictionary() {
  const [list, setList] = useState<Pronunciation[] | null>(null);
  const [d, setD] = useState<Draft>(EMPTY);
  const [error, setError] = useState<string | null>(null);
  const { refreshPronunciations, speak } = useNarration();
  const load = useCallback(() => { listPronunciations(null).then(setList, (e) => setError(String(e.message ?? e))); }, []);
  const run = async (fn: () => Promise<unknown>) => {
    setError(null);
    try { await fn(); setD(EMPTY); load(); void refreshPronunciations(); } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };
  const input = "min-h-10 min-w-0 flex-1 rounded border border-ink-600 bg-ink-800 px-2 text-sm";
  return (
    <details onToggle={(e) => { if (e.currentTarget.open && list === null) load(); }} data-testid="dictionary">
      <summary className="cursor-pointer text-sm text-ink-200">My pronunciations (in every book)</summary>
      <form className="mt-2 flex flex-wrap gap-2" onSubmit={(e) => {
        e.preventDefault();
        if (!d.term.trim() || !d.say_as.trim()) return;
        void run(async () => {
          const saved = await addPronunciation({ term: d.term.trim(), say_as: d.say_as.trim(), manga_id: null, voice: d.voice || null, context: d.context ?? null });
          if (d.id && saved.id !== d.id && (await listPronunciations(null)).some((p) => p.id === d.id)) await deletePronunciation(d.id, null);
        });
      }}>
        <input className={input} value={d.term} onChange={(e) => setD({ ...d, term: e.target.value })} placeholder="Word or name" aria-label="Word or name" maxLength={100} data-testid="dictionary-term" />
        <input className={input} value={d.say_as} onChange={(e) => setD({ ...d, say_as: e.target.value })} placeholder="Say it as" aria-label="Say it as" maxLength={200} data-testid="dictionary-say" />
        <select className="min-h-10 rounded border border-ink-600 bg-ink-800 px-2 text-sm" value={d.voice} aria-label="For which voice" onChange={(e) => setD({ ...d, voice: e.target.value as Draft["voice"] })}>
          <option value="">Every voice</option><option value="hi">Hindi voice</option><option value="en">English voice</option>
        </select>
        <button type="button" className="mv-btn mv-btn-ghost mv-btn-sm" disabled={!d.say_as.trim()} onClick={() => void speak(d.say_as.trim())}>Try</button>
        <button className="mv-btn mv-btn-primary mv-btn-sm" disabled={!d.term.trim() || !d.say_as.trim()} data-testid="dictionary-save">{d.id ? "Save change" : "Add"}</button>
        {d.id && <button type="button" className="mv-btn mv-btn-ghost mv-btn-sm" onClick={() => setD(EMPTY)}>Cancel</button>}
      </form>
      {error && <p role="alert" className="mt-1 text-xs text-red-300">{error}</p>}
      <ul className="mt-2 space-y-1 text-sm" data-testid="dictionary-list">
        {list?.map((p) => (
          <li key={p.id} className="flex items-center gap-2">
            <span className="flex-1">{p.term} → <strong>{p.say_as}</strong>
              {(p.voice || p.context) && <span className="ml-1 text-xs text-ink-400">({[p.voice && (p.voice === "hi" ? "Hindi voice" : "English voice"), p.context && `only near “${p.context}”`].filter(Boolean).join(", ")})</span>}</span>
            <button className="min-h-9 text-xs underline" onClick={() => setD({ id: p.id, term: p.term, say_as: p.say_as, voice: p.voice ?? "", context: p.context })}>Edit</button>
            <button className="min-h-9 text-xs text-red-300 underline" onClick={() => void run(() => deletePronunciation(p.id, null))}>Delete</button>
          </li>
        ))}
        {list?.length === 0 && <li className="text-xs text-ink-400">None yet.</li>}
      </ul>
    </details>
  );
}
