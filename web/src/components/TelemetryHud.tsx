"use client";

import React, { useEffect, useId, useMemo, useRef } from "react";
import {
  Activity,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Pin,
  PinOff,
  X,
} from "lucide-react";
import type {
  AgentMode,
  LiveStreamStats,
  ModelCard,
  TelemetryHudMode,
  TelemetrySample,
  TelemetrySnapshot,
  UiLang,
} from "@/lib/types";

interface TelemetryHudProps {
  lang: UiLang;
  mode: TelemetryHudMode;
  collapsed: boolean;
  pos: { x: number; y: number };
  snapshot: TelemetrySnapshot | null;
  history: TelemetrySample[];
  liveStream: LiveStreamStats;
  selectedModel?: string;
  models?: ModelCard[];
  promptTokens?: number;
  agentMode?: AgentMode;
  orchestratorModel?: string;
  onToggleMode: () => void;
  onToggleCollapsed: () => void;
  onChangePos: (pos: { x: number; y: number }) => void;
  onOpenFullPage: () => void;
  onClose: () => void;
}

function fmtGb(bytes: number): string {
  return `${(bytes / 1073741824).toFixed(1)}`;
}

function fmtTok(n: number): string {
  if (n >= 1000) return `${(n / 1024).toFixed(n >= 10240 ? 0 : 1)}K`;
  return String(n);
}

function MiniBar({ label, valText, pct, tone = "accent" }: {
  label: string;
  valText: string;
  pct: number;
  tone?: "accent" | "ok" | "warn";
}) {
  const clamped = Math.max(0, Math.min(100, pct));
  const color =
    clamped >= 88
      ? "bg-[var(--danger)]"
      : tone === "ok"
        ? "bg-[var(--ok)]"
        : tone === "warn" || clamped >= 72
          ? "bg-[var(--warn)]"
          : "bg-[var(--accent)]";
  return (
    <div className="space-y-0.5">
      <div className="flex items-center justify-between font-mono text-[10px] text-[var(--muted)]">
        <span className="truncate">{label}</span>
        <span className="tabular-nums text-[var(--text-2)]">{valText}</span>
      </div>
      <div className="h-1.5 w-full overflow-hidden rounded-full bg-[var(--surface-2)]">
        <div
          className={`h-full rounded-full transition-[width] duration-300 motion-reduce:transition-none ${color}`}
          style={{ width: `${clamped}%` }}
        />
      </div>
    </div>
  );
}

export function TelemetryHud({
  lang,
  mode,
  collapsed,
  pos,
  snapshot,
  history,
  liveStream,
  selectedModel = "",
  models = [],
  promptTokens = 0,
  agentMode = "direct",
  orchestratorModel = "",
  onToggleMode,
  onToggleCollapsed,
  onChangePos,
  onOpenFullPage,
  onClose,
}: TelemetryHudProps) {
  const ru = lang !== "en";
  const gradId = useId().replace(/[:]/g, "_");
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null);

  useEffect(() => {
    if (mode !== "floating" || typeof window === "undefined") return;
    const clampPos = () => {
      const maxX = Math.max(16, window.innerWidth - 280);
      const maxY = Math.max(16, window.innerHeight - 120);
      const nx = Math.max(8, Math.min(maxX, pos.x));
      const ny = Math.max(8, Math.min(maxY, pos.y));
      if (nx !== pos.x || ny !== pos.y) {
        onChangePos({ x: nx, y: ny });
      }
    };
    clampPos();
    window.addEventListener("resize", clampPos);
    return () => window.removeEventListener("resize", clampPos);
  }, [mode, pos.x, pos.y, onChangePos]);

  const eng = snapshot?.engine;
  const lr = eng?.last_request;
  const kv = eng?.kv;
  const gpu0 = snapshot?.gpus?.[0];
  const sys = snapshot?.system;

  const activeModelId =
    liveStream.active && liveStream.modelId
      ? liveStream.modelId
      : agentMode === "orchestrator" && orchestratorModel
        ? orchestratorModel
        : selectedModel || "";
  const activeCard = models.find((m) => m.id === activeModelId);
  const isApiModel = Boolean(activeModelId.startsWith("api:") || activeCard?.backend?.startsWith("api:"));
  const apiStats = isApiModel ? snapshot?.models_metrics?.[activeModelId] : undefined;
  const isLiveOnActive = liveStream.active && (!liveStream.modelId || liveStream.modelId === activeModelId);
  const hasRecentLiveForActive = !liveStream.active && liveStream.modelId === activeModelId && liveStream.tps > 0;

  const displayTps = isApiModel
    ? isLiveOnActive
      ? liveStream.tps
      : apiStats?.decode_tok_s || (hasRecentLiveForActive ? liveStream.tps : 0)
    : liveStream.active
      ? liveStream.tps
      : lr?.decode_tok_s || 0;

  const displayTokens = isApiModel
    ? isLiveOnActive
      ? liveStream.tokens
      : apiStats?.generated_tokens || (hasRecentLiveForActive ? liveStream.tokens : 0)
    : liveStream.active
      ? liveStream.tokens
      : lr?.generated_tokens || 0;

  const displayTtft = isApiModel
    ? isLiveOnActive
      ? liveStream.ttftS
      : apiStats?.ttft_s && apiStats.ttft_s > 0
        ? apiStats.ttft_s
        : hasRecentLiveForActive
          ? liveStream.ttftS
          : null
    : liveStream.active
      ? liveStream.ttftS
      : lr?.ttft_s || null;

  const kvUsed = isApiModel ? apiStats?.prompt_tokens || promptTokens || 0 : kv?.used_tokens || 0;
  const kvMax = isApiModel ? apiStats?.context_max || activeCard?.context?.max || 524288 : kv?.max_tokens || 524288;
  const kvPct = kvMax > 0 ? Math.min(100, (kvUsed / kvMax) * 100) : 0;

  const activeDisplayName = isApiModel
    ? activeCard?.label || activeModelId.replace(/^api:/, "")
    : eng?.model || activeCard?.label || "seppia / HUD";

  const apiProviderShort = isApiModel
    ? `${(activeCard?.label || activeModelId.replace(/^api:/, "")).split("·")[0].trim()} · API`
    : eng?.drafter?.kind && eng.drafter.kind !== "none"
      ? `${eng.drafter.kind}${lr?.spec_tokens_per_round ? ` ×${lr.spec_tokens_per_round.toFixed(1)}` : ""}`
      : eng?.backend || "engine";

  const sparkPaths = useMemo(() => {
    const vals = isApiModel
      ? (apiStats?.tps_history || []).slice(-28).map((s) => s.tps || 0)
      : history.slice(-28).map((s) => s.tps || 0);
    if (isLiveOnActive && liveStream.tps > 0) vals.push(liveStream.tps);
    if (vals.length < 2) {
      return { line: "", area: "" };
    }
    const W = 216;
    const H = 38;
    const maxV = Math.max(10, ...vals);
    const pts = vals.map((v, i) => {
      const x = (i / (vals.length - 1)) * W;
      const y = H - Math.max(2, (v / maxV) * (H - 4));
      return [x.toFixed(1), y.toFixed(1)] as const;
    });
    const line = pts.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x},${y}`).join(" ");
    const area = `${line} L${W},${H} L0,${H} Z`;
    return { line, area };
  }, [isApiModel, apiStats?.tps_history, history, isLiveOnActive, liveStream.tps]);

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (mode !== "floating") return;
    if ((e.target as HTMLElement).closest("button")) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    dragRef.current = { startX: e.clientX, startY: e.clientY, origX: pos.x, origY: pos.y };
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragRef.current || mode !== "floating") return;
    const dx = e.clientX - dragRef.current.startX;
    const dy = e.clientY - dragRef.current.startY;
    const maxX = typeof window !== "undefined" ? Math.max(16, window.innerWidth - 280) : 1000;
    const maxY = typeof window !== "undefined" ? Math.max(16, window.innerHeight - 120) : 700;
    onChangePos({
      x: Math.max(8, Math.min(maxX, Math.round(dragRef.current.origX + dx))),
      y: Math.max(8, Math.min(maxY, Math.round(dragRef.current.origY + dy))),
    });
  };

  const handlePointerUp = () => {
    dragRef.current = null;
  };

  const statusTone = isLiveOnActive || (!isApiModel && (eng?.queue?.running || 0) > 0)
    ? "bg-amber-400"
    : (isApiModel ? (activeCard ? activeCard.online : true) : eng?.online)
      ? "bg-[var(--ok)]"
      : "bg-[var(--muted)]";

  if (mode === "floating" && collapsed) {
    return (
      <div
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        style={{ left: `${pos.x}px`, top: `${pos.y}px` }}
        className="fixed z-40 flex touch-none select-none items-center gap-2 rounded-full border border-[var(--border-strong)] bg-[var(--surface)]/95 px-3 py-1.5 font-mono text-xs shadow-xl backdrop-blur-md"
      >
        <span className={`h-2 w-2 rounded-full ${statusTone}`} />
        <span className="cursor-move font-semibold tabular-nums text-[var(--text)]">
          {displayTps > 0 ? `${displayTps.toFixed(1)} tok/s` : "seppia"}
        </span>
        {gpu0?.temp_c != null && (
          <span className="text-[var(--muted)]">· {Math.round(gpu0.temp_c)}°C</span>
        )}
        <button
          type="button"
          onClick={onToggleCollapsed}
          title={ru ? "Развернуть HUD" : "Expand HUD"}
          className="cursor-pointer rounded p-0.5 text-[var(--muted)] hover:text-[var(--text)]"
        >
          <ChevronDown className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={onClose}
          title={ru ? "Скрыть HUD" : "Hide HUD"}
          className="cursor-pointer rounded p-0.5 text-[var(--muted)] hover:text-[var(--danger)]"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  const cardBody = (
    <div className="space-y-2.5 p-3">
      {/* Header / Drag handle */}
      <div
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        className={`flex items-center justify-between gap-1.5 ${
          mode === "floating" ? "cursor-move touch-none select-none" : ""
        }`}
      >
        <div className="flex min-w-0 items-center gap-1.5">
          <span className={`h-2 w-2 shrink-0 rounded-full ${statusTone}`} />
          <span className="truncate font-mono text-[11px] font-semibold text-[var(--text)]" title={activeDisplayName}>
            {activeDisplayName}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            onClick={onToggleMode}
            title={
              mode === "docked"
                ? ru
                  ? "Открепить (свободное перемещение)"
                  : "Undock (free floating HUD)"
                : ru
                  ? "Закрепить в левой панели"
                  : "Dock to left sidebar"
            }
            className="cursor-pointer rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
          >
            {mode === "docked" ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
          </button>
          <button
            type="button"
            onClick={onOpenFullPage}
            title={ru ? "Полный монитор и графики" : "Full server monitor"}
            className="cursor-pointer rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
          >
            <ExternalLink className="h-3.5 w-3.5" />
          </button>
          {mode === "floating" && (
            <button
              type="button"
              onClick={onToggleCollapsed}
              title={ru ? "Свернуть в пилюлю" : "Collapse to pill"}
              className="cursor-pointer rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
            >
              <ChevronUp className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            title={ru ? "Скрыть виджет" : "Hide widget"}
            className="cursor-pointer rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--danger)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>

      {/* Decode hero + Sparkline (Seppia style) */}
      <div className="rounded-lg border border-[var(--border)] bg-[var(--surface-2)]/75 p-2">
        <div className="flex items-baseline justify-between">
          <div className="flex items-baseline gap-1 font-mono tabular-nums">
            <span className="text-xl font-bold text-[var(--accent)]">
              {displayTps > 0 ? displayTps.toFixed(1) : "—"}
            </span>
            <span className="text-[10px] text-[var(--muted)]">tok/s</span>
          </div>
          <span className="font-mono text-[10px] text-[var(--muted)]">
            {apiProviderShort}
          </span>
        </div>

        <svg viewBox="0 0 216 38" preserveAspectRatio="none" className="mt-1 h-8 w-full overflow-visible">
          <defs>
            <linearGradient id={gradId} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="var(--accent)" stopOpacity="0.28" />
              <stop offset="100%" stopColor="var(--accent)" stopOpacity="0" />
            </linearGradient>
          </defs>
          {sparkPaths.area && <path d={sparkPaths.area} fill={`url(#${gradId})`} />}
          {sparkPaths.line && (
            <path
              d={sparkPaths.line}
              fill="none"
              stroke="var(--accent)"
              strokeWidth="1.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          )}
        </svg>

        <div className="mt-1 flex items-center justify-between font-mono text-[10px] tabular-nums text-[var(--muted)]">
          <span>tok: {displayTokens > 0 ? displayTokens : "—"}</span>
          <span>ttft: {displayTtft !== null && displayTtft > 0 ? `${displayTtft.toFixed(2)}s` : "—"}</span>
          <span>
            {isApiModel ? "ctx" : "kv"}: {fmtTok(kvUsed)}/{fmtTok(kvMax)}
          </span>
        </div>
      </div>

      {/* Hardware & System bars */}
      <div className="space-y-1.5">
        <MiniBar
          label={isApiModel ? (ru ? "Контекст API" : "API Context") : `KV ${kv?.format || "512K"}`}
          valText={`${kvPct.toFixed(1)}%`}
          pct={kvPct}
          tone="ok"
        />
        {gpu0 ? (
          <>
            <MiniBar
              label={`GPU 0 ${gpu0.name.replace("NVIDIA GeForce ", "")}`}
              valText={`${fmtGb(gpu0.used_mib * 1048576)}/${fmtGb(gpu0.total_mib * 1048576)}G`}
              pct={gpu0.total_mib > 0 ? (gpu0.used_mib / gpu0.total_mib) * 100 : 0}
            />
            {(gpu0.util_pct != null || gpu0.temp_c != null) && (
              <div className="flex items-center justify-between font-mono text-[10px] tabular-nums text-[var(--muted)]">
                <span>util: {gpu0.util_pct != null ? `${Math.round(gpu0.util_pct)}%` : "—"}</span>
                <span>{gpu0.power_w != null ? `${Math.round(gpu0.power_w)}W` : "—"}</span>
                <span>{gpu0.temp_c != null ? `${Math.round(gpu0.temp_c)}°C` : "—"}</span>
              </div>
            )}
          </>
        ) : (
          <div className="flex items-center gap-1.5 font-mono text-[10px] text-[var(--muted)]">
            <Activity className="h-3 w-3" />
            <span>{ru ? "Нет локального GPU" : "No local GPU detected"}</span>
          </div>
        )}
        {sys && sys.ram_total_bytes > 0 && (
          <MiniBar
            label={sys.cpu_pct != null ? `CPU ${sys.cpu_pct.toFixed(0)}% · RAM` : "RAM"}
            valText={`${fmtGb(sys.ram_used_bytes)}/${fmtGb(sys.ram_total_bytes)}G`}
            pct={(sys.ram_used_bytes / sys.ram_total_bytes) * 100}
            tone="ok"
          />
        )}
      </div>
    </div>
  );

  if (mode === "floating") {
    return (
      <div
        style={{ left: `${pos.x}px`, top: `${pos.y}px` }}
        className="fixed z-40 w-[264px] rounded-2xl border border-[var(--border-strong)] bg-[var(--surface)]/95 shadow-2xl backdrop-blur-md"
      >
        {cardBody}
      </div>
    );
  }

  return (
    <div className="mx-2 mb-2 overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface)] shadow-xs">
      {cardBody}
    </div>
  );
}
