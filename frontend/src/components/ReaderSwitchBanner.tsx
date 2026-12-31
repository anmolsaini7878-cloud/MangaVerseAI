// After an import, says which reader and reading mode the app chose, what it
// recognised the content as, and why (the evidence). When the evidence was not
// conclusive it is shown as a recommendation. "Open in the … instead" never
// asks for the file again: the other view is prepared from the stored copy
// once and reused afterwards. Lives at app level: the readers are untouched.
import { useEffect, useState } from "react";
import { useNavigate } from "../router";
import { READER_SWITCH_KEY, rememberImportRoute, routeFor, switchReader, LIBRARY_CHANGED_EVENT } from "../services/apiClient";

interface Saved {
  id: string;
  reader: "manga" | "books";
  reason: string;
  level?: "high" | "medium" | "low";
  kindLabel?: string | null;
  mode?: string | null;
  direction?: string | null;
  auto?: boolean;
  recommendation?: string | null;
  evidence?: string[];
  other: boolean;
}

function load(): Saved | null {
  try {
    const raw = sessionStorage.getItem(READER_SWITCH_KEY);
    return raw ? (JSON.parse(raw) as Saved) : null;
  } catch {
    return null;
  }
}

function modeText(s: Saved): string {
  if (s.mode === "vertical") return "vertical scroll";
  if (s.mode === "text") return "text";
  if (s.direction === "rtl") return "right-to-left pages";
  if (s.direction === "ltr") return "left-to-right pages";
  return "pages";
}

export function ReaderSwitchBanner({ path }: { path: string }) {
  const navigate = useNavigate();
  const [saved, setSaved] = useState<Saved | null>(load);
  const [busy, setBusy] = useState(false);
  const [why, setWhy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { setSaved(load()); setError(null); setWhy(false); }, [path]);

  if (!saved || path !== routeFor(saved)) return null;
  const readerName = saved.reader === "books" ? "Books Reader" : "Manga Reader";
  const other = saved.reader === "books" ? "Manga Reader (pages)" : "Books Reader (text)";
  const auto = saved.auto ?? saved.level === "high";
  const dismiss = () => { try { sessionStorage.removeItem(READER_SWITCH_KEY); } catch { /* */ } setSaved(null); };
  const doSwitch = async () => {
    setBusy(true);
    setError(null);
    try {
      const r = await switchReader(saved.reader === "books" ? "book" : "manga", saved.id);
      if (r.reader === "manga") window.dispatchEvent(new CustomEvent(LIBRARY_CHANGED_EVENT, { detail: { mangaId: r.id } }));
      rememberImportRoute({ ...r, other_reader_available: true,
        classification: { ...r.classification, level: "high", auto_selected: true,
          reason: r.reused ? "the version you opened before (no re-import)" : "opened by you from the stored copy (no re-import)" } });
      navigate(routeFor(r));
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const tone = auto ? "border-sky-500/40 bg-sky-900/20 text-sky-100" : "border-kin-500/50 bg-kin-900/25 text-kin-100";
  return (
    <div className={`mb-2 flex flex-wrap items-center gap-2 rounded border px-3 py-2 text-xs ${tone}`}
      role="status" data-testid="reader-switch" data-level={saved.level ?? "high"}>
      <span data-testid="reader-switch-text">
        {auto ? "Opened" : "Recommended:"} {saved.kindLabel ? <strong>{saved.kindLabel}</strong> : null}
        {saved.kindLabel ? " in the " : " the "}{readerName} ({modeText(saved)}) — {saved.reason}
        {!auto && saved.level ? ` (confidence: ${saved.level})` : ""}.
      </span>
      {!auto && saved.recommendation && <span className="w-full opacity-90">{saved.recommendation}</span>}
      {saved.evidence && saved.evidence.length > 0 && (
        <button onClick={() => setWhy((v) => !v)} className="underline" data-testid="reader-switch-why">
          {why ? "Hide why" : "Why?"}
        </button>
      )}
      {saved.other && (
        <button onClick={() => void doSwitch()} disabled={busy} data-testid="reader-switch-btn"
          className="rounded border border-current/60 px-2 py-1 disabled:opacity-50">
          {busy ? "Opening…" : `Open in the ${other} instead`}
        </button>
      )}
      <button onClick={dismiss} aria-label="Dismiss" className="ml-auto px-1 opacity-80">✕</button>
      {why && saved.evidence && (
        <ul className="w-full list-disc pl-5 opacity-90" data-testid="reader-switch-evidence">
          {saved.evidence.map((e, i) => <li key={i}>{e}</li>)}
        </ul>
      )}
      {error && <span className="w-full text-red-300">{error}</span>}
    </div>
  );
}
