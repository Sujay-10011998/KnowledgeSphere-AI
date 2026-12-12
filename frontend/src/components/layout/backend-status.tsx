"use client";

import { RefreshCw, WifiOff } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { API_URL } from "@/lib/api";

const HEALTHY_INTERVAL_MS = 60_000;
const DOWN_INTERVAL_MS = 5_000;

async function backendReachable(): Promise<boolean> {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 6000);
  try {
    const response = await fetch(`${API_URL}/health`, { cache: "no-store", signal: controller.signal });
    return response.ok;
  } catch {
    return false;
  } finally {
    window.clearTimeout(timer);
  }
}

/**
 * A banner shown while the API server can't be reached. Checks /health
 * every minute, every few seconds while it is down, and when the tab
 * regains focus or the browser comes back online.
 */
export function BackendStatusBanner() {
  const [down, setDown] = useState(false);
  const [checking, setChecking] = useState(false);
  const downRef = useRef(false);

  const check = useCallback(async () => {
    setChecking(true);
    const ok = await backendReachable();
    // Two failures in a row before showing the banner: a single blip
    // (e.g. the dev server reloading) shouldn't flash it.
    const confirmedDown = !ok && (downRef.current || !(await backendReachable()));
    downRef.current = confirmedDown;
    setDown(confirmedDown);
    setChecking(false);
  }, []);

  useEffect(() => {
    let timer: number | undefined;
    let cancelled = false;
    const loop = async () => {
      await check();
      if (!cancelled) timer = window.setTimeout(loop, downRef.current ? DOWN_INTERVAL_MS : HEALTHY_INTERVAL_MS);
    };
    void loop();
    const recheck = () => { if (document.visibilityState === "visible") void check(); };
    const offline = () => { downRef.current = true; setDown(true); };
    window.addEventListener("online", recheck);
    window.addEventListener("offline", offline);
    document.addEventListener("visibilitychange", recheck);
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
      window.removeEventListener("online", recheck);
      window.removeEventListener("offline", offline);
      document.removeEventListener("visibilitychange", recheck);
    };
  }, [check]);

  if (!down) return null;
  return (
    <div role="alert" className="sticky top-0 z-[70] flex print:hidden animate-fade-in items-center justify-center gap-3 bg-gradient-to-r from-amber-500 to-orange-500 px-4 py-2 text-sm font-medium text-white shadow-md">
      <WifiOff className="h-4 w-4 shrink-0" />
      <span className="min-w-0">Can&apos;t reach the KnowledgeSphere server. Changes won&apos;t be saved until the connection is back.</span>
      <button
        onClick={() => void check()}
        disabled={checking}
        className="inline-flex shrink-0 items-center gap-1.5 rounded-lg bg-white/20 px-2.5 py-1 text-xs font-semibold transition hover:bg-white/30 disabled:opacity-70"
      >
        <RefreshCw className={`h-3.5 w-3.5 ${checking ? "animate-spin" : ""}`} />Retry
      </button>
    </div>
  );
}
