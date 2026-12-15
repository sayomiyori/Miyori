"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, ChevronUp, Cpu, Flame, Loader2, Sparkles, X } from "lucide-react";
import { toast } from "sonner";
import type { ModelCard, UiLang } from "@/lib/types";

interface ModelPickerProps {
  lang: UiLang;
  models: ModelCard[];
  selectedModel: string;
  isAdmin: boolean;
  switchingModelId: string;
  onSelectModel: (id: string) => void;
  onSwitchLocalModel: (id: string) => Promise<void>;
}

interface ModelGroup {
  key: string;
  title: string;
  items: ModelCard[];
  isUncensored?: boolean;
}

const STORAGE_KEY = "miyori-model-groups";

function isUncensoredCard(m: ModelCard): boolean {
  if (m.group === "uncensored") return true;
  return /sc117|uncensored|abliterated|unbound|heretic/i.test(`${m.id} ${m.label}`);
}

export function ModelPicker({
  lang,
  models,
  selectedModel,
  isAdmin,
  switchingModelId,
  onSelectModel,
  onSwitchLocalModel,
}: ModelPickerProps) {
  const ru = lang !== "en";
  const [open, setOpen] = useState(false);
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    try {
      const raw = localStorage.getItem(STORAGE_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") setCollapsedGroups(parsed as Record<string, boolean>);
      }
    } catch {
      // ignore storage errors
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const llmModels = useMemo(
    () => models.filter((m) => !(m.backend === "external" && (m.context?.max ?? 0) === 0)),
    [models],
  );

  const groups = useMemo<ModelGroup[]>(() => {
    const stock: ModelCard[] = [];
    const uncensored: ModelCard[] = [];
    const apiMap = new Map<string, { title: string; items: ModelCard[] }>();

    for (const m of llmModels) {
      if (m.id.startsWith("api:") || m.backend.startsWith("api:")) {
        const gKey = m.group || `api:${m.id.split("/")[0]?.replace(/^api:/, "") || "cloud"}`;
        const gTitle = m.group_label || m.label.split("·")[0]?.trim() || "API";
        if (!apiMap.has(gKey)) apiMap.set(gKey, { title: gTitle, items: [] });
        apiMap.get(gKey)!.items.push(m);
      } else if (isUncensoredCard(m)) {
        uncensored.push(m);
      } else {
        stock.push(m);
      }
    }

    uncensored.sort((a, b) => Number(Boolean(b.recommended)) - Number(Boolean(a.recommended)));

    const out: ModelGroup[] = [];
    if (stock.length > 0) {
      out.push({ key: "local-stock", title: ru ? "Локальные · GPU 0" : "Local · GPU 0", items: stock });
    }
    if (uncensored.length > 0) {
      out.push({
        key: "local-uncensored",
        title: ru ? "Без цензуры · Uncensored / Unbound" : "Uncensored / Unbound",
        items: uncensored,
        isUncensored: true,
      });
    }
    for (const [k, v] of apiMap.entries()) {
      out.push({ key: k, title: v.title, items: v.items });
    }
    return out;
  }, [llmModels, ru]);

  const bestUncensored = useMemo(() => {
    const grp = groups.find((g) => g.key === "local-uncensored");
    if (!grp || grp.items.length === 0) return null;
    return grp.items.find((m) => m.recommended) || grp.items[0];
  }, [groups]);

  const stockDefault = useMemo(() => {
    const grp = groups.find((g) => g.key === "local-stock");
    return grp?.items.find((m) => m.id === "qwen4-35b-a3b") || grp?.items[0] || null;
  }, [groups]);

  const selectedCard = useMemo(
    () => llmModels.find((m) => m.id === selectedModel) || llmModels[0] || null,
    [llmModels, selectedModel],
  );

  const persistCollapsed = (next: Record<string, boolean>) => {
    setCollapsedGroups(next);
    try {
      localStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    } catch {
      // ignore storage errors
    }
  };

  const toggleGroup = (key: string) => {
    persistCollapsed({ ...collapsedGroups, [key]: !collapsedGroups[key] });
  };

  const allCollapsed = groups.length > 0 && groups.every((g) => Boolean(collapsedGroups[g.key]));
  const toggleAllGroups = () => {
    const next: Record<string, boolean> = {};
    for (const g of groups) next[g.key] = !allCollapsed;
    persistCollapsed(next);
  };

  const handlePickModel = async (m: ModelCard) => {
    const isLocalStartable = !m.id.startsWith("api:") && Boolean(m.startable) && !m.online;
    if (isLocalStartable) {
      if (!isAdmin) {
        toast.info(
          ru
            ? "Переключение профиля GPU 0 доступно администратору"
            : "Switching GPU 0 profiles requires admin rights",
        );
        return;
      }
      setOpen(false);
      await onSwitchLocalModel(m.id);
      return;
    }
    onSelectModel(m.id);
    setOpen(false);
  };

  const busySwitching = Boolean(switchingModelId);
  const uncensoredActive = Boolean(bestUncensored && selectedModel === bestUncensored.id && bestUncensored.online);

  return (
    <div ref={rootRef} className="relative flex min-w-[150px] max-w-full flex-1 items-center gap-1.5 sm:max-w-[300px]">
      <span
        className={`h-2 w-2 shrink-0 rounded-full ${
          busySwitching ? "animate-pulse bg-amber-400" : selectedCard?.online ? "bg-[var(--ok)]" : "bg-[var(--muted)]"
        }`}
      />
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        disabled={busySwitching}
        aria-expanded={open}
        aria-label={ru ? "Выбрать модель" : "Select model"}
        className="flex h-7 min-w-0 flex-1 cursor-pointer items-center justify-between gap-1.5 rounded-lg bg-[var(--surface-2)] px-2 text-xs font-medium text-[var(--text)] transition-colors hover:bg-[var(--surface-2)]/80 focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] disabled:opacity-70"
      >
        <span className="truncate">
          {busySwitching
            ? ru
              ? `Переключение на ${switchingModelId}…`
              : `Switching to ${switchingModelId}…`
            : selectedCard
              ? `${selectedCard.label}${selectedCard.online ? " ●" : ""}`
              : "qwen4-35b-a3b"}
        </span>
        {busySwitching ? (
          <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-[var(--accent)]" />
        ) : open ? (
          <ChevronUp className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
        ) : (
          <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
        )}
      </button>

      {open && (
        <div className="absolute bottom-full left-0 z-40 mb-2 w-80 max-w-[92vw] rounded-2xl border border-[var(--border-strong)] bg-[var(--surface)] p-2.5 text-xs shadow-2xl">
          <div className="mb-2 flex items-center justify-between gap-2 px-1">
            <span className="font-semibold text-[var(--text)]">{ru ? "Выбор модели" : "Models"}</span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={toggleAllGroups}
                className="cursor-pointer text-[11px] text-[var(--muted)] hover:text-[var(--accent)]"
              >
                {allCollapsed ? (ru ? "Развернуть все" : "Expand all") : ru ? "Свернуть все" : "Collapse all"}
              </button>
              <button
                type="button"
                onClick={() => setOpen(false)}
                className="cursor-pointer rounded p-0.5 text-[var(--muted)] hover:text-[var(--text)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          {bestUncensored && (
            <div className="mb-2.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] p-2">
              <div className="flex items-center justify-between gap-2">
                <div className="min-w-0">
                  <div className="flex items-center gap-1 font-semibold text-[var(--accent)]">
                    <Flame className="h-3.5 w-3.5 shrink-0" />
                    <span className="truncate">
                      {ru ? "Лучший Uncensored-конфиг" : "Best Uncensored Config"}
                    </span>
                  </div>
                  <div className="mt-0.5 truncate text-[11px] font-medium text-[var(--text)]">
                    {bestUncensored.label}
                  </div>
                  <div className="truncate font-mono text-[10px] text-[var(--muted)]">
                    seppia · DFlash2 · seal2 512K · Vision
                  </div>
                </div>
                {uncensoredActive ? (
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <span className="rounded-md bg-[var(--ok)]/15 px-1.5 py-0.5 text-[10px] font-semibold text-[var(--ok)]">
                      {ru ? "Активен" : "Active"}
                    </span>
                    {stockDefault && (
                      <button
                        type="button"
                        onClick={() => void handlePickModel(stockDefault)}
                        className="cursor-pointer text-[10px] text-[var(--muted)] underline hover:text-[var(--text)]"
                      >
                        {ru ? "Вернуть Сток" : "Back to Stock"}
                      </button>
                    )}
                  </div>
                ) : (
                  <button
                    type="button"
                    onClick={() => void handlePickModel(bestUncensored)}
                    className="shrink-0 cursor-pointer rounded-lg bg-[var(--accent)] px-2.5 py-1.5 text-[11px] font-medium text-white hover:bg-[var(--accent-hover)]"
                  >
                    {bestUncensored.online ? (ru ? "Выбрать" : "Select") : ru ? "Включить" : "Launch"}
                  </button>
                )}
              </div>
            </div>
          )}

          <div className="max-h-72 space-y-1.5 overflow-y-auto pr-0.5">
            {groups.map((grp) => {
              const isCollapsed = Boolean(collapsedGroups[grp.key]);
              const hasSelected = grp.items.some((m) => m.id === selectedModel);
              return (
                <div key={grp.key} className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)]/40">
                  <button
                    type="button"
                    onClick={() => toggleGroup(grp.key)}
                    className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 text-left"
                  >
                    <span className="flex min-w-0 items-center gap-1.5">
                      {isCollapsed ? (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
                      )}
                      {grp.isUncensored ? (
                        <Sparkles className="h-3 w-3 shrink-0 text-[var(--accent)]" />
                      ) : (
                        <Cpu className="h-3 w-3 shrink-0 text-[var(--muted)]" />
                      )}
                      <span className="truncate text-[11px] font-semibold text-[var(--text-2)]">{grp.title}</span>
                    </span>
                    <span className="flex shrink-0 items-center gap-1.5">
                      {hasSelected && <span className="h-1.5 w-1.5 rounded-full bg-[var(--accent)]" />}
                      <span className="rounded bg-[var(--surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                        {grp.items.length}
                      </span>
                    </span>
                  </button>

                  {!isCollapsed && (
                    <div className="space-y-0.5 border-t border-[var(--border)]/60 p-1">
                      {grp.items.map((m) => {
                        const active = m.id === selectedModel;
                        const canSwitch = !m.id.startsWith("api:") && Boolean(m.startable) && !m.online;
                        return (
                          <button
                            key={m.id}
                            type="button"
                            onClick={() => void handlePickModel(m)}
                            className={`flex w-full cursor-pointer items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left transition-colors ${
                              active
                                ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                                : "text-[var(--text)] hover:bg-[var(--surface)]"
                            }`}
                          >
                            <span className="flex min-w-0 flex-1 items-center gap-1.5">
                              <span
                                className={`h-1.5 w-1.5 shrink-0 rounded-full ${
                                  m.online ? "bg-[var(--ok)]" : "bg-[var(--muted)]/50"
                                }`}
                              />
                              <span className="truncate font-medium">{m.label}</span>
                            </span>
                            <span className="flex shrink-0 items-center gap-1">
                              {m.badge && (
                                <span
                                  className={`rounded px-1.5 py-0.5 font-mono text-[10px] ${
                                    m.recommended
                                      ? "bg-[var(--accent)]/15 text-[var(--accent)] font-semibold"
                                      : "bg-[var(--surface-2)] text-[var(--muted)]"
                                  }`}
                                >
                                  {m.badge}
                                </span>
                              )}
                              {canSwitch && (
                                <span className="rounded border border-[var(--border)] px-1 py-0.5 text-[10px] text-[var(--muted)]">
                                  {ru ? "Запуск" : "Start"}
                                </span>
                              )}
                              {active && <Check className="h-3.5 w-3.5 text-[var(--accent)]" />}
                            </span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
