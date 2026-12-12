"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Plus, Users } from "lucide-react";
import { useEffect, useState } from "react";
import Link from "next/link";
import { api, getApiError } from "@/lib/api";
import { PageHeader } from "@/components/ui/page-header";

type Workspace = { id: number; name: string; slug: string };

const accents = [
  "from-brand-500 to-violet-500",
  "from-cyan-500 to-sky-500",
  "from-fuchsia-500 to-pink-500",
  "from-emerald-500 to-teal-500",
  "from-amber-500 to-orange-500",
];

export default function WorkspacesPage() {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: async () => (await api.get<Workspace[]>("/workspaces/")).data,
  });
  const create = useMutation({
    mutationFn: () => api.post("/workspaces/", { name, slug: name.toLowerCase().trim().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") }),
    onSuccess: () => { setOpen(false); setName(""); queryClient.invalidateQueries({ queryKey: ["workspaces"] }); },
  });

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => { if (event.key === "Escape") setOpen(false); };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open]);

  return (
    <div className="page-shell">
      <PageHeader
        icon={Users}
        eyebrow="Teams"
        title="Workspaces"
        description="Organize knowledge and team access."
        actions={<button onClick={() => setOpen(true)} className="primary-button"><Plus className="h-4 w-4" />New workspace</button>}
      />
      {workspaces.isError && <div className="alert-error mb-4">{getApiError(workspaces.error)}</div>}
      {workspaces.isLoading ? <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">{[1, 2, 3].map((item) => <div key={item} className="skeleton h-44 rounded-2xl" />)}</div> : (
        <div className="stagger grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {(workspaces.data || []).map((workspace, index) => (
            <Link key={workspace.id} href={`/workspaces/${workspace.id}`} className="surface-card card-hover group relative overflow-hidden p-5">
              <div className={`pointer-events-none absolute -right-12 -top-12 h-32 w-32 rounded-full bg-gradient-to-br ${accents[index % accents.length]} opacity-15 blur-2xl transition-opacity duration-500 group-hover:opacity-35`} />
              <div className={`relative flex h-12 w-12 items-center justify-center rounded-2xl bg-gradient-to-br ${accents[index % accents.length]} text-lg font-semibold text-white shadow-md transition-transform duration-300 group-hover:rotate-6 group-hover:scale-110`}>
                {workspace.name.trim().charAt(0).toUpperCase() || "W"}
              </div>
              <h2 className="relative mt-4 font-semibold">{workspace.name}</h2>
              <p className="relative mt-1 font-mono text-xs text-slate-500 dark:text-zinc-500">/{workspace.slug}</p>
              <div className="relative mt-5 flex items-center justify-between border-t border-slate-100 pt-4 text-sm font-medium text-brand-600 dark:border-white/[0.06] dark:text-brand-300">
                Open workspace
                <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-1" />
              </div>
            </Link>
          ))}
          {(workspaces.data || []).length === 0 && (
            <div className="surface-card empty-state col-span-full">
              <div className="empty-state-icon"><Users className="h-6 w-6" /></div>
              <p className="font-medium">No workspaces yet</p>
              <p className="muted mt-1">Workspaces keep documents and people organized by team.</p>
              <button onClick={() => setOpen(true)} className="primary-button mt-5"><Plus className="h-4 w-4" />Create your first workspace</button>
            </div>
          )}
        </div>
      )}
      {open && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" onClick={() => setOpen(false)}>
          <form onSubmit={(event) => { event.preventDefault(); if (name.trim()) create.mutate(); }} className="surface-card modal-panel w-full max-w-md p-6" onClick={(event) => event.stopPropagation()}>
            <h2 className="text-lg font-semibold">Create workspace</h2>
            <p className="muted mt-1">Give your team a shared space for documents.</p>
            <label className="mt-5 block text-sm font-medium">Workspace name<input autoFocus value={name} onChange={(event) => setName(event.target.value)} className="field mt-2" required placeholder="e.g. Legal & Compliance" /></label>
            {create.isError && <p className="mt-3 text-sm text-red-500">{getApiError(create.error)}</p>}
            <div className="mt-6 flex justify-end gap-2"><button type="button" onClick={() => setOpen(false)} className="secondary-button">Cancel</button><button disabled={create.isPending} className="primary-button">{create.isPending ? "Creating..." : "Create"}</button></div>
          </form>
        </div>
      )}
    </div>
  );
}
