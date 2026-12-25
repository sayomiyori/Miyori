"use client";

import React from "react";
import { Activity, CloudCog, Cpu, HardDrive, RefreshCw } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { GpuInfo, ModelCard } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface ModelsViewProps {
  models: ModelCard[];
  gpus: GpuInfo[];
  isAdmin?: boolean;
  onRefresh: () => Promise<void>;
  onOpenApiSettings: () => void;
  onOpenTelemetry?: () => void;
}

function fitBadge(vramNeed: number | null, gpu: GpuInfo | undefined, ru: boolean) {
  if (!gpu || !vramNeed) {
    return { label: ru ? "внешний / API" : "external / API", cls: "text-[var(--muted)] border-[var(--border)]" };
  }
  const free = Math.max(0, gpu.total_mib - gpu.used_mib);
  if (vramNeed <= free + 1024) return { label: ru ? "помещается" : "fits", cls: "text-[var(--ok)] border-[var(--ok)]/40" };
  if (vramNeed <= gpu.total_mib - 512) return { label: ru ? "впритык" : "tight", cls: "text-[var(--warn)] border-[var(--warn)]/40" };
  return { label: ru ? "не хватит VRAM" : "too-large", cls: "text-[var(--danger)] border-[var(--danger)]/40" };
}

export function ModelsView({ models, gpus, isAdmin = false, onRefresh, onOpenApiSettings, onOpenTelemetry }: ModelsViewProps) {
  const lang = usePrefsStore((s) => s.lang);
  const ru = lang !== "en";

  const switchModel = async (id: string) => {
    try {
      await api.switchModel(id);
      toast.success(ru ? `Основная модель агента переключена на ${id}` : `Switched agent role to ${id}`);
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-5xl space-y-6">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h1 className="text-xl font-semibold text-[var(--text)]">
              {ru ? "Модели, API-оркестратор и GPU" : "Models, API Orchestrator & GPU"}
            </h1>
            <p className="text-sm text-[var(--muted)]">
              <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 0</code>{" "}
              {ru ? "Агент seppia" : "Agent seppia"} ·{" "}
              <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 1</code>{" "}
              {ru ? "сайт (не трогаем)" : "site AI (untouched)"} ·{" "}
              <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 2</code>{" "}
              Media Router (:8180).
            </p>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            {onOpenTelemetry && (
              <button
                type="button"
                onClick={onOpenTelemetry}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
              >
                <Activity className="h-3.5 w-3.5" />
                <span>{ru ? "Мониторинг TPS и GPU" : "Live Telemetry"}</span>
              </button>
            )}
            <button
              type="button"
              onClick={onOpenApiSettings}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent)]"
            >
              <CloudCog className="h-3.5 w-3.5" />
              <span>{ru ? "Настроить API и Оркестратор" : "Configure API & Orchestrator"}</span>
            </button>
            <button
              type="button"
              onClick={() => onRefresh()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>{ru ? "Обновить" : "Refresh"}</span>
            </button>
          </div>
        </div>

        {gpus.length > 0 && (
          <div className="space-y-4">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
              {gpus.map((g) => {
                const pct = g.total_mib > 0 ? Math.min(100, Math.round((g.used_mib / g.total_mib) * 100)) : 0;
                return (
                  <div key={g.index} className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4">
                    <div className="flex items-center justify-between font-mono text-xs">
                      <span className="font-semibold text-[var(--text)]">GPU {g.index}</span>
                      <span className="text-[var(--muted)]">
                        {g.used_mib.toLocaleString()} / {g.total_mib.toLocaleString()} MiB ({pct}%)
                      </span>
                    </div>
                    <div className="mt-1 truncate text-xs text-[var(--text-2)]">{g.name}</div>
                    <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-[var(--surface-2)]">
                      <div className="h-full rounded-full bg-[var(--accent)]" style={{ width: `${pct}%` }} />
                    </div>
                  </div>
                );
              })}
            </div>

            <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4">
              <div className="mb-2 text-xs font-semibold text-[var(--text)]">
                {ru ? "График занятой и свободной VRAM (GiB)" : "VRAM Allocation Chart (GiB)"}
              </div>
              <div className="h-44 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart
                    data={gpus.map((g) => ({
                      name: `GPU ${g.index}`,
                      usedGb: Number((g.used_mib / 1024).toFixed(2)),
                      freeGb: Number((Math.max(0, g.total_mib - g.used_mib) / 1024).toFixed(2)),
                    }))}
                    margin={{ top: 4, right: 12, left: 0, bottom: 2 }}
                  >
                    <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
                    <XAxis dataKey="name" tick={{ fontSize: 11, fill: "var(--muted)" }} />
                    <YAxis tick={{ fontSize: 11, fill: "var(--muted)" }} width={38} />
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
                    <Bar dataKey="usedGb" stackId="v" name={ru ? "Занято GiB" : "Used GiB"} fill="var(--accent)" />
                    <Bar dataKey="freeGb" stackId="v" name={ru ? "Свободно GiB" : "Free GiB"} fill="var(--border-strong)" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {models.map((m) => {
            const gpu0 = m.gpus.length ? gpus.find((x) => x.index === m.gpus[0]) : undefined;
            const fit = fitBadge(m.vram_mib, gpu0, ru);
            const isApi = m.id.startsWith("api:");
            return (
              <div
                key={m.id}
                className="miyori-card flex flex-col justify-between border border-[var(--border)] bg-[var(--surface)] p-4"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-medium text-[var(--text)]">
                      {isApi ? (
                        <CloudCog className="h-4 w-4 text-[var(--accent)]" />
                      ) : (
                        <Cpu className="h-4 w-4 text-[var(--accent)]" />
                      )}
                      <span className="truncate">{m.label}</span>
                    </div>
                    <span
                      className={`rounded-full border px-2 py-0.5 font-mono text-xs ${
                        m.online
                          ? "border-[var(--ok)]/40 text-[var(--ok)]"
                          : "border-[var(--border)] text-[var(--muted)]"
                      }`}
                    >
                      {m.online ? (ru ? "онлайн" : "online") : ru ? "оффлайн" : "offline"}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-xs text-[var(--muted)]">
                    <span className="rounded bg-[var(--surface-2)] px-2 py-0.5">{m.backend}</span>
                    {!isApi && (
                      <span className="rounded bg-[var(--surface-2)] px-2 py-0.5">
                        GPU {m.gpus.join(",") || "-"}
                      </span>
                    )}
                    <span className={`rounded border px-2 py-0.5 ${fit.cls}`}>{fit.label}</span>
                    {m.context?.max ? (
                      <span className="rounded bg-[var(--surface-2)] px-2 py-0.5">
                        ctx {(m.context.max / 1024).toFixed(0)}K
                      </span>
                    ) : null}
                    {m.roles?.includes("orchestrator") && (
                      <span className="rounded border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2 py-0.5 text-[var(--accent)]">
                        {ru ? "оркестратор" : "orchestrator"}
                      </span>
                    )}
                  </div>
                  {m.note && <p className="mt-2 truncate text-xs text-[var(--text-2)]">{m.note}</p>}
                </div>

                {isAdmin && !isApi && m.backend !== "external" && (
                  <div className="mt-3 flex justify-end border-t border-[var(--border)] pt-3">
                    <button
                      type="button"
                      onClick={() => switchModel(m.id)}
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
                    >
                      <HardDrive className="h-3.5 w-3.5" />
                      <span>{ru ? "Выбрать для агента" : "Use for Agent"}</span>
                    </button>
                  </div>
                )}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
