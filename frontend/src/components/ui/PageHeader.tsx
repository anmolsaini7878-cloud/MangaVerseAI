// The heading every screen shares: vermilion slash, title, Japanese caption, actions.
import type { ReactNode } from "react";

export function PageHeader({ title, jp, children, actions }: { title: ReactNode; jp?: string; children?: ReactNode; actions?: ReactNode }) {
  return (
    <header className="mb-5 flex flex-wrap items-end justify-between gap-x-6 gap-y-3">
      <div className="flex min-w-0 items-start gap-3">
        <span className="mv-head-mark" aria-hidden="true" />
        <div className="min-w-0">
          <h1 className="mv-display text-[1.9rem] text-white sm:text-[2.2rem]">
            {title}
            {jp && <span className="mv-jp ml-3 whitespace-nowrap align-middle text-base tracking-[0.2em] text-shu-300/80" lang="ja" aria-hidden="true">{jp}</span>}
          </h1>
          {children && <div className="mt-1.5 max-w-3xl text-sm text-ink-400">{children}</div>}
        </div>
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </header>
  );
}
