// Simple client-side router for MangaVerseAI (no external router dependency).
// Mounted exactly once at the entry point (main.tsx), wrapping the app shell.
// Provides `navigate` and the current `path` via context; the app shell is
// responsible for matching the path to its routes (handlers capture app scope,
// so routes are built inside App).
import { createContext, useContext, useCallback, useEffect, useState, ReactNode } from "react";

export type RouteHandler = (params: Record<string, string>) => ReactNode;

interface RouteRecord {
  path: string;
  handler: RouteHandler;
}

// Convert a path like "/reader/:mangaId" into a regex + param names.
function compileRoute(path: string): { regex: RegExp; paramNames: string[] } {
  const paramNames: string[] = [];
  let regexStr = "^";
  const segments = path.split("/");
  for (const seg of segments) {
    if (seg.startsWith(":")) {
      paramNames.push(seg.slice(1));
      regexStr += "([^/]+)";
    } else {
      regexStr += seg.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    }
    regexStr += "/";
  }
  regexStr += "?$";
  return { regex: new RegExp(regexStr), paramNames };
}

export function matchRoute(path: string, routes: RouteRecord[]): { handler: RouteHandler; params: Record<string, string> } | null {
  const cleanPath = path === "" ? "/" : path;
  for (const route of routes) {
    const { regex, paramNames } = compileRoute(route.path);
    const m = cleanPath.match(regex);
    if (m) {
      const params: Record<string, string> = {};
      paramNames.forEach((name, i) => {
        params[name] = m[i + 1];
      });
      return { handler: route.handler, params };
    }
  }
  return null;
}

function computePath(basename: string): string {
  const p = window.location.pathname;
  return p.startsWith(basename) ? p.slice(basename.length) || "/" : p;
}

interface RouterContextValue {
  navigate: (to: string, replace?: boolean) => void;
  path: string;
  /** The part after "?", e.g. "?q=naruto" (the path itself never holds it). */
  search: string;
}

const RouterContext = createContext<RouterContextValue | null>(null);

// Router renders `children` inside the provider and exposes navigate + path.
// It does NOT render the matched route itself; the app shell (App) does that
// via matchRoute() so route handlers can capture App scope.
export function Router({ basename = "", children }: { basename?: string; children: ReactNode }) {
  const [path, setPath] = useState(() => computePath(basename));
  const [search, setSearch] = useState(() => window.location.search);

  useEffect(() => {
    const onPop = () => {
      setPath(computePath(basename));
      setSearch(window.location.search);
    };
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, [basename]);

  const navigate = useCallback(
    (to: string, replace = false) => {
      const href = basename + (to.startsWith("/") ? to : "/" + to);
      if (replace) {
        window.history.replaceState(null, "", href);
      } else {
        window.history.pushState(null, "", href);
      }
      setPath(computePath(basename));
      setSearch(window.location.search);
    },
    [basename],
  );

  return (
    <RouterContext.Provider value={{ navigate, path, search }}>
      {children}
    </RouterContext.Provider>
  );
}

export function useNavigate() {
  const ctx = useContext(RouterContext);
  if (!ctx) throw new Error("useNavigate must be used within Router");
  return ctx.navigate;
}

export function useRouterPath() {
  const ctx = useContext(RouterContext);
  if (!ctx) throw new Error("useRouterPath must be used within Router");
  return ctx.path;
}

export function useRouterSearch() {
  const ctx = useContext(RouterContext);
  if (!ctx) throw new Error("useRouterSearch must be used within Router");
  return ctx.search;
}

export function Link({ to, children, replace = false, className, title, "aria-label": label }: { to: string; children: ReactNode; replace?: boolean; className?: string; title?: string; "aria-label"?: string }) {
  const navigate = useNavigate();
  return (
    <a
      href={to}
      title={title}
      aria-label={label}
      onClick={(e) => {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return; // new tab / window, as on any link
        e.preventDefault();
        navigate(to, replace);
      }}
      className={className}
    >
      {children}
    </a>
  );
}
