"use client";

import React from "react";
import { AlertCircle, CheckCircle2, Info, TriangleAlert } from "lucide-react";
import type { UiLang } from "@/lib/types";

export interface McpMetricItem {
  label: string;
  value: string;
  delta?: string;
  tone?: "neutral" | "good" | "warn" | "bad";
}

export interface McpKvItem {
  key: string;
  value: string;
}

export interface McpListItem {
  label: string;
  detail?: string;
  badge?: string;
}

export type McpWidget =
  | { kind: "metrics"; title: string; items: McpMetricItem[] }
  | { kind: "kv"; title: string; items: McpKvItem[] }
  | { kind: "table"; title: string; columns: string[]; rows: string[][] }
  | { kind: "status"; title: string; status: "ok" | "warn" | "error" | "info"; summary: string; details: string[] }
  | { kind: "list"; title: string; items: McpListItem[] };

const FORBIDDEN_KEYS = new Set([
  "html",
  "script",
  "js",
  "javascript",
  "onclick",
  "onerror",
  "onload",
  "srcdoc",
  "iframe",
  "dangerouslysetinnerhtml",
]);

const UNSAFE_URI_RE = /^\s*(?:javascript|vbscript|data\s*:\s*text\/html)\s*:/i;
const HTML_TAG_RE = /<\s*\/?\s*(?:script|iframe|object|embed|svg|style)\b/i;

function isSafePayload(val: unknown, depth = 0): boolean {
  if (depth > 8) return false;
  if (Array.isArray(val)) {
    return val.slice(0, 200).every((item) => isSafePayload(item, depth + 1));
  }
  if (val && typeof val === "object") {
    for (const [k, v] of Object.entries(val as Record<string, unknown>)) {
      const kl = k.trim().toLowerCase();
      if (FORBIDDEN_KEYS.has(kl) || kl.startsWith("on")) return false;
      if (!isSafePayload(v, depth + 1)) return false;
    }
    return true;
  }
  if (typeof val === "string") {
    if (UNSAFE_URI_RE.test(val) || HTML_TAG_RE.test(val)) return false;
  }
  return true;
}

function cleanStr(val: unknown, maxLen = 240): string {
  if (val === null || val === undefined) return "";
  return String(val).slice(0, maxLen);
}

export function validateMcpWidget(raw: unknown): McpWidget | null {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
  if (!isSafePayload(raw)) return null;
  const obj = raw as Record<string, unknown>;
  const kind = cleanStr(obj.kind, 24).trim().toLowerCase();
  const title = cleanStr(obj.title, 160).trim();

  if (kind === "metrics" && Array.isArray(obj.items)) {
    const items: McpMetricItem[] = [];
    for (const entry of obj.items.slice(0, 24)) {
      if (!entry || typeof entry !== "object") continue;
      const rec = entry as Record<string, unknown>;
      const label = cleanStr(rec.label, 80).trim();
      const value = cleanStr(rec.value, 80).trim();
      if (!label || !value) continue;
      const rawTone = cleanStr(rec.tone, 16).trim().toLowerCase();
      const tone =
        rawTone === "good" || rawTone === "warn" || rawTone === "bad" ? rawTone : "neutral";
      const delta = cleanStr(rec.delta, 60).trim();
      items.push({ label, value, tone, ...(delta ? { delta } : {}) });
    }
    return items.length ? { kind: "metrics", title, items } : null;
  }

  if (kind === "kv" && Array.isArray(obj.items)) {
    const items: McpKvItem[] = [];
    for (const entry of obj.items.slice(0, 50)) {
      if (!entry || typeof entry !== "object") continue;
      const rec = entry as Record<string, unknown>;
      const key = cleanStr(rec.key ?? rec.label, 100).trim();
      if (!key) continue;
      items.push({ key, value: cleanStr(rec.value, 400) });
    }
    return items.length ? { kind: "kv", title, items } : null;
  }

  if (kind === "table" && Array.isArray(obj.columns) && Array.isArray(obj.rows)) {
    const columns = obj.columns.slice(0, 12).map((c) => cleanStr(c, 80).trim());
    if (!columns.some(Boolean)) return null;
    const rows: string[][] = [];
    for (const r of obj.rows.slice(0, 50)) {
      if (Array.isArray(r)) {
        rows.push(columns.map((_, idx) => cleanStr(r[idx], 200)));
      } else if (r && typeof r === "object") {
        const rec = r as Record<string, unknown>;
        rows.push(columns.map((col) => cleanStr(rec[col], 200)));
      }
    }
    return { kind: "table", title, columns, rows };
  }

  if (kind === "status") {
    const rawLevel = cleanStr(obj.status ?? obj.level, 16).trim().toLowerCase();
    const status =
      rawLevel === "ok" || rawLevel === "warn" || rawLevel === "error" ? rawLevel : "info";
    const summary = cleanStr(obj.summary ?? obj.text, 400).trim();
    if (!summary && !title) return null;
    const details = Array.isArray(obj.details)
      ? obj.details.slice(0, 20).map((d) => cleanStr(d, 200).trim()).filter(Boolean)
      : [];
    return { kind: "status", title, status, summary, details };
  }

  if (kind === "list" && Array.isArray(obj.items)) {
    const items: McpListItem[] = [];
    for (const entry of obj.items.slice(0, 50)) {
      if (typeof entry === "string") {
        const lbl = cleanStr(entry, 240).trim();
        if (lbl) items.push({ label: lbl });
      } else if (entry && typeof entry === "object") {
        const rec = entry as Record<string, unknown>;
        const label = cleanStr(rec.label ?? rec.name, 160).trim();
        if (!label) continue;
        const detail = cleanStr(rec.detail ?? rec.description, 240).trim();
        const badge = cleanStr(rec.badge, 40).trim();
        items.push({ label, ...(detail ? { detail } : {}), ...(badge ? { badge } : {}) });
      }
    }
    return items.length ? { kind: "list", title, items } : null;
  }

  return null;
}

export function extractMcpWidgetsFromText(raw?: string): McpWidget[] {
  const s = (raw || "").trim();
  if (!s || (!s.startsWith("{") && !s.startsWith("["))) return [];
  let parsed: unknown;
  try {
    parsed = JSON.parse(s);
  } catch {
    return [];
  }
  const cands: unknown[] = [];
  if (Array.isArray(parsed)) {
    cands.push(...parsed);
  } else if (parsed && typeof parsed === "object") {
    const obj = parsed as Record<string, unknown>;
    if ("miyori_widget" in obj) cands.push(obj.miyori_widget);
    if (Array.isArray(obj.miyori_widgets)) cands.push(...obj.miyori_widgets);
    if ("kind" in obj) cands.push(obj);
    if (typeof obj.content === "string") {
      return extractMcpWidgetsFromText(obj.content);
    }
  }
  const out: McpWidget[] = [];
  for (const c of cands.slice(0, 12)) {
    const clean = validateMcpWidget(c);
    if (clean) out.push(clean);
  }
  return out;
}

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
