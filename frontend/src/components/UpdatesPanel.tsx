// A newer version: looked for, fetched and prepared only after a press of the
// button; the launcher puts it in place at the next start (backend/updater.py).
import { useCallback, useEffect, useState } from "react";
import { Link } from "../router";
import { doUpdate, getUpdates, type UpdateStatus } from "../services/apiClient";

const mb = (n: number) => `${Math.max(1, Math.round(n / 1e6))} MB`;
const RESTART = "Close the app's window (Ctrl+C) and start it again with START_MANGAVERSE.cmd.";

/** On Home: one line, and only when something is there (a phone never sees it). */
export function UpdateHint() {
  const [s, setS] = useState<UpdateStatus | null>(null);
  useEffect(() => { void getUpdates().then(setS).catch(() => undefined); }, []);
  if (!s || (!s.newer && !s.ready)) return null;
  return (
    <p role="status" className="mv-note" data-testid="update-hint">
      {s.ready ? `Version ${s.ready} is ready. ${RESTART}` : `Version ${s.newer?.version} of MangaVerse AI is available.`}{" "}
      <Link to="/settings" className="underline">Settings → Updates</Link>
    </p>
  );
}

export function UpdatesPanel() {
  const [s, setS] = useState<UpdateStatus | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try { setS(await getUpdates()); } catch (e) { setFailed(e instanceof Error ? e.message : String(e)); }
  }, []);
  useEffect(() => { void load(); }, [load]);
  const running = s?.job.state === "running";
  useEffect(() => {
    if (!running) return;
    const t = setInterval(() => void load(), 1000);
    return () => clearInterval(t);
  }, [running, load]);

  const act = (what: Parameters<typeof doUpdate>[0]) => async () => {
    setBusy(true);
    setFailed(null);
    try { setS(await doUpdate(what)); } catch (e) { setFailed(e instanceof Error ? e.message : String(e)); } finally { setBusy(false); }
  };

  if (!s) return failed ? <p role="alert" className="text-xs text-red-300">{failed}</p> : null;
  const { newer, last, job } = s;
  return (
    <div className="space-y-2 text-xs text-ink-300" data-testid="updates-panel">
      <p>Installed: version <b data-testid="update-version">{s.version}</b>
        {s.looked_at && !newer && !s.look_error && <span className="text-green-400"> · the newest one (looked {new Date(s.looked_at * 1000).toLocaleString()})</span>}
      </p>
      {last?.what === "went back" && <p role="status" className="text-kin-300">Version {last.from} was taken back to {last.to}: {last.why}. Your library was not changed.</p>}
      {last?.what === "not updated" && <p role="alert" className="text-kin-300">The last update was not put in place: {last.why}</p>}
      {s.look_error && <p role="alert" className="text-kin-300" data-testid="update-error">{s.look_error}</p>}
      {newer && (
        <div className="rounded border border-ink-700 bg-ink-800/40 p-3" data-testid="update-newer">
          <p className="font-medium text-ink-200">Version {newer.version} is available{newer.size ? ` (${mb(newer.size)})` : ""}</p>
          {newer.backup_advised && <p className="text-kin-300">Make a complete backup first (Storage and Data): this version changes how data is saved.</p>}
          <pre className="my-2 max-h-52 overflow-auto whitespace-pre-wrap font-sans text-ink-400" tabIndex={0}>{newer.notes}</pre>
          {newer.page && <a className="underline" href={newer.page} target="_blank" rel="noreferrer">Its page on GitHub</a>}
          {s.clone ? <p className="mt-2">This copy is a Git clone. Close the app, run <code>git pull --ff-only</code> in its folder and start it again.</p>
            : !newer.installable && <p className="mt-2 text-kin-300">{newer.why_not}</p>}
        </div>
      )}
      {running && <p role="status">{mb(job.bytes_done)} of {mb(job.bytes_total)}</p>}
      {job.state === "error" && <p role="alert" className="text-red-300">{job.error}</p>}
      {failed && <p role="alert" className="text-red-300">{failed}</p>}
      {s.ready && <p role="status" className="text-green-400" data-testid="update-ready">Version {s.ready} is fetched and checked. {RESTART} Your library, settings and key stay as they are.</p>}
      {s.going_back && <p role="status" className="text-kin-300">The version before comes back at the next start. {RESTART}</p>}
      <div className="flex flex-wrap gap-2">
        {running ? <button className="mv-btn mv-btn-ghost" disabled={busy} onClick={() => void act("cancel")()}>Stop</button> : <>
          <button className="mv-btn mv-btn-ghost" disabled={busy} data-testid="update-check" onClick={() => void act("check")()}>{busy ? "Please wait…" : "Look for updates"}</button>
          {newer?.installable && !s.clone && !s.ready && <button className="mv-btn mv-btn-primary" disabled={busy} data-testid="update-fetch" onClick={() => void act("fetch")()}>Get version {newer.version}</button>}
          {(s.ready || s.going_back) && <button className="mv-btn mv-btn-ghost" disabled={busy} onClick={() => void act("cancel")()}>Do not change at the next start</button>}
          {s.can_go_back_to && !s.going_back && !s.ready && <button className="mv-btn mv-btn-ghost" disabled={busy} data-testid="update-back" onClick={() => void act("back")()}>Go back to version {s.can_go_back_to}</button>}
        </>}
      </div>
      <label className="flex items-center gap-2">
        <input type="checkbox" checked={s.daily} disabled={busy} onChange={() => void act(s.daily ? "daily-off" : "daily-on")()} />
        Look once a day while the app is used (asks github.com; nothing about you or your library is sent)
      </label>
      {s.can_go_back_to && <p className="text-ink-500">The program files from before and a copy of your places, notes and settings are in {s.copies}</p>}
    </div>
  );
}
