"use client";

import { useEffect, useRef, useState, type FormEvent } from "react";
import { Camera, Check, Copy, LockKeyhole, Loader2, Save, Trash2, UserCircle2 } from "lucide-react";
import { toast } from "@/components/ui/toaster";
import { getApiError, api, type User } from "@/lib/api";
import { UserAvatar } from "@/components/profile/user-avatar";
import { PageHeader } from "@/components/ui/page-header";
import { useAuthStore } from "@/stores/auth";

export default function ProfilePage() {
  const user = useAuthStore((state) => state.user);
  const [fullName, setFullName] = useState(user?.full_name ?? "");
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [profileError, setProfileError] = useState("");
  const [profileMessage, setProfileMessage] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [passwordMessage, setPasswordMessage] = useState("");
  const [avatarError, setAvatarError] = useState("");
  const [avatarBusy, setAvatarBusy] = useState(false);
  const [emailCopied, setEmailCopied] = useState(false);
  const [profileBusy, setProfileBusy] = useState(false);
  const [passwordBusy, setPasswordBusy] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setFullName(user?.full_name ?? "");
  }, [user?.full_name]);

  async function saveProfile(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setProfileError("");
    setProfileMessage("");
    setProfileBusy(true);
    try {
      const response = await api.patch<User>("/auth/me", { full_name: fullName });
      useAuthStore.setState({ user: response.data });
      setProfileMessage("Your profile details were saved.");
    } catch (error) {
      setProfileError(getApiError(error));
    } finally {
      setProfileBusy(false);
    }
  }

  async function copyEmail(email: string) {
    try {
      await navigator.clipboard.writeText(email);
      setEmailCopied(true);
      window.setTimeout(() => setEmailCopied(false), 2000);
      toast.success("Email address copied");
    } catch {
      toast.error("Couldn't copy to the clipboard", { description: email });
    }
  }

  async function uploadAvatar(file?: File) {
    if (!file) return;
    setAvatarError("");
    setAvatarBusy(true);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const response = await api.post<User>("/auth/me/avatar", formData, {
        headers: { "Content-Type": "multipart/form-data" },
      });
      useAuthStore.setState({ user: response.data });
    } catch (error) {
      setAvatarError(getApiError(error));
    } finally {
      setAvatarBusy(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  }

  async function removeAvatar() {
    setAvatarError("");
    setAvatarBusy(true);
    try {
      await api.delete("/auth/me/avatar");
      const response = await api.get<User>("/auth/me");
      useAuthStore.setState({ user: response.data });
    } catch (error) {
      setAvatarError(getApiError(error));
    } finally {
      setAvatarBusy(false);
    }
  }

  async function changePassword(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setPasswordError("");
    setPasswordMessage("");
    if (newPassword !== confirmPassword) {
      setPasswordError("The new password and confirmation do not match.");
      return;
    }

    setPasswordBusy(true);
    try {
      const response = await api.post<User>("/auth/me/password", {
        ...(user?.has_password ? { current_password: currentPassword } : {}),
        new_password: newPassword,
      });
      useAuthStore.setState({ user: response.data });
      setCurrentPassword("");
      setNewPassword("");
      setConfirmPassword("");
      setPasswordMessage("Your password was updated.");
    } catch (error) {
      setPasswordError(getApiError(error));
    } finally {
      setPasswordBusy(false);
    }
  }

  return (
    <div className="page-shell">
      <PageHeader icon={UserCircle2} eyebrow="Account" title="Your profile" description="Manage your personal details, profile photo, and password." />

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1.3fr)_minmax(320px,0.7fr)]">
        <section className="surface-card animate-fade-up overflow-hidden">
          <div className="relative h-28 overflow-hidden bg-[#0b0a24]">
            <div aria-hidden="true" className="absolute -left-10 -top-16 h-48 w-48 animate-aurora rounded-full bg-brand-500/60 blur-3xl" />
            <div aria-hidden="true" className="absolute -bottom-20 right-10 h-48 w-48 animate-aurora-slow rounded-full bg-cyan-400/40 blur-3xl" />
            <div aria-hidden="true" className="absolute right-1/3 top-0 h-40 w-40 animate-aurora rounded-full bg-fuchsia-500/30 blur-3xl [animation-delay:-6s]" />
            <div aria-hidden="true" className="bg-grid absolute inset-0 opacity-40" />
          </div>
          <div className="p-6 pt-0">
          <div className="flex flex-col gap-5 border-b border-slate-100 pb-6 dark:border-white/[0.06] sm:flex-row sm:items-start sm:justify-between">
            <div className="flex min-w-0 flex-col items-start">
              {/* relative + z-10: the banner above is positioned, so without this it paints over the top of the circle. */}
              <div className="relative z-10 -mt-12 rounded-full bg-white p-1.5 shadow-glow ring-1 ring-slate-200/80 dark:bg-zinc-900 dark:ring-white/10">
                <UserAvatar
                  avatarUrl={user?.avatar_url}
                  name={user?.full_name || user?.email || "User"}
                  className="h-24 w-24 text-2xl"
                />
              </div>
              <h2 className="mt-3 text-lg font-semibold leading-tight">{user?.full_name || "Your account"}</h2>
              {user?.email && (
                <div className="mt-1 flex min-w-0 max-w-full items-center gap-1">
                  <p className="muted truncate text-sm" title={user.email}>{user.email}</p>
                  <button
                    type="button"
                    onClick={() => void copyEmail(user.email)}
                    className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-lg text-slate-400 transition hover:bg-slate-100 hover:text-slate-700 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 dark:hover:bg-white/10 dark:hover:text-zinc-100"
                    aria-label={emailCopied ? "Email address copied" : "Copy email address"}
                    title={emailCopied ? "Copied" : "Copy email"}
                  >
                    {emailCopied ? <Check className="h-3.5 w-3.5 text-emerald-500" /> : <Copy className="h-3.5 w-3.5" />}
                  </button>
                </div>
              )}
              <span className="badge badge-info mt-2 capitalize">{user?.role?.toLowerCase()}</span>
            </div>
            <div className="flex flex-wrap gap-2 sm:pt-4">
              <input
                ref={fileInput}
                type="file"
                accept="image/png,image/jpeg,image/webp"
                className="hidden"
                onChange={(event) => void uploadAvatar(event.target.files?.[0])}
              />
              <button
                type="button"
                onClick={() => fileInput.current?.click()}
                disabled={avatarBusy}
                className="secondary-button"
              >
                {avatarBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Camera className="h-4 w-4" />}
                {user?.avatar_url ? "Change photo" : "Upload photo"}
              </button>
              {user?.avatar_url && (
                <button
                  type="button"
                  onClick={() => void removeAvatar()}
                  disabled={avatarBusy}
                  className="secondary-button text-red-600"
                >
                  <Trash2 className="h-4 w-4" />
                  Remove
                </button>
              )}
            </div>
          </div>
          <p className="muted mt-3 text-xs">PNG, JPEG, or WebP; maximum file size 5 MB.</p>
          {avatarError && <p role="alert" className="mt-3 text-sm text-red-600">{avatarError}</p>}

          <form onSubmit={saveProfile} className="mt-6 max-w-xl">
            <h2 className="font-semibold">Personal details</h2>
            <label htmlFor="profile-name" className="mt-5 block text-sm font-medium">
              Full name
            </label>
            <input
              id="profile-name"
              className="field mt-2"
              value={fullName}
              onChange={(event) => setFullName(event.target.value)}
              minLength={1}
              maxLength={200}
              required
            />
            <label htmlFor="profile-email" className="mt-4 block text-sm font-medium">
              Email address
            </label>
            <input
              id="profile-email"
              className="field mt-2"
              value={user?.email ?? ""}
              readOnly
              aria-describedby="profile-email-note"
            />
            <p id="profile-email-note" className="muted mt-2 text-xs">
              Email address changes are not available here.
            </p>
            {profileError && <p role="alert" className="mt-4 text-sm text-red-600">{profileError}</p>}
            {profileMessage && <p role="status" className="mt-4 animate-fade-in text-sm text-emerald-600 dark:text-emerald-400">{profileMessage}</p>}
            <button type="submit" disabled={profileBusy} className="primary-button mt-5">
              {profileBusy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
              Save profile
            </button>
          </form>

          <dl className="mt-8 grid gap-4 border-t border-slate-100 pt-6 text-sm dark:border-zinc-800 sm:grid-cols-3">
            <div>
              <dt className="muted">Account ID</dt>
              <dd className="mt-1 font-medium">{user?.id ?? "-"}</dd>
            </div>
            <div>
              <dt className="muted">Organization</dt>
              <dd className="mt-1 font-medium">{user?.organization_id ?? "Personal account"}</dd>
            </div>
            <div>
              <dt className="muted">Member since</dt>
              <dd className="mt-1 font-medium">{user?.created_at?.slice(0, 10) ?? "-"}</dd>
            </div>
          </dl>
          </div>
        </section>

        <section className="surface-card h-fit animate-fade-up p-6 [animation-delay:120ms]">
          <div className="flex items-center gap-3">
            <span className="icon-chip">
              <LockKeyhole className="h-5 w-5" />
            </span>
            <div>
              <h2 className="font-semibold">{user?.has_password ? "Change password" : "Set a password"}</h2>
              <p className="muted mt-1 text-sm">
                {user?.has_password
                  ? "Confirm your current password before choosing a new one."
                  : "You signed in with a provider. You can create a password for future sign-ins."}
              </p>
            </div>
          </div>

          <form onSubmit={changePassword} className="mt-6">
            {user?.has_password && (
              <>
                <label htmlFor="current-password" className="block text-sm font-medium">Current password</label>
                <input
                  id="current-password"
                  type="password"
                  autoComplete="current-password"
                  className="field mt-2"
                  value={currentPassword}
                  onChange={(event) => setCurrentPassword(event.target.value)}
                  required
                />
              </>
            )}
            <label htmlFor="new-password" className="mt-4 block text-sm font-medium">New password</label>
            <input
              id="new-password"
              type="password"
              autoComplete="new-password"
              className="field mt-2"
              value={newPassword}
              onChange={(event) => setNewPassword(event.target.value)}
              minLength={8}
              maxLength={128}
              required
            />
            <label htmlFor="confirm-password" className="mt-4 block text-sm font-medium">Confirm new password</label>
            <input
              id="confirm-password"
              type="password"
              autoComplete="new-password"
              className="field mt-2"
              value={confirmPassword}
              onChange={(event) => setConfirmPassword(event.target.value)}
              minLength={8}
              maxLength={128}
              required
            />
            <p className="muted mt-2 text-xs">Use at least 8 characters, including uppercase, lowercase, and a number.</p>
            {passwordError && <p role="alert" className="mt-4 text-sm text-red-600">{passwordError}</p>}
            {passwordMessage && <p role="status" className="mt-4 animate-fade-in text-sm text-emerald-600 dark:text-emerald-400">{passwordMessage}</p>}
            <button type="submit" disabled={passwordBusy} className="primary-button mt-5">
              {passwordBusy && <Loader2 className="h-4 w-4 animate-spin" />}
              {user?.has_password ? "Update password" : "Set password"}
            </button>
          </form>
        </section>
      </div>
    </div>
  );
}
