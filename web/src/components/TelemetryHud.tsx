"use client";

import React, { useEffect, useId, useMemo, useRef } from "react";
import {
  Activity,
  ChevronDown,
  ChevronUp,
  LayoutGrid,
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
import { workingContextTokens } from "@/lib/model-context";
import { useRuntimeStore } from "@/store/runtime";

interface TelemetryHudProps {
  lang: UiLang;
  mode: TelemetryHudMode;
  collapsed: boolean;
  pos: { x: number; y: number };
  snapshot?: TelemetrySnapshot | null;
  history?: TelemetrySample[];
  liveStream?: LiveStreamStats;
  selectedModel?: string;
  models?: ModelCard[];
  promptTokens?: number;
  platformContext?: number;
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
          className={`h-full w-full origin-left rounded-full transition-transform duration-300 motion-reduce:transition-none ${color}`}
          style={{ transform: `scaleX(${clamped / 100})` }}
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
  snapshot: snapshotProp,
  history: historyProp,
  liveStream: liveStreamProp,
  selectedModel = "",
  models = [],
  promptTokens = 0,
  platformContext,
  agentMode = "direct",
  orchestratorModel = "",
  onToggleMode,
  onToggleCollapsed,
  onChangePos,
  onOpenFullPage,
  onClose,
}: TelemetryHudProps) {
  const storeSnapshot = useRuntimeStore((s) => s.telemetrySnapshot);
  const storeHistory = useRuntimeStore((s) => s.telemetryHistory);
  const storeLiveStream = useRuntimeStore((s) => s.liveStream);
  const snapshot = snapshotProp !== undefined ? snapshotProp : storeSnapshot;
  const history = historyProp !== undefined ? historyProp : storeHistory;
  const liveStream = liveStreamProp !== undefined ? liveStreamProp : storeLiveStream;
  const ru = lang !== "en";
  const gradId = useId().replace(/[:]/g, "_");
  const cardRef = useRef<HTMLDivElement>(null);
  const dragRef = useRef<{ startX: number; startY: number; origX: number; origY: number } | null>(null);
  const gpusCount = snapshot?.gpus?.length || 0;

  useEffect(() => {
    if (mode !== "floating" || typeof window === "undefined") return;
    const clampPos = () => {
      if (!Number.isFinite(pos.x) || !Number.isFinite(pos.y)) {
        onChangePos({ x: 24, y: 84 });
        return;
      }
      // Floating HUD is hidden on <lg; never overwrite desktop coordinates during mobile resize.
      if (window.innerWidth < 1024) return;
      const rectW = cardRef.current?.offsetWidth || (collapsed ? 190 : 264);
      const rectH = cardRef.current?.offsetHeight || (collapsed ? 42 : 360);
      const maxX = Math.max(8, window.innerWidth - rectW - 8);
      const maxY = Math.max(8, window.innerHeight - rectH - 8);
      const nx = Math.max(8, Math.min(maxX, pos.x));
      const ny = Math.max(8, Math.min(maxY, pos.y));
      if (nx !== pos.x || ny !== pos.y) {
        onChangePos({ x: nx, y: ny });
      }
    };
    clampPos();
    window.addEventListener("resize", clampPos);
    return () => window.removeEventListener("resize", clampPos);
  }, [mode, collapsed, gpusCount, pos.x, pos.y, onChangePos]);

  const eng = snapshot?.engine;
  const gpus = snapshot?.gpus || [];
  const sys = snapshot?.system;

  const activeModelId =
    liveStream.active && liveStream.modelId
      ? liveStream.modelId
      : agentMode === "orchestrator" && orchestratorModel
        ? orchestratorModel
        : selectedModel || "";
  const activeCard = models.find((m) => m.id === activeModelId);
  const isApiModel = Boolean(activeModelId.startsWith("api:") || activeCard?.backend?.startsWith("api:"));
  const engineMatches = Boolean(eng?.online && (eng.model_id || eng.model) === activeModelId);
  const lr = engineMatches ? eng?.last_request : undefined;
  const kv = engineMatches && eng?.kv.max_tokens ? eng.kv : undefined;
  const modelStats = snapshot?.models_metrics?.[activeModelId];
  const isLiveOnActive = liveStream.active && liveStream.modelId === activeModelId;
  const displayTps = isLiveOnActive ? liveStream.tps : modelStats?.decode_tok_s || lr?.decode_tok_s || 0;
  const displayTokens = isLiveOnActive ? liveStream.tokens : modelStats?.generated_tokens || lr?.generated_tokens || 0;
  const displayTtft = isLiveOnActive ? liveStream.ttftS : modelStats?.ttft_s || lr?.ttft_s || null;

  const ctxUsed = isLiveOnActive ? promptTokens : modelStats?.prompt_tokens || lr?.prompt_tokens || 0;
  const ctxMax = workingContextTokens(activeCard, modelStats?.context_max, platformContext);
  const ctxPct = ctxMax > 0 ? Math.min(100, (ctxUsed / ctxMax) * 100) : 0;

  const activeDisplayName = activeCard?.label || (engineMatches ? eng?.model : undefined) || activeModelId.replace(/^api:/, "") || (ru ? "Телеметрия" : "Telemetry");

  const apiProviderShort = isApiModel
    ? `${(activeCard?.label || activeModelId.replace(/^api:/, "")).split("·")[0].trim()} · API`
    : engineMatches && eng?.drafter?.kind && eng.drafter.kind !== "none"
      ? `${eng.drafter.kind}${lr?.spec_tokens_per_round ? ` ×${lr.spec_tokens_per_round.toFixed(1)}` : ""}`
      : (engineMatches ? eng?.backend : undefined) || activeCard?.backend || "—";

  const sparkPaths = useMemo(() => {
    const vals = (modelStats?.tps_history?.length
      ? modelStats.tps_history
      : history.filter((s) => s.modelId === activeModelId && s.tps > 0)
    ).slice(-28).map((s) => s.tps);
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
  }, [activeModelId, modelStats?.tps_history, history, isLiveOnActive, liveStream.tps]);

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
    const rectW = cardRef.current?.offsetWidth || (collapsed ? 190 : 264);
    const rectH = cardRef.current?.offsetHeight || (collapsed ? 42 : 360);
    const maxX = typeof window !== "undefined" ? Math.max(8, window.innerWidth - rectW - 8) : 1000;
    const maxY = typeof window !== "undefined" ? Math.max(8, window.innerHeight - rectH - 8) : 700;
    onChangePos({
      x: Math.max(8, Math.min(maxX, Math.round(dragRef.current.origX + dx))),
      y: Math.max(8, Math.min(maxY, Math.round(dragRef.current.origY + dy))),
    });
  };

  const handlePointerUp = () => {
    dragRef.current = null;
  };

  const clampHudPos = (nx: number, ny: number) => {
    const rectW = cardRef.current?.offsetWidth || (collapsed ? 190 : 264);
    const rectH = cardRef.current?.offsetHeight || (collapsed ? 42 : 360);
    const maxX = typeof window !== "undefined" ? Math.max(8, window.innerWidth - rectW - 8) : 1000;
    const maxY = typeof window !== "undefined" ? Math.max(8, window.innerHeight - rectH - 8) : 700;
    return {
      x: Math.max(8, Math.min(maxX, Math.round(nx))),
      y: Math.max(8, Math.min(maxY, Math.round(ny))),
    };
  };

  const cycleFloatingCorner = () => {
    if (typeof window === "undefined") return;
    const rectW = cardRef.current?.offsetWidth || (collapsed ? 190 : 264);
    const rectH = cardRef.current?.offsetHeight || (collapsed ? 42 : 360);
    const corners = [
      { x: Math.max(16, window.innerWidth - rectW - 20), y: 72 },
      { x: Math.max(16, window.innerWidth - rectW - 20), y: Math.max(72, window.innerHeight - rectH - 20) },
      { x: 24, y: Math.max(72, window.innerHeight - rectH - 20) },
      { x: 24, y: 72 },
    ];
    let nearest = 0;
    let bestDist = Infinity;
    for (let i = 0; i < corners.length; i++) {
      const d = Math.hypot(pos.x - corners[i].x, pos.y - corners[i].y);
      if (d < bestDist) {
        bestDist = d;
        nearest = i;
      }
    }
    const next = corners[(nearest + 1) % corners.length];
    onChangePos(clampHudPos(next.x, next.y));
  };

  const handleDragKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (mode !== "floating") return;
    if ((e.target as HTMLElement).closest("button")) return;
    const step = e.shiftKey ? 64 : 24;
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      onChangePos(clampHudPos(pos.x - step, pos.y));
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      onChangePos(clampHudPos(pos.x + step, pos.y));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      onChangePos(clampHudPos(pos.x, pos.y - step));
    } else if (e.key === "ArrowDown") {
      e.preventDefault();
      onChangePos(clampHudPos(pos.x, pos.y + step));
    }
  };

  const statusTone = isLiveOnActive || (engineMatches && (eng?.queue?.running || 0) > 0)
    ? "bg-amber-400"
    : (activeCard?.online || engineMatches)
      ? "bg-[var(--ok)]"
      : "bg-[var(--muted)]";

  if (mode === "floating" && collapsed) {
    return (
      <div
        ref={cardRef}
        tabIndex={0}
        role="group"
        aria-label={ru ? "Позиция HUD телеметрии (клавиши курсора для сдвига)" : "Telemetry HUD position (use arrow keys to nudge)"}
        onKeyDown={handleDragKeyDown}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        style={{ left: `${pos.x}px`, top: `${pos.y}px` }}
        className="fixed z-30 flex touch-none select-none items-center gap-2 rounded-full border border-[var(--border-strong)] bg-[var(--surface)]/95 px-3 py-1.5 font-mono text-xs shadow-xl backdrop-blur-md"
      >
        <span className={`h-2 w-2 rounded-full ${statusTone}`} />
        <span className="cursor-move font-semibold tabular-nums text-[var(--text)]">
          {displayTps > 0 ? `${displayTps.toFixed(1)} tok/s` : apiProviderShort}
        </span>
        <button
          type="button"
          onClick={cycleFloatingCorner}
          aria-label={ru ? "Переместить HUD в другой угол" : "Move HUD to next corner"}
          title={ru ? "Переместить HUD в другой угол" : "Move HUD to next corner"}
          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--accent)]"
        >
          <LayoutGrid className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={onToggleCollapsed}
          aria-label={ru ? "Развернуть HUD" : "Expand HUD"}
          title={ru ? "Развернуть HUD" : "Expand HUD"}
          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--text)]"
        >
          <ChevronDown className="h-3.5 w-3.5" />
        </button>
        <button
          type="button"
          onClick={onClose}
          aria-label={ru ? "Скрыть HUD" : "Hide HUD"}
          title={ru ? "Скрыть HUD" : "Hide HUD"}
          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--danger)]"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
    );
  }

  if (mode === "docked" && collapsed) {
    return (
      <div className="mx-2 mb-2 flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)]/70 px-2.5 py-1.5 font-mono text-xs">
        <div className="flex min-w-0 items-center gap-1.5">
          <span className={`h-2 w-2 shrink-0 rounded-full ${statusTone}`} />
          <span className="truncate font-semibold tabular-nums text-[var(--text)]">
            {displayTps > 0 ? `${displayTps.toFixed(1)} tok/s` : apiProviderShort}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-0.5">
          <button
            type="button"
            onClick={onToggleMode}
            title={ru ? "Открепить (свободное перемещение)" : "Undock (free floating HUD)"}
            aria-label={ru ? "Открепить HUD" : "Undock HUD"}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--accent)]"
          >
            <PinOff className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={onToggleCollapsed}
            title={ru ? "Развернуть HUD" : "Expand HUD"}
            aria-label={ru ? "Развернуть HUD" : "Expand HUD"}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--text)]"
          >
            <ChevronUp className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={onClose}
            title={ru ? "Скрыть HUD" : "Hide HUD"}
            aria-label={ru ? "Скрыть HUD" : "Hide HUD"}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--danger)]"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
    );
  }

  const cardBody = (
    <div className="space-y-2.5 p-3">
      {/* Header / Drag handle */}
      <div
        tabIndex={mode === "floating" ? 0 : undefined}
        role={mode === "floating" ? "group" : undefined}
        aria-label={
          mode === "floating"
            ? ru
              ? "Перемещение HUD телеметрии (клавиши курсора)"
              : "Move Telemetry HUD (use arrow keys)"
            : undefined
        }
        onKeyDown={handleDragKeyDown}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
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
          {mode === "floating" && (
            <button
              type="button"
              onClick={cycleFloatingCorner}
              aria-label={ru ? "Переместить HUD в другой угол" : "Move HUD to next corner"}
              title={ru ? "Переместить HUD в другой угол" : "Move HUD to next corner"}
              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
            >
              <LayoutGrid className="h-3.5 w-3.5" />
            </button>
          )}
          <button
            type="button"
            onClick={onToggleMode}
            aria-label={
              mode === "docked"
                ? ru
                  ? "Открепить HUD"
                  : "Undock HUD"
                : ru
                  ? "Закрепить HUD"
                  : "Dock HUD"
            }
            title={
              mode === "docked"
                ? ru
                  ? "Открепить (свободное перемещение)"
                  : "Undock (free floating HUD)"
                : ru
                  ? "Закрепить в левой панели"
                  : "Dock to left sidebar"
            }
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
          >
            {mode === "docked" ? <PinOff className="h-3.5 w-3.5" /> : <Pin className="h-3.5 w-3.5" />}
          </button>
          <button
            type="button"
            onClick={onOpenFullPage}
            aria-label={ru ? "Полный монитор и графики" : "Full server monitor"}
            title={ru ? "Полный монитор и графики" : "Full server monitor"}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
          >
            <Activity className="h-3.5 w-3.5" />
          </button>
          <button
            type="button"
            onClick={onToggleCollapsed}
            title={ru ? "Свернуть HUD" : "Collapse HUD"}
            aria-label={ru ? "Свернуть HUD" : "Collapse HUD"}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
          >
            {mode === "docked" ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
          </button>
          <button
            type="button"
            onClick={onClose}
            aria-label={ru ? "Скрыть виджет телеметрии" : "Hide telemetry widget"}
            title={ru ? "Скрыть виджет" : "Hide widget"}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--danger)]"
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

        <svg viewBox="0 0 216 38" preserveAspectRatio="none" className={`mt-1 w-full overflow-visible ${mode === "docked" ? "h-6" : "h-8"}`}>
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
          {ctxMax > 0 && <span>ctx {fmtTok(ctxUsed)}/{fmtTok(ctxMax)}</span>}
        </div>
      </div>

      {/* Hardware & System bars */}
      <div className="space-y-1.5">
        {ctxMax > 0 && <MiniBar
          label={ru ? "Рабочий контекст" : "Working context"}
          valText={`${ctxPct.toFixed(1)}%`}
          pct={ctxPct}
          tone="ok"
        />}
        {kv && <MiniBar
          label={["KV", kv.format].filter(Boolean).join(" ")}
          valText={`${fmtTok(kv.used_tokens)}/${fmtTok(kv.max_tokens)}`}
          pct={(kv.used_tokens / kv.max_tokens) * 100}
          tone="ok"
        />}
        {gpus.length ? (
          <div className="max-h-[min(35vh,360px)] space-y-2 overflow-y-auto overscroll-contain">
            {gpus.map((gpu) => <div key={gpu.index}>
            <MiniBar
              label={`GPU ${gpu.index} ${gpu.name.replace(/^NVIDIA GeForce /, "")}`}
              valText={`${fmtGb(gpu.used_mib * 1048576)}/${fmtGb(gpu.total_mib * 1048576)}G`}
              pct={gpu.total_mib > 0 ? (gpu.used_mib / gpu.total_mib) * 100 : 0}
            />
            {(gpu.util_pct != null || gpu.temp_c != null || gpu.power_w != null) && (
              <div className="flex items-center justify-between font-mono text-[10px] tabular-nums text-[var(--muted)]">
                <span>{ru ? "Загрузка" : "Load"} {gpu.util_pct != null ? `${Math.round(gpu.util_pct)}%` : "—"}</span>
                <span>{gpu.power_w != null ? `${Math.round(gpu.power_w)} W` : "—"}</span>
                <span>{gpu.temp_c != null ? `${Math.round(gpu.temp_c)} °C` : "—"}</span>
              </div>
            )}
            </div>)}
          </div>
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
        ref={cardRef}
        style={{ left: `${pos.x}px`, top: `${pos.y}px` }}
        className="fixed z-30 w-[264px] rounded-2xl border border-[var(--border-strong)] bg-[var(--surface)]/95 shadow-2xl backdrop-blur-md"
      >
        {cardBody}
      </div>
    );
  }

  return (
    <div className="mx-2 mb-2 max-h-[32vh] overflow-y-auto overscroll-contain rounded-xl border border-[var(--border)] bg-[var(--surface)] shadow-xs">
      {cardBody}
    </div>
  );
}
