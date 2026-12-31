// How the book looks: every choice can be taken back to the book's own.
import type { ReactNode } from "react";
import { DEFAULT_LOOK, SIZE, ZOOM, type Look } from "../../lib/bookView";

function Row({ label, children }: { label: string; children: ReactNode }) {
  return <div><span className="mb-1 block text-xs text-ink-400">{label}</span>{children}</div>;
}
function Pick<K extends keyof Look>({ k, look, set, options }: { k: K; look: Look; set: (l: Partial<Look>) => void; options: [Look[K], string][] }) {
  return (
    <div className="mv-seg" data-testid={`look-${k}`}>
      {options.map(([v, name]) => <button key={String(v)} aria-pressed={look[k] === v} data-value={String(v)} onClick={() => set({ [k]: v } as Partial<Look>)}>{name}</button>)}
    </div>
  );
}
function Steps({ value, range, onChange, id }: { value: number; range: typeof SIZE; onChange: (n: number) => void; id: string }) {
  return (
    <div className="mv-seg" data-testid={id}>
      <button aria-label="Smaller" disabled={value <= range.min} onClick={() => onChange(Math.max(range.min, value - range.step))}>−</button>
      <button onClick={() => onChange(100)} title="Back to 100%">{value}%</button>
      <button aria-label="Larger" disabled={value >= range.max} onClick={() => onChange(Math.min(range.max, value + range.step))}>+</button>
    </div>
  );
}

export function LookPanel({ look, set, pdf, original, fixed, notes }: {
  look: Look; set: (l: Partial<Look>) => void; pdf: boolean; original: boolean; fixed: boolean; notes: string[];
}) {
  const pages = pdf && look.view === "original";
  return (
    <section className="min-h-0 flex-1 space-y-3 overflow-y-auto p-3 text-sm" data-testid="look-panel">
      {original && <Row label="Show"><Pick k="view" look={look} set={set} options={[["original", pdf ? "PDF pages" : "Book's layout"], ["text", "Text only"]]} /></Row>}
      <Row label="Pages"><Pick k="mode" look={look} set={set} options={pages ? [["scroll", "One column"], ["two", "Side by side"]] : [["scroll", "Scroll"], ["one", "1 page"], ["two", "2 pages"]]} /></Row>
      {pages ? <Row label="Zoom"><Steps id="look-zoom" value={look.zoom} range={ZOOM} onChange={(zoom) => set({ zoom })} /></Row> : !(fixed && look.view === "original") && <>
        <Row label="Text size"><Steps id="look-size" value={look.size} range={SIZE} onChange={(size) => set({ size })} /></Row>
        <Row label="Font"><Pick k="font" look={look} set={set} options={[["book", "Book's own"], ["serif", "Serif"], ["sans", "Sans"]]} /></Row>
        <Row label="Line height"><Pick k="line" look={look} set={set} options={[[0, "Book's own"], [1.4, "1.4"], [1.6, "1.6"], [1.8, "1.8"], [2, "2"], [2.2, "2.2"]]} /></Row>
        <Row label="Margins"><Pick k="width" look={look} set={set} options={[["wide", "Small"], ["normal", "Medium"], ["narrow", "Large"]]} /></Row>
        <Row label="Alignment"><Pick k="align" look={look} set={set} options={[["book", "Book's own"], ["left", "Left"], ["justify", "Justified"]]} /></Row>
      </>}
      <Row label="Background"><Pick k="theme" look={look} set={set} options={[["dark", "Dark"], ["sepia", "Sepia"], ["light", "White"]]} /></Row>
        <button className="mv-btn mv-btn-ghost mv-btn-sm" data-testid="look-reset" onClick={() => set(DEFAULT_LOOK)}>Back to the book's own look</button>
      {notes.length > 0 && <ul className="space-y-1 text-xs text-ink-400" data-testid="book-limits">{notes.map((x) => <li key={x}>{x}</li>)}</ul>}
    </section>
  );
}
