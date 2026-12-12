"use client";

import { useQuery } from "@tanstack/react-query";
import { ArrowRight, CheckCircle2, Circle, Command, Lightbulb, Rocket, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useState } from "react";
import { api } from "@/lib/api";
import { onboardingProgress, onboardingSteps } from "@/lib/collaboration";
import { cn } from "@/lib/utils";

const DISMISSED_KEY = "ks_onboarding_dismissed";
const WELCOME_KEY = "ks_welcome_seen";

function useStoredFlag(key: string) {
  // null until read on the client, so nothing flashes on first paint.
  const [value, setValue] = useState<boolean | null>(null);
  useEffect(() => {
    try {
      setValue(window.localStorage.getItem(key) === "1");
    } catch {
      setValue(false);
    }
  }, [key]);
  const set = () => {
    setValue(true);
    try {
      window.localStorage.setItem(key, "1");
    } catch {
      // Hidden for this visit only.
    }
  };
  return [value, set] as const;
}

/** "Getting started": real progress from the documents, chats, knowledge bases and members the user has. */
export function GettingStarted({
  documents, chats, knowledgeBases, isAdmin,
}: { documents: number | null; chats: number | null; knowledgeBases: number | null; isAdmin: boolean }) {
  const [dismissed, dismiss] = useStoredFlag(DISMISSED_KEY);
  const headingId = useId();
  const members = useQuery({
    queryKey: ["onboarding-members"],
    queryFn: async () => {
      const data = (await api.get<{ total?: number; items?: unknown[] } | unknown[]>("/users/", { params: { limit: 2 } })).data;
      return Array.isArray(data) ? data.length : data.total ?? data.items?.length ?? 0;
    },
    enabled: isAdmin && dismissed === false,
    retry: false,
  });
  if (dismissed !== false) return null;

  const steps = onboardingSteps({ documents, chats, knowledgeBases, members: isAdmin ? members.data ?? null : null }, isAdmin);
  const progress = onboardingProgress(steps);
  const percent = Math.round((progress.done / progress.total) * 100);

  return (
    <section aria-labelledby={headingId} className="surface-card mb-6 animate-fade-up p-5">
      <div className="flex items-start gap-3">
        <span className="icon-chip"><Rocket className="h-5 w-5" aria-hidden="true" /></span>
        <div className="min-w-0 flex-1">
          <h2 id={headingId} className="font-semibold">{progress.complete ? "You're all set" : "Getting started"}</h2>
          <p className="muted">{progress.complete ? "Every step is done. Dismiss this checklist whenever you like." : `${progress.done} of ${progress.total} steps done`}</p>
        </div>
        <button type="button" onClick={dismiss} className="ghost-icon-button" aria-label="Dismiss the getting started checklist" title="Dismiss">
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      <div className="mt-4 h-1.5 overflow-hidden rounded-full bg-slate-100 dark:bg-white/[0.06]" role="progressbar" aria-label="Getting started progress" aria-valuemin={0} aria-valuemax={100} aria-valuenow={percent}>
        <div className="h-full rounded-full bg-gradient-to-r from-brand-500 to-cyan-400 transition-[width] duration-500" style={{ width: `${percent}%` }} />
      </div>
      <ol className="mt-4 grid gap-2 sm:grid-cols-2 xl:grid-cols-4">
        {steps.map((step) => (
          <li key={step.id}>
            <Link
              href={step.href}
              className={cn(
                "group flex h-full items-start gap-3 rounded-xl border p-3 transition",
                step.done
                  ? "border-emerald-200/80 bg-emerald-50/50 dark:border-emerald-400/20 dark:bg-emerald-400/[0.06]"
                  : "border-slate-200/80 hover:border-brand-200 hover:bg-brand-50/40 dark:border-white/[0.07] dark:hover:border-brand-400/30 dark:hover:bg-white/[0.03]",
              )}
            >
              {step.done ? (
                <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600 dark:text-emerald-400" aria-hidden="true" />
              ) : (
                <Circle className="mt-0.5 h-5 w-5 shrink-0 text-slate-500 dark:text-zinc-400" aria-hidden="true" />
              )}
              <span className="min-w-0 flex-1">
                <span className={cn("block text-sm font-medium", step.done && "text-slate-600 line-through decoration-emerald-500/60 dark:text-zinc-400")}>
                  {step.label}
                  <span className="sr-only">{step.done ? " (done)" : step.done === null ? " (checking)" : " (to do)"}</span>
                </span>
                <span className="mt-0.5 block text-xs leading-5 text-slate-600 dark:text-zinc-400">{step.description}</span>
              </span>
              {!step.done && <ArrowRight className="mt-0.5 h-4 w-4 shrink-0 text-slate-500 transition group-hover:translate-x-0.5 group-hover:text-brand-600" aria-hidden="true" />}
            </Link>
          </li>
        ))}
      </ol>
    </section>
  );
}

const TIPS = [
  { title: "Welcome to KnowledgeSphere AI", body: "Upload your documents, then ask questions in AI Chat: every answer cites the passages it comes from." },
  { title: "Jump anywhere with Ctrl+K", body: "The command palette finds pages, documents and chats, and can start a search or a question from what you type. Press ? to see every shortcut." },
  { title: "Work together", body: "Share a chat with colleagues, comment with @mentions, and flag wrong answers so administrators can correct them." },
];

/** A short first-visit tour; it never blocks the page (not a modal). */
export function WelcomeTips() {
  const [seen, markSeen] = useStoredFlag(WELCOME_KEY);
  const [index, setIndex] = useState(0);
  const headingId = useId();
  if (seen !== false) return null;
  const tip = TIPS[index];
  const last = index === TIPS.length - 1;
  return (
    <section aria-labelledby={headingId} aria-roledescription="tour" className="mb-6 animate-fade-up rounded-2xl border border-brand-200/80 bg-brand-50/70 p-4 dark:border-brand-400/25 dark:bg-brand-400/[0.08]">
      <div className="flex items-start gap-3">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-white text-brand-600 shadow-sm dark:bg-white/10 dark:text-brand-200">
          {index === 1 ? <Command className="h-4 w-4" aria-hidden="true" /> : <Lightbulb className="h-4 w-4" aria-hidden="true" />}
        </span>
        <div className="min-w-0 flex-1" aria-live="polite">
          <p className="text-xs font-medium text-brand-700 dark:text-brand-200">Tip {index + 1} of {TIPS.length}</p>
          <h2 id={headingId} className="mt-0.5 text-sm font-semibold text-slate-900 dark:text-white">{tip.title}</h2>
          <p className="mt-1 text-sm leading-6 text-slate-700 dark:text-zinc-300">{tip.body}</p>
        </div>
        <button type="button" onClick={markSeen} className="ghost-icon-button shrink-0" aria-label="Close the welcome tips">
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>
      <div className="mt-3 flex items-center justify-end gap-2">
        {index > 0 && <button type="button" className="secondary-button h-8 px-3" onClick={() => setIndex(index - 1)}>Back</button>}
        <button type="button" className="primary-button h-8 px-3" onClick={() => (last ? markSeen() : setIndex(index + 1))}>
          {last ? "Got it" : "Next tip"}
        </button>
      </div>
    </section>
  );
}
