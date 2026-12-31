// Toast notification system (local, accessible).
import { Icon } from "./Icon";
import { createContext, useContext, useCallback, useState, useRef, useEffect, ReactNode } from "react";

export type ToastType = "success" | "error" | "info" | "warn";

export interface Toast {
  id: string;
  type: ToastType;
  title: string;
  message?: string;
  duration?: number; // ms, 0 = persistent
}

interface ToastContextType {
  toasts: Toast[];
  toast: (t: Omit<Toast, "id">) => void;
  dismiss: (id: string) => void;
}

const ToastContext = createContext<ToastContextType | null>(null);

let nextId = 0;

export function ToastProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);

  const toast = useCallback((t: Omit<Toast, "id">) => {
    const id = String(++nextId);
    const entry: Toast = { ...t, id };
    setToasts((prev) => [entry, ...prev]);
    if (t.duration !== 0) {
      const ms = t.duration ?? (t.type === "error" || t.type === "warn" ? 10000 : 4000);  // a problem takes longer to read
      setTimeout(() => dismiss(id), ms);
    }
    return id;
  }, []);

  const dismiss = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  return (
    <ToastContext.Provider value={{ toasts, toast, dismiss }}>
      {children}
      <div className="mv-toasts" role="region" aria-label="Notifications">
        {toasts.map((t) => (
          <ToastItem key={t.id} toast={t} />
        ))}
      </div>
    </ToastContext.Provider>
  );
}

export function useToast() {
  const ctx = useContext(ToastContext);
  if (!ctx) throw new Error("useToast must be used within ToastProvider");
  return ctx;
}

type ToastItemProps = { toast: Toast };

function ToastItem({ toast }: ToastItemProps) {
  const { dismiss: _dismiss } = useContext(ToastContext)!;
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const typeStyle: Record<ToastType, string> = {
    success: "border-l-emerald-500 [&>svg]:text-emerald-400",
    error: "border-l-red-500 [&>svg]:text-red-400",
    info: "border-l-sky-500 [&>svg]:text-sky-400",
    warn: "border-l-kin-400 [&>svg]:text-kin-300",
  };

  useEffect(() => {
    if (toast.duration && toast.duration !== 0) {
      timer.current = setTimeout(() => _dismiss(toast.id), toast.duration);
    }
    return () => {
      if (timer.current) clearTimeout(timer.current);
    };
  }, [toast.id, toast.duration, _dismiss]);

  return (
    <div
      className={`flex items-start gap-3 rounded-lg border border-l-4 border-[var(--mv-line-strong)] bg-ink-800 px-4 py-3 text-ink-100 shadow-dialog ${typeStyle[toast.type]}`}
      role="alert"
      aria-live={toast.type === "error" ? "assertive" : "polite"}
    >
      <Icon name={toast.type === "success" ? "check" : toast.type === "info" ? "info" : "warn"} className="mt-0.5 h-5 w-5" />
      <div className="min-w-0 flex-1">
        <div className="text-sm font-semibold">{toast.title}</div>
        {toast.message && <div className="mt-1 line-clamp-6 break-words text-xs text-ink-300">{toast.message}</div>}
      </div>
      <button onClick={() => _dismiss(toast.id)} className="mv-icon-btn -mr-2 -mt-1.5 min-h-9 min-w-9" aria-label="Dismiss">
        <Icon name="close" className="h-4 w-4" />
      </button>
    </div>
  );
}
