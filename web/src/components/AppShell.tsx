"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import {
  Activity,
  AlertTriangle,
  Brain,
  Check,
  ChevronDown,
  ChevronRight,
  Cloud,
  Cpu,
  Download,
  EyeOff,
  Folder,
  FolderArchive,
  FolderPlus,
  Ghost,
  Globe,
  Image as ImageIcon,
  LogOut,
  Menu,
  MessageSquare,
  Minimize2,
  Moon,
  MoreHorizontal,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  SlidersHorizontal,
  Sun,
  Terminal,
  Trash2,
  User,
  X,
} from "lucide-react";
import { api, createTraceparent } from "@/lib/api";
import { dict, humanToolName } from "@/lib/i18n";
import { applyRudexDomTheme } from "@/lib/rudex-themes";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type {
  ArtifactItem,
  AuthUser,
  ChatAttachment,
  EffortLevel,
  GpuInfo,
  LiveStreamStats,
  MediaItem,
  MemoryItem,
  ModelCard,
  PendingApproval,
  ProjectItem,
  SessionSummary,
  TelemetrySample,
  TelemetrySnapshot,
  UiChatMessage,
} from "@/lib/types";
import { extractSyncablePrefs, usePrefsStore } from "@/store/prefs";
import { ApprovalDialog } from "./ApprovalDialog";
import { BrandMark, useBrand } from "./BrandProvider";
import { ChatView } from "./ChatView";
import { DEFAULT_CONTEXT_TOKENS, workingContextTokens } from "@/lib/model-context";
import { GlobalHoloSidebarCard } from "./GlobalHoloCompanion";
import { LoginView } from "./LoginView";
import type { StudioTab } from "./SettingsDialog";
import { TelemetryHud } from "./TelemetryHud";

const ArtifactDrawer = dynamic(() => import("./ArtifactDrawer").then((m) => m.ArtifactDrawer), { ssr: false });
const CreateStudioView = dynamic(() => import("./CreateStudioView").then((m) => m.CreateStudioView), { ssr: false });
const MemoryView = dynamic(() => import("./MemoryView").then((m) => m.MemoryView), { ssr: false });
const ModelsView = dynamic(() => import("./ModelsView").then((m) => m.ModelsView), { ssr: false });
const ProjectCreateModal = dynamic(() => import("./ProjectCreateModal").then((m) => m.ProjectCreateModal), { ssr: false });
const SettingsDialog = dynamic(() => import("./SettingsDialog").then((m) => m.SettingsDialog), { ssr: false });
const TelemetryView = dynamic(() => import("./TelemetryView").then((m) => m.TelemetryView), { ssr: false });

type NavTab = "chat" | "create" | "memory" | "models" | "telemetry";

function playDoneChime() {
  try {
    const AudioCtx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
    if (!AudioCtx) return;
    const ctx = new AudioCtx();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(587.33, ctx.currentTime);
    osc.frequency.exponentialRampToValueAtTime(880, ctx.currentTime + 0.14);
    gain.gain.setValueAtTime(0.06, ctx.currentTime);
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.28);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.29);
    setTimeout(() => void ctx.close().catch(() => {}), 350);
  } catch {
    // ignore audio autoplay restrictions
  }
}

const SNOW_PARTICLES = Array.from({ length: 16 }, (_, i) => ({
  left: `${(i * 6.3 + 3) % 97}%`,
  size: `${3 + (i % 4)}px`,
  duration: `${8 + (i % 6) * 2}s`,
  delay: `${-(i * 1.1)}s`,
}));

function fmtK(tokens: number): string {
  if (tokens >= 1000) return `${Math.round(tokens / 1024)}K`;
  return String(tokens);
}

function mapStoredMessages(
  rows: { role: string; content: string; extra: Record<string, unknown>; created: number }[],
): UiChatMessage[] {
  const out: UiChatMessage[] = [];
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i];
    const extra = r.extra || {};
    if (r.role === "user") {
      const rawImgs = Array.isArray(extra.images) ? (extra.images as unknown[]) : [];
      const imgs = rawImgs
        .filter((x): x is string => typeof x === "string" && x.length > 0)
        .map((u) => (u.startsWith("api/") ? `/agent/${u}` : u));
      const rawAtts = Array.isArray(extra.attachments) ? (extra.attachments as ChatAttachment[]) : [];
      out.push({
        id: `db_u_${i}_${r.created}`,
        role: "user",
        text: r.content,
        images: imgs.length > 0 ? imgs : undefined,
        attachments: rawAtts.length > 0 ? rawAtts : undefined,
      });
    } else if (r.role === "assistant") {
      const usage = extra.usage as UiChatMessage["usage"] | undefined;
      const catalog = extra.catalog as UiChatMessage["catalog"];
      const compaction = extra.compacted
        ? {
            mode: String(extra.mode || "manual"),
            tier: String(extra.tier || "summary"),
            before_tokens: Number(extra.before_tokens || 0),
            after_tokens: Number(extra.after_tokens || 0),
          }
        : undefined;
      const prev = out[out.length - 1];
      if (!compaction && prev && prev.role === "assistant" && !prev.compaction) {
        const mergedText =
          prev.text && r.content ? `${prev.text}\n\n${r.content}` : prev.text || r.content;
        prev.text = mergedText;
        prev.usage = usage || prev.usage;
        if (typeof extra.orchestrator === "string" && extra.orchestrator) {
          prev.orchestrator = extra.orchestrator;
        }
      } else {
        out.push({
          id: `db_a_${i}_${r.created}`,
          role: "assistant",
          text: r.content,
          catalog,
          traceId: catalog?.trace_id,
          usage,
          orchestrator: typeof extra.orchestrator === "string" ? extra.orchestrator : undefined,
          compaction,
        });
      }
    } else if (r.role === "tool") {
      const step = {
        id: `db_t_${i}_${r.created}`,
        name: String(extra.name || "tool"),
        resultText: r.content,
        pinned: /comfy__gen_/.test(String(extra.name || "")),
      };
      const prev = out[out.length - 1];
      if (prev && prev.role === "assistant") {
        prev.tools = [...(prev.tools || []), step];
      } else {
        out.push({
          id: `db_at_${i}_${r.created}`,
          role: "assistant",
          text: "",
          tools: [step],
        });
      }
    }
  }
  return out;
}

export function AppShell() {
  const { resolvedTheme } = useTheme();
  const prefs = usePrefsStore();
  const brand = useBrand();
  const t = dict(prefs.lang);
  const ru = prefs.lang !== "en";

  const [mounted, setMounted] = useState(false);
  const [authChecked, setAuthChecked] = useState(false);
  const [user, setUser] = useState<AuthUser | null>(null);
  const [isDarkDom, setIsDarkDom] = useState(false);

  const [tab, setTab] = useState<NavTab>("chat");
  const [standaloneTelemetry, setStandaloneTelemetry] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [mobileHeaderMenuOpen, setMobileHeaderMenuOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [settingsTab, setSettingsTab] = useState<StudioTab>("general");
  const [ephemeralChat, setEphemeralChat] = useState(false);

  // Live Server Telemetry HUD & History
  const [telemetrySnapshot, setTelemetrySnapshot] = useState<TelemetrySnapshot | null>(null);
  const [telemetryHistory, setTelemetryHistory] = useState<TelemetrySample[]>([]);
  const [telemetryPaused, setTelemetryPaused] = useState(false);
  const [liveStream, setLiveStream] = useState<LiveStreamStats>({
    active: false,
    tps: 0,
    tokens: 0,
    ttftS: null,
    elapsedS: 0,
  });

  // Gemini-style sidebar projects state
  const [projectsOpen, setProjectsOpen] = useState(true);
  const [expandedProjects, setExpandedProjects] = useState<Record<string, boolean>>({});
  const [projectMenuOpen, setProjectMenuOpen] = useState(false);
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [projectModalKind, setProjectModalKind] = useState<"local" | "remote">("local");
  const [editingProject, setEditingProject] = useState<ProjectItem | null>(null);

  // Canvas & Project Files Drawer
  const [artifactDrawerOpen, setArtifactDrawerOpen] = useState(false);
  const [artifactMode, setArtifactMode] = useState<"files" | "snippet">("files");
  const [artifactTargetPath, setArtifactTargetPath] = useState("");
  const [artifactTargetNonce, setArtifactTargetNonce] = useState(0);
  const [activeArtifact, setActiveArtifact] = useState<ArtifactItem | null>(null);
  const [filesRefreshTick, setFilesRefreshTick] = useState(0);

  const [models, setModels] = useState<ModelCard[]>([]);
  const [gpus, setGpus] = useState<GpuInfo[]>([]);
  const [platformCtx, setPlatformCtx] = useState(DEFAULT_CONTEXT_TOKENS);
  const [selectedModel, setSelectedModel] = useState("");
  const [switchingModelId, setSwitchingModelId] = useState("");

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [mediaItems, setMediaItems] = useState<MediaItem[]>([]);
  const [chatSearch, setChatSearch] = useState("");
  const [workspaceError, setWorkspaceError] = useState("");

  const [sid, setSid] = useState<string>("");
  const [messages, setMessages] = useState<UiChatMessage[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [bgTurnId, setBgTurnId] = useState<string>("");
  const [isCompacting, setIsCompacting] = useState(false);
  const [promptTokens, setPromptTokens] = useState(0);
  const [queuedFollowUp, setQueuedFollowUp] = useState("");
  const queuedPayloadRef = useRef<{ text: string; images: string[]; attachments: ChatAttachment[] } | null>(null);
  const [pendingApprovals, setPendingApprovals] = useState<PendingApproval[]>([]);

  const [editingSid, setEditingSid] = useState<string>("");
  const [editingTitle, setEditingTitle] = useState<string>("");

  const abortRef = useRef<AbortController | null>(null);
  const activeTurnIdRef = useRef<string>("");
  const sidRef = useRef<string>(sid);
  sidRef.current = sid;
  const messagesRef = useRef<UiChatMessage[]>(messages);
  messagesRef.current = messages;
  const isRunningRef = useRef<boolean>(isRunning);
  isRunningRef.current = isRunning;
  const bgTurnIdRef = useRef<string>(bgTurnId);
  bgTurnIdRef.current = bgTurnId;
  const workspaceErrorRef = useRef<string>(workspaceError);
  workspaceErrorRef.current = workspaceError;
  const lastSyncedPrefsRef = useRef<string>("");
  const syncChannelRef = useRef<BroadcastChannel | null>(null);
  const sendMessageRef = useRef<(text: string, images: string[], attachments?: ChatAttachment[]) => Promise<void>>(
    async () => {},
  );
  const runIdRef = useRef(0);
  const hydratedRef = useRef(false);
  const projectMenuRef = useRef<HTMLDivElement>(null);
  const mobileDrawerRef = useRef<HTMLElement>(null);
  const restoredSidRef = useRef(false);

  useFocusTrap(mobileDrawerRef, drawerOpen && !prefs.zenMode);

  useEffect(() => {
    if (!drawerOpen || typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const mq = window.matchMedia("(min-width: 1024px)");
    if (mq.matches) {
      setDrawerOpen(false);
      return;
    }
    const onChange = (e: MediaQueryListEvent) => {
      if (e.matches) setDrawerOpen(false);
    };
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [drawerOpen]);

  const broadcastSync = useCallback((type: "sessions_changed") => {
    try {
      syncChannelRef.current?.postMessage({ type });
    } catch {
      // ignore BroadcastChannel errors
    }
  }, []);

  const applyBackgroundStatus = useCallback(
    (mapped: UiChatMessage[], activeTurn?: { id: string; trace_id?: string; stage?: string } | null): UiChatMessage[] => {
      if (!activeTurn?.id) return mapped;
      const note = ru
        ? "Агент продолжает работу в фоне…"
        : "Agent is still working in background…";
      const last = mapped[mapped.length - 1];
      if (last && last.role === "assistant" && (!activeTurn.stage || last.traceId === activeTurn.trace_id)) {
        return [...mapped.slice(0, -1), { ...last, statusNote: note }];
      }
      return [...mapped, {
        id: `bg_${activeTurn.id}`, role: "assistant", text: "",
        statusNote: activeTurn.stage ? undefined : note, traceId: activeTurn.trace_id, stage: activeTurn.stage,
      }];
    },
    [ru],
  );

  const detachActiveStream = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    activeTurnIdRef.current = "";
    setBgTurnId("");
    setPendingApprovals([]);
  }, []);

  const cancelActiveRun = useCallback(async (keepQueue = false) => {
    const tid = activeTurnIdRef.current;
    const hadLocalStream = abortRef.current !== null;
    activeTurnIdRef.current = "";
    setBgTurnId("");
    if (!keepQueue) {
      queuedPayloadRef.current = null;
      setQueuedFollowUp("");
    }
    setPendingApprovals([]);
    abortRef.current?.abort();
    if (!hadLocalStream) {
      abortRef.current = null;
      setLiveStream((prev) => ({ ...prev, active: false }));
      setIsRunning(false);
      setMessages((prev) => {
        const last = prev[prev.length - 1];
        if (!last || last.role !== "assistant") return prev;
        const hasBody = Boolean(last.text?.trim() || (last.tools && last.tools.length));
        return [
          ...prev.slice(0, -1),
          {
            ...last,
            statusNote: undefined,
            error: hasBody ? last.error : last.error || (ru ? "Генерация отменена" : "Generation cancelled"),
          },
        ];
      });
    }
    if (tid && !(ephemeralChat && hadLocalStream)) {
      try {
        await Promise.race([
          api.cancelTurn(tid),
          new Promise((resolve) => setTimeout(resolve, 1500)),
        ]);
      } catch {
        // ignore cancel network error
      }
    }
  }, [ephemeralChat, ru]);

  const queueFollowUp = useCallback((text: string, images: string[] = [], attachments: ChatAttachment[] = []) => {
    if (!text.trim() && images.length === 0 && attachments.length === 0) {
      queuedPayloadRef.current = null;
      setQueuedFollowUp("");
      return;
    }
    queuedPayloadRef.current = { text, images, attachments };
    setQueuedFollowUp(text || (attachments.length > 0 ? attachments.map((a) => a.name).join(", ") : "[image]"));
  }, []);

  const handleSendNow = useCallback(
    async (explicitText?: string) => {
      const target = (explicitText !== undefined ? explicitText : queuedFollowUp).trim();
      const prev = queuedPayloadRef.current;
      if (!target && !(prev && (prev.images.length > 0 || prev.attachments.length > 0))) return;
      if (explicitText !== undefined) {
        queuedPayloadRef.current = { text: target, images: [], attachments: [] };
        setQueuedFollowUp(target);
      } else if (prev) {
        setQueuedFollowUp(prev.text || "[image]");
      } else {
        queuedPayloadRef.current = { text: target, images: [], attachments: [] };
        setQueuedFollowUp(target);
      }
      await cancelActiveRun(true);
    },
    [queuedFollowUp, cancelActiveRun],
  );

  useEffect(() => {
    setMounted(true);
    if (typeof window !== "undefined") {
      const sp = new URLSearchParams(window.location.search);
      if (sp.get("view") === "telemetry") {
        setStandaloneTelemetry(true);
        setTab("telemetry");
      }
      if (window.innerWidth < 640 && prefs.telemetryHudMode === "floating" && !prefs.telemetryHudCollapsed) {
        prefs.setPref("telemetryHudCollapsed", true);
      }
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Sync document <html lang> with active UI language
  useEffect(() => {
    document.documentElement.lang = prefs.lang === "en" ? "en" : "ru";
  }, [prefs.lang]);

  // Rudex DOM application
  useEffect(() => {
    const dark = applyRudexDomTheme(
      {
        themePreset: prefs.themePreset,
        customBg: prefs.customBg,
        customSurface: prefs.customSurface,
        customText: prefs.customText,
        customAccent: prefs.customAccent,
        uiStyle: prefs.uiStyle,
        cornerRadius: prefs.cornerRadius,
        bgGradient: prefs.bgGradient,
        wallpaperUrl: prefs.wallpaperUrl,
        glassBlur: prefs.glassBlur,
        surfaceOpacity: prefs.surfaceOpacity,
        uiFont: prefs.uiFont,
        chatFont: prefs.chatFont,
        codeFont: prefs.codeFont,
        fontSize: prefs.fontSize,
        zenMode: prefs.zenMode,
      },
      resolvedTheme,
    );
    setIsDarkDom(dark);
  }, [
    prefs.themePreset,
    prefs.customBg,
    prefs.customSurface,
    prefs.customText,
    prefs.customAccent,
    prefs.uiStyle,
    prefs.cornerRadius,
    prefs.bgGradient,
    prefs.wallpaperUrl,
    prefs.glassBlur,
    prefs.surfaceOpacity,
    prefs.uiFont,
    prefs.chatFont,
    prefs.codeFont,
    prefs.fontSize,
    prefs.zenMode,
    resolvedTheme,
  ]);

  // Global keyboard shortcuts (Ctrl+Alt+P Studio, Ctrl+Alt+L RU/EN, Ctrl+Alt+H Zen)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey && e.altKey) {
        const k = e.key.toLowerCase();
        if (k === "p") {
          e.preventDefault();
          setSettingsOpen((v) => !v);
        } else if (k === "l") {
          e.preventDefault();
          prefs.setPref("lang", prefs.lang === "ru" ? "en" : "ru");
        } else if (k === "h") {
          e.preventDefault();
          prefs.setPref("zenMode", !prefs.zenMode);
        }
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [prefs]);

  const refreshModels = useCallback(async (): Promise<boolean> => {
    try {
      const res = await api.getModels();
      setModels(res.models || []);
      setGpus(res.gpu || []);
      if (res.platform_context) setPlatformCtx(res.platform_context);
      setSelectedModel((prev) => prev || res.roles?.agent || res.models?.[0]?.id || "");
      if (res.orchestrator || res.review_model) {
        const st = usePrefsStore.getState();
        const patch: Partial<{ orchestratorModel: string; reviewModel: string }> = {};
        if (!st.orchestratorModel && res.orchestrator?.model) {
          patch.orchestratorModel = res.orchestrator.model;
        }
        if (!st.reviewModel && res.review_model) {
          patch.reviewModel = res.review_model;
        }
        if (Object.keys(patch).length > 0) {
          usePrefsStore.getState().patchPrefs(patch);
        }
      }
      return true;
    } catch {
      return false;
    }
  }, []);

  const refreshProjects = useCallback(async (): Promise<boolean> => {
    try {
      const res = await api.getProjects();
      setProjects(res.projects || []);
      return true;
    } catch {
      return false;
    }
  }, []);

  const refreshMemories = useCallback(async (): Promise<boolean> => {
    try {
      const res = await api.getMemories();
      setMemories(res.memories || []);
      return true;
    } catch {
      return false;
    }
  }, []);

  const refreshSessions = useCallback(async (): Promise<boolean> => {
    try {
      const res = await api.getSessions();
      setSessions(res.sessions || []);
      return true;
    } catch {
      return false;
    }
  }, []);

  const refreshMedia = useCallback(async (): Promise<boolean> => {
    try {
      const res = await api.getMedia(true);
      setMediaItems(res.items || []);
      return true;
    } catch {
      return false;
    }
  }, []);

  const refreshTelemetry = useCallback(async () => {
    try {
      const snap = await api.getTelemetry();
      setTelemetrySnapshot(snap);
      const tStr = new Date(snap.ts * 1000).toLocaleTimeString([], {
        hour: "2-digit",
        minute: "2-digit",
        second: "2-digit",
      });
      const kvMax = snap.engine?.kv?.max_tokens || 0;
      const kvUsed = snap.engine?.kv?.used_tokens || 0;
      const ramTot = snap.system?.ram_total_bytes || 0;
      const ramUsed = snap.system?.ram_used_bytes || 0;
      const sample: TelemetrySample = {
        time: tStr,
        ts: snap.ts,
        modelId: snap.engine?.model_id,
        tps: Number((snap.engine?.last_request?.decode_tok_s || 0).toFixed(1)),
        ttftMs: Math.round((snap.engine?.last_request?.ttft_s || 0) * 1000),
        gpuUtilPct: Object.fromEntries((snap.gpus || []).map((gpu) => [gpu.index, gpu.util_pct])),
        cpuPct: Math.round(snap.system?.cpu_pct ?? 0),
        ramPct: ramTot > 0 ? Math.round((ramUsed / ramTot) * 100) : 0,
        kvPct: kvMax > 0 ? Number(((kvUsed / kvMax) * 100).toFixed(2)) : 0,
      };
      setTelemetryHistory((prev) => [...prev.slice(-59), sample]);
    } catch {
      // ignore offline telemetry race
    }
  }, []);

  const handleSwitchLocalModel = useCallback(async (id: string) => {
    setSwitchingModelId(id);
    const card = models.find((m) => m.id === id);
    const gpus = card?.gpus && card.gpus.length > 0 ? card.gpus : [0];
    const gpuLabel = gpus.map((g) => `GPU ${g}`).join(" + ");
    const tid = toast.loading(ru ? `Запускаю профиль ${id} на ${gpuLabel}…` : `Starting ${id} on ${gpuLabel}…`);
    try {
      await api.switchModel(id);
      await refreshModels();
      await refreshTelemetry();
      setSelectedModel(id);
      toast.success(ru ? `Профиль ${id} активен на ${gpuLabel}` : `Switched ${gpuLabel} to ${id}`, { id: tid });
    } catch (err) {
      toast.error(err instanceof Error ? err.message : String(err), { id: tid });
    } finally {
      setSwitchingModelId("");
    }
  }, [models, refreshModels, refreshTelemetry, ru]);

  const needTelemetryPoll =
    Boolean(user) &&
    !telemetryPaused &&
    (prefs.telemetryHudEnabled || tab === "telemetry" || tab === "models" || standaloneTelemetry);

  const telemetryInFlightRef = useRef(false);

  useEffect(() => {
    if (!needTelemetryPoll) return;
    const tick = async () => {
      if (typeof document !== "undefined" && document.hidden) return;
      if (telemetryInFlightRef.current) return;
      telemetryInFlightRef.current = true;
      try {
        await refreshTelemetry();
      } finally {
        telemetryInFlightRef.current = false;
      }
    };
    void tick();
    const id = setInterval(() => void tick(), 3000);
    const onVis = () => {
      if (!document.hidden) void tick();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      clearInterval(id);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [needTelemetryPoll, refreshTelemetry]);

  const loadWorkspaceData = useCallback(async () => {
    const [modelsOk, projectsOk, memoriesOk, sessionsOk] = await Promise.all([
      refreshModels(),
      refreshProjects(),
      refreshMemories(),
      refreshSessions(),
      refreshMedia(),
    ]);
    if (!modelsOk || !sessionsOk) {
      setWorkspaceError(
        ru
          ? "Нет связи с сервером — часть данных (модели или чаты) не загрузилась."
          : "Cannot reach server — some workspace data failed to load.",
      );
    } else if (!projectsOk || !memoriesOk) {
      setWorkspaceError(
        ru
          ? "Часть разделов (проекты или память) временно недоступна."
          : "Some workspace sections (projects or memory) are temporarily unavailable.",
      );
    } else {
      setWorkspaceError("");
    }
  }, [refreshModels, refreshProjects, refreshMemories, refreshSessions, refreshMedia, ru]);

  // Dismiss transient menus & mobile drawer on Escape / outside click
  useEffect(() => {
    if (!projectMenuOpen && !mobileHeaderMenuOpen && !drawerOpen) return;
    const onDown = (e: MouseEvent) => {
      if (projectMenuOpen && projectMenuRef.current && !projectMenuRef.current.contains(e.target as Node)) {
        setProjectMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setProjectMenuOpen(false);
        setMobileHeaderMenuOpen(false);
        setDrawerOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [projectMenuOpen, mobileHeaderMenuOpen, drawerOpen]);

  // Initial auth check
  useEffect(() => {
    let active = true;
    api
      .getMe()
      .then((res) => {
        if (!active) return;
        setUser(res.user);
        if (res.user?.prefs && Object.keys(res.user.prefs).length > 0) {
          prefs.patchPrefs(res.user.prefs);
        }
        lastSyncedPrefsRef.current = JSON.stringify(extractSyncablePrefs(usePrefsStore.getState()));
        hydratedRef.current = true;
        setAuthChecked(true);
        void loadWorkspaceData();
      })
      .catch(() => {
        if (!active) return;
        setUser(null);
        setAuthChecked(true);
      });
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Cross-device account preference sync (debounced; skips echo writes from other tabs)
  const syncKey = JSON.stringify(extractSyncablePrefs(prefs));
  useEffect(() => {
    if (!user || !hydratedRef.current) return;
    if (syncKey === lastSyncedPrefsRef.current) return;
    const timer = setTimeout(() => {
      if (syncKey === lastSyncedPrefsRef.current) return;
      lastSyncedPrefsRef.current = syncKey;
      void api.saveUserPrefs(JSON.parse(syncKey)).catch(() => {});
    }, 900);
    return () => clearTimeout(timer);
  }, [user, syncKey]);

  // Cross-tab synchronization via storage event and BroadcastChannel
  useEffect(() => {
    if (!user || typeof window === "undefined") return;
    let bc: BroadcastChannel | null = null;
    if (typeof BroadcastChannel !== "undefined") {
      try {
        bc = new BroadcastChannel("miyori-sync");
        syncChannelRef.current = bc;
        bc.onmessage = (ev: MessageEvent) => {
          const kind = ev.data?.type;
          if (kind === "sessions_changed") {
            void refreshSessions();
          }
        };
      } catch {
        bc = null;
      }
    }
    const onStorage = (e: StorageEvent) => {
      if (e.key === "miyori-studio-prefs-v2" && e.newValue) {
        const rehydrated = usePrefsStore.persist.rehydrate();
        lastSyncedPrefsRef.current = JSON.stringify(extractSyncablePrefs(usePrefsStore.getState()));
        void Promise.resolve(rehydrated).then(() => {
          lastSyncedPrefsRef.current = JSON.stringify(extractSyncablePrefs(usePrefsStore.getState()));
        });
      }
    };
    window.addEventListener("storage", onStorage);
    return () => {
      window.removeEventListener("storage", onStorage);
      if (bc) {
        bc.close();
        if (syncChannelRef.current === bc) syncChannelRef.current = null;
      }
    };
  }, [user, refreshSessions]);

  // Reconcile open thread and connection state after mobile screen wake or network recovery
  useEffect(() => {
    if (!user || typeof window === "undefined") return;
    const reconcileOnResume = async () => {
      if (workspaceErrorRef.current) {
        void loadWorkspaceData();
      } else {
        void refreshSessions();
      }
      const currentSid = sidRef.current;
      if (!currentSid) return;
      if (abortRef.current && !bgTurnIdRef.current) return;
      const startRun = runIdRef.current;
      try {
        const res = await api.getMessages(currentSid);
        if (runIdRef.current !== startRun || sidRef.current !== currentSid || (abortRef.current && !bgTurnIdRef.current)) {
          return;
        }
        const mapped = mapStoredMessages(res.messages || []);
        const lastWithUsage = [...mapped].reverse().find((m) => m.usage?.prompt_tokens);
        if (lastWithUsage?.usage?.prompt_tokens) {
          setPromptTokens(lastWithUsage.usage.prompt_tokens);
        }
        if (res.active_turn?.id) {
          setMessages(applyBackgroundStatus(mapped, res.active_turn));
          setBgTurnId(res.active_turn.id);
          activeTurnIdRef.current = res.active_turn.id;
          setIsRunning(true);
          try {
            const ap = await api.listApprovals(currentSid);
            if (runIdRef.current !== startRun || sidRef.current !== currentSid || (abortRef.current && !bgTurnIdRef.current)) {
              return;
            }
            if (Array.isArray(ap.approvals)) {
              setPendingApprovals(ap.approvals);
            }
          } catch {
            // non-fatal
          }
        } else if (bgTurnIdRef.current || (isRunningRef.current && !abortRef.current)) {
          setMessages(mapped);
          setBgTurnId("");
          setIsRunning(false);
          setPendingApprovals([]);
          activeTurnIdRef.current = "";
        } else if (mapped.length > messagesRef.current.length) {
          setMessages(mapped);
        }
      } catch {
        // retry on next resume or poll
      }
    };
    const onVisibility = () => {
      if (document.visibilityState === "visible") {
        void reconcileOnResume();
      }
    };
    const onOnline = () => {
      void reconcileOnResume();
    };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("online", onOnline);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("online", onOnline);
    };
  }, [user, applyBackgroundStatus, loadWorkspaceData, refreshSessions]);

  const handleLogin = async (username: string, password: string) => {
    const res = await api.login(username, password);
    setUser(res.user);
    setSid("");
    setMessages([]);
    setPromptTokens(0);
    if (res.user?.prefs && Object.keys(res.user.prefs).length > 0) {
      prefs.patchPrefs(res.user.prefs);
    }
    lastSyncedPrefsRef.current = JSON.stringify(extractSyncablePrefs(usePrefsStore.getState()));
    hydratedRef.current = true;
    await loadWorkspaceData();
  };

  const handleLogout = async () => {
    runIdRef.current += 1;
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    await cancelActiveRun();
    setIsRunning(false);
    try {
      await api.logout();
    } catch {
      // ignore
    }
    hydratedRef.current = false;
    setUser(null);
    setSid("");
    setMessages([]);
    setSessions([]);
    setProjects([]);
    setMemories([]);
    prefs.setPref("activeProjectId", "");
  };

  const activeSession = useMemo(() => sessions.find((s) => s.id === sid) || null, [sessions, sid]);
  const effectiveProjectId = sid && activeSession ? activeSession.project_id : prefs.activeProjectId || "";
  const activeProject = useMemo(
    () => projects.find((p) => p.id === effectiveProjectId) || null,
    [projects, effectiveProjectId],
  );

  const sessionsByProject = useMemo(() => {
    const map = new Map<string, SessionSummary[]>();
    const unowned: SessionSummary[] = [];
    const q = chatSearch.trim().toLowerCase();
    for (const s of sessions) {
      if (q && !s.title.toLowerCase().includes(q)) continue;
      if (s.project_id && projects.some((p) => p.id === s.project_id)) {
        const list = map.get(s.project_id) || [];
        list.push(s);
        map.set(s.project_id, list);
      } else {
        unowned.push(s);
      }
    }
    return { byProject: map, recent: unowned };
  }, [sessions, projects, chatSearch]);

  const effectiveMaxCtx = useMemo(() => {
    const modelId = liveStream.active && liveStream.modelId
      ? liveStream.modelId
      : prefs.agentMode === "orchestrator" && prefs.orchestratorModel
        ? prefs.orchestratorModel : selectedModel;
    return workingContextTokens(
      models.find((x) => x.id === modelId),
      telemetrySnapshot?.models_metrics?.[modelId]?.context_max,
      platformCtx,
    );
  }, [models, selectedModel, platformCtx, liveStream.active, liveStream.modelId, prefs.agentMode, prefs.orchestratorModel, telemetrySnapshot]);

  const ctxPct = useMemo(
    () => Math.min(100, Math.round((promptTokens / Math.max(effectiveMaxCtx, 1)) * 100)),
    [promptTokens, effectiveMaxCtx],
  );

  const handleNewThread = (forProjectId?: string) => {
    runIdRef.current += 1;
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    detachActiveStream();
    setIsRunning(false);
    setSid("");
    setMessages([]);
    setPromptTokens(0);
    if (forProjectId !== undefined) {
      prefs.setPref("activeProjectId", forProjectId);
    }
    setTab("chat");
    setDrawerOpen(false);
  };

  const handleOpenSession = async (session: SessionSummary) => {
    const openRun = ++runIdRef.current;
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    detachActiveStream();
    setIsRunning(false);
    setTab("chat");
    setDrawerOpen(false);
    setSid(session.id);
    if (session.model) setSelectedModel(session.model);
    if (session.project_id) {
      prefs.setPref("activeProjectId", session.project_id);
      setExpandedProjects((prev) => ({ ...prev, [session.project_id]: true }));
    }
    try {
      const res = await api.getMessages(session.id);
      if (runIdRef.current !== openRun) return;
      const mapped = mapStoredMessages(res.messages || []);
      if (res.active_turn?.id) {
        setMessages(applyBackgroundStatus(mapped, res.active_turn));
        setBgTurnId(res.active_turn.id);
        activeTurnIdRef.current = res.active_turn.id;
        setIsRunning(true);
      } else {
        setMessages(mapped);
        setBgTurnId("");
        setIsRunning(false);
      }
      const lastWithUsage = [...mapped].reverse().find((m) => m.usage?.prompt_tokens);
      setPromptTokens(lastWithUsage?.usage?.prompt_tokens || 0);
      try {
        const apr = await api.listApprovals(session.id);
        if (runIdRef.current === openRun && Array.isArray(apr.approvals)) {
          setPendingApprovals(apr.approvals);
        }
      } catch {
        // non-fatal
      }
    } catch (err) {
      if (runIdRef.current === openRun) {
        toast.error(err instanceof Error ? err.message : "Failed to load session");
      }
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    if (typeof window !== "undefined" && !window.confirm(ru ? "Удалить этот диалог?" : "Delete this conversation?")) {
      return;
    }
    if (sid === sessionId) {
      runIdRef.current += 1;
      queueFollowUp("");
      await cancelActiveRun();
      setIsRunning(false);
    }
    try {
      await api.deleteSession(sessionId);
      if (sid === sessionId) {
        setSid("");
        setMessages([]);
        setPromptTokens(0);
      }
      await refreshSessions();
      broadcastSync("sessions_changed");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Delete failed");
    }
  };

  const handleSaveRename = async (sessionId: string) => {
    const clean = editingTitle.trim();
    setEditingSid("");
    if (!clean) return;
    try {
      await api.patchSession(sessionId, { title: clean });
      await refreshSessions();
      broadcastSync("sessions_changed");
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Rename failed");
    }
  };

  const handleCompact = async () => {
    if (!sid) {
      toast.info(ru ? "Сначала откройте или начните диалог." : "Open or start a thread before compacting.");
      return;
    }
    if (isRunning || isCompacting) return;
    const targetSid = sid;
    const startRun = runIdRef.current;
    setIsCompacting(true);
    try {
      const res = await api.compactSession(targetSid, selectedModel);
      if (sidRef.current !== targetSid || runIdRef.current !== startRun) return;
      if (!res.compacted) {
        toast.info(ru ? "Диалог ещё короткий — сжимать нечего." : "Thread is still short; nothing to compact yet.");
      } else {
        const refreshed = await api.getMessages(targetSid);
        if (sidRef.current !== targetSid || runIdRef.current !== startRun) return;
        setMessages(mapStoredMessages(refreshed.messages || []));
        setPromptTokens(res.after_tokens || 0);
        await refreshMemories();
        toast.success(
          ru
            ? `Сжато сообщений: было ${res.before}, стало ${res.after}`
            : `Compacted messages: ${res.before} to ${res.after}`,
        );
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Compact failed");
    } finally {
      setIsCompacting(false);
    }
  };

  const handleExportMarkdown = () => {
    if (messages.length === 0) {
      toast.info(ru ? "Нет сообщений для экспорта" : "No messages to export");
      return;
    }
    const title = activeSession?.title || "miyori-chat";
    const lines = [`# ${title}`, ""];
    for (const m of messages) {
      const roleLabel =
        m.role === "user"
          ? ru
            ? "Пользователь"
            : "User"
          : m.role === "system"
            ? "System"
            : ru
              ? brand.agentNameRu
              : brand.agentNameEn;
      lines.push(`## ${roleLabel}`);
      lines.push(m.text || m.error || "");
      lines.push("");
    }
    const blob = new Blob([lines.join("\n")], { type: "text/markdown;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${title.replace(/[^a-zA-Z0-9а-яА-Я_-]+/g, "-").slice(0, 40) || "chat"}.md`;
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleSendMessage = async (text: string, images: string[], attachments: ChatAttachment[] = []) => {
    if (isRunning || isCompacting) return;
    if (text.trim()) prefs.pushPromptHistory(text.trim());
    const myRun = ++runIdRef.current;
    const isEphem = ephemeralChat;
    const ephemHistory = isEphem
      ? messages
          .filter((m) => m.role === "user" || m.role === "assistant")
          .slice(-40)
          .map((m) => ({ role: m.role, content: m.text }))
      : undefined;

    const baseMsgCount = messagesRef.current.length;
    const uid = `u_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    const aid = `a_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    setMessages((prev) => [
      ...prev,
      {
        id: uid,
        role: "user",
        text: text || (attachments.length > 0 ? (ru ? "Анализ прикреплённых файлов" : "Analyze attached files") : "[image]"),
        images,
        attachments: attachments.length > 0 ? attachments : undefined,
      },
      { id: aid, role: "assistant", text: "", statusNote: String(t.connectingStatus) },
    ]);
    setBgTurnId("");
    setIsRunning(true);
    if (attachments.length > 0) setFilesRefreshTick((n) => n + 1);

    const effectiveTurnModelId =
      prefs.agentMode === "orchestrator" && prefs.orchestratorModel
        ? prefs.orchestratorModel
        : selectedModel || "";
    let startedPerf = performance.now();
    let firstTokPerf: number | null = null;
    let streamChars = 0;
    let streamModelId = effectiveTurnModelId;
    setLiveStream({ active: true, tps: 0, tokens: 0, ttftS: null, elapsedS: 0, modelId: effectiveTurnModelId });

    const resetStreamStats = (modelId: string) => {
      startedPerf = performance.now();
      firstTokPerf = null;
      streamChars = 0;
      streamModelId = modelId;
      setLiveStream({ active: true, tps: 0, tokens: 0, ttftS: null, elapsedS: 0, modelId });
    };

    const bumpStreamStats = (addedChars: number) => {
      if (addedChars <= 0) return;
      const now = performance.now();
      if (firstTokPerf === null) firstTokPerf = now;
      const firstTok = firstTokPerf;
      streamChars += addedChars;
      const elapsedS = (now - startedPerf) / 1000;
      const decodeS = Math.max(0.05, (now - firstTok) / 1000);
      const estTok = Math.max(1, Math.round(streamChars / 3.8));
      setLiveStream((prev) => ({
        ...prev,
        active: true,
        tps: Number((estTok / decodeS).toFixed(1)),
        tokens: estTok,
        ttftS: Number(((firstTok - startedPerf) / 1000).toFixed(2)),
        elapsedS: Number(elapsedS.toFixed(2)),
      }));
    };

    const ac = new AbortController();
    abortRef.current = ac;
    let touchedFiles = false;
    let needReasoningBreak = false;
    let needAssistantBreak = false;
    let streamSid = sid;
    let handedToBg = false;
    let sawTerminalEvent = false;
    let httpRejected = false;

    const patchAssistant = (fn: (cur: UiChatMessage) => UiChatMessage) => {
      if (runIdRef.current !== myRun) return;
      setMessages((prev) => prev.map((m) => (m.id === aid ? fn(m) : m)));
    };

    const reconcileInterruptedTurn = async (targetSid: string): Promise<"bg" | "synced" | "none"> => {
      if (isEphem || !targetSid) return "none";
      const delays = [0, 800, 1600];
      for (const waitMs of delays) {
        if (waitMs > 0) await new Promise((resolve) => setTimeout(resolve, waitMs));
        if (runIdRef.current !== myRun) return "none";
        try {
          const snap = await api.getMessages(targetSid);
          if (runIdRef.current !== myRun) return "none";
          const mapped = mapStoredMessages(snap.messages || []);
          const lastWithUsage = [...mapped].reverse().find((m) => m.usage?.prompt_tokens);
          if (lastWithUsage?.usage?.prompt_tokens) {
            setPromptTokens(lastWithUsage.usage.prompt_tokens);
          }
          if (snap.active_turn?.id) {
            handedToBg = true;
            setMessages(applyBackgroundStatus(mapped, snap.active_turn));
            setBgTurnId(snap.active_turn.id);
            activeTurnIdRef.current = snap.active_turn.id;
            setIsRunning(true);
            return "bg";
          }
          if (mapped.length > baseMsgCount && mapped[mapped.length - 1]?.role === "assistant") {
            setMessages(mapped);
            return "synced";
          }
          return "none";
        } catch {
          // retry with backoff while mobile network wakes up
        }
      }
      return "none";
    };

    try {
      const res = await fetch("/agent/api/chat", {
        method: "POST",
        credentials: "include",
        signal: ac.signal,
        headers: {
          "Content-Type": "application/json",
          "X-Miyori-Request": "1",
          traceparent: createTraceparent(),
        },
        body: JSON.stringify({
          text,
          session_id: isEphem ? undefined : sid || undefined,
          ephemeral: isEphem,
          history: ephemHistory,
          model: selectedModel || undefined,
          project_id: effectiveProjectId,
          tone: prefs.defaultTone,
          custom_tone: prefs.customTone || "",
          about_user: prefs.aboutUser || "",
          account_profile: prefs.accountProfile || "auto",
          model_prompts: prefs.modelPrompts || {},
          traits: prefs.traits,
          memory_enabled: prefs.memoryEnabled,
          auto_extract_memory: prefs.autoExtractMemory,
          thinking: (() => {
            const tm = models.find((m) => m.id === selectedModel)?.thinking_mode;
            if (tm === "always") return true;
            if (tm === "none") return false;
            return prefs.thinking;
          })(),
          effort: prefs.effort,
          temperature: prefs.temperature,
          top_p: prefs.topP,
          max_steps: prefs.maxSteps > 0 ? prefs.maxSteps : undefined,
          cache_prompt: prefs.cachePrompt,
          auto_compact: prefs.autoCompact,
          auto_compact_threshold: prefs.autoCompactThreshold,
          ctx_externalize_chars: prefs.ctxExternalizeChars,
          permission_mode: prefs.permissionMode,
          disabled_tools: prefs.disabledTools,
          use_orchestrator: prefs.agentMode === "orchestrator" || prefs.useOrchestrator,
          orchestrator_model:
            prefs.agentMode === "orchestrator"
              ? prefs.orchestratorModel || undefined
              : prefs.useOrchestrator
                ? prefs.orchestratorModel
                : undefined,
          agent_mode: prefs.agentMode,
          worker_model: prefs.agentMode === "orchestrator" ? prefs.workerModel || undefined : undefined,
          review_model: prefs.agentMode === "auto_review" ? prefs.reviewModel || undefined : undefined,
          auto_review_trigger: prefs.autoReviewTrigger,
          auto_review_max_rounds: prefs.autoReviewMaxRounds,
          images,
          attachments,
        }),
      });

      if (!res.ok || !res.body) {
        httpRejected = true;
        let detail = `HTTP ${res.status}`;
        try {
          const errJson = (await res.json()) as { detail?: string };
          if (errJson?.detail) detail = String(errJson.detail);
        } catch {
          // keep HTTP status string
        }
        if (res.status === 404 && detail.toLowerCase().includes("project") && runIdRef.current === myRun) {
          prefs.setPref("activeProjectId", "");
        }
        throw new Error(detail);
      }

      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";

      const processSseFrame = (frame: string) => {
        if (runIdRef.current !== myRun || ac.signal.aborted) return;
        for (const line of frame.split(/\r?\n/)) {
          if (!line.startsWith("data:")) continue;
          const raw = line.slice(5).trim();
          if (!raw) continue;
          let ev: Record<string, unknown>;
          try {
            ev = JSON.parse(raw);
          } catch {
            continue;
          }
          const kind = String(ev.type || "");
          if (kind === "session" && typeof ev.id === "string") {
              streamSid = ev.id;
              if (runIdRef.current === myRun && !isEphem) setSid(ev.id);
            } else if (kind === "turn" && typeof ev.id === "string") {
              if (runIdRef.current === myRun) activeTurnIdRef.current = ev.id;
              if (typeof ev.trace_id === "string") {
                patchAssistant((cur) => ({ ...cur, traceId: String(ev.trace_id) }));
              }
            } else if (kind === "stage") {
              patchAssistant((cur) => ({ ...cur, stage: String(ev.stage), statusNote: undefined }));
            } else if (kind === "catalog") {
              patchAssistant((cur) => ({ ...cur, catalog: ev.catalog as UiChatMessage["catalog"] }));
            } else if (kind === "approval_required" && typeof ev.id === "string") {
              if (runIdRef.current === myRun) {
                const approval: PendingApproval = {
                  id: ev.id,
                  turn_id: String(ev.turn_id || activeTurnIdRef.current || ""),
                  session_id: String(ev.session_id || sid || ""),
                  tool: String(ev.tool || "tool"),
                  risk: String(ev.risk || "write"),
                  args_preview: String(ev.args_preview || "{}"),
                  args_full: typeof ev.args_full === "string" ? ev.args_full : undefined,
                  args_truncated: Boolean(ev.args_truncated),
                  args_sha256: typeof ev.args_sha256 === "string" ? ev.args_sha256 : undefined,
                  created: Date.now() / 1000,
                  expires: Date.now() / 1000 + Number(ev.timeout_s || 120),
                };
                setPendingApprovals((prev) =>
                  prev.some((item) => item.id === approval.id) ? prev : [...prev, approval],
                );
                patchAssistant((cur) => ({
                  ...cur,
                  statusNote: ru ? `Ожидание подтверждения: ${approval.tool}` : `Waiting for approval: ${approval.tool}`,
                }));
              }
            } else if (kind === "approval_resolved" && typeof ev.id === "string") {
              if (runIdRef.current === myRun) {
                setPendingApprovals((prev) => prev.filter((item) => item.id !== ev.id));
                patchAssistant((cur) => ({ ...cur, statusNote: undefined }));
              }
            } else if (kind === "cancelled") {
              sawTerminalEvent = true;
              if (runIdRef.current === myRun) setPendingApprovals([]);
              patchAssistant((cur) => ({ ...cur, statusNote: undefined }));
            } else if (kind === "orchestrator") {
              const orchId = String(ev.orchestrator || "");
              if (orchId && orchId !== streamModelId) resetStreamStats(orchId);
              patchAssistant((cur) => ({ ...cur, orchestrator: orchId }));
            } else if (kind === "memory_report") {
              const items = (ev.items as UiChatMessage["memories"]) || [];
              patchAssistant((cur) => ({ ...cur, memories: items }));
            } else if (kind === "compacted") {
              const comp = {
                mode: String(ev.mode || "auto"),
                tier: String(ev.tier || "mask"),
                before_tokens: Number(ev.before_tokens || 0),
                after_tokens: Number(ev.after_tokens || 0),
                masked_tools: ev.masked_tools !== undefined ? Number(ev.masked_tools) : undefined,
                saved_memories: (ev.saved_memories as { id: string; scope: string; content: string }[]) || [],
                summary_preview: typeof ev.summary_preview === "string" ? ev.summary_preview : undefined,
              };
              if (runIdRef.current === myRun) setPromptTokens(comp.after_tokens);
              patchAssistant((cur) => ({ ...cur, compaction: comp }));
              if (!isEphem && comp.saved_memories && comp.saved_memories.length > 0) {
                void refreshMemories();
              }
            } else if (kind === "status") {
              needReasoningBreak = true;
              const current = ev.step;
              const limit = ev.step_limit;
              if (typeof ev.model === "string" && ev.model &&
                (typeof current === "number" || ev.model !== streamModelId)) {
                resetStreamStats(ev.model);
              }
              patchAssistant((cur) => ({
                ...cur,
                statusNote: String(ev.text || ""),
                turnStep: typeof current === "number" && typeof limit === "number" && limit > 0
                  ? { current, limit }
                  : cur.turnStep,
              }));
            } else if (kind === "reasoning_delta") {
              const chunk = String(ev.text || "");
              if (chunk) {
                bumpStreamStats(chunk.length);
                const addBreak = needReasoningBreak;
                needReasoningBreak = false;
                patchAssistant((cur) => ({
                  ...cur,
                  reasoning: cur.reasoning
                    ? addBreak
                      ? `${cur.reasoning}\n\n${chunk}`
                      : `${cur.reasoning}${chunk}`
                    : chunk,
                }));
              }
            } else if (kind === "reasoning") {
              needReasoningBreak = true;
              if (ev.streamed === true) {
                continue;
              }
              const next = String(ev.text || "").trim();
              if (next) {
                bumpStreamStats(next.length);
                patchAssistant((cur) => ({
                  ...cur,
                  reasoning: cur.reasoning
                    ? cur.reasoning.endsWith(next)
                      ? cur.reasoning
                      : `${cur.reasoning}\n\n${next}`
                    : next,
                }));
              }
            } else if (kind === "assistant_delta") {
              const chunk = String(ev.text || "");
              if (chunk) {
                bumpStreamStats(chunk.length);
                const addBreak = needAssistantBreak;
                needAssistantBreak = false;
                patchAssistant((cur) => ({
                  ...cur,
                  text: cur.text
                    ? addBreak
                      ? `${cur.text}\n\n${chunk}`
                      : `${cur.text}${chunk}`
                    : chunk,
                  statusNote: undefined,
                }));
              }
            } else if (kind === "assistant") {
              needAssistantBreak = true;
              const chunkText = String(ev.text || "");
              if (ev.streamed === true) {
                patchAssistant((cur) => ({
                  ...cur,
                  text: cur.text ? cur.text : chunkText,
                  statusNote: undefined,
                }));
                continue;
              }
              bumpStreamStats(chunkText.length);
              patchAssistant((cur) => ({
                ...cur,
                text: cur.text ? `${cur.text}\n\n${chunkText}` : chunkText,
                statusNote: undefined,
              }));
            } else if (kind === "tool_prepare") {
              const tname = String(ev.name || "tool");
              const label = humanToolName(tname, prefs.lang);
              bumpStreamStats(1);
              patchAssistant((cur) => ({
                ...cur,
                statusNote: ru ? `Готовит: ${label}…` : `Preparing: ${label}…`,
              }));
            } else if (kind === "tool") {
              needReasoningBreak = true;
              needAssistantBreak = true;
              const tname = String(ev.name || "tool");
              if (tname === "write_file" || tname === "edit_file") touchedFiles = true;
              const targs = ev.args ? JSON.stringify(ev.args) : "";
              bumpStreamStats(targs.length);
              patchAssistant((cur) => ({
                ...cur,
                statusNote: undefined,
                tools: [
                  ...(cur.tools || []),
                  {
                    id: `tc_${Date.now()}_${(cur.tools || []).length}`,
                    name: tname,
                    argsText: targs,
                    pinned: /comfy__(gen_|upscale_)/.test(tname),
                  },
                ],
              }));
            } else if (kind === "tool_result") {
              const tname = String(ev.name || "");
              const rtext =
                typeof ev.result === "string" ? ev.result : JSON.stringify(ev.result ?? {}, null, 2);
              const isOk = !(
                ev.result &&
                typeof ev.result === "object" &&
                (ev.result as Record<string, unknown>).ok === false
              );
              patchAssistant((cur) => {
                const list = [...(cur.tools || [])];
                for (let idx = list.length - 1; idx >= 0; idx--) {
                  if (list[idx].name === tname && list[idx].resultText === undefined) {
                    list[idx] = { ...list[idx], resultText: rtext, ok: isOk };
                    break;
                  }
                }
                return { ...cur, tools: list };
              });
            } else if (kind === "usage") {
              try {
                const u = JSON.parse(String(ev.text || "{}"));
                if (u.prompt_tokens && runIdRef.current === myRun) setPromptTokens(Number(u.prompt_tokens));
                patchAssistant((cur) => ({ ...cur, usage: u }));
              } catch {
                // ignore malformed usage json
              }
            } else if (kind === "note") {
              patchAssistant((cur) => ({ ...cur, statusNote: String(ev.text || "") }));
            } else if (kind === "error") {
              sawTerminalEvent = true;
              if (runIdRef.current === myRun) setPendingApprovals([]);
              const isStepLimit = ev.code === "step_limit" || ev.can_continue === true;
              patchAssistant((cur) => ({
                ...cur,
                error: String(ev.text || "Error"),
                stepLimitReached: isStepLimit,
                statusNote: undefined,
              }));
            } else if (kind === "done") {
              sawTerminalEvent = true;
              if (runIdRef.current === myRun) setPendingApprovals([]);
              const u = ev.usage as UiChatMessage["usage"] | undefined;
              if (u?.prompt_tokens && runIdRef.current === myRun) setPromptTokens(Number(u.prompt_tokens));
              const doneTps =
                typeof ev.decode_tok_s === "number" && ev.decode_tok_s > 0
                  ? ev.decode_tok_s
                  : typeof ev.tok_s === "number" && ev.tok_s > 0
                    ? ev.tok_s
                    : 0;
              setLiveStream((prev) => ({
                ...prev,
                active: false,
                modelId: typeof ev.model === "string" && ev.model ? ev.model : prev.modelId,
                tps: doneTps > 0 ? doneTps : prev.tps,
                tokens: Number(u?.completion_tokens || prev.tokens),
                ttftS: typeof ev.ttft_s === "number" ? ev.ttft_s : prev.ttftS,
                elapsedS: typeof ev.wall_s === "number" ? ev.wall_s : prev.elapsedS,
              }));
              patchAssistant((cur) => ({
                ...cur,
                usage: u || cur.usage,
                wall_s: typeof ev.wall_s === "number" ? ev.wall_s : cur.wall_s,
                tok_s: typeof ev.tok_s === "number" ? ev.tok_s : cur.tok_s,
                statusNote: undefined,
              }));
              void refreshTelemetry();
              if (prefs.soundOnDone) playDoneChime();
            }
        }
      };

      while (true) {
        const { done, value } = await reader.read();
        if (runIdRef.current !== myRun) break;
        if (done) {
          buf += dec.decode();
          if (buf.trim()) {
            for (const tail of buf.split(/\r?\n\r?\n/)) {
              if (tail.trim()) processSseFrame(tail);
            }
            buf = "";
          }
          break;
        }
        buf += dec.decode(value, { stream: true });
        const frames = buf.split(/\r?\n\r?\n/);
        buf = frames.pop() ?? "";
        for (const frame of frames) {
          if (frame.trim()) processSseFrame(frame);
        }
      }
      if (abortRef.current === ac) abortRef.current = null;
      if (runIdRef.current === myRun && !sawTerminalEvent && !ac.signal.aborted) {
        const rec = await reconcileInterruptedTurn(streamSid);
        if (rec === "none" && runIdRef.current === myRun) {
          patchAssistant((cur) => ({
            ...cur,
            statusNote: undefined,
            error:
              cur.error ||
              (ru
                ? "Соединение прервалось до завершения ответа. Попробуйте обновить чат или повторить запрос."
                : "Connection closed before the response finished. Refresh the thread or retry."),
          }));
        }
      }
      if (runIdRef.current === myRun) {
        if (!isEphem) {
          await refreshSessions();
          broadcastSync("sessions_changed");
        }
        if (touchedFiles) {
          setFilesRefreshTick((n) => n + 1);
        }
      }
    } catch (err) {
      if (abortRef.current === ac) abortRef.current = null;
      if (runIdRef.current === myRun) {
        if ((err as Error)?.name === "AbortError") {
          patchAssistant((cur) =>
            cur.text || (cur.tools && cur.tools.length)
              ? { ...cur, statusNote: undefined }
              : {
                  ...cur,
                  statusNote: undefined,
                  error: cur.error || (ru ? "Генерация отменена" : "Generation cancelled"),
                },
          );
          if (!isEphem) {
            void refreshSessions();
            broadcastSync("sessions_changed");
          }
        } else if (httpRejected) {
          const msg = err instanceof Error ? err.message : "Request failed";
          patchAssistant((cur) => ({ ...cur, error: cur.error || msg, statusNote: undefined }));
        } else {
          const rec = await reconcileInterruptedTurn(streamSid);
          if (rec === "none" && runIdRef.current === myRun) {
            const msg = err instanceof Error ? err.message : "Request failed";
            patchAssistant((cur) => ({ ...cur, error: cur.error || msg, statusNote: undefined }));
          } else if (rec === "synced" && !isEphem) {
            void refreshSessions();
            broadcastSync("sessions_changed");
          }
        }
      }
    } finally {
      if (runIdRef.current === myRun) {
        if (abortRef.current === ac) abortRef.current = null;
        setLiveStream((prev) => ({ ...prev, active: false }));
        if (!handedToBg) {
          setIsRunning(false);
          setPendingApprovals([]);
          activeTurnIdRef.current = "";
        }
      }
    }
  };

  // Persist active session id across F5 reload and restore on first hydration
  useEffect(() => {
    if (typeof window === "undefined") return;
    if (sid) {
      window.sessionStorage.setItem("miyori_active_sid", sid);
    } else if (hydratedRef.current) {
      window.sessionStorage.removeItem("miyori_active_sid");
    }
  }, [sid]);

  useEffect(() => {
    if (!user || restoredSidRef.current || sessions.length === 0) return;
    restoredSidRef.current = true;
    if (sid || typeof window === "undefined") return;
    const savedSid = window.sessionStorage.getItem("miyori_active_sid") || "";
    const match = savedSid ? sessions.find((s) => s.id === savedSid) : undefined;
    if (match) {
      void handleOpenSession(match);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user, sessions]);

  // Poll session messages while a detached turn is running in background
  useEffect(() => {
    if (!user || !sid || !bgTurnId || abortRef.current) return;
    let cancelled = false;
    let inFlight = false;
    const poll = async () => {
      if (cancelled || inFlight || (typeof document !== "undefined" && document.hidden)) return;
      inFlight = true;
      try {
        const res = await api.getMessages(sid);
        if (cancelled) return;
        const mapped = mapStoredMessages(res.messages || []);
        const lastWithUsage = [...mapped].reverse().find((m) => m.usage?.prompt_tokens);
        if (lastWithUsage?.usage?.prompt_tokens) {
          setPromptTokens(lastWithUsage.usage.prompt_tokens);
        }
        if (res.active_turn?.id) {
          setMessages(applyBackgroundStatus(mapped, res.active_turn));
          activeTurnIdRef.current = res.active_turn.id;
          try {
            const ap = await api.listApprovals(sid);
            if (!cancelled) setPendingApprovals(ap.approvals || []);
          } catch {
            // keep existing approvals until next poll
          }
        } else {
          setMessages(mapped);
          setBgTurnId("");
          setIsRunning(false);
          setPendingApprovals([]);
          activeTurnIdRef.current = "";
          void refreshSessions();
          setFilesRefreshTick((n) => n + 1);
          if (prefs.soundOnDone) playDoneChime();
        }
      } catch {
        // retry on next interval
      } finally {
        inFlight = false;
      }
    };
    const timer = setInterval(() => void poll(), 3000);
    const onVis = () => {
      if (!document.hidden) void poll();
    };
    document.addEventListener("visibilitychange", onVis);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVis);
    };
  }, [user, sid, bgTurnId, applyBackgroundStatus, refreshSessions, prefs.soundOnDone]);

  const handleToggleEphemeralChat = async (next: boolean) => {
    runIdRef.current += 1;
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    setEphemeralChat(next);
    setIsRunning(false);
    setSid("");
    setMessages([]);
    setPromptTokens(0);
    toast.info(
      next
        ? ru
          ? "Включён временный чат (без записи в историю)"
          : "Temporary chat ON"
        : ru
          ? "Обычный режим (история сохраняется, временный чат очищен)"
          : "Normal history mode (incognito thread cleared)",
    );
    await cancelActiveRun();
  };

  // Auto-dispatch queued follow-up once streaming and compaction both end
  useEffect(() => {
    if (!isRunning && !isCompacting && (queuedFollowUp.trim() || queuedPayloadRef.current)) {
      const payload = queuedPayloadRef.current || { text: queuedFollowUp, images: [], attachments: [] };
      queuedPayloadRef.current = null;
      setQueuedFollowUp("");
      void handleSendMessage(payload.text, payload.images, payload.attachments);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [isRunning, isCompacting, queuedFollowUp]);

  sendMessageRef.current = handleSendMessage;

  const handleRegenerate = useCallback((assistantMsgId: string) => {
    const cur = messagesRef.current;
    const idx = cur.findIndex((m) => m.id === assistantMsgId);
    for (let i = idx - 1; i >= 0; i--) {
      if (cur[i].role === "user") {
        void sendMessageRef.current(cur[i].text, cur[i].images || [], cur[i].attachments || []);
        return;
      }
    }
  }, []);

  const handleContinueStepLimit = useCallback(() => {
    void sendMessageRef.current(
      ru
        ? "Продолжай с последнего чекпоинта и заверши оставшиеся шаги."
        : "Continue from the last checkpoint and finish the remaining steps.",
      [],
    );
  }, [ru]);

  const handlePinMemory = useCallback(async (text: string) => {
    const summary = text.trim().replace(/\s+/g, " ").slice(0, 320);
    if (!summary) return;
    try {
      await api.addMemory({ content: summary, scope: effectiveProjectId || "global" });
      await refreshMemories();
      toast.success(String(t.pinnedToMemory));
    } catch (e) {
      toast.error(e instanceof Error ? e.message : String(e));
    }
  }, [effectiveProjectId, refreshMemories, t.pinnedToMemory]);

  const handleOpenArtifact = useCallback((art: ArtifactItem) => {
    setActiveArtifact(art);
    setArtifactMode("snippet");
    setArtifactDrawerOpen(true);
  }, []);

  const handleOpenProjectFiles = useCallback((targetPath?: string) => {
    setArtifactMode("files");
    setFilesRefreshTick((n) => n + 1);
    if (targetPath) {
      setArtifactTargetPath(targetPath);
      setArtifactTargetNonce((n) => n + 1);
    } else {
      setArtifactTargetPath("");
    }
    setArtifactDrawerOpen(true);
  }, []);

  const handleSlashCommand = (cmd: string) => {
    if (cmd === "/compact") {
      if (isRunning || isCompacting || !sid || ephemeralChat) {
        toast.info(
          ru
            ? "Сжатие доступно для сохранённого диалога вне активной генерации"
            : "Compact is available for saved threads when idle",
        );
        return;
      }
      void handleCompact();
    } else if (cmd === "/memory") setTab("memory");
    else if (cmd === "/export") handleExportMarkdown();
    else if (cmd === "/clear") handleNewThread();
    else if (cmd === "/help") {
      toast.info(
        ru
          ? "Команды: /build <задача>, /plan <задача>, /compact, /orchestrate, /memory, /export, /clear, /help"
          : "Commands: /build <task>, /plan <task>, /compact, /orchestrate, /memory, /export, /clear, /help",
      );
    } else if (cmd === "/orchestrate") {
      if (user?.role !== "admin") {
        toast.error(ru ? "Оркестратором управляет администратор" : "Orchestrator routing requires admin role");
      } else if (!prefs.orchestratorModel) {
        setSettingsTab("providers");
        setSettingsOpen(true);
        toast.info(ru ? "Сначала подключите модель-оркестратор" : "Connect an orchestrator model first");
      } else {
        const next = !(prefs.agentMode === "orchestrator" || prefs.useOrchestrator);
        void api
          .setOrchestrator(prefs.orchestratorModel, next)
          .then((res) => {
            prefs.patchPrefs({
              useOrchestrator: res.enabled,
              agentMode: res.enabled ? "orchestrator" : prefs.agentMode === "orchestrator" ? "direct" : prefs.agentMode,
            });
          })
          .catch((e) => {
            toast.error(e instanceof Error ? e.message : String(e));
          });
      }
    }
  };

  if (!authChecked) {
    return (
      <div className="flex h-[100dvh] items-center justify-center bg-[var(--bg)] text-sm text-[var(--muted)]">
        {brand.brandName}…
      </div>
    );
  }

  if (!user) {
    return <LoginView onLogin={handleLogin} />;
  }

  const enabledMemoriesCount = memories.filter((m) => m.enabled).length;
  const onlineModelsCount = models.filter((m) => m.online).length;
  const selectedModelOnline = Boolean(models.find((m) => m.id === selectedModel)?.online);
  const activeAssistantMsg =
    messages.length > 0 && messages[messages.length - 1]?.role === "assistant"
      ? messages[messages.length - 1]
      : null;
  const telemetryModelId = prefs.agentMode === "orchestrator" && prefs.orchestratorModel
    ? prefs.orchestratorModel : selectedModel;
  const hudLiveTps = liveStream.active
    ? liveStream.tps
    : telemetrySnapshot?.models_metrics?.[telemetryModelId]?.decode_tok_s ||
      ((telemetrySnapshot?.engine?.model_id || telemetrySnapshot?.engine?.model) === telemetryModelId
        ? telemetrySnapshot?.engine?.last_request?.decode_tok_s || 0
        : 0);

  if (standaloneTelemetry) {
    return (
      <div className="h-[100dvh] w-full overflow-hidden bg-[var(--bg)] text-[var(--text)]">
        <TelemetryView
          lang={prefs.lang}
          snapshot={telemetrySnapshot}
          history={telemetryHistory}
          liveStream={liveStream}
          paused={telemetryPaused}
          onTogglePaused={() => setTelemetryPaused((v) => !v)}
          onRefreshNow={refreshTelemetry}
          standalone
          onBackToChat={() => {
            setStandaloneTelemetry(false);
            setTab("chat");
            if (typeof window !== "undefined") window.history.replaceState({}, "", "/");
          }}
          onOpenSettings={() => {
            setSettingsTab("general");
            setSettingsOpen(true);
          }}
        />
        {settingsOpen && (
          <SettingsDialog
            open={settingsOpen}
            initialTab={settingsTab}
            user={user}
            models={models}
            ephemeralChat={ephemeralChat}
            onToggleEphemeral={(val) => {
              if (val !== ephemeralChat) void handleToggleEphemeralChat(val);
            }}
            telemetrySnapshot={telemetrySnapshot}
            onOpenTelemetryPage={() => setTab("telemetry")}
            onDataChanged={async () => {
              runIdRef.current += 1;
              queuedPayloadRef.current = null;
              setQueuedFollowUp("");
              await cancelActiveRun();
              setIsRunning(false);
              setSid("");
              setMessages([]);
              await refreshSessions();
            }}
            onRefreshModels={async () => {
              await refreshModels();
            }}
            onClose={() => setSettingsOpen(false)}
          />
        )}
      </div>
    );
  }

  const renderSessionRow = (s: SessionSummary) => (
    <div
      key={s.id}
      className={`group flex h-8 items-center justify-between rounded-lg px-2 text-xs ${
        sid === s.id
          ? "bg-[var(--accent-soft)] font-medium text-[var(--text)]"
          : "text-[var(--text-2)] hover:bg-[var(--surface-2)]"
      }`}
    >
      {editingSid === s.id ? (
        <div className="flex w-full items-center gap-1">
          <input
            autoFocus
            aria-label={ru ? "Новое название диалога" : "New thread title"}
            value={editingTitle}
            onChange={(e) => setEditingTitle(e.target.value)}
            onKeyDown={(e) => {
              if (e.nativeEvent.isComposing || e.keyCode === 229) return;
              if (e.key === "Enter") void handleSaveRename(s.id);
              if (e.key === "Escape") setEditingSid("");
            }}
            className="w-full rounded border border-[var(--accent)] bg-[var(--surface)] px-1.5 py-0.5 text-xs focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          />
          <button
            type="button"
            aria-label="Save thread title"
            onClick={() => void handleSaveRename(s.id)}
            className="cursor-pointer text-[var(--ok)]"
          >
            <Check className="h-3.5 w-3.5" />
          </button>
        </div>
      ) : (
        <>
          <button
            type="button"
            onClick={() => void handleOpenSession(s)}
            className="min-w-0 flex-1 cursor-pointer truncate text-left"
            title={s.title}
          >
            {s.title}
          </button>
          <div
            className={`ml-1 items-center gap-0.5 ${
              sid === s.id ? "flex" : "flex lg:hidden lg:group-hover:flex lg:group-focus-within:flex"
            }`}
          >
            <button
              type="button"
              aria-label={ru ? "Переименовать диалог" : "Rename thread"}
              onClick={() => {
                setEditingSid(s.id);
                setEditingTitle(s.title);
              }}
              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--text)]"
            >
              <Pencil className="h-3 w-3" />
            </button>
            <button
              type="button"
              aria-label={ru ? "Удалить диалог" : "Delete thread"}
              onClick={() => void handleDeleteSession(s.id)}
              className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
            >
              <Trash2 className="h-3 w-3" />
            </button>
          </div>
        </>
      )}
    </div>
  );

  const sidebarContent = (
    <div className="flex h-full flex-col bg-[var(--surface)]">
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3.5 py-3">
        <div className="flex items-center gap-2">
          <BrandMark size="sm" />
          <span className="font-semibold tracking-tight text-[var(--text)]">{brand.brandName}</span>
        </div>
        <button
          type="button"
          onClick={() => setDrawerOpen(false)}
          aria-label={String(t.closeNav)}
          className="cursor-pointer rounded-lg p-1 text-[var(--muted)] hover:text-[var(--text)] lg:hidden"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <GlobalHoloSidebarCard
        activeMsg={activeAssistantMsg}
        isRunning={isRunning}
        lang={prefs.lang}
        tab={tab}
        pendingApprovalsCount={pendingApprovals.length}
        selectedModel={selectedModel}
        selectedModelOnline={selectedModelOnline}
        hudLiveTps={hudLiveTps}
        onOpenPanel={() => {
          setTab("chat");
          setDrawerOpen(false);
        }}
      />

      <div className="p-3">
        <button
          type="button"
          onClick={() => handleNewThread("")}
          className="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-2 text-xs font-medium text-[var(--on-accent)] shadow-sm transition-[background-color,transform] duration-150 hover:bg-[var(--accent-hover)] active:scale-[0.97]"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>{t.newChat}</span>
        </button>
      </div>

      {/* Main Navigation — NO standalone Projects tab (Gemini/Antigravity sidebar style) */}
      <nav className="space-y-0.5 px-2.5">
        {(
          [
            { id: "chat", label: t.navChat, icon: MessageSquare },
            { id: "create", label: t.navCreate, icon: ImageIcon, pill: "GPU 2" },
            { id: "memory", label: t.navMemory, icon: Brain, count: enabledMemoriesCount },
            { id: "models", label: t.navModels, icon: Cpu, count: onlineModelsCount },
            {
              id: "telemetry",
              label: ru ? "Мониторинг" : "Telemetry",
              icon: Activity,
              pill: hudLiveTps > 0 ? `${hudLiveTps.toFixed(0)} t/s` : undefined,
            },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
              aria-current={active ? "page" : undefined}
              onClick={() => {
                setTab(item.id);
                setDrawerOpen(false);
              }}
              className={`flex h-9 w-full cursor-pointer items-center justify-between rounded-xl px-2.5 text-xs font-medium transition-colors ${
                active
                  ? "bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "text-[var(--text-2)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className="h-4 w-4 shrink-0" />
                <span>{String(item.label)}</span>
              </span>
              {"pill" in item && item.pill ? (
                <span className="font-mono text-xs tabular-nums text-[var(--muted)]">{item.pill}</span>
              ) : "count" in item && item.count > 0 ? (
                <span className="font-mono text-xs tabular-nums text-[var(--muted)]">{item.count}</span>
              ) : null}
            </button>
          );
        })}
      </nav>

      {/* Collapsible Gemini/Antigravity Projects + Recent Threads */}
      <div className="mt-3 min-h-[140px] flex-1 overflow-y-auto border-t border-[var(--border)] px-2.5 py-2.5">
        {/* Projects Header + [📁+] Popover */}
        <div ref={projectMenuRef} className="relative mb-1.5 flex items-center justify-between px-1">
          <button
            type="button"
            aria-expanded={projectsOpen}
            onClick={() => setProjectsOpen((v) => !v)}
            className="flex cursor-pointer items-center gap-1 text-xs font-medium text-[var(--muted)] hover:text-[var(--text)]"
          >
            <span>{t.projectsTitle}</span>
            {projectsOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
          </button>

          <button
            type="button"
            title={String(t.createNewProjectTooltip)}
            aria-label={String(t.createNewProjectTooltip)}
            aria-expanded={projectMenuOpen}
            onClick={() => setProjectMenuOpen((v) => !v)}
            className="cursor-pointer rounded-lg p-1 text-[var(--muted)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
          >
            <FolderPlus className="h-4 w-4" />
          </button>

          {projectMenuOpen && (
            <div className="miyori-pop-down-right absolute right-0 top-7 z-30 w-44 rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-1 shadow-xl">
              <button
                type="button"
                onClick={() => {
                  setProjectMenuOpen(false);
                  setEditingProject(null);
                  setProjectModalKind("local");
                  setProjectModalOpen(true);
                }}
                className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--text)] hover:bg-[var(--surface-2)]"
              >
                <FolderPlus className="h-3.5 w-3.5 text-[var(--accent)]" />
                <span>{t.menuNewProject}</span>
              </button>
              {user.role === "admin" && (
                <button
                  type="button"
                  onClick={() => {
                    setProjectMenuOpen(false);
                    setEditingProject(null);
                    setProjectModalKind("remote");
                    setProjectModalOpen(true);
                  }}
                  className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-xs text-[var(--text)] hover:bg-[var(--surface-2)]"
                >
                  <Terminal className="h-3.5 w-3.5 text-[var(--accent)]" />
                  <span>{t.menuRemoteHost}</span>
                </button>
              )}
            </div>
          )}
        </div>

        {projectsOpen && (
          <div className="mb-3 space-y-1">
            {projects.length === 0 ? (
              <div className="px-2 py-1 text-[11px] text-[var(--muted)]">{t.noProjectsYet}</div>
            ) : (
              projects.map((p) => {
                const isSelected = prefs.activeProjectId === p.id;
                const isExpanded = expandedProjects[p.id] ?? isSelected;
                const pSessions = sessionsByProject.byProject.get(p.id) || [];
                return (
                  <div key={p.id} className="space-y-0.5">
                    <div
                      className={`group flex h-8 items-center justify-between rounded-lg px-1.5 text-xs ${
                        isSelected
                          ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                          : "text-[var(--text-2)] hover:bg-[var(--surface-2)]"
                      }`}
                    >
                      <button
                        type="button"
                        onClick={() => {
                          prefs.setPref("activeProjectId", isSelected ? "" : p.id);
                          setExpandedProjects((prev) => ({ ...prev, [p.id]: !isExpanded }));
                        }}
                        title={
                          p.workspace_path
                            ? `${p.kind === "remote" ? `SSH ${p.ssh_host}:` : ""}${p.workspace_path}`
                            : p.name
                        }
                        className="flex min-w-0 flex-1 cursor-pointer items-center gap-1.5 text-left"
                      >
                        {p.kind === "remote" ? (
                          <Cloud className="h-3.5 w-3.5 shrink-0" />
                        ) : (
                          <Folder className="h-3.5 w-3.5 shrink-0" />
                        )}
                        <span className="truncate">{p.name}</span>
                      </button>

                      <div className="ml-1 flex items-center gap-1 opacity-100 lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100">
                        <button
                          type="button"
                          aria-label={`${String(t.newChat)}: ${p.name}`}
                          title={String(t.newChat)}
                          onClick={() => handleNewThread(p.id)}
                          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--accent)]"
                        >
                          <Plus className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          aria-label={`${String(t.filesDrawerBtn)}: ${p.name}`}
                          title={String(t.filesDrawerBtn)}
                          onClick={() => {
                            prefs.setPref("activeProjectId", p.id);
                            setArtifactMode("files");
                            setArtifactTargetPath("");
                            setArtifactDrawerOpen(true);
                            setDrawerOpen(false);
                          }}
                          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--accent)]"
                        >
                          <FolderArchive className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          aria-label={ru ? `Настройки проекта ${p.name}` : `Edit project ${p.name}`}
                          title={ru ? "Настройки проекта" : "Edit project"}
                          onClick={() => {
                            setEditingProject(p);
                            setProjectModalKind(p.kind === "remote" ? "remote" : "local");
                            setProjectModalOpen(true);
                          }}
                          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--text)]"
                        >
                          <Settings2 className="h-3 w-3" />
                        </button>
                        <button
                          type="button"
                          aria-label={ru ? `Удалить проект ${p.name}` : `Delete project ${p.name}`}
                          title={ru ? "Удалить проект" : "Delete project"}
                          onClick={async () => {
                            if (typeof window !== "undefined" && !window.confirm(ru ? `Удалить проект «${p.name}»?` : `Delete project "${p.name}"?`)) {
                              return;
                            }
                            try {
                              await api.deleteProject(p.id);
                              if (prefs.activeProjectId === p.id) prefs.setPref("activeProjectId", "");
                              await refreshProjects();
                              await refreshSessions();
                            } catch (e) {
                              toast.error(e instanceof Error ? e.message : String(e));
                            }
                          }}
                          className="cursor-pointer p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                        >
                          <Trash2 className="h-3 w-3" />
                        </button>
                      </div>
                    </div>

                    {isExpanded && pSessions.length > 0 && (
                      <div className="ml-3.5 border-l border-[var(--border)] pl-2 space-y-0.5">
                        {pSessions.map(renderSessionRow)}
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}

        {/* Search & Recent Chats */}
        <div className="border-t border-[var(--border)] pt-2.5">
          <div className="mb-1.5 flex items-center justify-between px-1 text-xs font-medium text-[var(--muted)]">
            <span>{t.recentThreads}</span>
            <span className="font-mono tabular-nums">{sessionsByProject.recent.length}</span>
          </div>
          <div className="relative mb-2">
            <Search className="pointer-events-none absolute left-2 top-2 h-3 w-3 text-[var(--muted)]" />
            <input
              aria-label={String(t.searchChats)}
              value={chatSearch}
              onChange={(e) => setChatSearch(e.target.value)}
              placeholder={String(t.searchChats)}
              className="h-7 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] pl-7 pr-2 text-xs text-[var(--text)] placeholder:text-[var(--muted)] focus:border-[var(--accent)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
            />
          </div>
          <div className="space-y-0.5">
            {sessionsByProject.recent.map(renderSessionRow)}
            {sessionsByProject.recent.length === 0 && (
              <div className="px-2 py-2 text-xs text-[var(--muted)]">{t.noThreadsYet}</div>
            )}
          </div>
        </div>
      </div>

      {/* Docked Seppia-style Telemetry HUD (also shown on <lg even when desktop is floating) */}
      {prefs.telemetryHudEnabled && (
        <div className={prefs.telemetryHudMode === "docked" ? "" : "lg:hidden"}>
          <TelemetryHud
            lang={prefs.lang}
            mode="docked"
            collapsed={prefs.telemetryHudCollapsed}
            pos={prefs.telemetryHudPos}
            snapshot={telemetrySnapshot}
            history={telemetryHistory}
            liveStream={liveStream}
            selectedModel={selectedModel}
            models={models}
            promptTokens={promptTokens}
            platformContext={platformCtx}
            agentMode={prefs.agentMode}
            orchestratorModel={prefs.orchestratorModel}
            onToggleMode={() => prefs.patchPrefs({ telemetryHudMode: "floating", telemetryHudCollapsed: false })}
            onToggleCollapsed={() => prefs.setPref("telemetryHudCollapsed", !prefs.telemetryHudCollapsed)}
            onChangePos={(p) => prefs.setPref("telemetryHudPos", p)}
            onOpenFullPage={() => {
              setTab("telemetry");
              setDrawerOpen(false);
            }}
            onClose={() => prefs.setPref("telemetryHudEnabled", false)}
          />
        </div>
      )}

      {/* Account + Theme + Rudex Studio footer */}
      <div className="space-y-2 border-t border-[var(--border)] p-2.5">
        <div className="flex items-center justify-between rounded-lg bg-[var(--surface-2)] px-2.5 py-1.5 text-xs">
          <div className="flex min-w-0 items-center gap-1.5">
            <User className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
            <span className="truncate font-mono font-medium text-[var(--text)]">{user.username}</span>
          </div>
          <button
            type="button"
            onClick={() => void handleLogout()}
            className="inline-flex cursor-pointer items-center gap-1 text-[11px] text-[var(--muted)] hover:text-[var(--danger)]"
          >
            <LogOut className="h-3 w-3" />
            <span>{t.logoutBtn}</span>
          </button>
        </div>

        <div className="flex items-center justify-between gap-2">
          <button
            type="button"
            onClick={() => prefs.setPref("themePreset", isDarkDom ? "miyori-light" : "miyori-dark")}
            className="flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--text)]"
          >
            {mounted && isDarkDom ? (
              <>
                <Sun className="h-3.5 w-3.5" />
                <span>{t.lightMode}</span>
              </>
            ) : (
              <>
                <Moon className="h-3.5 w-3.5" />
                <span>{t.darkMode}</span>
              </>
            )}
          </button>

          <button
            type="button"
            onClick={() => {
              setSettingsTab("appearance");
              setSettingsOpen(true);
            }}
            className="flex flex-1 cursor-pointer items-center justify-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--text)]"
          >
            <SlidersHorizontal className="h-3.5 w-3.5" />
            <span>{t.customizeBtn}</span>
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="relative flex h-[100dvh] w-full overflow-hidden bg-transparent text-[var(--text)]">
      <a
        href="#main-content"
        className="sr-only focus:not-sr-only focus:fixed focus:left-3 focus:top-3 focus:z-[60] focus:rounded-lg focus:border focus:border-[var(--accent)] focus:bg-[var(--surface)] focus:px-3 focus:py-1.5 focus:text-xs focus:font-medium focus:text-[var(--text)] focus:shadow-lg"
      >
        {ru ? "Перейти к основному содержимому" : "Skip to main content"}
      </a>
      {/* Subtle Rudex atmosphere snow particles */}
      {prefs.atmosphereSnow &&
        SNOW_PARTICLES.map((p, idx) => (
          <span
            key={idx}
            aria-hidden="true"
            className="miyori-snowflake"
            style={{
              left: p.left,
              width: p.size,
              height: p.size,
              animationDuration: p.duration,
              animationDelay: p.delay,
            }}
          />
        ))}

      {/* Zen Floating Exit Pill */}
      {prefs.zenMode && (
        <button
          type="button"
          onClick={() => prefs.setPref("zenMode", false)}
          className="fixed right-3 top-3 z-50 cursor-pointer rounded-full border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1 text-xs font-medium text-[var(--accent)] shadow-lg"
        >
          {t.zenExitBtn}
        </button>
      )}

      {/* Desktop sidebar */}
      {!prefs.zenMode && (
        <aside className="hidden w-[272px] shrink-0 border-r border-[var(--border)] lg:block">
          {sidebarContent}
        </aside>
      )}

      {/* Mobile drawer */}
      {drawerOpen && !prefs.zenMode && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <button
            type="button"
            aria-label={String(t.closeNav)}
            onClick={() => setDrawerOpen(false)}
            className="fixed inset-0 bg-black/40"
          />
          <aside
            ref={mobileDrawerRef}
            role="dialog"
            aria-modal="true"
            aria-label={ru ? "Навигация" : "Navigation"}
            className="relative z-50 w-[280px] max-w-[85vw] border-r border-[var(--border)] bg-[var(--surface)] shadow-xl"
          >
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main workspace */}
      <div className="flex min-w-0 flex-1 flex-col">
        {!prefs.zenMode && (
          <header className="relative shrink-0 border-b border-[var(--border)] bg-[var(--surface)] pt-[env(safe-area-inset-top)]">
            <div className="flex h-12 items-center justify-between gap-2 px-2.5 sm:h-14 sm:px-5">
            <div className="flex min-w-0 items-center gap-2">
              <button
                type="button"
                onClick={() => setDrawerOpen(true)}
                aria-label={String(t.openMenu)}
                className="inline-flex h-9 w-9 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] lg:hidden"
              >
                <Menu className="h-4 w-4" />
              </button>
              <span className="truncate text-sm font-medium text-[var(--text)]">
                {tab === "chat"
                  ? ephemeralChat
                    ? ru
                      ? "Временный чат"
                      : "Temporary Chat"
                    : activeSession?.title || t.newThreadTitle
                  : tab === "create"
                    ? ru
                      ? "Медиа-студия (GPU 2)"
                      : "Create & Edit Media (GPU 2)"
                    : tab === "memory"
                      ? ru
                        ? "Память аккаунта"
                        : "Explicit Memory"
                      : tab === "telemetry"
                        ? ru
                          ? "Мониторинг сервера"
                          : "Live Telemetry"
                        : ru
                          ? "Модели, API и GPU"
                          : "Models & GPU Telemetry"}
              </span>
              {activeProject && (
                <button
                  type="button"
                  onClick={() => {
                    setArtifactMode("files");
                    setArtifactDrawerOpen(true);
                  }}
                  className="hidden cursor-pointer items-center gap-1 rounded-md border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2 py-0.5 text-xs font-medium text-[var(--accent)] sm:inline-flex"
                >
                  {activeProject.kind === "remote" ? <Cloud className="h-3 w-3" /> : <Folder className="h-3 w-3" />}
                  <span>{activeProject.name}</span>
                </button>
              )}
            </div>

            <div className="flex shrink-0 items-center gap-1 sm:gap-1.5">
              {tab === "chat" && effectiveMaxCtx > 0 && <div
                title={`${promptTokens.toLocaleString()} / ${effectiveMaxCtx.toLocaleString()} tok`}
                className="hidden items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 font-mono text-[11px] tabular-nums text-[var(--text-2)] sm:flex sm:text-xs"
              >
                <span>
                  {fmtK(promptTokens)} / {fmtK(effectiveMaxCtx)} ({ctxPct}%)
                </span>
                <span className="h-1.5 w-10 overflow-hidden rounded-full bg-[var(--border)]">
                  <span
                    className={`block h-full ${
                      ctxPct >= 85
                        ? "bg-[var(--danger)]"
                        : ctxPct >= 65
                          ? "bg-[var(--warn)]"
                          : "bg-[var(--ok)]"
                    }`}
                    style={{ width: `${ctxPct}%` }}
                  />
                </span>
              </div>}

              {/* Temporary / Incognito Chat Toggle (desktop/tablet; moved to overflow menu on phones) */}
              {tab === "chat" && (
                <button
                  type="button"
                  aria-pressed={ephemeralChat}
                  aria-label={ru ? "Временный чат (режим инкогнито)" : "Temporary chat (incognito)"}
                  onClick={() => void handleToggleEphemeralChat(!ephemeralChat)}
                  title={ru ? "Временный чат (не сохраняется в историю и память)" : "Temporary chat (incognito)"}
                  className={`hidden h-8 cursor-pointer items-center gap-1 rounded-lg border px-2 text-xs sm:inline-flex ${
                    ephemeralChat
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                  }`}
                >
                  <Ghost className="h-3.5 w-3.5" />
                  <span className="hidden xl:inline">{ru ? "Временный" : "Incognito"}</span>
                </button>
              )}

              {/* HUD quick toggle (desktop/tablet) */}
              <button
                type="button"
                aria-pressed={prefs.telemetryHudEnabled}
                aria-label={ru ? "Показать или скрыть виджет телеметрии сервера" : "Toggle server telemetry HUD"}
                onClick={() => prefs.setPref("telemetryHudEnabled", !prefs.telemetryHudEnabled)}
                title={ru ? "Показать / скрыть виджет телеметрии сервера" : "Toggle server telemetry HUD"}
                className={`hidden h-8 cursor-pointer items-center gap-1 rounded-lg border px-2 text-xs sm:inline-flex ${
                  prefs.telemetryHudEnabled
                    ? "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--accent)]"
                    : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                }`}
              >
                <Activity className="h-3.5 w-3.5" />
              </button>

              {/* Settings gear button (desktop/tablet; moved to overflow menu on phones) */}
              <button
                type="button"
                aria-label={ru ? "Настройки" : "Settings"}
                onClick={() => {
                  setSettingsTab("general");
                  setSettingsOpen(true);
                }}
                title={ru ? `Настройки ${brand.brandName} и Студия Rudex` : `${brand.brandName} Settings & Rudex Studio`}
                className="hidden h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--text)] sm:inline-flex"
              >
                <Settings2 className="h-3.5 w-3.5" />
              </button>

              {/* Desktop quick controls */}
              <button
                type="button"
                onClick={() => prefs.setPref("lang", prefs.lang === "ru" ? "en" : "ru")}
                title="RU / EN (Ctrl+Alt+L)"
                className="hidden h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 font-mono text-xs text-[var(--text-2)] hover:border-[var(--accent)] sm:inline-flex"
              >
                <Globe className="h-3.5 w-3.5" />
                <span>{prefs.lang.toUpperCase()}</span>
              </button>

              {tab === "chat" && (
                <>
                  <button
                    type="button"
                    aria-label={String(t.filesDrawerBtn)}
                    onClick={() => {
                      setArtifactMode("files");
                      setArtifactDrawerOpen((v) => !v);
                    }}
                    title={String(t.filesDrawerBtn)}
                    className={`hidden h-8 cursor-pointer items-center gap-1 rounded-lg border px-2 text-xs sm:inline-flex ${
                      artifactDrawerOpen
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                    }`}
                  >
                    <FolderArchive className="h-3.5 w-3.5" />
                    <span className="hidden md:inline">{ru ? "Файлы" : "Files"}</span>
                  </button>

                  <button
                    type="button"
                    aria-label={String(t.exportMdBtn)}
                    onClick={handleExportMarkdown}
                    disabled={messages.length === 0}
                    title={String(t.exportMdBtn)}
                    className="hidden h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-2)] hover:border-[var(--accent)] disabled:opacity-40 sm:inline-flex"
                  >
                    <Download className="h-3.5 w-3.5" />
                  </button>

                  <button
                    type="button"
                    aria-label={String(isCompacting ? t.compactingBtn : t.compactBtn)}
                    title={String(isCompacting ? t.compactingBtn : t.compactBtn)}
                    onClick={() => void handleCompact()}
                    disabled={isCompacting || isRunning || !sid || ephemeralChat}
                    className="hidden h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)] disabled:opacity-45 sm:inline-flex"
                  >
                    <Minimize2 className="h-3.5 w-3.5" />
                    <span className="hidden md:inline">{isCompacting ? t.compactingBtn : t.compactBtn}</span>
                  </button>

                  <button
                    type="button"
                    aria-label={String(t.zenEnterBtn)}
                    onClick={() => prefs.setPref("zenMode", true)}
                    title={String(t.zenEnterBtn)}
                    className="hidden h-8 cursor-pointer items-center rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-2)] hover:border-[var(--accent)] md:inline-flex"
                  >
                    <EyeOff className="h-3.5 w-3.5" />
                  </button>
                </>
              )}

              {/* Mobile quick New Chat + overflow menu */}
              <button
                type="button"
                aria-label={String(t.newChat)}
                onClick={() => handleNewThread("")}
                className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] sm:hidden"
              >
                <Plus className="h-4 w-4" />
              </button>
              <button
                type="button"
                aria-label={ru ? "Меню действий" : "Actions"}
                onClick={() => setMobileHeaderMenuOpen((v) => !v)}
                className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] sm:hidden"
              >
                <MoreHorizontal className="h-4 w-4" />
              </button>
            </div>
            </div>

            {mobileHeaderMenuOpen && (
              <>
                <button
                  type="button"
                  aria-label={ru ? "Закрыть меню" : "Close menu"}
                  onClick={() => setMobileHeaderMenuOpen(false)}
                  className="fixed inset-0 z-30 sm:hidden"
                />
                <div className="miyori-pop-down-right absolute right-2.5 top-[calc(100%-2px)] z-40 w-60 rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-1.5 text-xs shadow-xl sm:hidden">
                  {tab === "chat" && effectiveMaxCtx > 0 && <div className="mb-1 flex items-center justify-between rounded-lg bg-[var(--surface-2)] px-2.5 py-1.5 font-mono text-[11px] tabular-nums text-[var(--text-2)]">
                    <span>{ru ? "Контекст" : "Context"}</span>
                    <span>
                      {fmtK(promptTokens)} / {fmtK(effectiveMaxCtx)} ({ctxPct}%)
                    </span>
                  </div>}
                  {tab === "chat" && (
                    <button
                      type="button"
                      onClick={() => {
                        setMobileHeaderMenuOpen(false);
                        void handleToggleEphemeralChat(!ephemeralChat);
                      }}
                      className={`flex w-full cursor-pointer items-center justify-between rounded-lg px-2.5 py-2 text-left hover:bg-[var(--surface-2)] ${
                        ephemeralChat ? "bg-[var(--accent-soft)] text-[var(--accent)]" : "text-[var(--text)]"
                      }`}
                    >
                      <span className="flex items-center gap-2">
                        <Ghost className="h-3.5 w-3.5 text-[var(--accent)]" />
                        <span>{ru ? "Временный чат" : "Temporary chat"}</span>
                      </span>
                      <span className="font-mono text-[10px]">{ephemeralChat ? "ON" : "OFF"}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setMobileHeaderMenuOpen(false);
                      setSettingsTab("general");
                      setSettingsOpen(true);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)]"
                  >
                    <Settings2 className="h-3.5 w-3.5 text-[var(--accent)]" />
                    <span>{ru ? "Настройки" : "Settings"}</span>
                  </button>
                  {tab === "chat" && (
                    <>
                      <button
                        type="button"
                        onClick={() => {
                          setMobileHeaderMenuOpen(false);
                          setArtifactMode("files");
                          setArtifactDrawerOpen((v) => !v);
                        }}
                        className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)]"
                      >
                        <FolderArchive className="h-3.5 w-3.5 text-[var(--accent)]" />
                        <span>{t.filesDrawerBtn}</span>
                      </button>
                      <button
                        type="button"
                        disabled={isCompacting || isRunning || !sid || ephemeralChat}
                        onClick={() => {
                          setMobileHeaderMenuOpen(false);
                          void handleCompact();
                        }}
                        className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)] disabled:opacity-45"
                      >
                        <Minimize2 className="h-3.5 w-3.5" />
                        <span>{t.compactBtn}</span>
                      </button>
                      <button
                        type="button"
                        disabled={messages.length === 0}
                        onClick={() => {
                          setMobileHeaderMenuOpen(false);
                          handleExportMarkdown();
                        }}
                        className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)] disabled:opacity-45"
                      >
                        <Download className="h-3.5 w-3.5" />
                        <span>{t.exportMdBtn}</span>
                      </button>
                    </>
                  )}
                  <button
                    type="button"
                    onClick={() => {
                      setMobileHeaderMenuOpen(false);
                      prefs.setPref("telemetryHudEnabled", !prefs.telemetryHudEnabled);
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)]"
                  >
                    <Activity className="h-3.5 w-3.5 text-[var(--accent)]" />
                    <span>
                      {prefs.telemetryHudEnabled
                        ? ru
                          ? "Скрыть HUD телеметрии"
                          : "Hide Telemetry HUD"
                        : ru
                          ? "Показать HUD телеметрии"
                          : "Show Telemetry HUD"}
                    </span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMobileHeaderMenuOpen(false);
                      setTab("telemetry");
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)]"
                  >
                    <Activity className="h-3.5 w-3.5 text-[var(--accent)]" />
                    <span>{ru ? "Мониторинг сервера" : "Server Telemetry"}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => {
                      setMobileHeaderMenuOpen(false);
                      prefs.setPref("lang", prefs.lang === "ru" ? "en" : "ru");
                    }}
                    className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-[var(--text)] hover:bg-[var(--surface-2)]"
                  >
                    <Globe className="h-3.5 w-3.5" />
                    <span>{ru ? "Язык: Русский / EN" : "Language: EN / RU"}</span>
                  </button>
                </div>
              </>
            )}
          </header>
        )}

        {workspaceError && (
          <div
            role="status"
            className="flex flex-wrap items-center justify-between gap-2 border-b border-[var(--warn)]/35 bg-[var(--surface-2)] px-3 py-1.5 text-xs text-[var(--text)]"
          >
            <span className="inline-flex min-w-0 items-center gap-1.5">
              <AlertTriangle className="h-3.5 w-3.5 shrink-0 text-[var(--warn)]" />
              <span className="truncate">{workspaceError}</span>
            </span>
            <button
              type="button"
              onClick={() => void loadWorkspaceData()}
              className="inline-flex shrink-0 cursor-pointer items-center gap-1 rounded-md border border-[var(--border-strong)] bg-[var(--surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
            >
              <RefreshCw className="h-3 w-3" />
              <span>{ru ? "Повторить" : "Retry"}</span>
            </button>
          </div>
        )}

        <main id="main-content" tabIndex={-1} className="flex min-h-0 flex-1 overflow-hidden focus:outline-none">
          <div className="min-w-0 flex-1 overflow-hidden">
            {tab === "chat" && (
              <ChatView
                catalogUrl={user?.eis_catalog}
                sessionKey={sid || `proj:${effectiveProjectId || "root"}`}
                lang={prefs.lang}
                messages={messages}
                isRunning={isRunning}
                isCompacting={isCompacting}
                models={models}
                selectedModel={selectedModel}
                onSelectModel={setSelectedModel}
                isAdmin={user?.role === "admin"}
                switchingModelId={switchingModelId}
                onSwitchLocalModel={handleSwitchLocalModel}
                thinking={prefs.thinking}
                onToggleThinking={() => prefs.setPref("thinking", !prefs.thinking)}
                effort={prefs.effort}
                onChangeEffort={(lv: EffortLevel) => prefs.setPref("effort", lv)}
                onContinueStepLimit={handleContinueStepLimit}
                useOrchestrator={prefs.useOrchestrator}
                orchestratorModel={prefs.orchestratorModel}
                agentMode={prefs.agentMode}
                onChangeAgentMode={(m) => {
                  prefs.patchPrefs({
                    agentMode: m,
                    useOrchestrator: m === "orchestrator",
                  });
                  if (user?.role === "admin" && prefs.orchestratorModel) {
                    void api.setOrchestrator(prefs.orchestratorModel, m === "orchestrator").catch((err) => {
                      toast.error(err instanceof Error ? err.message : (ru ? "Ошибка сохранения оркестратора" : "Failed to save orchestrator"));
                    });
                  }
                }}
                onChangeOrchestratorModel={(m) => {
                  prefs.setPref("orchestratorModel", m);
                  if (user?.role === "admin") {
                    void api.setOrchestrator(m, Boolean(m) && prefs.agentMode === "orchestrator").catch((err) => {
                      toast.error(err instanceof Error ? err.message : (ru ? "Ошибка сохранения оркестратора" : "Failed to save orchestrator"));
                    });
                  }
                }}
                workerModel={prefs.workerModel}
                onChangeWorkerModel={(m) => prefs.setPref("workerModel", m)}
                reviewModel={prefs.reviewModel}
                onChangeReviewModel={(m) => {
                  prefs.setPref("reviewModel", m);
                  if (user?.role === "admin") {
                    void api.setReviewModel(m).catch((err) => {
                      toast.error(err instanceof Error ? err.message : (ru ? "Ошибка сохранения ревьюера" : "Failed to save reviewer"));
                    });
                  }
                }}
                autoReviewTrigger={prefs.autoReviewTrigger}
                onChangeAutoReviewTrigger={(tr) => prefs.setPref("autoReviewTrigger", tr)}
                autoReviewMaxRounds={prefs.autoReviewMaxRounds}
                onChangeAutoReviewMaxRounds={(r) => prefs.setPref("autoReviewMaxRounds", r)}
                onOpenProvidersSettings={() => {
                  setSettingsTab("providers");
                  setSettingsOpen(true);
                }}
                activeProject={activeProject}
                chatWidth={prefs.chatWidth}
                sendKey={prefs.sendKey}
                autoScroll={prefs.autoScroll}
                autoExpandThinking={prefs.autoExpandThinking}
                permissionMode={prefs.permissionMode}
                ephemeralChat={ephemeralChat}
                sttAutoSend={prefs.sttAutoSend}
                ttsEnabled={prefs.ttsEnabled}
                ttsRate={prefs.ttsRate}
                ttsVoice={prefs.ttsVoice}
                onOpenPermissionSettings={() => {
                  setSettingsTab("tools");
                  setSettingsOpen(true);
                }}
                promptHistory={prefs.promptHistory}
                queuedFollowUp={queuedFollowUp}
                onQueueFollowUp={queueFollowUp}
                onSendNow={(txt) => void handleSendNow(txt)}
                onSendMessage={handleSendMessage}
                onCancelRun={() => void cancelActiveRun()}
                onRegenerate={handleRegenerate}
                onPinMemory={handlePinMemory}
                onOpenArtifact={handleOpenArtifact}
                onOpenProjectFiles={handleOpenProjectFiles}
                onSlashCommand={handleSlashCommand}
              />
            )}

            {tab === "create" && (
              <CreateStudioView
                mediaItems={mediaItems}
                onRefreshMedia={async () => {
                  await refreshMedia();
                }}
                onSendPromptToChat={(p) => {
                  setTab("chat");
                  if (isRunning || isCompacting) {
                    queueFollowUp(p);
                    toast.info(ru ? "Запрос добавлен в очередь на следующий ход" : "Queued for next turn");
                  } else {
                    void handleSendMessage(p, []);
                  }
                }}
              />
            )}

            {tab === "memory" && (
              <MemoryView
                memories={memories}
                projects={projects}
                onRefresh={async () => {
                  await refreshMemories();
                }}
              />
            )}

            {tab === "models" && (
              <ModelsView
                models={models}
                gpus={gpus}
                isAdmin={user.role === "admin"}
                onRefresh={async () => {
                  await refreshModels();
                }}
                onOpenApiSettings={() => {
                  setSettingsTab("providers");
                  setSettingsOpen(true);
                }}
                onOpenTelemetry={() => setTab("telemetry")}
              />
            )}

            {tab === "telemetry" && (
              <TelemetryView
                lang={prefs.lang}
                snapshot={telemetrySnapshot}
                history={telemetryHistory}
                liveStream={liveStream}
                paused={telemetryPaused}
                onTogglePaused={() => setTelemetryPaused((v) => !v)}
                onRefreshNow={refreshTelemetry}
                onOpenSettings={() => {
                  setSettingsTab("general");
                  setSettingsOpen(true);
                }}
              />
            )}
          </div>

          {tab === "chat" && artifactDrawerOpen && (
            <ArtifactDrawer
              open={artifactDrawerOpen}
              lang={prefs.lang}
              mode={artifactMode}
              onModeChange={setArtifactMode}
              artifact={activeArtifact}
              project={activeProject}
              refreshSignal={filesRefreshTick}
              targetPath={artifactTargetPath}
              targetPathNonce={artifactTargetNonce}
              onClose={() => {
                setArtifactDrawerOpen(false);
                setArtifactTargetPath("");
              }}
            />
          )}
        </main>
      </div>

      {/* Floating Draggable Seppia Telemetry HUD (desktop only; on <lg stays docked inside drawer) */}
      {prefs.telemetryHudEnabled && prefs.telemetryHudMode === "floating" && !prefs.zenMode && (
        <div className="hidden lg:block">
          <TelemetryHud
            lang={prefs.lang}
            mode="floating"
            collapsed={prefs.telemetryHudCollapsed}
            pos={prefs.telemetryHudPos}
            snapshot={telemetrySnapshot}
            history={telemetryHistory}
            liveStream={liveStream}
            selectedModel={selectedModel}
            models={models}
            promptTokens={promptTokens}
          platformContext={platformCtx}
            agentMode={prefs.agentMode}
            orchestratorModel={prefs.orchestratorModel}
            onToggleMode={() => prefs.setPref("telemetryHudMode", "docked")}
            onToggleCollapsed={() => prefs.setPref("telemetryHudCollapsed", !prefs.telemetryHudCollapsed)}
            onChangePos={(p) => prefs.setPref("telemetryHudPos", p)}
            onOpenFullPage={() => setTab("telemetry")}
            onClose={() => prefs.setPref("telemetryHudEnabled", false)}
          />
        </div>
      )}

      {settingsOpen && (
        <SettingsDialog
          open={settingsOpen}
          initialTab={settingsTab}
          user={user}
          models={models}
          ephemeralChat={ephemeralChat}
          onToggleEphemeral={(val) => {
            if (val !== ephemeralChat) void handleToggleEphemeralChat(val);
          }}
          telemetrySnapshot={telemetrySnapshot}
          onOpenTelemetryPage={() => setTab("telemetry")}
          onDataChanged={async () => {
            runIdRef.current += 1;
            queuedPayloadRef.current = null;
            setQueuedFollowUp("");
            await cancelActiveRun();
            setIsRunning(false);
            setSid("");
            setMessages([]);
            await refreshSessions();
          }}
          onRefreshModels={async () => {
            await refreshModels();
          }}
          onClose={() => setSettingsOpen(false)}
        />
      )}

      {projectModalOpen && (
        <ProjectCreateModal
          open={projectModalOpen}
          lang={prefs.lang}
          userRole={user.role}
          initialKind={projectModalKind}
          editingProject={editingProject}
          onClose={() => setProjectModalOpen(false)}
          onSaved={(proj) => {
            void refreshProjects();
            prefs.setPref("activeProjectId", proj.id);
            setExpandedProjects((prev) => ({ ...prev, [proj.id]: true }));
          }}
        />
      )}

      <ApprovalDialog
        approvals={pendingApprovals}
        lang={prefs.lang}
        onResolved={(aid) => setPendingApprovals((prev) => prev.filter((item) => item.id !== aid))}
        onCancelTurn={() => {
          setPendingApprovals([]);
          void cancelActiveRun();
        }}
      />
    </div>
  );
}
