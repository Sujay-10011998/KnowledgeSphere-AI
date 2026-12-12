/** API shapes of /connectors (see backend app/api/v1/endpoints/connectors.py). */
export type ConnectorField = {
  key: string;
  label: string;
  kind: "text" | "password" | "number" | "textarea" | "boolean" | "url";
  required: boolean;
  placeholder: string;
  help: string;
  default: string | number | boolean | null;
};

export type ConnectorKind = {
  kind: string;
  label: string;
  description: string;
  help: string;
  config_fields: ConnectorField[];
  credential_fields: ConnectorField[];
};

export type SyncRun = {
  started_at: string;
  finished_at: string | null;
  trigger: "manual" | "schedule";
  status: "running" | "ok" | "partial" | "error";
  added: number;
  updated: number;
  skipped: number;
  failed: number;
  errors: string[];
};

export type Connector = {
  id: number;
  kind: string;
  kind_label: string;
  name: string;
  config: Record<string, string | number | boolean>;
  credentials_set: Record<string, string>;
  credentials_readable: boolean;
  is_active: boolean;
  sync_interval_minutes: number;
  status: "idle" | "syncing" | "ok" | "error";
  last_synced_at: string | null;
  next_sync_at: string | null;
  last_error: string | null;
  stats: { added?: number; updated?: number; skipped?: number; failed?: number; documents?: number; last_run?: SyncRun };
  document_count: number;
  workspace_id: number | null;
  knowledge_base_id: number | null;
  created_at: string | null;
};

export type ConnectorStats = {
  connectors: number;
  active: number;
  errors: number;
  documents: number;
  last_synced_at: string | null;
  scheduler_enabled: boolean;
};

export type ConnectorDocument = {
  id: number;
  filename: string;
  status: string;
  source_url: string | null;
  external_id: string | null;
  size_bytes: number;
  updated_at: string | null;
};

export type TestResult = { ok: boolean; message: string };

export const INTERVALS = [
  { value: 0, label: "Manual only" },
  { value: 60, label: "Every hour" },
  { value: 180, label: "Every 3 hours" },
  { value: 360, label: "Every 6 hours" },
  { value: 720, label: "Every 12 hours" },
  { value: 1440, label: "Daily" },
  { value: 10080, label: "Weekly" },
];

export function intervalLabel(minutes: number): string {
  return INTERVALS.find((item) => item.value === minutes)?.label ?? `Every ${minutes} minutes`;
}
