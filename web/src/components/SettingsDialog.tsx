"use client";

import React, { useEffect, useRef, useState } from "react";
import {
  CloudCog,
  Cpu,
  Database,
  Layers,
  Palette,
  Search,
  SlidersHorizontal,
  UserCog,
  Users,
  Volume2,
  Wrench,
  X,
} from "lucide-react";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type { AuthUser, ModelCard, TelemetrySnapshot } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";
import { useBrand } from "./BrandProvider";
import { AccountTab } from "./settings/AccountTab";
import { AppearanceTab } from "./settings/AppearanceTab";
import { DataTab } from "./settings/DataTab";
import { DemeanorTab } from "./settings/DemeanorTab";
import { GeneralTab } from "./settings/GeneralTab";
import { InferenceTab } from "./settings/InferenceTab";
import { PresetsTab } from "./settings/PresetsTab";
import { ProvidersTab } from "./settings/ProvidersTab";
import { ToolsTab } from "./settings/ToolsTab";
import { VoiceTab } from "./settings/VoiceTab";

export type StudioTab =
  | "general"
  | "demeanor"
  | "inference"
  | "tools"
  | "providers"
  | "voice"
  | "appearance"
  | "presets"
  | "data"
  | "account";

interface SettingsDialogProps {
  open: boolean;
  initialTab?: StudioTab;
  user: AuthUser | null;
  models: ModelCard[];
  ephemeralChat: boolean;
  onToggleEphemeral: (val: boolean) => void;
  telemetrySnapshot?: TelemetrySnapshot | null;
  onOpenTelemetryPage?: () => void;
  onDataChanged?: () => Promise<void>;
  onRefreshModels: () => Promise<void>;
  onClose: () => void;
}

export function SettingsDialog({
  open,
  initialTab = "general",
  user,
  models,
  ephemeralChat,
  onToggleEphemeral,
  onOpenTelemetryPage,
  onDataChanged,
  onRefreshModels,
  onClose,
}: SettingsDialogProps) {
  const lang = usePrefsStore((s) => s.lang);
  const ru = lang !== "en";
  const isAdmin = user?.role === "admin";
  const brand = useBrand();

  const [tab, setTab] = useState<StudioTab>(initialTab);
  const [search, setSearch] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  useFocusTrap(dialogRef, open);

  useEffect(() => {
    if (open) {
      setTab(initialTab);
    }
  }, [open, initialTab]);

  useEffect(() => {
    if (!open) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.defaultPrevented) return;
      if (e.key === "Escape") {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const q = search.trim().toLowerCase();

  const NAV_GROUPS: {
    group: string;
    items: { id: StudioTab; label: string; icon: React.ComponentType<{ className?: string }>; keywords: string }[];
  }[] = [
    {
      group: ru ? "Чат и Поведение" : "Chat & Behavior",
      items: [
        { id: "general", label: ru ? "Общие и Ввод" : "General & HUD", icon: SlidersHorizontal, keywords: "enter ctrl автопрокрутка think звук hud график мониторинг" },
        { id: "demeanor", label: ru ? "Персонализация и Память" : "Personalization & Memory", icon: UserCog, keywords: "тон манера о вас память инструкции" },
        { id: "voice", label: ru ? "Голос и Озвучка" : "Voice & Speech", icon: Volume2, keywords: "голос микрофон tts озвучка речь" },
      ],
    },
    {
      group: ru ? "Модель, Инструменты и API" : "Model, Tools & API",
      items: [
        { id: "inference", label: ru ? "Модель и Контекст 512K" : "Model & Context 512K", icon: Cpu, keywords: "temperature top-p max steps cache_prompt fts5 512k сжатие" },
        { id: "tools", label: ru ? "Инструменты, MCP и Навыки" : "Tools, MCP & Skills", icon: Wrench, keywords: "mcp навыки skills разрешения read-only shell права" },
        { id: "providers", label: ru ? "API и Оркестратор" : "API & Orchestrator", icon: CloudCog, keywords: "openai anthropic gemini deepseek api ключ оркестратор" },
      ],
    },
    {
      group: ru ? "Студия Rudex" : "Rudex Studio",
      items: [
        { id: "appearance", label: ru ? "Оформление (Rudex)" : "Appearance (Rudex)", icon: Palette, keywords: "тема цвета стиль claude codex шрифты обои снег дзен" },
        { id: "presets", label: ru ? "Пресеты (Профили)" : "Presets (Profiles)", icon: Layers, keywords: "пресет профиль 1с аудит разработчик json сброс" },
      ],
    },
    {
      group: ru ? "Система и Аккаунт" : "System & Account",
      items: [
        { id: "data", label: ru ? "Данные и Приватность" : "Data & Privacy", icon: Database, keywords: "экспорт временный инкогнито удалить чаты fts5" },
        { id: "account", label: ru ? "Аккаунт, Язык и Хоткеи" : "Account, Team & Keys", icon: Users, keywords: "пароль сотрудники язык ru en хоткеи" },
      ],
    },
  ];

  const allNavItems = NAV_GROUPS.flatMap((g) => g.items);
  const matchingTabs = q
    ? allNavItems.filter((item) => item.label.toLowerCase().includes(q) || item.keywords.toLowerCase().includes(q))
    : allNavItems;
  const currentTabMatches = !q || matchingTabs.some((tItem) => tItem.id === tab);

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-0 backdrop-blur-[2px] sm:p-4">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-dialog-title"
        className="miyori-card flex h-[100dvh] w-full flex-col overflow-hidden border border-[var(--border)] bg-[var(--surface)] shadow-2xl sm:h-[86dvh] sm:max-h-[820px] sm:max-w-5xl"
      >
        {/* Top Header */}
        <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3 sm:px-5">
          <div id="settings-dialog-title" className="flex items-center gap-2 font-semibold text-[var(--text)]">
            <SlidersHorizontal className="h-4 w-4 text-[var(--accent)]" />
            <span className="text-sm sm:text-base">
              {ru ? `Настройки ${brand.brandName} и Студия Rudex` : `${brand.brandName} Settings & Rudex Studio`}
            </span>
          </div>
          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--muted)]" />
              <input
                aria-label={ru ? "Поиск настроек" : "Search settings"}
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={ru ? "Поиск настроек..." : "Search settings..."}
                className="h-7 w-36 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] pl-8 pr-2 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none sm:w-56"
              />
            </div>
            <button
              type="button"
              aria-label={ru ? "Закрыть настройки" : "Close settings"}
              onClick={onClose}
              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--text)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Mobile horizontal section tabs */}
        <div
          role="tablist"
          aria-label={ru ? "Разделы настроек" : "Settings sections"}
          className="flex shrink-0 gap-1 overflow-x-auto border-b border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 md:hidden"
        >
          {allNavItems.map((tItem) => {
            const Icon = tItem.icon;
            const active = tab === tItem.id;
            const dimmed = q && !tItem.label.toLowerCase().includes(q) && !tItem.keywords.toLowerCase().includes(q);
            return (
              <button
                key={tItem.id}
                type="button"
                role="tab"
                aria-selected={active}
                onClick={() => setTab(tItem.id)}
                className={`flex shrink-0 cursor-pointer items-center gap-1.5 rounded-xl px-2.5 py-1.5 text-xs font-medium ${
                  active
                    ? "border border-[var(--accent-border)] bg-[var(--surface)] text-[var(--accent)]"
                    : "text-[var(--text-2)]"
                } ${dimmed ? "opacity-40" : ""}`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tItem.label}</span>
              </button>
            );
          })}
        </div>

        {/* Desktop 2-Column Layout + Mobile Body */}
        <div className="flex min-h-0 flex-1 overflow-hidden">
          {/* Desktop Left Rail */}
          <nav className="hidden w-60 shrink-0 overflow-y-auto border-r border-[var(--border)] bg-[var(--surface-2)]/70 p-3 md:block">
            <div className="space-y-4">
              {NAV_GROUPS.map((grp) => (
                <div key={grp.group}>
                  <div className="mb-1 px-2 text-[11px] font-medium text-[var(--muted)]">
                    {grp.group}
                  </div>
                  <div className="space-y-0.5">
                    {grp.items.map((item) => {
                      const Icon = item.icon;
                      const active = tab === item.id;
                      const dimmed = q && !item.label.toLowerCase().includes(q) && !item.keywords.toLowerCase().includes(q);
                      return (
                        <button
                          key={item.id}
                          type="button"
                          aria-current={active ? "page" : undefined}
                          onClick={() => setTab(item.id)}
                          className={`flex w-full cursor-pointer items-center gap-2 rounded-xl px-2.5 py-2 text-left text-xs font-medium transition-colors ${
                            active
                              ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                              : "text-[var(--text-2)] hover:bg-[var(--surface)] hover:text-[var(--text)]"
                          } ${dimmed ? "opacity-45" : ""}`}
                        >
                          <Icon className="h-3.5 w-3.5 shrink-0" />
                          <span className="truncate">{item.label}</span>
                        </button>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </nav>

          {/* Right Content Pane — each tab mounts and fetches data lazily only when active */}
          <div className="min-w-0 flex-1 overflow-y-auto overscroll-contain p-4 text-sm sm:p-6">
            {q && (
              <div className="mb-4 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-xs">
                {matchingTabs.length > 0 ? (
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="mr-1 text-[var(--muted)]">{ru ? "Найдено в разделах:" : "Matching sections:"}</span>
                    {matchingTabs.map((mt) => (
                      <button
                        key={mt.id}
                        type="button"
                        onClick={() => setTab(mt.id)}
                        className={`cursor-pointer rounded-lg border px-2 py-1 text-xs font-medium ${
                          tab === mt.id
                            ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                            : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)] hover:border-[var(--accent)]"
                        }`}
                      >
                        {mt.label}
                      </button>
                    ))}
                  </div>
                ) : (
                  <div className="flex items-center justify-between gap-2 text-[var(--muted)]">
                    <span>{ru ? `Ничего не найдено по запросу «${search.trim()}»` : `No settings matched "${search.trim()}"`}</span>
                    <button
                      type="button"
                      onClick={() => setSearch("")}
                      className="cursor-pointer rounded-md border border-[var(--border)] px-2 py-0.5 text-[var(--text-2)] hover:text-[var(--text)]"
                    >
                      {ru ? "Сбросить" : "Clear"}
                    </button>
                  </div>
                )}
              </div>
            )}

            {tab === "general" && <GeneralTab onOpenTelemetryPage={onOpenTelemetryPage} onClose={onClose} />}
            {tab === "demeanor" && <DemeanorTab models={models} isAdmin={isAdmin} />}
            {tab === "inference" && <InferenceTab />}
            {tab === "tools" && <ToolsTab isAdmin={isAdmin} />}
            {tab === "providers" && (
              <ProvidersTab isAdmin={isAdmin} models={models} onRefreshModels={onRefreshModels} />
            )}
            {tab === "voice" && <VoiceTab />}
            {tab === "appearance" && <AppearanceTab searchQuery={q} currentTabMatches={currentTabMatches} />}
            {tab === "presets" && <PresetsTab />}
            {tab === "data" && (
              <DataTab
                ephemeralChat={ephemeralChat}
                onToggleEphemeral={onToggleEphemeral}
                onDataChanged={onDataChanged}
              />
            )}
            {tab === "account" && <AccountTab user={user} />}
          </div>
        </div>
      </div>
    </div>
  );
}
