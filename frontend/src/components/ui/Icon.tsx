// The app's own line icons (24 px grid, drawn in the current text colour).
// Decorative by default: the control that holds one carries the label.
const PATHS = {
  home: "M4 11 12 4l8 7M6 9.5V20h12V9.5M10 20v-5h4v5",
  library: "M5 4v16M9 4v16M5 4h4M5 20h4M12.5 5l3.8-1 3.7 15-3.8 1zM13.3 8.2l3.8-1",
  reader: "M12 6.5C10 5 7 4.5 3.5 5v13.5C7 18 10 18.5 12 20c2-1.5 5-2 8.5-1.5V5C17 4.5 14 5 12 6.5zM12 6.5V20",
  book: "M6 3.5h12v17H7.5A1.5 1.5 0 0 1 6 19zM6 19a1.5 1.5 0 0 1 1.5-1.5H18M9.5 8h5M9.5 11h3",
  magic: "M9 5H5.5v15.5h11V17M9 3.5h4V6H9zM17.5 5l1.2 3.3L22 9.5l-3.3 1.2L17.5 14l-1.2-3.3L13 9.5l3.3-1.2z",
  story: "M4 5h16v11h-8l-4.5 4V16H4zM8 9h8M8 12h5",
  ocr: "M4 8V4h4M16 4h4v4M20 16v4h-4M8 20H4v-4M8 9h8M12 9v7",
  translate: "M4 6h9M8.5 4v2M11 6c-.8 4-3.2 6.8-7 8.5M6 9c1.2 2.5 3 4.3 5.5 5.5M12.5 20l4-10 4 10M14 16.8h5",
  spark: "M12 3l1.9 6.1L20 11l-6.1 1.9L12 19l-1.9-6.1L4 11l6.1-1.9zM19 16v4M17 18h4",
  chat: "M4 4.5h12v8.5H9L5.5 16v-3H4zM19 8.5h1.5V17H19v3l-3.5-3H11",
  stats: "M4 20h16M6.5 20v-6M12 20V5M17.5 20v-9",
  tutorial: "M2.5 9 12 4.5 21.5 9 12 13.5zM6.5 11v5c3 2.5 8 2.5 11 0v-5M21.5 9v5.5",
  settings: "M4 7h9M17 7h3M4 17h3M11 17h9M15 4.8v4.4M9 14.8v4.4",
  menu: "M4 7h16M4 12h16M4 17h10",
  close: "M6 6l12 12M18 6 6 18",
  search: "M10.5 4a6.5 6.5 0 1 0 0 13 6.5 6.5 0 0 0 0-13zM15.5 15.5 20.5 20.5",
  import: "M12 3.5v11M7.5 10.5 12 15l4.5-4.5M4 16v4.5h16V16",
  paste: "M9 5H5.5v15.5h13V5H15M9 3.5h6V7H9zM9 12h6M9 15.5h4",
  bookmark: "M6.5 3.5h11v17L12 16l-5.5 4.5z",
  note: "M5 3.5h14v11L13.5 20.5H5zM13.5 20.5v-6H19M8.5 8h7M8.5 11.5h4",
  pages: "M4 4h7v7H4zM13.5 4H20v7h-6.5zM4 13.5h7V20H4zM13.5 13.5H20V20h-6.5z",
  expand: "M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  play: "M7 4.5v15l12-7.5z",
  headphones: "M4 15v-2a8 8 0 0 1 16 0v2M4 14.5h3.5V20H5.5A1.5 1.5 0 0 1 4 18.5zM20 14.5h-3.5V20h2a1.5 1.5 0 0 0 1.5-1.5z",
  star: "M12 3.5l2.6 5.5 6 .8-4.4 4.2 1.1 6-5.3-2.9L6.7 20l1.1-6-4.4-4.2 6-.8z",
  edit: "M4 20l1-4.5L16 4.5l3.5 3.5L8.5 19zM13.5 7l3.5 3.5",
  eye: "M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12zM12 9a3 3 0 1 0 0 6 3 3 0 0 0 0-6z",
  hide: "M4 4l16 16M9.5 5.9A9 9 0 0 1 12 5.5c6 0 9.5 6.5 9.5 6.5a17 17 0 0 1-3 3.7M6 8a17 17 0 0 0-3.5 4S6 18.5 12 18.5a9 9 0 0 0 3.5-.7",
  trash: "M4.5 6.5h15M9 6.5v-3h6v3M6.5 6.5l1 14h9l1-14M10 10.5v6M14 10.5v6",
  select: "M4 8V4h4M11 4h2M16 4h4v4M20 11v2M20 16v4h-4M13 20h-2M8 20H4v-4M4 13v-2",
  arrow: "M5 12h14M13 6l6 6-6 6",
  back: "M19 12H5M11 6l-6 6 6 6",
  check: "M4.5 12.5 10 18 19.5 7",
  warn: "M12 4 2.5 20h19zM12 10v4.5M12 17.2v.1",
  info: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zM12 11v5.5M12 7.7v.1",
  clock: "M12 3.5a8.5 8.5 0 1 0 0 17 8.5 8.5 0 0 0 0-17zM12 7.5V12l3.5 2",
  moon: "M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z",
  lock: "M6 10.5h12v10H6zM8.5 10.5V8a3.5 3.5 0 0 1 7 0v2.5",
} as const;

export type IconName = keyof typeof PATHS;

export function Icon({ name, className = "h-5 w-5", filled = false }: { name: IconName; className?: string; filled?: boolean }) {
  return (
    <svg viewBox="0 0 24 24" className={`shrink-0 ${className}`} fill={filled ? "currentColor" : "none"} stroke="currentColor"
      strokeWidth={1.7} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" focusable="false">
      <path d={PATHS[name]} />
    </svg>
  );
}
