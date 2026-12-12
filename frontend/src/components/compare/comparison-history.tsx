"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { History, Share2, Trash2 } from "lucide-react";
import { api, getApiError } from "@/lib/api";
import { formatRelativeTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import type { SavedComparison } from "@/lib/compare";
import { toast } from "@/components/ui/toaster";

export function ComparisonHistory({ activeId, onOpen, onDeleted }: { activeId?: number; onOpen: (id: number) => void; onDeleted: (id: number) => void }) {
  const queryClient = useQueryClient();
  const saved = useQuery({
    queryKey: ["comparisons", "saved"],
    queryFn: async () => (await api.get<SavedComparison[]>("/comparison/saved", { params: { limit: 30 } })).data,
  });
  const remove = useMutation({
    mutationFn: async (id: number) => api.delete(`/comparison/saved/${id}`),
    onSuccess: (_, id) => {
      queryClient.invalidateQueries({ queryKey: ["comparisons"] });
      onDeleted(id);
      toast.success("Comparison deleted");
    },
    onError: (error) => toast.error("Couldn't delete", { description: getApiError(error) }),
  });

  if (saved.isLoading || !saved.data?.length) return null;
  return (
    <section className="surface-card mt-6 p-4" aria-labelledby="compare-history-title">
      <h2 id="compare-history-title" className="mb-2 flex items-center gap-2 text-sm font-semibold"><History className="h-4 w-4 text-slate-400" />Recent comparisons</h2>
      <ul className="divide-y divide-slate-100 dark:divide-white/[0.05]">
        {saved.data.map((item) => (
          <li key={item.id} className={cn("flex items-center gap-2 py-1.5", activeId === item.id && "text-brand-700 dark:text-brand-200")}>
            <button onClick={() => onOpen(item.id)} className="flex min-w-0 flex-1 items-center gap-2 rounded-lg px-2 py-1 text-left text-sm hover:bg-slate-50 dark:hover:bg-white/5" aria-current={activeId === item.id}>
              <span className="min-w-0 flex-1 truncate" title={item.title}>{item.title}</span>
              {item.is_shared && <Share2 className="h-3.5 w-3.5 shrink-0 text-brand-500" aria-label="Shared" />}
              <span className="hidden shrink-0 text-xs text-slate-400 sm:inline">{item.mode === "versions" ? "Versions" : `${item.document_count} docs`}</span>
              <span className="shrink-0 text-xs text-slate-400">{formatRelativeTime(item.created_at)}</span>
            </button>
            <button onClick={() => remove.mutate(item.id)} disabled={remove.isPending} className="ghost-icon-button h-8 w-8 shrink-0" aria-label={`Delete comparison ${item.title}`} title="Delete">
              <Trash2 className="h-4 w-4" />
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}
