// The MangaVerse mark: three manga panels that together form an M, stamped like
// a red seal. Drawn here (and in public/favicon.svg), no image file needed.
export function BrandMark({ className = "h-8 w-8" }: { className?: string }) {
  return (
    <svg viewBox="0 0 48 48" className={`shrink-0 ${className}`} aria-hidden="true" focusable="false">
      <rect width="48" height="48" rx="9" fill="var(--color-shu-600)" />
      <path d="M9 38V10l9.5 11.5V38zM39 38V10l-9.5 11.5V38zM21 24.5l3 3.6 3-3.6V38h-6z" fill="var(--color-white)" />
    </svg>
  );
}

export function Wordmark({ className = "text-xl" }: { className?: string }) {
  return (
    <span className={`mv-display whitespace-nowrap text-white ${className}`}>
      MangaVerse<span className="text-shu-400">AI</span>
    </span>
  );
}

/** Three panels filling one after another: the app's own loading sign. */
export function PanelLoader({ label, className = "" }: { label?: string; className?: string }) {
  const panel = (d: string, delay: number, fill: string) => (
    <path d={d} fill={fill} style={{ animation: `mv-panel-in 1.8s var(--ease-ink) ${delay}ms infinite both` }} />
  );
  return (
    <div className={`mv-loader flex flex-col items-center justify-center gap-4 text-ink-400 ${className}`} role="status">
      <svg viewBox="0 0 60 72" className="h-16 w-14" aria-hidden="true">
        <path d="M2 2h56v68H2z" fill="none" stroke="currentColor" strokeOpacity=".3" />
        {panel("M6 6h48v18L6 31z", 0, "var(--color-ink-300)")}
        {panel("M6 36l22-3.2V66H6z", 220, "var(--color-shu-500)")}
        {panel("M33 32l21-3v37H33z", 440, "var(--color-ink-500)")}
      </svg>
      {label && <span className="text-sm">{label}</span>}
    </div>
  );
}

/** Bars that move while a voice is speaking. Decoration only: the status text says the same. */
export function VoiceWave({ on, className = "" }: { on: boolean; className?: string }) {
  return <span className={`mv-wave ${className}`} data-on={on ? "1" : "0"} aria-hidden="true"><i /><i /><i /><i /><i /></span>;
}
