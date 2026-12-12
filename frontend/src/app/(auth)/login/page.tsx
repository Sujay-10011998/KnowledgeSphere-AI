"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { ArrowRight, Eye, EyeOff, KeyRound, Loader2, Mail } from "lucide-react";
import { useAuthStore } from "@/stores/auth";
import { API_URL, getApiError, getApiStatus } from "@/lib/api";
import { safeNextPath } from "@/lib/navigation";
import { AuthShell } from "@/components/auth/auth-shell";

const schema = z.object({
  email: z.string().email("Enter a valid email address"),
  password: z.string().min(1, "Password is required"),
  remember: z.boolean().optional(),
});
type FormValues = z.infer<typeof schema>;

// Brand marks inlined from simple-icons (CC0). Importing the package pulls in
// every brand icon it ships (~5.5 MB in development) for these two paths.
const siGoogle = {
  hex: "4285F4",
  path: "M12.48 10.92v3.28h7.84c-.24 1.84-.853 3.187-1.787 4.133-1.147 1.147-2.933 2.4-6.053 2.4-4.827 0-8.6-3.893-8.6-8.72s3.773-8.72 8.6-8.72c2.6 0 4.507 1.027 5.907 2.347l2.307-2.307C18.747 1.44 16.133 0 12.48 0 5.867 0 .307 5.387.307 12s5.56 12 12.173 12c3.573 0 6.267-1.173 8.373-3.36 2.16-2.16 2.84-5.213 2.84-7.667 0-.76-.053-1.467-.173-2.053H12.48z",
};
const siGithub = {
  hex: "181717",
  path: "M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12",
};

const oauthProviders = [
  { id: "google", name: "Google", icon: siGoogle },
  { id: "microsoft", name: "Microsoft" },
  { id: "github", name: "GitHub", icon: siGithub },
] as const;

const oauthErrorMessages: Record<string, string> = {
  not_configured: "This sign-in provider has not been configured by the administrator yet.",
  cancelled: "Sign-in was cancelled.",
  email_unavailable: "The provider did not share a valid email address. Check its email permissions and try again.",
  email_unverified: "Verify your email address with the provider before signing in.",
  account_disabled: "This account is disabled. Contact your administrator.",
  account_conflict: "This provider account could not be linked to your existing account.",
  github_auth_failed: "GitHub rejected the sign-in token. Please try signing in again.",
  github_forbidden: "GitHub denied access to the profile data. Check your organization's OAuth restrictions.",
  github_permission_required: "Grant this app access to your GitHub profile and email addresses, then try again.",
  github_rate_limited: "GitHub is temporarily limiting sign-in. Please try again later.",
  github_sso_required: "Authorize this app for your GitHub organization's SSO, then try again.",
  profile_unavailable: "The provider did not return a usable profile. Please try again.",
  provider_error: "Sign-in could not be completed. Please try again.",
  unsupported_provider: "That sign-in provider is not supported.",
};

export default function LoginPage() {
  const router = useRouter();
  const login = useAuthStore((state) => state.login);
  const isLoading = useAuthStore((state) => state.isLoading);
  const [showPassword, setShowPassword] = useState(false);
  const [error, setError] = useState("");
  const [locked, setLocked] = useState(false);
  const [notice, setNotice] = useState("");
  const [isMounted, setIsMounted] = useState(false);
  const form = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { email: "", password: "", remember: false },
  });

  useEffect(() => {
    setIsMounted(true);
  }, []);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    if (params.get("joined")) setNotice("Your account is ready and you've joined the organization. Sign in to continue.");
    else if (params.get("registered")) setNotice("Your account is ready. Sign in to continue.");
    const oauthError = params.get("oauth_error");
    if (!oauthError) return;

    const provider = oauthProviders.find((item) => item.id === params.get("provider"));
    const message = oauthErrorMessages[oauthError] || "Sign-in could not be completed.";
    setError(provider ? `${provider.name}: ${message}` : message);
    window.history.replaceState(window.history.state, "", window.location.pathname);
  }, []);

  async function submit(values: FormValues) {
    setError("");
    setLocked(false);
    try {
      await login(values.email, values.password);
      // e.g. /invite/<token> sends people here to sign in first.
      router.replace(safeNextPath(new URLSearchParams(window.location.search).get("next")) ?? "/dashboard");
    } catch (caught) {
      const status = getApiStatus(caught);
      setLocked(status === 423);
      setError(getApiError(caught));
    }
  }

  return (
    <AuthShell>
      <form onSubmit={form.handleSubmit(submit)} noValidate>
        <div className="mb-8">
          <h2 className="text-[28px] font-semibold tracking-tight text-white">Welcome back</h2>
          <p className="mt-2 text-[15px] text-slate-400">Sign in to continue to your workspace</p>
        </div>

        {notice && !error && (
          <div role="status" className="mb-5 animate-fade-in rounded-xl border border-emerald-400/25 bg-emerald-500/10 px-3.5 py-2.5 text-sm text-emerald-200">
            {notice}
          </div>
        )}
        {error && (
          <div role="alert" className="mb-5 animate-fade-in rounded-xl border border-red-400/25 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-200">
            {error}
            {locked && (
              <span className="mt-1 block text-red-200/80">
                You can wait, or <Link href="/forgot-password" className="font-semibold underline underline-offset-2 hover:text-white">reset your password</Link> to unlock it now.
              </span>
            )}
          </div>
        )}

        <div className="mb-5">
          <label htmlFor="login-email" className="auth-label">Email</label>
          <div className="group relative">
            {isMounted ? (
              <>
                <Mail aria-hidden="true" className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-slate-500 transition group-focus-within:text-brand-300" />
                <input
                  {...form.register("email")}
                  id="login-email"
                  type="email"
                  autoComplete="email"
                  className="auth-field pl-11"
                  placeholder="name@company.com"
                />
              </>
            ) : (
              <div aria-hidden="true" className="h-12 w-full rounded-xl border border-white/10 bg-white/[0.04]" />
            )}
          </div>
          {form.formState.errors.email && <span className="mt-1.5 block text-xs text-red-300">{form.formState.errors.email.message}</span>}
        </div>

        <div className="mb-4">
          <label htmlFor="login-password" className="auth-label">Password</label>
          <div className="group relative">
            {isMounted ? (
              <>
                <KeyRound aria-hidden="true" className="pointer-events-none absolute left-4 top-1/2 h-[18px] w-[18px] -translate-y-1/2 text-slate-500 transition group-focus-within:text-brand-300" />
                <input
                  {...form.register("password")}
                  id="login-password"
                  type={showPassword ? "text" : "password"}
                  autoComplete="current-password"
                  className="auth-field pl-11 pr-12"
                  placeholder="Enter your password"
                />
                <button
                  type="button"
                  onClick={() => setShowPassword((value) => !value)}
                  className="absolute right-3 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-slate-500 transition hover:bg-white/5 hover:text-white"
                  aria-label={showPassword ? "Hide password" : "Show password"}
                >
                  {showPassword ? <EyeOff className="h-[18px] w-[18px]" /> : <Eye className="h-[18px] w-[18px]" />}
                </button>
              </>
            ) : (
              <div aria-hidden="true" className="h-12 w-full rounded-xl border border-white/10 bg-white/[0.04]" />
            )}
          </div>
          {form.formState.errors.password && <span className="mt-1.5 block text-xs text-red-300">{form.formState.errors.password.message}</span>}
        </div>

        <div className="mb-7 flex items-center justify-between text-sm">
          <label htmlFor="remember-login" className="flex cursor-pointer items-center gap-2.5 text-slate-400">
            <input id="remember-login" type="checkbox" {...form.register("remember")} className="h-4 w-4 rounded accent-brand-500" />
            Remember me
          </label>
          <Link href="/forgot-password" className="font-medium text-brand-300 transition hover:text-white">Forgot password?</Link>
        </div>

        <button type="submit" disabled={isLoading} className="primary-button group h-12 w-full text-[15px] font-semibold">
          {isLoading ? (
            <Loader2 className="h-4 w-4 animate-spin" />
          ) : (
            <>Sign in <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-1" /></>
          )}
        </button>

        <div className="my-6 flex items-center gap-3 text-xs text-slate-500">
          <span className="h-px flex-1 bg-gradient-to-r from-transparent to-white/15" />
          <span>or continue with</span>
          <span className="h-px flex-1 bg-gradient-to-l from-transparent to-white/15" />
        </div>
        <div className="grid grid-cols-3 gap-3">
          {oauthProviders.map((provider) => (
            <a
              key={provider.id}
              href={`${API_URL.replace(/\/+$/, "")}/api/v1/auth/oauth/${provider.id}/start`}
              title={`Sign in with ${provider.name}`}
              aria-label={`Sign in with ${provider.name}`}
              className="flex h-12 items-center justify-center gap-2 rounded-xl border border-white/10 bg-white/[0.04] text-sm font-medium text-slate-200 transition hover:-translate-y-0.5 hover:border-white/25 hover:bg-white/[0.08] focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-400"
            >
              {provider.id === "microsoft" ? (
                <svg aria-hidden="true" viewBox="0 0 23 23" className="h-5 w-5">
                  <path fill="#f25022" d="M1 1h10v10H1z" />
                  <path fill="#7fba00" d="M12 1h10v10H12z" />
                  <path fill="#00a4ef" d="M1 12h10v10H1z" />
                  <path fill="#ffb900" d="M12 12h10v10H12z" />
                </svg>
              ) : (
                <svg aria-hidden="true" viewBox="0 0 24 24" className="h-5 w-5">
                  {/* GitHub's brand mark is black; render it white on the dark card. */}
                  <path fill={provider.id === "github" ? "#ffffff" : `#${provider.icon.hex}`} d={provider.icon.path} />
                </svg>
              )}
              <span className="hidden sm:inline">{provider.name}</span>
            </a>
          ))}
        </div>
        <p className="mt-8 text-center text-sm text-slate-400">
          New to KnowledgeSphere?{" "}
          <Link href="/register" className="font-semibold text-brand-300 transition hover:text-white">Create an account</Link>
        </p>
      </form>
    </AuthShell>
  );
}
