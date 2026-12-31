"use client";

import React from "react";
import { AlertCircle, CheckCircle2, Info, TriangleAlert } from "lucide-react";
import type { UiLang } from "@/lib/types";
import {
  extractMcpWidgetsFromText,
  validateMcpWidget,
  type McpKvItem,
  type McpListItem,
  type McpMetricItem,
  type McpWidget,
} from "@/lib/mcp-widgets";

export {
  extractMcpWidgetsFromText,
  validateMcpWidget,
  type McpKvItem,
  type McpListItem,
  type McpMetricItem,
  type McpWidget,
};

function toneClass(tone?: string): string {
  if (tone === "good") return "text-[var(--ok,#22c55e)]";
  if (tone === "warn") return "text-[var(--warn,#eab308)]";
  if (tone === "bad") return "text-[var(--danger,#ef4444)]";
  return "text-[var(--accent)]";
}

function StatusIcon({ status }: { status: "ok" | "warn" | "error" | "info" }) {
  if (status === "ok") return <CheckCircle2 className="h-4 w-4 text-[var(--ok,#22c55e)]" />;
  if (status === "warn") return <TriangleAlert className="h-4 w-4 text-[var(--warn,#eab308)]" />;
  if (status === "error") return <AlertCircle className="h-4 w-4 text-[var(--danger,#ef4444)]" />;
  return <Info className="h-4 w-4 text-[var(--accent)]" />;
}

export function McpWidgetRenderer({
  widgets,
  lang = "ru",
}: {
  widgets: McpWidget[];
  lang?: UiLang;
}) {
  if (!widgets.length) return null;
  const ru = lang === "ru";

  return (
    <div className="space-y-2.5">
      {widgets.map((w, idx) => (
        <div
          key={`${w.kind}-${idx}`}
          className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 text-xs text-[var(--text)]"
        >
          <div className="mb-2 flex items-center justify-between gap-2">
            <span className="font-mono text-[11px] font-semibold uppercase tracking-wide text-[var(--muted)]">
              {w.title || (ru ? `MCP-виджет (${w.kind})` : `MCP Widget (${w.kind})`)}
            </span>
            <span className="rounded border border-[var(--border)] bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]">
              {w.kind}
            </span>
          </div>

          {w.kind === "metrics" && (
            <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
              {w.items.map((m, mi) => (
                <div
                  key={`${m.label}-${mi}`}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2"
                >
                  <div className="truncate text-[11px] text-[var(--muted)]">{m.label}</div>
                  <div className={`mt-0.5 font-mono text-sm font-semibold ${toneClass(m.tone)}`}>
                    {m.value}
                  </div>
                  {m.delta && (
                    <div className="mt-0.5 font-mono text-[10px] text-[var(--text-2)]">{m.delta}</div>
                  )}
                </div>
              ))}
            </div>
          )}

          {w.kind === "kv" && (
            <dl className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)] bg-[var(--surface-2)]">
              {w.items.map((item, ki) => (
                <div key={`${item.key}-${ki}`} className="flex items-baseline justify-between gap-3 px-2.5 py-1.5">
                  <dt className="font-mono text-[11px] text-[var(--muted)]">{item.key}</dt>
                  <dd className="break-all text-right font-mono text-[11px] text-[var(--text)]">
                    {item.value}
                  </dd>
                </div>
              ))}
            </dl>
          )}

          {w.kind === "table" && (
            <div className="overflow-x-auto rounded-lg border border-[var(--border)]">
              <table className="w-full border-collapse text-left font-mono text-[11px]">
                <thead className="bg-[var(--surface-2)] text-[var(--muted)]">
                  <tr>
                    {w.columns.map((col, ci) => (
                      <th key={`${col}-${ci}`} className="border-b border-[var(--border)] px-2.5 py-1.5 font-semibold">
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--border)]">
                  {w.rows.map((row, ri) => (
                    <tr key={ri} className="hover:bg-[var(--surface-2)]/60">
                      {row.map((cell, ci) => (
                        <td key={ci} className="px-2.5 py-1.5 text-[var(--text)]">
                          {cell}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {w.kind === "status" && (
            <div className="space-y-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-2.5">
              <div className="flex items-center gap-2 font-medium text-[var(--text)]">
                <StatusIcon status={w.status} />
                <span>{w.summary || w.title}</span>
              </div>
              {w.details.length > 0 && (
                <ul className="list-disc space-y-0.5 pl-5 font-mono text-[11px] text-[var(--muted)]">
                  {w.details.map((d, di) => (
                    <li key={di}>{d}</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {w.kind === "list" && (
            <ul className="divide-y divide-[var(--border)] rounded-lg border border-[var(--border)] bg-[var(--surface-2)]">
              {w.items.map((item, li) => (
                <li key={`${item.label}-${li}`} className="flex items-start justify-between gap-2 px-2.5 py-1.5">
                  <div className="min-w-0">
                    <div className="font-medium text-[var(--text)]">{item.label}</div>
                    {item.detail && (
                      <div className="text-[11px] text-[var(--muted)]">{item.detail}</div>
                    )}
                  </div>
                  {item.badge && (
                    <span className="shrink-0 rounded border border-[var(--accent-border)] bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--accent)]">
                      {item.badge}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      ))}
    </div>
  );
}
