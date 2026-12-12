"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { zodResolver } from "@hookform/resolvers/zod";
import { useEffect, useState } from "react";
import { ArrowRight, Loader2, MailCheck } from "lucide-react";
import { useAuthStore } from "@/stores/auth";
import { getApiError } from "@/lib/api";
import { AuthShell } from "@/components/auth/auth-shell";
import { PasswordRuleChips } from "@/components/auth/password-rules";
import { passwordRules } from "@/lib/password";

const schema = z.object({
  fullName: z.string().min(2, "Enter your full name"),
  email: z.string().email("Enter a valid email address"),
  password: z.string().min(8, "Use at least 8 characters").regex(/[A-Z]/, "Include an uppercase letter").regex(/[a-z]/, "Include a lowercase letter").regex(/[0-9]/, "Include a number"),
  confirmPassword: z.string(),
  terms: z.boolean().refine(Boolean, "Accept the terms to continue"),
}).refine((values) => values.password === values.confirmPassword, { path: ["confirmPassword"], message: "Passwords do not match" });
type FormValues = z.infer<typeof schema>;

const fields = [
  { name: "fullName", label: "Full name", type: "text", autoComplete: "name", placeholder: "Jane Cooper" },
  { name: "email", label: "Work email", type: "email", autoComplete: "email", placeholder: "name@company.com" },
  { name: "password", label: "Password", type: "password", autoComplete: "new-password", placeholder: "At least 8 characters" },
  { name: "confirmPassword", label: "Confirm password", type: "password", autoComplete: "new-password", placeholder: "Repeat your password" },
] as const;

export default function RegisterPage() {
  const router = useRouter();
  const registerAccount = useAuthStore((state) => state.register);
  const isLoading = useAuthStore((state) => state.isLoading);
  const [error, setError] = useState("");
  const form = useForm<FormValues>({ resolver: zodResolver(schema), defaultValues: { fullName: "", email: "", password: "", confirmPassword: "", terms: false } });
  const password = form.watch("password");
  // Arriving from an invitation link: /register?invite=<token>&email=<address>
  const [invite, setInvite] = useState<{ token: string; email: string } | null>(null);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const token = params.get("invite");
    if (!token) return;
    const email = params.get("email") ?? "";
    setInvite({ token, email });
    if (email) form.setValue("email", email);
  }, [form]);

  async function submit(values: FormValues) {
    setError("");
    try {
      await registerAccount(values.fullName, values.email, values.password, invite?.token);
      router.replace(invite ? "/login?joined=1" : "/login?registered=1");
    } catch (caught) {
      setError(getApiError(caught));
    }
  }

  return (
    <AuthShell>
      <form onSubmit={form.handleSubmit(submit)} noValidate>
        <div className="mb-7">
          <h2 className="text-[28px] font-semibold tracking-tight text-white">Create your account</h2>
          <p className="mt-2 text-[15px] text-slate-400">Start turning documents into answers.</p>
        </div>
        {invite && (
          <div className="mb-5 flex items-start gap-2.5 rounded-xl border border-brand-300/25 bg-brand-500/10 px-3.5 py-2.5 text-sm text-brand-100">
            <MailCheck className="mt-0.5 h-4 w-4 shrink-0 text-brand-300" />
            <span>You&apos;re joining by invitation. Your account will be added to the organization as soon as it&apos;s created.</span>
          </div>
        )}
        {error && <div role="alert" className="mb-5 animate-fade-in rounded-xl border border-red-400/25 bg-red-500/10 px-3.5 py-2.5 text-sm text-red-200">{error}</div>}
        {fields.map((field) => (
          <div key={field.name} className="mb-4">
            <label htmlFor={`register-${field.name}`} className="auth-label">{field.label}</label>
            <input
              {...form.register(field.name)}
              id={`register-${field.name}`}
              type={field.type}
              autoComplete={field.autoComplete}
              placeholder={field.placeholder}
              className="auth-field read-only:cursor-not-allowed read-only:opacity-70"
              readOnly={field.name === "email" && Boolean(invite?.email)}
            />
            {field.name === "password" && <PasswordRuleChips password={password || ""} rules={passwordRules} />}
            {form.formState.errors[field.name] && <span className="mt-1.5 block text-xs text-red-300">{form.formState.errors[field.name]?.message}</span>}
          </div>
        ))}
        <label className="mb-2 mt-5 flex cursor-pointer items-start gap-2.5 text-sm text-slate-400">
          <input type="checkbox" {...form.register("terms")} className="mt-0.5 h-4 w-4 rounded accent-brand-500" />
          <span>I agree to the Terms of Service and Privacy Policy.</span>
        </label>
        {form.formState.errors.terms && <p className="mb-2 text-xs text-red-300">{form.formState.errors.terms.message}</p>}
        <button type="submit" disabled={isLoading} className="primary-button group mt-5 h-12 w-full text-[15px] font-semibold">
          {isLoading ? <Loader2 className="h-4 w-4 animate-spin" /> : <>Create account <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-1" /></>}
        </button>
        <p className="mt-7 text-center text-sm text-slate-400">
          Already have an account? <Link href="/login" className="font-semibold text-brand-300 transition hover:text-white">Sign in</Link>
        </p>
      </form>
    </AuthShell>
  );
}
