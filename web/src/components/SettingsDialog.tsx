"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import {
  Activity,
  Bot,
  Check,
  CloudCog,
  Cpu,
  Database,
  Download,
  Ghost,
  KeyRound,
  Layers,
  Loader2,
  Palette,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Shield,
  SlidersHorizontal,
  Trash2,
  Upload,
  UserCog,
  UserPlus,
  Users,
  Volume2,
  Wrench,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import { toneLabel } from "@/lib/i18n";
import { useFocusTrap } from "@/lib/use-focus-trap";
import { useBrand } from "./BrandProvider";
import { STARTER_PRESETS } from "@/lib/presets";
import {
  BG_GRADIENTS,
  CORNER_PRESETS,
  RUDEX_THEMES,
  UI_STYLE_OPTIONS,
} from "@/lib/rudex-themes";
import type {
  AccountEntry,
  AccountPromptProfile,
  AuthUser,
  BgGradientId,
  CtxVaultStats,
  FontChoice,
  McpCallLogEntry,
  McpCatalogEntry,
  McpServerSnapshot,
  ModelCard,
  PermissionMode,
  PluginEntry,
  PromptCatalogResponse,
  ProviderItem,
  ProviderPreset,
  SkillEntry,
  TelemetrySnapshot,
  TonePreset,
  ToolDescriptor,
  UiStyleId,
} from "@/lib/types";
import { extractSyncablePrefs, usePrefsStore } from "@/store/prefs";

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
  const prefs = usePrefsStore();
  const ru = prefs.lang !== "en";

  const [tab, setTab] = useState<StudioTab>(initialTab);
  const [search, setSearch] = useState("");
  const dialogRef = useRef<HTMLDivElement>(null);
  useFocusTrap(dialogRef, open);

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
  const [reviewModel, setReviewModel] = useState("");

  // Tools, MCP & Skills state
  const [toolsList, setToolsList] = useState<ToolDescriptor[]>([]);
  const [mcpServers, setMcpServers] = useState<string[]>([]);
  const [mcpConfigured, setMcpConfigured] = useState<string[]>([]);
  const [mcpHealth, setMcpHealth] = useState<McpServerSnapshot[]>([]);
  const [mcpLogs, setMcpLogs] = useState<McpCallLogEntry[]>([]);
  const [mcpLogsOpen, setMcpLogsOpen] = useState(false);
  const [mcpProbing, setMcpProbing] = useState(false);
  const [mcpResetting, setMcpResetting] = useState("");
  const [skills, setSkills] = useState<SkillEntry[]>([]);
  const [skillName, setSkillName] = useState("");
  const [skillDesc, setSkillDesc] = useState("");
  const [skillBody, setSkillBody] = useState("");
  const [expandedSkill, setExpandedSkill] = useState("");
  const [skillQuery, setSkillQuery] = useState("");
  const [skillPluginFilter, setSkillPluginFilter] = useState("");
  const [showAllSkills, setShowAllSkills] = useState(false);
  const [plugins, setPlugins] = useState<PluginEntry[]>([]);
  const [pluginBusyId, setPluginBusyId] = useState("");
  const [mcpCatalog, setMcpCatalog] = useState<McpCatalogEntry[]>([]);
  const [mcpCatalogBusy, setMcpCatalogBusy] = useState("");
  const [promptCatalog, setPromptCatalog] = useState<PromptCatalogResponse | null>(null);
  const [promptModelId, setPromptModelId] = useState("qwen4-35b-a3b");
  const [promptSaveBusy, setPromptSaveBusy] = useState(false);
  const isAdmin = user?.role === "admin";
  const brand = useBrand();

  // Context Vault & Data controls
  const [ctxStats, setCtxStats] = useState<CtxVaultStats | null>(null);
  const [confirmClearChats, setConfirmClearChats] = useState(false);

  // Voice voices
  const [voices, setVoices] = useState<{ name: string; lang: string }[]>([]);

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
    if (open) {
      setTab(initialTab);
      setConfirmClearChats(false);
    }
  }, [open, initialTab]);

  const loadProviders = useCallback(async () => {
    try {
      const res = await api.getProviders();
      setProviders(res.providers || []);
      setPresets(res.presets || {});
      setReviewModel(res.review_model || "");
      const st = usePrefsStore.getState();
      const nextModel = res.orchestrator_model || st.orchestratorModel;
      const nextEnabled = Boolean(res.orchestrator_enabled);
      const nextReview = res.review_model || "";
      const patch: Partial<ReturnType<typeof extractSyncablePrefs>> = {};
      if (nextModel !== st.orchestratorModel) patch.orchestratorModel = nextModel;
      if (nextEnabled !== st.useOrchestrator) patch.useOrchestrator = nextEnabled;
      if (nextReview !== st.reviewModel) patch.reviewModel = nextReview;
      if (Object.keys(patch).length > 0) st.patchPrefs(patch);
    } catch {
      // ignore if unauthorized
    }
  }, []);

  const loadToolsAndSkills = useCallback(async () => {
    try {
      const [tr, sr, cr, pr, mr] = await Promise.all([
        api.getTools(),
        api.getSkills(),
        api.getCtxStats(),
        api.getPlugins().catch(() => ({ plugins: [] as PluginEntry[] })),
        api.getMcpCatalog().catch(() => ({ servers: [] as McpCatalogEntry[] })),
      ]);
      setToolsList(tr.tools || []);
      setMcpServers(tr.mcp?.servers || []);
      setMcpConfigured(tr.mcp?.configured || []);
      setMcpHealth(tr.mcp_health || []);
      setSkills(sr.skills || []);
      setCtxStats(cr);
      setPlugins(pr.plugins || []);
      setMcpCatalog(mr.servers || []);
    } catch {
      // ignore offline races
    }
  }, []);

  const loadPromptsCatalog = useCallback(async () => {
    try {
      const res = await api.getPromptsCatalog();
      setPromptCatalog(res);
    } catch {
      // ignore offline races
    }
  }, []);

  const refreshMcpStatus = async (probe = false) => {
    setMcpProbing(true);
    try {
      const res = await api.getMcpStatus(probe);
      setMcpHealth(res.servers || []);
      if (probe) toast.success(ru ? "Проверка MCP выполнена" : "MCP health probe complete");
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setMcpProbing(false);
    }
  };

  const handleResetMcp = async (name: string) => {
    setMcpResetting(name);
    try {
      await api.resetMcpServer(name);
      await refreshMcpStatus(false);
      toast.success(ru ? `Circuit breaker для ${name} сброшен` : `Circuit reset for ${name}`);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    } finally {
      setMcpResetting("");
    }
  };

  const loadMcpLogs = async (server = "") => {
    try {
      const res = await api.getMcpLogs(server, 40);
      setMcpLogs(res.logs || []);
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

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
    void loadToolsAndSkills();
    void loadPromptsCatalog();
    void loadUsers();
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      const updateVoices = () => {
        const list = window.speechSynthesis.getVoices().map((v) => ({ name: v.name, lang: v.lang }));
        if (list.length > 0) setVoices(list);
      };
      updateVoices();
      window.speechSynthesis.addEventListener?.("voiceschanged", updateVoices);
      return () => {
        window.speechSynthesis.removeEventListener?.("voiceschanged", updateVoices);
      };
    }
  }, [open, loadProviders, loadToolsAndSkills, loadUsers]);

  useEffect(() => {
    const selectable = models.filter((m) => m.id.startsWith("api:") || m.backend !== "external");
    if (selectable.length > 0 && !selectable.some((m) => m.id === promptModelId)) {
      setPromptModelId(selectable[0].id);
    }
  }, [models, promptModelId]);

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
    if (typeof window !== "undefined" && !window.confirm(ru ? "Удалить этого API-провайдера?" : "Remove this API provider?")) {
      return;
    }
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
    if (!isAdmin) return;
    const targetModel = (modelOverride !== undefined ? modelOverride : prefs.orchestratorModel).trim();
    try {
      const res = await api.setOrchestrator(targetModel, enabled && Boolean(targetModel));
      prefs.patchPrefs({
        orchestratorModel: res.model,
        useOrchestrator: res.enabled,
        agentMode: res.enabled ? "orchestrator" : prefs.agentMode === "orchestrator" ? "direct" : prefs.agentMode,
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

  const handleSetReviewModel = async (model: string) => {
    if (!isAdmin) return;
    try {
      const res = await api.setReviewModel(model);
      setReviewModel(res.model || "");
      prefs.setPref("reviewModel", res.model || "");
      toast.success(
        res.model
          ? ru
            ? `Модель для ревью (ask_model): ${res.model}`
            : `Review model (ask_model): ${res.model}`
          : ru
            ? "Внешняя модель для ревью отключена"
            : "External review model cleared",
      );
      await onRefreshModels();
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  };

  const handleSaveSkill = async () => {
    if (!skillName.trim() || !skillBody.trim()) return;
    try {
      await api.saveSkill({
        name: skillName.trim(),
        description: skillDesc.trim(),
        body: skillBody.trim(),
      });
      setSkillName("");
      setSkillDesc("");
      setSkillBody("");
      toast.success(ru ? "Навык (SKILL.md) сохранён" : "Skill saved");
      await loadToolsAndSkills();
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

  const toggleToolEnabled = (toolName: string) => {
    const cur = new Set(prefs.disabledTools);
    if (cur.has(toolName)) cur.delete(toolName);
    else cur.add(toolName);
    prefs.setPref("disabledTools", Array.from(cur));
  };

  const playTestChime = () => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      toast.error(ru ? "Озвучивание не поддерживается браузером" : "Voice synthesis is not supported in this browser");
      return;
    }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(
      ru ? `Привет! Голосовое озвучивание ${brand.brandName} настроено.` : `Hello! ${brand.brandName} voice output is ready.`,
    );
    u.lang = ru ? "ru-RU" : "en-US";
    u.rate = prefs.ttsRate || 1;
    const matchVoice = window.speechSynthesis.getVoices().find((v) => v.name === prefs.ttsVoice);
    if (matchVoice) u.voice = matchVoice;
    window.speechSynthesis.speak(u);
  };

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
  const appearanceBlockTerms = [
    ["тема", "цвет", "цвета", "theme", "color", "claude", "codex", "opencode", "dark", "light", "оформление", "rudex", "appearance"],
    ["стиль", "style", "antigravity", "claude", "codex", "opencode", "оформление", "rudex", "appearance"],
    ["скругл", "radius", "corner", "градиент", "gradient", "обои", "wallpaper", "blur", "размыт", "стекло", "оформление", "rudex", "appearance"],
    ["шрифт", "шрифты", "font", "size", "размер", "ширина", "width", "дзен", "zen", "снег", "snow", "оформление", "rudex", "appearance"],
  ];
  const appearanceHasTermMatch =
    !q || appearanceBlockTerms.some((terms) => terms.some((x) => x.toLowerCase().includes(q)));
  const match = (...terms: string[]) =>
    !q || !currentTabMatches || !appearanceHasTermMatch || terms.some((x) => x.toLowerCase().includes(q));
  const apiOrAllModels = models.filter((m) => m.id.startsWith("api:") || m.backend !== "external");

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

          {/* Right Content Pane */}
          <div className="min-w-0 flex-1 overflow-y-auto p-4 text-sm sm:p-6">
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
            {/* 1. GENERAL & HUD */}
            {tab === "general" && (
              <div className="space-y-5">
                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-3">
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
                      <input type="checkbox" checked={prefs.autoScroll} onChange={(e) => prefs.setPref("autoScroll", e.target.checked)} className="accent-[var(--accent)]" />
                    </label>
                    <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
                      <span>{ru ? "Автоматически раскрывать блок «Мышление» (<think>)" : "Auto-expand Thinking blocks by default"}</span>
                      <input type="checkbox" checked={prefs.autoExpandThinking} onChange={(e) => prefs.setPref("autoExpandThinking", e.target.checked)} className="accent-[var(--accent)]" />
                    </label>
                    <label className="flex cursor-pointer items-center justify-between gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
                      <span>{ru ? "Мягкий звуковой сигнал по завершении длинного ответа" : "Play subtle sound chime when reply finishes"}</span>
                      <input type="checkbox" checked={prefs.soundOnDone} onChange={(e) => prefs.setPref("soundOnDone", e.target.checked)} className="accent-[var(--accent)]" />
                    </label>
                  </div>
                </div>

                {/* Live Telemetry HUD (Seppia Panel + Floating + Standalone Page) */}
                <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)]/50 p-4 space-y-3">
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

                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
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
            )}

            {/* 2. PERSONALIZATION & MEMORY */}
            {tab === "demeanor" && (
              <div className="space-y-5">
                {/* Account & Per-Model System Prompts (T-6.6) */}
                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-3">
                  <div>
                    <div className="text-xs font-semibold text-[var(--text)]">
                      {ru ? "Профиль системного промпта аккаунта" : "Account System Prompt Profile"}
                    </div>
                    <p className="mt-0.5 text-[11px] text-[var(--muted)]">
                      {ru
                        ? "Аккаунты team/member автоматически получают бизнес-профиль HARD-PRO Studio без технических правил репозитория."
                        : "team/member accounts automatically receive the HARD-PRO Studio business profile."}
                    </p>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
                    {([
                      { id: "auto", title: ru ? "Авто (по роли)" : "Auto (by role)", desc: ru ? "team/member: Команда · admin: Инженер" : "team/member: Team · admin: Engineering" },
                      { id: "team", title: ru ? "Команда (team)" : "Team", desc: ru ? "Документы, 1С, дизайн, медиа, чистый русский" : "Docs, 1C, design, media" },
                      { id: "engineering", title: ru ? "Инженерный" : "Engineering", desc: ru ? "Код, сервер, тесты, AGENTS.md" : "Code, ops, tests, AGENTS.md" },
                    ] as { id: AccountPromptProfile; title: string; desc: string }[]).map((ap) => (
                      <button
                        key={ap.id}
                        type="button"
                        onClick={() => prefs.setPref("accountProfile", ap.id)}
                        className={`cursor-pointer rounded-xl border p-2.5 text-left ${
                          prefs.accountProfile === ap.id
                            ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                            : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
                        }`}
                      >
                        <div className="text-xs font-semibold">{ap.title}</div>
                        <div className="mt-0.5 text-[10px] opacity-80">{ap.desc}</div>
                      </button>
                    ))}
                  </div>

                  <div className="border-t border-[var(--border)] pt-3 space-y-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <label htmlFor="settings-model-prompt-select" className="text-xs font-semibold text-[var(--text)]">
                        {ru ? "Системный промпт под модель" : "Per-Model System Prompt"}
                      </label>
                      <select
                        id="settings-model-prompt-select"
                        value={promptModelId}
                        onChange={(e) => setPromptModelId(e.target.value)}
                        className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs text-[var(--text)]"
                      >
                        {models
                          .filter((m) => !(m.backend === "external" && (m.context?.max ?? 0) === 0))
                          .map((m) => (
                            <option key={m.id} value={m.id}>
                              {m.label || m.id}
                            </option>
                          ))}
                      </select>
                    </div>
                    {promptCatalog?.resolved?.[promptModelId] && (
                      <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-2 text-[11px] text-[var(--text-2)]">
                        <span className="font-mono font-semibold text-[var(--accent)]">
                          [{promptCatalog.resolved[promptModelId].adapter_key}]
                        </span>{" "}
                        {promptCatalog.resolved[promptModelId].builtin_prompt}
                      </div>
                    )}
                    <textarea
                      aria-label={ru ? "Дополнительный системный промпт для выбранной модели" : "Custom prompt for selected model"}
                      rows={3}
                      value={prefs.modelPrompts[promptModelId] || ""}
                      onChange={(e) =>
                        prefs.setPref("modelPrompts", {
                          ...prefs.modelPrompts,
                          [promptModelId]: e.target.value,
                        })
                      }
                      placeholder={
                        ru
                          ? "Дополнительные инструкции именно для этой модели (стиль, формат вывода, ограничения)..."
                          : "Extra instructions specifically for this model..."
                      }
                      className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
                    />
                    <div className="flex flex-wrap items-center gap-2">
                      {(prefs.modelPrompts[promptModelId] || "").trim() && (
                        <button
                          type="button"
                          onClick={() => {
                            const next = { ...prefs.modelPrompts };
                            delete next[promptModelId];
                            prefs.setPref("modelPrompts", next);
                          }}
                          className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] text-[var(--text-2)] hover:border-[var(--accent)]"
                        >
                          {ru ? "Очистить для модели" : "Clear model override"}
                        </button>
                      )}
                      {isAdmin && (
                        <button
                          type="button"
                          disabled={promptSaveBusy}
                          onClick={async () => {
                            setPromptSaveBusy(true);
                            try {
                              const nextSrv = {
                                ...(promptCatalog?.server_defaults?.model_prompts || {}),
                                ...prefs.modelPrompts,
                              };
                              await api.savePromptDefaults({ model_prompts: nextSrv });
                              await loadPromptsCatalog();
                              toast.success(ru ? "Серверные промпты моделей сохранены (вкл. team)" : "Server model prompts saved");
                            } catch (e) {
                              toast.error(e instanceof Error ? e.message : String(e));
                            } finally {
                              setPromptSaveBusy(false);
                            }
                          }}
                          className="cursor-pointer rounded-lg border border-[var(--accent)]/50 bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)] disabled:opacity-50"
                        >
                          {ru ? "Сохранить как серверный дефолт (вкл. team)" : "Save as server default"}
                        </button>
                      )}
                    </div>
                  </div>
                </div>

                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-2">
                  <label htmlFor="settings-about-user" className="block text-xs font-medium text-[var(--muted)]">
                    {ru ? "О вас, компании и вашей роли (Custom Instructions)" : "About You & Your Role"}
                  </label>
                  <p className="text-[11px] text-[var(--muted)]">
                    {ru
                      ? "Miyori учитывает этот контекст во всех ваших сессиях (должность, конфигурации 1С, серверы, предпочитаемый стек)."
                      : "Miyori keeps this context in system prompt across sessions (role, 1C setup, preferred stack)."}
                  </p>
                  <textarea
                    id="settings-about-user"
                    rows={3}
                    value={prefs.aboutUser}
                    onChange={(e) => prefs.setPref("aboutUser", e.target.value)}
                    placeholder={
                      ru
                        ? "Например: Архитектор 1С и DevOps. Работаю с 1С УТ 11.5, Postgres 16 и Linux сервером hardpro-llm..."
                        : "E.g., Senior Python & 1C architect working with FastAPI and Next.js..."
                    }
                    className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
                  />
                </div>

                <div>
                  <div className="mb-2 block text-xs font-medium text-[var(--muted)]">
                    {ru ? "Настроение и манера общения агента" : "Conversational Demeanor"}
                  </div>
                  <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
                    {(["balanced", "warm", "concise", "formal", "mentor", "witty", "technical", "business_1c", "creative"] as TonePreset[]).map((toneId) => (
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

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                    <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Теплота общения" : "Warmth"}</div>
                    <div className="grid grid-cols-3 gap-1">
                      {([
                        { v: "restrained", l: ru ? "Сдержанно" : "Restrained" },
                        { v: "default", l: ru ? "Обычно" : "Default" },
                        { v: "warm", l: ru ? "Тепло" : "Warm" },
                      ] as const).map((opt) => (
                        <button
                          key={opt.v}
                          type="button"
                          onClick={() => prefs.setPref("traits", { ...prefs.traits, warmth: opt.v })}
                          className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                            prefs.traits.warmth === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                          }`}
                        >
                          {opt.l}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                    <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Краткость ответов" : "Brevity"}</div>
                    <div className="grid grid-cols-3 gap-1">
                      {([
                        { v: "short", l: ru ? "Кратко" : "Concise" },
                        { v: "balanced", l: ru ? "Баланс" : "Balanced" },
                        { v: "detailed", l: ru ? "Подробно" : "Detailed" },
                      ] as const).map((opt) => (
                        <button
                          key={opt.v}
                          type="button"
                          onClick={() => prefs.setPref("traits", { ...prefs.traits, brevity: opt.v })}
                          className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                            prefs.traits.brevity === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                          }`}
                        >
                          {opt.l}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                    <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Структура и списки" : "Structure"}</div>
                    <div className="grid grid-cols-3 gap-1">
                      {([
                        { v: "prose", l: ru ? "Абзацами" : "Prose" },
                        { v: "balanced", l: ru ? "Смешанная" : "Balanced" },
                        { v: "lists", l: ru ? "Списками" : "Lists" },
                      ] as const).map((opt) => (
                        <button
                          key={opt.v}
                          type="button"
                          onClick={() => prefs.setPref("traits", { ...prefs.traits, structure: opt.v })}
                          className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                            prefs.traits.structure === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                          }`}
                        >
                          {opt.l}
                        </button>
                      ))}
                    </div>
                  </div>

                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
                    <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Эмодзи в ответах" : "Emoji usage"}</div>
                    <div className="grid grid-cols-3 gap-1">
                      {([
                        { v: "none", l: ru ? "Выкл" : "Off" },
                        { v: "rare", l: ru ? "Редко" : "Rare" },
                        { v: "moderate", l: ru ? "Уместно" : "Moderate" },
                      ] as const).map((opt) => (
                        <button
                          key={opt.v}
                          type="button"
                          onClick={() => prefs.setPref("traits", { ...prefs.traits, emoji: opt.v })}
                          className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                            prefs.traits.emoji === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                          }`}
                        >
                          {opt.l}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>

                <div>
                  <label htmlFor="settings-custom-tone" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                    {ru ? "Как Miyori должна отвечать (свободные инструкции)" : "Custom Response Instructions"}
                  </label>
                  <textarea
                    id="settings-custom-tone"
                    rows={3}
                    value={prefs.customTone}
                    onChange={(e) => prefs.setPref("customTone", e.target.value)}
                    placeholder={ru ? "Например: Всегда обращайся на «Вы», сначала пиши вывод и команды, затем детали..." : "How should Miyori format & frame answers..."}
                    className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
                  />
                </div>

                <div className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3.5 text-xs">
                  <div className="font-semibold text-[var(--text)]">{ru ? "Память аккаунта" : "Account Memory"}</div>
                  <label className="flex cursor-pointer items-center justify-between gap-2">
                    <span>{ru ? "Использовать сохранённые факты Памяти в новых ответах" : "Reference saved Memory facts in responses"}</span>
                    <input type="checkbox" checked={prefs.memoryEnabled} onChange={(e) => prefs.setPref("memoryEnabled", e.target.checked)} className="accent-[var(--accent)]" />
                  </label>
                  <label className="flex cursor-pointer items-center justify-between gap-2">
                    <span>{ru ? "Автоматически сохранять ключевые факты при /compact сжатии" : "Auto-extract durable facts during compaction"}</span>
                    <input type="checkbox" checked={prefs.autoExtractMemory} onChange={(e) => prefs.setPref("autoExtractMemory", e.target.checked)} className="accent-[var(--accent)]" />
                  </label>
                </div>
              </div>
            )}

            {/* 3. INFERENCE & 512K CONTEXT */}
            {tab === "inference" && (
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
                    <input aria-label="KV Cache Prompt" type="checkbox" checked={prefs.cachePrompt} onChange={(e) => prefs.setPref("cachePrompt", e.target.checked)} className="accent-[var(--accent)]" />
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
            )}

            {/* 4. TOOLS, MCP & SKILLS */}
            {tab === "tools" && (
              <div className="space-y-5">
                {/* Permission Modes */}
                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-2.5">
                  <div className="flex items-center gap-1.5 text-xs font-medium text-[var(--muted)]">
                    <Shield className="h-3.5 w-3.5 text-[var(--accent)]" />
                    <span>{ru ? "Режим безопасности и прав агента" : "Agent Execution Permission Mode"}</span>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4 text-xs">
                    {([
                      {
                        id: "auto",
                        title: ru ? "Автопилот (Полный)" : "Auto (Full Access)",
                        desc: ru ? "Чтение, запись файлов, команды shell, MCP и веб-поиск." : "Full shell, file writes, MCP & web.",
                      },
                      {
                        id: "ask",
                        title: ru ? "Подтверждать" : "Ask Before Write/Exec",
                        desc: ru ? "Чтение свободно; запись файлов, shell и мутации MCP ждут одобрения." : "Reads allowed; writes, shell & MCP mutations ask first.",
                      },
                      {
                        id: "no_shell",
                        title: ru ? "Без терминала" : "No Shell",
                        desc: ru ? "Разрешено писать файлы проекта, но shell заблокирован." : "Files allowed, shell commands blocked.",
                      },
                      {
                        id: "safe_read",
                        title: ru ? "Только чтение" : "Read-Only Audit",
                        desc: ru ? "Блокирует write_file, edit_file и shell на уровне бэкенда." : "Blocks writes & shell on backend.",
                      },
                    ] as { id: PermissionMode; title: string; desc: string }[]).map((pm) => (
                      <button
                        key={pm.id}
                        type="button"
                        onClick={() => prefs.setPref("permissionMode", pm.id)}
                        className={`cursor-pointer rounded-xl border p-3 text-left ${
                          prefs.permissionMode === pm.id
                            ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                            : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
                        }`}
                      >
                        <div className="font-semibold">{pm.title}</div>
                        <div className="mt-1 text-[11px] opacity-80">{pm.desc}</div>
                      </button>
                    ))}
                  </div>
                </div>

                {/* MCP Servers Health & Circuit Breakers (T-3.2) */}
                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                    <div>
                      <div className="font-semibold text-[var(--text)]">
                        {ru ? "Коннекторы MCP и Circuit Breakers" : "MCP Connectors & Circuit Breakers"}
                      </div>
                      <div className="text-[11px] text-[var(--muted)]">
                        {ru
                          ? "Живые пробы tools/list, изоляция сбоев и журнал вызовов с редакцией секретов."
                          : "Live tools/list probes, circuit breaker state, and secret-redacted call history."}
                      </div>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      <button
                        type="button"
                        disabled={mcpProbing}
                        onClick={() => void refreshMcpStatus(true)}
                        className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--text)] hover:border-[var(--accent)] disabled:opacity-50"
                      >
                        <RefreshCw className={`h-3 w-3 ${mcpProbing ? "animate-spin motion-reduce:animate-none" : ""}`} />
                        <span>{ru ? "Проверить MCP" : "Probe MCP"}</span>
                      </button>
                      {isAdmin && (
                        <button
                          type="button"
                          onClick={() => {
                            const next = !mcpLogsOpen;
                            setMcpLogsOpen(next);
                            if (next) void loadMcpLogs();
                          }}
                          className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs font-medium text-[var(--text-2)] hover:border-[var(--accent)]"
                        >
                          {mcpLogsOpen ? (ru ? "Скрыть лог" : "Hide log") : ru ? "Журнал MCP" : "Call log"}
                        </button>
                      )}
                    </div>
                  </div>

                  {mcpHealth.length > 0 ? (
                    <div className="space-y-1.5 text-xs">
                      {mcpHealth.map((srv) => {
                        const cbColor =
                          srv.circuit_state === "open"
                            ? "border-[var(--danger)]/50 text-[var(--danger)]"
                            : srv.circuit_state === "half_open"
                              ? "border-[var(--warn)]/50 text-[var(--warn)]"
                              : "border-[var(--ok)]/40 text-[var(--ok)]";
                        return (
                          <div
                            key={srv.name}
                            className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2"
                          >
                            <div className="min-w-0 flex-1 space-y-0.5">
                              <div className="flex flex-wrap items-center gap-2">
                                <span className="font-mono font-semibold text-[var(--text)]">{srv.name}</span>
                                <span className={`rounded-full border px-1.5 py-0.5 font-mono text-[10px] ${cbColor}`}>
                                  {srv.circuit_state}
                                </span>
                                <span className="font-mono text-[11px] tabular-nums text-[var(--muted)]">
                                  {srv.transport} | {srv.tools_count} tools
                                  {srv.last_probe_ms != null ? ` | ${srv.last_probe_ms} ms` : ""}
                                </span>
                              </div>
                              <div className="truncate font-mono text-[11px] tabular-nums text-[var(--muted)]">
                                {srv.endpoint} | calls: {srv.total_calls} | errors: {srv.total_errors}
                                {srv.last_error ? ` | ${srv.last_error}` : ""}
                              </div>
                            </div>
                            {isAdmin && (srv.circuit_state !== "closed" || srv.total_errors > 0 || !srv.initialized) && (
                              <button
                                type="button"
                                disabled={mcpResetting === srv.name}
                                onClick={() => void handleResetMcp(srv.name)}
                                className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent)] hover:border-[var(--accent)] disabled:opacity-50"
                              >
                                {ru ? "Сбросить" : "Reset"}
                              </button>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  ) : (
                    <div className="flex flex-wrap gap-1 font-mono text-[10px]">
                      {(mcpConfigured.length > 0 ? mcpConfigured : mcpServers).map((srv) => {
                        const active = mcpServers.includes(srv);
                        return (
                          <span
                            key={srv}
                            className={`rounded-full border px-2 py-0.5 ${
                              active
                                ? "border-[var(--ok)]/40 text-[var(--ok)]"
                                : "border-[var(--border)] text-[var(--muted)]"
                            }`}
                          >
                            {srv} ({active ? "on" : "off"})
                          </span>
                        );
                      })}
                    </div>
                  )}

                  {isAdmin && mcpLogsOpen && (
                    <div className="max-h-44 space-y-1 overflow-y-auto rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2 font-mono text-[11px]">
                      {mcpLogs.length === 0 ? (
                        <div className="px-2 py-1 text-[var(--muted)]">
                          {ru ? "Вызовов MCP пока не зафиксировано." : "No MCP calls recorded yet."}
                        </div>
                      ) : (
                        mcpLogs.map((entry, idx) => (
                          <div
                            key={`${entry.ts}-${idx}`}
                            className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--border)]/60 py-1 last:border-b-0"
                          >
                            <span className={entry.ok ? "text-[var(--text)]" : "text-[var(--danger)]"}>
                              {entry.server}.{entry.tool} [{entry.status}]
                            </span>
                            <span className="tabular-nums text-[var(--muted)]">
                              {entry.latency_ms} ms
                            </span>
                            {entry.error && (
                              <div className="w-full truncate text-[10px] text-[var(--danger)]">{entry.error}</div>
                            )}
                          </div>
                        ))
                      )}
                    </div>
                  )}

                  <div className="border-t border-[var(--border)] pt-2">
                    <div className="mb-2 text-xs font-semibold text-[var(--text)]">
                      {ru ? "Встроенные и MCP-инструменты" : "Tool Toggles"}
                    </div>
                    <div className="grid max-h-56 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
                      {toolsList.map((tool) => {
                        const disabled = prefs.disabledTools.includes(tool.name);
                        return (
                          <label
                            key={tool.name}
                            className="flex cursor-pointer items-center justify-between gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="truncate font-mono font-medium text-[var(--text)]">{tool.name}</div>
                              <div className="truncate text-[10px] text-[var(--muted)]">{tool.category} | {tool.source}</div>
                            </div>
                            <input
                              type="checkbox"
                              checked={!disabled}
                              onChange={() => toggleToolEnabled(tool.name)}
                              className="accent-[var(--accent)]"
                            />
                          </label>
                        );
                      })}
                    </div>
                  </div>
                </div>

                {/* Imported Plugins & MCP Library Catalog (T-6.6) */}
                {plugins.length > 0 && (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-2.5">
                    <div className="flex items-center justify-between gap-2 text-xs font-semibold text-[var(--text)]">
                      <span>{ru ? `Импортированные плагины (${plugins.length})` : `Imported Plugins (${plugins.length})`}</span>
                    </div>
                    <div className="grid max-h-56 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
                      {plugins.map((pl) => (
                        <div
                          key={pl.id}
                          className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <span className="truncate font-mono font-semibold text-[var(--text)]">{pl.id}</span>
                              <span className="rounded-full border border-[var(--border)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                                {pl.skills_count} skills
                              </span>
                            </div>
                            <div className="truncate text-[10px] text-[var(--muted)]">{pl.description || pl.name}</div>
                          </div>
                          {isAdmin && (
                            <button
                              type="button"
                              disabled={pluginBusyId === pl.id}
                              onClick={async () => {
                                setPluginBusyId(pl.id);
                                try {
                                  await api.togglePlugin(pl.id, !pl.enabled);
                                  await loadToolsAndSkills();
                                  toast.success(
                                    ru
                                      ? `Плагин ${pl.id} ${!pl.enabled ? "включён" : "выключен"}`
                                      : `Plugin ${pl.id} ${!pl.enabled ? "enabled" : "disabled"}`,
                                  );
                                } catch (e) {
                                  toast.error(e instanceof Error ? e.message : String(e));
                                } finally {
                                  setPluginBusyId("");
                                }
                              }}
                              className={`cursor-pointer rounded-lg border px-2 py-1 text-[11px] font-medium ${
                                pl.enabled
                                  ? "border-[var(--ok)]/50 bg-[var(--ok)]/10 text-[var(--ok)]"
                                  : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--muted)]"
                              }`}
                            >
                              {pl.enabled ? (ru ? "Вкл" : "On") : ru ? "Выкл" : "Off"}
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {mcpCatalog.length > 0 && (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-2.5">
                    <div className="text-xs font-semibold text-[var(--text)]">
                      {ru ? `Библиотека MCP-коннекторов (${mcpCatalog.length})` : `MCP Connector Library (${mcpCatalog.length})`}
                    </div>
                    <div className="grid max-h-60 grid-cols-1 gap-1.5 overflow-y-auto pr-1 sm:grid-cols-2">
                      {mcpCatalog.map((srv) => (
                        <div
                          key={srv.name}
                          className="flex items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                        >
                          <div className="min-w-0 flex-1">
                            <div className="flex items-center gap-1.5">
                              <span className="truncate font-mono font-semibold text-[var(--text)]">{srv.name}</span>
                              <span className="rounded border border-[var(--border)] px-1 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                                {srv.transport}
                              </span>
                            </div>
                            <div className="truncate text-[10px] text-[var(--muted)]">
                              {srv.unsupported_platform ? `[${srv.unsupported_platform}] ` : ""}
                              {srv.purpose}
                            </div>
                          </div>
                          {isAdmin && (
                            <button
                              type="button"
                              disabled={mcpCatalogBusy === srv.name || Boolean(srv.unsupported_platform)}
                              onClick={async () => {
                                setMcpCatalogBusy(srv.name);
                                try {
                                  await api.toggleMcpCatalog(srv.name, !srv.enabled);
                                  await loadToolsAndSkills();
                                  toast.success(
                                    ru
                                      ? `MCP ${srv.name} ${!srv.enabled ? "подключён" : "отключён"}`
                                      : `MCP ${srv.name} ${!srv.enabled ? "enabled" : "disabled"}`,
                                  );
                                } catch (e) {
                                  toast.error(e instanceof Error ? e.message : String(e));
                                } finally {
                                  setMcpCatalogBusy("");
                                }
                              }}
                              className={`cursor-pointer rounded-lg border px-2 py-1 text-[11px] font-medium disabled:opacity-40 ${
                                srv.enabled
                                  ? "border-[var(--ok)]/50 bg-[var(--ok)]/10 text-[var(--ok)]"
                                  : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--muted)]"
                              }`}
                            >
                              {srv.enabled ? (ru ? "Вкл" : "On") : ru ? "Выкл" : "Off"}
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Skills Manager (SKILL.md CRUD) */}
                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 space-y-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--text)]">
                      <Bot className="h-3.5 w-3.5 text-[var(--accent)]" />
                      <span>
                        {ru
                          ? `Навыки агента (${skills.length} в workspace/skills)`
                          : `Agent Skills (${skills.length} in workspace/skills)`}
                      </span>
                    </div>
                    {skills.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5">
                        <input
                          aria-label={ru ? "Поиск навыка" : "Search skills"}
                          value={skillQuery}
                          onChange={(e) => setSkillQuery(e.target.value)}
                          placeholder={ru ? "Поиск по навыкам..." : "Filter skills..."}
                          className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs"
                        />
                        {plugins.length > 0 && (
                          <select
                            aria-label={ru ? "Фильтр по плагину" : "Filter by plugin"}
                            value={skillPluginFilter}
                            onChange={(e) => setSkillPluginFilter(e.target.value)}
                            className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2 py-1 text-xs"
                          >
                            <option value="">{ru ? "Все плагины" : "All plugins"}</option>
                            {plugins.map((pl) => (
                              <option key={pl.id} value={pl.id}>
                                {pl.id} ({pl.skills_count})
                              </option>
                            ))}
                          </select>
                        )}
                      </div>
                    )}
                  </div>

                  {skills.length > 0 && (() => {
                    const q = skillQuery.trim().toLowerCase();
                    const filteredSkills = skills.filter((sk) => {
                      if (skillPluginFilter && (sk.plugin || "") !== skillPluginFilter) return false;
                      if (!q) return true;
                      return (
                        sk.name.toLowerCase().includes(q) ||
                        sk.description.toLowerCase().includes(q) ||
                        (sk.plugin || "").toLowerCase().includes(q)
                      );
                    });
                    const visibleSkills = showAllSkills ? filteredSkills : filteredSkills.slice(0, 40);
                    return (
                    <div className="space-y-1.5">
                      {visibleSkills.map((sk) => (
                        <div key={sk.name} className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs">
                          <div className="flex items-center justify-between gap-2">
                            <button
                              type="button"
                              onClick={() => setExpandedSkill(expandedSkill === sk.name ? "" : sk.name)}
                              className="min-w-0 flex-1 cursor-pointer text-left"
                            >
                              <span className="font-mono font-semibold text-[var(--accent)]">{sk.name}</span>
                              {sk.plugin && (
                                <span className="ml-1.5 rounded border border-[var(--border)] px-1 py-0.5 font-mono text-[10px] text-[var(--muted)]">
                                  {sk.plugin}
                                </span>
                              )}
                              <span className="ml-2 text-[var(--text-2)]">{sk.description}</span>
                            </button>
                            {sk.editable && isAdmin && (
                              <button
                                type="button"
                                aria-label={ru ? `Удалить навык ${sk.name}` : `Delete skill ${sk.name}`}
                                onClick={async () => {
                                  if (typeof window !== "undefined" && !window.confirm(ru ? `Удалить навык «${sk.name}»?` : `Delete skill "${sk.name}"?`)) {
                                    return;
                                  }
                                  try {
                                    await api.deleteSkill(sk.slug || sk.name);
                                    toast.success(ru ? `Навык ${sk.name} удалён` : "Skill deleted");
                                    await loadToolsAndSkills();
                                  } catch (e) {
                                    toast.error(e instanceof Error ? e.message : String(e));
                                  }
                                }}
                                className="cursor-pointer p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            )}
                          </div>
                          {expandedSkill === sk.name && (
                            <pre className="mt-2 max-h-36 overflow-auto rounded-lg bg-[var(--surface-2)] p-2 font-mono text-[11px] text-[var(--text-2)]">
                              {sk.body}
                            </pre>
                          )}
                        </div>
                      ))}
                      {filteredSkills.length > 40 && (
                        <button
                          type="button"
                          onClick={() => setShowAllSkills((v) => !v)}
                          className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1 text-xs text-[var(--text-2)] hover:border-[var(--accent)]"
                        >
                          {showAllSkills
                            ? ru ? "Свернуть список" : "Show fewer"
                            : ru ? `Показать все (${filteredSkills.length})` : `Show all (${filteredSkills.length})`}
                        </button>
                      )}
                    </div>
                    );
                  })()}

                  {isAdmin ? (
                    <div className="grid grid-cols-1 gap-2 border-t border-[var(--border)] pt-3 sm:grid-cols-2">
                      <input
                        aria-label={ru ? "Slug навыка" : "Skill slug"}
                        value={skillName}
                        onChange={(e) => setSkillName(e.target.value)}
                        placeholder={ru ? "Slug навыка (напр. 1c-audit)" : "Skill slug (e.g. 1c-audit)"}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 font-mono text-xs"
                      />
                      <input
                        aria-label={ru ? "Краткое описание навыка" : "Skill short description"}
                        value={skillDesc}
                        onChange={(e) => setSkillDesc(e.target.value)}
                        placeholder={ru ? "Краткое описание (когда вызывать)" : "Short description"}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
                      />
                      <textarea
                        aria-label={ru ? "Инструкция навыка SKILL.md" : "Skill Markdown instructions"}
                        rows={3}
                        value={skillBody}
                        onChange={(e) => setSkillBody(e.target.value)}
                        placeholder={ru ? "Инструкция SKILL.md в Markdown..." : "Markdown instructions..."}
                        className="sm:col-span-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs"
                      />
                      <div className="sm:col-span-2 flex justify-end">
                        <button
                          type="button"
                          disabled={!skillName.trim() || !skillBody.trim()}
                          onClick={() => void handleSaveSkill()}
                          className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-3.5 py-1.5 text-xs font-medium text-[var(--on-accent)] disabled:opacity-45"
                        >
                          <Plus className="h-3.5 w-3.5" />
                          <span>{ru ? "Добавить навык" : "Create Skill"}</span>
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="border-t border-[var(--border)] pt-2 text-xs text-[var(--muted)]">
                      {ru
                        ? "Глобальные навыки (SKILL.md) добавляет и редактирует администратор."
                        : "Global workspace skills are managed by admins."}
                    </div>
                  )}
                </div>
              </div>
            )}

            {/* 5. API PROVIDERS & ORCHESTRATOR */}
            {tab === "providers" && (
              <div className="space-y-5">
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
                    <label
                      className={`flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium ${
                        isAdmin ? "cursor-pointer" : "cursor-not-allowed opacity-60"
                      }`}
                    >
                      <input
                        type="checkbox"
                        disabled={!isAdmin}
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
                      disabled={!isAdmin}
                      value={prefs.orchestratorModel}
                      onChange={(e) => void handleToggleOrchestrator(true, e.target.value)}
                      className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <option value="">{ru ? "— Выберите модель-оркестратор —" : "— Select orchestrator model —"}</option>
                      {apiOrAllModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label} ({m.id})
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="mt-3 border-t border-[var(--accent-border)] pt-3">
                    <div className="text-xs font-medium text-[var(--text)]">
                      {ru ? "Резервная модель ревью (ask_model · T-3.6)" : "Review lane model (ask_model · T-3.6)"}
                    </div>
                    <p className="mt-0.5 text-[11px] text-[var(--text-2)]">
                      {ru
                        ? "Используется при вызове `ask_model(model=\"review\")` или `qwen4-review`. Без настройки возвращается явная ошибка."
                        : "Used when `ask_model(model=\"review\")` or `qwen4-review` is called. Explicit error if unconfigured."}
                    </p>
                    <select
                      aria-label={ru ? "Модель для ревью" : "Review model"}
                      disabled={!isAdmin}
                      value={reviewModel}
                      onChange={(e) => void handleSetReviewModel(e.target.value)}
                      className="mt-2 w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs text-[var(--text)] disabled:cursor-not-allowed disabled:opacity-60"
                    >
                      <option value="">{ru ? "— Не выбрана (явная ошибка) —" : "— Unconfigured (explicit error) —"}</option>
                      {apiOrAllModels.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label} ({m.id})
                        </option>
                      ))}
                    </select>
                  </div>
                </div>

                {isAdmin && (
                  <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
                    <div className="text-xs font-medium text-[var(--muted)]">
                      {ru ? "Подключить нового API-провайдера" : "Connect External API Provider"}
                    </div>

                    <div className="flex flex-wrap gap-1.5">
                      {(Object.keys(presets).length > 0
                        ? Object.keys(presets)
                        : ["opencode", "opencode-go", "openai", "anthropic", "gemini", "openrouter", "deepseek", "groq", "xai", "mistral", "together", "fireworks", "perplexity", "qwen", "zhipu", "ollama", "custom"]
                      ).map(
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
                    {(provKind === "opencode" || provKind === "opencode-go") && (
                      <p className="text-[11px] text-[var(--muted)]">
                        {ru
                          ? "OpenCode Zen / Go: вставьте API-ключ из консоли OpenCode, нажмите «Сохранить» и затем «Проверить», чтобы загрузить доступные модели."
                          : "OpenCode Zen / Go: paste your OpenCode API key, click Save and Test to fetch live models."}
                      </p>
                    )}

                    <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                      <input
                        aria-label={ru ? "Название API-провайдера" : "Provider label"}
                        value={provLabel}
                        onChange={(e) => setProvLabel(e.target.value)}
                        placeholder={ru ? "Название (например: OpenAI Prod)" : "Label (e.g. OpenAI Prod)"}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                      />
                      <select
                        aria-label={ru ? "Протокол API-провайдера" : "Provider API protocol"}
                        value={provProtocol}
                        onChange={(e) => setProvProtocol(e.target.value as "openai" | "anthropic")}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                      >
                        <option value="openai">OpenAI-compatible (/v1/chat/completions)</option>
                        <option value="anthropic">Anthropic Claude (/v1/messages)</option>
                      </select>
                      <input
                        aria-label="Provider Base URL"
                        value={provBase}
                        onChange={(e) => setProvBase(e.target.value)}
                        placeholder="https://api.openai.com/v1"
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
                      />
                      <input
                        aria-label={ru ? "API-ключ провайдера" : "Provider API Key"}
                        type="password"
                        value={provKey}
                        onChange={(e) => setProvKey(e.target.value)}
                        placeholder={ru ? "API-ключ (sk-...)" : "API Key (sk-...)"}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 font-mono text-xs"
                      />
                    </div>

                    <input
                      aria-label={ru ? "Список моделей провайдера" : "Provider models"}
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
                        className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-4 py-2 text-xs font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)] disabled:opacity-45"
                      >
                        {provBusy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Plus className="h-3.5 w-3.5" />}
                        <span>{ru ? "Сохранить провайдера" : "Save provider"}</span>
                      </button>
                    </div>
                  </div>
                )}

                {!isAdmin && (
                  <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-4 py-3 text-xs text-[var(--muted)]">
                    {ru
                      ? "Внешние API-ключи и глобальный оркестратор настраиваются администратором."
                      : "External API keys and global orchestrator routing are managed by admins."}
                  </div>
                )}

                <div className="space-y-2">
                  {providers.length === 0 ? (
                    <div className="rounded-xl border border-dashed border-[var(--border)] p-4 text-center text-xs text-[var(--muted)]">
                      {ru
                        ? "Внешние API пока не добавлены. Ключи хранятся только на сервере (0600) и маскируются."
                        : "No external APIs configured yet. Keys are stored server-side only."}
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
                        </div>
                        {isAdmin && (
                          <div className="flex items-center gap-1.5">
                            <button
                              type="button"
                              disabled={testingPid === p.id}
                              onClick={() => void handleTestProvider(p.id)}
                              className="inline-flex cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 font-medium text-[var(--text)] hover:border-[var(--accent)]"
                            >
                              {testingPid === p.id && <Loader2 className="h-3 w-3 animate-spin" />}
                              <span>{ru ? "Проверить" : "Test"}</span>
                            </button>
                            <button
                              type="button"
                              aria-label={ru ? `Удалить провайдера ${p.label}` : `Delete provider ${p.label}`}
                              onClick={() => void handleDeleteProvider(p.id)}
                              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-lg p-1.5 text-[var(--muted)] hover:text-[var(--danger)]"
                            >
                              <Trash2 className="h-4 w-4" />
                            </button>
                          </div>
                        )}
                      </div>
                    ))
                  )}
                </div>
              </div>
            )}

            {/* 6. VOICE & TTS */}
            {tab === "voice" && (
              <div className="space-y-4">
                <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs">
                  <div className="text-xs font-medium text-[var(--muted)]">
                    {ru ? "Голосовой ввод (STT) и Озвучивание (TTS)" : "Voice Dictation (STT) & Speech Output (TTS)"}
                  </div>

                  <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
                    <span>{ru ? "Автоматически отправлять запрос после завершения диктовки" : "Auto-send immediately after dictation ends"}</span>
                    <input type="checkbox" checked={prefs.sttAutoSend} onChange={(e) => prefs.setPref("sttAutoSend", e.target.checked)} className="accent-[var(--accent)]" />
                  </label>

                  <label className="flex cursor-pointer items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2.5">
                    <span>{ru ? "Показывать кнопку озвучки под ответами" : "Show Read Aloud button on assistant replies"}</span>
                    <input type="checkbox" checked={prefs.ttsEnabled} onChange={(e) => prefs.setPref("ttsEnabled", e.target.checked)} className="accent-[var(--accent)]" />
                  </label>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="mb-1 block text-[11px] text-[var(--muted)]">
                        {ru ? "Системный голос" : "System Voice"}
                      </label>
                      <select
                        aria-label={ru ? "Системный голос" : "System Voice"}
                        value={prefs.ttsVoice}
                        onChange={(e) => prefs.setPref("ttsVoice", e.target.value)}
                        className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] px-2.5 py-2 text-xs"
                      >
                        <option value="">{ru ? "По умолчанию (авто RU/EN)" : "System default"}</option>
                        {voices.map((v) => (
                          <option key={`${v.name}-${v.lang}`} value={v.name}>
                            {v.name} ({v.lang})
                          </option>
                        ))}
                      </select>
                    </div>
                    <div>
                      <div className="flex justify-between text-[11px] text-[var(--muted)]">
                        <span>{ru ? "Скорость речи" : "Speech rate"}</span>
                        <span className="font-mono text-[var(--accent)]">{prefs.ttsRate.toFixed(1)}x</span>
                      </div>
                      <input
                        aria-label={ru ? "Скорость речи" : "Speech rate"}
                        type="range"
                        min={0.7}
                        max={1.6}
                        step={0.1}
                        value={prefs.ttsRate}
                        onChange={(e) => prefs.setPref("ttsRate", Number(e.target.value))}
                        className="mt-2.5 w-full accent-[var(--accent)]"
                      />
                    </div>
                  </div>

                  <div className="flex justify-end">
                    <button
                      type="button"
                      onClick={playTestChime}
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1.5 text-xs font-medium text-[var(--accent)]"
                    >
                      <Volume2 className="h-3.5 w-3.5" />
                      <span>{ru ? "Проверить голос" : "Test Voice"}</span>
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* 7. APPEARANCE (RUDEX STUDIO) */}
            {tab === "appearance" && (
              <div className="space-y-6">
                {match("тема", "theme", "color", "claude", "codex", "tokyo", "miyori", "цвет") && (
                  <div>
                    <div className="mb-2 flex items-center justify-between">
                      <span className="text-xs font-medium text-[var(--muted)]">
                        {ru ? "Темы Rudex и Miyori" : "Rudex & Miyori Themes"}
                      </span>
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

                    <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
                      {RUDEX_THEMES.map((th) => {
                        const active = prefs.themePreset === th.id;
                        return (
                          <button
                            key={th.id}
                            type="button"
                            onClick={() => prefs.setPref("themePreset", th.id)}
                            className={`flex cursor-pointer flex-col gap-1.5 rounded-xl border p-2 text-left text-xs transition-colors ${
                              active
                                ? "border-[var(--accent)] ring-1 ring-[var(--accent)]"
                                : "border-[var(--border)] hover:border-[var(--accent)]"
                            }`}
                            style={{ backgroundColor: th.bg, color: th.text }}
                          >
                            <div className="flex items-center justify-between">
                              <div className="flex items-center gap-1" aria-hidden="true">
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
                        {([
                          { k: "customBg", label: ru ? "Фон" : "Background" },
                          { k: "customSurface", label: ru ? "Карточки" : "Surface" },
                          { k: "customText", label: ru ? "Текст" : "Text" },
                          { k: "customAccent", label: ru ? "Акцент" : "Accent" },
                        ] as const).map((c) => (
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
                    <div className="mb-2 block text-xs font-medium text-[var(--muted)]">
                      {ru ? "Стиль интерфейса (UI Layout)" : "UI Layout Style"}
                    </div>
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

                {match("радиус", "скругление", "граф", "фон", "стекло", "обои", "снег", "дзен", "zen", "atmosphere", "radius", "glass", "gradient") && (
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
                        aria-label={ru ? "Размытие стекла" : "Glass Blur"}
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
                        aria-label={ru ? "Плотность карточек" : "Card Opacity"}
                        type="range"
                        min={75}
                        max={100}
                        value={prefs.surfaceOpacity}
                        onChange={(e) => prefs.setPref("surfaceOpacity", Number(e.target.value))}
                        className="w-full accent-[var(--accent)]"
                      />
                    </div>

                    <div className="flex flex-wrap items-center justify-between gap-3 sm:col-span-2">
                      <div className="min-w-0 flex-1">
                        <input
                          aria-label={ru ? "URL обоев фона" : "Background wallpaper URL"}
                          value={prefs.wallpaperUrl}
                          onChange={(e) => prefs.setPref("wallpaperUrl", e.target.value)}
                          placeholder={ru ? "URL обоев фона (необязательно)..." : "Custom background wallpaper URL..."}
                          className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
                        />
                      </div>
                      <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text)]">
                        <input type="checkbox" checked={prefs.atmosphereSnow} onChange={(e) => prefs.setPref("atmosphereSnow", e.target.checked)} className="accent-[var(--accent)]" />
                        <span>{ru ? "Атмосфера / лёгкий снег" : "Subtle snow atmosphere"}</span>
                      </label>
                      <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text)]">
                        <input type="checkbox" checked={prefs.zenMode} onChange={(e) => prefs.setPref("zenMode", e.target.checked)} className="accent-[var(--accent)]" />
                        <span>{ru ? "Дзен-режим (Ctrl+Alt+H)" : "Zen mode (Ctrl+Alt+H)"}</span>
                      </label>
                    </div>
                  </div>
                )}

                {match("шрифт", "font", "ширина", "width", "size") && (
                  <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
                    <div>
                      <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Шрифт UI" : "UI Font"}</label>
                      <select
                        aria-label={ru ? "Шрифт UI" : "UI Font"}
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
                      <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Шрифт чата" : "Chat Font"}</label>
                      <select
                        aria-label={ru ? "Шрифт чата" : "Chat Font"}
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
                      <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Шрифт кода" : "Code Font"}</label>
                      <select
                        aria-label={ru ? "Шрифт кода" : "Code Font"}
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
                      <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? `Размер (${prefs.fontSize}px)` : `Size (${prefs.fontSize}px)`}</label>
                      <input
                        aria-label={ru ? "Размер шрифта" : "Font size"}
                        type="range"
                        min={13}
                        max={18}
                        value={prefs.fontSize}
                        onChange={(e) => prefs.setPref("fontSize", Number(e.target.value))}
                        className="mt-2.5 w-full accent-[var(--accent)]"
                      />
                    </div>
                    <div>
                      <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Ширина ленты" : "Thread Width"}</label>
                      <select
                        aria-label={ru ? "Ширина ленты" : "Thread Width"}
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

            {/* 8. PRESETS (WORKFLOW PROFILES + EXPLANATION + 6 STARTER PRESETS) */}
            {tab === "presets" && (
              <div className="space-y-5">
                <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-3 text-xs text-[var(--text)]">
                  <div className="font-semibold">
                    {ru ? "Что такое пресеты (рабочие профили)?" : "What are Workspace Presets?"}
                  </div>
                  <p className="mt-1 leading-relaxed text-[var(--text-2)]">
                    {ru
                      ? "Пресет — это готовый профиль окружения в 1 клик. Он одновременно переключает визуальную тему Rudex, стиль интерфейса, манеру ответа агента, температуру генерации, виджет телеметрии и уровень прав доступа (например, «Только чтение»)."
                      : "A preset switches your entire Miyori workspace in one click: Rudex visual theme, layout style, conversational demeanor, temperature, telemetry HUD and execution permissions."}
                  </p>
                </div>

                <div>
                  <div className="mb-2 text-xs font-medium text-[var(--muted)]">
                    {ru ? "Готовые рабочие профили" : "Starter Profiles"}
                  </div>
                  <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                    {STARTER_PRESETS.map((sp) => (
                      <div
                        key={sp.id}
                        className="flex flex-col justify-between rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-xs"
                      >
                        <div>
                          <div className="flex items-center justify-between gap-2">
                            <div className="flex items-center gap-2 font-semibold text-[var(--text)]">
                              <span
                                aria-hidden="true"
                                className="inline-block h-3 w-3 shrink-0 rounded-full border border-black/15"
                                style={{ backgroundColor: sp.accentHex }}
                              />
                              <span>{ru ? sp.nameRu : sp.nameEn}</span>
                            </div>
                          </div>
                          <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-2)]">
                            {ru ? sp.descRu : sp.descEn}
                          </p>
                          <div className="mt-2 flex flex-wrap gap-1">
                            {(ru ? sp.badges : sp.badgesEn).map((b) => (
                              <span
                                key={b}
                                className="rounded-md border border-[var(--border)] bg-[var(--surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]"
                              >
                                {b}
                              </span>
                            ))}
                          </div>
                        </div>
                        <div className="mt-3 flex justify-end">
                          <button
                            type="button"
                            onClick={() => {
                              prefs.patchPrefs(sp.patch);
                              toast.success(ru ? `Применён профиль «${sp.nameRu}»` : `Applied "${sp.nameEn}"`);
                            }}
                            className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1 font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
                          >
                            {ru ? "Применить" : "Apply"}
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>

                {/* Save Custom Preset */}
                <div className="space-y-3 border-t border-[var(--border)] pt-4">
                  <div className="text-xs font-medium text-[var(--muted)]">
                    {ru ? "Мои сохранённые профили" : "My Saved Presets"}
                  </div>
                  <div className="flex flex-wrap gap-2">
                    <input
                      aria-label={ru ? "Название сохранённого профиля" : "Custom preset name"}
                      value={presetName}
                      onChange={(e) => setPresetName(e.target.value)}
                      placeholder={ru ? "Название своего профиля..." : "Custom preset name..."}
                      className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs"
                    />
                    <button
                      type="button"
                      disabled={!presetName.trim()}
                      onClick={handleSavePreset}
                      className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-3.5 py-2 text-xs font-medium text-[var(--on-accent)] disabled:opacity-45"
                    >
                      <Plus className="h-3.5 w-3.5" />
                      <span>{ru ? "Сохранить текущее окружение" : "Save current setup"}</span>
                    </button>
                  </div>

                  {prefs.savedPresets.length > 0 && (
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
                              aria-label={ru ? `Удалить пресет ${pr.name}` : `Delete preset ${pr.name}`}
                              onClick={() =>
                                prefs.setPref(
                                  "savedPresets",
                                  prefs.savedPresets.filter((x) => x.id !== pr.id),
                                )
                              }
                              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                            >
                              <Trash2 className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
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
                  <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-[var(--text)] focus-within:ring-2 focus-within:ring-[var(--accent)]">
                    <Upload className="h-3.5 w-3.5" />
                    <span>{ru ? "Импорт (.json)" : "Import (.json)"}</span>
                    <input
                      type="file"
                      accept="application/json,.json"
                      className="sr-only"
                      onChange={(e) => {
                        handleImportProfile(e.target.files?.[0]);
                        e.currentTarget.value = "";
                      }}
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

            {/* 9. DATA CONTROLS & EPHEMERAL MODE */}
            {tab === "data" && (
              <div className="space-y-4 text-xs">
                <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2 font-semibold text-[var(--text)]">
                      <Ghost className="h-4 w-4 text-[var(--accent)]" />
                      <span>{ru ? "Временный чат (Режим инкогнито)" : "Temporary Chat (Incognito Mode)"}</span>
                    </div>
                    <input
                      aria-label={ru ? "Временный чат (режим инкогнито)" : "Temporary Chat (Incognito Mode)"}
                      type="checkbox"
                      checked={ephemeralChat}
                      onChange={(e) => onToggleEphemeral(e.target.checked)}
                      className="accent-[var(--accent)]"
                    />
                  </div>
                  <p className="mt-1.5 text-[var(--text-2)]">
                    {ru
                      ? "В режиме временного чата диалог идёт только в оперативной памяти браузера и не сохраняется в историю SQLite, Память и FTS5 Vault."
                      : "Temporary chats run in memory only and never save to SQLite history, Memory, or FTS5."}
                  </p>
                </div>

                <div className="space-y-2.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3">
                    <div>
                      <div className="font-semibold text-[var(--text)]">{ru ? "Экспорт всех данных аккаунта (.json)" : "Export All Account Data (.json)"}</div>
                      <div className="text-[11px] text-[var(--muted)]">{ru ? "Скачать все ваши сессии, проекты и факты Памяти одним файлом" : "Download sessions, projects, and memories"}</div>
                    </div>
                    <a
                      href="/agent/api/account/export"
                      download
                      className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 font-medium text-[var(--accent)]"
                    >
                      <Download className="h-3.5 w-3.5" />
                      <span>{ru ? "Скачать JSON" : "Download JSON"}</span>
                    </a>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3">
                    <div>
                      <div className="font-semibold text-[var(--text)]">{ru ? "Очистить кэш FTS5 Context Vault" : "Clear FTS5 Context Vault"}</div>
                      <div className="text-[11px] text-[var(--muted)]">
                        {ctxStats ? `${ctxStats.sources} ${ru ? "источников" : "sources"} · ${(ctxStats.raw_bytes / 1024).toFixed(1)} KB` : "SQLite FTS5"}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const res = await api.purgeCtxIndex();
                          toast.success(ru ? `Удалено источников FTS5: ${res.purged}` : `Purged ${res.purged} FTS5 sources`);
                          await loadToolsAndSkills();
                        } catch (e) {
                          toast.error(e instanceof Error ? e.message : String(e));
                        }
                      }}
                      className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-1.5 font-medium text-[var(--text)] hover:border-[var(--accent)]"
                    >
                      {ru ? "Очистить индекс" : "Purge Vault"}
                    </button>
                  </div>

                  <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--danger)]/40 bg-[var(--surface)] p-3">
                    <div>
                      <div className="font-semibold text-[var(--danger)]">{ru ? "Удалить все мои диалоги" : "Delete All My Chats"}</div>
                      <div className="text-[11px] text-[var(--muted)]">{ru ? "Необратимо очищает только ваши сессии (чужие аккаунты не затрагиваются)" : "Deletes only your own sessions"}</div>
                    </div>
                    {!confirmClearChats ? (
                      <button
                        type="button"
                        onClick={() => setConfirmClearChats(true)}
                        className="cursor-pointer rounded-xl border border-[var(--danger)]/50 px-3 py-1.5 font-medium text-[var(--danger)]"
                      >
                        {ru ? "Очистить чаты..." : "Delete all..."}
                      </button>
                    ) : (
                      <div className="flex items-center gap-1.5">
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              const res = await api.dropAllSessions();
                              setConfirmClearChats(false);
                              toast.success(ru ? `Удалено сессий: ${res.deleted}` : `Deleted ${res.deleted} chats`);
                              if (onDataChanged) await onDataChanged();
                            } catch (e) {
                              toast.error(e instanceof Error ? e.message : String(e));
                            }
                          }}
                          className="cursor-pointer rounded-xl bg-[var(--danger)] px-3 py-1.5 font-medium text-[var(--on-danger,#ffffff)]"
                        >
                          {ru ? "Подтвердить удаление" : "Confirm Delete"}
                        </button>
                        <button
                          type="button"
                          onClick={() => setConfirmClearChats(false)}
                          className="cursor-pointer rounded-xl border border-[var(--border)] px-2.5 py-1.5"
                        >
                          {ru ? "Отмена" : "Cancel"}
                        </button>
                      </div>
                    )}
                  </div>
                </div>
              </div>
            )}

            {/* 10. ACCOUNT, LANGUAGE & HOTKEYS */}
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
                      aria-label={ru ? "Текущий пароль" : "Current password"}
                      type="password"
                      value={curPass}
                      onChange={(e) => setCurPass(e.target.value)}
                      placeholder={ru ? "Текущий пароль" : "Current password"}
                      className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-1.5 text-xs"
                    />
                    <input
                      aria-label={ru ? "Новый пароль" : "New password"}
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
                    <div className="text-xs font-medium text-[var(--muted)]">
                      {ru ? "Аккаунты сотрудников (изолированные сессии)" : "Team Accounts (Isolated Sessions)"}
                    </div>
                    <div className="grid grid-cols-1 gap-2 sm:grid-cols-4">
                      <input
                        aria-label={ru ? "Логин нового сотрудника" : "New user login"}
                        value={newUser}
                        onChange={(e) => setNewUser(e.target.value)}
                        placeholder={ru ? "Логин (напр. ivan)" : "Username (e.g. ivan)"}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                      />
                      <input
                        aria-label={ru ? "Отображаемое имя" : "Display name"}
                        value={newUserDisplay}
                        onChange={(e) => setNewUserDisplay(e.target.value)}
                        placeholder={ru ? "Имя (Иван Петров)" : "Display name"}
                        className="rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3 py-2 text-xs"
                      />
                      <input
                        aria-label={ru ? "Пароль нового сотрудника" : "New user password"}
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
                        className="inline-flex cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-2 text-xs font-medium text-[var(--on-accent)] disabled:opacity-45"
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
                              aria-label={ru ? `Удалить аккаунт ${u.username}` : `Delete account ${u.username}`}
                              onClick={async () => {
                                if (typeof window !== "undefined" && !window.confirm(ru ? `Удалить аккаунт «${u.username}»?` : `Delete account "${u.username}"?`)) {
                                  return;
                                }
                                try {
                                  await api.deleteUser(u.username);
                                  toast.success(ru ? "Аккаунт удалён" : "Account removed");
                                  await loadUsers();
                                } catch (e) {
                                  toast.error(e instanceof Error ? e.message : String(e));
                                }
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

                <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4 text-xs space-y-3">
                  <div className="font-semibold text-[var(--text)]">{ru ? "Язык и Горячие клавиши" : "Language & Shortcuts"}</div>
                  <div className="grid max-w-sm grid-cols-2 gap-2">
                    <button
                      type="button"
                      onClick={() => prefs.setPref("lang", "ru")}
                      className={`cursor-pointer rounded-xl border py-2 font-medium ${
                        prefs.lang === "ru"
                          ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
                      }`}
                    >
                      Русский (RU)
                    </button>
                    <button
                      type="button"
                      onClick={() => prefs.setPref("lang", "en")}
                      className={`cursor-pointer rounded-xl border py-2 font-medium ${
                        prefs.lang === "en"
                          ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
                      }`}
                    >
                      English (EN)
                    </button>
                  </div>
                  <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2 text-[11px] text-[var(--text-2)]">
                    <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">Ctrl + Alt + P</kbd>: {ru ? "Открыть Настройки и Студию" : "Open Settings & Studio"}</div>
                    <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">Ctrl + Alt + L</kbd>: {ru ? "Переключить язык RU / EN" : "Switch language RU / EN"}</div>
                    <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">Ctrl + Alt + H</kbd>: {ru ? "Дзен-режим" : "Zen mode"}</div>
                    <div><kbd className="rounded border border-[var(--border)] bg-[var(--surface)] px-1 font-mono">/</kbd>: {ru ? "Слэш-команды в чате" : "Slash commands"}</div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
