"use client";

import { Plus, Tag, X } from "lucide-react";
import { useState } from "react";
import { normalizeTags } from "@/lib/file-types";
import { cn } from "@/lib/utils";

const CHIP = "inline-flex items-center gap-1 rounded-full bg-brand-50 px-2 py-0.5 text-[11px] font-medium text-brand-700 dark:bg-brand-400/10 dark:text-brand-200";

/** Tags as small chips; clicking one (when `onSelect` is given) filters by it. */
export function TagChips({ tags, onSelect, limit, className }: { tags: string[]; onSelect?: (tag: string) => void; limit?: number; className?: string }) {
  if (!tags.length) return null;
  const shown = limit ? tags.slice(0, limit) : tags;
  const hidden = tags.length - shown.length;
  return (
    <ul className={cn("flex flex-wrap items-center gap-1", className)} aria-label="Tags">
      {shown.map((tag) => (
        <li key={tag}>
          {onSelect ? (
            <button type="button" onClick={() => onSelect(tag)} className={cn(CHIP, "transition hover:bg-brand-100 dark:hover:bg-brand-400/20")} title={`Show documents tagged ${tag}`}>
              <Tag className="h-2.5 w-2.5" />{tag}
            </button>
          ) : (
            <span className={CHIP}><Tag className="h-2.5 w-2.5" />{tag}</span>
          )}
        </li>
      ))}
      {hidden > 0 && <li className="text-[11px] text-slate-400" title={tags.slice(shown.length).join(", ")}>+{hidden}</li>}
    </ul>
  );
}

/** Editable tags: remove with ×, add by typing and pressing Enter or comma. */
export function TagEditor({ tags, onChange, disabled }: { tags: string[]; onChange: (tags: string[]) => void; disabled?: boolean }) {
  const [draft, setDraft] = useState("");
  function add(value: string) {
    const next = normalizeTags([...tags, ...value.split(",")]);
    setDraft("");
    if (next.join("\n") !== tags.join("\n")) onChange(next);
  }
  return (
    <div className="flex flex-wrap items-center gap-1.5">
      {tags.map((tag) => (
        <span key={tag} className={CHIP}>
          <Tag className="h-2.5 w-2.5" />{tag}
          <button type="button" disabled={disabled} onClick={() => onChange(tags.filter((item) => item !== tag))} className="-mr-0.5 rounded-full p-0.5 hover:bg-brand-200/60 disabled:opacity-40 dark:hover:bg-brand-400/30" aria-label={`Remove tag ${tag}`}>
            <X className="h-2.5 w-2.5" />
          </button>
        </span>
      ))}
      <form
        className="inline-flex items-center"
        onSubmit={(event) => { event.preventDefault(); if (draft.trim()) add(draft); }}
      >
        <label className="sr-only" htmlFor="new-tag">Add a tag</label>
        <input
          id="new-tag"
          value={draft}
          disabled={disabled}
          onChange={(event) => {
            const value = event.target.value;
            if (value.includes(",")) add(value);
            else setDraft(value);
          }}
          onBlur={() => { if (draft.trim()) add(draft); }}
          maxLength={40}
          placeholder="Add tag"
          className="h-6 w-24 rounded-full border border-dashed border-slate-300 bg-transparent px-2 text-[11px] outline-none focus:border-brand-400 dark:border-white/15"
        />
        <button type="submit" disabled={disabled || !draft.trim()} className="ml-0.5 rounded-full p-1 text-slate-400 hover:text-brand-600 disabled:opacity-30" aria-label="Add tag"><Plus className="h-3 w-3" /></button>
      </form>
    </div>
  );
}
