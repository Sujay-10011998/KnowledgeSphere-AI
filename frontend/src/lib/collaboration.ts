/** Dependency-free helpers for comments, mentions, the command palette and onboarding (unit-tested). */

export type MentionUser = { id: number; name: string; email?: string };

/** `@[Ada Lovelace](user:12)`: how a mention is stored in a comment body. */
export const MENTION_PATTERN = /@\[([^\]\n]{1,200})\]\(user:(\d+)\)/g;

export function mentionToken(user: MentionUser): string {
  const name = user.name.replace(/[[\]\n]/g, " ").trim() || `user ${user.id}`;
  return `@[${name}](user:${user.id})`;
}

export type CommentPart = { type: "text"; text: string } | { type: "mention"; id: number; name: string };

/** Split a stored comment body into plain text and mention chips. */
export function parseCommentBody(body: string): CommentPart[] {
  const parts: CommentPart[] = [];
  let last = 0;
  for (const match of body.matchAll(MENTION_PATTERN)) {
    const index = match.index ?? 0;
    if (index > last) parts.push({ type: "text", text: body.slice(last, index) });
    parts.push({ type: "mention", id: Number(match[2]), name: match[1] });
    last = index + match[0].length;
  }
  if (last < body.length) parts.push({ type: "text", text: body.slice(last) });
  return parts;
}

/** Ids mentioned in a body, in order, without duplicates. */
export function mentionedIds(body: string): number[] {
  const ids: number[] = [];
  for (const match of body.matchAll(MENTION_PATTERN)) {
    const id = Number(match[2]);
    if (!ids.includes(id)) ids.push(id);
  }
  return ids;
}

/**
 * The "@que" being typed just before the caret, if any: the autocomplete query
 * and where it starts. An "@" must start the text or follow whitespace.
 */
export function activeMentionQuery(text: string, caret: number): { query: string; start: number } | null {
  const before = text.slice(0, caret);
  const match = /(^|\s)@([^\s@[\]()]{0,40})$/.exec(before);
  if (!match) return null;
  return { query: match[2], start: before.length - match[2].length - 1 };
}

/** Replace the "@que" at `start..caret` with the user's mention token; returns the text and the new caret. */
export function insertMention(text: string, start: number, caret: number, user: MentionUser): { text: string; caret: number } {
  const token = `${mentionToken(user)} `;
  return { text: text.slice(0, start) + token + text.slice(caret), caret: start + token.length };
}

/** Comment body as plain text, mentions as "@Name" (for previews and screen readers). */
export function plainCommentText(body: string): string {
  return body.replace(MENTION_PATTERN, (_all, name: string) => `@${name}`);
}

// ------------------------------------------------------------ command palette

export type PaletteEntry = { id: string; label: string; keywords?: string };

/** Score how well `query` matches an entry: 0 = no match; prefix > word start > substring > subsequence. */
export function paletteScore(entry: PaletteEntry, query: string): number {
  const term = query.trim().toLowerCase();
  if (!term) return 1;
  const label = entry.label.toLowerCase();
  const haystack = `${label} ${(entry.keywords ?? "").toLowerCase()}`;
  if (label.startsWith(term)) return 100 - Math.min(label.length - term.length, 50) / 100;
  if (label.split(/[\s/–-]+/).some((word) => word.startsWith(term))) return 80;
  if (haystack.includes(term)) return 60;
  let position = 0;
  for (const char of term.replace(/\s+/g, "")) {
    position = label.indexOf(char, position);
    if (position < 0) return 0;
    position += 1;
  }
  return 20;
}

/** Entries matching the query, best first (stable for equal scores). */
export function rankPalette<T extends PaletteEntry>(entries: T[], query: string): T[] {
  return entries
    .map((entry, index) => ({ entry, index, score: paletteScore(entry, query) }))
    .filter((item) => item.score > 0)
    .sort((a, b) => b.score - a.score || a.index - b.index)
    .map((item) => item.entry);
}

export type RecentItem = { id: string; label: string; href: string; kind: "page" | "document" | "chat" };

/** Most recent first, unique by id, at most `limit`. */
export function pushRecent(items: RecentItem[], item: RecentItem, limit = 6): RecentItem[] {
  return [item, ...items.filter((existing) => existing.id !== item.id)].slice(0, limit);
}

/** Parse stored recents defensively (localStorage may hold anything). */
export function parseRecents(raw: string | null): RecentItem[] {
  if (!raw) return [];
  try {
    const value: unknown = JSON.parse(raw);
    if (!Array.isArray(value)) return [];
    return value.filter((item): item is RecentItem =>
      Boolean(item) && typeof item.id === "string" && typeof item.label === "string" && typeof item.href === "string"
      && item.href.startsWith("/") && !item.href.startsWith("//") && ["page", "document", "chat"].includes(item.kind),
    ).slice(0, 10);
  } catch {
    return [];
  }
}

// ------------------------------------------------------------ keyboard shortcuts

/** "g" then a letter: where to go. */
export const GO_SHORTCUTS: Record<string, { href: string; label: string }> = {
  c: { href: "/chat", label: "AI Chat" },
  s: { href: "/search", label: "AI Search" },
  d: { href: "/documents", label: "Documents" },
  u: { href: "/upload", label: "Upload" },
};

/** Whether a key event comes from somewhere the user types (shortcuts must not fire there). */
export function isTypingTarget(target: { tagName?: string; isContentEditable?: boolean; type?: string } | null): boolean {
  if (!target) return false;
  if (target.isContentEditable) return true;
  const tag = (target.tagName ?? "").toUpperCase();
  if (tag === "TEXTAREA" || tag === "SELECT") return true;
  if (tag === "INPUT") {
    const type = (target.type ?? "text").toLowerCase();
    return !["checkbox", "radio", "button", "submit", "reset", "range", "color", "file"].includes(type);
  }
  return false;
}

/**
 * Two-key sequences ("g" then "c"): feed every key; returns the destination when
 * a sequence completes. A pending "g" expires after `timeoutMs`.
 */
export function createSequenceTracker(timeoutMs = 1200) {
  let pending: { key: string; at: number } | null = null;
  return (key: string, now: number = Date.now()): string | null => {
    const lower = key.toLowerCase();
    if (pending && now - pending.at <= timeoutMs && pending.key === "g") {
      pending = null;
      return GO_SHORTCUTS[lower]?.href ?? null;
    }
    pending = lower === "g" ? { key: "g", at: now } : null;
    return null;
  };
}

// ------------------------------------------------------------ onboarding

export type OnboardingCounts = { documents: number | null; chats: number | null; knowledgeBases: number | null; members?: number | null };
export type OnboardingStep = { id: string; label: string; description: string; href: string; done: boolean | null; adminOnly?: boolean };

export function onboardingSteps(counts: OnboardingCounts, isAdmin: boolean): OnboardingStep[] {
  const done = (value: number | null | undefined, atLeast = 1) => (value === null || value === undefined ? null : value >= atLeast);
  const steps: OnboardingStep[] = [
    { id: "upload", label: "Upload your first document", description: "PDF, Word, Excel, slides, images and more.", href: "/upload", done: done(counts.documents) },
    { id: "ask", label: "Ask your first question", description: "Get an answer with citations from your documents.", href: "/chat", done: done(counts.chats) },
    { id: "kb", label: "Create a knowledge base", description: "Group documents so answers stay focused.", href: "/knowledge-bases", done: done(counts.knowledgeBases) },
  ];
  if (isAdmin) {
    steps.push({ id: "invite", label: "Invite a teammate", description: "Share knowledge across your organization.", href: "/users", done: done(counts.members, 2), adminOnly: true });
  }
  return steps;
}

export function onboardingProgress(steps: OnboardingStep[]): { done: number; total: number; complete: boolean } {
  const doneCount = steps.filter((step) => step.done === true).length;
  return { done: doneCount, total: steps.length, complete: doneCount === steps.length };
}
