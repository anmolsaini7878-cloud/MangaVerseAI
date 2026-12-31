// Horizontal page thumbnails (lazy-loaded). Current page is highlighted and
// scrolled into view; bookmarked pages carry a marker.
import { useEffect, useRef } from "react";
import { Icon } from "../ui/Icon";
import { absoluteApiUrl } from "../../services/apiClient";

export default function ThumbnailStrip(props: {
  mangaId: string;
  total: number;
  current: number;
  bookmarked: Set<number>;
  direction: "ltr" | "rtl";
  onPick: (page: number) => void;
}) {
  const activeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: "nearest", inline: "center", behavior: "smooth" });
  }, [props.current]);
  const pages = Array.from({ length: props.total }, (_, i) => i + 1);
  return (
    <nav
      aria-label="Page thumbnails"
      className="flex gap-2 overflow-x-auto border-t border-[var(--mv-line)] bg-ink-950 px-3 py-3"
      dir={props.direction}
    >
      {pages.map((n) => (
        <button
          key={n}
          ref={n === props.current ? activeRef : undefined}
          onClick={() => props.onPick(n)}
          aria-current={n === props.current ? "page" : undefined}
          aria-label={`Page ${n}${props.bookmarked.has(n) ? " (bookmarked)" : ""}`}
          className={`relative shrink-0 overflow-hidden rounded border ${n === props.current ? "border-shu-400 ring-2 ring-shu-500" : "border-ink-700"}`}
        >
          <img
            src={absoluteApiUrl(`/api/library/${props.mangaId}/pages/${n}/image`)}
            alt=""
            loading="lazy"
            decoding="async"
            className="h-24 w-16 bg-ink-800 object-cover"
          />
          <span className="absolute bottom-0 inset-x-0 bg-black/70 text-center text-[10px] text-ink-200">{n}</span>
          {props.bookmarked.has(n) && <Icon name="bookmark" filled className="absolute right-0.5 top-0 h-4 w-4 text-kin-300" />}
        </button>
      ))}
    </nav>
  );
}
