"use client";

import { Copy, X } from "lucide-react";
import { useEffect, useState } from "react";
import { SAME_FILES_MESSAGE } from "@/lib/compare";

export const SAME_FILES_POPUP_MS = 3000;

/**
 * Centered notice shown when the same file is picked twice (or two files with
 * identical content). Closes itself after 3 seconds; `nonce` restarts it.
 */
export function SameFilesPopup({ nonce, names, onClose }: { nonce: number; names?: string[]; onClose: () => void }) {
  const [draining, setDraining] = useState(false);

  useEffect(() => {
    setDraining(false);
    const frame = window.requestAnimationFrame(() => setDraining(true));
    const timer = window.setTimeout(onClose, SAME_FILES_POPUP_MS);
    const onKey = (event: KeyboardEvent) => event.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
      window.removeEventListener("keydown", onKey);
    };
  }, [nonce, onClose]);

  const distinct = Array.from(new Set(names ?? []));
  return (
    <div className="pointer-events-none fixed inset-0 z-[60] flex items-center justify-center p-4">
      <div
        role="alertdialog"
        aria-live="assertive"
        aria-labelledby="same-files-title"
        aria-describedby="same-files-text"
        data-testid="same-files-popup"
        className="modal-panel pointer-events-auto relative w-full max-w-sm overflow-hidden rounded-2xl border border-amber-200 bg-white shadow-glow-lg dark:border-amber-400/20 dark:bg-zinc-900"
      >
        <div className="flex items-start gap-3 p-5">
          <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-amber-50 text-amber-600 dark:bg-amber-400/10 dark:text-amber-300">
            <Copy className="h-5 w-5" />
          </span>
          <div className="min-w-0 flex-1">
            <p id="same-files-title" className="font-semibold text-slate-900 dark:text-white">Both files are the same</p>
            <p id="same-files-text" className="mt-1 text-sm text-slate-600 dark:text-zinc-400">
              {SAME_FILES_MESSAGE.replace("Both files are the same. ", "")}
            </p>
            {distinct.length > 1 && (
              <p className="mt-2 break-words text-xs text-slate-500">{distinct.join(" and ")} have identical content.</p>
            )}
          </div>
          <button onClick={onClose} className="ghost-icon-button -mr-2 -mt-2 shrink-0" aria-label="Close">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="h-1 bg-amber-100 dark:bg-amber-400/10" aria-hidden>
          <div
            className="h-full bg-amber-500 ease-linear"
            style={{ width: draining ? "0%" : "100%", transitionProperty: "width", transitionDuration: draining ? `${SAME_FILES_POPUP_MS}ms` : "0ms" }}
          />
        </div>
      </div>
    </div>
  );
}
