// The real pages of a PDF book, with its words laid over them: they can be
// clicked, selected, marked, and the paragraph being read is shown on them.
import { memo, useEffect, useRef, useState } from "react";
import { getPdfLines, pdfPageUrl } from "../../services/booksApi";
import { pictureWidth, type BookLayout, type PdfLine } from "../../lib/bookView";
import type { Mark } from "../../services/textApi";

const squeeze = (s: string) => s.replace(/[\s\u00ad-]+/g, "");

const Page = memo(function Page({ bookId, index, size, width, now, marks, find, onPara }: {
  bookId: string; index: number; size: [number, number]; width: number; now: string; marks: Mark[]; find: string;
  onPara: (chapter: number, paragraph: number) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [near, setNear] = useState(false);
  const [lines, setLines] = useState<PdfLine[] | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    // Pages far away are let go again: a long book must not fill the memory.
    const io = new IntersectionObserver((e) => setNear(e[e.length - 1].isIntersecting), { root: el.closest(".mv-book-paper"), rootMargin: "1200px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  useEffect(() => {
    if (!near || lines) return;
    let on = true;
    getPdfLines(bookId, index).then((l) => on && setLines(l), () => on && setLines([]));
    return () => { on = false; };
  }, [near, bookId, index, lines]);
  // Lines of one paragraph together, so a selection knows its place.
  const groups: { c?: number; p?: number; lines: PdfLine[] }[] = [];
  for (const l of (near && lines) || []) {
    const g = groups[groups.length - 1];
    if (g && g.c === l.c && g.p === l.p) g.lines.push(l); else groups.push({ c: l.c, p: l.p, lines: [l] });
  }
  return (
    <div ref={ref} data-page={index} className="relative mx-auto shrink-0 bg-white shadow-lg" style={{ width, aspectRatio: `${size[0]} / ${size[1]}`, containerType: "size" }}>
      {near && !failed && <img src={pdfPageUrl(bookId, index, pictureWidth(width, window.devicePixelRatio))} alt={`Page ${index + 1}`} draggable={false}
        className="absolute inset-0 h-full w-full select-none" onError={() => setFailed(true)} />}
      {failed && <p className="p-6 text-sm text-red-800" role="alert">This page could not be shown. Its text is in the Text view.</p>}
      {groups.map((g, k) => (
        <p key={k} data-para={g.p} data-ch={g.c} className="m-0" onClick={g.p === undefined ? undefined : () => { if (!window.getSelection()?.toString()) onPara(g.c!, g.p!); }}>
          {g.lines.map((l, i) => {
            const own = marks.filter((m) => m.quote && m.section === g.c && m.anchor === String(g.p));
            const t = squeeze(l.text ?? "");
            const hit = t && own.some((m) => { const q = squeeze(m.quote); return q.includes(t) || t.includes(q); });
            const found = find && now && t && (squeeze(find).includes(t) || t.toLowerCase().includes(squeeze(find).toLowerCase()));
            return (
              <span key={i} className={`absolute overflow-hidden whitespace-pre text-transparent ${g.p !== undefined ? "cursor-pointer" : ""} ${now === `${g.c}:${g.p}` ? "bg-shu-500/20" : ""} ${hit ? "bg-kin-500/40" : ""} ${found ? "mv-find" : ""}`}
                style={{ left: `${l.x * 100}%`, top: `${(l.y - l.h * 0.1) * 100}%`, width: `${l.w * 100}%`, height: `${l.h * 120}%`, fontSize: `${l.h * 88}cqh`, lineHeight: 1.2, textAlign: "justify", textAlignLast: "justify" }}>
                {(l.text ?? "") + " "}
              </span>
            );
          })}
        </p>
      ))}
    </div>
  );
});

export function PdfPages({ bookId, layout, zoom, two, now, marks, find, onPara }: {
  bookId: string; layout: BookLayout; zoom: number; two: boolean; now: { chapter: number; paragraph: number }; marks: Mark[]; find: string;
  onPara: (chapter: number, paragraph: number) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [room, setRoom] = useState(0);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setRoom(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const sizes = layout.sizes ?? [], starts = layout.starts ?? [];
  const from = starts[now.chapter]?.[now.paragraph] ?? 0;
  const to = starts[now.chapter]?.[now.paragraph + 1] ?? starts[now.chapter + 1]?.[0] ?? sizes.length - 1;
  const cols = two && room > 700 ? 2 : 1;
  const fit = Math.min(cols === 2 ? (room - 12) / 2 : room, 1100);
  const width = Math.round((fit * zoom) / 100);
  return (
    <div ref={box} className="w-full" data-testid="book-pdf">
      {room > 0 && (
        <div className="mx-auto grid w-fit gap-3" style={{ gridTemplateColumns: cols === 2 ? "auto auto" : "auto" }}>
          {sizes.map((s, i) => <Page key={i} bookId={bookId} index={i} size={s} width={width} onPara={onPara} marks={marks}
            now={i >= from && i <= Math.max(from, to) ? `${now.chapter}:${now.paragraph}` : ""} find={i >= from && i <= Math.max(from, to) ? find : ""} />)}
        </div>
      )}
    </div>
  );
}
