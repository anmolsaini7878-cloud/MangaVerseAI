// One section of a book in its own layout. The page arrives as a tree of
// allowed tags (backend/book_tree.py), never as HTML, and is built here.
import { createElement, memo, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { absoluteApiUrl } from "../../services/apiClient";
import { hasTitle, lookCss, withMarks, type BookChild, type BookNode, type ChapterView, type Look } from "../../lib/bookView";
import type { Mark } from "../../services/textApi";
import { Marked } from "../MarksPanel";

interface Shared {
  light: boolean;
  shown?: (string | null)[];
  marks: Mark[];
  placed: Set<number>;
  onGo: (chapter: number, id?: string) => void;
  onZoom: (src: string, alt: string) => void;
}

const text = (v: unknown) => (typeof v === "string" ? v : undefined);
const num = (v: unknown) => (typeof v === "number" ? v : undefined);

function build(n: BookChild, key: number, s: Shared, own?: number): ReactNode {
  if (typeof n === "string") return n;
  const a = n.a ?? {};
  if (n.t === "mark") {
    const ms = s.marks.filter((m) => n.m!.includes(m.id)), note = ms.find((m) => m.type === "note");
    return (
      <mark key={key} title={note?.text} className={`rounded-sm text-inherit ${n.m!.includes("find") ? "mv-find" : ""} ${ms.some((m) => m.type === "highlight") ? "bg-kin-500/35" : n.m!.includes("find") ? "" : "bg-transparent"} ${note ? "underline decoration-dotted decoration-kin-500 underline-offset-4" : ""}`}>
        {n.c as string[]}
      </mark>
    );
  }
  const style = { ...a.style, ...(s.light ? a.colour : {}) } as CSSProperties;
  const props: Record<string, unknown> = {
    key, id: a.id, className: a.class, title: text(a.title), lang: text(a.lang), dir: text(a.dir),
    style: Object.keys(style).length ? style : undefined,
    colSpan: num(a.colspan), rowSpan: num(a.rowspan), start: num(a.start), value: num(a.value), type: text(a.type),
  };
  if (n.t === "img") {
    const src = text(a.src) ?? "";
    const full = src.startsWith("data:") ? src : absoluteApiUrl(src);
    return <img {...props} key={key} src={full} alt={text(a.alt) ?? ""} width={num(a.width)} loading="lazy" decoding="async" onClick={() => s.onZoom(full, text(a.alt) ?? "")} />;
  }
  if (n.t === "br" || n.t === "hr" || n.t === "wbr") return createElement(n.t, props);
  if (n.t === "a") {
    if (text(a.href)) Object.assign(props, { href: a.href, target: "_blank", rel: "noopener noreferrer nofollow" });
    else if (num(a.to) !== undefined) {
      const go = (e: { preventDefault: () => void; stopPropagation: () => void }) => { e.preventDefault(); e.stopPropagation(); s.onGo(a.to as number, text(a.at)); };
      Object.assign(props, { role: "link", tabIndex: 0, onClick: go, onKeyDown: (e: React.KeyboardEvent) => { if (e.key === "Enter") go(e); } });
      props.className = `${a.class ?? ""} mv-bk-go`;
    }
  }
  const p = n.p ?? own;
  const kids = (n.c ?? []).map((c, i) => build(c, i, s, p));
  if (n.p !== undefined) props["data-para"] = n.p;
  if (n.h) props["data-title"] = "";
  if (n.p !== undefined) {
    const other = s.shown?.[n.p];
    const first = !s.placed.has(n.p);
    s.placed.add(n.p);
    const flag = first && s.marks.some((m) => m.type === "bookmark" && m.anchor === String(n.p))
      ? <span key="flag" className="ml-2 text-shu-400" title="Bookmark" aria-label="Bookmark">◆</span> : null;
    if (other) {
      // The narrated words first, the book's own under them.
      return createElement(n.t, props, first && <Marked text={other} marks={s.marks.filter((m) => m.anchor === String(n.p))} />, flag,
        <span className="mt-1 block text-[0.8em] opacity-65" data-testid={first ? "book-original" : undefined}>{kids}</span>);
    }
    return createElement(n.t, props, ...kids, flag);
  }
  return createElement(n.t, props, ...kids);
}

export const BookPage = memo(function BookPage({ view, title, look, shown, marks, find, onGo }: {
  view: ChapterView; title: string; look: Look; shown?: (string | null)[]; marks: Mark[];
  find: { paragraph: number; quote: string } | null; onGo: (chapter: number, id?: string) => void;
}) {
  const [big, setBig] = useState<{ src: string; alt: string } | null>(null);
  const light = look.theme === "light";
  const pages = useMemo(() => view.pages.map((p) => ({ ...p, nodes: withMarks(p.nodes, [
    ...marks.filter((m) => m.quote).map((m) => ({ id: m.id, quote: m.quote, p: Number(m.anchor) })),
    ...(find ? [{ id: "find", quote: find.quote, p: find.paragraph }] : [])]) })), [view, marks, find]);
  const css = `${view.css}\n${light ? view.colours : ""}\n${view.fixed ? "" : lookCss(look)}`;
  const body = useMemo(() => {
    const shared: Shared = { light, shown, marks, placed: new Set(), onGo, onZoom: (src, alt) => setBig({ src, alt }) };
    return pages.map((p) => p.nodes.map((n, i) => build(n, i, shared)));
  }, [pages, light, shown, marks, onGo]);
  useEffect(() => {
    if (!big) return;
    const key = (e: KeyboardEvent) => { if (e.key === "Escape") { e.preventDefault(); setBig(null); } };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [big]);
  return (
    <>
      <style>{css}</style>
      {!view.pages.some((p) => hasTitle(p.nodes)) && <h2 className="mv-display mb-7 text-3xl" data-title="">{title}</h2>}
      {view.fixed
        ? view.pages.map((p, k) => <FixedPage key={k} size={p.size ?? [1000, 1400]}>{body[k]}</FixedPage>)
        : <div className="mv-bk">{body}</div>}
      {big && (
        <div className="mv-overlay" role="dialog" aria-label="Picture" data-testid="book-picture" onClick={() => setBig(null)}>
          <img src={big.src} alt={big.alt} className="max-h-full max-w-full bg-white object-contain" />
        </div>
      )}
    </>
  );
});

/** A page with a fixed layout (picture books): scaled as a whole. */
function FixedPage({ size: [w, h], children }: { size: [number, number]; children: ReactNode }) {
  const ref = useRef<HTMLDivElement>(null);
  const [scale, setScale] = useState(1);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setScale(el.clientWidth / w));
    ro.observe(el);
    return () => ro.disconnect();
  }, [w]);
  return (
    <div ref={ref} className="relative mb-4 w-full overflow-hidden bg-white text-black" style={{ aspectRatio: `${w} / ${h}` }} data-testid="book-fixed">
      <div className="mv-bk absolute left-0 top-0 origin-top-left" style={{ width: w, height: h, transform: `scale(${scale})` }}>{children}</div>
    </div>
  );
}

export type { BookNode };
