// Shown on a phone/tablet that is not paired yet. On the host computer this
// renders the app immediately (whoami reports local=true).
import { useEffect, useState, type ReactNode } from "react";
import { lanPair, lanWhoami } from "../services/v2Api";
import { BrandMark, PanelLoader, Wordmark } from "./ui/Brand";

type Gate = "checking" | "ok" | "pair" | "disabled";

export default function LanGate({ children }: { children: ReactNode }) {
  const [gate, setGate] = useState<Gate>("checking");
  const [pin, setPin] = useState("");
  const [name, setName] = useState(() => (/iphone|ipad/i.test(navigator.userAgent) ? "iPhone" : /android/i.test(navigator.userAgent) ? "Android" : "Device"));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    lanWhoami()
      .then((w) => setGate(w.paired ? "ok" : w.lan_enabled ? "pair" : "disabled"))
      // If the check itself fails (backend offline), let the app show its own
      // offline handling rather than blocking it here.
      .catch(() => setGate("ok"));
  }, []);

  if (gate === "ok") return <>{children}</>;
  if (gate === "checking") return <PanelLoader label="Opening MangaVerse…" className="min-h-screen" />;

  return (
    <div className="flex min-h-screen items-center justify-center p-4 text-white">
      <div className="mv-dialog max-w-sm">
        <h1 className="flex items-center gap-3"><BrandMark className="h-10 w-10" /><Wordmark className="text-2xl" /></h1>
        {gate === "disabled" ? (
          <p className="mt-2 text-sm text-ink-300">
            Access from other devices is turned off on the host computer. Turn it on in Settings → Devices on
            that computer.
          </p>
        ) : (
          <form
            className="mt-3 space-y-3"
            onSubmit={(e) => {
              e.preventDefault();
              setBusy(true);
              setError(null);
              lanPair(pin.trim(), name.trim() || "Device")
                .then(() => setGate("ok"))
                .catch((err) => setError(err instanceof Error ? err.message : String(err)))
                .finally(() => setBusy(false));
            }}
          >
            <p className="text-sm text-ink-300">
              Enter the 8-digit PIN shown on the host computer (Settings → Devices). No PIN there? Press “Generate new PIN” on that computer.
            </p>
            <input
              inputMode="numeric"
              autoComplete="one-time-code"
              pattern="[0-9]{8}"
              maxLength={8}
              value={pin}
              onChange={(e) => setPin(e.target.value.replace(/\D/g, ""))}
              className="mv-input w-full text-center font-mono text-2xl tracking-widest"
              aria-label="Pairing PIN"
            />
            <input
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={40}
              className="mv-input w-full"
              aria-label="Device name"
            />
            <button
              type="submit"
              disabled={busy || pin.length !== 8}
              className="mv-btn mv-btn-primary w-full"
            >
              {busy ? "Pairing…" : "Pair this device"}
            </button>
            {error && <p className="text-sm text-red-300">{error}</p>}
          </form>
        )}
      </div>
    </div>
  );
}
