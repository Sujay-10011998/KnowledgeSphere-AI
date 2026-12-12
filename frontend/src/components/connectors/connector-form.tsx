"use client";

import { useMutation, useQuery } from "@tanstack/react-query";
import { CheckCircle2, Info, KeyRound, Loader2, PlugZap, X, XCircle } from "lucide-react";
import { useId, useState } from "react";
import { api, getApiError } from "@/lib/api";
import { cn } from "@/lib/utils";
import { INTERVALS, type Connector, type ConnectorField, type ConnectorKind, type TestResult } from "@/components/connectors/types";

type Workspace = { id: number; name: string };
type KnowledgeBase = { id: number; name: string; workspace_id: number | null };
type Values = Record<string, string | number | boolean>;

function initialConfig(kind: ConnectorKind, connector?: Connector): Values {
  const values: Values = {};
  for (const field of kind.config_fields) {
    const stored = connector?.config[field.key];
    values[field.key] = stored ?? field.default ?? (field.kind === "boolean" ? false : "");
  }
  return values;
}

/** Create or edit a connector. Credentials are write-only: blank fields keep what is stored. */
export function ConnectorForm({
  kind, connector, onClose, onSaved,
}: { kind: ConnectorKind; connector?: Connector; onClose: () => void; onSaved: (connector: Connector) => void }) {
  const titleId = useId();
  const [name, setName] = useState(connector?.name ?? kind.label);
  const [config, setConfig] = useState<Values>(() => initialConfig(kind, connector));
  const [credentials, setCredentials] = useState<Record<string, string>>({});
  const [interval, setSyncInterval] = useState(connector?.sync_interval_minutes ?? 360);
  const [workspaceId, setWorkspaceId] = useState(connector?.workspace_id ? String(connector.workspace_id) : "");
  const [knowledgeBaseId, setKnowledgeBaseId] = useState(connector?.knowledge_base_id ? String(connector.knowledge_base_id) : "");
  const [active, setActive] = useState(connector?.is_active ?? true);
  const [test, setTest] = useState<TestResult | null>(null);

  const workspaces = useQuery({ queryKey: ["workspaces"], queryFn: async () => (await api.get<Workspace[]>("/workspaces/")).data });
  const bases = useQuery({ queryKey: ["knowledge-bases"], queryFn: async () => (await api.get<KnowledgeBase[]>("/knowledge-bases/")).data });

  const filledCredentials = Object.fromEntries(Object.entries(credentials).filter(([, value]) => value.trim()));
  const body = {
    name: name.trim(),
    config,
    credentials: filledCredentials,
    sync_interval_minutes: interval,
    workspace_id: workspaceId ? Number(workspaceId) : null,
    knowledge_base_id: knowledgeBaseId ? Number(knowledgeBaseId) : null,
    is_active: active,
  };
  const save = useMutation({
    mutationFn: async () => (connector
      ? await api.patch<Connector>(`/connectors/${connector.id}`, body)
      : await api.post<Connector>("/connectors/", { kind: kind.kind, ...body })).data,
    onSuccess: onSaved,
  });
  const runTest = useMutation({
    // Unsaved changes are tested as typed; an existing connector with no new credentials is tested as stored.
    mutationFn: async () => (connector && !Object.keys(filledCredentials).length && JSON.stringify(config) === JSON.stringify(initialConfig(kind, connector))
      ? await api.post<TestResult>(`/connectors/${connector.id}/test`, {}, { timeout: 60_000 })
      : await api.post<TestResult>("/connectors/test", { kind: kind.kind, config, credentials: filledCredentials }, { timeout: 60_000 })).data,
    onMutate: () => setTest(null),
    onSuccess: setTest,
    onError: (error) => setTest({ ok: false, message: getApiError(error) }),
  });

  const visibleBases = (bases.data ?? []).filter((base) => base.workspace_id === null || String(base.workspace_id) === workspaceId);
  const canTestStored = Boolean(connector) || kind.credential_fields.every((field) => !field.required || credentials[field.key]?.trim());

  return (
    <div className="modal-backdrop" role="dialog" aria-modal="true" aria-labelledby={titleId} onClick={onClose}>
      <form
        onSubmit={(event) => { event.preventDefault(); save.mutate(); }}
        className="surface-card modal-panel max-h-[92vh] w-full max-w-2xl overflow-y-auto p-6"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="flex items-start gap-3">
          <span className="icon-chip"><PlugZap className="h-5 w-5" /></span>
          <div className="min-w-0 flex-1">
            <h2 id={titleId} className="text-lg font-semibold">{connector ? `Edit ${connector.name}` : `Connect ${kind.label}`}</h2>
            <p className="muted">{kind.description}</p>
          </div>
          <button type="button" onClick={onClose} className="ghost-icon-button" aria-label="Close"><X className="h-4 w-4" /></button>
        </div>

        <details className="mt-4 rounded-xl border border-brand-200/70 bg-brand-50/60 p-3 text-sm dark:border-brand-400/20 dark:bg-brand-400/[0.06]" open={!connector}>
          <summary className="flex cursor-pointer items-center gap-2 font-medium text-brand-700 dark:text-brand-200"><Info className="h-4 w-4" />How to get the credentials</summary>
          <p className="mt-2 leading-6 text-slate-700 dark:text-zinc-300">{kind.help}</p>
        </details>

        <label className="mt-5 block text-sm font-medium">
          Name
          <input value={name} onChange={(event) => setName(event.target.value)} className="field mt-2" maxLength={200} required />
        </label>

        {kind.config_fields.length > 0 && (
          <fieldset className="mt-5">
            <legend className="text-xs font-semibold uppercase tracking-wide text-slate-500">Source</legend>
            <div className="mt-2 grid gap-4 sm:grid-cols-2">
              {kind.config_fields.map((field) => (
                <FieldInput key={field.key} field={field} value={config[field.key]} onChange={(value) => setConfig((current) => ({ ...current, [field.key]: value }))} />
              ))}
            </div>
          </fieldset>
        )}

        {kind.credential_fields.length > 0 && (
          <fieldset className="mt-5">
            <legend className="flex items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-slate-500"><KeyRound className="h-3.5 w-3.5" />Credentials (encrypted, never shown again)</legend>
            {connector && !connector.credentials_readable && (
              <div className="alert-warning mt-2 text-sm">The stored credentials can&apos;t be decrypted (the server key changed). Enter them again.</div>
            )}
            <div className="mt-2 grid gap-4 sm:grid-cols-2">
              {kind.credential_fields.map((field) => {
                const stored = connector?.credentials_set[field.key];
                return (
                  <FieldInput
                    key={field.key}
                    field={{ ...field, required: field.required && !stored, placeholder: stored ? `Saved (${stored}): leave blank to keep` : field.placeholder }}
                    value={credentials[field.key] ?? ""}
                    onChange={(value) => setCredentials((current) => ({ ...current, [field.key]: String(value) }))}
                    secret
                  />
                );
              })}
            </div>
          </fieldset>
        )}

        <fieldset className="mt-5">
          <legend className="text-xs font-semibold uppercase tracking-wide text-slate-500">Sync</legend>
          <div className="mt-2 grid gap-4 sm:grid-cols-3">
            <label className="block text-sm font-medium">
              Schedule
              <select value={interval} onChange={(event) => setSyncInterval(Number(event.target.value))} className="field mt-2">
                {INTERVALS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
                {!INTERVALS.some((item) => item.value === interval) && <option value={interval}>Every {interval} minutes</option>}
              </select>
            </label>
            <label className="block text-sm font-medium">
              Workspace
              <select value={workspaceId} onChange={(event) => { setWorkspaceId(event.target.value); setKnowledgeBaseId(""); }} className="field mt-2">
                <option value="">No workspace</option>
                {(workspaces.data ?? []).map((workspace) => <option key={workspace.id} value={workspace.id}>{workspace.name}</option>)}
              </select>
            </label>
            <label className="block text-sm font-medium">
              Knowledge base
              <select value={knowledgeBaseId} onChange={(event) => setKnowledgeBaseId(event.target.value)} className="field mt-2">
                <option value="">None</option>
                {visibleBases.map((base) => <option key={base.id} value={base.id}>{base.name}</option>)}
              </select>
            </label>
          </div>
          <label className="mt-3 flex items-center gap-2 text-sm">
            <input type="checkbox" checked={active} onChange={(event) => setActive(event.target.checked)} className="h-4 w-4 accent-brand-500" />
            Active (scheduled syncs run)
          </label>
        </fieldset>

        {test && (
          <div role="status" className={cn("mt-5 flex items-start gap-2 text-sm", test.ok ? "rounded-xl border border-emerald-200 bg-emerald-50 p-3 text-emerald-800 dark:border-emerald-400/20 dark:bg-emerald-400/10 dark:text-emerald-200" : "alert-error")}>
            {test.ok ? <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" /> : <XCircle className="mt-0.5 h-4 w-4 shrink-0" />}
            <span>{test.message}</span>
          </div>
        )}
        {save.isError && <div role="alert" className="alert-error mt-4 text-sm">{getApiError(save.error)}</div>}

        <div className="mt-6 flex flex-wrap justify-end gap-2">
          <button type="button" onClick={() => runTest.mutate()} disabled={runTest.isPending || !canTestStored} className="secondary-button mr-auto">
            {runTest.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlugZap className="h-4 w-4" />}Test connection
          </button>
          <button type="button" onClick={onClose} className="secondary-button">Cancel</button>
          <button disabled={save.isPending || !name.trim()} className="primary-button">
            {save.isPending && <Loader2 className="h-4 w-4 animate-spin" />}{connector ? "Save changes" : "Create connector"}
          </button>
        </div>
      </form>
    </div>
  );
}

function FieldInput({ field, value, onChange, secret }: { field: ConnectorField; value: string | number | boolean | undefined; onChange: (value: string | number | boolean) => void; secret?: boolean }) {
  const id = useId();
  if (field.kind === "boolean") {
    return (
      <label className="flex items-center gap-2 self-end pb-2 text-sm font-medium" htmlFor={id}>
        <input id={id} type="checkbox" checked={Boolean(value)} onChange={(event) => onChange(event.target.checked)} className="h-4 w-4 accent-brand-500" />
        {field.label}
      </label>
    );
  }
  const common = {
    id,
    value: value === undefined || value === null ? "" : String(value),
    placeholder: field.placeholder,
    required: field.required,
    className: "field mt-2",
    autoComplete: secret ? "off" : undefined,
    spellCheck: false,
  };
  return (
    <div className={cn(field.kind === "textarea" && "sm:col-span-2")}>
      <label htmlFor={id} className="block text-sm font-medium">{field.label}{field.required && <span className="text-red-500"> *</span>}</label>
      {field.kind === "textarea" ? (
        <textarea {...common} rows={3} className="field mt-2 h-auto py-2" onChange={(event) => onChange(event.target.value)} />
      ) : (
        <input
          {...common}
          type={field.kind === "password" ? "password" : field.kind === "number" ? "number" : field.kind === "url" ? "url" : "text"}
          min={field.kind === "number" ? 0 : undefined}
          onChange={(event) => onChange(field.kind === "number" ? (event.target.value === "" ? "" : Number(event.target.value)) : event.target.value)}
        />
      )}
      {field.help && <p className="mt-1 text-xs text-slate-500 dark:text-zinc-400">{field.help}</p>}
    </div>
  );
}
