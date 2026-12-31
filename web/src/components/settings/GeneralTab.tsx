"use client";

import React from "react";
import { Activity } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import { usePrefsStore } from "@/store/prefs";

interface GeneralTabProps {
  onOpenTelemetryPage?: () => void;
  onClose: () => void;
}

export function GeneralTab({ onOpenTelemetryPage, onClose }: GeneralTabProps) {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      sendKey: s.sendKey,
      autoScroll: s.autoScroll,
      autoExpandThinking: s.autoExpandThinking,
      soundOnDone: s.soundOnDone,
      telemetryHudEnabled: s.telemetryHudEnabled,
      telemetryHudMode: s.telemetryHudMode,
      grafanaEmbedUrl: s.grafanaEmbedUrl,
      setPref: s.setPref,
      patchPrefs: s.patchPrefs,
    })),
  );
  const ru = prefs.lang !== "en";

  return (
    <div className="space-y-5">
      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <div className="text-xs font-medium text-[var(--muted)]">
          {ru ? "Клавиатура и лента чата" : "Composer & Thread Behavior"}
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <button
            type="button"
            onClick={() => prefs.setPref("sendKey", "enter")}
            className={`cursor-pointer rounded-xl border p-3 text-left text-xs ${
              prefs.sendKey === "enter"
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
            }`}
          >
            <div className="font-semibold">Enter: {ru ? "отправить сообщение" : "Send message"}</div>
            <div className="mt-0.5 text-[11px] opacity-80">Shift + Enter: {ru ? "перенос строки" : "New line"}</div>
          </button>
          <button
            type="button"
            onClick={() => prefs.setPref("sendKey", "ctrl_enter")}
            className={`cursor-pointer rounded-xl border p-3 text-left text-xs ${
              prefs.sendKey === "ctrl_enter"
                ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
            }`}
          >
            <div className="font-semibold">Ctrl + Enter: {ru ? "отправить сообщение" : "Send message"}</div>
            <div className="mt-0.5 text-[11px] opacity-80">Enter: {ru ? "перенос строки" : "New line"}</div>
          </button>
        </div>

        <div className="space-y-2.5 pt-1 text-xs">
          <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
            <span>{ru ? "Автопрокрутка ленты при стриминге ответа" : "Auto-scroll chat during streaming"}</span>
            <input
              type="checkbox"
              checked={prefs.autoScroll}
              onChange={(e) => prefs.setPref("autoScroll", e.target.checked)}
              className="accent-[var(--accent)]"
            />
          </label>
          <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
            <span>{ru ? "Автоматически раскрывать блок «Мышление» (<think>)" : "Auto-expand Thinking blocks by default"}</span>
            <input
              type="checkbox"
              checked={prefs.autoExpandThinking}
              onChange={(e) => prefs.setPref("autoExpandThinking", e.target.checked)}
              className="accent-[var(--accent)]"
            />
          </label>
          <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
            <span>{ru ? "Мягкий звуковой сигнал по завершении длинного ответа" : "Play subtle sound chime when reply finishes"}</span>
            <input
              type="checkbox"
              checked={prefs.soundOnDone}
              onChange={(e) => prefs.setPref("soundOnDone", e.target.checked)}
              className="accent-[var(--accent)]"
            />
          </label>
        </div>
      </div>

      {/* Live Telemetry HUD (Seppia Panel + Floating + Standalone Page) */}
      <div className="space-y-3 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)]/50 p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-xs font-semibold text-[var(--text)]">
            <Activity className="h-4 w-4 text-[var(--accent)]" />
            <span>{ru ? "Виджет телеметрии сервера (как в seppia)" : "Live Server Telemetry HUD (seppia-style)"}</span>
          </div>
          <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium">
            <input
              type="checkbox"
              checked={prefs.telemetryHudEnabled}
              onChange={(e) => prefs.setPref("telemetryHudEnabled", e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span>{prefs.telemetryHudEnabled ? (ru ? "Включён" : "Enabled") : ru ? "Выключен" : "Hidden"}</span>
          </label>
        </div>

        <div className="grid grid-cols-1 gap-2 text-xs sm:grid-cols-2">
          <button
            type="button"
            onClick={() => prefs.patchPrefs({ telemetryHudEnabled: true, telemetryHudMode: "docked" })}
            className={`cursor-pointer rounded-xl border p-2.5 text-left ${
              prefs.telemetryHudMode === "docked"
                ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
            }`}
          >
            <div className="font-semibold">{ru ? "Закреплён в левой панели" : "Docked in Left Sidebar"}</div>
            <div className="mt-0.5 text-[11px] opacity-80">{ru ? "Как классическая панель seppia (TPS, KV, GPU, RAM)" : "Classic seppia sidebar telemetry"}</div>
          </button>
          <button
            type="button"
            onClick={() => prefs.patchPrefs({ telemetryHudEnabled: true, telemetryHudMode: "floating", telemetryHudCollapsed: false })}
            className={`cursor-pointer rounded-xl border p-2.5 text-left ${
              prefs.telemetryHudMode === "floating"
                ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
            }`}
          >
            <div className="font-semibold">{ru ? "Свободное перемещение (Плавающий)" : "Free Floating Draggable Widget"}</div>
            <div className="mt-0.5 text-[11px] opacity-80">{ru ? "Можно перетаскивать в любую точку экрана и сворачивать" : "Drag anywhere or collapse into compact pill"}</div>
          </button>
        </div>

        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          <input
            aria-label={ru ? "URL Grafana или Beszel" : "Grafana or Beszel URL"}
            value={prefs.grafanaEmbedUrl}
            onChange={(e) => prefs.setPref("grafanaEmbedUrl", e.target.value)}
            placeholder={ru ? "URL Grafana / Beszel (опционально для встраивания)..." : "Optional Grafana / Beszel URL..."}
            className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
          />
          {onOpenTelemetryPage && (
            <button
              type="button"
              onClick={() => {
                onClose();
                onOpenTelemetryPage();
              }}
              className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-1.5 text-xs font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)]"
            >
              <Activity className="h-3.5 w-3.5" />
              <span>{ru ? "Открыть полную страницу графиков" : "Open Full Telemetry Page"}</span>
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
