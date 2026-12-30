/*
"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { BookOpen, Code2, ExternalLink, KeyRound, Loader2, Plus, Send, Trash2, Webhook as WebhookIcon } from "lucide-react";
import { useState, type FormEvent } from "react";
import { API_URL, api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import { useAuthStore } from "@/stores/auth";
import { PageHeader } from "@/components/ui/page-header";
import { toast } from "@/components/ui/toaster";
import { curlExample, formatDuration } from "@/components/platform/helpers";
import { CopyButton, ShowOnce } from "@/components/platform/ui";

type ApiKey = { id: number; name: string; prefix: string; created_at: string; last_used_at: string | null; revoked_at: string | null; active: boolean };
type WebhookItem = {
  id: number;
  url: string;
  events: string[];
  is_active: boolean;
  scope: "organization" | "personal";
  secret_hint: string | null;
  last_status: number | null;
  last_error: string | null;
  deliveries: number;
  created_at: string;
};
type Delivery = { id: number; event: string; status_code: number | null; ok: boolean; error: string | null; duration_ms: number; created_at: string };
type EventInfo = { event: string; description: string };

export default function DeveloperSettingsPage() {
  return (
    <div className="page-shell">
      <PageHeader icon={Code2} eyebrow="Settings" title="API & Webhooks" description="Use KnowledgeSphere from your own scripts and get notified when things happen." />
      <div className="space-y-6">
        <ApiKeysSection />
        <WebhooksSection />
        <UsageGuide />
      </div>
    </div>
  );
}

function ApiKeysSection() {
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [created, setCreated] = useState<string | null>(null);
  const keys = useQuery({ queryKey: ["api-keys"], queryFn: async () => (await api.get<ApiKey[]>("/api-keys")).data });
  const create = useMutation({
    mutationFn: async () => (await api.post<ApiKey & { key: string }>("/api-keys", { name: name.trim() })).data,
    onSuccess: (data) => { setCreated(data.key); setName(""); void queryClient.invalidateQueries({ queryKey: ["api-keys"] }); },
    onError: (error) => toast.error("Could not create the key", { description: getApiError(error) }),
  });
  const revoke = useMutation({
    mutationFn: (id: number) => api.delete(`/api-keys/${id}`),
    onSuccess: () => { toast.success("API key revoked"); void queryClient.invalidateQueries({ queryKey: ["api-keys"] }); },
    onError: (error) => toast.error("Could not revoke the key", { description: getApiError(error) }),
  });

  function submit(event: FormEvent) {
    event.preventDefault();
    if (name.trim()) create.mutate();
  }

  return (
    <section className="surface-card p-5">
      <h2 className="flex items-center gap-2 font-semibold"><KeyRound className="h-4 w-4 text-brand-500" />API keys</h2>
      <p className="muted mt-1 text-sm">A key acts as you, with your access. Keep it secret; revoke it if it leaks.</p>
      <form onSubmit={submit} className="mt-4 flex flex-wrap items-end gap-2">
        <div className="min-w-56 flex-1">
          <label htmlFor="api-key-name" className="text-xs font-medium">Key name</label>
          <input id="api-key-name" className="field mt-1" value={name} onChange={(event) => setName(event.target.value)} placeholder="CI pipeline" maxLength={200} />
        </div>
        <button type="submit" className="primary-button" disabled={!name.trim() || create.isPending}>
          {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}Create key
        </button>
      </form>
      {created && <div className="mt-4"><ShowOnce title="Your new API key" value={created} onDismiss={() => setCreated(null)} /></div>}
      {keys.isError && <div className="alert-error mt-3">{getApiError(keys.error)}</div>}
      {keys.data && keys.data.length === 0 && <p className="muted mt-4 text-sm">No API keys yet.</p>}
      {keys.data && keys.data.length > 0 && (
        <div className="mt-4 overflow-x-auto">
          <table className="data-table w-full min-w-[560px] text-left text-sm">
            <thead><tr><th className="py-2 pr-3">Name</th><th className="py-2 pr-3">Key</th><th className="py-2 pr-3">Created</th><th className="py-2 pr-3">Last used</th><th className="py-2 text-right"><span className="sr-only">Actions</span></th></tr></thead>
            <tbody>
              {keys.data.map((key) => (
                <tr key={key.id} className={cn(!key.active && "opacity-60")}>
                  <td className="py-2 pr-3 font-medium">{key.name}</td>
                  <td className="py-2 pr-3 font-mono text-xs">{key.prefix}…</td>
                  <td className="py-2 pr-3 text-slate-500">{formatRelativeTime(key.created_at)}</td>
                  <td className="py-2 pr-3 text-slate-500">{key.last_used_at ? formatRelativeTime(key.last_used_at) : "never"}</td>
                  <td className="py-2 text-right">
                    {key.active ? (
                      <button
                        type="button"
                        className="secondary-button h-8 px-3 text-xs"
                        onClick={() => { if (window.confirm(`Revoke "${key.name}"? Scripts using it stop working.`)) revoke.mutate(key.id); }}
                        aria-label={`Revoke ${key.name}`}
                      >
                        <Trash2 className="h-3.5 w-3.5" />Revoke
                      </button>
                    ) : <span className="badge badge-neutral">revoked</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function WebhooksSection() {
  const queryClient = useQueryClient();
  const user = useAuthStore((state) => state.user);
  const [url, setUrl] = useState("");
  const [selected, setSelected] = useState<string[]>(["document.processed"]);
  const [secret, setSecret] = useState<string | null>(null);
  const [openId, setOpenId] = useState<number | null>(null);
  const events = useQuery({ queryKey: ["webhook-events"], queryFn: async () => (await api.get<EventInfo[]>("/webhooks/events")).data, staleTime: Infinity });
  const hooks = useQuery({ queryKey: ["webhooks"], queryFn: async () => (await api.get<WebhookItem[]>("/webhooks")).data });
  const invalidate = () => void queryClient.invalidateQueries({ queryKey: ["webhooks"] });

  const create = useMutation({
    mutationFn: async () => (await api.post<WebhookItem & { secret: string }>("/webhooks", { url: url.trim(), events: selected })).data,
    onSuccess: (data) => { setSecret(data.secret); setUrl(""); invalidate(); },
    onError: (error) => toast.error("Could not add the webhook", { description: getApiError(error) }),
  });
  const update = useMutation({
    mutationFn: ({ id, is_active }: { id: number; is_active: boolean }) => api.patch(`/webhooks/${id}`, { is_active }),
    onSuccess: invalidate,
    onError: (error) => toast.error("Could not update the webhook", { description: getApiError(error) }),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api.delete(`/webhooks/${id}`),
    onSuccess: () => { toast.success("Webhook deleted"); invalidate(); },
    onError: (error) => toast.error("Could not delete the webhook", { description: getApiError(error) }),
  });
  const test = useMutation({
    mutationFn: async (id: number) => (await api.post<Delivery>(`/webhooks/${id}/test`)).data,
    onSuccess: (delivery, id) => {
      if (delivery.ok) toast.success("Test delivered", { description: `HTTP ${delivery.status_code} in ${formatDuration(delivery.duration_ms)}` });
      else toast.error("Test delivery failed", { description: delivery.error ?? `HTTP ${delivery.status_code}` });
      invalidate();
      void queryClient.invalidateQueries({ queryKey: ["webhook-deliveries", id] });
      setOpenId(id);
    },
    onError: (error) => toast.error("Could not send the test", { description: getApiError(error) }),
  });

  function toggle(event: string) {
    setSelected((current) => (current.includes(event) ? current.filter((item) => item !== event) : [...current, event]));
  }
  function submit(event: FormEvent) {
    event.preventDefault();
    if (url.trim() && selected.length) create.mutate();
  }

  return (
    <section className="surface-card p-5">
      <h2 className="flex items-center gap-2 font-semibold"><WebhookIcon className="h-4 w-4 text-brand-500" />Webhooks</h2>
      <p className="muted mt-1 text-sm">
        We POST a JSON event to your URL, signed with <code className="font-mono text-xs">X-KnowledgeSphere-Signature: sha256=…</code> (HMAC-SHA256 of the raw body with the webhook secret).
        {user?.role === "ADMIN" ? " Your webhooks receive events for the whole organization." : " Your webhooks receive events about your own documents and chats."}
      </p>
      <form onSubmit={submit} className="mt-4 space-y-3">
        <div>
          <label htmlFor="webhook-url" className="text-xs font-medium">Endpoint URL</label>
          <input id="webhook-url" type="url" className="field mt-1" value={url} onChange={(event) => setUrl(event.target.value)} placeholder="https://example.com/hooks/knowledgesphere" required />
        </div>
        <fieldset>
          <legend className="text-xs font-medium">Events</legend>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            {events.data?.map((item) => (
              <label key={item.event} className="flex items-start gap-2 rounded-xl border border-slate-200 p-2.5 text-sm dark:border-white/10">
                <input type="checkbox" className="mt-1" checked={selected.includes(item.event)} onChange={() => toggle(item.event)} />
                <span><span className="font-mono text-xs font-medium">{item.event}</span><span className="muted block text-xs">{item.description}</span></span>
              </label>
            ))}
          </div>
        </fieldset>
        <button type="submit" className="primary-button" disabled={!url.trim() || !selected.length || create.isPending}>
          {create.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Plus className="h-4 w-4" />}Add webhook
        </button>
      </form>
      {secret && <div className="mt-4"><ShowOnce title="Signing secret for your new webhook" value={secret} onDismiss={() => setSecret(null)} /></div>}
      {hooks.isError && <div className="alert-error mt-3">{getApiError(hooks.error)}</div>}
      {hooks.data && hooks.data.length === 0 && <p className="muted mt-4 text-sm">No webhooks yet.</p>}
      <ul className="mt-4 space-y-3">
        {hooks.data?.map((hook) => (
          <li key={hook.id} className="rounded-xl border border-slate-200 p-3 dark:border-white/10">
            <div className="flex flex-wrap items-start gap-3">
              <div className="min-w-0 flex-1">
                <p className="break-all font-mono text-xs font-medium">{hook.url}</p>
                <div className="mt-1.5 flex flex-wrap items-center gap-1.5 text-xs">
                  <span className={cn("badge", hook.is_active ? "badge-success" : "badge-neutral")}>{hook.is_active ? "active" : "paused"}</span>
                  <span className="badge badge-info">{hook.scope}</span>
                  {hook.events.map((event) => <span key={event} className="badge badge-neutral normal-case">{event}</span>)}
                  {hook.last_status !== null && <span className={cn("badge", hook.last_error ? "badge-danger" : "badge-success")}>last: HTTP {hook.last_status}</span>}
                  {hook.last_status === null && hook.last_error && <span className="badge badge-danger normal-case">last: failed</span>}
                </div>
                {hook.last_error && <p className="mt-1 text-xs text-red-600 dark:text-red-300">{hook.last_error}</p>}
              </div>
              <div className="flex flex-wrap gap-2">
                <button type="button" className="secondary-button h-8 px-3 text-xs" onClick={() => test.mutate(hook.id)} disabled={test.isPending && test.variables === hook.id}>
                  {test.isPending && test.variables === hook.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}Send test
                </button>
                <button type="button" className="secondary-button h-8 px-3 text-xs" onClick={() => update.mutate({ id: hook.id, is_active: !hook.is_active })}>
                  {hook.is_active ? "Pause" : "Resume"}
                </button>
                <button type="button" className="secondary-button h-8 px-3 text-xs" onClick={() => setOpenId(openId === hook.id ? null : hook.id)} aria-expanded={openId === hook.id}>
                  Deliveries ({hook.deliveries})
                </button>
                <button type="button" className="ghost-icon-button" onClick={() => { if (window.confirm("Delete this webhook?")) remove.mutate(hook.id); }} aria-label={`Delete webhook ${hook.url}`}>
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
            </div>
            {openId === hook.id && <Deliveries webhookId={hook.id} />}
          </li>
        ))}
      </ul>
    </section>
  );
}

function Deliveries({ webhookId }: { webhookId: number }) {
  const deliveries = useQuery({
    queryKey: ["webhook-deliveries", webhookId],
    queryFn: async () => (await api.get<Delivery[]>(`/webhooks/${webhookId}/deliveries`, { params: { limit: 20 } })).data,
    refetchInterval: 10_000,
  });
  if (deliveries.isLoading) return <div className="skeleton mt-3 h-16" />;
  if (deliveries.isError) return <div className="alert-error mt-3">{getApiError(deliveries.error)}</div>;
  if (!deliveries.data?.length) return <p className="muted mt-3 text-xs">No deliveries yet. Send a test to check the endpoint.</p>;
  return (
    <div className="mt-3 overflow-x-auto">
      <table className="data-table w-full min-w-[480px] text-left text-xs">
        <thead><tr><th className="py-1.5 pr-3">When</th><th className="py-1.5 pr-3">Event</th><th className="py-1.5 pr-3">Result</th><th className="py-1.5 text-right">Time</th></tr></thead>
        <tbody>
          {deliveries.data.map((item) => (
            <tr key={item.id}>
              <td className="py-1.5 pr-3 text-slate-500">{formatRelativeTime(item.created_at)}</td>
              <td className="py-1.5 pr-3 font-mono">{item.event}</td>
              <td className="py-1.5 pr-3">
                <span className={cn("badge", item.ok ? "badge-success" : "badge-danger")}>{item.status_code ? `HTTP ${item.status_code}` : "failed"}</span>
                {item.error && <span className="ml-2 text-red-600 dark:text-red-300">{item.error}</span>}
              </td>
              <td className="py-1.5 text-right tabular-nums">{formatDuration(item.duration_ms)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function UsageGuide() {
  const example = curlExample(API_URL, "ks_your_key");
  const verify = [
    "import hashlib, hmac",
    "",
    "def is_valid(raw_body: bytes, header: str, secret: str) -> bool:",
    "    expected = \"sha256=\" + hmac.new(secret.encode(), raw_body, hashlib.sha256).hexdigest()",
    "    return hmac.compare_digest(expected, header)",
  ].join("\n");
  return (
    <section className="surface-card p-5">
      <h2 className="flex items-center gap-2 font-semibold"><BookOpen className="h-4 w-4 text-brand-500" />Using the API</h2>
      <ol className="mt-3 list-decimal space-y-2 pl-5 text-sm text-slate-600 dark:text-zinc-300">
        <li>Create an API key above.</li>
        <li>Send it as <code className="font-mono text-xs">Authorization: Bearer ks_…</code> or <code className="font-mono text-xs">X-API-Key: ks_…</code> on any <code className="font-mono text-xs">/api/v1</code> endpoint.</li>
        <li>Every endpoint is described in the interactive API reference.</li>
      </ol>
      <div className="mt-4">
        <div className="flex items-center justify-between gap-2">
          <p className="text-xs font-medium">Ask a question</p>
          <CopyButton value={example} label="Copy example" />
        </div>
        <pre className="mt-2 overflow-x-auto rounded-xl bg-slate-950 p-4 font-mono text-xs leading-5 text-slate-100">{example}</pre>
      </div>
      <div className="mt-4">
        <p className="text-xs font-medium">Verify a webhook signature (Python)</p>
        <pre className="mt-2 overflow-x-auto rounded-xl bg-slate-950 p-4 font-mono text-xs leading-5 text-slate-100">{verify}</pre>
      </div>
      <div className="mt-4 flex flex-wrap gap-2">
        <a href={`${API_URL}/docs`} target="_blank" rel="noreferrer" className="secondary-button h-9"><ExternalLink className="h-4 w-4" />API reference (Swagger)</a>
        <a href={`${API_URL}/redoc`} target="_blank" rel="noreferrer" className="secondary-button h-9"><ExternalLink className="h-4 w-4" />ReDoc</a>
        <a href={`${API_URL}/openapi.json`} target="_blank" rel="noreferrer" className="secondary-button h-9"><ExternalLink className="h-4 w-4" />OpenAPI JSON</a>
      </div>
    </section>
  );
}
*/

export default function DeveloperSettingsPage() {
  return (
    <main className="page-shell">
      <h1 className="text-2xl font-semibold">API &amp; Webhooks</h1>
      <p className="muted mt-2 text-sm">This section is temporarily unavailable.</p>
    </main>
  );
}
