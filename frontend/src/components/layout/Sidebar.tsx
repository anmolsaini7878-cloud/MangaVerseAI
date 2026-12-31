// MangaVerseAI sidebar navigation (fixed; collapse state owned by App).
import { Icon, type IconName } from "../ui/Icon";
import { BrandMark, Wordmark } from "../ui/Brand";
import { ABOUT_EVENT } from "../../lib/aboutApp";

export interface SidebarProps {
  active: string;
  onNav: (path: string) => void;
  userMangaCount?: number;
  collapsed: boolean;
  onToggle: () => void;
  /** Phones/tablets: the sidebar is an off-canvas drawer. */
  mobileOpen?: boolean;
  onCloseMobile?: () => void;
}

const GROUPS: { title: string; items: { path: string; label: string; icon: IconName }[] }[] = [
  { title: "Read", items: [
    { path: "/", label: "Home", icon: "home" },
    { path: "/library", label: "Library", icon: "library" },
    { path: "/reader", label: "Reader", icon: "reader" },
    { path: "/books", label: "Books", icon: "book" },
  ] },
  { title: "Listen", items: [
    { path: "/magic-paste", label: "Magic Copy-Paste", icon: "magic" },
    { path: "/story", label: "Story Mode", icon: "headphones" },
  ] },
  { title: "Workshop", items: [
    { path: "/ocr", label: "OCR & Correction", icon: "ocr" },
    { path: "/translation", label: "Translation Studio", icon: "translate" },
    { path: "/ai", label: "AI Story Panel", icon: "story" },
    { path: "/assistant", label: "Reading Assistant", icon: "chat" },
  ] },
  { title: "You", items: [
    { path: "/stats", label: "Stats & history", icon: "stats" },
    { path: "/tutorial", label: "Tutorial", icon: "tutorial" },
    { path: "/settings", label: "Settings", icon: "settings" },
  ] },
];

export function Sidebar({
  active,
  onNav,
  userMangaCount,
  collapsed,
  onToggle,
  mobileOpen = false,
  onCloseMobile,
}: SidebarProps) {
  // In the mobile drawer labels are always shown; "collapsed" is desktop-only.
  const showLabels = !collapsed || mobileOpen;

  return (
    <>
    {mobileOpen && (
      <div
        className="fixed inset-0 z-30 bg-black/70 md:hidden"
        aria-hidden="true"
        onClick={onCloseMobile}
      />
    )}
    <aside
      id="main-sidebar"
      className={`fixed inset-y-0 left-0 z-40 flex-col border-r border-[var(--mv-line)] ${
        mobileOpen ? "flex w-72 max-w-[85vw]" : "hidden"
      } md:flex ${collapsed ? "md:w-16" : "md:w-64"} bg-ink-900 transition-[width] duration-200`}
      aria-label="Sidebar"
    >
      <div className="flex min-h-16 items-center gap-1 border-b border-[var(--mv-line)] px-2.5">
        <button
          onClick={mobileOpen ? onCloseMobile : onToggle}
          className="mv-icon-btn min-h-11 min-w-11"
          aria-label={mobileOpen ? "Close menu" : "Toggle sidebar"}
        >
          <Icon name={mobileOpen ? "close" : "menu"} />
        </button>
        {showLabels && (
          <button onClick={() => { onNav("/"); onCloseMobile?.(); }} aria-label="MangaVerseAI home" className="flex min-h-11 items-center gap-2.5 rounded px-1">
            <BrandMark className="h-8 w-8" />
            <Wordmark className="text-[1.35rem]" />
          </button>
        )}
      </div>

      <nav className="flex-1 overflow-y-auto px-2.5 py-2" aria-label="Main navigation">
        {GROUPS.map((g, gi) => (
          <div key={g.title} className={gi ? "mt-2 border-t border-[var(--mv-line)] pt-2" : ""}>
            {showLabels && <p className="px-3 pb-0.5 text-xs font-medium text-ink-500">{g.title}</p>}
            {g.items.map((item) => {
              // Keep the parent entry highlighted on its id-based sub-routes
              // (e.g. /reader/<id>, /ocr/<id>/<page>, /assistant/<id>/<page>).
              const isActive =
                active === item.path ||
                (item.path !== "/" && active.startsWith(`${item.path}/`));
              return (
                <button
                  key={item.path}
                  onClick={() => {
                    onNav(item.path);
                    onCloseMobile?.();
                  }}
                  aria-current={isActive ? "page" : undefined}
                  aria-label={showLabels ? undefined : item.label}
                  title={showLabels ? undefined : item.label}
                  className={`group relative flex min-h-9 w-full items-center gap-3 rounded-lg px-3 text-[0.92rem] max-md:min-h-11 ${showLabels ? "" : "justify-center"} ${
                    isActive ? "bg-shu-600/18 font-semibold text-white" : "text-ink-400 hover:bg-white/5 hover:text-ink-100"
                  }`}
                >
                  {isActive && <span className="absolute inset-y-2 left-0 w-1 -skew-x-12 bg-shu-500" aria-hidden="true" />}
                  <Icon name={item.icon} className={`h-5 w-5 ${isActive ? "text-shu-400" : ""}`} />
                  {showLabels && <span className="truncate">{item.label}</span>}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      {/* Always in view, also with the menu made small, and never over a page. */}
      <div className="border-t border-[var(--mv-line)] px-2.5 py-1.5">
        <button
          onClick={() => { onCloseMobile?.(); window.dispatchEvent(new Event(ABOUT_EVENT)); }}
          data-testid="about-button"
          aria-haspopup="dialog"
          aria-label={showLabels ? undefined : "About & Limitations"}
          title={showLabels ? undefined : "About & Limitations"}
          className={`flex min-h-9 w-full items-center gap-3 rounded-lg border border-kin-500/40 bg-kin-900/25 px-3 text-[0.88rem] text-kin-200 hover:border-kin-400 hover:bg-kin-900/50 max-md:min-h-11 ${showLabels ? "" : "justify-center"}`}
        >
          <Icon name="info" className="h-5 w-5" />
          {showLabels && <span className="truncate">About &amp; Limitations</span>}
        </button>
      </div>

      <div className={`border-t border-[var(--mv-line)] px-4 py-3 text-xs text-ink-500 [@media(max-height:820px)]:py-1.5 ${showLabels ? "" : "px-1 text-center"}`}
        title={showLabels ? undefined : `${userMangaCount ?? "–"} manga in library`}>
        <p className="text-ink-300"><span className="mv-display text-lg text-white">{userMangaCount ?? "–"}</span>{showLabels && " manga in library"}</p>
        {showLabels && <p className="mt-0.5 leading-snug [@media(max-height:820px)]:hidden">Kept on this computer. Gemini only with your consent.</p>}
      </div>
    </aside>
    </>
  );
}
