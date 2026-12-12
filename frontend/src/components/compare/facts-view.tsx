"use client";

import { useState } from "react";
import { cn } from "@/lib/utils";
import type { ComparedDocument, FactRow } from "@/lib/compare";

const STATUS = {
  changed: { label: "Different", className: "badge normal-case badge-warning" },
  partial: { label: "Missing in some", className: "badge normal-case badge-neutral" },
  same: { label: "Same", className: "badge normal-case badge-success" },
} as const;

export function FactsView({ rows, documents }: { rows: FactRow[]; documents: ComparedDocument[] }) {
  const differing = rows.filter((row) => row.status !== "same");
  const [onlyDifferences, setOnlyDifferences] = useState(differing.length > 0);
  const shown = onlyDifferences ? differing : rows;

  if (!rows.length) {
    return <p className="muted py-6 text-center">No dates, amounts, percentages, durations or contacts were found.</p>;
  }
  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <p className="muted flex-1">Dates, amounts, percentages, durations and contacts, matched by what they describe.</p>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={onlyDifferences} onChange={(event) => setOnlyDifferences(event.target.checked)} className="h-4 w-4 accent-brand-500" />
          Only differences ({differing.length})
        </label>
      </div>
      {shown.length === 0 ? (
        <p className="muted py-4 text-center">Every value found is the same in all documents.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="data-table w-full text-sm">
            <thead>
              <tr>
                <th className="py-2 pr-3 text-left">What</th>
                {documents.map((item) => <th key={item.key} className="max-w-[12rem] truncate px-3 py-2 text-left" title={item.filename}>{item.filename}</th>)}
                <th className="py-2 pl-3 text-left">Status</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((row, index) => (
                <tr key={index}>
                  <td className="py-2 pr-3 align-top">
                    <span className="font-medium">{row.label}</span>
                    <span className="block text-xs text-slate-400">{row.kind_label}</span>
                  </td>
                  {row.values.map((cell, position) => (
                    <td key={position} className={cn("px-3 py-2 align-top", row.status === "changed" && "font-semibold")} title={cell?.context}>
                      {cell ? <>{cell.value}{cell.location && <span className="block text-xs font-normal text-slate-400">{cell.location}</span>}</> : <span className="text-slate-400">Not stated</span>}
                    </td>
                  ))}
                  <td className="py-2 pl-3 align-top"><span className={STATUS[row.status].className}>{STATUS[row.status].label}</span></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
