"use client";

import React from "react";
import { Cpu, HardDrive, RefreshCw } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import type { GpuInfo, ModelCard } from "@/lib/types";

interface ModelsViewProps {
  models: ModelCard[];
  gpus: GpuInfo[];
  onRefresh: () => Promise<void>;
}

function fitBadge(vramNeed: number | null, gpu: GpuInfo | undefined) {
  if (!gpu || !vramNeed) return { label: "external / host", cls: "text-[var(--muted)] border-[var(--border)]" };
  const free = Math.max(0, gpu.total_mib - gpu.used_mib);
  if (vramNeed <= free + 1024) return { label: "fits", cls: "text-[var(--ok)] border-[var(--ok)]/40" };
  if (vramNeed <= gpu.total_mib - 512) return { label: "tight", cls: "text-[var(--warn)] border-[var(--warn)]/40" };
  return { label: "too-large", cls: "text-[var(--danger)] border-[var(--danger)]/40" };
}

export function ModelsView({ models, gpus, onRefresh }: ModelsViewProps) {
  const switchModel = async (id: string) => {
    try {
      await api.switchModel(id);
      toast.success(`Switched agent role to ${id}`);
      await onRefresh();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-5xl space-y-6">
        <div className="flex items-center justify-between">
          <div>
            <h1 className="text-xl font-semibold text-[var(--text)]">Models &amp; GPU Switchboard</h1>
            <p className="text-sm text-[var(--muted)]">
              Live VRAM telemetry (
              <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 0</code> Agent seppia
              · <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 1</code> untouched
              site AI · <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 2</code>{" "}
              ComfyUI).
            </p>
          </div>
          <button
            type="button"
            onClick={() => onRefresh()}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)]"
          >
            <RefreshCw className="h-3.5 w-3.5" />
            <span>Refresh</span>
          </button>
        </div>

        {/* LiveMemoryMeters */}
        {gpus.length > 0 && (
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            {gpus.map((g) => {
              const pct = g.total_mib > 0 ? Math.min(100, Math.round((g.used_mib / g.total_mib) * 100)) : 0;
              return (
                <div key={g.index} className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4">
                  <div className="flex items-center justify-between text-xs font-mono">
                    <span className="font-semibold text-[var(--text)]">GPU {g.index}</span>
                    <span className="text-[var(--muted)]">
                      {g.used_mib.toLocaleString()} / {g.total_mib.toLocaleString()} MiB ({pct}%)
                    </span>
                  </div>
                  <div className="mt-1 truncate text-xs text-[var(--text-2)]">{g.name}</div>
                  <div className="mt-2.5 h-2 overflow-hidden rounded-full bg-[var(--surface-2)]">
                    <div
                      className="h-full rounded-full bg-[var(--accent)] transition-all"
                      style={{ width: `${pct}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        )}

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          {models.map((m) => {
            const gpu0 = m.gpus.length ? gpus.find((x) => x.index === m.gpus[0]) : undefined;
            const fit = fitBadge(m.vram_mib, gpu0);
            return (
              <div
                key={m.id}
                className="flex flex-col justify-between rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-4"
              >
                <div>
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-medium text-[var(--text)]">
                      <Cpu className="h-4 w-4 text-[var(--accent)]" />
                      <span>{m.label}</span>
                    </div>
                    <span
                      className={`rounded-full border px-2 py-0.5 font-mono text-[11px] ${
                        m.online
                          ? "border-[var(--ok)]/40 text-[var(--ok)]"
                          : "border-[var(--border)] text-[var(--muted)]"
                      }`}
                    >
                      {m.online ? "online" : "offline"}
                    </span>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5 font-mono text-[11px] text-[var(--muted)]">
                    <span className="rounded bg-[var(--surface-2)] px-2 py-0.5">{m.backend}</span>
                    <span className="rounded bg-[var(--surface-2)] px-2 py-0.5">
                      GPU {m.gpus.join(",") || "-"}
                    </span>
                    <span className={`rounded border px-2 py-0.5 ${fit.cls}`}>{fit.label}</span>
                    {m.context?.max ? (
                      <span className="rounded bg-[var(--surface-2)] px-2 py-0.5">
                        ctx {(m.context.max / 1024).toFixed(0)}K
                      </span>
                    ) : null}
                  </div>
                  {m.note && <p className="mt-2 text-xs text-[var(--text-2)]">{m.note}</p>}
                </div>

                {m.backend !== "external" && (
                  <div className="mt-3 flex justify-end border-t border-[var(--border)] pt-3">
                    <button
                      type="button"
                      onClick={() => switchModel(m.id)}
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white"
                    >
                      <HardDrive className="h-3.5 w-3.5" />
                      <span>Use for Agent</span>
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
