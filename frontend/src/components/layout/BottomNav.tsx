// Phone/tablet bottom navigation (hidden from md up, where the sidebar shows).
// Large touch targets, safe-area padding for iPhone home indicator.
import { Icon, type IconName } from "../ui/Icon";
import { ABOUT_EVENT } from "../../lib/aboutApp";

export interface BottomNavProps {
  active: string;
  onNav: (path: string) => void;
  onMenu: () => void;
}

const ITEMS: { path: string; label: string; icon: IconName }[] = [
  { path: "/", label: "Home", icon: "home" },
  { path: "/library", label: "Library", icon: "library" },
  { path: "/reader", label: "Reader", icon: "reader" },
  { path: "/settings", label: "Settings", icon: "settings" },
];
const CELL = "relative flex min-h-14 flex-1 flex-col items-center justify-center gap-1 text-[11px] font-medium";

export function BottomNav({ active, onNav, onMenu }: BottomNavProps) {
  return (
    <nav
      aria-label="Quick navigation"
      className="fixed inset-x-0 bottom-0 z-20 flex border-t border-[var(--mv-line-strong)] bg-ink-900 md:hidden"
      style={{ paddingBottom: "env(safe-area-inset-bottom)" }}
    >
      {ITEMS.map((item) => {
        const isActive = active === item.path || (item.path !== "/" && active.startsWith(`${item.path}/`));
        return (
          <button
            key={item.path}
            onClick={() => onNav(item.path)}
            aria-current={isActive ? "page" : undefined}
            className={`${CELL} ${isActive ? "text-white" : "text-ink-400"}`}
          >
            {isActive && <span className="absolute top-0 h-0.5 w-9 -skew-x-12 bg-shu-500" aria-hidden="true" />}
            <Icon name={item.icon} className={`h-5 w-5 ${isActive ? "text-shu-400" : ""}`} />
            {item.label}
          </button>
        );
      })}
      <button onClick={() => window.dispatchEvent(new Event(ABOUT_EVENT))} data-testid="about-button-mobile" aria-haspopup="dialog"
        aria-label="About & Limitations" className={`${CELL} text-kin-300`}>
        <Icon name="info" className="h-5 w-5" />
        About
      </button>
      <button onClick={onMenu} aria-controls="main-sidebar" className={`${CELL} text-ink-400`}>
        <Icon name="menu" />
        Menu
      </button>
    </nav>
  );
}
