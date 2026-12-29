"use client";

import { FileText, ShieldCheck, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";

const TERMS = [
  {
    title: "Using KnowledgeSphere",
    body: "These terms apply when you access KnowledgeSphere AI and its document, knowledge base, search, chat, and workspace features. By using the service, you agree to use it lawfully and follow your organization’s policies. Your organization’s agreement may add to or replace these terms.",
  },
  {
    title: "Your account and workspace",
    body: "Keep your sign-in credentials secure and use only workspaces you are authorized to access. You are responsible for activity under your account. Workspace administrators may manage membership, permissions, and shared content.",
  },
  {
    title: "Documents and other content",
    body: "You and your organization retain rights to content you provide. You must have the rights and permissions needed to upload, process, and share that content. Use the service only with information you are authorized to use and disclose.",
  },
  {
    title: "Potential benefits of AI",
    body: "AI can help search large document collections, summarize material, surface relevant passages, and reduce repetitive work. These tools are intended to support your work and help you find information more efficiently, not replace your expertise or review.",
  },
  {
    title: "Risks and limitations of AI",
    body: "AI may produce incorrect, incomplete, outdated, biased, or misleading responses, and may miss context or cite sources imperfectly. Results depend on the content available to the system. Verify answers and cited sources before relying on them; do not treat AI output as professional advice or the sole basis for important decisions.",
  },
  {
    title: "Responsible use and security",
    body: "Do not use the service to break the law, violate another person’s rights, access data without permission, bypass security controls, introduce malicious code, or interfere with the service. Tell your organization’s administrator if you suspect unauthorized account or workspace access.",
  },
  {
    title: "Connected services",
    body: "If you connect an external provider, you confirm that you are authorized to do so. Those providers may have their own terms, privacy practices, and availability, which apply to your use of them.",
  },
  {
    title: "Availability and updates",
    body: "Features may change as the service is maintained and improved. We may temporarily limit access for maintenance, security, or operational reasons. We may update these terms; the latest version will be shown here.",
  },
  {
    title: "Service limitations",
    body: "The service and AI results are provided as available. We do not promise uninterrupted operation or error-free AI output. Nothing in these terms limits rights that cannot be limited under applicable law.",
  },
];

export default function TermsAndConditions() {
  const [open, setOpen] = useState(false);
  const panelRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (event: MouseEvent) => {
      if (panelRef.current && !panelRef.current.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setOpen(false);
        panelRef.current?.querySelector<HTMLButtonElement>("button[aria-haspopup='dialog']")?.focus();
      }
    };
    document.addEventListener("mousedown", onPointer);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onPointer);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={panelRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((value) => !value)}
        className="flex h-9 w-9 items-center justify-center rounded-xl border border-slate-200/80 bg-white/70 text-slate-600 transition hover:border-brand-200 hover:text-brand-600 dark:border-white/10 dark:bg-white/[0.03] dark:text-zinc-300 dark:hover:text-brand-300"
        aria-label="Terms and conditions"
        aria-expanded={open}
        aria-haspopup="dialog"
      >
        <FileText className="h-4 w-4" aria-hidden="true" />
      </button>
      {open && (
        <div
          role="dialog"
          aria-label="Terms and conditions"
          className="surface-card modal-panel absolute right-0 top-11 z-50 w-[min(38rem,calc(100vw-2rem))] overflow-hidden !bg-white/95 dark:!bg-[#0e1018]/95"
        >
          <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-4 py-3 dark:border-white/[0.06]">
            <div className="flex min-w-0 items-center gap-3">
              <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-brand-500/10 text-brand-600 dark:text-brand-300">
                <ShieldCheck className="h-4 w-4" aria-hidden="true" />
              </span>
              <div className="min-w-0">
                <h2 className="truncate text-sm font-semibold">Terms &amp; Conditions</h2>
                <p className="text-xs text-slate-500 dark:text-zinc-400">KnowledgeSphere AI · Last updated December 2026</p>
              </div>
            </div>
            <button type="button" onClick={() => setOpen(false)} className="ghost-icon-button" aria-label="Close terms and conditions">
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          <div className="max-h-[min(70vh,38rem)] space-y-4 overflow-y-auto p-4">
            <div className="rounded-xl border border-brand-200/70 bg-gradient-to-r from-brand-500/[0.08] via-violet-500/[0.06] to-cyan-500/[0.08] p-3 dark:border-brand-400/15">
              <p className="text-sm leading-6 text-slate-700 dark:text-zinc-300">
                These terms explain the basics of using KnowledgeSphere to work with your organization’s documents and AI-powered knowledge tools.
              </p>
            </div>
            {TERMS.map((term, index) => (
              <section key={term.title} className="rounded-xl border border-slate-200/80 p-3.5 dark:border-white/[0.07]">
                <h3 className="text-sm font-semibold text-slate-800 dark:text-zinc-100">
                  <span className="mr-2 font-mono text-xs text-brand-600 dark:text-brand-300">{String(index + 1).padStart(2, "0")}</span>
                  {term.title}
                </h3>
                <p className="mt-1.5 text-xs leading-5 text-slate-600 dark:text-zinc-400">{term.body}</p>
              </section>
            ))}
            <p className="px-1 text-[11px] leading-5 text-slate-500 dark:text-zinc-500">
              This summary is general product guidance and is not legal advice. Organization-specific agreements may apply.
            </p>
          </div>
        </div>
      )}
    </div>
  );
}
