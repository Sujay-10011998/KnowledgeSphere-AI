"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { cn } from "@/lib/utils";

const FOCUSABLE = [
  "a[href]", "area[href]", "button:not([disabled])", "input:not([disabled]):not([type='hidden'])",
  "select:not([disabled])", "textarea:not([disabled])", "iframe", "[tabindex]:not([tabindex='-1'])", "[contenteditable='true']",
].join(",");

function focusables(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (element) => !element.hasAttribute("inert") && element.getClientRects().length > 0,
  );
}

/**
 * Keep keyboard focus inside `ref` while `active`: Tab and Shift+Tab cycle,
 * Escape calls `onEscape`, and focus returns to where it was on close.
 */
export function useFocusTrap(ref: RefObject<HTMLElement | null>, active: boolean, onEscape?: () => void, initialFocus?: RefObject<HTMLElement | null>) {
  const escapeRef = useRef(onEscape);
  escapeRef.current = onEscape;

  useEffect(() => {
    if (!active) return;
    const container = ref.current;
    if (!container) return;
    const previous = document.activeElement as HTMLElement | null;
    const target = initialFocus?.current ?? container.querySelector<HTMLElement>("[data-autofocus]") ?? focusables(container)[0] ?? container;
    // After paint, so elements that mount with the dialog can take focus.
    const frame = window.requestAnimationFrame(() => target.focus({ preventScroll: true }));

    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && escapeRef.current) {
        event.stopPropagation();
        event.preventDefault();
        escapeRef.current();
        return;
      }
      if (event.key !== "Tab") return;
      const items = focusables(container);
      if (items.length === 0) {
        event.preventDefault();
        container.focus();
        return;
      }
      const first = items[0];
      const last = items[items.length - 1];
      const current = document.activeElement;
      if (event.shiftKey && (current === first || !container.contains(current))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (current === last || !container.contains(current))) {
        event.preventDefault();
        first.focus();
      }
    };
    container.addEventListener("keydown", onKeyDown);
    return () => {
      window.cancelAnimationFrame(frame);
      container.removeEventListener("keydown", onKeyDown);
      if (previous && document.contains(previous)) previous.focus({ preventScroll: true });
    };
  }, [active, initialFocus, ref]);
}

type DialogProps = {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  footer?: ReactNode;
  /** Tailwind max-width class of the panel. */
  size?: "sm" | "md" | "lg" | "xl";
  /** Show as a drawer from the right (comments, details) instead of a centered dialog. */
  variant?: "center" | "drawer";
  initialFocus?: RefObject<HTMLElement | null>;
  className?: string;
};

const SIZES = { sm: "max-w-sm", md: "max-w-lg", lg: "max-w-2xl", xl: "max-w-4xl" };

/** Modal dialog: aria-modal, labelled by its title, focus trapped, closes on Escape and backdrop click. */
export function Dialog({ open, onClose, title, description, children, footer, size = "md", variant = "center", initialFocus, className }: DialogProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descriptionId = useId();
  useFocusTrap(panelRef, open, onClose, initialFocus);

  useEffect(() => {
    if (!open) return;
    const overflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = overflow;
    };
  }, [open]);

  if (!open || typeof document === "undefined") return null;
  const drawer = variant === "drawer";
  return createPortal(
    <div
      className={cn(
        "fixed inset-0 z-[70] flex animate-fade-in bg-slate-950/50 backdrop-blur-sm",
        drawer ? "justify-end" : "items-end justify-center p-0 sm:items-center sm:p-4",
      )}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={description ? descriptionId : undefined}
        tabIndex={-1}
        className={cn(
          "surface-card modal-panel flex w-full flex-col !bg-white/95 outline-none dark:!bg-[#0e1018]/95",
          drawer
            ? "h-full max-w-md rounded-none rounded-l-2xl sm:max-w-lg"
            : cn("max-h-[90vh] rounded-b-none sm:rounded-2xl", SIZES[size]),
          className,
        )}
      >
        <div className="flex items-start gap-3 border-b border-slate-100 px-5 py-4 dark:border-white/[0.06]">
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-base font-semibold">{title}</h2>
            {description && <p id={descriptionId} className="mt-1 text-sm text-slate-600 dark:text-zinc-400">{description}</p>}
          </div>
          <button type="button" onClick={onClose} className="ghost-icon-button -mr-1 shrink-0" aria-label="Close dialog">
            <X className="h-4 w-4" />
          </button>
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">{children}</div>
        {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-slate-100 px-5 py-3 dark:border-white/[0.06]">{footer}</div>}
      </div>
    </div>,
    document.body,
  );
}
