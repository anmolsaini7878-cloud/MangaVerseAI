// Empty-state component with optional primary action.
import { ReactNode } from "react";

export interface EmptyStateProps {
  title: string;
  description?: string;
  action?: { label: string; onClick: () => void };
  icon?: ReactNode;
  className?: string;
}

/** Blank manga panels waiting for a story (drawn here, no image file). */
export function BlankPanels({ className = "h-24 w-32" }: { className?: string }) {
  return (
    <svg viewBox="0 0 128 96" className={className} aria-hidden="true" fill="none" stroke="currentColor">
      <path d="M8 8h70l-9 38H8zM86 8h34v38H77zM8 54h40v34H8zM56 54h64v34H56z" strokeOpacity=".45" strokeWidth="1.6" />
      <g stroke="var(--color-shu-500)" strokeWidth="1.6" strokeLinecap="round">
        <path d="M88 71 60 58M88 71 60 84M88 71 116 57M88 71l28 14M88 71l-2-13M88 71l3 14" strokeOpacity=".7" />
      </g>
      <circle cx="88" cy="71" r="7" fill="var(--color-ink-950)" stroke="var(--color-shu-500)" />
      <path d="M88 68v3.5M88 73.7v.1" stroke="var(--color-shu-300)" strokeWidth="1.8" strokeLinecap="round" />
    </svg>
  );
}

export function EmptyState({ title, description, action, icon, className }: EmptyStateProps) {
  return (
    <div className={`flex flex-col items-center justify-center gap-3 p-8 text-center text-ink-400 ${className ?? ""}`} role="status" aria-label={title}>
      {icon ?? <BlankPanels />}
      <h2 className="mv-display mt-1 text-2xl text-white">{title}</h2>
      {description && <p className="max-w-sm text-sm">{description}</p>}
      {action && <button onClick={action.onClick} className="mv-btn mv-btn-primary mt-2">{action.label}</button>}
    </div>
  );
}
