"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { ArrowLeft, CheckCircle2, Eye, EyeOff, KeyRound, Loader2, ShieldAlert } from "lucide-react";
import { api, getApiError } from "@/lib/api";
import { passwordRules, passwordProblem } from "@/lib/password";
import { AuthShell } from "@/components/auth/auth-shell";
import { PasswordRuleChips } from "@/components/auth/password-rules";

type Stage = { kind: "checking" } | { kind: "invalid"; message: string } | { kind: "form"; email: string } | { kind: "done"; message: string };

export default function ResetPasswordPage() {
  const router = useRouter();
  const [token, setToken] = useState("");
  const [stage, setStage] = useState<Stage>({ kind: "checking" });
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [show, setShow] = useState(false);
  const [error, setError] = useState("");
  const [pending, setPending] = useState(false);

  useEffect(() => {
    const value = new URLSearchParams(window.location.search).get("token") ?? "";
    // Keep the token out of the address bar (and browser history) once read.
    window.history.replaceState(null, "", window.location.pathname);
    setToken(value);
    if (!value) {
      setStage({ kind: "invalid", message: "This page needs the link from your password reset email." });
      return;
    }
    api.post<{ valid: boolean; email: string }>("/auth/reset-password/verify", { token: value })
      .then((response) => setStage({ kind: "form", email: response.data.email }))
      .catch((caught) => setStage({ kind: "invalid", message: getApiError(caught) }));
  }, []);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    const problem = passwordProblem(password);
    if (problem) return setError(problem);
    if (password !== confirm) return setError("Passwords do not match.");
    setError("");
    setPending(true);
    try {
      const response = await api.post<{ detail: string }>("/auth/reset-password", { token, new_password: password });
      setStage({ kind: "done", message: response.data.detail });
    } catch (caught) {
      setError(getApiError(caught));
    } finally {
      setPending(false);
    }
  }

  return (
    <AuthShell>
      {stage.kind === "checking" && (
        <div className="flex flex-col items-center py-10 text-slate-400" role="status">
          <Loader2 className="h-6 w-6 animate-spin text-brand-300" />
          <p className="mt-3 text-sm">Checking your reset link…</p>
        </div>
      )}
      {stage.kind === "invalid" && (
        <div className="animate-fade-up text-center">
          <div className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-2xl bg-red-500/15 ring-1 ring-inset ring-red-300/20">
            <ShieldAlert className="h-7 w-7 text-red-300" />
          </div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">Link can&apos;t be used</h2>
          <p className="mt-3 text-sm leading-6 text-slate-400">{stage.message}</p>
          <Link href="/forgot-password" className="primary-button mt-6 h-11 w-full">Request a new link</Link>
        </div>
      )}
      {stage.kind === "done" && (
        <div className="animate-fade-up text-center">
          <div className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-emerald-400/25 to-cyan-400/10 ring-1 ring-inset ring-emerald-300/20">
            <CheckCircle2 className="h-7 w-7 text-emerald-300" />
          </div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">Password updated</h2>
          <p className="mt-3 text-sm leading-6 text-slate-400">{stage.message} You&apos;ve been signed out on your other devices.</p>
          <button onClick={() => router.replace("/login")} className="primary-button mt-6 h-11 w-full">Sign in</button>
        </div>
      )}
      {stage.kind === "form" && (
        <form onSubmit={submit} noValidate className="animate-fade-up">
          <h2 className="text-[28px] font-semibold tracking-tight text-white">Choose a new password</h2>
          <p className="mt-2 text-[15px] text-slate-400">For <span className="font-medium text-slate-200">{stage.email}</span></p>
          {error && <div role="alert" className="mt-5 animate-fade-in rounded-xl border border-red-400/25 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-200">{error}</div>}
          <label htmlFor="new-password" className="auth-label mt-7">New password</label>
          <div className="group relative">
            <KeyRound aria-hidden="true" className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-slate-500 transition group-focus-within:text-brand-300" />
            <input id="new-password" type={show ? "text" : "password"} value={password} onChange={(event) => setPassword(event.target.value)} autoComplete="new-password" className="auth-field pl-11 pr-12" placeholder="At least 8 characters" />
            <button type="button" onClick={() => setShow((value) => !value)} className="absolute right-3 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-slate-500 transition hover:bg-white/5 hover:text-white" aria-label={show ? "Hide password" : "Show password"}>
              {show ? <EyeOff className="h-[18px] w-[18px]" /> : <Eye className="h-[18px] w-[18px]" />}
            </button>
          </div>
          <PasswordRuleChips password={password} rules={passwordRules} />
          <label htmlFor="confirm-password" className="auth-label mt-5">Confirm password</label>
          <input id="confirm-password" type={show ? "text" : "password"} value={confirm} onChange={(event) => setConfirm(event.target.value)} autoComplete="new-password" className="auth-field" placeholder="Repeat the new password" />
          <button type="submit" disabled={pending} className="primary-button mt-6 h-12 w-full text-[15px] font-semibold">
            {pending ? <Loader2 className="h-4 w-4 animate-spin" /> : "Update password"}
          </button>
          <Link href="/login" className="mt-7 flex items-center justify-center gap-1.5 text-sm font-medium text-brand-300 transition hover:text-white">
            <ArrowLeft className="h-4 w-4" />Back to sign in
          </Link>
        </form>
      )}
    </AuthShell>
  );
}
