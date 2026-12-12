"use client";

import { AlertTriangle, Home, RotateCcw } from "lucide-react";
import Link from "next/link";
import { useEffect } from "react";

/** Shown by route error boundaries when a page crashes while rendering. */
export function ErrorFallback({ error, reset, homeHref = "/dashboard" }: { error: Error & { digest?: string }; reset: () => void; homeHref?: string }) {
  useEffect(() => {
    console.error(error);
  }, [error]);
  return (
    <div className="flex min-h-[60vh] items-center justify-center px-4 py-10">
      <div className="surface-card modal-panel w-full max-w-md p-7 text-center">
        <div className="mx-auto flex h-14 w-14 items-center justify-center rounded-2xl bg-red-500/10 text-red-500 ring-1 ring-inset ring-red-500/20">
          <AlertTriangle className="h-7 w-7" />
        </div>
        <h1 className="mt-5 text-xl font-semibold tracking-tight">Something went wrong</h1>
        <p className="muted mt-2">This page hit an unexpected error. You can try again, or go back to the dashboard.</p>
        {error.digest && <p className="mt-3 font-mono text-[11px] text-slate-600 dark:text-zinc-400">Reference: {error.digest}</p>}
        <div className="mt-6 flex justify-center gap-2">
          <button onClick={reset} className="primary-button"><RotateCcw className="h-4 w-4" />Try again</button>
          <Link href={homeHref} className="secondary-button"><Home className="h-4 w-4" />Dashboard</Link>
        </div>
      </div>
    </div>
  );
}
