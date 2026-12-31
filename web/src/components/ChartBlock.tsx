"use client";

import React, { useMemo, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  Line,
  LineChart,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { BarChart3, Code2, Download, LineChart as LineIcon, PieChart as PieIcon, Table2 } from "lucide-react";
import type { ArtifactItem, UiLang } from "@/lib/types";

type ChartMode = "bar" | "line" | "area" | "pie" | "table";

interface ChartSeries {
  key: string;
  label: string;
  color?: string;
}

interface NormalizedChart {
  type: "bar" | "line" | "area" | "pie";
  title: string;
  subtitle: string;
  xKey: string;
  unit: string;
  series: ChartSeries[];
  data: Record<string, string | number>[];
}

const PALETTE = [
  "var(--accent)",
  "#3b82f6",
  "var(--ok)",
  "var(--warn)",
  "#8b5cf6",
  "#06b6d4",
  "#ec4899",
];

function normalizeChartSpec(raw: string): NormalizedChart | null {
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw.trim());
  } catch {
    return null;
  }

  let obj: Record<string, unknown> = {};
  let rowsRaw: unknown[] = [];
  if (Array.isArray(parsed)) {
    rowsRaw = parsed;
  } else if (parsed && typeof parsed === "object") {
    obj = parsed as Record<string, unknown>;
    if (Array.isArray(obj.data)) {
      rowsRaw = obj.data;
    } else if (Array.isArray(obj.labels) && Array.isArray(obj.values)) {
      const seriesKey = String(obj.seriesKey || obj.yKey || "value");
      rowsRaw = obj.labels.map((lbl, i) => ({
        name: String(lbl),
        [seriesKey]: Number((obj.values as unknown[])[i] ?? 0),
      }));
    }
  } else {
    return null;
  }

  const data: Record<string, string | number>[] = [];
  for (const r of rowsRaw) {
    if (!r || typeof r !== "object") continue;
    const cleanRow: Record<string, string | number> = {};
    for (const [k, v] of Object.entries(r as Record<string, unknown>)) {
      if (typeof v === "number" && Number.isFinite(v)) {
        cleanRow[k] = v;
      } else if (typeof v === "string") {
        const num = Number(v.replace(/\s+/g, "").replace(",", "."));
        if (v !== "" && Number.isFinite(num) && /^-?[\d\s,.]+$/.test(v.trim()) && k !== "name" && k !== "label" && k !== obj.xKey) {
          cleanRow[k] = num;
        } else {
          cleanRow[k] = v;
        }
      } else if (v !== null && v !== undefined) {
        cleanRow[k] = String(v);
      }
    }
    if (Object.keys(cleanRow).length > 0) data.push(cleanRow);
  }
  if (data.length === 0) return null;

  const first = data[0];
  let xKey = typeof obj.xKey === "string" && obj.xKey in first ? obj.xKey : "";
  if (!xKey) {
    xKey =
      Object.keys(first).find((k) => typeof first[k] === "string") ||
      Object.keys(first)[0];
  }

  let series: ChartSeries[] = [];
  if (Array.isArray(obj.series)) {
    series = obj.series
      .filter((s): s is Record<string, unknown> => Boolean(s && typeof s === "object" && typeof (s as Record<string, unknown>).key === "string"))
      .map((s) => ({
        key: String(s.key),
        label: String(s.label || s.key),
        color: typeof s.color === "string" ? s.color : undefined,
      }));
  }
  if (series.length === 0) {
    const allKeys = Array.from(new Set(data.flatMap((row) => Object.keys(row))));
    const numericKeys = allKeys.filter((k) => k !== xKey && data.some((row) => typeof row[k] === "number"));
    series = numericKeys.map((k) => ({ key: k, label: k }));
  }
  if (series.length === 0) return null;

  const rawType = String(obj.type || "bar").toLowerCase();
  const type: NormalizedChart["type"] =
    rawType === "line" || rawType === "area" || rawType === "pie" ? rawType : "bar";

  return {
    type,
    title: String(obj.title || ""),
    subtitle: String(obj.subtitle || ""),
    xKey,
    unit: String(obj.unit || ""),
    series,
    data,
  };
}

export function ChartBlock({
  raw,
  streaming = false,
  lang = "ru",
  onOpenArtifact,
}: {
  raw: string;
  streaming?: boolean;
  lang?: UiLang;
  onOpenArtifact?: (art: ArtifactItem) => void;
}) {
  const ru = lang !== "en";
  const spec = useMemo(() => normalizeChartSpec(raw), [raw]);
  const [overrideMode, setOverrideMode] = useState<ChartMode | null>(null);

  if (!spec && streaming) {
    return (
      <div className="my-2.5 flex items-center gap-2.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-5 text-xs text-[var(--muted)]">
        <BarChart3 className="h-4 w-4 animate-pulse motion-reduce:animate-none text-[var(--accent)]" />
        <span>{ru ? "Построение интерактивного графика…" : "Building interactive chart…"}</span>
      </div>
    );
  }

  if (!spec) {
    return (
      <div className="my-2.5 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-2)]">
        <div className="flex items-center justify-between border-b border-[var(--border)] px-3 py-1.5 text-xs text-[var(--muted)]">
          <span className="font-mono">chart (JSON)</span>
        </div>
        <pre className="overflow-x-auto p-3 font-mono text-xs text-[var(--text)]">
          <code>{raw}</code>
        </pre>
      </div>
    );
  }

  const mode: ChartMode = overrideMode || spec.type;

  const downloadCsv = () => {
    const cols = [spec.xKey, ...spec.series.map((s) => s.key)];
    const header = cols.join(",");
    const lines = spec.data.map((r) =>
      cols.map((c) => `"${String(r[c] ?? "").replace(/"/g, '""')}"`).join(","),
    );
    const csv = [header, ...lines].join("\n");
    const blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${(spec.title || "miyori-chart").replace(/[^a-zA-Z0-9а-яА-Я_-]+/g, "_")}.csv`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="my-3 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)] shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface-2)] px-3.5 py-2">
        <div className="min-w-0">
          <div className="truncate text-xs font-semibold text-[var(--text)]">
            {spec.title || (ru ? "Интерактивный график" : "Interactive Chart")}
          </div>
          {spec.subtitle && <div className="truncate text-[11px] text-[var(--muted)]">{spec.subtitle}</div>}
        </div>

        <div className="flex flex-wrap items-center gap-1 text-[11px]">
          {(
            [
              { id: "bar", label: ru ? "Столбцы" : "Bar", icon: <BarChart3 className="h-3 w-3" /> },
              { id: "line", label: ru ? "Линия" : "Line", icon: <LineIcon className="h-3 w-3" /> },
              { id: "area", label: ru ? "Область" : "Area", icon: <LineIcon className="h-3 w-3" /> },
              { id: "pie", label: ru ? "Круг" : "Pie", icon: <PieIcon className="h-3 w-3" /> },
              { id: "table", label: ru ? "Таблица" : "Table", icon: <Table2 className="h-3 w-3" /> },
            ] as const
          ).map((btn) => (
            <button
              key={btn.id}
              type="button"
              aria-pressed={mode === btn.id}
              onClick={() => setOverrideMode(btn.id)}
              className={`inline-flex cursor-pointer items-center gap-1 rounded-md border px-2 py-0.5 transition-colors ${
                mode === btn.id
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                  : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)] hover:border-[var(--accent)]"
              }`}
            >
              {btn.icon}
              <span>{btn.label}</span>
            </button>
          ))}

          <button
            type="button"
            onClick={downloadCsv}
            title={ru ? "Скачать CSV" : "Download CSV"}
            className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[var(--text-2)] hover:border-[var(--accent)]"
          >
            <Download className="h-3 w-3" />
            <span>CSV</span>
          </button>

          {onOpenArtifact && (
            <button
              type="button"
              onClick={() =>
                onOpenArtifact({
                  title: `${spec.title || "chart"}.chart`,
                  language: "chart",
                  content: raw,
                })
              }
              aria-label={ru ? "Открыть график в Холсте" : "Open chart in Canvas"}
              title={ru ? "Открыть в Холсте" : "Open in Canvas"}
              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center gap-1 rounded-md border border-[var(--border)] bg-[var(--surface)] px-2 py-0.5 text-[var(--text-2)] hover:text-[var(--accent)]"
            >
              <Code2 className="h-3 w-3" />
            </button>
          )}
        </div>
      </div>

      {mode === "table" ? (
        <div className="max-h-72 overflow-auto p-3">
          <table className="w-full border-collapse text-xs">
            <thead>
              <tr className="border-b border-[var(--border)] bg-[var(--surface-2)] text-left text-[var(--muted)]">
                <th className="px-2.5 py-1.5 font-medium">{spec.xKey}</th>
                {spec.series.map((s) => (
                  <th key={s.key} className="px-2.5 py-1.5 font-medium">
                    {s.label} {spec.unit ? `(${spec.unit})` : ""}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {spec.data.map((row, idx) => (
                <tr key={idx} className="border-b border-[var(--border)]/60">
                  <td className="px-2.5 py-1.5 font-medium text-[var(--text)]">{String(row[spec.xKey] ?? "")}</td>
                  {spec.series.map((s) => (
                    <td key={s.key} className="px-2.5 py-1.5 font-mono tabular-nums text-[var(--text-2)]">
                      {String(row[s.key] ?? "—")}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="h-[270px] w-full px-2 py-3">
          <ResponsiveContainer width="100%" height="100%">
            {mode === "pie" ? (
              <PieChart>
                <Tooltip
                  contentStyle={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border-strong)",
                    borderRadius: "10px",
                    fontSize: "12px",
                    color: "var(--text)",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                <Pie
                  data={spec.data}
                  dataKey={spec.series[0].key}
                  nameKey={spec.xKey}
                  cx="50%"
                  cy="50%"
                  innerRadius={48}
                  outerRadius={88}
                  paddingAngle={2}
                >
                  {spec.data.map((_, idx) => (
                    <Cell key={idx} fill={PALETTE[idx % PALETTE.length]} />
                  ))}
                </Pie>
              </PieChart>
            ) : mode === "line" ? (
              <LineChart data={spec.data} margin={{ top: 8, right: 14, left: 0, bottom: 4 }}>
                <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
                <XAxis dataKey={spec.xKey} tick={{ fontSize: 11, fill: "var(--muted)" }} />
                <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} width={46} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border-strong)",
                    borderRadius: "10px",
                    fontSize: "12px",
                    color: "var(--text)",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                {spec.series.map((s, idx) => (
                  <Line
                    key={s.key}
                    type="monotone"
                    dataKey={s.key}
                    name={s.label}
                    stroke={s.color || PALETTE[idx % PALETTE.length]}
                    strokeWidth={2.2}
                    dot={{ r: 3 }}
                    activeDot={{ r: 5 }}
                  />
                ))}
              </LineChart>
            ) : mode === "area" ? (
              <AreaChart data={spec.data} margin={{ top: 8, right: 14, left: 0, bottom: 4 }}>
                <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
                <XAxis dataKey={spec.xKey} tick={{ fontSize: 11, fill: "var(--muted)" }} />
                <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} width={46} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border-strong)",
                    borderRadius: "10px",
                    fontSize: "12px",
                    color: "var(--text)",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                {spec.series.map((s, idx) => {
                  const col = s.color || PALETTE[idx % PALETTE.length];
                  return (
                    <Area
                      key={s.key}
                      type="monotone"
                      dataKey={s.key}
                      name={s.label}
                      stroke={col}
                      fill={col}
                      fillOpacity={0.18}
                      strokeWidth={2}
                    />
                  );
                })}
              </AreaChart>
            ) : (
              <BarChart data={spec.data} margin={{ top: 8, right: 14, left: 0, bottom: 4 }}>
                <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
                <XAxis dataKey={spec.xKey} tick={{ fontSize: 11, fill: "var(--muted)" }} />
                <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} width={46} />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "var(--surface)",
                    borderColor: "var(--border-strong)",
                    borderRadius: "10px",
                    fontSize: "12px",
                    color: "var(--text)",
                  }}
                />
                <Legend wrapperStyle={{ fontSize: "11px" }} />
                {spec.series.map((s, idx) => (
                  <Bar
                    key={s.key}
                    dataKey={s.key}
                    name={s.label}
                    fill={s.color || PALETTE[idx % PALETTE.length]}
                    radius={[6, 6, 0, 0]}
                  />
                ))}
              </BarChart>
            )}
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}
