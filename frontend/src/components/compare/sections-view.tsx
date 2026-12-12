"use client";

import { ArrowRightLeft, Check, Minus, MoveVertical, PencilLine, Plus } from "lucide-react";
import { percent, type SectionItem } from "@/lib/compare";

const STATUS = {
  same: { label: "Same", className: "badge normal-case badge-success", icon: Check },
  changed: { label: "Changed", className: "badge normal-case badge-warning", icon: PencilLine },
  only_left: { label: "Only in first", className: "badge normal-case badge-danger", icon: Minus },
  only_right: { label: "Only in second", className: "badge normal-case badge-info", icon: Plus },
} as const;

export function SectionsView({ items, method, names }: { items: SectionItem[]; method: string[]; names: [string, string] }) {
  if (!items.length) {
    return (
      <p className="muted py-6 text-center">
        No clear headings or pages were found, so sections can&apos;t be matched. See the exact changes instead.
      </p>
    );
  }
  const byPages = method.every((item) => item === "pages");
  return (
    <div>
      <p className="muted mb-3">
        {byPages ? "No headings were found, so pages are matched instead." : "Sections are matched by their heading and their content, so a moved or renamed section still lines up."}
      </p>
      <div className="overflow-x-auto">
        <table className="data-table w-full text-sm">
          <thead>
            <tr>
              <th className="py-2 pr-3 text-left">{names[0]}</th>
              <th className="px-3 py-2 text-left">{names[1]}</th>
              <th className="px-3 py-2 text-left">Status</th>
              <th className="py-2 pl-3 text-right">Text match</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => {
              const status = STATUS[item.status];
              const Icon = status.icon;
              return (
                <tr key={index}>
                  <td className="max-w-[16rem] py-2 pr-3 align-top">
                    {item.left ? <><span className="block truncate" title={item.left.title}>{item.left.title}</span><span className="text-xs text-slate-400">{item.left.words} words</span></> : <span className="text-slate-400">—</span>}
                  </td>
                  <td className="max-w-[16rem] px-3 py-2 align-top">
                    {item.right ? <><span className="block truncate" title={item.right.title}>{item.right.title}</span><span className="text-xs text-slate-400">{item.right.words} words</span></> : <span className="text-slate-400">—</span>}
                  </td>
                  <td className="px-3 py-2 align-top">
                    <div className="flex flex-wrap gap-1">
                      <span className={status.className}><Icon className="h-3 w-3" />{status.label}</span>
                      {item.moved && <span className="badge normal-case badge-neutral" title="This section is in a different position"><MoveVertical className="h-3 w-3" />Moved</span>}
                      {item.renamed && item.left && item.right && <span className="badge normal-case badge-neutral" title="The heading changed"><ArrowRightLeft className="h-3 w-3" />Renamed</span>}
                    </div>
                  </td>
                  <td className="py-2 pl-3 text-right align-top tabular-nums">{item.left && item.right ? percent(item.text_match) : "—"}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </div>
  );
}
