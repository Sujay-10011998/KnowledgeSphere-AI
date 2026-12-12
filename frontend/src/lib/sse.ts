/** Server-sent events over fetch (EventSource can't send a bearer token or a POST body). */
import { API_URL, currentAccessToken, refreshAccessToken } from "@/lib/api";

export type SseEvent = { event: string; data: string };

/**
 * Incremental SSE parser: feed it text as it arrives, get back complete events.
 * Handles CRLF line endings, multi-line `data:` fields and comments.
 */
export function createSseParser() {
  let buffer = "";
  return function push(text: string, flush = false): SseEvent[] {
    buffer += text;
    const events: SseEvent[] = [];
    const blocks = buffer.replace(/\r\n?/g, "\n").split("\n\n");
    buffer = flush ? "" : blocks.pop() ?? "";
    for (const block of blocks) {
      if (!block.trim()) continue;
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (!line || line.startsWith(":")) continue;
        const colon = line.indexOf(":");
        const field = colon === -1 ? line : line.slice(0, colon);
        let value = colon === -1 ? "" : line.slice(colon + 1);
        if (value.startsWith(" ")) value = value.slice(1);
        if (field === "event") event = value;
        else if (field === "data") data.push(value);
      }
      // Per the SSE spec, a block without data (e.g. a keep-alive comment) dispatches nothing.
      if (data.length) events.push({ event, data: data.join("\n") });
    }
    return events;
  };
}

export class StreamError extends Error {
  /** Machine-readable `code` from the error body, e.g. "same_documents". */
  constructor(message: string, readonly status: number, readonly code?: string) {
    super(message);
    this.name = "StreamError";
  }
}

async function errorDetails(response: Response): Promise<{ message: string; code?: string }> {
  const fallback = response.status === 429 ? "Too many requests. Please wait a moment and try again." : `Request failed (${response.status})`;
  try {
    const body = await response.json();
    const code = typeof body?.code === "string" ? body.code : undefined;
    if (typeof body?.detail === "string") return { message: body.detail, code };
    if (Array.isArray(body?.detail) && body.detail[0]?.msg) return { message: body.detail[0].msg, code };
    return { message: fallback, code };
  } catch {
    return { message: fallback };
  }
}

/**
 * POST `body` to an API path and call `onEvent` for every server-sent event.
 * Refreshes an expired access token once, like the axios client does.
 */
export async function postEventStream(
  path: string,
  body: unknown,
  onEvent: (event: SseEvent) => void,
  signal?: AbortSignal,
): Promise<void> {
  // A FormData body (file upload) sets its own multipart Content-Type with the boundary.
  const isForm = typeof FormData !== "undefined" && body instanceof FormData;
  const send = (token: string | null) =>
    fetch(`${API_URL}/api/v1${path}`, {
      method: "POST",
      headers: {
        ...(isForm ? {} : { "Content-Type": "application/json" }),
        Accept: "text/event-stream",
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: isForm ? body : JSON.stringify(body),
      signal,
    });

  let response: Response;
  try {
    response = await send(currentAccessToken());
    if (response.status === 401) {
      const token = await refreshAccessToken();
      if (token) response = await send(token);
    }
  } catch (error) {
    if (signal?.aborted) throw error;
    throw new StreamError("Can't reach the server. Check your connection or try again in a moment.", 0);
  }
  if (!response.ok || !response.body) {
    const { message, code } = await errorDetails(response);
    throw new StreamError(message, response.status, code);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  const parse = createSseParser();
  for (;;) {
    const { value, done } = await reader.read();
    if (done) {
      parse(decoder.decode(), true).forEach(onEvent);
      return;
    }
    parse(decoder.decode(value, { stream: true })).forEach(onEvent);
  }
}
