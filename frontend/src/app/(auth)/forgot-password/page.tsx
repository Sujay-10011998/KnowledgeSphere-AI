"use client";

import Link from "next/link";
import { useState } from "react";
import { ArrowLeft, Loader2, Mail, MailCheck } from "lucide-react";
import { api, getApiError } from "@/lib/api";
import { AuthShell } from "@/components/auth/auth-shell";

export default function ForgotPasswordPage() {
  const [email, setEmail] = useState("");
  const [sentTo, setSentTo] = useState("");
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    setPending(true);
    try {
      const response = await api.post<{ detail: string }>("/auth/forgot-password", { email: email.trim() });
      setMessage(response.data.detail);
      setSentTo(email.trim());
    } catch (caught) {
      setError(getApiError(caught));
    } finally {
      setPending(false);
    }
  }

  return (
    <AuthShell>
      <form onSubmit={submit} noValidate>
        {sentTo ? (
          <div className="animate-fade-up text-center">
            <div className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-400/25 to-cyan-400/10 ring-1 ring-inset ring-emerald-300/20">
              <MailCheck className="h-7 w-7 text-emerald-300" />
            </div>
            <h2 className="text-2xl font-semibold tracking-tight text-white">Check your inbox</h2>
            <p className="mt-3 text-sm leading-6 text-slate-400">{message}</p>
            <p className="mt-2 text-sm text-slate-500">Sent to <span className="font-medium text-slate-300">{sentTo}</span>. Check your spam folder if it doesn&apos;t arrive in a few minutes.</p>
            <button type="button" onClick={() => setSentTo("")} className="mt-6 text-sm font-medium text-brand-300 transition hover:text-white">
              Use a different email
            </button>
          </div>
        ) : (
          <>
            <h2 className="text-[28px] font-semibold tracking-tight text-white">Reset your password</h2>
            <p className="mt-2 text-[15px] text-slate-400">Enter your account email and we&apos;ll send you a link to choose a new password.</p>
            {error && <div role="alert" className="mt-5 animate-fade-in rounded-xl border border-red-400/25 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-200">{error}</div>}
            <label htmlFor="reset-email" className="auth-label mt-7">Email</label>
            <div className="group relative">
              <Mail aria-hidden="true" className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-slate-500 transition group-focus-within:text-brand-300" />
              <input
                id="reset-email"
                value={email}
                onChange={(event) => setEmail(event.target.value)}
                className="auth-field pl-11"
                type="email"
                required
                autoComplete="email"
                placeholder="name@company.com"
              />
            </div>
            <button type="submit" disabled={pending || !/^\S+@\S+\.\S+$/.test(email.trim())} className="primary-button mt-6 h-12 w-full text-[15px] font-semibold">
              {pending ? <Loader2 className="h-4 w-4 animate-spin" /> : "Send reset link"}
            </button>
          </>
        )}
        <Link href="/login" className="mt-7 flex items-center justify-center gap-1.5 text-sm font-medium text-brand-300 transition hover:text-white">
          <ArrowLeft className="h-4 w-4" />Back to sign in
        </Link>
      </form>
    </AuthShell>
  );
}
