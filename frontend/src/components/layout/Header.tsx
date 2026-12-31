// Top bar: search, honest local/cloud status, paste and import. On computers
// the brand is in the sidebar; phones and tablets show it here.
import { useState, useCallback, useEffect, useRef } from "react";
import { Link } from "../../router";
import { Icon } from "../ui/Icon";
import { BrandMark, Wordmark } from "../ui/Brand";

export interface HeaderProps {
  backendOnline: boolean | null;
  tesseractInfo: string | null;
  onSearch: (q: string) => void;
  onImport: () => void;
  /** Reading screens: the bar scrolls away, the page's own toolbar stays. */
  reading?: boolean;
}

export function Header({ backendOnline, tesseractInfo, onSearch, onImport, reading = false }: HeaderProps) {
  const [query, setQuery] = useState("");

  const handleSearch = useCallback(
    (e: React.FormEvent) => {
      e.preventDefault();
      if (query.trim()) onSearch(query.trim());
    },
    [query, onSearch],
  );

  return (
    <header className={`${reading ? "relative" : "sticky top-0"} z-30 border-b border-[var(--mv-line)] bg-ink-950/90 backdrop-blur-md`}>
      <div className="flex min-h-16 items-center gap-2 px-3 py-2 sm:gap-3 sm:px-5">
        <Link to="/" className="flex shrink-0 items-center gap-2.5 md:hidden">
          <BrandMark className="h-8 w-8" />
          <span className="sr-only sm:not-sr-only"><Wordmark className="text-xl" /></span>
        </Link>

        <form onSubmit={handleSearch} role="search" className="relative hidden min-w-0 max-w-md flex-1 sm:block">
          <Icon name="search" className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-ink-500" />
          <input
            className="mv-input w-full pl-9 pr-14"
            placeholder="Search manga…"
            aria-label="Search manga"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          {query.trim() && (
            <button type="submit" className="absolute right-1 top-1 bottom-1 rounded px-3 text-sm font-semibold text-shu-300 hover:text-white">Go</button>
          )}
        </form>

        <div className="ml-auto flex shrink-0 items-center gap-2">
          <SystemStatus backendOnline={backendOnline} tesseractInfo={tesseractInfo} />
          <button
            onClick={() => window.dispatchEvent(new Event("mv-open-paste"))}
            title="Paste page images or text (or press Ctrl+V anywhere outside a text field)"
            data-testid="paste-button"
            className="mv-btn mv-btn-ghost px-3 sm:px-4"
          >
            <Icon name="paste" className="h-4.5 w-4.5" /> Paste
          </button>
          <button onClick={onImport} className="mv-btn mv-btn-primary px-3 sm:px-4">
            <Icon name="import" className="h-4.5 w-4.5" /> Import
          </button>
        </div>
      </div>
    </header>
  );
}

/** A dot that says whether the app's local part answers; the details open on click. */
function SystemStatus({ backendOnline, tesseractInfo }: { backendOnline: boolean | null; tesseractInfo: string | null }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => {
      if (e instanceof KeyboardEvent ? e.key === "Escape" : !box.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", away);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", away); };
  }, [open]);
  const label = backendOnline === null ? "checking…" : backendOnline ? "backend online" : "backend offline";
  const dot = backendOnline === null ? "bg-kin-400" : backendOnline ? "bg-emerald-400" : "bg-red-500";
  const row = (k: string, v: string) => (
    <div className="flex gap-3 py-1.5"><dt className="w-20 shrink-0 text-ink-500">{k}</dt><dd className="min-w-0 break-words text-ink-200">{v}</dd></div>
  );
  return (
    <div ref={box} className="relative">
      <button onClick={() => setOpen((o) => !o)} aria-expanded={open} aria-label={`System status: ${label}`} data-testid="system-status"
        data-online={backendOnline === null ? "checking" : String(backendOnline)}
        className={`flex min-h-11 items-center gap-2 rounded-lg px-2.5 text-xs font-medium hover:bg-white/5 ${backendOnline === false ? "text-red-300" : "text-ink-400"}`}>
        <span className={`h-2 w-2 rounded-full ${dot}`} aria-hidden="true" />
        <span className={backendOnline === false ? "" : "hidden lg:inline"}>{label}</span>
      </button>
      {open && (
        <div className="mv-panel absolute right-0 top-full z-40 mt-2 w-80 max-w-[calc(100vw-1.5rem)] p-4 text-xs max-sm:fixed max-sm:inset-x-3 max-sm:top-16 max-sm:w-auto">
          <p className="mb-1 text-sm font-semibold text-white">{backendOnline === false ? "The local app is not answering" : "Runs on this computer"}</p>
          {backendOnline === false && <p className="mb-1 text-red-300">Backend offline — the reader still shows pages it has loaded. It reconnects by itself.</p>}
          <dl className="divide-y divide-[var(--mv-line)]">
            {row("Storage", "local")}
            {row("OCR", tesseractInfo ?? "Tesseract unavailable")}
            {row("Voice", "browser speech, or local Mithi")}
            {row("Cloud", "Gemini AI, only with your consent")}
          </dl>
        </div>
      )}
    </div>
  );
}
