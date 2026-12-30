import axios, { AxiosError, type InternalAxiosRequestConfig } from "axios";

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL || "http://127.0.0.1:8002";

export const api = axios.create({
  baseURL: `${API_URL}/api/v1`,
  timeout: 30_000,
  headers: { "Content-Type": "application/json" },
});

export const ACCESS_TOKEN_KEY = "ks_access_token";
export const REFRESH_TOKEN_KEY = "ks_refresh_token";

let accessToken: string | null = null; // read via currentAccessToken()
let sessionListener: ((token: string | null) => void) | null = null;
let refreshInFlight: Promise<string | null> | null = null;

export function setAccessToken(token: string | null) {
  accessToken = token;
}

/** Lets the auth store follow token changes made by the refresh interceptor. */
export function onSessionChange(listener: (token: string | null) => void) {
  sessionListener = listener;
}

export function readSessionValue(key: string): string | null {
  if (typeof window === "undefined") return null;
  return window.sessionStorage.getItem(key);
}

export function writeSessionValue(key: string, value: string | null) {
  if (typeof window === "undefined") return;
  if (value) window.sessionStorage.setItem(key, value);
  else window.sessionStorage.removeItem(key);
}

async function performRefresh(): Promise<string | null> {
  const refreshToken = readSessionValue(REFRESH_TOKEN_KEY);
  if (!refreshToken) return null;
  try {
    // Plain axios (not `api`) so this call never re-enters the interceptors.
    const response = await axios.post<{ access_token: string; refresh_token: string }>(
      `${API_URL}/api/v1/auth/refresh`,
      { refresh_token: refreshToken },
      { timeout: 15_000 },
    );
    const token = response.data.access_token;
    setAccessToken(token);
    writeSessionValue(ACCESS_TOKEN_KEY, token);
    writeSessionValue(REFRESH_TOKEN_KEY, response.data.refresh_token);
    sessionListener?.(token);
    return token;
  } catch {
    setAccessToken(null);
    writeSessionValue(ACCESS_TOKEN_KEY, null);
    writeSessionValue(REFRESH_TOKEN_KEY, null);
    sessionListener?.(null);
    return null;
  }
}

/**
 * Exchanges the stored refresh token for a new access token. Concurrent
 * callers share one request: the backend rotates refresh tokens, so a second
 * parallel refresh would present an already-revoked token and fail.
 */
export function refreshAccessToken(): Promise<string | null> {
  if (!refreshInFlight) {
    refreshInFlight = performRefresh().finally(() => {
      refreshInFlight = null;
    });
  }
  return refreshInFlight;
}

api.interceptors.request.use((config) => {
  if (accessToken) {
    config.headers.Authorization = `Bearer ${accessToken}`;
  }
  return config;
});

const NO_REFRESH_PATHS = ["/auth/login", "/auth/register", "/auth/refresh", "/auth/logout", "/auth/oauth/"];

api.interceptors.response.use(undefined, async (error: unknown) => {
  if (!(error instanceof AxiosError) || error.response?.status !== 401 || !error.config) {
    throw error;
  }
  const config = error.config as InternalAxiosRequestConfig & { _retried?: boolean };
  const url = config.url ?? "";
  if (config._retried || NO_REFRESH_PATHS.some((path) => url.startsWith(path))) {
    throw error;
  }
  config._retried = true;
  const token = await refreshAccessToken();
  if (!token) throw error;
  config.headers.Authorization = `Bearer ${token}`;
  return api(config);
});

export function getApiError(error: unknown): string {
  if (error instanceof AxiosError) {
    const detail = error.response?.data?.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail) && detail[0]?.msg) return detail[0].msg;
    if (!error.response && error.request) return "Can't reach the server. Check your connection or try again in a moment.";
    if (error.response?.status === 429) return "Too many requests. Please wait a moment and try again.";
  }
  return error instanceof Error ? error.message : "An unexpected error occurred.";
}

export type User = {
  id: number;
  email: string;
  full_name: string;
  role: "ADMIN" | "MANAGER" | "USER";
  organization_id: number | null;
  created_at: string;
  avatar_url: string | null;
  has_password: boolean;
};

export type DocumentItem = {
  id: number;
  filename: string;
  content_type: string;
  category?: string;
  workspace_id?: number | null;
  status: string;
  size_bytes: number;
  created_at: string;
};
/** HTTP status of a failed API call (0 when the server could not be reached). */
export function getApiStatus(error: unknown): number | undefined {
  if (error instanceof AxiosError) return error.response?.status ?? (error.request ? 0 : undefined);
  return undefined;
}

/** Machine-readable `code` from an error body, e.g. "duplicate". */
export function getApiErrorBody<T = Record<string, unknown>>(error: unknown): T | undefined {
  if (error instanceof AxiosError && error.response?.data && typeof error.response.data === "object") {
    return error.response.data as T;
  }
  return undefined;
}

/** Filename from a Content-Disposition header (RFC 5987 or plain). */
export function filenameFromDisposition(header: string | null | undefined, fallback: string): string {
  if (!header) return fallback;
  const encoded = /filename\*\s*=\s*(?:UTF-8'')?([^;]+)/i.exec(header);
  if (encoded) {
    try {
      return decodeURIComponent(encoded[1].trim().replace(/^"|"$/g, ""));
    } catch {
      /* fall through to the plain filename */
    }
  }
  const plain = /filename\s*=\s*"?([^";]+)"?/i.exec(header);
  return plain ? plain[1].trim() : fallback;
}

/** Save a blob as a file. */
export function saveBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const link = window.document.createElement("a");
  link.href = url;
  link.download = filename;
  window.document.body.appendChild(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Download an authenticated API resource, naming it from the server's Content-Disposition. */
export async function downloadFromApi(path: string, fallbackName: string, params?: Record<string, unknown>) {
  const response = await api.get<Blob>(path, { responseType: "blob", params, timeout: 120_000 });
  saveBlob(response.data, filenameFromDisposition(response.headers["content-disposition"], fallbackName));
}

/** The bearer token currently used by the API client (for fetch-based streaming). */
export function currentAccessToken(): string | null {
  return accessToken;
}

export type UserRole = User["role"];

/** GET /convert/formats */
export type ConversionTarget = {
  key: string;
  label: string;
  available: boolean;
  /** Converted exactly (office suite or a lossless path) rather than rebuilt from the content. */
  exact: boolean;
  engine: string | null;
};
export type ConversionSource = { key: string; label: string; extensions: string[]; targets: ConversionTarget[] };
export type ConversionCatalog = {
  office_engine: string | null;
  max_size_mb: number;
  retention_minutes: number;
  accept: string;
  categories: { key: string; label: string; formats: ConversionSource[] }[];
};

/** POST /convert */
export type ConversionResult = {
  id: string;
  filename: string;
  media_type: string;
  target: string;
  size_bytes: number;
  source_filename: string;
  engine: string;
  note: string | null;
  expires_at: number;
  can_add_to_documents: boolean;
  seconds?: number;
};

export type DocumentDetail = DocumentItem & {
  file_type: string;
  error: string | null;
  checksum: string | null;
  owner: { id: number; name: string } | null;
  can_edit: boolean;
  version_count: number;
  chunk_count: number;
  page_count: number | null;
  viewer: "pdf" | "image" | "text";
  file_available: boolean;
  extracted_text: string | null;
  text_length: number;
  updated_at: string;
};

export type DocumentChunkItem = { id: number; chunk_index: number; page_number: number | null; text: string };

export type HighlightRect = { x: number; y: number; w: number; h: number };

export type DocumentVersionItem = {
  id: number;
  version_number: number;
  checksum: string | null;
  processing_status: string | null;
  change_summary: string | null;
  uploaded_by: string | null;
  is_current: boolean;
  file_available: boolean;
  created_at: string;
};

export type DuplicateUpload = {
  detail: string;
  code: "duplicate";
  existing_document_id: number;
  existing_filename: string;
};

export type NotificationItem = {
  id: number;
  type: string;
  title: string;
  body: string | null;
  link: string | null;
  data: Record<string, unknown>;
  is_read: boolean;
  created_at: string;
};

export type NotificationPreference = {
  type: string;
  label: string;
  description: string;
  in_app: boolean;
  email: boolean;
  in_app_locked: boolean;
};

export type Organization = {
  id: number;
  name: string;
  slug: string;
  created_at: string;
  member_count: number;
  document_count: number;
  my_role: UserRole;
};

export type Invitation = {
  id: number;
  email: string;
  role: UserRole;
  status: "pending" | "accepted" | "revoked" | "expired";
  invited_by: string | null;
  expires_at: string;
  accepted_at: string | null;
  created_at: string;
  invite_url?: string;
  email_sent?: boolean;
};

export type InvitationPreview = {
  organization: string | null;
  email: string;
  role: UserRole;
  invited_by: string | null;
  expires_at: string;
  has_account: boolean;
};

export type MemberRow = {
  id: number;
  email: string;
  full_name: string;
  role: UserRole;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  is_locked: boolean;
};

/** GET /users/unassigned: accounts that belong to no organization. */
export type UnassignedAccount = {
  id: number;
  email: string;
  full_name: string;
  is_active: boolean;
  created_at: string;
  last_login_at: string | null;
  /** A pending invitation from this organization exists. */
  invited: boolean;
};

export type RoleInfo ={ role: UserRole; label: string; description: string; members: number };
export type RoleCatalog = { can_change_roles: boolean; my_role: UserRole; items: RoleInfo[] };
export type RoleChangeResult = {
  id: number;
  email: string;
  full_name: string;
  previous_role: UserRole;
  role: UserRole;
  is_active: boolean;
  changed: boolean;
};

export type UsageRow = { calls: number; input_tokens: number; output_tokens: number; cost_usd: number };
export type UsageReport = {
  days: number;
  totals: UsageRow & { avg_latency_ms: number };
  by_model: (UsageRow & { provider: string; model: string })[];
  by_operation: (UsageRow & { operation: string })[];
  by_day: (UsageRow & { day: string })[];
  top_users: { id: number; name: string; calls: number; cost_usd: number }[];
};

export type FeedbackReport = {
  days: number;
  up: number;
  down: number;
  satisfaction: number | null;
  recent_negative: {
    message_id: number;
    session_id: number;
    question: string | null;
    answer: string;
    comment: string | null;
    confidence: string | null;
    created_at: string;
  }[];
};
