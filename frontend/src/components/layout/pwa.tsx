"use client";

import { useEffect, useSyncExternalStore } from "react";

/** Chrome / Edge / Android: the deferred "install app" prompt. */
type InstallPromptEvent = Event & {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
};

let deferred: InstallPromptEvent | null = null;
const listeners = new Set<() => void>();
const emit = () => listeners.forEach((listener) => listener());

function subscribe(listener: () => void) {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

/** Whether the browser offered to install the app; `install()` shows its prompt. */
export function useInstallPrompt() {
  const available = useSyncExternalStore(subscribe, () => deferred !== null, () => false);
  return {
    canInstall: available,
    install: async () => {
      const event = deferred;
      if (!event) return false;
      deferred = null;
      emit();
      await event.prompt();
      const choice = await event.userChoice.catch(() => ({ outcome: "dismissed" as const }));
      return choice.outcome === "accepted";
    },
  };
}

/**
 * Mounted once in the root layout: registers the service worker (production
 * builds only, so the dev server is never served stale assets) and keeps the
 * install prompt for the "Install app" button.
 */
export function PwaSupport() {
  useEffect(() => {
    const onPrompt = (event: Event) => {
      event.preventDefault();
      deferred = event as InstallPromptEvent;
      emit();
    };
    const onInstalled = () => {
      deferred = null;
      emit();
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);

    if ("serviceWorker" in navigator && process.env.NODE_ENV === "production" && window.isSecureContext) {
      const register = () => {
        navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => {
          // Optional: the app works the same without it.
        });
      };
      if (document.readyState === "complete") register();
      else window.addEventListener("load", register, { once: true });
    }
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);
  return null;
}
