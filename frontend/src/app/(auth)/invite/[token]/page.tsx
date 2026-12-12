"use client";

import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { Building2, CheckCircle2, Loader2, LogIn, LogOut, ShieldAlert, UserPlus } from "lucide-react";
import { api, getApiError, type InvitationPreview } from "@/lib/api";
import { useAuthStore } from "@/stores/auth";
import { AuthShell } from "@/components/auth/auth-shell";

export default function InvitePage() {
  const { token } = useParams<{ token: string }>();
  const router = useRouter();
  const user = useAuthStore((state) => state.user);
  const isInitialized = useAuthStore((state) => state.isInitialized);
  const initialize = useAuthStore((state) => state.initialize);
  const loadUser = useAuthStore((state) => state.loadUser);
  const logout = useAuthStore((state) => state.logout);
  const [preview, setPreview] = useState<InvitationPreview | null>(null);
  const [loadError, setLoadError] = useState("");
  const [error, setError] = useState("");
  const [accepting, setAccepting] = useState(false);
  const [accepted, setAccepted] = useState(false);

  useEffect(() => {
    void initialize();
  }, [initialize]);

  useEffect(() => {
    api.get<InvitationPreview>(`/organizations/invitations/${encodeURIComponent(token)}`)
      .then((response) => setPreview(response.data))
      .catch((caught) => setLoadError(getApiError(caught)));
  }, [token]);

  async function accept() {
    setError("");
    setAccepting(true);
    try {
      await api.post(`/organizations/invitations/${encodeURIComponent(token)}/accept`);
      await loadUser();
      setAccepted(true);
      window.setTimeout(() => router.replace("/dashboard"), 1200);
    } catch (caught) {
      setError(getApiError(caught));
    } finally {
      setAccepting(false);
    }
  }

  const here = `/invite/${encodeURIComponent(token)}`;
  const emailMatches = user && preview && user.email.toLowerCase() === preview.email.toLowerCase();

  return (
    <AuthShell>
      {!preview && !loadError && (
        <div className="flex flex-col items-center py-10 text-slate-400" role="status">
          <Loader2 className="h-6 w-6 animate-spin text-brand-300" />
          <p className="mt-3 text-sm">Opening your invitation…</p>
        </div>
      )}
      {loadError && (
        <div className="animate-fade-up text-center">
          <div className="mx-auto mb-5 flex h-14 w-14 items-center justify-center rounded-2xl bg-red-500/15 ring-1 ring-inset ring-red-300/20">
            <ShieldAlert className="h-7 w-7 text-red-300" />
          </div>
          <h2 className="text-2xl font-semibold tracking-tight text-white">Invitation unavailable</h2>
          <p className="mt-3 text-sm leading-6 text-slate-400">{loadError} Ask the person who invited you to send a new invitation.</p>
          <Link href="/login" className="secondary-button mt-6 h-11 w-full">Go to sign in</Link>
        </div>
      )}
      {preview && (
        <div className="animate-fade-up">
          <div className="mb-6 flex h-14 w-14 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-400/25 to-cyan-400/10 ring-1 ring-inset ring-brand-300/20">
            {accepted ? <CheckCircle2 className="h-7 w-7 text-emerald-300" /> : <Building2 className="h-7 w-7 text-brand-200" />}
          </div>
          <h2 className="text-[26px] font-semibold leading-tight tracking-tight text-white">
            {accepted ? `Welcome to ${preview.organization}` : <>Join <span className="gradient-text">{preview.organization}</span></>}
          </h2>
          <p className="mt-3 text-[15px] leading-6 text-slate-400">
            {preview.invited_by ? `${preview.invited_by} invited ` : "You've been invited, as "}
            <span className="font-medium text-slate-200">{preview.email}</span>
            {preview.invited_by ? " to join as " : " "}
            <span className="font-medium text-slate-200">{preview.role.toLowerCase()}</span>.
          </p>
          <p className="mt-1 text-xs text-slate-500">Expires {new Date(preview.expires_at).toLocaleDateString(undefined, { dateStyle: "medium" })}</p>
          {error && <div role="alert" className="mt-5 rounded-xl border border-red-400/25 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-200">{error}</div>}

          {accepted ? (
            <p className="mt-6 flex items-center gap-2 text-sm text-emerald-300"><Loader2 className="h-4 w-4 animate-spin" />Taking you to your workspace…</p>
          ) : !isInitialized ? (
            <div className="mt-7 h-12 animate-pulse rounded-xl bg-white/[0.06]" />
          ) : user && emailMatches ? (
            <>
              <button onClick={() => void accept()} disabled={accepting} className="primary-button mt-7 h-12 w-full text-[15px] font-semibold">
                {accepting ? <Loader2 className="h-4 w-4 animate-spin" /> : "Accept invitation"}
              </button>
              <p className="mt-3 text-center text-xs text-slate-500">Documents and chats you created on your own move into the organization.</p>
            </>
          ) : user ? (
            <div className="mt-7 rounded-xl border border-amber-300/25 bg-amber-400/10 p-4 text-sm text-amber-100">
              You&apos;re signed in as <span className="font-medium">{user.email}</span>, but this invitation is for <span className="font-medium">{preview.email}</span>.
              <button
                onClick={async () => { await logout(); router.replace(`/login?next=${encodeURIComponent(here)}`); }}
                className="secondary-button mt-3 h-10 w-full !border-white/15 !bg-white/5 !text-white"
              >
                <LogOut className="h-4 w-4" />Sign out and switch account
              </button>
            </div>
          ) : preview.has_account ? (
            <Link href={`/login?next=${encodeURIComponent(here)}`} className="primary-button mt-7 h-12 w-full text-[15px] font-semibold">
              <LogIn className="h-4 w-4" />Sign in to accept
            </Link>
          ) : (
            <Link href={`/register?invite=${encodeURIComponent(token)}&email=${encodeURIComponent(preview.email)}`} className="primary-button mt-7 h-12 w-full text-[15px] font-semibold">
              <UserPlus className="h-4 w-4" />Create your account
            </Link>
          )}
        </div>
      )}
    </AuthShell>
  );
}
