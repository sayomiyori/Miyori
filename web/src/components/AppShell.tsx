"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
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
  Loader2,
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
import { api } from "@/lib/api";
import { dict } from "@/lib/i18n";
import { applyRudexDomTheme } from "@/lib/rudex-themes";
import { useFocusTrap } from "@/lib/use-focus-trap";
import type {
  ArtifactItem,
  AuthUser,
  ChatAttachment,
  GpuInfo,
  MediaItem,
  MemoryItem,
  ModelCard,
  PendingApproval,
  ProjectItem,
  SessionSummary,
  TelemetrySample,
  UiChatMessage,
} from "@/lib/types";
import { extractSyncablePrefs, usePrefsStore } from "@/store/prefs";
import { useRuntimeStore } from "@/store/runtime";
import { useChatStream } from "@/hooks/useChatStream";
import { BrandMark, useBrand } from "./BrandProvider";
import { ChatView } from "./ChatView";
import { DEFAULT_CONTEXT_TOKENS, workingContextTokens } from "@/lib/model-context";
import { GlobalHoloSidebarCard } from "./GlobalHoloCompanion";
import type { StudioTab } from "./SettingsDialog";

const ApprovalDialog = dynamic(() => import("./ApprovalDialog").then((m) => m.ApprovalDialog), { ssr: false });
const LoginView = dynamic(() => import("./LoginView").then((m) => m.LoginView), { ssr: false });
const TelemetryHud = dynamic(() => import("./TelemetryHud").then((m) => m.TelemetryHud), { ssr: false });
const ArtifactDrawer = dynamic(() => import("./ArtifactDrawer").then((m) => m.ArtifactDrawer), { ssr: false });
const CreateStudioView = dynamic(() => import("./CreateStudioView").then((m) => m.CreateStudioView), { ssr: false });
const MemoryView = dynamic(() => import("./MemoryView").then((m) => m.MemoryView), { ssr: false });
const ModelsView = dynamic(() => import("./ModelsView").then((m) => m.ModelsView), { ssr: false });
const ProjectCreateModal = dynamic(() => import("./ProjectCreateModal").then((m) => m.ProjectCreateModal), { ssr: false });
const SettingsDialog = dynamic(() => import("./SettingsDialog").then((m) => m.SettingsDialog), { ssr: false });
const TelemetryView = dynamic(() => import("./TelemetryView").then((m) => m.TelemetryView), { ssr: false });

const LiveTpsPill = React.memo(function LiveTpsPill({ modelId }: { modelId: string }) {
  const tps = useRuntimeStore((s) => {
    if (s.liveStream.active) return s.liveStream.tps;
    const snap = s.telemetrySnapshot;
    if (!snap || !modelId) return 0;
    const perModel = snap.models_metrics?.[modelId]?.decode_tok_s;
    if (perModel) return perModel;
    const engModel = snap.engine?.model_id || snap.engine?.model;
    return engModel === modelId ? snap.engine?.last_request?.decode_tok_s || 0 : 0;
  });
  if (tps <= 0) return null;
  return <span className="font-mono text-xs tabular-nums text-[var(--muted)]">{tps.toFixed(0)} t/s</span>;
});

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
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      themePreset: s.themePreset,
      customBg: s.customBg,
      customSurface: s.customSurface,
      customText: s.customText,
      customAccent: s.customAccent,
      uiStyle: s.uiStyle,
      cornerRadius: s.cornerRadius,
      bgGradient: s.bgGradient,
      wallpaperUrl: s.wallpaperUrl,
      glassBlur: s.glassBlur,
      surfaceOpacity: s.surfaceOpacity,
      atmosphereSnow: s.atmosphereSnow,
      zenMode: s.zenMode,
      uiFont: s.uiFont,
      chatFont: s.chatFont,
      codeFont: s.codeFont,
      fontSize: s.fontSize,
      telemetryHudEnabled: s.telemetryHudEnabled,
      telemetryHudMode: s.telemetryHudMode,
      telemetryHudCollapsed: s.telemetryHudCollapsed,
      telemetryHudPos: s.telemetryHudPos,
      activeProjectId: s.activeProjectId,
      useOrchestrator: s.useOrchestrator,
      orchestratorModel: s.orchestratorModel,
      agentMode: s.agentMode,
      soundOnDone: s.soundOnDone,
      setPref: s.setPref,
      patchPrefs: s.patchPrefs,
    })),
  );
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

  // Subscribe only to primitive runtime flags so AppShell does not re-render per token or poll tick.
  const telemetryPaused = useRuntimeStore((s) => s.telemetryPaused);
  const liveModelId = useRuntimeStore((s) => (s.liveStream.active && s.liveStream.modelId ? s.liveStream.modelId : ""));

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
  const [loadingSession, setLoadingSession] = useState<SessionSummary | null>(null);
  const [sessionLoadError, setSessionLoadError] = useState<{ session: SessionSummary; message: string } | null>(null);
  const [isRunning, setIsRunning] = useState(false);
  const [bgTurnId, setBgTurnId] = useState<string>("");
  const [compactingSids, setCompactingSids] = useState<string[]>([]);
  const isCompacting = Boolean(sid && compactingSids.includes(sid));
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
  const prefsSyncTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const syncChannelRef = useRef<BroadcastChannel | null>(null);
  const runIdRef = useRef(0);
  const hydratedRef = useRef(false);
  const memoriesLoadedRef = useRef(false);
  const memoriesInFlightRef = useRef(false);
  const mediaLoadedRef = useRef(false);
  const mediaInFlightRef = useRef(false);
  const tabRef = useRef<NavTab>(tab);
  tabRef.current = tab;
  const projectMenuRef = useRef<HTMLDivElement>(null);
  const mobileDrawerRef = useRef<HTMLElement>(null);
  const restoredSidRef = useRef(false);

  useFocusTrap(mobileDrawerRef, drawerOpen && !prefs.zenMode && !settingsOpen && !projectModalOpen && pendingApprovals.length === 0);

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
      const rt = useRuntimeStore.getState();
      rt.setTelemetrySnapshot(snap);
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
      rt.pushTelemetrySample(sample);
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
    const [modelsOk, projectsOk, sessionsOk] = await Promise.all([
      refreshModels(),
      refreshProjects(),
      refreshSessions(),
    ]);
    if (!modelsOk || !sessionsOk) {
      setWorkspaceError(
        ru
          ? "Нет связи с сервером — часть данных (модели или чаты) не загрузилась."
          : "Cannot reach server — some workspace data failed to load.",
      );
    } else if (!projectsOk) {
      setWorkspaceError(
        ru
          ? "Часть разделов (проекты) временно недоступна."
          : "Some workspace sections (projects) are temporarily unavailable.",
      );
    } else {
      setWorkspaceError("");
    }
    if (tabRef.current === "memory" && !memoriesLoadedRef.current && !memoriesInFlightRef.current) {
      memoriesInFlightRef.current = true;
      void refreshMemories().then((ok) => {
        memoriesInFlightRef.current = false;
        if (ok) memoriesLoadedRef.current = true;
      });
    } else if (tabRef.current === "create" && !mediaLoadedRef.current && !mediaInFlightRef.current) {
      mediaInFlightRef.current = true;
      void refreshMedia().then((ok) => {
        mediaInFlightRef.current = false;
        if (ok) mediaLoadedRef.current = true;
      });
    }
  }, [refreshModels, refreshProjects, refreshSessions, refreshMemories, refreshMedia, ru]);

  // Lazy-load Memory and Create Media tabs only when the user actually navigates to them
  useEffect(() => {
    if (!user) return;
    if (tab === "memory" && !memoriesLoadedRef.current && !memoriesInFlightRef.current) {
      memoriesInFlightRef.current = true;
      void refreshMemories().then((ok) => {
        memoriesInFlightRef.current = false;
        if (ok) memoriesLoadedRef.current = true;
      });
    } else if (tab === "create" && !mediaLoadedRef.current && !mediaInFlightRef.current) {
      mediaInFlightRef.current = true;
      void refreshMedia().then((ok) => {
        mediaInFlightRef.current = false;
        if (ok) mediaLoadedRef.current = true;
      });
    }
  }, [user, tab, refreshMemories, refreshMedia]);

  // Dismiss transient menus & mobile drawer on Escape / outside click
  useEffect(() => {
    if (!projectMenuOpen && !mobileHeaderMenuOpen && !drawerOpen) return;
    const onDown = (e: MouseEvent) => {
      if (projectMenuOpen && projectMenuRef.current && !projectMenuRef.current.contains(e.target as Node)) {
        setProjectMenuOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.defaultPrevented || settingsOpen || projectModalOpen || pendingApprovals.length > 0) return;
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
  }, [projectMenuOpen, mobileHeaderMenuOpen, drawerOpen, settingsOpen, projectModalOpen, pendingApprovals.length]);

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

  // Cross-device account preference sync via Zustand store subscription (zero render-body JSON.stringify)
  useEffect(() => {
    if (!user) return;
    const unsubscribe = usePrefsStore.subscribe((state) => {
      if (!hydratedRef.current) return;
      const nextKey = JSON.stringify(extractSyncablePrefs(state));
      if (nextKey === lastSyncedPrefsRef.current) return;
      if (prefsSyncTimerRef.current) clearTimeout(prefsSyncTimerRef.current);
      prefsSyncTimerRef.current = setTimeout(() => {
        prefsSyncTimerRef.current = null;
        if (!hydratedRef.current || nextKey === lastSyncedPrefsRef.current) return;
        const prevKey = lastSyncedPrefsRef.current;
        lastSyncedPrefsRef.current = nextKey;
        void api.saveUserPrefs(JSON.parse(nextKey)).catch(() => {
          if (lastSyncedPrefsRef.current === nextKey) {
            lastSyncedPrefsRef.current = prevKey;
          }
        });
      }, 900);
    });
    return () => {
      unsubscribe();
      if (prefsSyncTimerRef.current) {
        clearTimeout(prefsSyncTimerRef.current);
        prefsSyncTimerRef.current = null;
      }
    };
  }, [user]);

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
        const [res, ap] = await Promise.all([
          api.getMessages(currentSid),
          api.listApprovals(currentSid).catch(() => ({ approvals: null as PendingApproval[] | null })),
        ]);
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
          if (Array.isArray(ap.approvals)) {
            setPendingApprovals(ap.approvals);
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
    memoriesLoadedRef.current = false;
    mediaLoadedRef.current = false;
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
    hydratedRef.current = false;
    if (prefsSyncTimerRef.current) {
      clearTimeout(prefsSyncTimerRef.current);
      prefsSyncTimerRef.current = null;
    }
    runIdRef.current += 1;
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    await cancelActiveRun();
    useRuntimeStore.getState().resetRuntime();
    setIsRunning(false);
    try {
      await api.logout();
    } catch {
      // ignore
    }
    memoriesLoadedRef.current = false;
    memoriesInFlightRef.current = false;
    mediaLoadedRef.current = false;
    mediaInFlightRef.current = false;
    setUser(null);
    setSid("");
    setMessages([]);
    setLoadingSession(null);
    setSessionLoadError(null);
    setCompactingSids([]);
    setSessions([]);
    setProjects([]);
    setMemories([]);
    setMediaItems([]);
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

  const ctxModelId =
    liveModelId ||
    (prefs.agentMode === "orchestrator" && prefs.orchestratorModel ? prefs.orchestratorModel : selectedModel);
  const telemetryModelCtxMax = useRuntimeStore((s) => s.telemetrySnapshot?.models_metrics?.[ctxModelId]?.context_max);

  const effectiveMaxCtx = useMemo(() => {
    return workingContextTokens(
      models.find((x) => x.id === ctxModelId),
      telemetryModelCtxMax,
      platformCtx,
    );
  }, [models, ctxModelId, telemetryModelCtxMax, platformCtx]);

  const {
    detachActiveStream,
    cancelActiveRun,
    queueFollowUp,
    handleSendNow,
    handleSendMessage,
    handleRegenerate,
    handleContinueStepLimit,
  } = useChatStream({
    sid,
    setSid,
    ephemeralChat,
    selectedModel,
    models,
    effectiveProjectId,
    messages,
    setMessages,
    messagesRef,
    isRunning,
    setIsRunning,
    isCompacting,
    setBgTurnId,
    setPromptTokens,
    queuedFollowUp,
    setQueuedFollowUp,
    queuedPayloadRef,
    setPendingApprovals,
    setFilesRefreshTick,
    abortRef,
    activeTurnIdRef,
    runIdRef,
    ru,
    mapStoredMessages,
    applyBackgroundStatus,
    refreshSessions,
    refreshMemories,
    refreshTelemetry,
    broadcastSync,
    playDoneChime,
  });

  const ctxPct = useMemo(
    () => Math.min(100, Math.round((promptTokens / Math.max(effectiveMaxCtx, 1)) * 100)),
    [promptTokens, effectiveMaxCtx],
  );

  const handleNewThread = (forProjectId?: string) => {
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    detachActiveStream();
    setIsRunning(false);
    setLoadingSession(null);
    setSessionLoadError(null);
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
    queuedPayloadRef.current = null;
    setQueuedFollowUp("");
    const openRun = detachActiveStream();
    setIsRunning(false);
    setTab("chat");
    setDrawerOpen(false);
    setSid(session.id);
    setMessages([]);
    setPromptTokens(0);
    setPendingApprovals([]);
    setSessionLoadError(null);
    setLoadingSession(session);
    if (session.model) setSelectedModel(session.model);
    if (session.project_id) {
      prefs.setPref("activeProjectId", session.project_id);
      setExpandedProjects((prev) => ({ ...prev, [session.project_id]: true }));
    }
    try {
      const [res, apr] = await Promise.all([
        api.getMessages(session.id),
        api.listApprovals(session.id).catch(() => ({ approvals: null as PendingApproval[] | null })),
      ]);
      if (runIdRef.current !== openRun) return;
      setLoadingSession(null);
      setSessionLoadError(null);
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
      if (Array.isArray(apr.approvals)) {
        setPendingApprovals(apr.approvals);
      }
    } catch (err) {
      if (runIdRef.current === openRun) {
        const msg = err instanceof Error ? err.message : ru ? "Не удалось загрузить диалог" : "Failed to load session";
        setLoadingSession(null);
        setSessionLoadError({ session, message: msg });
        toast.error(msg);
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
      setLoadingSession(null);
      setSessionLoadError(null);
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
      toast.error(err instanceof Error ? err.message : ru ? "Не удалось удалить диалог" : "Delete failed");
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
      toast.error(err instanceof Error ? err.message : ru ? "Не удалось переименовать диалог" : "Rename failed");
    }
  };

  const handleCompact = async () => {
    if (!sid) {
      toast.info(ru ? "Сначала откройте или начните диалог." : "Open or start a thread before compacting.");
      return;
    }
    if (isRunning || compactingSids.includes(sid)) return;
    const targetSid = sid;
    setCompactingSids((prev) => (prev.includes(targetSid) ? prev : [...prev, targetSid]));
    try {
      const res = await api.compactSession(targetSid, selectedModel);
      if (sidRef.current !== targetSid) return;
      if (!res.compacted) {
        toast.info(ru ? "Диалог ещё короткий — сжимать нечего." : "Thread is still short; nothing to compact yet.");
      } else {
        const refreshed = await api.getMessages(targetSid);
        if (sidRef.current !== targetSid) return;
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
      toast.error(err instanceof Error ? err.message : ru ? "Не удалось сжать контекст" : "Compact failed");
    } finally {
      setCompactingSids((prev) => prev.filter((id) => id !== targetSid));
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
        const [res, ap] = await Promise.all([
          api.getMessages(sid),
          api.listApprovals(sid).catch(() => ({ approvals: null as PendingApproval[] | null })),
        ]);
        if (cancelled) return;
        const mapped = mapStoredMessages(res.messages || []);
        const lastWithUsage = [...mapped].reverse().find((m) => m.usage?.prompt_tokens);
        if (lastWithUsage?.usage?.prompt_tokens) {
          setPromptTokens(lastWithUsage.usage.prompt_tokens);
        }
        if (res.active_turn?.id) {
          setMessages(applyBackgroundStatus(mapped, res.active_turn));
          activeTurnIdRef.current = res.active_turn.id;
          if (Array.isArray(ap.approvals)) {
            setPendingApprovals(ap.approvals);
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
    setLoadingSession(null);
    setSessionLoadError(null);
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

  if (standaloneTelemetry) {
    return (
      <div className="h-[100dvh] w-full overflow-hidden bg-[var(--bg)] text-[var(--text)]">
        <TelemetryView
          lang={prefs.lang}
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
            onOpenTelemetryPage={() => setTab("telemetry")}
            onDataChanged={async () => {
              runIdRef.current += 1;
              queuedPayloadRef.current = null;
              setQueuedFollowUp("");
              await cancelActiveRun();
              setIsRunning(false);
              setLoadingSession(null);
              setSessionLoadError(null);
              setCompactingSids([]);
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
            aria-label={ru ? "Сохранить название диалога" : "Save thread title"}
            onClick={() => void handleSaveRename(s.id)}
            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded text-[var(--ok)]"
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
        telemetryModelId={telemetryModelId}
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
              liveTps: true,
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
              {"liveTps" in item && item.liveTps ? (
                <LiveTpsPill modelId={telemetryModelId} />
              ) : "pill" in item && item.pill ? (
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
                          className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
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
          className="fixed right-[max(0.75rem,env(safe-area-inset-right))] top-[max(0.75rem,env(safe-area-inset-top))] z-50 cursor-pointer rounded-full border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1 text-xs font-medium text-[var(--accent)] shadow-lg"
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
              className="inline-flex min-h-6 shrink-0 cursor-pointer items-center gap-1 rounded-md border border-[var(--border-strong)] bg-[var(--surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--text)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
            >
              <RefreshCw className="h-3 w-3" />
              <span>{ru ? "Повторить" : "Retry"}</span>
            </button>
          </div>
        )}

        <main
          id="main-content"
          tabIndex={-1}
          className="flex min-h-0 flex-1 overflow-hidden focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-[var(--accent)]"
        >
          <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
            {tab === "chat" && loadingSession && (
              <div
                role="status"
                className="flex shrink-0 items-center justify-center gap-2 border-b border-[var(--border)] bg-[var(--surface-2)]/70 px-3 py-1.5 text-xs text-[var(--muted)]"
              >
                <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
                <span className="truncate">
                  {ru ? `Загрузка диалога «${loadingSession.title}»…` : `Loading thread "${loadingSession.title}"…`}
                </span>
              </div>
            )}
            {tab === "chat" && sessionLoadError && (
              <div
                role="alert"
                className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-b border-[var(--danger)]/35 bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--danger)]"
              >
                <span className="min-w-0 truncate">
                  {ru ? "Не удалось загрузить диалог:" : "Failed to load thread:"} {sessionLoadError.message}
                </span>
                <button
                  type="button"
                  onClick={() => void handleOpenSession(sessionLoadError.session)}
                  className="inline-flex min-h-6 shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[var(--danger)]/40 bg-[var(--surface)] px-2.5 py-1 text-[11px] font-medium text-[var(--text)] hover:border-[var(--accent)]"
                >
                  <RefreshCw className="h-3 w-3" />
                  <span>{ru ? "Повторить" : "Retry"}</span>
                </button>
              </div>
            )}
            <div className="min-h-0 min-w-0 flex-1 overflow-hidden">
            {tab === "chat" && (
              <ChatView
                catalogUrl={user?.eis_catalog}
                sessionKey={sid || `proj:${effectiveProjectId || "root"}`}
                messages={messages}
                isRunning={isRunning}
                isCompacting={isCompacting || Boolean(loadingSession)}
                models={models}
                selectedModel={selectedModel}
                onSelectModel={setSelectedModel}
                isAdmin={user?.role === "admin"}
                switchingModelId={switchingModelId}
                onSwitchLocalModel={handleSwitchLocalModel}
                onContinueStepLimit={handleContinueStepLimit}
                onOpenProvidersSettings={() => {
                  setSettingsTab("providers");
                  setSettingsOpen(true);
                }}
                activeProject={activeProject}
                ephemeralChat={ephemeralChat}
                onOpenPermissionSettings={() => {
                  setSettingsTab("tools");
                  setSettingsOpen(true);
                }}
                queuedFollowUp={queuedFollowUp}
                onQueueFollowUp={queueFollowUp}
                onSendNow={(txt, imgs, atts) => void handleSendNow(txt, imgs, atts)}
                onSendMessage={async (text, images, attachments) => {
                  setLoadingSession(null);
                  setSessionLoadError(null);
                  await handleSendMessage(text, images, attachments);
                }}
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
                onRefreshNow={refreshTelemetry}
                onOpenSettings={() => {
                  setSettingsTab("general");
                  setSettingsOpen(true);
                }}
              />
            )}
            </div>
          </div>

          {artifactDrawerOpen && (
            <div className={tab === "chat" ? "contents" : "hidden"}>
              <ArtifactDrawer
                open={artifactDrawerOpen}
                visible={tab === "chat"}
                escapeDisabled={settingsOpen || projectModalOpen || pendingApprovals.length > 0}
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
            </div>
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
          onOpenTelemetryPage={() => setTab("telemetry")}
          onDataChanged={async () => {
            runIdRef.current += 1;
            queuedPayloadRef.current = null;
            setQueuedFollowUp("");
            await cancelActiveRun();
            setIsRunning(false);
            setLoadingSession(null);
            setSessionLoadError(null);
            setCompactingSids([]);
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

      {pendingApprovals.length > 0 && (
        <ApprovalDialog
          approvals={pendingApprovals}
          lang={prefs.lang}
          onResolved={(aid) => setPendingApprovals((prev) => prev.filter((item) => item.id !== aid))}
          onCancelTurn={() => {
            setPendingApprovals([]);
            void cancelActiveRun();
          }}
        />
      )}
    </div>
  );
}
