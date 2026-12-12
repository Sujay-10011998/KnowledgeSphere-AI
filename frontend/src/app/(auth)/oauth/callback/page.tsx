"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { Loader2 } from "lucide-react";
import { getApiError } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import { AuthShell } from "@/components/auth/auth-shell";

export default function OAuthCallbackPage() {
  const router = useRouter();
  const completeOAuth = useAuthStore((state) => state.completeOAuth);
  const [error, setError] = useState("");
  const started = useRef(false);

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const currentUrl = new URL(window.location.href);
    const code = currentUrl.searchParams.get("code");
    window.history.replaceState(window.history.state, "", currentUrl.pathname);

    if (!code) {
      setError("The sign-in response is missing its one-time code.");
      return;
    }

    void completeOAuth(code)
      .then(() => router.replace("/dashboard"))
      .catch((caught: unknown) => setError(getApiError(caught)));
  }, [completeOAuth, router]);

  return (
    <AuthShell>
      <section className="text-center">
        {error ? (
          <div className="animate-fade-up">
            <h1 className="text-xl font-semibold text-white">Sign-in could not be completed</h1>
            <p role="alert" className="mt-3 text-sm text-red-300">{error}</p>
            <Link href="/login" className="primary-button mt-7 h-11 w-full">Return to sign in</Link>
          </div>
        ) : (
          <>
            <div className="relative mx-auto h-16 w-16">
              <span className="absolute inset-0 animate-pulse-ring rounded-full bg-brand-400/40" />
              <div className="relative flex h-16 w-16 items-center justify-center rounded-full bg-gradient-to-br from-brand-400 via-violet-500 to-cyan-400 shadow-glow-lg">
                <Loader2 aria-hidden="true" className="h-7 w-7 animate-spin text-white" />
              </div>
            </div>
            <h1 className="mt-6 text-xl font-semibold text-white">Completing sign-in</h1>
            <p className="mt-2 text-sm text-slate-400">Securely connecting your account…</p>
          </>
        )}
      </section>
    </AuthShell>
  );
}
