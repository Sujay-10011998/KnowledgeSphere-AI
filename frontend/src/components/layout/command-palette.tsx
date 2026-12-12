"use client";

import { useQuery } from "@tanstack/react-query";
import {
  ArrowRight, Clock, CornerDownLeft, Download, FileText, Keyboard, Loader2, LogOut, MessageSquare, Moon, Plus,
  Search, Sparkles, Sun, Upload, type LucideIcon,
} from "lucide-react";
import { usePathname } from "next/navigation";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { GO_SHORTCUTS, parseRecents, pushRecent, rankPalette, type RecentItem } from "@/lib/collaboration";
import { cn } from "@/lib/utils";
import { Dialog, useFocusTrap } from "@/components/ui/dialog";
import type { NavItem } from "@/components/layout/app-shell";

const RECENTS_KEY = "ks_palette_recent";
const NEW_CHAT_EVENT = "knowledgesphere:new-chat";

type Entry = {
  id: string;
  group: "Recent" | "Actions" | "Pages" | "Documents" | "Chats";
  label: string;
  description?: string;
  keywords?: string;
  icon: LucideIcon;
  /** Remembered in "Recent" when chosen. */
  recent?: RecentItem;
  run: () => void;
};

function readRecents(): RecentItem[] {
  try {
    return parseRecents(window.localStorage.getItem(RECENTS_KEY));
  } catch {
    return [];
  }
}

function rememberRecent(item: RecentItem) {
  try {
    window.localStorage.setItem(RECENTS_KEY, JSON.stringify(pushRecent(readRecents(), item)));
  } catch {
    // Not remembered; nothing else depends on it.
  }
}

function useDebounced(value: string, delay = 200) {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = window.setTimeout(() => setDebounced(value), delay);
    return () => window.clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

const GROUP_ORDER: Entry["group"][] = ["Recent", "Actions", "Pages", "Documents", "Chats"];

export function CommandPalette({
  items, dark, canInstall, onClose, onNavigate, onToggleTheme, onSignOut, onShowShortcuts, onInstall,
}: {
  items: NavItem[];
  dark: boolean;
  canInstall: boolean;
  onClose: () => void;
  onNavigate: (href: string) => void;
  onToggleTheme: () => void;
  onSignOut: () => void;
  onShowShortcuts: () => void;
  onInstall: () => void;
}) {
  const pathname = usePathname();
  const [query, setQuery] = useState("");
  const [highlight, setHighlight] = useState(0);
  const [recents] = useState<RecentItem[]>(() => (typeof window === "undefined" ? [] : readRecents()));
  const panelRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const listId = useId();
  useFocusTrap(panelRef, true, onClose, inputRef);

  const text = query.trim();
  const term = useDebounced(text);
  const live = term.length >= 2;
  const documents = useQuery({
    queryKey: ["palette-documents", term],
    queryFn: async () => (await api.get<{ id: number; filename: string; status: string }[]>("/documents/", { params: { search: term, limit: 6 } })).data,
    enabled: live,
    staleTime: 30_000,
  });
  const chats = useQuery({
    queryKey: ["palette-chats", term],
    queryFn: async () => (await api.get<{ id: number; title: string; message_count: number }[]>("/chat/sessions", { params: { q: term, limit: 6 } })).data,
    enabled: live,
    staleTime: 30_000,
  });

  const entries = useMemo<Entry[]>(() => {
    const go = (href: string, recent?: RecentItem) => () => {
      if (recent) rememberRecent(recent);
      onNavigate(href);
    };
    const actions: Entry[] = [
      {
        id: "action:new-chat", group: "Actions", label: "New chat", description: "Start a fresh conversation", keywords: "ask ai conversation",
        icon: Plus,
        run: () => {
          if (pathname === "/chat") {
            window.dispatchEvent(new Event(NEW_CHAT_EVENT));
            onClose();
          } else {
            onNavigate("/chat?new=1");
          }
        },
      },
      { id: "action:upload", group: "Actions", label: "Upload documents", description: "Add files to your library", keywords: "add files import", icon: Upload, run: go("/upload") },
      { id: "action:theme", group: "Actions", label: dark ? "Switch to light mode" : "Switch to dark mode", keywords: "theme appearance dark light toggle", icon: dark ? Sun : Moon, run: onToggleTheme },
      { id: "action:shortcuts", group: "Actions", label: "Keyboard shortcuts", description: "Press ? anywhere", keywords: "help keys hotkeys", icon: Keyboard, run: onShowShortcuts },
      ...(canInstall ? [{ id: "action:install", group: "Actions" as const, label: "Install app", description: "Add KnowledgeSphere to this device", keywords: "pwa download", icon: Download, run: onInstall }] : []),
      { id: "action:sign-out", group: "Actions", label: "Sign out", keywords: "log out logout exit", icon: LogOut, run: onSignOut },
    ];
    const pages: Entry[] = items.map((item) => {
      const recent: RecentItem = { id: `page:${item.href}`, label: item.label, href: item.href, kind: "page" };
      return { id: `page:${item.href}`, group: "Pages", label: item.label, description: item.description, icon: item.icon, recent, run: go(item.href, recent) };
    });

    const ranked = [...rankPalette(actions, text), ...rankPalette(pages, text)];
    const result: Entry[] = [];
    if (text) {
      // Free-text actions always come first while typing.
      result.push(
        { id: "action:search", group: "Actions", label: `Search for “${text}”`, description: "AI Search across your documents", icon: Search, run: go(`/search?q=${encodeURIComponent(text)}`) },
        { id: "action:ask", group: "Actions", label: `Ask AI “${text}”`, description: "Get a grounded answer with citations", icon: Sparkles, run: go(`/chat?q=${encodeURIComponent(text)}`) },
      );
    } else {
      const icons: Record<RecentItem["kind"], LucideIcon> = { page: Clock, document: FileText, chat: MessageSquare };
      for (const recent of recents) {
        result.push({ id: `recent:${recent.id}`, group: "Recent", label: recent.label, icon: icons[recent.kind], recent, run: go(recent.href, recent) });
      }
    }
    result.push(...ranked);
    if (live) {
      for (const document of documents.data ?? []) {
        const recent: RecentItem = { id: `doc:${document.id}`, label: document.filename, href: `/documents/${document.id}`, kind: "document" };
        result.push({ id: recent.id, group: "Documents", label: document.filename, description: document.status.replaceAll("_", " "), icon: FileText, recent, run: go(recent.href, recent) });
      }
      for (const chat of chats.data ?? []) {
        const recent: RecentItem = { id: `chat:${chat.id}`, label: chat.title, href: `/chat?session=${chat.id}`, kind: "chat" };
        result.push({ id: recent.id, group: "Chats", label: chat.title, description: `${chat.message_count} messages`, icon: MessageSquare, recent, run: go(recent.href, recent) });
      }
    }
    return GROUP_ORDER.flatMap((group) => result.filter((entry) => entry.group === group));
  }, [canInstall, chats.data, dark, documents.data, items, live, onClose, onInstall, onNavigate, onShowShortcuts, onSignOut, onToggleTheme, pathname, recents, text]);

  useEffect(() => setHighlight(0), [text]);
  useEffect(() => {
    setHighlight((value) => Math.min(value, Math.max(entries.length - 1, 0)));
  }, [entries.length]);
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>(`[data-index="${highlight}"]`)?.scrollIntoView({ block: "nearest" });
  }, [highlight]);

  const loading = live && (documents.isFetching || chats.isFetching);
  const active = entries[highlight];
  const optionId = (index: number) => `${listId}-option-${index}`;

  return (
    <div className="fixed inset-0 z-50 flex animate-fade-in items-start justify-center bg-slate-950/50 px-3 pt-[10vh] backdrop-blur-sm sm:px-4 sm:pt-[12vh]" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <div
        ref={panelRef}
        className="surface-card modal-panel w-full max-w-xl overflow-hidden !bg-white/95 dark:!bg-[#0e1018]/95"
        role="dialog"
        aria-modal="true"
        aria-label="Command palette"
      >
        <div className="flex h-14 items-center gap-3 border-b border-slate-100 px-4 dark:border-white/[0.06]">
          {loading ? <Loader2 className="h-5 w-5 animate-spin text-brand-500" aria-hidden="true" /> : <Search className="h-5 w-5 text-brand-500" aria-hidden="true" />}
          <input
            ref={inputRef}
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "ArrowDown") {
                event.preventDefault();
                setHighlight((value) => (entries.length ? (value + 1) % entries.length : 0));
              } else if (event.key === "ArrowUp") {
                event.preventDefault();
                setHighlight((value) => (entries.length ? (value - 1 + entries.length) % entries.length : 0));
              } else if (event.key === "Home" && event.ctrlKey) {
                event.preventDefault();
                setHighlight(0);
              } else if (event.key === "End" && event.ctrlKey) {
                event.preventDefault();
                setHighlight(Math.max(entries.length - 1, 0));
              } else if (event.key === "Enter" && active) {
                event.preventDefault();
                active.run();
              }
            }}
            className="h-full flex-1 bg-transparent text-sm outline-none placeholder:text-slate-500 dark:placeholder:text-zinc-400"
            placeholder="Search pages, documents, chats, or type a question…"
            aria-label="Search pages, documents and chats"
            role="combobox"
            aria-expanded="true"
            aria-controls={listId}
            aria-autocomplete="list"
            aria-activedescendant={active ? optionId(highlight) : undefined}
            autoComplete="off"
            spellCheck={false}
          />
          <kbd className="rounded-md border border-slate-200 px-1.5 py-0.5 text-[10px] text-slate-600 dark:border-white/10 dark:text-zinc-400">ESC</kbd>
        </div>
        <div ref={listRef} id={listId} role="listbox" aria-label="Results" className="max-h-[min(60vh,28rem)] overflow-y-auto p-2">
          {entries.length === 0 ? (
            <p className="px-3 py-10 text-center text-sm text-slate-600 dark:text-zinc-400">No matches for “{query}”</p>
          ) : (
            GROUP_ORDER.map((group) => {
              const groupEntries = entries.map((entry, index) => ({ entry, index })).filter((item) => item.entry.group === group);
              if (!groupEntries.length) return null;
              return (
                <div key={group} role="group" aria-labelledby={`${listId}-${group}`} className="mb-1">
                  <div id={`${listId}-${group}`} role="presentation" className="px-3 pb-1 pt-2 text-[10.5px] font-semibold uppercase tracking-[0.14em] text-slate-600 dark:text-zinc-400">
                    {group}
                  </div>
                  {groupEntries.map(({ entry, index }) => {
                    const Icon = entry.icon;
                    const selected = index === highlight;
                    return (
                      <div
                        key={entry.id}
                        id={optionId(index)}
                        role="option"
                        aria-selected={selected}
                        data-index={index}
                        onMouseMove={() => setHighlight(index)}
                        onMouseDown={(event) => event.preventDefault()}
                        onClick={() => entry.run()}
                        className={cn(
                          "flex w-full cursor-pointer items-center gap-3 rounded-xl px-3 py-2 text-left transition",
                          selected ? "bg-brand-500/10 dark:bg-brand-400/10" : "hover:bg-slate-50 dark:hover:bg-white/[0.03]",
                        )}
                      >
                        <span className={cn("flex h-8 w-8 shrink-0 items-center justify-center rounded-lg transition", selected ? "bg-gradient-to-br from-brand-500 to-violet-500 text-white shadow-glow" : "bg-slate-100 text-slate-600 dark:bg-white/5 dark:text-zinc-300")}>
                          <Icon className="h-4 w-4" aria-hidden="true" />
                        </span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium">{entry.label}</span>
                          {entry.description && <span className="block truncate text-xs text-slate-600 dark:text-zinc-400">{entry.description}</span>}
                        </span>
                        {selected ? <CornerDownLeft className="h-4 w-4 shrink-0 text-brand-500" aria-hidden="true" /> : <ArrowRight className="h-4 w-4 shrink-0 text-slate-400 dark:text-zinc-500" aria-hidden="true" />}
                      </div>
                    );
                  })}
                </div>
              );
            })
          )}
          {live && !loading && !documents.data?.length && !chats.data?.length && (
            <p className="px-3 py-2 text-xs text-slate-600 dark:text-zinc-400">No documents or chats match “{term}”.</p>
          )}
        </div>
        <div className="hidden items-center gap-4 border-t border-slate-100 px-4 py-2 text-[11px] text-slate-600 sm:flex dark:border-white/[0.06] dark:text-zinc-400">
          <span><kbd className="font-sans">↑↓</kbd> to move</span>
          <span><kbd className="font-sans">Enter</kbd> to open</span>
          <span><kbd className="font-sans">?</kbd> all shortcuts</span>
        </div>
        <p className="sr-only" aria-live="polite">{loading ? "Searching documents and chats" : `${entries.length} results`}</p>
      </div>
    </div>
  );
}

const SHORTCUTS: { section: string; items: { keys: string[]; label: string }[] }[] = [
  {
    section: "Everywhere",
    items: [
      { keys: ["Ctrl / ⌘", "K"], label: "Open the command palette" },
      { keys: ["Ctrl / ⌘", "B"], label: "Hide or show the sidebar" },
      { keys: ["?"], label: "Show these shortcuts" },
      ...Object.entries(GO_SHORTCUTS).map(([key, value]) => ({ keys: ["g", key], label: `Go to ${value.label}` })),
      { keys: ["Esc"], label: "Close a dialog or menu" },
    ],
  },
  {
    section: "AI Chat",
    items: [
      { keys: ["Ctrl / ⌘", "Shift", "O"], label: "New chat" },
      { keys: ["/"], label: "Focus the question box" },
      { keys: ["Shift", "Esc"], label: "Focus the question box" },
      { keys: ["Alt", "R"], label: "Regenerate the last answer" },
      { keys: ["Esc"], label: "Stop generating" },
      { keys: ["Ctrl / ⌘", "Enter"], label: "Post a comment" },
    ],
  },
];

export function ShortcutsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  return (
    <Dialog open={open} onClose={onClose} title="Keyboard shortcuts" description="Single-key shortcuts work when you aren't typing in a field." size="md">
      <div className="space-y-5">
        {SHORTCUTS.map((section) => (
          <section key={section.section} aria-label={section.section}>
            <h3 className="mb-2 text-xs font-semibold uppercase tracking-[0.14em] text-slate-600 dark:text-zinc-400">{section.section}</h3>
            <dl className="divide-y divide-slate-100 dark:divide-white/[0.06]">
              {section.items.map((item) => (
                <div key={`${item.keys.join("+")}-${item.label}`} className="flex items-center justify-between gap-4 py-2">
                  <dt className="text-sm">{item.label}</dt>
                  <dd className="flex shrink-0 items-center gap-1">
                    {item.keys.map((key, index) => (
                      <span key={key} className="flex items-center gap-1">
                        {index > 0 && <span className="text-xs text-slate-600 dark:text-zinc-400">{item.keys[0] === "g" ? "then" : "+"}</span>}
                        <kbd className="min-w-6 rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-center font-sans text-xs font-medium dark:border-white/10 dark:bg-white/5">{key}</kbd>
                      </span>
                    ))}
                  </dd>
                </div>
              ))}
            </dl>
          </section>
        ))}
      </div>
    </Dialog>
  );
}
