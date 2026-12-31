// Settings → Devices: optional LAN access for phones/tablets (host only).
import { useCallback, useEffect, useState } from "react";
import LanHelp from "./LanHelp";
import { lanState, phoneUrl } from "../lib/lanHelp";
import { lanEnable, lanNewPin, lanRevoke, lanRevokeAll, lanStatus, type LanStatus } from "../services/v2Api";

const port = typeof window !== "undefined" ? window.location.port || "5173" : "5173";

export default function DevicesPanel() {
  const [st, setSt] = useState<LanStatus | null>(null);
  const [pin, setPin] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      setSt(await lanStatus(port));
      setError(null);
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    }
  }, []);
  useEffect(() => void load(), [load]);

  const run = async (fn: () => Promise<LanStatus>) => {
    setBusy(true);
    try {
      const next = await fn();
      setSt((was) => ({ ...next, listening: was?.enabled === next.enabled ? was.listening : null }));
      if (next.enabled) void lanStatus(port).then((s) => setSt((was) => (was ? { ...was, listening: s.listening, addresses: s.addresses } : was))).catch(() => undefined);
      if (next.pin) setPin(next.pin);
      setError(null);
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e));
    } finally {
      setBusy(false);
    }
  };

  if (error && !st) return <div className="space-y-3"><p className="text-xs text-red-300">Device settings unavailable: {error}</p><LanHelp url={null} port={port} /></div>;
  if (!st) return <p className="text-xs text-ink-400">Loading…</p>;

  const state = lanState(st);
  return (
    <div className="space-y-3 text-sm">
      <label className="flex min-h-11 items-center gap-3">
        <input
          type="checkbox"
          checked={st.enabled}
          disabled={busy}
          onChange={(e) => {
            if (!e.target.checked) setPin(null);
            void run(() => lanEnable(e.target.checked));
          }}
        />
        <span>Allow phones and tablets on my Wi-Fi (pairing PIN required)</span>
      </label>
      <p className="text-[11px] text-ink-400">
        Off by default. Only this web app is shared on your local network; the backend stays private to
        this computer. Keys, consent and backups can only be changed here. After switching on, restart
        the launcher so it listens on your network.
      </p>

      {st.enabled && (
        <>
          <div className="rounded-lg border border-ink-700/60 bg-ink-900/40 p-3">
            {state === "restart" && (
              <p className="mv-note mv-note-warn mb-3" data-testid="lan-restart">
                LAN mode is not running yet, so a phone would get “connection refused”. Close MangaVerse and start it again.
              </p>
            )}
            <div className="text-xs text-ink-400">{state === "restart" ? "After the restart, open on the phone:" : "Open on the phone:"}</div>
            {st.addresses.length > 0 ? (
              st.addresses.map((a, i) => (
                <div key={a} className={`break-all font-mono ${state === "restart" ? "text-ink-400" : "text-green-300"}`}>
                  {phoneUrl(a, port)}
                  {i > 0 && <span className="font-sans text-[11px] text-ink-500"> only if the first one does not work</span>}
                </div>
              ))
            ) : (
              <div className="text-kin-300 text-xs">No private network address found. Is this computer on Wi-Fi?</div>
            )}
            <div className="mt-2 text-xs text-ink-400">Pairing PIN:</div>
            {pin ? (
              <div className="font-mono text-2xl tracking-widest text-kin-300">{pin}</div>
            ) : (
              <div className="text-[11px] text-ink-500">
                For safety the PIN is stored only as a hash and shown once. Generate a new one to pair a device.
              </div>
            )}
            <button
              disabled={busy}
              onClick={() => void run(lanNewPin)}
              className="mt-2 min-h-11 rounded border border-kin-400/40 px-3 py-1.5 text-xs text-kin-200 hover:bg-kin-900/30 disabled:opacity-50"
            >
              Generate new PIN
            </button>
          </div>

          <div>
            <div className="mb-1 text-xs text-ink-400">Paired devices ({st.devices.length})</div>
            {st.devices.length === 0 && <p className="text-[11px] text-ink-500">None yet.</p>}
            <ul className="space-y-1">
              {st.devices.map((d) => (
                <li key={d.id} className="flex items-center justify-between gap-2 rounded bg-ink-800/50 px-2 py-1.5">
                  <span className="text-xs">
                    {d.name} <span className="text-ink-500">· {d.address ?? "?"}</span>
                    {d.last_seen_at && <span className="text-ink-500"> · last seen {new Date(d.last_seen_at).toLocaleString()}</span>}
                  </span>
                  <button
                    disabled={busy}
                    onClick={() => void run(() => lanRevoke(d.id))}
                    className="min-h-9 rounded px-2 text-xs text-red-300 hover:bg-red-900/30"
                  >
                    Remove
                  </button>
                </li>
              ))}
            </ul>
            {st.devices.length > 1 && (
              <button
                disabled={busy}
                onClick={() => void run(lanRevokeAll)}
                className="mt-2 min-h-9 rounded px-2 text-xs text-red-300 hover:bg-red-900/30"
              >
                Remove all devices
              </button>
            )}
          </div>
        </>
      )}
      {error && <p className="text-xs text-red-300">{error}</p>}
      <LanHelp url={st.enabled && st.addresses[0] ? phoneUrl(st.addresses[0], port) : null} port={port} />
    </div>
  );
}
