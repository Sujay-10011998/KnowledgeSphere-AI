"use client";

import { useEffect, useState, type ReactNode } from "react";
import { Lock, MessagesSquare, Search, ShieldCheck, Sparkles } from "lucide-react";
import { KnowledgeVisual } from "@/components/auth/knowledge-visual";

const rotatingWords = ["answers", "insights", "decisions", "action"];

const features = [
  { icon: MessagesSquare, title: "Grounded AI chat", text: "Answers backed by citations from your documents." },
  { icon: Search, title: "Hybrid search", text: "Semantic meaning and exact keywords, together." },
  { icon: Lock, title: "Enterprise access", text: "Role-based workspaces with a full audit trail." },
];

export function BrandMark({ compact = false }: { compact?: boolean }) {
  return (
    <div className="flex items-center gap-3">
      <div className="relative flex h-10 w-10 items-center justify-center rounded-xl bg-gradient-to-br from-brand-400 via-violet-500 to-cyan-400 shadow-glow">
        <Sparkles className="h-5 w-5 text-white" />
      </div>
      {!compact && <span className="text-[17px] font-semibold tracking-tight text-white">KnowledgeSphere AI</span>}
    </div>
  );
}

function RotatingWord() {
  const [index, setIndex] = useState(0);
  useEffect(() => {
    const timer = window.setInterval(() => setIndex((value) => (value + 1) % rotatingWords.length), 2600);
    return () => window.clearInterval(timer);
  }, []);
  return (
    // The keyed wrapper animates in; the inner span owns the gradient. Keeping
    // transform and background-clip:text on separate elements renders reliably.
    <span key={index} className="inline-block animate-fade-up">
      <span className="gradient-text">{rotatingWords[index]}</span>
    </span>
  );
}

/** Immersive dark layout shared by sign-in, sign-up, password reset and OAuth. */
export function AuthShell({ children }: { children: ReactNode }) {
  return (
    <main className="relative min-h-screen overflow-hidden bg-ink text-white">
      {/* Animated aurora background */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0">
        <div className="absolute -left-[10%] -top-[20%] h-[60vmax] w-[60vmax] animate-aurora rounded-full bg-brand-600/30 blur-[120px]" />
        <div className="absolute -bottom-[25%] left-[25%] h-[55vmax] w-[55vmax] animate-aurora-slow rounded-full bg-cyan-500/15 blur-[120px]" />
        <div className="absolute -right-[15%] top-[10%] h-[45vmax] w-[45vmax] animate-aurora rounded-full bg-fuchsia-600/15 blur-[120px] [animation-delay:-8s]" />
        <div className="bg-grid mask-radial absolute inset-0 opacity-60" />
      </div>

      <div className="relative z-10 mx-auto grid min-h-screen max-w-[1440px] grid-cols-1 lg:grid-cols-[1.25fr_1fr]">
        {/* Story / brand panel */}
        <section className="hidden flex-col justify-between px-12 py-11 lg:flex xl:px-16">
          <div className="animate-fade-in"><BrandMark /></div>

          <div>
            <div className="max-w-2xl animate-fade-up">
              <div className="inline-flex items-center gap-2 rounded-full border border-white/10 bg-white/[0.05] px-3.5 py-1.5 text-xs font-medium text-brand-100 backdrop-blur">
                <ShieldCheck className="h-3.5 w-3.5 text-cyan-300" />
                Enterprise knowledge intelligence
              </div>
              <h1 className="mt-6 text-[clamp(2.2rem,3.1vw,3.4rem)] font-semibold leading-[1.08] tracking-[-0.035em]">
                Turn your organization&apos;s knowledge into <RotatingWord />
              </h1>
              <p className="mt-5 max-w-lg text-[17px] leading-8 text-slate-300/80">
                Secure search, document intelligence and grounded AI conversations across every workspace.
              </p>
            </div>
            <div className="mt-8 grid items-center gap-8 xl:grid-cols-[minmax(0,1fr)_auto]">
              <ul className="stagger grid gap-4">
                {features.map(({ icon: Icon, title, text }) => (
                  <li key={title} className="flex items-start gap-3.5">
                    <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/10 bg-white/[0.05] backdrop-blur">
                      <Icon className="h-[18px] w-[18px] text-brand-200" />
                    </span>
                    <span>
                      <span className="block text-sm font-semibold text-white">{title}</span>
                      <span className="block text-sm text-slate-400">{text}</span>
                    </span>
                  </li>
                ))}
              </ul>
              <KnowledgeVisual className="mx-auto hidden w-[min(24vw,330px)] animate-fade-in xl:block" />
            </div>
          </div>

          <p className="text-xs text-slate-500" suppressHydrationWarning>©{new Date().getFullYear()} KnowledgeSphere AI · Your data stays inside your organization.</p>
        </section>

        {/* Form panel */}
        <section className="flex items-center justify-center px-5 py-10 sm:px-10">
          <div className="w-full max-w-[440px] animate-scale-in">
            <div className="mb-8 flex justify-center lg:hidden"><BrandMark /></div>
            <div className="relative rounded-[28px] bg-gradient-to-b from-white/15 via-white/[0.04] to-white/[0.02] p-px shadow-[0_30px_80px_-20px_rgba(0,0,0,.7)]">
              <div className="rounded-[27px] bg-[#0b0c1d]/85 px-6 py-8 backdrop-blur-2xl sm:px-9 sm:py-10">
                {children}
              </div>
            </div>
          </div>
        </section>
      </div>
    </main>
  );
}
