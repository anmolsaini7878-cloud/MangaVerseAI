// Settings → Browser extension: create / replace / remove the pairing code the
// MangaVerse capture extension uses. The code is shown once and only its hash
// is stored by the backend.
import { useCallback, useEffect, useState } from "react";
import { absoluteApiUrl } from "../services/apiClient";

interface PairingStatus {
  paired: boolean;
  created_at: string | null;
  extension_bound: boolean;
}

export default function ExtensionPairingPanel() {
  const [status, setStatus] = useState<PairingStatus | null>(null);
  const [token, setToken] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  const load = useCallback(async () => {
    try {
      const r = await fetch(absoluteApiUrl("/api/capture/pairing"));
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setStatus(await r.json());
    } catch (e) {
      setError(`Could not read the pairing state: ${e instanceof Error ? e.message : String(e)}`);
    }
  }, []);
  useEffect(() => void load(), [load]);

  const create = async () => {
    setError(null);
    setCopied(false);
    try {
      const r = await fetch(absoluteApiUrl("/api/capture/pairing"), { method: "POST" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      setToken((await r.json()).token);
      void load();
    } catch (e) {
      setError(`Could not create a pairing code (${e instanceof Error ? e.message : String(e)}).`);
    }
  };
  const remove = async () => {
    setError(null);
    setToken(null);
    try {
      const r = await fetch(absoluteApiUrl("/api/capture/pairing"), { method: "DELETE" });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      void load();
    } catch (e) { // the extension could still send pages: never silent
      setError(`The pairing was NOT removed (${e instanceof Error ? e.message : String(e)}). Try again.`);
    }
  };
  const copy = async () => {
    if (!token) return;
    try {
      await navigator.clipboard.writeText(token);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="space-y-3 text-sm text-ink-300" data-testid="extension-pairing">
      <p>
        The MangaVerse browser extension (folder <code>extension/</code> in the app folder; load it in Chrome via
        chrome://extensions → Developer mode → Load unpacked) captures the page images of a chapter you are reading and sends
        them only to this app. It reads no passwords, cookies or browsing data, and captures only images the page already shows
        you.
      </p>
      <p data-testid="pairing-state">
        {status === null
          ? "Checking…"
          : status.paired
            ? `Paired${status.extension_bound ? " with an extension" : " (code created, extension not connected yet)"}${status.created_at ? ` · code created ${status.created_at.replace("T", " ").replace("Z", " UTC")}` : ""}.`
            : "Not paired."}
      </p>
      {token && (
        <div className="rounded border border-emerald-500/40 bg-emerald-900/20 p-3">
          <p className="mb-1 text-emerald-200">Pairing code — paste it into the extension now. It is shown only once.</p>
          <div className="flex flex-wrap items-center gap-2">
            <code className="break-all rounded bg-black/40 px-2 py-1 text-emerald-100" data-testid="pairing-token">{token}</code>
            <button onClick={() => void copy()} className="min-h-9 rounded border border-emerald-500/60 px-3">{copied ? "Copied" : "Copy"}</button>
          </div>
        </div>
      )}
      {error && <p role="alert" className="text-red-300">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button onClick={() => void create()} data-testid="pairing-create" className="min-h-9 rounded bg-shu-600 px-3 text-white">
          {status?.paired ? "Replace pairing code" : "Create pairing code"}
        </button>
        {status?.paired && (
          <button onClick={() => void remove()} data-testid="pairing-remove" className="min-h-9 rounded border border-red-500/60 px-3 text-red-200">
            Unpair extension
          </button>
        )}
      </div>
    </div>
  );
}
