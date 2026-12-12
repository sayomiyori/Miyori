"use client";

import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTheme } from "next-themes";
import { toast } from "sonner";
import {
  Brain,
  Check,
  Cpu,
  FolderKanban,
  Image as ImageIcon,
  Menu,
  MessageSquare,
  Minimize2,
  Moon,
  Pencil,
  Plus,
  SlidersHorizontal,
  Sun,
  Trash2,
  X,
} from "lucide-react";
import { api } from "@/lib/api";
import type {
  GpuInfo,
  MediaItem,
  MemoryItem,
  ModelCard,
  ProjectItem,
  SessionSummary,
  TonePreset,
  UiChatMessage,
} from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";
import { ChatView } from "./ChatView";
import { CreateStudioView } from "./CreateStudioView";
import { MemoryView } from "./MemoryView";
import { ModelsView } from "./ModelsView";
import { ProjectsView } from "./ProjectsView";
import { SettingsDialog } from "./SettingsDialog";

type NavTab = "chat" | "create" | "projects" | "memory" | "models";

function fontCssValue(choice: string): string {
  if (choice === "inter") return 'var(--font-inter), "Inter", sans-serif';
  if (choice === "mono") return 'var(--font-mono), "JetBrains Mono", monospace';
  if (choice === "system") return '-apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif';
  return 'var(--font-ibm), "IBM Plex Sans", -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif';
}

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
      out.push({
        id: `db_u_${i}_${r.created}`,
        role: "user",
        text: r.content,
        images: imgs.length > 0 ? imgs : undefined,
      });
    } else if (r.role === "assistant") {
      const usage = extra.usage as UiChatMessage["usage"] | undefined;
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
      } else {
        out.push({
          id: `db_a_${i}_${r.created}`,
          role: "assistant",
          text: r.content,
          usage,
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
  const { theme, setTheme } = useTheme();
  const prefs = usePrefsStore();

  const [mounted, setMounted] = useState(false);
  const [tab, setTab] = useState<NavTab>("chat");
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);

  const [models, setModels] = useState<ModelCard[]>([]);
  const [gpus, setGpus] = useState<GpuInfo[]>([]);
  const [platformCtx, setPlatformCtx] = useState(524288);
  const [selectedModel, setSelectedModel] = useState("");

  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [mediaItems, setMediaItems] = useState<MediaItem[]>([]);

  const [sid, setSid] = useState<string>("");
  const [tone, setTone] = useState<TonePreset>(prefs.defaultTone);
  const [messages, setMessages] = useState<UiChatMessage[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [isCompacting, setIsCompacting] = useState(false);
  const [promptTokens, setPromptTokens] = useState(0);

  const [editingSid, setEditingSid] = useState<string>("");
  const [editingTitle, setEditingTitle] = useState<string>("");

  const abortRef = useRef<AbortController | null>(null);
  const runIdRef = useRef(0);

  useEffect(() => {
    setMounted(true);
  }, []);

  useEffect(() => {
    const root = document.documentElement;
    root.setAttribute("data-accent", prefs.accent);
    root.style.setProperty("--miyori-font", fontCssValue(prefs.fontChoice));
    root.style.setProperty("--miyori-font-size", `${prefs.fontSize}px`);
  }, [prefs.accent, prefs.fontChoice, prefs.fontSize]);

  const refreshModels = useCallback(async () => {
    try {
      const res = await api.getModels();
      setModels(res.models || []);
      setGpus(res.gpu || []);
      if (res.platform_context) setPlatformCtx(res.platform_context);
      setSelectedModel((prev) => prev || res.roles?.agent || res.models?.[0]?.id || "");
    } catch {
      // ignore initial offline race
    }
  }, []);

  const refreshProjects = useCallback(async () => {
    try {
      const res = await api.getProjects();
      setProjects(res.projects || []);
    } catch {
      // ignore
    }
  }, []);

  const refreshMemories = useCallback(async () => {
    try {
      const res = await api.getMemories();
      setMemories(res.memories || []);
    } catch {
      // ignore
    }
  }, []);

  const refreshSessions = useCallback(async () => {
    try {
      const res = await api.getSessions();
      setSessions(res.sessions || []);
    } catch {
      // ignore
    }
  }, []);

  const refreshMedia = useCallback(async () => {
    try {
      const res = await api.getMedia();
      setMediaItems(res.items || []);
    } catch {
      // ignore
    }
  }, []);

  useEffect(() => {
    void refreshModels();
    void refreshProjects();
    void refreshMemories();
    void refreshSessions();
    void refreshMedia();
  }, [refreshModels, refreshProjects, refreshMemories, refreshSessions, refreshMedia]);

  const activeSession = useMemo(() => sessions.find((s) => s.id === sid) || null, [sessions, sid]);

  const effectiveProjectId = sid && activeSession ? activeSession.project_id : prefs.activeProjectId || "";

  const activeProject = useMemo(
    () => projects.find((p) => p.id === effectiveProjectId) || null,
    [projects, effectiveProjectId],
  );

  const visibleSessions = useMemo(() => {
    if (!prefs.activeProjectId) return sessions;
    return sessions.filter((s) => s.project_id === prefs.activeProjectId);
  }, [sessions, prefs.activeProjectId]);

  const effectiveMaxCtx = useMemo(() => {
    const m = models.find((x) => x.id === selectedModel);
    return m?.context?.max || platformCtx || 524288;
  }, [models, selectedModel, platformCtx]);

  const ctxPct = useMemo(
    () => Math.min(100, Math.round((promptTokens / Math.max(effectiveMaxCtx, 1)) * 100)),
    [promptTokens, effectiveMaxCtx],
  );

  const handleNewThread = () => {
    runIdRef.current += 1;
    abortRef.current?.abort();
    setIsRunning(false);
    setSid("");
    setMessages([]);
    setPromptTokens(0);
    const scopeProj = projects.find((p) => p.id === prefs.activeProjectId);
    setTone(scopeProj?.tone || prefs.defaultTone);
    setTab("chat");
    setDrawerOpen(false);
  };

  const handleOpenSession = async (session: SessionSummary) => {
    const openRun = ++runIdRef.current;
    abortRef.current?.abort();
    setIsRunning(false);
    setTab("chat");
    setDrawerOpen(false);
    setSid(session.id);
    if (session.model) setSelectedModel(session.model);
    if (session.tone) setTone(session.tone as TonePreset);
    try {
      const res = await api.getMessages(session.id);
      if (runIdRef.current !== openRun) return;
      const mapped = mapStoredMessages(res.messages || []);
      setMessages(mapped);
      const lastWithUsage = [...mapped].reverse().find((m) => m.usage?.prompt_tokens);
      setPromptTokens(lastWithUsage?.usage?.prompt_tokens || 0);
    } catch (err) {
      if (runIdRef.current === openRun) {
        toast.error(err instanceof Error ? err.message : "Failed to load session");
      }
    }
  };

  const handleDeleteSession = async (sessionId: string) => {
    try {
      await api.deleteSession(sessionId);
      if (sid === sessionId) {
        setSid("");
        setMessages([]);
        setPromptTokens(0);
      }
      await refreshSessions();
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
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Rename failed");
    }
  };

  const handleCompact = async () => {
    if (!sid) {
      toast.info("Open or start a thread before compacting.");
      return;
    }
    setIsCompacting(true);
    try {
      const res = await api.compactSession(sid, selectedModel);
      if (!res.compacted) {
        toast.info("Thread is still short; nothing to compact yet.");
      } else {
        const refreshed = await api.getMessages(sid);
        setMessages(mapStoredMessages(refreshed.messages || []));
        setPromptTokens(res.after_tokens || 0);
        await refreshMemories();
        toast.success(`Compacted ${res.before} -> ${res.after} messages`);
      }
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "Compact failed");
    } finally {
      setIsCompacting(false);
    }
  };

  const handleSendMessage = async (text: string, images: string[]) => {
    if (isRunning) return;
    const myRun = ++runIdRef.current;
    const uid = `u_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    const aid = `a_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    setMessages((prev) => [
      ...prev,
      { id: uid, role: "user", text: text || "[image]", images },
      { id: aid, role: "assistant", text: "", statusNote: "Connecting…" },
    ]);
    setIsRunning(true);

    const ac = new AbortController();
    abortRef.current = ac;

    const patchAssistant = (fn: (cur: UiChatMessage) => UiChatMessage) => {
      if (runIdRef.current !== myRun) return;
      setMessages((prev) => prev.map((m) => (m.id === aid ? fn(m) : m)));
    };

    try {
      const res = await fetch("/agent/api/chat", {
        method: "POST",
        credentials: "include",
        signal: ac.signal,
        headers: {
          "Content-Type": "application/json",
          "X-Miyori-Request": "1",
        },
        body: JSON.stringify({
          text,
          session_id: sid || undefined,
          model: selectedModel || undefined,
          project_id: effectiveProjectId,
          tone,
          custom_tone: prefs.customTone || "",
          images,
          auto_compact: prefs.autoCompact,
        }),
      });

      if (!res.ok || !res.body) {
        throw new Error(`HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const dec = new TextDecoder();
      let buf = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done || runIdRef.current !== myRun) break;
        buf += dec.decode(value, { stream: true });
        const frames = buf.split(/\r?\n\r?\n/);
        buf = frames.pop() ?? "";
        for (const frame of frames) {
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
              if (runIdRef.current === myRun) setSid(ev.id);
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
              toast.info(
                `Context ${comp.mode === "auto" ? "auto-compressed" : "compacted"} (${comp.tier}): ${comp.before_tokens.toLocaleString()} -> ${comp.after_tokens.toLocaleString()} tok`,
              );
              if (comp.saved_memories && comp.saved_memories.length > 0) {
                void refreshMemories();
              }
            } else if (kind === "status") {
              patchAssistant((cur) => ({ ...cur, statusNote: String(ev.text || "") }));
            } else if (kind === "reasoning") {
              const next = String(ev.text || "").trim();
              if (next) {
                patchAssistant((cur) => ({
                  ...cur,
                  reasoning: cur.reasoning
                    ? cur.reasoning.endsWith(next)
                      ? cur.reasoning
                      : `${cur.reasoning}\n\n${next}`
                    : next,
                }));
              }
            } else if (kind === "assistant") {
              const chunkText = String(ev.text || "");
              patchAssistant((cur) => ({
                ...cur,
                text: cur.text ? `${cur.text}\n\n${chunkText}` : chunkText,
                statusNote: undefined,
              }));
            } else if (kind === "tool") {
              const tname = String(ev.name || "tool");
              const targs = ev.args ? JSON.stringify(ev.args) : "";
              patchAssistant((cur) => ({
                ...cur,
                tools: [
                  ...(cur.tools || []),
                  {
                    id: `tc_${Date.now()}_${(cur.tools || []).length}`,
                    name: tname,
                    argsText: targs,
                    pinned: /comfy__gen_/.test(tname),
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
              patchAssistant((cur) => ({ ...cur, error: String(ev.text || "Error"), statusNote: undefined }));
            } else if (kind === "done") {
              const u = ev.usage as UiChatMessage["usage"] | undefined;
              if (u?.prompt_tokens && runIdRef.current === myRun) setPromptTokens(Number(u.prompt_tokens));
              patchAssistant((cur) => ({
                ...cur,
                usage: u || cur.usage,
                wall_s: typeof ev.wall_s === "number" ? ev.wall_s : cur.wall_s,
                tok_s: typeof ev.tok_s === "number" ? ev.tok_s : cur.tok_s,
                statusNote: undefined,
              }));
            }
          }
        }
      }
      if (runIdRef.current === myRun) {
        await refreshSessions();
      }
    } catch (err) {
      if ((err as Error)?.name !== "AbortError" && runIdRef.current === myRun) {
        const msg = err instanceof Error ? err.message : "Request failed";
        patchAssistant((cur) => ({ ...cur, error: cur.error || msg, statusNote: undefined }));
      }
    } finally {
      if (runIdRef.current === myRun) {
        setIsRunning(false);
        abortRef.current = null;
      }
    }
  };

  const enabledMemoriesCount = memories.filter((m) => m.enabled).length;
  const onlineModelsCount = models.filter((m) => m.online).length;

  const sidebarContent = (
    <div className="flex h-full flex-col bg-[var(--surface)]">
      <div className="flex items-center justify-between border-b border-[var(--border)] px-3.5 py-3">
        <div className="flex items-center gap-2">
          <img src="/icon.svg" alt="Miyori" className="h-6 w-6 rounded-md" />
          <span className="font-semibold tracking-tight text-[var(--text)]">Miyori Studio</span>
        </div>
        <button
          type="button"
          onClick={() => setDrawerOpen(false)}
          aria-label="Close navigation"
          className="cursor-pointer rounded-lg p-1 text-[var(--muted)] hover:text-[var(--text)] lg:hidden"
        >
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="p-3">
        <button
          type="button"
          onClick={handleNewThread}
          className="flex w-full cursor-pointer items-center justify-center gap-1.5 rounded-xl bg-[var(--accent)] px-3 py-2 text-xs font-medium text-white shadow-sm transition-colors hover:bg-[var(--accent-hover)]"
        >
          <Plus className="h-3.5 w-3.5" />
          <span>New thread</span>
        </button>
      </div>

      <nav className="space-y-0.5 px-2.5">
        {(
          [
            { id: "chat", label: "Chat", icon: MessageSquare },
            { id: "create", label: "Create Media", icon: ImageIcon, pill: "GPU 2" },
            { id: "projects", label: "Projects", icon: FolderKanban, count: projects.length },
            { id: "memory", label: "Memory", icon: Brain, count: enabledMemoriesCount },
            { id: "models", label: "Models & VRAM", icon: Cpu, count: onlineModelsCount },
          ] as const
        ).map((item) => {
          const Icon = item.icon;
          const active = tab === item.id;
          return (
            <button
              key={item.id}
              type="button"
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
                <span>{item.label}</span>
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

      {projects.length > 0 && (
        <div className="mt-4 border-t border-[var(--border)] px-3 pt-3">
          <div className="mb-2 text-xs font-medium text-[var(--muted)]">Project scope</div>
          <div className="flex flex-wrap gap-1">
            <button
              type="button"
              onClick={() => prefs.setPref("activeProjectId", "")}
              className={`cursor-pointer rounded-md px-2 py-1 text-xs ${
                !prefs.activeProjectId
                  ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                  : "bg-[var(--surface-2)] text-[var(--text-2)]"
              }`}
            >
              All
            </button>
            {projects.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => {
                  prefs.setPref("activeProjectId", p.id);
                  setTone(p.tone);
                }}
                className={`max-w-[120px] cursor-pointer truncate rounded-md px-2 py-1 text-xs ${
                  prefs.activeProjectId === p.id
                    ? "bg-[var(--accent-soft)] font-medium text-[var(--accent)]"
                    : "bg-[var(--surface-2)] text-[var(--text-2)]"
                }`}
                title={p.name}
              >
                {p.name}
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="mt-3 flex-1 overflow-y-auto border-t border-[var(--border)] px-2.5 py-3">
        <div className="mb-2 flex items-center justify-between px-1 text-xs font-medium text-[var(--muted)]">
          <span>Recent threads</span>
          <span className="font-mono tabular-nums">{visibleSessions.length}</span>
        </div>
        <div className="space-y-1">
          {visibleSessions.map((s) => (
            <div
              key={s.id}
              className={`group flex h-9 items-center justify-between rounded-lg px-2 text-xs ${
                sid === s.id
                  ? "bg-[var(--accent-soft)] font-medium text-[var(--text)]"
                  : "text-[var(--text-2)] hover:bg-[var(--surface-2)]"
              }`}
            >
              {editingSid === s.id ? (
                <div className="flex w-full items-center gap-1">
                  <input
                    autoFocus
                    value={editingTitle}
                    onChange={(e) => setEditingTitle(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") void handleSaveRename(s.id);
                      if (e.key === "Escape") setEditingSid("");
                    }}
                    className="w-full rounded border border-[var(--accent)] bg-[var(--surface)] px-1.5 py-0.5 text-xs focus:outline-none"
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
                    className={`ml-1 items-center gap-1 ${
                      sid === s.id ? "flex" : "flex lg:hidden lg:group-hover:flex"
                    }`}
                  >
                    <button
                      type="button"
                      aria-label="Rename thread"
                      onClick={() => {
                        setEditingSid(s.id);
                        setEditingTitle(s.title);
                      }}
                      className="cursor-pointer p-1 text-[var(--muted)] hover:text-[var(--text)]"
                    >
                      <Pencil className="h-3.5 w-3.5" />
                    </button>
                    <button
                      type="button"
                      aria-label="Delete thread"
                      onClick={() => void handleDeleteSession(s.id)}
                      className="cursor-pointer p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  </div>
                </>
              )}
            </div>
          ))}
          {visibleSessions.length === 0 && (
            <div className="px-2 py-3 text-xs text-[var(--muted)]">No threads yet</div>
          )}
        </div>
      </div>

      <div className="flex items-center justify-between border-t border-[var(--border)] p-2.5">
        <button
          type="button"
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--text)]"
        >
          {mounted && theme === "dark" ? (
            <>
              <Sun className="h-3.5 w-3.5" />
              <span>Light</span>
            </>
          ) : (
            <>
              <Moon className="h-3.5 w-3.5" />
              <span>Dark</span>
            </>
          )}
        </button>

        <button
          type="button"
          onClick={() => setSettingsOpen(true)}
          className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--text)]"
        >
          <SlidersHorizontal className="h-3.5 w-3.5" />
          <span>Customize</span>
        </button>
      </div>
    </div>
  );

  return (
    <div className="flex h-[100dvh] w-full overflow-hidden bg-[var(--bg)] text-[var(--text)]">
      {/* Desktop sidebar */}
      <aside className="hidden w-[264px] shrink-0 border-r border-[var(--border)] lg:block">
        {sidebarContent}
      </aside>

      {/* Mobile drawer */}
      {drawerOpen && (
        <div className="fixed inset-0 z-40 flex lg:hidden">
          <div className="fixed inset-0 bg-black/40" onClick={() => setDrawerOpen(false)} />
          <aside className="relative z-50 w-[276px] max-w-[82vw] border-r border-[var(--border)] bg-[var(--surface)] shadow-xl">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Main workspace */}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-2 border-b border-[var(--border)] bg-[var(--surface)] px-3 sm:px-5">
          <div className="flex min-w-0 items-center gap-2">
            <button
              type="button"
              onClick={() => setDrawerOpen(true)}
              aria-label="Open menu"
              className="inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] lg:hidden"
            >
              <Menu className="h-4 w-4" />
            </button>
            <span className="truncate text-sm font-medium text-[var(--text)]">
              {tab === "chat"
                ? activeSession?.title || "New Thread"
                : tab === "create"
                  ? "Create & Edit Media (GPU 2)"
                  : tab === "projects"
                    ? "Projects & Workspaces"
                    : tab === "memory"
                      ? "Explicit Memory"
                      : "Models & GPU Telemetry"}
            </span>
            {activeProject && (
              <span className="hidden rounded-md border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2 py-0.5 text-xs font-medium text-[var(--accent)] sm:inline-block">
                {activeProject.name}
              </span>
            )}
          </div>

          <div className="flex shrink-0 items-center gap-2">
            <div
              title={`Strict context budget: ${promptTokens.toLocaleString()} / ${effectiveMaxCtx.toLocaleString()} tokens (${prefs.autoCompact ? "auto-compress @ 85% ON" : "auto-compress OFF"})`}
              className="flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 py-1 font-mono text-xs tabular-nums text-[var(--text-2)] sm:px-2.5"
            >
              <span>
                {fmtK(promptTokens)} / {fmtK(effectiveMaxCtx)} ({ctxPct}%)
              </span>
              <span className="hidden h-1.5 w-12 overflow-hidden rounded-full bg-[var(--border)] sm:block">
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
            </div>

            {tab === "chat" && (
              <button
                type="button"
                onClick={() => void handleCompact()}
                disabled={isCompacting || isRunning || !sid}
                title="Run explicit /compact checkpoint and preserve durable facts"
                className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2.5 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)] disabled:opacity-45"
              >
                <Minimize2 className="h-3.5 w-3.5" />
                <span className="hidden sm:inline">{isCompacting ? "Compacting…" : "Compact"}</span>
              </button>
            )}
          </div>
        </header>

        <main className="min-h-0 flex-1">
          {tab === "chat" && (
            <ChatView
              messages={messages}
              isRunning={isRunning}
              models={models}
              selectedModel={selectedModel}
              onSelectModel={setSelectedModel}
              tone={tone}
              onChangeTone={setTone}
              activeProject={activeProject}
              chatWidth={prefs.chatWidth}
              showTelemetry={prefs.showTelemetry}
              onSendMessage={handleSendMessage}
              onCancelRun={() => abortRef.current?.abort()}
            />
          )}

          {tab === "create" && (
            <CreateStudioView
              mediaItems={mediaItems}
              onRefreshMedia={() => refreshMedia()}
              onSendPromptToChat={(p) => {
                setTab("chat");
                void handleSendMessage(p, []);
              }}
            />
          )}

          {tab === "projects" && (
            <ProjectsView
              projects={projects}
              activeProjectId={prefs.activeProjectId}
              onSelectProject={(id) => {
                prefs.setPref("activeProjectId", id);
                const found = projects.find((p) => p.id === id);
                if (found?.tone) setTone(found.tone);
              }}
              onRefresh={() => refreshProjects()}
            />
          )}

          {tab === "memory" && (
            <MemoryView
              memories={memories}
              projects={projects}
              onRefresh={() => refreshMemories()}
            />
          )}

          {tab === "models" && (
            <ModelsView
              models={models}
              gpus={gpus}
              onRefresh={() => refreshModels()}
            />
          )}
        </main>
      </div>

      <SettingsDialog open={settingsOpen} onClose={() => setSettingsOpen(false)} />
    </div>
  );
}
