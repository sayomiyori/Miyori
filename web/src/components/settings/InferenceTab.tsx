"use client";

import React, { useEffect, useState } from "react";
import { useShallow } from "zustand/react/shallow";
import { api } from "@/lib/api";
import type { CtxVaultStats } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

export function InferenceTab() {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      temperature: s.temperature,
      topP: s.topP,
      maxSteps: s.maxSteps,
      cachePrompt: s.cachePrompt,
      autoCompact: s.autoCompact,
      autoCompactThreshold: s.autoCompactThreshold,
      ctxExternalizeChars: s.ctxExternalizeChars,
      setPref: s.setPref,
    })),
  );
  const ru = prefs.lang !== "en";
  const [ctxStats, setCtxStats] = useState<CtxVaultStats | null>(null);

  useEffect(() => {
    let active = true;
    api
      .getCtxStats()
      .then((res) => {
        if (active) setCtxStats(res);
      })
      .catch(() => {
        // ignore offline races
      });
    return () => {
      active = false;
    };
  }, []);

  return (
    <div className="space-y-5">
      <div className="grid grid-cols-1 gap-4 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 sm:grid-cols-2">
        <div>
          <div className="flex justify-between text-xs">
            <span className="font-medium text-[var(--text)]">Temperature</span>
            <span className="font-mono text-[var(--accent)]">{prefs.temperature.toFixed(2)}</span>
          </div>
          <input
            aria-label="Temperature"
            type="range"
            min={0}
            max={1.5}
            step={0.05}
            value={prefs.temperature}
            onChange={(e) => prefs.setPref("temperature", Number(e.target.value))}
            className="mt-2 w-full accent-[var(--accent)]"
          />
          <p className="mt-1 text-[11px] text-[var(--muted)]">
            {ru ? "0.1–0.3 для точного кода и 1С; 0.6 баланс; 0.8+ для текстов и идей." : "Lower for deterministic code; higher for creative writing."}
          </p>
        </div>

        <div>
          <div className="flex justify-between text-xs">
            <span className="font-medium text-[var(--text)]">Top-P</span>
            <span className="font-mono text-[var(--accent)]">{prefs.topP.toFixed(2)}</span>
          </div>
          <input
            aria-label="Top-P"
            type="range"
            min={0.1}
            max={1.0}
            step={0.05}
            value={prefs.topP}
            onChange={(e) => prefs.setPref("topP", Number(e.target.value))}
            className="mt-2 w-full accent-[var(--accent)]"
          />
          <p className="mt-1 text-[11px] text-[var(--muted)]">
            {ru ? "Nucleus sampling — ограничение вероятностного хвоста." : "Nucleus probability threshold."}
          </p>
        </div>

        <div>
          <div className="flex justify-between text-xs">
            <span className="font-medium text-[var(--text)]">{ru ? "Макс. шагов агента (Max Steps)" : "Max Agent Steps"}</span>
            <span className="font-mono text-[var(--accent)]">
              {prefs.maxSteps === 0 ? (ru ? "Авто (по усилию)" : "Auto (by effort)") : prefs.maxSteps}
            </span>
          </div>
          <input
            aria-label={ru ? "Максимум шагов агента" : "Max Agent Steps"}
            type="range"
            min={0}
            max={256}
            step={8}
            value={prefs.maxSteps}
            onChange={(e) => prefs.setPref("maxSteps", Number(e.target.value))}
            className="mt-2 w-full accent-[var(--accent)]"
          />
          <p className="mt-1 text-[11px] text-[var(--muted)]">
            {ru
              ? "0 — автоматически по уровню усилия (16 / 48 / 96 / 160). Либо задайте фиксированный потолок до 256."
              : "0 follows the effort level (16 / 48 / 96 / 160). Or set a fixed cap up to 256."}
          </p>
        </div>

        <div className="flex items-center justify-between rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5 text-xs">
          <div>
            <div className="font-medium text-[var(--text)]">KV Cache Prompt</div>
            <div className="text-[11px] text-[var(--muted)]">{ru ? "Ускоряет повторный TTFT на GPU 0 seppia" : "Reuse KV prefix on local engine"}</div>
          </div>
          <input
            aria-label="KV Cache Prompt"
            type="checkbox"
            checked={prefs.cachePrompt}
            onChange={(e) => prefs.setPref("cachePrompt", e.target.checked)}
            className="accent-[var(--accent)]"
          />
        </div>
      </div>

      {/* Strict 512K Policy & FTS5 Vault */}
      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
        <div className="flex items-center justify-between">
          <div className="font-semibold text-[var(--text)]">
            {ru ? "Политика контекста 512K и FTS5 Context Vault" : "512K Context Policy & FTS5 Context Vault"}
          </div>
          <span className="rounded-full border border-[var(--ok)]/40 px-2 py-0.5 font-mono text-[10px] text-[var(--ok)]">
            ADR-0002 strict
          </span>
        </div>

        <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2">
          <span>{ru ? "Явное авто-сжатие с чекпоинтом (без молчаливой обрезки)" : "Explicit non-silent auto-compaction checkpoint"}</span>
          <input type="checkbox" checked={prefs.autoCompact} onChange={(e) => prefs.setPref("autoCompact", e.target.checked)} className="accent-[var(--accent)]" />
        </label>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="mb-1 block text-[11px] text-[var(--muted)]">
              {ru ? "Порог авто-сжатия (% от 512K)" : "Auto-compact trigger threshold"}
            </label>
            <select
              aria-label={ru ? "Порог авто-сжатия" : "Auto-compact trigger threshold"}
              value={prefs.autoCompactThreshold}
              onChange={(e) => prefs.setPref("autoCompactThreshold", Number(e.target.value))}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-2 text-xs"
            >
              <option value={70}>70% (~367K tok)</option>
              <option value={80}>80% (~419K tok)</option>
              <option value={85}>85% (~445K tok · default)</option>
              <option value={90}>90% (~471K tok)</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-[11px] text-[var(--muted)]">
              {ru ? "Выгрузка больших выводов в FTS5 при >" : "Externalize tool output to FTS5 above"}
            </label>
            <select
              aria-label={ru ? "Порог выгрузки в FTS5" : "Externalize tool output to FTS5 above"}
              value={prefs.ctxExternalizeChars}
              onChange={(e) => prefs.setPref("ctxExternalizeChars", Number(e.target.value))}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-2 text-xs"
            >
              <option value={4000}>4 000 {ru ? "симв." : "chars"}</option>
              <option value={8000}>8 000 {ru ? "симв." : "chars"}</option>
              <option value={16000}>16 000 {ru ? "симв. (default)" : "chars (default)"}</option>
              <option value={24000}>24 000 {ru ? "симв." : "chars"}</option>
            </select>
          </div>
        </div>

        {ctxStats && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-2 font-mono text-[11px]">
            <span>
              FTS5 Vault: {ctxStats.sources} {ru ? "источн." : "sources"} · {ctxStats.chunks} {ru ? "чанков" : "chunks"}
            </span>
            <span className="font-semibold text-[var(--accent)]">
              {ru ? "Сэкономлено:" : "Saved:"} {(ctxStats.saved_bytes / 1024).toFixed(1)} KB ({ctxStats.saved_pct}%)
            </span>
          </div>
        )}
      </div>
    </div>
  );
}
