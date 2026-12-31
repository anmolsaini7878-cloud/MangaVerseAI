// Video-player style controls for the fullscreen reader: a top bar (exit,
// title, page x / y, lock) and a bottom bar (progress, prev / play / next,
// narration language, layout, zoom). Shown on tap / mouse move / key, hidden
// after inactivity by the Reader. While locked only the lock badge and the
// hold-to-unlock button are shown.
import { VoiceBufferNote } from "../VoiceBufferNote";
import { useEffect, useRef, useState, type ReactNode } from "react";
import type { ReaderMode } from "../../lib/readerNav";
import { UNLOCK_HOLD_MS } from "../../lib/readerControls";
import { Icon } from "../ui/Icon";
import { VoiceWave } from "../ui/Brand";
import { SleepTimerControl } from "../SleepTimerControl";
import type { useSleepTimer } from "../../hooks/useSleepTimer";
import { APP_LANGUAGES, LANGUAGE_INFO, type AppLanguage } from "../../lib/languages";

export interface FullscreenControlsProps {
  visible: boolean;
  locked: boolean;
  title: string;
  page: number;
  lastShown: number;
  total: number;
  direction: "ltr" | "rtl";
  mode: ReaderMode;
  zoom: number;
  narrating: boolean;
  narrationState: string;
  narrationNote: string | null;
  /** Narration stopped at a page it could not read: go on after it. */
  onContinuePast?: (() => void) | null;
  /** Read this page's own recognised text instead (only on the listener's click). */
  onReadOwnText?: (() => void) | null;
  sleepTimer: ReturnType<typeof useSleepTimer>;
  lang: AppLanguage;
  onExit: () => void;
  onLock: () => void;
  onUnlock: () => void;
  onPrev: () => void;
  onNext: () => void;
  onSeek: (page: number) => void;
  onPlayPause: () => void;
  onStop: () => void;
  onLang: (l: AppLanguage) => void;
  onMode: (m: ReaderMode) => void;
  onZoom: (z: number) => void;
  /** Pointer / focus inside the bars: the Reader does not auto-hide meanwhile. */
  onPointerInside: (inside: boolean) => void;
  barsRef: React.RefObject<HTMLDivElement | null>;
}

const bar = "pointer-events-auto flex flex-wrap items-center gap-2 bg-ink-950/88 px-3 py-2 text-white";
const ctl = "inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-lg px-3 text-sm hover:bg-white/12 disabled:opacity-40";

export default function FullscreenControls(p: FullscreenControlsProps) {
  const showBars = p.visible && !p.locked;
  const playing = p.narrating && (p.narrationState === "playing" || p.narrationState === "loading");
  return (
    <div ref={p.barsRef} className="pointer-events-none absolute inset-0 z-40 flex flex-col justify-between" data-testid="fs-controls">
      {showBars ? (
        <div className={`${bar} justify-between`} onPointerEnter={() => p.onPointerInside(true)} onPointerLeave={() => p.onPointerInside(false)}>
          <div className="flex min-w-0 items-center gap-2">
            <button className={ctl} onClick={p.onExit} aria-label="Exit fullscreen" title="Exit fullscreen (F or Esc)"><Icon name="close" /></button>
            <span className="mv-display truncate text-lg">{p.title}</span>
          </div>
          <span className="text-sm tabular-nums" data-testid="fs-page">
            Page {p.page}{p.lastShown !== p.page ? `–${p.lastShown}` : ""} / {p.total}
          </span>
          <button className={ctl} onClick={p.onLock} aria-label="Lock the reader" title="Lock: touches do nothing until you unlock (L)" data-testid="fs-lock"><Icon name="lock" className="h-4.5 w-4.5" /> Lock</button>
        </div>
      ) : <div />}

      {p.locked && <LockLayer visible={p.visible} onUnlock={p.onUnlock} />}

      {showBars ? (
        <div className={`${bar} flex-col items-stretch`} onPointerEnter={() => p.onPointerInside(true)} onPointerLeave={() => p.onPointerInside(false)}>
          <input
            type="range" min={1} max={Math.max(1, p.total)} value={p.page}
            onChange={(e) => p.onSeek(Number(e.target.value))}
            aria-label="Page" className="w-full accent-shu-500" dir={p.direction}
            data-testid="fs-progress"
          />
          {p.narrationNote && <p className="text-xs text-kin-200" role="status" data-testid="fs-narration-note">{p.narrationNote}</p>}
          <VoiceBufferNote on={p.narrating} />
          {p.onReadOwnText && <button onClick={p.onReadOwnText} data-testid="fs-own-text" className="min-h-9 rounded border border-kin-400/60 px-3 text-xs text-kin-100">Read the page's own text</button>}
          {p.onContinuePast && <button onClick={p.onContinuePast} data-testid="fs-continue-past" className="min-h-9 rounded border border-kin-400/60 px-3 text-xs text-kin-100">Continue from the next page</button>}
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-1" dir={p.direction}>
              <button className={ctl} onClick={p.onPrev} disabled={p.page <= 1} aria-label="Previous page" data-testid="fs-prev">{p.direction === "rtl" ? "▶" : "◀"}</button>
              <button className={`${ctl} bg-shu-600 hover:bg-shu-500`} onClick={p.onPlayPause} aria-label={playing ? "Pause narration" : "Play narration"} data-testid="fs-play">
                {playing ? <>⏸ <VoiceWave on={p.narrationState === "playing"} className="text-white" /></> : "▶ Narrate"}
              </button>
              <button className={ctl} onClick={p.onStop} disabled={!p.narrating} aria-label="Stop narration" data-testid="fs-stop">⏹</button>
              <button className={ctl} onClick={p.onNext} disabled={p.lastShown >= p.total} aria-label="Next page" data-testid="fs-next">{p.direction === "rtl" ? "◀" : "▶"}</button>
            </div>
            <div className="flex flex-wrap items-center gap-1">
              <SleepTimerControl timer={p.sleepTimer} id="reader-sleep" />
              <select
                value={p.lang} onChange={(e) => p.onLang(e.target.value as AppLanguage)}
                aria-label="Narration language" className="mv-input px-2 text-sm" data-testid="fs-lang"
              >
                {APP_LANGUAGES.map((l) => <option key={l} value={l}>{LANGUAGE_INFO[l].english}</option>)}
              </select>
              <Seg active={p.mode === "single"} onClick={() => p.onMode("single")} label="Single page">1</Seg>
              <Seg active={p.mode === "double"} onClick={() => p.onMode("double")} label="Double page">2</Seg>
              <Seg active={p.mode === "vertical"} onClick={() => p.onMode("vertical")} label="Vertical scroll">∞</Seg>
              <button className={ctl} onClick={() => p.onZoom(Math.max(0.4, +(p.zoom - 0.2).toFixed(2)))} disabled={p.zoom <= 0.4} aria-label="Zoom out">−</button>
              <button className="min-h-11 w-14 text-center text-xs" onClick={() => p.onZoom(1)} title="Reset zoom">{Math.round(p.zoom * 100)}%</button>
              <button className={ctl} onClick={() => p.onZoom(Math.min(4, +(p.zoom + 0.2).toFixed(2)))} disabled={p.zoom >= 4} aria-label="Zoom in">+</button>
            </div>
          </div>
        </div>
      ) : <div />}
    </div>
  );
}

function Seg({ active, onClick, label, children }: { active: boolean; onClick: () => void; label: string; children: ReactNode }) {
  return (
    <button onClick={onClick} aria-pressed={active} aria-label={label} title={label}
      className={`min-h-11 min-w-11 rounded px-3 text-sm ${active ? "bg-shu-600" : "hover:bg-white/12"}`}>
      {children}
    </button>
  );
}

/** Covers the page while locked: every touch, click and scroll lands here
 *  and does nothing. Unlocking needs the button held for UNLOCK_HOLD_MS. */
function LockLayer({ visible, onUnlock }: { visible: boolean; onUnlock: () => void }) {
  const [held, setHeld] = useState(false);
  const timer = useRef<number | null>(null);
  const clear = () => { if (timer.current !== null) window.clearTimeout(timer.current); timer.current = null; setHeld(false); };
  useEffect(() => clear, []);
  const start = (e: React.PointerEvent) => {
    e.stopPropagation();
    setHeld(true);
    timer.current = window.setTimeout(() => { timer.current = null; setHeld(false); onUnlock(); }, UNLOCK_HOLD_MS);
  };
  return (
    <>
      <div
        className="pointer-events-auto absolute inset-0"
        style={{ touchAction: "none", overscrollBehavior: "contain" }}
        onWheel={(e) => e.stopPropagation()}
        onContextMenu={(e) => e.preventDefault()}
        data-testid="fs-lock-layer"
        aria-hidden="true"
      />
      <div className="pointer-events-auto absolute right-3 top-3 z-10 flex flex-col items-end gap-1">
        <button
          onPointerDown={start} onPointerUp={clear} onPointerLeave={clear} onPointerCancel={clear}
          onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onUnlock(); } }}
          className={`inline-flex min-h-12 items-center rounded-full px-4 text-sm text-white shadow-lg transition-all ${held ? "bg-shu-600 scale-105" : "bg-black/70"} ${visible ? "opacity-100" : "opacity-60"}`}
          aria-label="Unlock the reader: press and hold"
          title="Press and hold to unlock (or press L)"
          data-testid="fs-unlock"
        >
          {held ? "Keep holding…" : "Hold to unlock"}
        </button>
        {visible && <span className="rounded bg-black/70 px-2 py-1 text-xs text-ink-200">Locked: touches are ignored. Narration keeps playing.</span>}
      </div>
    </>
  );
}
