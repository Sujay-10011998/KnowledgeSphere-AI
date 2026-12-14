"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle, Building2, Check, Copy, FileText, Link2, Loader2, LogOut, MailPlus, Pencil, RotateCcw, Search, Send,
  ShieldCheck, ShieldOff, Trash2, Unlock, UserCog, UserMinus, Users, X,
} from "lucide-react";
import { useState } from "react";
import { useRouter } from "next/navigation";
import {
  api, getApiError, getApiStatus, type Invitation, type MemberRow, type Organization, type RoleCatalog, type RoleChangeResult,
  type UnassignedAccount, type UserRole,
} from "@/lib/api";
import { formatDateTime, formatRelativeTime } from "@/lib/format";
import { useAuthStore } from "@/stores/auth";
import { toast } from "@/components/ui/toaster";
import { Pagination } from "@/components/ui/pagination";
import { cn, getInitials } from "@/lib/utils";

const roleBadge: Record<string, string> = {
  ADMIN: "badge badge-danger",
  MANAGER: "badge badge-info",
  USER: "badge badge-neutral",
};

export function useCurrentOrganization() {
  return useQuery({
    queryKey: ["organization", "current"],
    queryFn: async () => (await api.get<Organization | null>("/organizations/current")).data,
  });
}

const ROLE_LABEL: Record<UserRole, string> = { ADMIN: "Admin", MANAGER: "Manager", USER: "User" };
const EMAIL_PATTERN = /^\S+@\S+\.\S+$/;

/** Roles with member counts, and whether the signed-in user may change them. */
export function useRoleCatalog(enabled = true) {
  return useQuery({
    queryKey: ["user-roles"],
    queryFn: async () => (await api.get<RoleCatalog>("/users/roles")).data,
    enabled,
    refetchInterval: 30_000,
  });
}

type RoleTarget = { id: number } | { email: string };

/**
 * Change a member's role (administrators only). Every role control in the app
 * uses this, and every one ends in the same backend service, so the member
 * list, the role counts and the signed-in user's own role refresh together.
 */
export function useChangeRole() {
  const queryClient = useQueryClient();
  const me = useAuthStore((state) => state.user);
  const loadUser = useAuthStore((state) => state.loadUser);
  return useMutation({
    mutationFn: async ({ target, role }: { target: RoleTarget; role: UserRole }) => (
      "id" in target
        ? await api.put<RoleChangeResult>(`/users/${target.id}/role`, { role })
        : await api.put<RoleChangeResult>("/users/by-email/role", { email: target.email.trim(), role })
    ).data,
    onSuccess: async (result) => {
      const who = result.full_name || result.email;
      if (result.changed) {
        toast.success(`${who} is now ${ROLE_LABEL[result.role].toLowerCase()}`, {
          description: `Was ${ROLE_LABEL[result.previous_role].toLowerCase()}.`,
        });
      } else {
        toast.info(`${who} is already ${ROLE_LABEL[result.role].toLowerCase()}`);
      }
      if (result.id === me?.id) await loadUser();
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ["users"] }),
        queryClient.invalidateQueries({ queryKey: ["user-roles"] }),
        queryClient.invalidateQueries({ queryKey: ["organization"] }),
      ]);
    },
    meta: { errorToast: "Couldn't change the role" },
  });
}

/** Ask before the changes that are hard to take back. */
function confirmRoleChange(member: { email: string; role: UserRole }, role: UserRole, self: boolean) {
  if (role === member.role) return true;
  if (self) return window.confirm(`Change your own role to ${ROLE_LABEL[role].toLowerCase()}? You'll lose administrator access straight away.`);
  if (role === "ADMIN") return window.confirm(`Make ${member.email} an administrator? They'll be able to change everyone's role, including yours.`);
  return true;
}

/** The exact date and time in the viewer's time zone, with "3 minutes ago" beneath. */
function Timestamp({ value }: { value: string | null | undefined }) {
  const exact = formatDateTime(value);
  if (!value || !exact) return <span className="text-slate-500">Never</span>;
  return (
    <time dateTime={value} className="block leading-tight">
      <span className="block whitespace-nowrap text-slate-700 dark:text-zinc-200">{exact}</span>
      <span className="block text-xs text-slate-500">{formatRelativeTime(value)}</span>
    </time>
  );
}

async function copyText(text: string, label = "Link copied") {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(label);
  } catch {
    toast.error("Couldn't copy to the clipboard", { description: text });
  }
}

/** The user's organization: create one, rename it (admins), or leave it. */
export function OrganizationOverview() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const user = useAuthStore((state) => state.user);
  const loadUser = useAuthStore((state) => state.loadUser);
  const organization = useCurrentOrganization();
  const roleCatalog = useRoleCatalog(Boolean(organization.data));
  const [name, setName] = useState("");
  const [editing, setEditing] = useState(false);
  const [confirmLeave, setConfirmLeave] = useState(false);

  const afterMembershipChange = async () => {
    await loadUser();
    await queryClient.invalidateQueries();
  };
  const create = useMutation({
    mutationFn: () => api.post<Organization>("/organizations/", { name: name.trim() }),
    onSuccess: async () => {
      setName("");
      await afterMembershipChange();
    },
    meta: { successToast: "Organization created" },
  });
  const rename = useMutation({
    mutationFn: () => api.patch<Organization>("/organizations/current", { name: name.trim() }),
    onSuccess: (response) => {
      queryClient.setQueryData(["organization", "current"], response.data);
      setEditing(false);
    },
    meta: { successToast: "Organization renamed" },
  });
  const leave = useMutation({
    mutationFn: () => api.post("/organizations/current/leave"),
    onSuccess: async () => {
      setConfirmLeave(false);
      await afterMembershipChange();
      router.push("/dashboard");
    },
    meta: { successToast: "You left the organization" },
  });

  if (organization.isLoading) return <div className="skeleton h-40 rounded-2xl" />;
  if (organization.isError) return <div className="alert-error">{getApiError(organization.error)}</div>;

  if (!organization.data) {
    return (
      <div className="surface-card p-6">
        <div className="flex items-start gap-4">
          <span className="icon-chip h-11 w-11"><Building2 className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1">
            <h2 className="font-semibold">Create an organization</h2>
            <p className="muted mt-1 max-w-xl">Organizations share documents, knowledge bases and workspaces between colleagues. Your existing documents and chats move into it. Creating one doesn&apos;t make you its administrator: roles are assigned by an administrator.</p>
            <form onSubmit={(event) => { event.preventDefault(); create.mutate(); }} className="mt-4 flex max-w-lg flex-col gap-2 sm:flex-row">
              <input value={name} onChange={(event) => setName(event.target.value)} className="field" placeholder="e.g. Acme Corporation" minLength={2} maxLength={200} required aria-label="Organization name" />
              <button disabled={create.isPending || name.trim().length < 2} className="primary-button shrink-0">
                {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Building2 className="h-4 w-4" />}Create
              </button>
            </form>
            {create.isError && <p className="mt-2 text-sm text-red-500">{getApiError(create.error)}</p>}
            <p className="mt-4 text-xs text-slate-500 dark:text-zinc-500">Been invited to an existing organization? Open the link from your invitation email instead.</p>
          </div>
        </div>
      </div>
    );
  }

  const org = organization.data;
  const isAdmin = user?.role === "ADMIN";
  const adminCount = roleCatalog.data?.items?.find((item) => item.role === "ADMIN")?.members;
  return (
    <div className="surface-card p-6">
      <div className="flex flex-col gap-5 sm:flex-row sm:items-start">
        <span className="flex h-14 w-14 shrink-0 items-center justify-center rounded-2xl bg-gradient-to-br from-brand-500 via-violet-500 to-cyan-400 text-xl font-semibold text-white shadow-glow">
          {org.name.slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          {editing ? (
            <form onSubmit={(event) => { event.preventDefault(); rename.mutate(); }} className="flex max-w-md gap-2">
              <input autoFocus value={name} onChange={(event) => setName(event.target.value)} className="field" minLength={2} maxLength={200} aria-label="Organization name" />
              <button disabled={rename.isPending || name.trim().length < 2} className="primary-button h-10 w-10 shrink-0 px-0" aria-label="Save name"><Check className="h-4 w-4" /></button>
              <button type="button" onClick={() => setEditing(false)} className="secondary-button h-10 w-10 shrink-0 px-0" aria-label="Cancel"><X className="h-4 w-4" /></button>
            </form>
          ) : (
            <div className="flex items-center gap-2">
              <h2 className="truncate text-lg font-semibold">{org.name}</h2>
              {isAdmin && (
                <button onClick={() => { setName(org.name); setEditing(true); }} className="ghost-icon-button" aria-label="Rename organization" title="Rename">
                  <Pencil className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          )}
          {rename.isError && <p className="mt-1 text-sm text-red-500">{getApiError(rename.error)}</p>}
          {adminCount === 0 && (
            <div className="mt-3 flex max-w-xl items-start gap-2 rounded-xl border border-amber-200 bg-amber-50 p-3 text-sm text-amber-800 dark:border-amber-400/20 dark:bg-amber-400/10 dark:text-amber-200" role="status">
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" />
              <p>This organization has no administrator yet. Whoever runs the server appoints the first one with <code className="font-mono text-xs">python scripts/create_admin.py --email you@company.com</code>. After that, administrators assign roles on the Users page.</p>
            </div>
          )}
          <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-slate-500 dark:text-zinc-400">
            <span className={roleBadge[org.my_role]}>You: {org.my_role.toLowerCase()}</span>
            <span className="inline-flex items-center gap-1"><Users className="h-3.5 w-3.5" />{org.member_count} member{org.member_count === 1 ? "" : "s"}</span>
            <span className="inline-flex items-center gap-1"><FileText className="h-3.5 w-3.5" />{org.document_count} document{org.document_count === 1 ? "" : "s"}</span>
            <span>Created {new Date(org.created_at).toLocaleDateString()}</span>
          </div>
        </div>
        {confirmLeave ? (
          <div className="flex flex-col items-end gap-2">
            <p className="text-xs text-slate-500">Leave {org.name}? You&apos;ll lose access to its documents.</p>
            <div className="flex gap-2">
              <button onClick={() => setConfirmLeave(false)} className="secondary-button h-9">Cancel</button>
              <button onClick={() => leave.mutate()} disabled={leave.isPending} className="secondary-button h-9 !text-red-600">
                {leave.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <LogOut className="h-4 w-4" />}Leave
              </button>
            </div>
            {leave.isError && <p className="max-w-xs text-right text-xs text-red-500">{getApiError(leave.error)}</p>}
          </div>
        ) : (
          <button onClick={() => setConfirmLeave(true)} className="secondary-button h-9 shrink-0"><LogOut className="h-4 w-4" />Leave</button>
        )}
      </div>
    </div>
  );
}

/** Invite people by email; list, resend, revoke and copy pending invitation links. Managers and admins. */
export function InvitationsPanel() {
  const queryClient = useQueryClient();
  const user = useAuthStore((state) => state.user);
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<UserRole>("USER");
  const [showClosed, setShowClosed] = useState(false);
  const [lastLink, setLastLink] = useState<{ email: string; url: string; sent: boolean } | null>(null);

  const invitations = useQuery({
    queryKey: ["invitations", showClosed],
    queryFn: async () => (await api.get<Invitation[]>("/organizations/current/invitations", { params: { include_closed: showClosed } })).data,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["invitations"] });
  const invite = useMutation({
    mutationFn: async () => (await api.post<Invitation>("/organizations/current/invitations", { email: email.trim(), role })).data,
    onSuccess: (data) => {
      setEmail("");
      setLastLink(data.invite_url ? { email: data.email, url: data.invite_url, sent: Boolean(data.email_sent) } : null);
      toast.success(data.email_sent ? `Invitation emailed to ${data.email}` : `Invitation created for ${data.email}`, {
        description: data.email_sent ? undefined : "Email isn't configured on the server, so share the link yourself.",
      });
      void refresh();
    },
    meta: { errorToast: "Couldn't send the invitation" },
  });
  const resend = useMutation({
    mutationFn: async (id: number) => (await api.post<Invitation>(`/organizations/current/invitations/${id}/resend`)).data,
    onSuccess: (data) => {
      setLastLink(data.invite_url ? { email: data.email, url: data.invite_url, sent: Boolean(data.email_sent) } : null);
      toast.success(`New invitation link for ${data.email}`, { description: "The previous link no longer works." });
      void refresh();
    },
    meta: { errorToast: "Couldn't resend the invitation" },
  });
  const revoke = useMutation({
    mutationFn: (id: number) => api.delete(`/organizations/current/invitations/${id}`),
    onSuccess: () => void refresh(),
    meta: { successToast: "Invitation revoked", errorToast: "Couldn't revoke the invitation" },
  });

  const statusBadge: Record<Invitation["status"], string> = {
    pending: "badge badge-info",
    accepted: "badge badge-success",
    revoked: "badge badge-neutral",
    expired: "badge badge-warning",
  };

  return (
    <div className="surface-card p-6">
      <div className="flex items-start gap-4">
        <span className="icon-chip h-11 w-11"><MailPlus className="h-5 w-5" /></span>
        <div className="min-w-0 flex-1">
          <h2 className="font-semibold">Invite people</h2>
          <p className="muted mt-1">They&apos;ll get a link to join. Invitations expire after a week.</p>
          <form onSubmit={(event) => { event.preventDefault(); invite.mutate(); }} className="mt-4 flex flex-col gap-2 md:flex-row">
            <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} className="field md:max-w-sm" placeholder="colleague@company.com" required aria-label="Email address" />
            <select value={role} onChange={(event) => setRole(event.target.value as UserRole)} className="field md:w-40" aria-label="Role">
              <option value="USER">User</option>
              {user?.role === "ADMIN" && <option value="MANAGER">Manager</option>}
              {user?.role === "ADMIN" && <option value="ADMIN">Admin</option>}
            </select>
            <button disabled={invite.isPending || !EMAIL_PATTERN.test(email.trim())} className="primary-button shrink-0">
              {invite.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}Send invite
            </button>
          </form>
        </div>
      </div>

      {lastLink && (
        <div className="mt-5 flex animate-fade-in flex-col gap-2 rounded-xl border border-brand-200 bg-brand-50/70 p-3 dark:border-brand-400/20 dark:bg-brand-400/10 sm:flex-row sm:items-center">
          <Link2 className="h-4 w-4 shrink-0 text-brand-600 dark:text-brand-300" />
          <div className="min-w-0 flex-1">
            <p className="text-xs font-medium">{lastLink.sent ? `Emailed to ${lastLink.email}. You can also share this link:` : `Share this link with ${lastLink.email}:`}</p>
            <p className="truncate font-mono text-xs text-slate-500 dark:text-zinc-400">{lastLink.url}</p>
          </div>
          <button onClick={() => void copyText(lastLink.url)} className="secondary-button h-8 shrink-0 px-3"><Copy className="h-3.5 w-3.5" />Copy link</button>
          <button onClick={() => setLastLink(null)} className="ghost-icon-button shrink-0" aria-label="Hide link"><X className="h-4 w-4" /></button>
        </div>
      )}

      <div className="mt-6 flex items-center justify-between gap-3">
        <p className="text-[11px] font-semibold uppercase tracking-[0.14em] text-slate-400">{showClosed ? "All invitations" : "Pending invitations"}</p>
        <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-500">
          <input type="checkbox" checked={showClosed} onChange={(event) => setShowClosed(event.target.checked)} className="h-3.5 w-3.5 accent-brand-500" />
          Show accepted, revoked and expired
        </label>
      </div>
      {invitations.isError && <div className="alert-error mt-3">{getApiError(invitations.error)}</div>}
      {invitations.isLoading && <div className="mt-3 space-y-2">{[1, 2].map((item) => <div key={item} className="skeleton h-12" />)}</div>}
      {invitations.data && invitations.data.length === 0 && <p className="muted mt-3 rounded-xl border border-dashed border-slate-200 px-4 py-6 text-center dark:border-white/10">No {showClosed ? "" : "pending "}invitations.</p>}
      {invitations.data && invitations.data.length > 0 && (
        <div className="mt-3 overflow-x-auto rounded-xl border border-slate-100 dark:border-white/[0.06]">
          <table className="data-table block w-full text-left text-sm md:table md:min-w-[640px]">
            <thead className="hidden md:table-header-group"><tr><th className="px-4 py-2.5">Email</th><th className="px-4 py-2.5">Role</th><th className="px-4 py-2.5">Status</th><th className="px-4 py-2.5">Invited</th><th className="px-4 py-2.5 text-right">Actions</th></tr></thead>
            <tbody className="block md:table-row-group">
              {invitations.data.map((item) => (
                <tr key={item.id} className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-3 py-3 md:table-row md:p-0">
                  <td className="block w-full md:table-cell md:w-auto md:px-4 md:py-2.5"><p className="font-medium">{item.email}</p>{item.invited_by && <p className="text-xs text-slate-500">by {item.invited_by}</p>}</td>
                  <td className="block md:table-cell md:px-4 md:py-2.5"><span className={roleBadge[item.role]}>{item.role.toLowerCase()}</span></td>
                  <td className="block md:table-cell md:px-4 md:py-2.5"><span className={statusBadge[item.status]}>{item.status}</span></td>
                  <td className="block text-xs text-slate-500 md:table-cell md:px-4 md:py-2.5 md:text-sm" title={new Date(item.created_at).toLocaleString()}>
                    {formatRelativeTime(item.created_at)}
                    {item.status === "pending" && <span className="block text-xs">expires {new Date(item.expires_at).toLocaleDateString()}</span>}
                  </td>
                  <td className="ml-auto block md:ml-0 md:table-cell md:px-4 md:py-2.5">
                    <div className="flex justify-end gap-1">
                      {item.status !== "accepted" && (
                        <button onClick={() => resend.mutate(item.id)} disabled={resend.isPending} className="ghost-icon-button" aria-label={`Resend invitation to ${item.email}`} title="Send a new link">
                          {resend.isPending && resend.variables === item.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
                        </button>
                      )}
                      {item.status === "pending" && (
                        <button onClick={() => { if (window.confirm(`Revoke the invitation for ${item.email}?`)) revoke.mutate(item.id); }} className="ghost-icon-button hover:!bg-red-500/10 hover:!text-red-500" aria-label={`Revoke invitation for ${item.email}`} title="Revoke">
                          <Trash2 className="h-4 w-4" />
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

const MEMBERS_PAGE_SIZE = 20;

/** Role overview, plus a by-email role form for administrators. */
export function RolesPanel() {
  const me = useAuthStore((state) => state.user);
  const catalog = useRoleCatalog();
  const changeRole = useChangeRole();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<UserRole>("MANAGER");
  const canChange = catalog.data ? catalog.data.can_change_roles : me?.role === "ADMIN";

  const submit = () => {
    const target = email.trim();
    const self = me != null && target.toLowerCase() === me.email.toLowerCase();
    if (!confirmRoleChange({ email: target, role: self && me ? me.role : "USER" }, role, self)) return;
    changeRole.mutate({ target: { email: target }, role }, { onSuccess: () => setEmail("") });
  };

  return (
    <div className="surface-card mb-4 p-5">
      <div className="grid gap-3 sm:grid-cols-3">
        {(catalog.data?.items ?? []).map((item) => (
          <div key={item.role} className="rounded-xl border border-slate-100 p-3 dark:border-white/[0.06]">
            <div className="flex items-center justify-between gap-2">
              <span className={roleBadge[item.role]}>{item.label}</span>
              <span className="text-lg font-semibold tabular-nums" aria-label={`${item.members} with role ${item.label}`}>{item.members}</span>
            </div>
            <p className="mt-2 text-xs text-slate-500 dark:text-zinc-400">{item.description}</p>
          </div>
        ))}
        {catalog.isLoading && [1, 2, 3].map((item) => <div key={item} className="skeleton h-24 rounded-xl" />)}
      </div>
      {canChange ? (
        <form onSubmit={(event) => { event.preventDefault(); submit(); }} className="mt-4 flex flex-col gap-2 border-t border-slate-100 pt-4 dark:border-white/[0.06] md:flex-row md:items-center">
          <span className="flex items-center gap-2 text-sm font-medium md:mr-2"><UserCog className="h-4 w-4 text-brand-500" />Change role by email</span>
          <input type="email" value={email} onChange={(event) => setEmail(event.target.value)} className="field md:max-w-xs" placeholder="member@company.com" required aria-label="Member email" />
          <select value={role} onChange={(event) => setRole(event.target.value as UserRole)} className="field md:w-36" aria-label="New role">
            <option value="USER">User</option>
            <option value="MANAGER">Manager</option>
            <option value="ADMIN">Admin</option>
          </select>
          <button disabled={changeRole.isPending || !EMAIL_PATTERN.test(email.trim())} className="primary-button shrink-0">
            {changeRole.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <ShieldCheck className="h-4 w-4" />}Apply role
          </button>
        </form>
      ) : (
        <p className="muted mt-4 flex items-center gap-2 border-t border-slate-100 pt-4 text-sm dark:border-white/[0.06]">
          <ShieldCheck className="h-4 w-4" />Only administrators can change roles.
        </p>
      )}
    </div>
  );
}

/** Organization members: change role (admins), activate/deactivate, unlock, remove. */
export function MembersPanel() {
  const queryClient = useQueryClient();
  const me = useAuthStore((state) => state.user);
  const [search, setSearch] = useState("");
  const [page, setPage] = useState(1);
  const isAdmin = me?.role === "ADMIN";
  const changeRole = useChangeRole();

  const members = useQuery({
    queryKey: ["users", search, page],
    queryFn: async () => (await api.get<{ items: MemberRow[]; total: number }>("/users/", {
      params: { search: search.trim() || undefined, limit: MEMBERS_PAGE_SIZE, offset: (page - 1) * MEMBERS_PAGE_SIZE },
    })).data,
    placeholderData: (previous) => previous,
    // Picks up changes made elsewhere (another administrator, the API, the CLI).
    refetchInterval: 30_000,
  });
  const refresh = () => queryClient.invalidateQueries({ queryKey: ["users"] });
  const update = useMutation({
    mutationFn: ({ id, changes }: { id: number; changes: Partial<{ is_active: boolean; unlock: boolean }> }) => api.patch(`/users/${id}`, changes),
    onSuccess: () => void refresh(),
    meta: { errorToast: "Couldn't update the member" },
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/organizations/current/members/${id}`),
    onSuccess: () => {
      void refresh();
      void queryClient.invalidateQueries({ queryKey: ["organization"] });
    },
    meta: { successToast: "Member removed from the organization", errorToast: "Couldn't remove the member" },
  });

  const pageCount = Math.max(1, Math.ceil((members.data?.total ?? 0) / MEMBERS_PAGE_SIZE));

  return (
    <div>
      <RolesPanel />
      <div className="group relative mb-4">
        <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400 transition group-focus-within:text-brand-500" />
        <input value={search} onChange={(event) => { setSearch(event.target.value); setPage(1); }} className="field h-11 pl-10" placeholder="Search name or email" aria-label="Search members" />
      </div>
      {members.isError && <div className="alert-error">{getApiError(members.error)}</div>}
      {members.isLoading && <div className="surface-card space-y-3 p-5">{[1, 2, 3, 4].map((item) => <div key={item} className="skeleton h-12" />)}</div>}
      {members.data && members.data.items.length === 0 && (
        <div className="surface-card empty-state">
          <div className="empty-state-icon"><Users className="h-6 w-6" /></div>
          <p className="font-medium">No members found</p>
          <p className="muted mt-1">{search ? "Try a different search." : "Invite colleagues to get started."}</p>
        </div>
      )}
      {members.data && members.data.items.length > 0 && (
        <div className={cn("surface-card overflow-x-auto transition-opacity", members.isFetching && "opacity-70")}>
          {/* Below md each row restacks into a card: member, then role · status · actions. */}
          <table className="data-table block w-full text-left text-sm md:table md:min-w-[860px]">
            <thead className="hidden md:table-header-group"><tr><th className="px-5 py-3">Member</th><th className="px-5 py-3">Role</th><th className="px-5 py-3">Status</th><th className="px-5 py-3">Last sign-in</th><th className="px-5 py-3 text-right">Actions</th></tr></thead>
            <tbody className="block md:table-row-group">
              {members.data.items.map((member) => {
                const self = member.id === me?.id;
                return (
                  <tr key={member.id} className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 py-3 md:table-row md:p-0">
                    <td className="block w-full md:table-cell md:w-auto md:px-5 md:py-3">
                      <div className="flex items-center gap-3">
                        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-cyan-400 text-xs font-semibold text-white">{getInitials(member.full_name || member.email)}</span>
                        <div className="min-w-0"><p className="truncate font-medium">{member.full_name}{self && <span className="ml-1.5 text-xs font-normal text-slate-400">(you)</span>}</p><p className="truncate text-xs text-slate-500">{member.email}</p></div>
                      </div>
                    </td>
                    <td className="block md:table-cell md:px-5 md:py-3">
                      {isAdmin ? (
                        <div className="flex items-center gap-2">
                          <select
                            className="field h-9 w-32"
                            value={member.role}
                            disabled={changeRole.isPending}
                            onChange={(event) => {
                              const role = event.target.value as UserRole;
                              if (confirmRoleChange(member, role, self)) changeRole.mutate({ target: { id: member.id }, role });
                            }}
                            aria-label={`Role for ${member.email}`}
                          >
                            <option value="USER">User</option>
                            <option value="MANAGER">Manager</option>
                            <option value="ADMIN">Admin</option>
                          </select>
                          {changeRole.isPending && changeRole.variables && "id" in changeRole.variables.target && changeRole.variables.target.id === member.id && (
                            <Loader2 className="h-4 w-4 animate-spin text-slate-400" aria-label="Saving role" />
                          )}
                        </div>
                      ) : (
                        <span className={roleBadge[member.role]} title="Only administrators can change roles">{ROLE_LABEL[member.role]}</span>
                      )}
                    </td>
                    <td className="block md:table-cell md:px-5 md:py-3">
                      <div className="flex flex-wrap gap-1.5">
                        <span className={member.is_active ? "badge badge-success" : "badge badge-neutral"}>
                          <span className={`h-1.5 w-1.5 rounded-full ${member.is_active ? "bg-emerald-500" : "bg-slate-400"}`} />{member.is_active ? "Active" : "Deactivated"}
                        </span>
                        {member.is_locked && <span className="badge badge-warning">Locked</span>}
                      </div>
                    </td>
                    <td className="hidden md:table-cell md:px-5 md:py-3">
                      <Timestamp value={member.last_login_at} />
                    </td>
                    <td className="ml-auto block md:ml-0 md:table-cell md:px-5 md:py-3">
                      <div className="flex justify-end gap-1">
                        {member.is_locked && (
                          <button onClick={() => update.mutate({ id: member.id, changes: { unlock: true } }, { onSuccess: () => toast.success(`${member.email} can sign in again`) })} className="ghost-icon-button" aria-label={`Unlock ${member.email}`} title="Unlock sign-in">
                            <Unlock className="h-4 w-4" />
                          </button>
                        )}
                        {!self && (
                          <button
                            onClick={() => update.mutate({ id: member.id, changes: { is_active: !member.is_active } })}
                            className="ghost-icon-button"
                            aria-label={member.is_active ? `Deactivate ${member.email}` : `Reactivate ${member.email}`}
                            title={member.is_active ? "Deactivate (blocks sign-in)" : "Reactivate"}
                          >
                            {member.is_active ? <ShieldOff className="h-4 w-4" /> : <Check className="h-4 w-4" />}
                          </button>
                        )}
                        {isAdmin && !self && (
                          <button onClick={() => { if (window.confirm(`Remove ${member.email} from the organization? Documents they uploaded stay.`)) remove.mutate(member.id); }} className="ghost-icon-button hover:!bg-red-500/10 hover:!text-red-500" aria-label={`Remove ${member.email}`} title="Remove from organization">
                            <UserMinus className="h-4 w-4" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
      {members.data && <Pagination page={page} pageCount={pageCount} onChange={setPage} total={members.data.total} pageSize={MEMBERS_PAGE_SIZE} noun="member" />}
      {isAdmin && <UnassignedAccountsPanel />}
    </div>
  );
}

/**
 * People who signed up on their own and belong to no organization. They aren't
 * members (and aren't counted) until they accept an invitation: joining moves
 * their personal documents into the organization, so it stays their choice.
 */
export function UnassignedAccountsPanel() {
  const queryClient = useQueryClient();
  const [page, setPage] = useState(1);
  const accounts = useQuery({
    queryKey: ["users", "unassigned", page],
    queryFn: async () => (await api.get<{ items: UnassignedAccount[]; total: number }>("/users/unassigned", {
      params: { limit: MEMBERS_PAGE_SIZE, offset: (page - 1) * MEMBERS_PAGE_SIZE },
    })).data,
    placeholderData: (previous) => previous,
    refetchInterval: 30_000,
    retry: (count, error) => getApiStatus(error) !== 403 && count < 2,
  });
  const invite = useMutation({
    mutationFn: async (email: string) => (await api.post<Invitation>("/organizations/current/invitations", { email, role: "USER" })).data,
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: ["users", "unassigned"] });
      void queryClient.invalidateQueries({ queryKey: ["invitations"] });
      if (data.email_sent) {
        toast.success(`Invitation emailed to ${data.email}`);
      } else if (data.invite_url) {
        void copyText(data.invite_url, `Invitation link for ${data.email} copied — send it to them`);
      }
    },
    meta: { errorToast: "Couldn't send the invitation" },
  });

  // Turned off on the server (ADMINS_SEE_UNASSIGNED_ACCOUNTS=false), or nobody to show.
  if (accounts.isError && getApiStatus(accounts.error) === 403) return null;
  if (!Array.isArray(accounts.data?.items) || accounts.data.items.length === 0) return null;
  const pageCount = Math.max(1, Math.ceil(accounts.data.total / MEMBERS_PAGE_SIZE));

  return (
    <section className="mt-8" aria-labelledby="unassigned-heading">
      <h2 id="unassigned-heading" className="flex items-center gap-2 font-semibold">
        <Users className="h-4 w-4 text-brand-500" />Accounts not in an organization
        <span className="badge badge-neutral tabular-nums">{accounts.data.total}</span>
      </h2>
      <p className="muted mb-3 mt-1 text-sm">
        These people signed up on their own, so they aren&apos;t members yet and can&apos;t see the organization&apos;s documents.
        Invite them; they join as users when they accept.
      </p>
      <div className={cn("surface-card overflow-x-auto transition-opacity", accounts.isFetching && "opacity-70")}>
        <table className="data-table w-full text-left text-sm">
          <thead><tr><th className="px-5 py-3">Account</th><th className="px-5 py-3">Signed up</th><th className="hidden px-5 py-3 md:table-cell">Last sign-in</th><th className="px-5 py-3 text-right">Action</th></tr></thead>
          <tbody>
            {accounts.data.items.map((account) => (
              <tr key={account.id}>
                <td className="px-5 py-3">
                  <div className="flex items-center gap-3">
                    <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-slate-200 text-xs font-semibold text-slate-600 dark:bg-white/10 dark:text-zinc-300">{getInitials(account.full_name || account.email)}</span>
                    <div className="min-w-0">
                      <p className="truncate font-medium">{account.full_name}{!account.is_active && <span className="badge badge-neutral ml-2">Deactivated</span>}</p>
                      <p className="truncate text-xs text-slate-500">{account.email}</p>
                    </div>
                  </div>
                </td>
                <td className="px-5 py-3"><Timestamp value={account.created_at} /></td>
                <td className="hidden px-5 py-3 md:table-cell"><Timestamp value={account.last_login_at} /></td>
                <td className="px-5 py-3 text-right">
                  <button
                    onClick={() => invite.mutate(account.email)}
                    disabled={invite.isPending}
                    className="secondary-button h-9 text-sm"
                    aria-label={`${account.invited ? "Invite again" : "Invite"} ${account.email}`}
                  >
                    {invite.isPending && invite.variables === account.email ? <Loader2 className="h-4 w-4 animate-spin" /> : <MailPlus className="h-4 w-4" />}
                    {account.invited ? "Invite again" : "Invite"}
                  </button>
                  {account.invited && <p className="mt-1 text-xs text-slate-500">Invitation pending</p>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <Pagination page={page} pageCount={pageCount} onChange={setPage} total={accounts.data.total} pageSize={MEMBERS_PAGE_SIZE} noun="account" />
    </section>
  );
}
