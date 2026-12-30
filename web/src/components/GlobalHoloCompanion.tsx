"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import type { UiChatMessage, UiLang } from "@/lib/types";
import { useBrand } from "./BrandProvider";
import { computeHoloProgress, MorphOrb, type OrbMode } from "./HoloProgressBar";

function shortModelName(id: string): string {
  if (!id) return "";
  const tail = id.split("/").pop() || id;
  return tail.length > 22 ? `${tail.slice(0, 20)}…` : tail;
}

function tabDisplayLabel(tab: string, ru: boolean): string {
  switch (tab) {
    case "create":
      return ru ? "Медиа-студия" : "Create Media";
    case "memory":
      return ru ? "Память" : "Memory";
    case "models":
      return ru ? "Модели" : "Models";
    case "telemetry":
      return ru ? "Мониторинг" : "Telemetry";
    default:
      return ru ? "Чат" : "Chat";
  }
}

function shortStatusTag(orbMode: OrbMode, ru: boolean): string {
  switch (orbMode) {
    case "listening":
      return ru ? "Голос" : "Voice";
    case "breathing":
      return ru ? "Ждёт" : "Approval";
    case "connecting":
      return ru ? "Сеть" : "Connect";
    case "searching":
      return ru ? "Поиск" : "Search";
    case "working":
      return ru ? "Работа" : "Working";
    case "composing":
      return ru ? "Ответ" : "Writing";
    case "solving":
      return ru ? "Думает" : "Thinking";
    case "complete":
      return ru ? "Готово" : "Done";
    case "error":
      return ru ? "Ошибка" : "Error";
    case "stopped":
      return ru ? "Офлайн" : "Offline";
    default:
      return ru ? "Готов" : "Ready";
  }
}

export interface GlobalHoloSidebarCardProps {
  activeMsg?: UiChatMessage | null;
  isRunning: boolean;
  lang: UiLang;
  tab: string;
  pendingApprovalsCount?: number;
  selectedModel: string;
  selectedModelOnline: boolean;
  hudLiveTps: number;
  onOpenPanel: () => void;
}

export function GlobalHoloSidebarCard({
  activeMsg,
  isRunning,
  lang,
  tab,
  pendingApprovalsCount = 0,
  selectedModel,
  selectedModelOnline,
  hudLiveTps,
  onOpenPanel,
}: GlobalHoloSidebarCardProps) {
  const ru = lang !== "en";
  const brand = useBrand();
  const [clickTick, setClickTick] = useState(0);
  const [settleKind, setSettleKind] = useState<"complete" | "error" | null>(null);
  const wasRunningRef = useRef(false);

  useEffect(() => {
    if (isRunning) {
      wasRunningRef.current = true;
      setSettleKind(null);
      return;
    }
    if (wasRunningRef.current) {
      wasRunningRef.current = false;
      setSettleKind(activeMsg?.error ? "error" : "complete");
      const timer = window.setTimeout(() => setSettleKind(null), 2600);
      return () => window.clearTimeout(timer);
    }
  }, [isRunning, activeMsg?.id, activeMsg?.error]);

  const progress = useMemo(
    () =>
      computeHoloProgress({
        activeMsg,
        isRunning,
        settleKind,
        pendingApprovalsCount,
        lang,
        brand,
      }),
    [activeMsg, isRunning, settleKind, pendingApprovalsCount, lang, brand],
  );

  const displayMode: OrbMode = progress.orbMode;
  const offlineIdle = progress.isIdle && !selectedModelOnline;
  const agentName = ru ? brand.agentNameRu : brand.agentNameEn;
  const statusTag = offlineIdle ? shortStatusTag("stopped", ru) : shortStatusTag(displayMode, ru);
  const activeOrAlert = !progress.isIdle || pendingApprovalsCount > 0;
  const subParts: string[] = [];
  if (selectedModel) subParts.push(shortModelName(selectedModel));
  subParts.push(hudLiveTps > 0 ? `${hudLiveTps.toFixed(0)} t/s` : tabDisplayLabel(tab, ru));

  return (
    <div className="px-3 pt-3">
      <button
        type="button"
        onClick={() => {
          setClickTick((n) => n + 1);
          onOpenPanel();
        }}
        aria-label={ru ? `Перейти к ${agentName} в чат` : `Focus ${agentName} chat`}
        className={`miyori-card group relative flex w-full cursor-pointer items-center gap-2.5 overflow-hidden border bg-[var(--surface-2)]/70 p-2.5 text-left transition-colors hover:border-[var(--accent)] ${
          activeOrAlert
            ? "miyori-holo-pill-active border-[var(--accent-border)]"
            : "border-[var(--border)]"
        }`}
      >
        <MorphOrb
          mode={displayMode}
          size={52}
          variant="standard"
          interactive={false}
          paused={tab === "chat"}
          reaction={{ impulseTick: clickTick }}
        />

        <div className="min-w-0 flex-1">
          <div className="flex items-center justify-between gap-1.5">
            <span className="truncate text-xs font-semibold text-[var(--text)]">
              {agentName}
            </span>
            <span
              className={`inline-flex shrink-0 items-center gap-1 rounded-md px-1.5 py-0.5 font-mono text-[10px] font-medium ${
                progress.isErr
                  ? "bg-[var(--danger)]/15 text-[var(--danger)]"
                  : progress.isDone
                    ? "bg-[var(--ok)]/15 text-[var(--ok)]"
                    : displayMode === "breathing"
                      ? "bg-[var(--warn)]/15 text-[var(--warn)]"
                      : activeOrAlert
                        ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "bg-[var(--surface)] text-[var(--text-2)]"
              }`}
            >
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  progress.isErr
                    ? "bg-[var(--danger)]"
                    : progress.isDone
                      ? "bg-[var(--ok)]"
                      : displayMode === "breathing"
                        ? "bg-[var(--warn)]"
                        : offlineIdle
                          ? "bg-[var(--muted)]"
                          : activeOrAlert
                            ? "bg-[var(--accent)] animate-pulse"
                            : "bg-[var(--ok)]"
                }`}
              />
              <span>{statusTag}</span>
            </span>
          </div>

          <div className="mt-1 truncate font-mono text-[11px] text-[var(--muted)]">
            {subParts.join(" · ")}
          </div>
        </div>

        {isRunning && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute inset-x-0 bottom-0 h-[3px] bg-[var(--border)]/60"
          >
            <span
              className="block h-full w-full origin-left bg-[var(--accent)] transition-transform duration-300"
              style={{ transform: `scaleX(${Math.max(0, Math.min(100, progress.pct)) / 100})` }}
            />
          </span>
        )}
      </button>
    </div>
  );
}
