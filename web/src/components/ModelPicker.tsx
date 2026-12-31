"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, ChevronRight, ChevronUp, Cpu, Loader2, Search, X } from "lucide-react";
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
  const [query, setQuery] = useState("");
  const [collapsedGroups, setCollapsedGroups] = useState<Record<string, boolean>>({});
  const rootRef = useRef<HTMLDivElement>(null);
  const triggerBtnRef = useRef<HTMLButtonElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);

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
    if (!open) {
      setQuery("");
      return;
    }
    window.setTimeout(() => searchInputRef.current?.focus(), 0);
    const onDown = (e: MouseEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onFocusIn = (e: FocusEvent) => {
      if (rootRef.current && !rootRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || e.isComposing) return;
      if (e.key === "Escape") {
        e.preventDefault();
        setOpen(false);
        window.setTimeout(() => triggerBtnRef.current?.focus(), 0);
        return;
      }
      if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        const opts = Array.from(listRef.current?.querySelectorAll<HTMLButtonElement>("[data-model-option='1']") || []);
        if (!opts.length) return;
        e.preventDefault();
        const curIdx = opts.findIndex((el) => el === document.activeElement);
        const nextIdx =
          e.key === "ArrowDown"
            ? (curIdx + 1) % opts.length
            : (curIdx <= 0 ? opts.length - 1 : curIdx - 1);
        opts[nextIdx]?.focus();
      }
    };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("focusin", onFocusIn);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("focusin", onFocusIn);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const q = query.trim().toLowerCase();
  const llmModels = useMemo(
    () =>
      models.filter((m) => {
        if (m.backend === "external" && (m.context?.max ?? 0) === 0) return false;
        if (!q) return true;
        return (
          m.label.toLowerCase().includes(q) ||
          m.id.toLowerCase().includes(q) ||
          m.backend.toLowerCase().includes(q)
        );
      }),
    [models, q],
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
      out.push({ key: "local-stock", title: ru ? "Локальные модели" : "Local models", items: stock });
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
            ? "Переключение профилей локальных GPU доступно администратору"
            : "Switching local GPU profiles requires admin rights",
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

  return (
    <div ref={rootRef} className="relative flex min-w-[150px] max-w-full flex-1 items-center gap-1.5 sm:max-w-[300px]">
      <span
        className={`h-2 w-2 shrink-0 rounded-full ${
          busySwitching ? "animate-pulse bg-amber-400" : selectedCard?.online ? "bg-[var(--ok)]" : "bg-[var(--muted)]"
        }`}
      />
      <button
        ref={triggerBtnRef}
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
        <div className="miyori-pop-up-left absolute bottom-full left-0 z-40 mb-2 w-80 max-w-[92vw] rounded-2xl border border-[var(--border-strong)] bg-[var(--surface)] p-2.5 text-xs shadow-2xl">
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
                aria-label={ru ? "Закрыть выбор модели" : "Close model picker"}
                onClick={() => setOpen(false)}
                className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--text)]"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
          </div>

          <div className="relative mb-2">
            <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--muted)]" />
            <input
              ref={searchInputRef}
              aria-label={ru ? "Поиск модели" : "Search models"}
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              placeholder={ru ? "Поиск модели..." : "Search models..."}
              className="h-7 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] pl-8 pr-2 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
            />
          </div>

          <div ref={listRef} className="max-h-72 space-y-1.5 overflow-y-auto pr-0.5">
            {groups.length === 0 && (
              <div className="px-2 py-4 text-center text-xs text-[var(--muted)]">
                {ru ? "Модели не найдены" : "No matching models"}
              </div>
            )}
            {groups.map((grp) => {
              const isCollapsed = !q && Boolean(collapsedGroups[grp.key]);
              const hasSelected = grp.items.some((m) => m.id === selectedModel);
              return (
                <div key={grp.key} className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)]/40">
                  <button
                    type="button"
                    aria-expanded={!isCollapsed}
                    onClick={() => toggleGroup(grp.key)}
                    className="flex w-full cursor-pointer items-center justify-between gap-2 px-2.5 py-1.5 text-left"
                  >
                    <span className="flex min-w-0 items-center gap-1.5">
                      {isCollapsed ? (
                        <ChevronRight className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5 shrink-0 text-[var(--muted)]" />
                      )}
                      <Cpu className={`h-3 w-3 shrink-0 ${grp.isUncensored ? "text-[var(--accent)]" : "text-[var(--muted)]"}`} />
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
                            data-model-option="1"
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
                              <span className="truncate font-medium" title={m.label}>{m.label}</span>
                            </span>
                            <span className="flex shrink-0 items-center gap-1">
                              {canSwitch && (
                                <span className="rounded border border-[var(--border)] px-1.5 py-0.5 text-[10px] text-[var(--muted)]">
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
