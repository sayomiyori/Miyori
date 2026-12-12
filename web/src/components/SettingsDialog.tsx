"use client";

import React, { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import {
  Check,
  CloudCog,
  Download,
  Globe,
  KeyRound,
  Layers,
  Loader2,
  Palette,
  Plus,
  RotateCcw,
  Search,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  Upload,
  UserPlus,
  Users,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import { toneLabel } from "@/lib/i18n";
import {
  BG_GRADIENTS,
  CORNER_PRESETS,
  RUDEX_THEMES,
  UI_STYLE_OPTIONS,
} from "@/lib/rudex-themes";
import type {
  AccountEntry,
  AuthUser,
  BgGradientId,
  FontChoice,
  ModelCard,
  ProviderItem,
  ProviderPreset,
  TonePreset,
  UiStyleId,
} from "@/lib/types";
import { extractSyncablePrefs, usePrefsStore } from "@/store/prefs";

type StudioTab = "appearance" | "demeanor" | "providers" | "account" | "presets" | "lang";

interface SettingsDialogProps {
  open: boolean;
  initialTab?: StudioTab;
  user: AuthUser | null;
  models: ModelCard[];
  onRefreshModels: () => Promise<void>;
  onClose: () => void;
}

export function SettingsDialog({
  open,
  initialTab = "appearance",
  user,
  models,
  onRefreshModels,
  onClose,
}: SettingsDialogProps) {
  const prefs = usePrefsStore();
  const ru = prefs.lang !== "en";

  const [tab, setTab] = useState<StudioTab>(initialTab);
  const [search, setSearch] = useState("");

  // Providers state
  const [providers, setProviders] = useState<ProviderItem[]>([]);
  const [presets, setPresets] = useState<Record<string, ProviderPreset>>({});
  const [provKind, setProvKind] = useState("openai");
  const [provLabel, setProvLabel] = useState("OpenAI");
  const [provBase, setProvBase] = useState("https://api.openai.com/v1");
  const [provProtocol, setProvProtocol] = useState<"openai" | "anthropic">("openai");
  const [provKey, setProvKey] = useState("");
  const [provModelsText, setProvModelsText] = useState("gpt-5.4, gpt-5.4-mini");
  const [provBusy, setProvBusy] = useState(false);
  const [testingPid, setTestingPid] = useState("");

  // Accounts state
  const [users, setUsers] = useState<AccountEntry[]>([]);
  const [newUser, setNewUser] = useState("");
  const [newUserPass, setNewUserPass] = useState("");
  const [newUserDisplay, setNewUserDisplay] = useState("");
  const [curPass, setCurPass] = useState("");
  const [nextPass, setNextPass] = useState("");

  // Presets state
  const [presetName, setPresetName] = useState("");

  useEffect(() => {
    if (open) setTab(initialTab);
  }, [open, initialTab]);

  const loadProviders = useCallback(async () => {
    try {
      const res = await api.getProviders();
      setProviders(res.providers || []);
      setPresets(res.presets || {});
      prefs.patchPrefs({
        orchestratorModel: res.orchestrator_model || prefs.orchestratorModel,
        useOrchestrator: Boolean(res.orchestrator_enabled),
      });
    } catch {
      // ignore if unauthorized
    }
  }, [prefs]);

  const loadUsers = useCallback(async () => {
    if (user?.role !== "admin") return;
    try {
      const res = await api.getUsers();
      setUsers(res.users || []);
    } catch {
      setUsers([]);
    }
  }, [user?.role]);

  useEffect(() => {
    if (!open) return;
    void loadProviders();
    void loadUsers();
  }, [open, loadProviders, loadUsers]);

  if (!open) return null;

  const q = search.trim().toLowerCase();
  const match = (...terms: string[]) => !q || terms.some((x) => x.toLowerCase().includes(q));

  const applyProviderPreset = (kind: string) => {
    const p = presets[kind];
    setProvKind(kind);
    if (p) {
      setProvLabel(p.label);
      setProvBase(p.base);
      setProvProtocol(p.protocol);
      setProvModelsText((p.models || []).join(", "));
    } else {
      setProvLabel(kind === "custom" ? "Custom API" : kind);
      setProvBase("");
      setProvProtocol("openai");
      setProvModelsText("");
    }
  };

  const handleSaveProvider = async () => {
    if (!provBase.trim()) {
      toast.error(ru ? "Укажите Base URL" : "Base URL required");
      return;
    }
    setProvBusy(true);
    try {
      await api.saveProvider({
        kind: provKind,
        label: provLabel.trim() || provKind,
        base: provBase.trim(),
        protocol: provProtocol,
        api_key: provKey.trim(),
        models: provModelsText,
      });
      setProvKey("");
      toast.success(ru ? "Провайдер сохранён" : "Provider saved");
      await loadProviders();
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setProvBusy(false);
    }
  };

  const handleTestProvider = async (pid: string) => {
    setTestingPid(pid);
    try {
      const res = await api.testProvider(pid);
      if (res.ok) {
        toast.success(
          ru
            ? `Подключение OK · найдено моделей: ${res.models?.length || 0}`
            : `Connected OK · ${res.models?.length || 0} models`,
        );
        await loadProviders();
        await onRefreshModels();
      } else {
        toast.error(res.error || (ru ? "Ошибка проверки API" : "API check failed"));
      }
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setTestingPid("");
    }
  };

  const handleDeleteProvider = async (pid: string) => {
    try {
      await api.deleteProvider(pid);
      toast.success(ru ? "Провайдер удалён" : "Provider removed");
      await loadProviders();
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleToggleOrchestrator = async (enabled: boolean, modelOverride?: string) => {
    const targetModel = (modelOverride !== undefined ? modelOverride : prefs.orchestratorModel).trim();
    try {
      const res = await api.setOrchestrator(targetModel, enabled && Boolean(targetModel));
      prefs.patchPrefs({
        orchestratorModel: res.model,
        useOrchestrator: res.enabled,
      });
      toast.success(
        res.enabled
          ? ru
            ? `Оркестратор включён: ${res.model}`
            : `Orchestrator enabled: ${res.model}`
          : ru
            ? "Оркестратор выключен (прямой путь GPU 0)"
            : "Orchestrator disabled (direct GPU 0 path)",
      );
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleCreateUser = async () => {
    if (!newUser.trim() || newUserPass.length < 4) return;
    try {
      await api.createUser({
        username: newUser.trim(),
        password: newUserPass,
        display_name: newUserDisplay.trim() || newUser.trim(),
      });
      setNewUser("");
      setNewUserPass("");
      setNewUserDisplay("");
      toast.success(ru ? "Аккаунт сотрудника создан" : "Employee account created");
      await loadUsers();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSavePreset = () => {
    const clean = presetName.trim();
    if (!clean) return;
    const next = [
      {
        id: `rp_${Date.now()}`,
        name: clean,
        created: Date.now(),
        data: extractSyncablePrefs(prefs),
      },
      ...prefs.savedPresets,
    ].slice(0, 12);
    prefs.setPref("savedPresets", next);
    setPresetName("");
    toast.success(ru ? `Пресет «${clean}» сохранён` : `Preset "${clean}" saved`);
  };

  const handleExportProfile = () => {
    const blob = new Blob([prefs.exportProfileJson()], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "miyori-rudex-profile.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleImportProfile = (file: File | undefined) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || "{}"));
        if (parsed && typeof parsed === "object") {
          prefs.patchPrefs(parsed);
          toast.success(ru ? "Профиль оформления импортирован" : "Profile imported");
        }
      } catch {
        toast.error(ru ? "Некорректный JSON-файл профиля" : "Invalid profile JSON");
      }
    };
    reader.readAsText(file);
  };

  const TABS: { id: StudioTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
    { id: "appearance", label: ru ? "Оформление" : "Appearance", icon: Palette },
    { id: "demeanor", label: ru ? "Манера и Агент" : "Mood & Agent", icon: Sparkles },
    { id: "providers", label: ru ? "API и Оркестратор" : "API & Orchestrator", icon: CloudCog },
    { id: "account", label: ru ? "Аккаунт и команда" : "Account & Team", icon: Users },
    { id: "presets", label: ru ? "Пресеты" : "Presets", icon: Layers },
    { id: "lang", label: ru ? "Язык и Хоткеи" : "Language & Keys", icon: Globe },
  ];

  const apiOrAllModels = models.filter((m) => m.id.startsWith("api:") || m.backend !== "external");

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-3 backdrop-blur-[2px] sm:p-5">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-dialog-title"
        className="miyori-card flex max-h-[90dvh] w-full max-w-4xl flex-col overflow-hidden border border-[var(--border)] bg-[var(--surface)] shadow-2xl"
      >
        {/* Top Header */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)] px-4 py-3 sm:px-5">
          <div id="settings-dialog-title" className="flex items-center gap-2 font-semibold text-[var(--text)]">
            <SlidersHorizontal className="h-4 w-4 text-[var(--accent)]" />
            <span>{ru ? "Студия кастомизации Miyori × Rudex" : "Miyori × Rudex Customization Studio"}</span>
          </div>
          <div className="flex items-center gap-2">
            <div className="relative">
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-[var(--muted)]" />
              <input
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder={ru ? "Поиск настроек..." : "Search settings..."}
                className="h-7 w-40 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] pl-8 pr-2 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none sm:w-52"
              />
            </div>
            <button
              type="button"
              aria-label="Close settings"
              onClick={onClose}
              className="cursor-pointer rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--text)]"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {/* Navigation Pills */}
        <div className="flex gap-1 overflow-x-auto border-b border-[var(--border)] bg-[var(--surface-2)] px-3 py-2">
          {TABS.map((tItem) => {
            const Icon = tItem.icon;
            const active = tab === tItem.id;
            return (
              <button
                key={tItem.id}
                type="button"
                onClick={() => setTab(tItem.id)}
                className={`flex shrink-0 cursor-pointer items-center gap-1.5 rounded-xl px-3 py-1.5 text-xs font-medium transition-colors ${
                  active
                    ? "border border-[var(--accent-border)] bg-[var(--surface)] text-[var(--accent)] shadow-xs"
                    : "text-[var(--text-2)] hover:text-[var(--text)]"
                }`}
              >
                <Icon className="h-3.5 w-3.5" />
                <span>{tItem.label}</span>
              </button>
            );
          })}
        </div>

        {/* Body */}
        <div className="min-h-0 flex-1 overflow-y-auto p-4 text-sm sm:p-5">
          {tab === "appearance" && (
            <div className="space-y-6">
              {match("тема", "theme", "color", "claude", "codex", "tokyo", "miyori", "цвет") && (
                <div>
                  <div className="mb-2 flex items-center justify-between">
                    <label className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">
                      {ru ? "Темы Rudex и Miyori" : "Rudex & Miyori Themes"}
                    </label>
                    <button
                      type="button"
                      onClick={() => prefs.setPref("themePreset", "custom")}
                      className={`cursor-pointer rounded-lg border px-2.5 py-1 text-xs ${
                        prefs.themePreset === "custom"
                          ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
                      }`}
                    >
                      {ru ? "Своя тема (HEX)" : "Custom Hex"}
                    </button>
                  </div>

                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 md:grid-cols-5">
                    {RUDEX_THEMES.map((th) => {
                      const active = prefs.themePreset === th.id;
                      return (
                        <button
                          key={th.id}
                          type="button"
                          onClick={() => prefs.setPref("themePreset", th.id)}
                          className={`flex cursor-pointer flex-col gap-1.5 rounded-xl border p-2 text-left text-xs transition-all ${
                            active
                              ? "border-[var(--accent)] ring-1 ring-[var(--accent)]"
                              : "border-[var(--border)] hover:border-[var(--accent)]"
                          }`}
                          style={{ backgroundColor: th.bg, color: th.text }}
                        >
                          <div className="flex items-center justify-between">
                            <div className="flex items-center gap-1">
                              <span className="h-3 w-3 rounded-full" style={{ backgroundColor: th.accent }} />
                              <span className="h-3 w-3 rounded-full border border-white/20" style={{ backgroundColor: th.surface }} />
                            </div>
                            {active && <Check className="h-3.5 w-3.5" style={{ color: th.accent }} />}
                          </div>
                          <span className="truncate font-medium">{ru ? th.nameRu : th.nameEn}</span>
                        </button>
                      );
                    })}
                  </div>

                  {prefs.themePreset === "custom" && (
                    <div className="mt-3 grid grid-cols-2 gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 sm:grid-cols-4">
                      {(
                        [
                          { k: "customBg", label: ru ? "Фон" : "Background" },
                          { k: "customSurface", label: ru ? "Карточки" : "Surface" },
                          { k: "customText", label: ru ? "Текст" : "Text" },
                          { k: "customAccent", label: ru ? "Акцент" : "Accent" },
                        ] as const
                      ).map((c) => (
                        <label key={c.k} className="flex items-center justify-between gap-2 text-xs">
                          <span>{c.label}</span>
                          <input
                            type="color"
                            value={prefs[c.k]}
                            onChange={(e) => prefs.setPref(c.k, e.target.value)}
                            className="h-7 w-10 cursor-pointer rounded border border-[var(--border)] bg-transparent"
                          />
                        </label>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {match("стиль", "style", "antigravity", "claude", "codex", "opencode") && (
                <div>
                  <label className="mb-2 block text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">
                    {ru ? "Стиль интерфейса (UI Layout)" : "UI Layout Style"}
                  </label>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
                    {UI_STYLE_OPTIONS.map((st) => {
                      const active = prefs.uiStyle === st.id;
                      return (
                        <button
                          key={st.id}
                          type="button"
                          onClick={() => prefs.setPref("uiStyle", st.id as UiStyleId)}
                          className={`cursor-pointer rounded-xl border p-2.5 text-left text-xs ${
                            active
                              ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                              : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                          }`}
                        >
                          <div className="font-semibold">{ru ? st.labelRu : st.labelEn}</div>
                          <div className="mt-1 text-[11px] opacity-80">{ru ? st.descRu : st.descEn}</div>
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {match("радиус", "скругление", "граф", "фон", "стекло", "обои", "снег", "radius", "glass", "gradient") && (
                <div className="grid grid-cols-1 gap-4 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3.5 sm:grid-cols-2">
                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-[var(--text-2)]">
                      {ru ? "Скругление элементов" : "Corner Radius"}
                    </label>
                    <div className="flex flex-wrap gap-1.5">
                      {CORNER_PRESETS.map((cr) => (
                        <button
                          key={cr.value}
                          type="button"
                          onClick={() => prefs.setPref("cornerRadius", cr.value)}
                          className={`cursor-pointer rounded-lg border px-2 py-1 text-xs ${
                            prefs.cornerRadius === cr.value
                              ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                              : "border-[var(--border)] text-[var(--text-2)]"
                          }`}
                        >
                          {ru ? cr.labelRu : cr.labelEn}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="mb-1.5 block text-xs font-medium text-[var(--text-2)]">
                      {ru ? "Градиент / фон" : "Background Gradient"}
                    </label>
                    <div className="flex flex-wrap gap-1.5">
                      {BG_GRADIENTS.map((bg) => (
                        <button
                          key={bg.id}
                          type="button"
                          onClick={() => prefs.setPref("bgGradient", bg.id as BgGradientId)}
                          className={`cursor-pointer rounded-lg border px-2 py-1 text-xs ${
                            prefs.bgGradient === bg.id
                              ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                              : "border-[var(--border)] text-[var(--text-2)]"
                          }`}
                        >
                          {ru ? bg.labelRu : bg.labelEn}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                      {ru ? `Размытие стекла (${prefs.glassBlur}px)` : `Glass Blur (${prefs.glassBlur}px)`}
                    </label>
                    <input
                      type="range"
                      min={0}
                      max={20}
                      value={prefs.glassBlur}
                      onChange={(e) => prefs.setPref("glassBlur", Number(e.target.value))}
                      className="w-full accent-[var(--accent)]"
                    />
                  </div>

                  <div>
                    <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                      {ru ? `Плотность карточек (${prefs.surfaceOpacity}%)` : `Card Opacity (${prefs.surfaceOpacity}%)`}
                    </label>
                    <input
                      type="range"
                      min={75}
                      max={100}
                      value={prefs.surfaceOpacity}
                      onChange={(e) => prefs.setPref("surfaceOpacity", Number(e.target.value))}
                      className="w-full accent-[var(--accent)]"
                    />
                  </div>

                  <div className="sm:col-span-2 flex flex-wrap items-center justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <input
                        value={prefs.wallpaperUrl}
                        onChange={(e) => prefs.setPref("wallpaperUrl", e.target.value)}
                        placeholder={ru ? "URL обоев фона (необязательно)..." : "Custom background wallpaper URL..."}
                        className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs focus:border-[var(--accent)] focus:outline-none"
                      />
                    </div>
                    <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text)]">
                      <input
                        type="checkbox"
                        checked={prefs.atmosphereSnow}
                        onChange={(e) => prefs.setPref("atmosphereSnow", e.target.checked)}
                        className="accent-[var(--accent)]"
                      />
                      <span>{ru ? "Атмосфера / лёгкий снег" : "Subtle snow atmosphere"}</span>
                    </label>
                    <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text)]">
                      <input
                        type="checkbox"
                        checked={prefs.zenMode}
                        onChange={(e) => prefs.setPref("zenMode", e.target.checked)}
                        className="accent-[var(--accent)]"
                      />
                      <span>{ru ? "Дзен-режим (Ctrl+Alt+H)" : "Zen mode (Ctrl+Alt+H)"}</span>
                    </label>
                  </div>
                </div>
              )}

              {match("шрифт", "font", "ширина", "width", "size") && (
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-5">
                  <div>
                    <label className="mb-1 block text-xs text-[var(--text-2)]">
                      {ru ? "Шрифт UI" : "UI Font"}
                    </label>
                    <select
                      value={prefs.uiFont}
                      onChange={(e) => prefs.setPref("uiFont", e.target.value as FontChoice)}
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
                    >
                      <option value="ibm">IBM Plex Sans</option>
                      <option value="inter">Inter</option>
                      <option value="system">System UI</option>
                      <option value="mono">JetBrains Mono</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-[var(--text-2)]">
                      {ru ? "Шрифт чата" : "Chat Font"}
                    </label>
                    <select
                      value={prefs.chatFont}
                      onChange={(e) => prefs.setPref("chatFont", e.target.value as FontChoice)}
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
                    >
                      <option value="ibm">IBM Plex Sans</option>
                      <option value="inter">Inter</option>
                      <option value="system">System UI</option>
                      <option value="mono">JetBrains Mono</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-[var(--text-2)]">
                      {ru ? "Шрифт кода" : "Code Font"}
                    </label>
                    <select
                      value={prefs.codeFont}
                      onChange={(e) => prefs.setPref("codeFont", e.target.value as FontChoice)}
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
                    >
                      <option value="mono">JetBrains Mono</option>
                      <option value="ibm">IBM Plex Sans</option>
                      <option value="system">System Mono</option>
                    </select>
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-[var(--text-2)]">
                      {ru ? `Размер (${prefs.fontSize}px)` : `Size (${prefs.fontSize}px)`}
                    </label>
                    <input
                      type="range"
                      min={13}
                      max={18}
                      value={prefs.fontSize}
                      onChange={(e) => prefs.setPref("fontSize", Number(e.target.value))}
                      className="mt-2.5 w-full accent-[var(--accent)]"
                    />
                  </div>
                  <div>
                    <label className="mb-1 block text-xs text-[var(--text-2)]">
                      {ru ? "Ширина ленты" : "Thread Width"}
                    </label>
                    <select
                      value={prefs.chatWidth}
                      onChange={(e) => prefs.setPref("chatWidth", Number(e.target.value) as 680 | 780 | 960)}
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
                    >
                      <option value={680}>{ru ? "Узкая (680px)" : "Compact (680px)"}</option>
                      <option value={780}>{ru ? "Средняя (780px)" : "Balanced (780px)"}</option>
                      <option value={960}>{ru ? "Широкая (960px)" : "Wide (960px)"}</option>
                    </select>
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === "demeanor" && (
            <div className="space-y-5">
              <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3.5 py-2.5 text-xs text-[var(--text)]">
                {ru
                  ? "Настроение и качества манеры общения задаются здесь и передаются в системный промпт агента. Переключатели «Мышление» и «Усилие» находятся прямо на панели ввода чата."
                  : "Agent demeanor and communication personality live here and inject into the system prompt. Reasoning Thinking & Effort toggles live directly on the chat composer bar."}
              </div>

              <div>
                <label className="mb-2 block text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">
                  {ru ? "Настроение / Базовая манера общения" : "Base Conversational Demeanor"}
                </label>
                <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                  {(["balanced", "warm", "concise", "formal", "mentor", "witty"] as TonePreset[]).map((toneId) => (
                    <button
                      key={toneId}
                      type="button"
                      onClick={() => prefs.setPref("defaultTone", toneId)}
                      className={`cursor-pointer rounded-xl border px-3 py-2 text-left text-xs font-medium ${
                        prefs.defaultTone === toneId
                          ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                      }`}
                    >
                      {toneLabel(toneId, prefs.lang)}
                    </button>
                  ))}
                </div>
              </div>

              {/* Conversational trait pills */}
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                  <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Теплота общения" : "Warmth"}
                  </div>
                  <div className="grid grid-cols-3 gap-1">
                    {(
                      [
                        { v: "restrained", l: ru ? "Сдержанно" : "Restrained" },
                        { v: "default", l: ru ? "Обычно" : "Default" },
                        { v: "warm", l: ru ? "Тепло" : "Warm" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => prefs.setPref("traits", { ...prefs.traits, warmth: opt.v })}
                        className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                          prefs.traits.warmth === opt.v
                            ? "bg-[var(--accent)] text-white"
                            : "bg-[var(--surface)] text-[var(--text-2)]"
                        }`}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                  <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Краткость ответов" : "Brevity"}
                  </div>
                  <div className="grid grid-cols-3 gap-1">
                    {(
                      [
                        { v: "short", l: ru ? "Кратко" : "Concise" },
                        { v: "balanced", l: ru ? "Баланс" : "Balanced" },
                        { v: "detailed", l: ru ? "Подробно" : "Detailed" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => prefs.setPref("traits", { ...prefs.traits, brevity: opt.v })}
                        className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                          prefs.traits.brevity === opt.v
                            ? "bg-[var(--accent)] text-white"
                            : "bg-[var(--surface)] text-[var(--text-2)]"
                        }`}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                  <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Структура и списки" : "Structure"}
                  </div>
                  <div className="grid grid-cols-3 gap-1">
                    {(
                      [
                        { v: "prose", l: ru ? "Абзацами" : "Prose" },
                        { v: "balanced", l: ru ? "Смешанная" : "Balanced" },
                        { v: "lists", l: ru ? "Списками" : "Lists" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => prefs.setPref("traits", { ...prefs.traits, structure: opt.v })}
                        className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                          prefs.traits.structure === opt.v
                            ? "bg-[var(--accent)] text-white"
                            : "bg-[var(--surface)] text-[var(--text-2)]"
                        }`}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>
                </div>

                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                  <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Эмодзи в ответах" : "Emoji usage"}
                  </div>
                  <div className="grid grid-cols-3 gap-1">
                    {(
                      [
                        { v: "none", l: ru ? "Выкл" : "Off" },
                        { v: "rare", l: ru ? "Редко" : "Rare" },
                        { v: "moderate", l: ru ? "Уместно" : "Moderate" },
                      ] as const
                    ).map((opt) => (
                      <button
                        key={opt.v}
                        type="button"
                        onClick={() => prefs.setPref("traits", { ...prefs.traits, emoji: opt.v })}
                        className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                          prefs.traits.emoji === opt.v
                            ? "bg-[var(--accent)] text-white"
                            : "bg-[var(--surface)] text-[var(--text-2)]"
                        }`}
                      >
                        {opt.l}
                      </button>
                    ))}
                  </div>
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                  {ru ? "Свои инструкции по характеру и стилю ответов" : "Custom Demeanor Instructions"}
                </label>
                <textarea
                  rows={3}
                  value={prefs.customTone}
                  onChange={(e) => prefs.setPref("customTone", e.target.value)}
                  placeholder={
                    ru
                      ? "Например: Всегда обращайся на «Вы», сначала давай готовое решение, потом объяснение..."
                      : "Optional persona instructions injected into system prompt..."
                  }
                  className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
                />
              </div>

              <div className="space-y-2 border-t border-[var(--border)] pt-3">
                <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
                  <input
                    type="checkbox"
                    checked={prefs.showTelemetry}
                    onChange={(e) => prefs.setPref("showTelemetry", e.target.checked)}
                    className="accent-[var(--accent)]"
                  />
                  <span>
                    {ru
                      ? "Показывать телеметрию под ответами (tok/s, токены входа/выхода, % кэша)"
                      : "Show live tok/s, prompt tokens, and cache hit telemetry under replies"}
                  </span>
                </label>
                <label className="flex cursor-pointer items-start gap-2 text-xs text-[var(--text-2)]">
                  <input
                    type="checkbox"
                    checked={prefs.autoCompact}
                    onChange={(e) => prefs.setPref("autoCompact", e.target.checked)}
                    className="mt-0.5 accent-[var(--accent)]"
                  />
                  <span>
                    {ru
                      ? "Авто-сжатие при 85% от 512K контекста (явная фиксация чекпоинта и сохранение фактов в Память)"
                      : "Auto-compress context before 512K overflow with explicit checkpoint and durable memory"}
                  </span>
                </label>
              </div>
            </div>
          )}

          {tab === "providers" && (
            <div className="space-y-5">
              {/* Orchestrator assignment card */}
              <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] p-3.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <div className="text-sm font-semibold text-[var(--text)]">
                      {ru ? "Модель-оркестратор по API" : "External API Orchestrator"}
                    </div>
                    <p className="text-xs text-[var(--text-2)]">
                      {ru
                        ? "Когда оркестратор включён, выбранная API-модель планирует сложные задачи и при необходимости вызывает локального воркера GPU 0."
                        : "When enabled, this API model plans tasks and delegates subtasks to local GPU 0."}
                    </p>
                  </div>
                  <label className="flex cursor-pointer items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium">
                    <input
                      type="checkbox"
                      checked={prefs.useOrchestrator}
                      onChange={(e) => void handleToggleOrchestrator(e.target.checked)}
                      className="accent-[var(--accent)]"
                    />
                    <span>{prefs.useOrchestrator ? (ru ? "Включён" : "Enabled") : ru ? "Выключен" : "Disabled"}</span>
                  </label>
                </div>

                <div className="mt-3 flex flex-wrap gap-2">
                  <select
                    aria-label={ru ? "Модель-оркестратор" : "Orchestrator model"}
                    value={prefs.orchestratorModel}
                    onChange={(e) => void handleToggleOrchestrator(true, e.target.value)}
                    className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--text)]"
                  >
                    <option value="">{ru ? "— Выберите модель-оркестратор —" : "— Select orchestrator model —"}</option>
                    {apiOrAllModels.map((m) => (
                      <option key={m.id} value={m.id}>
                        {m.label} ({m.id})
                      </option>
                    ))}
                  </select>
                </div>
              </div>

              {/* Add Provider Form */}
              <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
                <div className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">
                  {ru ? "Подключить нового API-провайдера" : "Connect External API Provider"}
                </div>

                <div className="flex flex-wrap gap-1.5">
                  {(["openai", "anthropic", "gemini", "openrouter", "deepseek", "groq", "xai", "custom"] as const).map(
                    (k) => (
                      <button
                        key={k}
                        type="button"
                        onClick={() => applyProviderPreset(k)}
                        className={`cursor-pointer rounded-lg border px-2.5 py-1 text-xs font-medium ${
                          provKind === k
                            ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                            : "border-[var(--border)] text-[var(--text-2)]"
                        }`}
                      >
                        {presets[k]?.label || k}
                      </button>
                    ),
                  )}
                </div>

                <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <input
                    value={provLabel}
                    onChange={(e) => setProvLabel(e.target.value)}
                    placeholder={ru ? "Название (например: OpenAI Prod)" : "Label (e.g. OpenAI Prod)"}
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                  />
                  <select
                    value={provProtocol}
                    onChange={(e) => setProvProtocol(e.target.value as "openai" | "anthropic")}
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                  >
                    <option value="openai">OpenAI-compatible (/v1/chat/completions)</option>
                    <option value="anthropic">Anthropic Claude (/v1/messages)</option>
                  </select>
                  <input
                    value={provBase}
                    onChange={(e) => setProvBase(e.target.value)}
                    placeholder="https://api.openai.com/v1"
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
                  />
                  <input
                    type="password"
                    value={provKey}
                    onChange={(e) => setProvKey(e.target.value)}
                    placeholder={ru ? "API-ключ (sk-...)" : "API Key (sk-...)"}
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
                  />
                </div>

                <input
                  value={provModelsText}
                  onChange={(e) => setProvModelsText(e.target.value)}
                  placeholder={ru ? "Модели через запятую (или загрузите кнопкой «Проверить»)" : "Models comma-separated..."}
                  className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
                />

                <div className="flex justify-end">
                  <button
                    type="button"
                    disabled={provBusy || !provBase.trim()}
                    onClick={() => void handleSaveProvider()}
                    className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-45"
                  >
                    {provBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                    <span>{ru ? "Сохранить провайдера" : "Save provider"}</span>
                  </button>
                </div>
              </div>

              {/* Connected providers list */}
              <div className="space-y-2">
                {providers.length === 0 ? (
                  <div className="rounded-xl border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--muted)]">
                    {ru
                      ? "Внешние API пока не добавлены. Добавьте ключ выше — он хранится только на сервере с правами 0600 и маскируется в интерфейсе."
                      : "No external APIs configured yet. Keys are stored server-side only (0600)."}
                  </div>
                ) : (
                  providers.map((p) => (
                    <div
                      key={p.id}
                      className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 text-xs"
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex items-center gap-2 font-medium text-[var(--text)]">
                          <span>{p.label}</span>
                          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--muted)]">
                            {p.protocol}
                          </span>
                          {p.masked_key && (
                            <span className="rounded bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--accent)]">
                              {p.masked_key}
                            </span>
                          )}
                        </div>
                        <div className="mt-0.5 truncate font-mono text-[11px] text-[var(--muted)]">{p.base}</div>
                        {p.models.length > 0 && (
                          <div className="mt-1 truncate text-[11px] text-[var(--text-2)]">
                            {p.models.slice(0, 6).join(", ")}
                            {p.models.length > 6 ? ` (+${p.models.length - 6})` : ""}
                          </div>
                        )}
                      </div>
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          disabled={testingPid === p.id}
                          onClick={() => void handleTestProvider(p.id)}
                          className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-medium text-[var(--text)] hover:border-[var(--accent)]"
                        >
                          {testingPid === p.id && <Loader2 className="h-3 w-3 animate-spin" />}
                          <span>{ru ? "Проверить и загрузить модели" : "Test & Fetch Models"}</span>
                        </button>
                        <button
                          type="button"
                          aria-label="Delete provider"
                          onClick={() => void handleDeleteProvider(p.id)}
                          className="cursor-pointer rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--danger)]"
                        >
                          <Trash2 className="h-4 w-4" />
                        </button>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </div>
          )}

          {tab === "account" && (
            <div className="space-y-5">
              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
                <div className="font-semibold text-[var(--text)]">
                  {ru ? "Текущий аккаунт:" : "Signed in as:"}{" "}
                  <span className="font-mono text-[var(--accent)]">{user?.username || "miyori"}</span> (
                  {user?.role === "admin" ? (ru ? "Администратор" : "Admin") : ru ? "Сотрудник" : "Member"})
                </div>
                <p className="mt-1 text-[var(--muted)]">
                  {ru
                    ? "Все ваши чаты, проекты и настройки оформления изолированы от других аккаунтов и синхронизируются между ПК и телефоном."
                    : "Your sessions, projects, memories, and UI customization stay isolated from other users and sync across devices."}
                </p>

                <div className="mt-3 grid grid-cols-1 gap-2 sm:grid-cols-3">
                  <input
                    type="password"
                    value={curPass}
                    onChange={(e) => setCurPass(e.target.value)}
                    placeholder={ru ? "Текущий пароль" : "Current password"}
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
                  />
                  <input
                    type="password"
                    value={nextPass}
                    onChange={(e) => setNextPass(e.target.value)}
                    placeholder={ru ? "Новый пароль (мин. 4)" : "New password"}
                    className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
                  />
                  <button
                    type="button"
                    onClick={async () => {
                      try {
                        await api.changePassword(curPass, nextPass);
                        setCurPass("");
                        setNextPass("");
                        toast.success(ru ? "Пароль обновлён" : "Password updated");
                      } catch (e) {
                        toast.error(e instanceof Error ? e.message : String(e));
                      }
                    }}
                    disabled={!curPass || nextPass.length < 4}
                    className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 font-medium text-[var(--accent)] disabled:opacity-40"
                  >
                    <KeyRound className="h-3.5 w-3.5" />
                    <span>{ru ? "Сменить пароль" : "Change password"}</span>
                  </button>
                </div>
              </div>

              {user?.role === "admin" && (
                <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
                  <div className="text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">
                    {ru ? "Аккаунты сотрудников (изолированные сессии)" : "Team Accounts (Isolated Sessions)"}
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                    <input
                      value={newUser}
                      onChange={(e) => setNewUser(e.target.value)}
                      placeholder={ru ? "Логин (напр. ivan)" : "Username (e.g. ivan)"}
                      className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                    />
                    <input
                      value={newUserDisplay}
                      onChange={(e) => setNewUserDisplay(e.target.value)}
                      placeholder={ru ? "Имя (Иван Петров)" : "Display name"}
                      className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                    />
                    <input
                      type="password"
                      value={newUserPass}
                      onChange={(e) => setNewUserPass(e.target.value)}
                      placeholder={ru ? "Пароль" : "Password"}
                      className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                    />
                    <button
                      type="button"
                      disabled={!newUser.trim() || newUserPass.length < 4}
                      onClick={() => void handleCreateUser()}
                      className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-2 text-xs font-medium text-white disabled:opacity-45"
                    >
                      <UserPlus className="h-3.5 w-3.5" />
                      <span>{ru ? "Добавить" : "Create"}</span>
                    </button>
                  </div>

                  <div className="space-y-1.5">
                    {users.map((u) => (
                      <div
                        key={u.username}
                        className="flex items-center justify-between rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                      >
                        <div>
                          <span className="font-mono font-semibold text-[var(--text)]">{u.username}</span>{" "}
                          <span className="text-[var(--text-2)]">· {u.display_name}</span>{" "}
                          <span className="rounded bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] text-[var(--muted)]">
                            {u.role}
                          </span>
                        </div>
                        {u.role !== "admin" && (
                          <button
                            type="button"
                            onClick={async () => {
                              await api.deleteUser(u.username);
                              toast.success(ru ? "Аккаунт удалён" : "Account removed");
                              await loadUsers();
                            }}
                            className="cursor-pointer p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {tab === "presets" && (
            <div className="space-y-4">
              <div className="flex flex-wrap gap-2">
                <input
                  value={presetName}
                  onChange={(e) => setPresetName(e.target.value)}
                  placeholder={ru ? "Название нового пресета..." : "Preset name..."}
                  className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs"
                />
                <button
                  type="button"
                  disabled={!presetName.trim()}
                  onClick={handleSavePreset}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-3.5 py-2 text-xs font-medium text-white disabled:opacity-45"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>{ru ? "Сохранить текущий стиль" : "Save current preset"}</span>
                </button>
              </div>

              <div className="space-y-2">
                {prefs.savedPresets.map((pr) => (
                  <div
                    key={pr.id}
                    className="flex items-center justify-between rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs"
                  >
                    <span className="font-medium text-[var(--text)]">{pr.name}</span>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => {
                          prefs.patchPrefs(pr.data);
                          toast.success(ru ? `Применён пресет «${pr.name}»` : `Applied "${pr.name}"`);
                        }}
                        className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--surface)] px-2.5 py-1 text-[var(--accent)]"
                      >
                        {ru ? "Применить" : "Apply"}
                      </button>
                      <button
                        type="button"
                        onClick={() =>
                          prefs.setPref(
                            "savedPresets",
                            prefs.savedPresets.filter((x) => x.id !== pr.id),
                          )
                        }
                        className="cursor-pointer p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                ))}
              </div>

              <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-4 text-xs">
                <button
                  type="button"
                  onClick={handleExportProfile}
                  className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-[var(--text)]"
                >
                  <Download className="h-3.5 w-3.5" />
                  <span>{ru ? "Экспорт профиля (.json)" : "Export profile (.json)"}</span>
                </button>
                <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-[var(--text)]">
                  <Upload className="h-3.5 w-3.5" />
                  <span>{ru ? "Импорт (.json)" : "Import (.json)"}</span>
                  <input
                    type="file"
                    accept="application/json,.json"
                    className="hidden"
                    onChange={(e) => handleImportProfile(e.target.files?.[0])}
                  />
                </label>
                <button
                  type="button"
                  onClick={() => {
                    prefs.resetAppearance();
                    toast.info(ru ? "Оформление сброшено на стандартное" : "Appearance reset to defaults");
                  }}
                  className="ml-auto inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-2 text-[var(--danger)]"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  <span>{ru ? "Сброс внешнего вида" : "Reset appearance"}</span>
                </button>
              </div>
            </div>
          )}

          {tab === "lang" && (
            <div className="space-y-5">
              <div>
                <label className="mb-2 block text-xs font-semibold uppercase tracking-wide text-[var(--muted)]">
                  {ru ? "Язык интерфейса" : "Interface Language"}
                </label>
                <div className="grid max-w-sm grid-cols-2 gap-2">
                  <button
                    type="button"
                    onClick={() => prefs.setPref("lang", "ru")}
                    className={`cursor-pointer rounded-xl border py-2.5 text-xs font-medium ${
                      prefs.lang === "ru"
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
                    }`}
                  >
                    Русский (RU)
                  </button>
                  <button
                    type="button"
                    onClick={() => prefs.setPref("lang", "en")}
                    className={`cursor-pointer rounded-xl border py-2.5 text-xs font-medium ${
                      prefs.lang === "en"
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
                    }`}
                  >
                    English (EN)
                  </button>
                </div>
              </div>

              <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
                <div className="mb-2 font-semibold text-[var(--text)]">
                  {ru ? "Горячие клавиши и команды" : "Keyboard Shortcuts & Commands"}
                </div>
                <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 font-mono">
                  <div>Ctrl + Alt + P — {ru ? "Открыть Студию настроек" : "Open Customization Studio"}</div>
                  <div>Ctrl + Alt + L — {ru ? "Переключить язык RU ↔ EN" : "Switch language RU ↔ EN"}</div>
                  <div>Ctrl + Alt + H — {ru ? "Дзен-режим (скрыть панели)" : "Zen mode (hide chrome)"}</div>
                  <div>/ — {ru ? "Меню быстрых слэш-команд" : "Open slash commands menu"}</div>
                </div>
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
