"use client";

import { AlertTriangle, CheckCircle2, Info, X, XCircle } from "lucide-react";
import { useEffect, useState } from "react";
import { create } from "zustand";
import { cn } from "@/lib/utils";

export type ToastKind = "success" | "error" | "info" | "warning";
export type ToastAction = { label: string; onClick: () => void };
export type Toast = { id: number; kind: ToastKind; title: string; description?: string; action?: ToastAction; duration: number };

type ToastStore = {
  toasts: Toast[];
  push: (toast: Omit<Toast, "id" | "duration"> & { duration?: number }) => number;
  dismiss: (id: number) => void;
};

let nextId = 1;
const MAX_TOASTS = 4;

export const useToastStore = create<ToastStore>((set) => ({
  toasts: [],
  push: (toast) => {
    const id = nextId++;
    const duration = toast.duration ?? (toast.kind === "error" ? 7000 : 4000);
    set((state) => ({ toasts: [...state.toasts, { ...toast, id, duration }].slice(-MAX_TOASTS) }));
    return id;
  },
  dismiss: (id) => set((state) => ({ toasts: state.toasts.filter((toast) => toast.id !== id) })),
}));

type Options = { description?: string; action?: ToastAction; duration?: number };
const show = (kind: ToastKind) => (title: string, options: Options = {}) => useToastStore.getState().push({ kind, title, ...options });

/** Imperative toasts, usable from anywhere (event handlers, mutation callbacks). */
export const toast = {
  success: show("success"),
  error: show("error"),
  info: show("info"),
  warning: show("warning"),
  dismiss: (id: number) => useToastStore.getState().dismiss(id),
};

const styles: Record<ToastKind, { icon: typeof Info; className: string }> = {
  success: { icon: CheckCircle2, className: "text-emerald-500" },
  error: { icon: XCircle, className: "text-red-500" },
  info: { icon: Info, className: "text-brand-500" },
  warning: { icon: AlertTriangle, className: "text-amber-500" },
};

function ToastCard({ item }: { item: Toast }) {
  const dismiss = useToastStore((state) => state.dismiss);
  // Paused while hovered or focused, so there is time to read it or use its action (WCAG 2.2.1).
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    if (paused) return;
    const timer = window.setTimeout(() => dismiss(item.id), item.duration);
    return () => window.clearTimeout(timer);
  }, [dismiss, item.duration, item.id, paused]);
  const { icon: Icon, className } = styles[item.kind];
  return (
    <div
      role={item.kind === "error" ? "alert" : "status"}
      aria-atomic="true"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
      className="surface-card modal-panel pointer-events-auto flex w-full items-start gap-3 !bg-white/95 p-3.5 pr-2 shadow-xl dark:!bg-[#12141f]/95"
    >
      <Icon className={cn("mt-0.5 h-5 w-5 shrink-0", className)} aria-hidden="true" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">{item.title}</p>
        {item.description && <p className="mt-0.5 break-words text-xs leading-5 text-slate-600 dark:text-zinc-400">{item.description}</p>}
        {item.action && (
          <button
            onClick={() => { item.action?.onClick(); dismiss(item.id); }}
            className="mt-2 text-xs font-semibold text-brand-700 hover:underline dark:text-brand-300"
          >
            {item.action.label}
          </button>
        )}
      </div>
      <button onClick={() => dismiss(item.id)} className="ghost-icon-button h-7 w-7 shrink-0" aria-label="Dismiss notification">
        <X className="h-4 w-4" aria-hidden="true" />
      </button>
    </div>
  );
}

export function Toaster() {
  const toasts = useToastStore((state) => state.toasts);
  return (
    <div
      role="region"
      aria-label="Status messages"
      aria-live="polite"
      aria-relevant="additions"
      className="pointer-events-none fixed bottom-[max(1rem,env(safe-area-inset-bottom))] right-4 z-[80] flex w-[calc(100%-2rem)] max-w-sm flex-col gap-2">
      {toasts.map((item) => <ToastCard key={item.id} item={item} />)}
    </div>
  );
}
