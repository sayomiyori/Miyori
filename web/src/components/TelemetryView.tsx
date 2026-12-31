"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  Activity,
  Copy,
  Cpu,
  Database,
  HardDrive,
  Maximize2,
  MessageSquare,
  Pause,
  Play,
  RefreshCw,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import type {
  LiveStreamStats,
  TelemetrySample,
  TelemetrySnapshot,
  UiLang,
} from "@/lib/types";
import { copyText } from "@/lib/clipboard";
import { usePrefsStore } from "@/store/prefs";
import { useRuntimeStore } from "@/store/runtime";

interface TelemetryViewProps {
  lang: UiLang;
  snapshot?: TelemetrySnapshot | null;
  history?: TelemetrySample[];
  liveStream?: LiveStreamStats;
  paused?: boolean;
  onTogglePaused?: () => void;
  onRefreshNow: () => Promise<void>;
  standalone?: boolean;
  onBackToChat?: () => void;
  onOpenSettings?: () => void;
}

function fmtGb(bytes: number): string {
  return (bytes / 1073741824).toFixed(1);
}

export function TelemetryView({
  lang,
  snapshot: snapshotProp,
  history: historyProp,
  liveStream: liveStreamProp,
  paused: pausedProp,
  onTogglePaused: onTogglePausedProp,
  onRefreshNow,
  standalone = false,
  onBackToChat,
  onOpenSettings,
}: TelemetryViewProps) {
  const storeSnapshot = useRuntimeStore((s) => s.telemetrySnapshot);
  const storeHistory = useRuntimeStore((s) => s.telemetryHistory);
  const storeLiveStream = useRuntimeStore((s) => s.liveStream);
  const storePaused = useRuntimeStore((s) => s.telemetryPaused);
  const storeTogglePaused = useRuntimeStore((s) => s.toggleTelemetryPaused);
  const snapshot = snapshotProp !== undefined ? snapshotProp : storeSnapshot;
  const history = historyProp !== undefined ? historyProp : storeHistory;
  const liveStream = liveStreamProp !== undefined ? liveStreamProp : storeLiveStream;
  const paused = pausedProp !== undefined ? pausedProp : storePaused;
  const onTogglePaused = onTogglePausedProp ?? storeTogglePaused;
  const ru = lang !== "en";
  const prefs = usePrefsStore();
  const [showGrafana, setShowGrafana] = useState(Boolean(prefs.grafanaEmbedUrl));
  const prevGrafanaRef = useRef(prefs.grafanaEmbedUrl);

  useEffect(() => {
    const prev = (prevGrafanaRef.current || "").trim();
    const cur = (prefs.grafanaEmbedUrl || "").trim();
    prevGrafanaRef.current = prefs.grafanaEmbedUrl;
    if (!prev && cur) {
      setShowGrafana(true);
    }
  }, [prefs.grafanaEmbedUrl]);

  const eng = snapshot?.engine;
  const lr = eng?.last_request;
  const kv = eng?.kv;
  const sys = snapshot?.system;
  const gpus = snapshot?.gpus || [];
  const ctx = snapshot?.ctx_vault;
  const engineHistory = history.filter((sample) => sample.modelId === eng?.model_id && sample.tps > 0);

  const liveModelMatches = liveStream.active && liveStream.modelId === (eng?.model_id || eng?.model);
  const currentTps = liveModelMatches ? liveStream.tps : lr?.decode_tok_s || 0;
  const kvPct = kv && kv.max_tokens > 0 ? Math.min(100, (kv.used_tokens / kv.max_tokens) * 100) : 0;

  const vramChartData = gpus.map((g) => ({
    name: `GPU ${g.index}`,
    usedGb: Number((g.used_mib / 1024).toFixed(2)),
    freeGb: Number((Math.max(0, g.total_mib - g.used_mib) / 1024).toFixed(2)),
    util: g.util_pct ?? 0,
    temp: g.temp_c ?? 0,
  }));

  const safeGrafanaUrl =
    prefs.grafanaEmbedUrl && /^https?:\/\//i.test(prefs.grafanaEmbedUrl.trim())
      ? prefs.grafanaEmbedUrl.trim()
      : "";

  const copyPromConfig = async () => {
    const origin = typeof window !== "undefined" ? window.location.origin : "http://127.0.0.1:8775";
    const scheme = origin.startsWith("https") ? "https" : "http";
    const snippet = [
      "scrape_configs:",
      "  - job_name: 'miyori-telemetry'",
      "    metrics_path: '/agent/api/telemetry/prometheus'",
      `    scheme: '${scheme}'`,
      `    static_configs: [{ targets: ['${origin.replace(/^https?:\/\//, "")}'] }]`,
      "    authorization:",
      "      credentials: '<MIYORI_PASS>'",
    ].join("\n");
    const ok = await copyText(snippet);
    if (ok) {
      toast.success(ru ? "Prometheus конфиг скопирован" : "Prometheus config copied");
    } else {
      toast.error(ru ? "Не удалось скопировать в буфер обмена" : "Copy to clipboard failed");
    }
  };

  return (
    <div className="h-full overflow-y-auto bg-[var(--bg)] p-4 sm:p-6">
      <div className="mx-auto max-w-6xl space-y-5">
        {/* Top bar */}
        <div className="flex flex-wrap items-center justify-between gap-2.5">
          <div>
            <div className="flex items-center gap-2">
              {standalone && onBackToChat && (
                <button
                  type="button"
                  onClick={onBackToChat}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
                >
                  <MessageSquare className="h-3.5 w-3.5" />
                  <span>{ru ? "К чату" : "Back to Chat"}</span>
                </button>
              )}
              <h1 className="text-lg font-semibold text-[var(--text)] sm:text-xl">
                {ru ? "Мониторинг сервера и телеметрия" : "Live Server & Inference Telemetry"}
              </h1>
            </div>
            <p className="mt-0.5 font-mono text-xs text-[var(--muted)]">
              {snapshot?.hostname || "server"} · {eng?.model || "qwen4"} ·{" "}
              {eng?.online ? (ru ? "Движок онлайн" : "Engine online") : ru ? "Ожидание движка" : "Engine offline"}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {!standalone && (
              <a
                href="/?view=telemetry"
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
              >
                <Maximize2 className="h-3.5 w-3.5" />
                <span>{ru ? "Отдельное окно" : "Open Standalone"}</span>
              </a>
            )}
            <button
              type="button"
              onClick={copyPromConfig}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              <Copy className="h-3.5 w-3.5" />
              <span>Prometheus /metrics</span>
            </button>
            <button
              type="button"
              onClick={onTogglePaused}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              {paused ? <Play className="h-3.5 w-3.5 text-[var(--ok)]" /> : <Pause className="h-3.5 w-3.5" />}
              <span>{paused ? (ru ? "Пуск" : "Resume") : ru ? "Пауза" : "Pause"}</span>
            </button>
            <button
              type="button"
              onClick={() => void onRefreshNow()}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>{ru ? "Обновить" : "Refresh"}</span>
            </button>
          </div>
        </div>

        {/* Regression alert banner (>3% drop vs MIYORI_BASELINE_DECODE_TPS) */}
        {snapshot?.regression?.alert && (
          <div
            role="alert"
            className="miyori-card flex flex-wrap items-center justify-between gap-2 border border-[var(--danger)]/50 bg-[var(--accent-soft)] px-4 py-2.5 text-xs text-[var(--danger)]"
          >
            <div>
              <span className="font-semibold">
                {ru ? "Деградация скорости Decode > 3%:" : "Decode throughput regression > 3%:"}
              </span>{" "}
              <span className="font-mono">
                {snapshot.regression.current_tps.toFixed(1)} vs {snapshot.regression.baseline_tps.toFixed(1)} tok/s (-
                {snapshot.regression.regression_pct.toFixed(2)}%)
              </span>
            </div>
            <span className="font-mono text-[11px] opacity-80">miyori_direct_regression_alert=1</span>
          </div>
        )}

        {/* KPI cards */}
        <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center justify-between text-xs text-[var(--muted)]">
              <span>{ru ? "Скорость Decode" : "Decode Speed"}</span>
              <Zap className="h-3.5 w-3.5 text-[var(--accent)]" />
            </div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-[var(--text)]">
              {currentTps > 0 ? currentTps.toFixed(1) : "—"}{" "}
              <span className="text-xs font-normal text-[var(--muted)]">tok/s</span>
            </div>
            <div className="mt-1 font-mono text-[11px] text-[var(--muted)]">
              {eng?.drafter?.kind && eng.drafter.kind !== "none"
                ? `${eng.drafter.kind} · ${lr?.spec_tokens_per_round ? lr.spec_tokens_per_round.toFixed(2) + " tok/step" : "active"}`
                : eng?.backend || "seppia"}
            </div>
          </div>

          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center justify-between text-xs text-[var(--muted)]">
              <span>{ru ? "Prefill и TTFT" : "Prefill & TTFT"}</span>
              <Activity className="h-3.5 w-3.5 text-[#3b82f6]" />
            </div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-[var(--text)]">
              {lr?.ttft_s ? `${(lr.ttft_s * 1000).toFixed(0)} ms` : "—"}
            </div>
            <div className="mt-1 font-mono text-[11px] text-[var(--muted)]">
              prefill: {lr?.prefill_tok_s ? `${lr.prefill_tok_s.toFixed(0)} tok/s` : "—"}
            </div>
          </div>

          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center justify-between text-xs text-[var(--muted)]">
              <span>{["KV", kv?.format].filter(Boolean).join(" · ")}</span>
              <Cpu className="h-3.5 w-3.5 text-[var(--ok)]" />
            </div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-[var(--text)]">
              {kv?.max_tokens ? kvPct.toFixed(1) + "%" : "—"}
            </div>
            <div className="mt-1 font-mono text-[11px] text-[var(--muted)]">
              {kv?.max_tokens
                ? (kv.used_tokens.toLocaleString() + " / " + kv.max_tokens.toLocaleString() + " tok")
                : (ru ? "Движок не сообщает загрузку KV" : "KV usage unavailable from engine")}
            </div>
          </div>

          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-3.5">
            <div className="flex items-center justify-between text-xs text-[var(--muted)]">
              <span>FTS5 Context Vault</span>
              <Database className="h-3.5 w-3.5 text-[var(--warn)]" />
            </div>
            <div className="mt-1 font-mono text-2xl font-bold tabular-nums text-[var(--text)]">
              {ctx ? `${ctx.saved_pct.toFixed(0)}%` : "0%"}
            </div>
            <div className="mt-1 font-mono text-[11px] text-[var(--muted)]">
              {ru ? "сэкономлено" : "saved"}:{" "}
              {ctx ? `${(ctx.saved_bytes / 1024).toFixed(1)} KB (${ctx.sources} src)` : "0 KB"}
            </div>
          </div>
        </div>

        {/* Time-series Recharts */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text)]">
                {ru ? "Динамика скорости генерации (tok/s)" : "Decode Speed History (tok/s)"}
              </h2>
              <span className="font-mono text-[11px] text-[var(--muted)]">{history.length} pts</span>
            </div>
            <div className="h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={engineHistory} margin={{ top: 6, right: 10, left: 0, bottom: 2 }}>
                  <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
                  <XAxis dataKey="time" tick={{ fontSize: 10, fill: "var(--muted)" }} />
                  <YAxis tick={{ fontSize: 10, fill: "var(--muted)" }} width={40} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "var(--surface)",
                      borderColor: "var(--border-strong)",
                      borderRadius: "10px",
                      fontSize: "12px",
                      color: "var(--text)",
                    }}
                  />
                  <Area
                    type="monotone"
                    dataKey="tps"
                    name="Decode tok/s"
                    stroke="var(--accent)"
                    fill="var(--accent)"
                    fillOpacity={0.2}
                    strokeWidth={2}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4">
            <div className="mb-2 flex items-center justify-between">
              <h2 className="text-sm font-semibold text-[var(--text)]">
                {ru ? "Нагрузка GPU, CPU и RAM (%)" : "GPU, CPU & RAM Load (%)"}
              </h2>
            </div>
            <div className="h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={history} margin={{ top: 6, right: 10, left: 0, bottom: 2 }}>
                  <CartesianGrid stroke="var(--border)" strokeDasharray="3 3" />
                  <XAxis dataKey="time" tick={{ fontSize: 10, fill: "var(--muted)" }} />
                  <YAxis domain={[0, 100]} tick={{ fontSize: 10, fill: "var(--muted)" }} width={36} />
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
                  {gpus.map((gpu, index) => (
                    <Line key={gpu.index} type="monotone"
                      dataKey={(sample: TelemetrySample) => sample.gpuUtilPct[gpu.index] ?? null}
                      name={"GPU " + gpu.index + " %"} stroke="var(--accent)"
                      strokeDasharray={index ? (index + 2) + " 3" : undefined}
                      strokeWidth={2} dot={false} isAnimationActive={false} />
                  ))}
                  <Line type="monotone" dataKey="cpuPct" name="CPU %" stroke="#3b82f6" strokeWidth={2} dot={false} isAnimationActive={false} />
                  <Line type="monotone" dataKey="ramPct" name="RAM %" stroke="var(--ok)" strokeWidth={2} dot={false} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>

        {/* GPU VRAM Bar Chart + System Hardware Breakdown */}
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4">
            <h2 className="mb-2 text-sm font-semibold text-[var(--text)]">
              {ru ? "Распределение VRAM по видеокартам (GiB)" : "GPU VRAM Allocation (GiB)"}
            </h2>
            {vramChartData.length === 0 ? (
              <div className="flex h-52 items-center justify-center text-xs text-[var(--muted)]">
                {ru ? "Локальные GPU не обнаружены (`nvidia-smi` недоступен)" : "No local GPUs detected"}
              </div>
            ) : (
              <div className="h-56 w-full">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={vramChartData} margin={{ top: 6, right: 10, left: 0, bottom: 2 }}>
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
                    <Bar dataKey="usedGb" stackId="a" name={ru ? "Занято GiB" : "Used GiB"} fill="var(--accent)" radius={[0, 0, 0, 0]} />
                    <Bar dataKey="freeGb" stackId="a" name={ru ? "Свободно GiB" : "Free GiB"} fill="var(--border-strong)" radius={[6, 6, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}
          </div>

          <div className="miyori-card space-y-3 border border-[var(--border)] bg-[var(--surface)] p-4 text-xs">
            <h2 className="text-sm font-semibold text-[var(--text)]">
              {ru ? "Параметры узла и квантизации" : "Node & Quantization Profile"}
            </h2>
            <div className="space-y-2 font-mono text-[var(--text-2)]">
              <div className="flex justify-between gap-2 border-b border-[var(--border)] pb-1.5">
                <span className="text-[var(--muted)]">CPU</span>
                <span className="truncate">{sys?.cpu_name || "—"}</span>
              </div>
              <div className="flex justify-between gap-2 border-b border-[var(--border)] pb-1.5">
                <span className="text-[var(--muted)]">RAM / Swap</span>
                <span>
                  {sys ? `${fmtGb(sys.ram_used_bytes)} / ${fmtGb(sys.ram_total_bytes)} GiB` : "—"}
                  {sys?.swap_total_bytes ? ` (swap ${fmtGb(sys.swap_used_bytes)}G)` : ""}
                </span>
              </div>
              <div className="flex justify-between gap-2 border-b border-[var(--border)] pb-1.5">
                <span className="text-[var(--muted)]">{ru ? "Диск" : "Disk"}</span>
                <span className="inline-flex items-center gap-1">
                  <HardDrive className="h-3.5 w-3.5 text-[var(--muted)]" />
                  {sys?.disk ? `${fmtGb(sys.disk.free_bytes)} GiB free / ${fmtGb(sys.disk.total_bytes)} GiB` : "—"}
                </span>
              </div>
              <div className="flex justify-between gap-2 border-b border-[var(--border)] pb-1.5">
                <span className="text-[var(--muted)]">{ru ? "Точность" : "Precision"}</span>
                <span className="truncate">{eng?.precision || "—"}</span>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-[var(--muted)]">{ru ? "Очередь движка" : "Engine Queue"}</span>
                <div className="flex items-center gap-2 tabular-nums">
                  <span>{eng?.queue?.running || 0} {ru ? "в работе" : "running"}</span>
                  <span>{eng?.queue?.waiting || 0} {ru ? "в очереди" : "waiting"}</span>
                  <span>vision {eng?.has_vision ? (ru ? "вкл" : "on") : ru ? "выкл" : "off"}</span>
                </div>
              </div>
            </div>

            {gpus.length > 0 && (
              <div className="space-y-1.5 pt-1">
                {gpus.map((g) => (
                  <div
                    key={g.index}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[11px]"
                  >
                    <span className="font-semibold text-[var(--text)]">
                      GPU {g.index} · {g.name}
                    </span>
                    <span className="text-[var(--muted)]">
                      {g.util_pct != null ? `${Math.round(g.util_pct)}%` : "—"} · {g.used_mib}/{g.total_mib} MiB ·{" "}
                      {g.temp_c != null ? `${Math.round(g.temp_c)}°C` : "—"} ·{" "}
                      {g.power_w != null ? `${Math.round(g.power_w)}W` : "—"}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>

        {/* Optional Grafana / Beszel Embed */}
        <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] p-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h2 className="text-sm font-semibold text-[var(--text)]">
                {ru ? "Внешний дашборд (Grafana / Beszel / Netdata)" : "External Dashboard Embed (Grafana / Beszel)"}
              </h2>
              <p className="text-xs text-[var(--muted)]">
                {ru
                  ? "Опционально вставьте ссылку на ваш Grafana/Beszel/Netdata в Настройках или скрейпите /agent/api/telemetry/prometheus."
                  : "Optionally link your Grafana/Beszel URL in Settings or scrape /agent/api/telemetry/prometheus."}
              </p>
            </div>
            <div className="flex items-center gap-2">
              {onOpenSettings && (
                <button
                  type="button"
                  onClick={onOpenSettings}
                  className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
                >
                  {ru ? "Настроить URL" : "Configure URL"}
                </button>
              )}
              {safeGrafanaUrl && (
                <button
                  type="button"
                  onClick={() => setShowGrafana((v) => !v)}
                  className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-1 text-xs text-[var(--accent)]"
                >
                  {showGrafana ? (ru ? "Скрыть iframe" : "Hide iframe") : ru ? "Показать iframe" : "Show iframe"}
                </button>
              )}
            </div>
          </div>

          {safeGrafanaUrl && showGrafana && (
            <iframe
              title="External Telemetry Embed"
              src={safeGrafanaUrl}
              sandbox="allow-scripts allow-same-origin allow-forms"
              referrerPolicy="same-origin"
              className="mt-3 h-[440px] w-full rounded-xl border border-[var(--border)] bg-white"
            />
          )}
        </div>
      </div>
    </div>
  );
}
