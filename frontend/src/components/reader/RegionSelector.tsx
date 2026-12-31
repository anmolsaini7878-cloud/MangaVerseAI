// Drag a rectangle over a page image (mouse, pen or touch) and get a
// normalized region. Only active while "Select" mode is on, so it never
// interferes with normal reading or swiping.
import { useRef, useState, type PointerEvent as RPointerEvent } from "react";
import { toRegion } from "../../lib/readerNav";
import type { Region } from "../../services/v2Api";

export default function RegionSelector({ onSelect }: { onSelect: (r: Region) => void }) {
  const boxRef = useRef<HTMLDivElement>(null);
  const [start, setStart] = useState<{ x: number; y: number } | null>(null);
  const [cur, setCur] = useState<{ x: number; y: number } | null>(null);

  const box = () => {
    const b = boxRef.current?.getBoundingClientRect();
    return b ? { left: b.left, top: b.top, width: b.width, height: b.height } : null;
  };
  const down = (e: RPointerEvent) => {
    e.preventDefault();
    (e.target as HTMLElement).setPointerCapture?.(e.pointerId);
    setStart({ x: e.clientX, y: e.clientY });
    setCur({ x: e.clientX, y: e.clientY });
  };
  const move = (e: RPointerEvent) => {
    if (start) setCur({ x: e.clientX, y: e.clientY });
  };
  const up = (e: RPointerEvent) => {
    const b = box();
    if (start && b) {
      const r = toRegion(start, { x: e.clientX, y: e.clientY }, b);
      if (r) onSelect(r);
    }
    setStart(null);
    setCur(null);
  };

  const b = box();
  const live = start && cur && b ? toRegion(start, cur, b) : null;
  return (
    <div
      ref={boxRef}
      className="absolute inset-0 z-10 cursor-crosshair touch-none bg-shu-500/5 outline outline-2 outline-dashed outline-shu-400/60"
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={() => { setStart(null); setCur(null); }}
      role="application"
      aria-label="Drag to select a region of the page"
    >
      {live && (
        <div
          className="pointer-events-none absolute border-2 border-shu-400 bg-shu-400/20"
          style={{ left: `${live.x * 100}%`, top: `${live.y * 100}%`, width: `${live.w * 100}%`, height: `${live.h * 100}%` }}
        />
      )}
    </div>
  );
}
