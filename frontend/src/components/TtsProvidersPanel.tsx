// Every voice engine the app knows about, labelled honestly: cost, where it
// runs, licence, which controls are real, and why it is unavailable.
import { useEffect, useState } from "react";
import { listTtsProviders, type TtsProviderInfo } from "../services/apiClient";

const COST_STYLE: Record<string, string> = {
  "free-offline": "border-green-500/40 text-green-300",
  "free-browser": "border-sky-500/40 text-sky-300",
  "limited-free": "border-kin-500/40 text-kin-300",
  paid: "border-red-500/40 text-red-300",
};

export default function TtsProvidersPanel() {
  const [providers, setProviders] = useState<TtsProviderInfo[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    listTtsProviders()
      .then(setProviders)
      .catch((e) => setError(String(e)));
  }, []);

  if (error) return <p className="text-xs text-red-300">Could not load voice engines: {error}</p>;
  if (!providers) return <p className="text-xs text-ink-400">Loading voice engines…</p>;

  return (
    <ul className="space-y-3">
      {providers.map((p) => (
        <li key={p.id} className="rounded-lg border border-ink-700/60 bg-ink-900/40 p-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-sm font-semibold text-ink-100">{p.name ?? p.id}</span>
            <div className="flex flex-wrap items-center gap-2">
              {p.cost && (
                <span className={`rounded-full border px-2 py-0.5 text-[11px] ${COST_STYLE[p.cost] ?? ""}`}>
                  {p.cost_label ?? p.cost}
                </span>
              )}
              <span className={`text-[11px] ${p.available ? "text-green-400" : "text-ink-400"}`}>
                {p.available ? "Available" : "Not available"}
              </span>
            </div>
          </div>
          <div className="mt-1 text-[11px] text-ink-400">
            {p.runs_on === "server" ? "Generated on this computer" : "Spoken by the listening device"}
            {p.license ? ` · Licence: ${p.license}` : ""}
            {p.voices && p.voices.length > 0 ? ` · ${p.voices.length} voices` : ""}
          </div>
          {p.controls && (
            <div className="mt-1 text-[11px] text-ink-500">
              Controls: speed {p.controls.speed ? "✓" : "✗"} · pitch {p.controls.pitch ? "✓" : "✗"} · volume{" "}
              {p.controls.volume ? "✓" : "✗"}
            </div>
          )}
          {(p.notes ?? []).map((n) => (
            <p key={n} className="mt-1 text-[11px] text-ink-400">{n}</p>
          ))}
          {!p.available &&
            (p.reasons ?? []).map((r) => (
              <p key={r} className="mt-1 text-[11px] text-kin-300/90">{r}</p>
            ))}
        </li>
      ))}
      <li className="text-[11px] text-ink-500">
        No paid voice service is used. If a chosen engine stops working, narration falls back to this
        device's free voices and tells you. Details: docs/TTS_PROVIDERS.md.
      </li>
    </ul>
  );
}
