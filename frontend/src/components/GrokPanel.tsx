// Settings → AI Provider → xAI Grok (optional). Gemini stays primary; Grok is
// never used automatically. Nothing is sent to xAI unless the owner saves a
// key, switches Grok on and clicks "Test Grok".
import { useCallback, useEffect, useState } from "react";
import { absoluteApiUrl } from "../services/apiClient";

interface GrokStatus {
  enabled: boolean;
  api_key_set: boolean;
  model: string;
  verified: boolean;
  last_test: { tested_at: string; verified: boolean; error: string | null; detail: string | null; model: string } | null;
  notes: string[];
}

/** Throws when the server did not save it (30 Dec: "Key removed" was shown for a key that was still there). */
const put = async (key: string, value: unknown) => {
  const r = await fetch(absoluteApiUrl(`/api/settings/${key}`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ key, value }),
  });
  if (!r.ok) throw new Error(`not saved (HTTP ${r.status})`);
};

export default function GrokPanel() {
  const [st, setSt] = useState<GrokStatus | null>(null);
  const [keyInput, setKeyInput] = useState("");
  const [model, setModel] = useState("");
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string | null>(null);

  const load = useCallback(async () => {
    const r = await fetch(absoluteApiUrl("/api/grok/status"));
    if (r.ok) {
      const s: GrokStatus = await r.json();
      setSt(s);
      setModel(s.model);
    }
  }, []);
  useEffect(() => void load(), [load]);

  const act = async (fn: () => Promise<string | null>) => {
    setBusy(true);
    setMsg(null);
    try {
      setMsg(await fn());
    } catch (e) {
      setMsg(`Failed: ${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
      void load();
    }
  };

  if (!st) return <p className="text-xs text-ink-500">Loading Grok status…</p>;
  return (
    <div className="space-y-3 text-sm text-ink-300" data-testid="grok-panel">
      <p className="text-xs text-ink-400">
        Optional. Gemini stays the primary provider and Grok is never used automatically (no fallback). Nothing is sent to
        xAI unless you save your own key, switch Grok on and press “Test Grok”.
      </p>
      <p className="rounded border border-kin-500/40 bg-kin-900/20 p-2 text-xs text-kin-200">
        The xAI API may charge for usage. MangaVerse allows free tiers only: use Grok only if your xAI account has free
        credits. MangaVerse cannot check your billing.
      </p>
      <p data-testid="grok-state">
        Key: {st.api_key_set ? "saved" : "not set"} · Grok: {st.enabled ? "on" : "off"} · Model: {st.model} ·{" "}
        {st.verified ? "verified" : st.last_test?.error ? `last test failed (${st.last_test.error})` : "not tested"}
      </p>
      <div className="flex flex-wrap items-end gap-2">
        <label className="flex-1 min-w-[220px] text-xs">
          Grok API key (stored only in the backend, encrypted)
          <input type="password" autoComplete="off" value={keyInput} onChange={(e) => setKeyInput(e.target.value)}
            placeholder={st.api_key_set ? "•••••• saved — type to replace" : "xai-…"}
            className="mt-1 w-full rounded border border-ink-600 bg-ink-800 px-2 py-1" />
        </label>
        <button disabled={busy || !keyInput.trim()} className="min-h-9 rounded bg-shu-600 px-3 text-white disabled:opacity-50"
          onClick={() => void act(async () => { await put("grok_api_key", keyInput.trim()); setKeyInput(""); return "Key saved."; })}>
          Save key
        </button>
        {st.api_key_set && (
          <button disabled={busy} className="min-h-9 rounded border border-red-500/60 px-3 text-red-200"
            onClick={() => void act(async () => { await put("grok_api_key", ""); await put("grok_enabled", false); return "Key removed; Grok switched off."; })}>
            Remove key
          </button>
        )}
      </div>
      <div className="flex flex-wrap items-end gap-2">
        <label className="text-xs">
          Model
          <input value={model} onChange={(e) => setModel(e.target.value)} className="mt-1 block rounded border border-ink-600 bg-ink-800 px-2 py-1" />
        </label>
        <button disabled={busy || !model.trim() || model.trim() === st.model} className="min-h-9 rounded border border-ink-600 px-3 disabled:opacity-50"
          onClick={() => void act(async () => { await put("grok_model", model.trim()); return "Model saved (test it again)."; })}>
          Save model
        </button>
        <label className="flex items-center gap-2">
          <input type="checkbox" checked={st.enabled} disabled={busy || !st.api_key_set} data-testid="grok-enabled"
            onChange={(e) => void act(async () => { await put("grok_enabled", e.target.checked); return null; })} />
          Grok on
        </label>
        <button disabled={busy || !st.api_key_set || !st.enabled} data-testid="grok-test"
          className="min-h-9 rounded bg-emerald-700 px-3 text-white disabled:opacity-50"
          title="Sends one tiny text request to api.x.ai"
          onClick={() => void act(async () => {
            const r = await fetch(absoluteApiUrl("/api/grok/verify"), { method: "POST" });
            const b = await r.json();
            if (!r.ok) return b?.detail?.message ?? `HTTP ${r.status}`;
            return b.verified ? `Grok answered (${b.model}). Verified.` : `Grok test failed: ${b.error} — ${b.detail ?? ""}`;
          })}>
          Test Grok (one small request)
        </button>
      </div>
      {msg && <p role="status" className="text-xs text-ink-200">{msg}</p>}
    </div>
  );
}
