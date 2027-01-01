// The parts that are not in the source: OCR language data, the comic line reader,
// the offline voice. Shows what is there and fetches what is missing, only when
// the person presses the button (backend/parts.py downloads and checks it).
import { useCallback, useEffect, useRef, useState } from "react";
import { cancelParts, getParts, installParts, type PartsStatus } from "../services/apiClient";

const mb = (n: number) => `${Math.max(1, Math.round(n / 1e6))} MB`;

export function PartsPanel({ only, onChanged }: { only?: string[]; onChanged?: () => void }) {
  const [s, setS] = useState<PartsStatus | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const was = useRef<string | null>(null);

  const load = useCallback(async () => {
    try {
      const now = await getParts();
      if (was.current === "running" && now.job.state !== "running") onChanged?.();
      was.current = now.job.state;
      setS(now);
      setFailed(null);
    } catch (e) {
      setFailed(String(e));
    }
  }, [onChanged]);

  useEffect(() => { void load(); }, [load]);
  const running = s?.job.state === "running";
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void load(), 1000);
    return () => clearInterval(t);
  }, [running, load]);

  const act = async (what: () => Promise<unknown>) => {
    setBusy(true);
    try { await what(); await load(); } catch (e) { setFailed(String(e)); } finally { setBusy(false); }
  };

  if (!s) return failed ? <p role="alert" className="text-xs text-red-300">The parts could not be looked up: {failed}</p> : null;
  const parts = s.parts.filter((p) => !only || only.includes(p.id));
  const missing = parts.filter((p) => !p.installed);
  const { job } = s;
  return (
    <div className="rounded border border-ink-700 bg-ink-800/40 p-3 text-xs" data-testid="parts-panel">
      {!s.tesseract && (
        <p role="alert" className="mb-2 text-kin-300">
          Tesseract 5, the free program that reads the text in pictures, is not on this computer. Close the app and start it again with
          RUN_MANGAVERSE.ps1: it offers to install it.
        </p>
      )}
      <ul className="space-y-2">
        {parts.map((p) => (
          <li key={p.id} data-testid={`part-${p.id}`} data-installed={p.installed}>
            <div className="flex items-center justify-between gap-3">
              <span className="font-medium text-ink-200">{p.title}</span>
              <span className={p.installed && !p.problem ? "text-green-400" : "text-kin-300"}>
                {p.installed ? (p.problem ? "Installed, but not working" : "Installed") : `Not installed (about ${mb(p.download_bytes)})`}
              </span>
            </div>
            <p className="text-ink-400">{p.what}</p>
            {!p.installed && <p className="text-ink-500">From {p.source}. Licence: {p.licence}</p>}
            {p.problem && <p className="text-kin-300">{p.problem}</p>}
            {job.errors[p.id] && !running && <p role="alert" className="text-red-300">{job.errors[p.id]}</p>}
          </li>
        ))}
      </ul>
      {running && (
        <div className="mt-3" role="status">
          <div className="h-1.5 w-full overflow-hidden rounded-full bg-ink-700">
            <div className="h-full bg-shu-500" style={{ width: `${Math.min(100, (100 * job.bytes_done) / Math.max(1, job.bytes_total))}%` }} />
          </div>
          <p className="mt-1 text-ink-400">{job.message} · {mb(job.bytes_done)} of about {mb(job.bytes_total)}</p>
        </div>
      )}
      {job.errors[""] && !running && <p role="alert" className="mt-2 text-red-300">{job.errors[""]}</p>}
      {job.state === "stopped" && missing.length > 0 && <p className="mt-2 text-ink-400">{job.message}</p>}
      {failed && <p role="alert" className="mt-2 text-red-300">{failed}</p>}
      {running ? (
        <button className="mv-btn mv-btn-ghost mt-2" disabled={busy} onClick={() => void act(cancelParts)}>Stop</button>
      ) : missing.length > 0 && (
        <button className="mv-btn mv-btn-primary mt-3" disabled={busy} data-testid="parts-install"
          onClick={() => void act(() => installParts(missing.map((p) => p.id)))}>
          {job.state === "error" || job.state === "stopped" ? "Go on" : "Get the missing parts"} (about {mb(missing.reduce((n, p) => n + p.download_bytes, 0))})
        </button>
      )}
    </div>
  );
}
