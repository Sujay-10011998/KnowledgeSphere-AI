"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownAZ, ArrowUpAZ, Copy, Download, Eye, FileText, Files, GitCompare, Globe, Grid2X2, List, MoreHorizontal, Plug, RefreshCw, Search, Tag, Trash2, Upload, X,
} from "lucide-react";
import { useDeferredValue, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { api, downloadFromApi, getApiError, type DocumentItem } from "@/lib/api";
import { normalizeTags } from "@/lib/file-types";
import { cn, formatBytes, formatStatus, statusBadgeClass } from "@/lib/utils";
import { TagChips } from "@/components/documents/tag-chips";
import { FileIcon } from "@/components/ui/file-icon";
import { PageHeader } from "@/components/ui/page-header";
import { Pagination } from "@/components/ui/pagination";
import { toast } from "@/components/ui/toaster";

const PAGE_SIZE = 25;
const SORTS = [
  { value: "created_at", label: "Upload date" },
  { value: "updated_at", label: "Last updated" },
  { value: "filename", label: "Name" },
  { value: "size", label: "Size" },
] as const;
const STATUSES = [
  { value: "", label: "Any status" },
  { value: "completed", label: "Ready" },
  { value: "processing", label: "Processing" },
  { value: "queued", label: "Queued" },
  { value: "failed", label: "Failed" },
];
type Sort = (typeof SORTS)[number]["value"];
/** GET /documents/ rows: AI tags and where the document came from. */
type ListedDocument = DocumentItem & {
  tags?: string[];
  source_type?: "upload" | "url" | "connector" | "recording";
  near_duplicate_of_id?: number | null;
};
type Workspace = { id: number; name: string };

export default function DocumentsPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const [view, setView] = useState<"grid" | "list">("list");
  const [filter, setFilter] = useState("");
  const search = useDeferredValue(filter.trim());
  const [sort, setSort] = useState<Sort>("created_at");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [status, setStatus] = useState("");
  const [workspaceId, setWorkspaceId] = useState("");
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState<number[]>([]);
  const [editing, setEditing] = useState<ListedDocument | null>(null);
  const [editName, setEditName] = useState("");
  const [editCategory, setEditCategory] = useState("uncategorized");
  const [editWorkspace, setEditWorkspace] = useState("");
  const [editTags, setEditTags] = useState("");
  const [tag, setTag] = useState("");

  useEffect(() => setPage(1), [search, sort, order, status, workspaceId, tag]);

  const workspaces = useQuery({
    queryKey: ["workspaces"],
    queryFn: async () => (await api.get<Workspace[]>("/workspaces/")).data,
  });
  const params = { search: search || undefined, sort, order, status: status || undefined, workspace_id: workspaceId ? Number(workspaceId) : undefined, tag: tag || undefined, limit: PAGE_SIZE, offset: (page - 1) * PAGE_SIZE };
  const documents = useQuery({
    queryKey: ["documents", "page", params],
    queryFn: async () => {
      const response = await api.get<ListedDocument[]>("/documents/", { params });
      return { items: response.data, total: Number(response.headers["x-total-count"] ?? response.data.length) };
    },
    placeholderData: keepPreviousData,
    // Keep statuses live while background processing is still running.
    refetchInterval: (query) =>
      query.state.data?.items.some((item) => item.status === "queued" || item.status === "processing") ? 3000 : false,
  });
  const invalidate = () => queryClient.invalidateQueries({ queryKey: ["documents"] });
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/documents/${id}`),
    onSuccess: (_data, id) => {
      setSelected((current) => current.filter((item) => item !== id));
      void invalidate();
    },
    meta: { successToast: "Document deleted", errorToast: "Couldn't delete the document" },
  });
  const reprocess = useMutation({
    mutationFn: (id: number) => api.post(`/documents/${id}/reprocess`),
    onSuccess: () => void invalidate(),
    meta: { successToast: "Re-indexing started", errorToast: "Couldn't re-index the document" },
  });
  const update = useMutation({
    mutationFn: () => api.patch(`/documents/${editing?.id}`, {
      filename: editName,
      category: editCategory,
      workspace_id: editWorkspace ? Number(editWorkspace) : null,
      tags: normalizeTags(editTags.split(",")),
    }),
    onSuccess: () => {
      setEditing(null);
      void invalidate();
    },
    meta: { successToast: "Document updated" },
  });

  async function download(document: ListedDocument) {
    try {
      await downloadFromApi(`/documents/${document.id}/download`, document.filename);
    } catch (error) {
      toast.error("Download failed", { description: getApiError(error) });
    }
  }
  function openEditor(document: ListedDocument) {
    setEditing(document);
    setEditName(document.filename);
    setEditCategory(document.category || "uncategorized");
    setEditWorkspace(document.workspace_id ? String(document.workspace_id) : "");
    setEditTags((document.tags ?? []).join(", "));
  }
  function toggleSelected(id: number) {
    setSelected((current) => (current.includes(id) ? current.filter((item) => item !== id) : [...current.slice(-4), id]));
  }

  const items = documents.data?.items ?? [];
  const total = documents.data?.total ?? 0;
  const pageCount = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const filtering = Boolean(search || status || workspaceId || tag);
  const busy = (document: ListedDocument) => document.status === "queued" || document.status === "processing" || (reprocess.isPending && reprocess.variables === document.id);

  return (
    <div className="page-shell">
      <PageHeader
        icon={Files}
        eyebrow="Library"
        title="Documents"
        description="Manage, preview and compare your uploaded knowledge."
        actions={<Link href="/upload" className="primary-button"><Upload className="h-4 w-4" />Upload documents</Link>}
      />
      <div className="mb-5 flex flex-col gap-3 xl:flex-row xl:items-center">
        <div className="group relative flex-1">
          <Search className="pointer-events-none absolute left-3.5 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400 transition group-focus-within:text-brand-500" />
          <input value={filter} onChange={(event) => setFilter(event.target.value)} className="field h-11 pl-10" placeholder="Search documents by name" aria-label="Search documents by name" />
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <select value={status} onChange={(event) => setStatus(event.target.value)} className="field h-11 w-36" aria-label="Filter by status">
            {STATUSES.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select>
          <select value={workspaceId} onChange={(event) => setWorkspaceId(event.target.value)} className="field h-11 w-44" aria-label="Filter by workspace">
            <option value="">All workspaces</option>
            {(workspaces.data || []).map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}
          </select>
          <div className="flex items-center">
            <select value={sort} onChange={(event) => setSort(event.target.value as Sort)} className="field h-11 w-36 rounded-r-none" aria-label="Sort by">
              {SORTS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select>
            <button
              onClick={() => setOrder((value) => (value === "asc" ? "desc" : "asc"))}
              className="secondary-button h-11 w-11 rounded-l-none border-l-0 px-0"
              aria-label={order === "asc" ? "Ascending order; switch to descending" : "Descending order; switch to ascending"}
              title={order === "asc" ? "Ascending" : "Descending"}
            >
              {order === "asc" ? <ArrowUpAZ className="h-4 w-4" /> : <ArrowDownAZ className="h-4 w-4" />}
            </button>
          </div>
          {/* Phones always get cards; the table needs a wider screen. */}
          <div className="relative hidden rounded-xl border border-slate-200 bg-white/80 p-1 dark:border-white/10 dark:bg-white/[0.03] md:flex">
            <span className={`absolute top-1 h-9 w-9 rounded-lg bg-gradient-to-br from-brand-500 to-violet-500 shadow-glow transition-all duration-300 ${view === "list" ? "left-1" : "left-10"}`} />
            <button onClick={() => setView("list")} className={`relative flex h-9 w-9 items-center justify-center rounded-lg transition-colors ${view === "list" ? "text-white" : "text-slate-500"}`} aria-label="List view" aria-pressed={view === "list"}><List className="h-4 w-4" /></button>
            <button onClick={() => setView("grid")} className={`relative flex h-9 w-9 items-center justify-center rounded-lg transition-colors ${view === "grid" ? "text-white" : "text-slate-500"}`} aria-label="Grid view" aria-pressed={view === "grid"}><Grid2X2 className="h-4 w-4" /></button>
          </div>
        </div>
      </div>

      {tag && (
        <div className="mb-4 flex items-center gap-2 text-sm">
          <Tag className="h-4 w-4 text-brand-500" />
          <span>Tagged</span>
          <button onClick={() => setTag("")} className="badge badge-info" aria-label={`Remove tag filter ${tag}`}>{tag}<X className="h-3 w-3" /></button>
        </div>
      )}

      {selected.length > 0 && (
        <div className="mb-4 flex animate-fade-in flex-wrap items-center gap-3 rounded-2xl border border-brand-200 bg-brand-50/80 px-4 py-2.5 text-sm dark:border-brand-400/20 dark:bg-brand-400/10">
          <GitCompare className="h-4 w-4 text-brand-600 dark:text-brand-300" />
          <span className="flex-1">{selected.length === 1 ? "Select at least one more document to compare (up to 5)." : `${selected.length} documents selected.`}</span>
          <button disabled={selected.length < 2} onClick={() => router.push(`/compare?ids=${selected.join(",")}`)} className="primary-button h-9">
            <GitCompare className="h-4 w-4" />Compare
          </button>
          <button onClick={() => setSelected([])} className="ghost-icon-button" aria-label="Clear selection"><X className="h-4 w-4" /></button>
        </div>
      )}

      {documents.isLoading && <div className="surface-card space-y-3 p-5">{[1, 2, 3, 4, 5].map((item) => <div key={item} className="skeleton h-12" />)}</div>}
      {documents.isError && <div className="alert-error">{getApiError(documents.error)}</div>}
      {documents.isSuccess && items.length === 0 && (
        <div className="surface-card empty-state min-h-72">
          <div className="empty-state-icon"><FileText className="h-6 w-6" /></div>
          <p className="font-medium">{filtering ? "No matching documents" : "No documents yet"}</p>
          <p className="muted mt-1">{filtering ? "Try a different search or clear the filters." : "Upload files to build your knowledge library."}</p>
          {filtering
            ? <button onClick={() => { setFilter(""); setStatus(""); setWorkspaceId(""); setTag(""); }} className="secondary-button mt-5">Clear filters</button>
            : <Link href="/upload" className="primary-button mt-5"><Upload className="h-4 w-4" />Upload a document</Link>}
        </div>
      )}
      <div className={cn("transition-opacity", documents.isPlaceholderData && "opacity-60")}>
        {items.length > 0 && (
          <div className={cn("stagger grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4", view === "list" && "md:hidden")}>
            {items.map((document) => (
              <article key={document.id} className={cn("surface-card card-hover relative min-w-0 p-4", selected.includes(document.id) && "!border-brand-400 ring-2 ring-brand-400/30")}>
                <div className="flex items-start justify-between">
                  <FileIcon filename={document.filename} />
                  <div className="flex items-center gap-1">
                    <input type="checkbox" checked={selected.includes(document.id)} onChange={() => toggleSelected(document.id)} className="h-4 w-4 accent-brand-500" aria-label={`Select ${document.filename} to compare`} title="Select to compare" />
                    <button className="ghost-icon-button" onClick={() => openEditor(document)} aria-label={`Edit ${document.filename}`}><MoreHorizontal className="h-5 w-5" /></button>
                  </div>
                </div>
                <Link href={`/documents/${document.id}`} className="mt-4 block truncate font-medium hover:text-brand-600 dark:hover:text-brand-300" title={document.filename}>{document.filename}</Link>
                <div className="mt-2 flex flex-wrap items-center gap-2 text-xs text-slate-500 dark:text-zinc-500"><span className={statusBadgeClass(document.status)}>{formatStatus(document.status)}</span><span>{formatBytes(document.size_bytes)}</span><span>· {document.category || "uncategorized"}</span><SourceBadge document={document} /></div>
                <TagChips tags={document.tags ?? []} onSelect={setTag} className="mt-2" limit={4} />
                <div className="mt-4 flex gap-2">
                  <Link href={`/documents/${document.id}`} className="secondary-button h-8 flex-1 px-2"><Eye className="h-4 w-4" />Open</Link>
                  <button onClick={() => void download(document)} className="secondary-button h-8 w-9 px-0" aria-label={`Download ${document.filename}`}><Download className="h-4 w-4" /></button>
                  <ReprocessButton busy={busy(document)} filename={document.filename} onClick={() => reprocess.mutate(document.id)} className="secondary-button h-8 w-9 px-0" />
                  <button onClick={() => { if (confirm(`Delete ${document.filename}?`)) remove.mutate(document.id); }} className="secondary-button h-8 w-9 px-0 text-red-600" aria-label={`Delete ${document.filename}`}><Trash2 className="h-4 w-4" /></button>
                </div>
              </article>
            ))}
          </div>
        )}
        {items.length > 0 && view === "list" && (
          <div className="surface-card hidden animate-fade-up overflow-x-auto md:block">
            <table className="data-table w-full min-w-[760px] text-left text-sm">
              <thead><tr><th className="w-10 py-3 pl-5"><span className="sr-only">Compare</span></th><th className="px-3 py-3">Name</th><th className="px-5 py-3">Category</th><th className="px-5 py-3">Status</th><th className="px-5 py-3">Size</th><th className="px-5 py-3">Uploaded</th><th className="px-5 py-3 text-right">Actions</th></tr></thead>
              <tbody>
                {items.map((document) => (
                  <tr key={document.id} className={cn(selected.includes(document.id) && "bg-brand-50/60 dark:bg-brand-400/[0.06]")}>
                    <td className="py-3 pl-5"><input type="checkbox" checked={selected.includes(document.id)} onChange={() => toggleSelected(document.id)} className="h-4 w-4 accent-brand-500" aria-label={`Select ${document.filename} to compare`} /></td>
                    <td className="px-3 py-3"><Link href={`/documents/${document.id}`} className="flex items-center gap-3 font-medium hover:text-brand-600 dark:hover:text-brand-300"><FileIcon filename={document.filename} size="sm" /><span className="truncate">{document.filename}</span></Link>
                      {(Boolean(document.tags?.length) || Boolean(document.near_duplicate_of_id) || (document.source_type ?? "upload") !== "upload") && (
                        <div className="mt-1 flex flex-wrap items-center gap-1 pl-11"><SourceBadge document={document} /><TagChips tags={document.tags ?? []} onSelect={setTag} limit={4} /></div>
                      )}</td>
                    <td className="px-5 py-3 text-slate-500">{document.category || "uncategorized"}</td>
                    <td className="px-5 py-3"><span className={statusBadgeClass(document.status)}>{formatStatus(document.status)}</span></td>
                    <td className="px-5 py-3 text-slate-500">{formatBytes(document.size_bytes)}</td>
                    <td className="px-5 py-3 text-slate-500">{new Date(document.created_at).toLocaleDateString()}</td>
                    <td className="px-5 py-3">
                      <div className="flex justify-end gap-1">
                        <Link href={`/documents/${document.id}`} className="ghost-icon-button" aria-label={`Open ${document.filename}`} title="Open"><Eye className="h-4 w-4" /></Link>
                        <button onClick={() => void download(document)} className="ghost-icon-button" aria-label={`Download ${document.filename}`} title="Download"><Download className="h-4 w-4" /></button>
                        <ReprocessButton busy={busy(document)} filename={document.filename} onClick={() => reprocess.mutate(document.id)} />
                        <button onClick={() => openEditor(document)} className="ghost-icon-button" aria-label={`Edit ${document.filename}`} title="Edit details"><MoreHorizontal className="h-4 w-4" /></button>
                        <button onClick={() => { if (confirm(`Delete ${document.filename}?`)) remove.mutate(document.id); }} className="ghost-icon-button hover:!bg-red-500/10 hover:!text-red-500" aria-label={`Delete ${document.filename}`} title="Delete"><Trash2 className="h-4 w-4" /></button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
      {documents.isSuccess && total > 0 && <Pagination page={page} pageCount={pageCount} onChange={setPage} total={total} pageSize={PAGE_SIZE} noun="document" />}

      {editing && (
        <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby="edit-document-title" onClick={() => setEditing(null)}>
          <form onSubmit={(event) => { event.preventDefault(); update.mutate(); }} className="surface-card modal-panel w-full max-w-md p-6" onClick={(event) => event.stopPropagation()}>
            <div className="flex items-center gap-3"><FileIcon filename={editing.filename} /><div><h2 id="edit-document-title" className="text-lg font-semibold">Document details</h2><p className="muted">Rename, categorize or move this file.</p></div></div>
            <label className="mt-5 block text-sm font-medium">Name<input className="field mt-2" value={editName} onChange={(event) => setEditName(event.target.value)} required /></label>
            <label className="mt-4 block text-sm font-medium">Category<input className="field mt-2" value={editCategory} onChange={(event) => setEditCategory(event.target.value)} maxLength={100} /></label>
            <label className="mt-4 block text-sm font-medium">Tags <span className="font-normal text-slate-400">(comma separated)</span><input className="field mt-2" value={editTags} onChange={(event) => setEditTags(event.target.value)} placeholder="e.g. hr, leave, 2026" maxLength={900} /></label>
            <label className="mt-4 block text-sm font-medium">Workspace<select className="field mt-2" value={editWorkspace} onChange={(event) => setEditWorkspace(event.target.value)}><option value="">No workspace</option>{(workspaces.data || []).map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}</select></label>
            {update.isError && <p className="mt-3 text-sm text-red-600">{getApiError(update.error)}</p>}
            <div className="mt-6 flex justify-end gap-2"><button type="button" className="secondary-button" onClick={() => setEditing(null)}>Cancel</button><button disabled={update.isPending} className="primary-button">{update.isPending ? "Saving..." : "Save changes"}</button></div>
          </form>
        </div>
      )}
    </div>
  );
}

function ReprocessButton({ busy, filename, onClick, className = "ghost-icon-button" }: { busy: boolean; filename: string; onClick: () => void; className?: string }) {
  return (
    <button
      onClick={onClick}
      disabled={busy}
      className={`${className} disabled:cursor-not-allowed disabled:opacity-60`}
      aria-label={`Re-index ${filename}`}
      title={busy ? "Processing…" : "Re-index: extract, chunk and embed this document again"}
    >
      <RefreshCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} />
    </button>
  );
}

function SourceBadge({ document }: { document: ListedDocument }) {
  if (document.near_duplicate_of_id) {
    return (
      <Link href={`/documents/${document.near_duplicate_of_id}`} className="badge badge-warning py-0 text-[10px]" title="Nearly the same text as an earlier document">
        <Copy className="h-3 w-3" />Near-duplicate
      </Link>
    );
  }
  if (document.source_type === "url") return <span className="badge badge-neutral py-0 text-[10px]" title="Imported from a web page"><Globe className="h-3 w-3" />Web</span>;
  if (document.source_type === "connector") return <span className="badge badge-neutral py-0 text-[10px]" title="Synced by a connector"><Plug className="h-3 w-3" />Synced</span>;
  return null;
}
