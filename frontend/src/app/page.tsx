"use client";

import Link, { useLinkStatus } from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, type ReactNode } from "react";
import { ArrowRight, FileSearch, Loader2, MessageSquareText, ShieldCheck } from "lucide-react";
import { BrandBackdrop, BrandMark } from "@/components/ui/brand-splash";
import { SiteFooter } from "@/components/ui/site-footer";
import { useAuthStore } from "@/stores/auth";

const HIGHLIGHTS = [
  { icon: FileSearch, label: "Search every document" },
  { icon: MessageSquareText, label: "Answers with citations" },
  { icon: ShieldCheck, label: "Access by role" },
];

/** Inside a Link: a spinner from the moment it is clicked until the next page shows. */
function PendingIcon({ idle = <ArrowRight aria-hidden="true" className="h-4 w-4 transition-transform group-hover:translate-x-1" /> }: { idle?: ReactNode }) {
  const { pending } = useLinkStatus();
  return pending ? <Loader2 aria-hidden="true" className="h-4 w-4 animate-spin" /> : idle;
}

/**
 * Landing page: the brand animation keeps running and visitors choose where to
 * go. Signed-out visitors get "Sign in"; a restored session gets "Open dashboard".
 */
export default function LandingPage() {
  const initialize = useAuthStore((state) => state.initialize);
  const signedIn = useAuthStore((state) => state.isInitialized && Boolean(state.accessToken));

  const router = useRouter();

  useEffect(() => {
    void initialize();
  }, [initialize]);

  // Load the pages behind the buttons while the visitor reads, so a click
  // opens them instantly (Link only prefetches in production builds).
  useEffect(() => {
    for (const href of ["/login", "/register", "/dashboard"]) router.prefetch(href);
  }, [router]);

  return (
    <main className="relative flex min-h-screen flex-col items-center justify-center overflow-hidden px-6 pb-24 pt-16 supports-[height:100dvh]:min-h-[100dvh]">
      <BrandBackdrop />

      <div className="relative flex w-full max-w-xl flex-col items-center text-center">
        <BrandMark />

        <div className="mt-9 flex w-full animate-fade-up flex-col items-center justify-center gap-3 [animation-delay:.5s] sm:flex-row">
          {signedIn ? (
            <Link href="/dashboard" className="primary-button group h-12 w-full px-7 text-[15px] font-semibold sm:w-auto">
              Open dashboard <PendingIcon />
            </Link>
          ) : (
            <>
              <Link href="/login" className="primary-button group h-12 w-full px-7 text-[15px] font-semibold sm:w-auto">
                Sign in <PendingIcon />
              </Link>
              <Link href="/register" className="secondary-button group h-12 w-full px-7 text-[15px] sm:w-auto">
                Create an account <PendingIcon idle={null} />
              </Link>
            </>
          )}
        </div>

        <ul className="mt-10 flex animate-fade-in flex-wrap items-center justify-center gap-2 [animation-delay:.8s]">
          {HIGHLIGHTS.map(({ icon: Icon, label }) => (
            <li
              key={label}
              className="flex items-center gap-1.5 rounded-full border border-slate-200/80 bg-white/60 px-3 py-1.5 text-xs text-slate-600 backdrop-blur dark:border-white/10 dark:bg-white/[0.04] dark:text-zinc-300"
            >
              <Icon aria-hidden="true" className="h-3.5 w-3.5 text-brand-500 dark:text-brand-300" />
              {label}
            </li>
          ))}
        </ul>
      </div>

      <SiteFooter className="absolute inset-x-0 bottom-0 mx-auto max-w-5xl animate-fade-in px-6 py-5 [animation-delay:1s]" />
    </main>
  );
}
