"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, FileText, UserPlus, Users } from "lucide-react";
import { useState } from "react";
import { api, getApiError, type DocumentItem } from "@/lib/api";
import { formatStatus, getInitials, statusBadgeClass } from "@/lib/utils";
import { FileIcon } from "@/components/ui/file-icon";
import { PageHeader } from "@/components/ui/page-header";

type Member = { user_id: number; full_name: string; email: string; role: string };
type UserList = { items: { id: number; full_name: string; email: string; role: string }[] };

export default function WorkspaceDetailsPage() {
  const params = useParams<{ workspaceId: string }>();
  const workspaceId = Number(params.workspaceId);
  const queryClient = useQueryClient();
  const [selectedUser, setSelectedUser] = useState("");
  const [role, setRole] = useState("USER");
  const [error, setError] = useState("");
  const members = useQuery({
    queryKey: ["workspace-members", workspaceId],
    queryFn: async () => (await api.get<Member[]>(`/workspaces/${workspaceId}/members`)).data,
  });
  const documents = useQuery({
    queryKey: ["documents", workspaceId],
    queryFn: async () => (await api.get<DocumentItem[]>("/documents/", { params: { workspace_id: workspaceId } })).data,
  });
  const users = useQuery({
    queryKey: ["users"],
    queryFn: async () => (await api.get<UserList>("/users/")).data.items,
    retry: false,
  });
  const addMember = useMutation({
    mutationFn: () => api.put(`/workspaces/${workspaceId}/members`, { user_id: Number(selectedUser), role }),
    onSuccess: () => {
      setSelectedUser("");
      setError("");
      queryClient.invalidateQueries({ queryKey: ["workspace-members", workspaceId] });
    },
    onError: (caught) => setError(getApiError(caught)),
  });
  const removeMember = useMutation({
    mutationFn: (id: number) => api.delete(`/workspaces/${workspaceId}/members/${id}`),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["workspace-members", workspaceId] }),
    onError: (caught) => setError(getApiError(caught)),
  });

  return (
    <div className="page-shell">
      <Link href="/workspaces" className="group mb-4 inline-flex items-center gap-1.5 text-sm font-medium text-brand-600 dark:text-brand-300">
        <ArrowLeft className="h-4 w-4 transition-transform group-hover:-translate-x-0.5" />Workspaces
      </Link>
      <PageHeader icon={Users} eyebrow="Workspace" title="Workspace overview" description="Workspace documents and member access." />
      {error && <div role="alert" className="alert-error mb-4">{error}</div>}
      <div className="stagger grid gap-6 xl:grid-cols-2">
        <section className="surface-card overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4 dark:border-white/[0.06]">
            <div><h2 className="font-semibold">Members</h2><p className="muted">People with access to this workspace.</p></div>
            <span className="icon-chip"><Users className="h-5 w-5" /></span>
          </div>
          <div className="flex flex-wrap gap-2 border-b border-slate-100 bg-slate-50/50 p-4 dark:border-white/[0.06] dark:bg-white/[0.015]">
            <select className="field min-w-0 flex-1" value={selectedUser} onChange={(event) => setSelectedUser(event.target.value)}><option value="">Select organization user</option>{(users.data || []).filter((item) => !(members.data || []).some((member) => member.user_id === item.id)).map((item) => <option key={item.id} value={item.id}>{item.full_name} · {item.email}</option>)}</select>
            <select className="field w-32" value={role} onChange={(event) => setRole(event.target.value)}><option value="USER">Member</option><option value="MANAGER">Manager</option></select>
            <button disabled={!selectedUser || addMember.isPending} onClick={() => addMember.mutate()} className="primary-button"><UserPlus className="h-4 w-4" />Add</button>
          </div>
          {members.isError && <p className="px-5 py-4 text-sm text-red-500">{getApiError(members.error)}</p>}
          {members.isLoading && <div className="space-y-3 p-5">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-11" />)}</div>}
          <div className="divide-y divide-slate-100 dark:divide-white/[0.05]">
            {(members.data || []).map((member) => (
              <div key={member.user_id} className="flex animate-fade-in items-center gap-3 px-5 py-3 transition-colors hover:bg-brand-50/40 dark:hover:bg-white/[0.025]">
                <div className="flex h-9 w-9 items-center justify-center rounded-full bg-gradient-to-br from-brand-500 to-cyan-400 text-xs font-semibold text-white">{getInitials(member.full_name)}</div>
                <div className="min-w-0 flex-1"><p className="truncate text-sm font-medium">{member.full_name}</p><p className="truncate text-xs text-slate-500">{member.email}</p></div>
                <span className={member.role === "MANAGER" ? "badge badge-info" : "badge badge-neutral"}>{member.role.toLowerCase()}</span>
                <button onClick={() => removeMember.mutate(member.user_id)} className="rounded-lg px-2 py-1 text-xs font-medium text-red-500 transition hover:bg-red-500/10">Remove</button>
              </div>
            ))}
          </div>
          {members.isSuccess && members.data.length === 0 && <p className="p-6 text-center text-sm text-slate-500">No members found.</p>}
        </section>
        <section className="surface-card overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-100 px-5 py-4 dark:border-white/[0.06]">
            <div><h2 className="font-semibold">Documents</h2><p className="muted">Files assigned to this workspace.</p></div>
            <span className="icon-chip"><FileText className="h-5 w-5" /></span>
          </div>
          {documents.isError && <p className="p-5 text-sm text-red-500">{getApiError(documents.error)}</p>}
          {documents.isLoading && <div className="space-y-3 p-5">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-11" />)}</div>}
          <div className="divide-y divide-slate-100 dark:divide-white/[0.05]">
            {(documents.data || []).map((document) => (
              <div key={document.id} className="flex animate-fade-in items-center gap-3 px-5 py-3 transition-colors hover:bg-brand-50/40 dark:hover:bg-white/[0.025]">
                <FileIcon filename={document.filename} size="sm" />
                <span className="min-w-0 flex-1 truncate text-sm">{document.filename}</span>
                <span className={statusBadgeClass(document.status)}>{formatStatus(document.status)}</span>
              </div>
            ))}
          </div>
          {documents.isSuccess && documents.data.length === 0 && <p className="p-6 text-center text-sm text-slate-500">No documents assigned.</p>}
        </section>
      </div>
    </div>
  );
}
