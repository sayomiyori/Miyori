"use client";

import React, { createContext, useCallback, useContext, useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import dynamic from "next/dynamic";
import { useShallow } from "zustand/react/shallow";
import {
  BookmarkPlus,
  Brain,
  ChevronRight,
  Code2,
  Copy,
  Download,
  Eye,
  FileCode2,
  FileSpreadsheet,
  FileText,
  Film,
  FolderArchive,
  Ghost,
  GitBranch,
  History,
  ListEnd,
  ListPlus,
  Loader2,
  Lock,
  Mic,
  MicOff,
  Minimize2,
  MoreHorizontal,
  Music,
  Paperclip,
  Pencil,
  RefreshCw,
  Send,
  Shield,
  ShieldCheck,
  Shuffle,
  SlidersHorizontal,
  Square,
  Volume2,
  VolumeX,
  X,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { copyText } from "@/lib/clipboard";
import { api } from "@/lib/api";
import { dict, effortLabel, humanToolName } from "@/lib/i18n";
import type {
  AgentMode,
  ArtifactItem,
  AutoReviewTrigger,
  ChatAttachment,
  EffortLevel,
  ModelCard,
  PermissionMode,
  ProjectItem,
  SendKeyMode,
  ThinkingMode,
  UiChatMessage,
  UiLang,
} from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";
import { extractMcpWidgetsFromText } from "@/lib/mcp-widgets";
import type { HoloReaction, HoloSphereMetrics } from "@/lib/holo-progress";
import { useBrand } from "./BrandProvider";
import { DynamicHoloProgressBar, DynamicMorphOrb } from "./HoloDynamic";
import { MarkdownView } from "./MarkdownView";
import { ModelPicker } from "./ModelPicker";
import { CatalogFilters, CatalogStatus, RequestStage } from "./CatalogStatus";

const McpWidgetRenderer = dynamic(
  () => import("./McpWidgetRenderer").then((m) => m.McpWidgetRenderer),
  { ssr: false },
);

const ImageAnnotatorModal = dynamic(
  () => import("./ImageAnnotatorModal").then((m) => m.ImageAnnotatorModal),
  { ssr: false },
);

interface ChatViewProps {
  catalogUrl?: string;
  sessionKey: string;
  messages: UiChatMessage[];
  isRunning: boolean;
  isCompacting?: boolean;
  models: ModelCard[];
  selectedModel: string;
  onSelectModel: (m: string) => void;
  isAdmin?: boolean;
  switchingModelId?: string;
  onSwitchLocalModel?: (id: string) => Promise<void>;
  onContinueStepLimit?: () => void;
  onOpenProvidersSettings: () => void;
  activeProject?: ProjectItem | null;
  ephemeralChat: boolean;
  onOpenPermissionSettings: () => void;
  queuedFollowUp: string;
  onQueueFollowUp: (txt: string, images?: string[], attachments?: ChatAttachment[]) => void;
  onSendNow?: (text?: string, images?: string[], attachments?: ChatAttachment[]) => void;
  onSendMessage: (text: string, images: string[], attachments?: ChatAttachment[]) => Promise<void>;
  onCancelRun: () => void;
  onRegenerate: (assistantMsgId: string) => void;
  onEditResend?: (userText: string) => void;
  onPinMemory: (text: string) => void;
  onOpenArtifact: (art: ArtifactItem) => void;
  onOpenProjectFiles: (targetPath?: string) => void;
  onSlashCommand: (cmd: string) => void;
}

interface CreatedFileCard {
  path: string;
  name: string;
  ext: string;
  bytes?: number;
}

function decodeJsonEscapes(s: string): string {
  return s.replace(/\\u([0-9a-fA-F]{4})/g, (_, hex) => String.fromCharCode(parseInt(hex, 16)));
}

function normalizeWorkspacePath(raw: string): string {
  let s = decodeJsonEscapes((raw || "").trim()).replace(/\\/g, "/");
  if (!s || /^https?:\/\//i.test(s) || s.includes("..")) return "";
  s = s.replace(/^\/workspace\//, "");
  s = s.replace(/^\/srv\/models\/miyori-workspaces\//, "");
  s = s.replace(/^\/srv\/miyori\/workspace\//, "");
  s = s.replace(/^\/home\/[^/]+\/miyori-workspaces\//, "");
  s = s.replace(/^\.\//, "");
  if (s.startsWith("/")) return "";
  return s;
}

const FILE_WRITE_TOOL_RE = /(write_file|edit_file|doc_write|doc_convert|create_file|save_file)$/i;
const DOC_EXT_RE = /\.(docx?|xlsx?|pptx?|pdf|csv|tsv|zip|html?|md)$/i;

function extractCreatedFiles(msg: UiChatMessage, skipMediaNames: Set<string>): CreatedFileCard[] {
  const seen = new Set<string>();
  const out: CreatedFileCard[] = [];
  const pushFile = (rawPath: string, bytes?: number) => {
    const clean = normalizeWorkspacePath(rawPath);
    if (!clean || seen.has(clean)) return;
    const name = clean.split("/").pop() || clean;
    if (!name || skipMediaNames.has(name)) return;
    if (/\.(png|jpe?g|webp|gif|mp4|webm|mov)$/i.test(name)) return;
    seen.add(clean);
    const ext = name.includes(".") ? name.split(".").pop()!.toUpperCase() : "FILE";
    out.push({ path: clean, name, ext, bytes: typeof bytes === "number" && bytes > 0 ? bytes : undefined });
  };

  let hadShellOrWrite = false;
  for (const tool of msg.tools || []) {
    if (tool.ok === false) continue;
    const tName = tool.name || "";
    if (/shell/i.test(tName)) hadShellOrWrite = true;
    if (!FILE_WRITE_TOOL_RE.test(tName)) continue;
    hadShellOrWrite = true;

    let foundInResult = false;
    const resTxt = tool.resultText || "";
    if (resTxt) {
      try {
        const parsed = JSON.parse(resTxt) as Record<string, unknown>;
        const cand = parsed.workspace_path || parsed.path || parsed.output_path;
        if (typeof cand === "string" && cand.trim()) {
          const sz = typeof parsed.bytes === "number" ? parsed.bytes : typeof parsed.size === "number" ? parsed.size : undefined;
          pushFile(cand, sz);
          foundInResult = true;
        }
      } catch {
        // regex fallback below
      }
      if (!foundInResult) {
        const mPath = resTxt.match(/\\?"(?:workspace_path|path|output_path)\\?"\s*:\s*\\?"([^"\\]+(?:\\u[0-9a-fA-F]{4}[^"\\]*)*)\\?"/);
        if (mPath?.[1]) {
          const mBytes = resTxt.match(/\\?"(?:bytes|size)\\?"\s*:\s*(\d+)/);
          pushFile(mPath[1], mBytes ? Number(mBytes[1]) : undefined);
          foundInResult = true;
        }
      }
    }
    if (!foundInResult && tool.argsText) {
      const mArg = tool.argsText.match(/\\?"path\\?"\s*:\s*\\?"([^"\\]+(?:\\u[0-9a-fA-F]{4}[^"\\]*)*)\\?"/);
      if (mArg?.[1]) pushFile(mArg[1]);
    }
  }

  if (hadShellOrWrite && msg.text) {
    const codeRe = /`([^`\n]{2,140})`/g;
    let m: RegExpExecArray | null;
    while ((m = codeRe.exec(msg.text)) !== null) {
      const cand = m[1].trim();
      if (DOC_EXT_RE.test(cand) && !cand.includes(" ")) {
        pushFile(cand);
      }
    }
  }
  return out;
}

function formatBytes(bytes: number): string {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function extractWorkspaceMedia(
  msg: UiChatMessage,
  activeProjectId: string | undefined,
  skipMediaNames: Set<string>
): { name: string; path: string; url: string; downloadUrl: string; kind: "image" | "video" }[] {
  const seen = new Set<string>();
  const seenByName = new Map<string, number>();
  const out: { name: string; path: string; url: string; downloadUrl: string; kind: "image" | "video" }[] = [];
  const pushMedia = (rawPath: string) => {
    const clean = normalizeWorkspacePath(rawPath);
    if (!clean || seen.has(clean)) return;
    const name = clean.split("/").pop() || clean;
    if (!name || skipMediaNames.has(name)) return;
    const mediaMatch = clean.match(/^(?:users\/[^/]+\/)?media\/([^/]+)$/);
    const enc = encodeURIComponent(clean);
    const base = activeProjectId
      ? `/agent/api/projects/${encodeURIComponent(activeProjectId)}/file?path=${enc}`
      : `/agent/api/workspace/file?path=${enc}`;
    const item = {
      name,
      path: clean,
      url: mediaMatch ? `/agent/api/media/file/${encodeURIComponent(mediaMatch[1])}` : `${base}&inline=1`,
      downloadUrl: mediaMatch
        ? `/agent/api/media/file/${encodeURIComponent(mediaMatch[1])}?download=1`
        : `${base}&download=1`,
      kind: (/\.(mp4|webm|mov)$/i.test(name) ? "video" : "image") as "image" | "video",
    };
    const existingIdx = seenByName.get(name);
    if (existingIdx !== undefined) {
      const existing = out[existingIdx];
      // Prefer pathed entry (e.g. media/foo.mp4) over bare filename (foo.mp4)
      if (!existing.path.includes("/") && clean.includes("/")) {
        seen.delete(existing.path);
        seen.add(clean);
        out[existingIdx] = item;
      }
      return;
    }
    seen.add(clean);
    seenByName.set(name, out.length);
    out.push(item);
  };

  let hadTool = false;
  for (const tool of msg.tools || []) {
    if (tool.ok === false) continue;
    hadTool = true;
    if (/shell/i.test(tool.name || "")) continue;
    const resTxt = tool.resultText || "";
    if (!resTxt || isInnerToolError(resTxt)) continue;
    let foundStructured = false;
    try {
      const parsed = JSON.parse(resTxt) as Record<string, unknown>;
      for (const key of ["workspace_path", "path", "output_path"]) {
        const val = parsed[key];
        if (typeof val === "string" && /\.(png|jpe?g|webp|gif|mp4|webm|mov)$/i.test(val)) {
          pushMedia(val);
          foundStructured = true;
        }
      }
    } catch {
      // regex fallback below
    }
    if (!foundStructured) {
      const wpRe = /\\?"(?:workspace_path|path|output_path)\\?"\s*:\s*\\?"([^"\\]+\.(?:png|jpe?g|webp|gif|mp4|webm|mov))\\?"/gi;
      let m: RegExpExecArray | null;
      while ((m = wpRe.exec(resTxt)) !== null) {
        pushMedia(m[1]);
      }
    }
  }
  if (hadTool && msg.text) {
    const codeRe = /`([^`\n]{2,180})`/g;
    let m: RegExpExecArray | null;
    while ((m = codeRe.exec(msg.text)) !== null) {
      const cand = m[1].trim();
      if (/\.(png|jpe?g|webp|gif|mp4|webm|mov)$/i.test(cand) && !cand.includes(" ")) {
        pushMedia(cand);
      }
    }
  }
  return out;
}

function extractSavedMedia(raw?: string): { name: string; url: string; kind: "image" | "video" }[] {
  if (!raw) return [];
  // Skip failed inner tool payloads (e.g. media router HTTP 500 returning {"ok": false})
  if (/\\"ok\\":\s*false|"ok":\s*false/i.test(raw) && !/workspace_path|saved:/i.test(raw)) {
    return [];
  }
  const seen = new Set<string>();
  const out: { name: string; url: string; kind: "image" | "video" }[] = [];
  const patterns = [
    /(?:image|video)\s+saved:\s*(?:(?:users\/[A-Za-z0-9._-]+\/)?media\/)?([A-Za-z0-9._-]+\.(?:png|jpe?g|webp|gif|mp4|webm|mov))/gi,
    /media\/([A-Za-z0-9._-]+\.(?:png|jpe?g|webp|gif|mp4|webm|mov))/gi,
  ];
  for (const re of patterns) {
    let m: RegExpExecArray | null;
    while ((m = re.exec(raw)) !== null) {
      const name = m[1];
      if (!name || seen.has(name)) continue;
      seen.add(name);
      out.push({
        name,
        url: `/agent/api/media/file/${encodeURIComponent(name)}`,
        kind: /\.(mp4|webm|mov)$/i.test(name) ? "video" : "image",
      });
    }
  }
  return out;
}

function isInnerToolError(raw?: string): string | null {
  if (!raw) return null;
  if (!/\\"ok\\":\s*false|"ok":\s*false/i.test(raw)) return null;
  const msgMatch = raw.match(/\\*"message\\*":\s*\\*"([^"\\]+)\\*"/i) || raw.match(/\\*"error\\*":\s*\\*"([^"\\]+)\\*"/i);
  return msgMatch ? msgMatch[1] : null;
}

let activeTtsStop: (() => void) | null = null;
function stopGlobalTts() {
  if (activeTtsStop) {
    const fn = activeTtsStop;
    activeTtsStop = null;
    fn();
  }
  if (typeof window !== "undefined" && "speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
}

function pluralToolSteps(count: number, t: ReturnType<typeof dict>): string {
  const mod10 = count % 10;
  const mod100 = count % 100;
  if (mod10 === 1 && mod100 !== 11) return `${count} ${String(t.toolStepSingular)}`;
  if (mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14)) return `${count} ${String(t.toolStepFew)}`;
  return `${count} ${String(t.toolStepMany)}`;
}

const EMPTY_STRING_ARRAY: string[] = [];

const MiyoriAssistantMessage = React.memo(function MiyoriAssistantMessage({
  msg,
  lang,
  isStreaming,
  autoExpandThinking,
  ttsEnabled,
  ttsRate,
  ttsVoice,
  activeProjectId,
  onRegenerate,
  onContinueStepLimit,
  onPinMemory,
  onOpenArtifact,
  onOpenProjectFiles,
}: {
  msg: UiChatMessage;
  lang: UiLang;
  isStreaming: boolean;
  autoExpandThinking: boolean;
  ttsEnabled: boolean;
  ttsRate: number;
  ttsVoice: string;
  activeProjectId?: string;
  onRegenerate: (msgId: string) => void;
  onContinueStepLimit?: () => void;
  onPinMemory: (text: string) => void;
  onOpenArtifact: (art: ArtifactItem) => void;
  onOpenProjectFiles: (targetPath?: string) => void;
}) {
  const t = useMemo(() => dict(lang), [lang]);
  const ru = lang !== "en";
  const brand = useBrand();
  const [thinkOpen, setThinkOpen] = useState(autoExpandThinking);
  const [thinkUserToggled, setThinkUserToggled] = useState(false);
  const [speaking, setSpeaking] = useState(false);
  const speakAudioRef = useRef<HTMLAudioElement | null>(null);
  const speakBlobUrlRef = useRef<string | null>(null);
  const speakAbortRef = useRef<AbortController | null>(null);
  const thinkPreRef = useRef<HTMLPreElement>(null);

  const hasAnswerText = Boolean(msg.text.trim());
  const showThinkBody = thinkUserToggled
    ? thinkOpen
    : autoExpandThinking || (isStreaming && !hasAnswerText);

  useEffect(() => {
    if (isStreaming && showThinkBody && thinkPreRef.current) {
      thinkPreRef.current.scrollTop = thinkPreRef.current.scrollHeight;
    }
  }, [msg.reasoning, isStreaming, showThinkBody]);

  const stopLocalSpeak = useCallback(() => {
    if (speakAbortRef.current) {
      speakAbortRef.current.abort();
      speakAbortRef.current = null;
    }
    if (speakAudioRef.current) {
      speakAudioRef.current.pause();
      speakAudioRef.current.src = "";
      speakAudioRef.current = null;
    }
    if (speakBlobUrlRef.current) {
      URL.revokeObjectURL(speakBlobUrlRef.current);
      speakBlobUrlRef.current = null;
    }
    setSpeaking(false);
  }, []);

  useEffect(() => {
    return () => {
      if (activeTtsStop === stopLocalSpeak) activeTtsStop = null;
      stopLocalSpeak();
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, [stopLocalSpeak]);

  const toggleSpeak = async () => {
    if (speaking) {
      stopGlobalTts();
      return;
    }
    stopGlobalTts();
    const clean = msg.text.replace(/```[\s\S]*?```/g, " ").replace(/[#*_`>|]/g, " ").trim().slice(0, 3500);
    if (!clean) return;

    const ac = new AbortController();
    speakAbortRef.current = ac;
    activeTtsStop = stopLocalSpeak;
    setSpeaking(true);
    try {
      const resp = await fetch("/agent/api/voice/speak", {
        method: "POST",
        credentials: "include",
        signal: ac.signal,
        headers: { "Content-Type": "application/json", "X-Miyori-Request": "1" },
        body: JSON.stringify({ text: clean, voice: ttsVoice || undefined }),
      });
      if (ac.signal.aborted) return;
      if (resp.ok) {
        const blob = await resp.blob();
        if (ac.signal.aborted) return;
        const url = URL.createObjectURL(blob);
        speakBlobUrlRef.current = url;
        const audio = new Audio(url);
        audio.playbackRate = Math.max(0.5, Math.min(2.5, ttsRate || 1.0));
        speakAudioRef.current = audio;
        audio.onended = () => {
          if (activeTtsStop === stopLocalSpeak) activeTtsStop = null;
          stopLocalSpeak();
        };
        audio.onerror = () => {
          if (activeTtsStop === stopLocalSpeak) activeTtsStop = null;
          stopLocalSpeak();
        };
        await audio.play();
        return;
      }
    } catch {
      if (speakAudioRef.current) {
        try {
          speakAudioRef.current.onerror = null;
          speakAudioRef.current.onended = null;
          speakAudioRef.current.pause();
        } catch {
          // ignore pause errors
        }
        speakAudioRef.current = null;
      }
      if (speakBlobUrlRef.current) {
        URL.revokeObjectURL(speakBlobUrlRef.current);
        speakBlobUrlRef.current = "";
      }
      if (ac.signal.aborted) return;
      // Fall back to browser Web Speech API when server TTS is not configured
    }

    if (ac.signal.aborted) return;
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      if (activeTtsStop === stopLocalSpeak) activeTtsStop = null;
      stopLocalSpeak();
      toast.error(ru ? "Озвучивание не поддерживается браузером" : "TTS unsupported");
      return;
    }
    const u = new SpeechSynthesisUtterance(clean);
    u.rate = Math.max(0.5, Math.min(2.5, ttsRate || 1.0));
    u.lang = ru ? "ru-RU" : "en-US";
    const found = window.speechSynthesis.getVoices().find((v) => v.name === ttsVoice);
    if (found) u.voice = found;
    u.onend = () => {
      if (activeTtsStop === stopLocalSpeak) activeTtsStop = null;
      setSpeaking(false);
    };
    u.onerror = () => {
      if (activeTtsStop === stopLocalSpeak) activeTtsStop = null;
      setSpeaking(false);
    };
    window.speechSynthesis.speak(u);
  };

  const regularTools = (msg.tools || []).filter((tool) => !tool.pinned);
  const pinnedTools = (msg.tools || []).filter((tool) => tool.pinned);
  const mcpWidgets = useMemo(
    () =>
      (msg.tools || [])
        .filter((tool) => tool.ok !== false && tool.resultText)
        .flatMap((tool) => extractMcpWidgetsFromText(tool.resultText)),
    [msg.tools]
  );
  const hasRunningTool = isStreaming && regularTools.some((tool) => tool.resultText === undefined);
  const builtFiles = (msg.tools || []).some((tool) => FILE_WRITE_TOOL_RE.test(tool.name));
  const pinnedMediaNames = useMemo(() => {
    const s = new Set<string>();
    for (const tool of pinnedTools) {
      if (tool.ok === false) continue;
      for (const item of extractSavedMedia(tool.resultText)) s.add(item.name);
    }
    return s;
  }, [pinnedTools]);
  const [failedMediaPaths, setFailedMediaPaths] = useState<Set<string>>(() => new Set());
  const createdFiles = useMemo(() => extractCreatedFiles(msg, pinnedMediaNames), [msg, pinnedMediaNames]);
  const workspaceMedia = useMemo(
    () => extractWorkspaceMedia(msg, activeProjectId, pinnedMediaNames),
    [msg, activeProjectId, pinnedMediaNames]
  );
  const visibleWorkspaceMedia = useMemo(
    () => workspaceMedia.filter((m) => !failedMediaPaths.has(m.path)),
    [workspaceMedia, failedMediaPaths]
  );
  const createdFilePathsKey = createdFiles.map((f) => f.path).join("\n");
  const stableCreatedFilePaths = useMemo(
    () => (isStreaming || !createdFilePathsKey ? EMPTY_STRING_ARRAY : createdFilePathsKey.split("\n")),
    [isStreaming, createdFilePathsKey],
  );
  const buildDownloadUrl = (filePath: string) =>
    activeProjectId
      ? `/agent/api/projects/${encodeURIComponent(activeProjectId)}/file?path=${encodeURIComponent(filePath)}&download=1`
      : `/agent/api/workspace/file?path=${encodeURIComponent(filePath)}&download=1`;

  return (
    <div className="w-full space-y-2 py-2">
      {msg.orchestrator && (
        <div className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-1 font-mono text-[11px] text-[var(--accent)]">
          <Shuffle className="h-3 w-3" />
          <span>
            {t.orchestratorActive}: {msg.orchestrator}
          </span>
        </div>
      )}

      {pinnedTools.map((tool) => {
        const mediaItems = tool.ok === false ? [] : extractSavedMedia(tool.resultText);
        if (mediaItems.length > 0) {
          return (
            <div
              key={tool.id}
              className="rounded-xl border border-[var(--border)] bg-[var(--surface)] p-3 text-xs"
            >
              <div className="mb-2 flex items-center justify-between gap-2">
                <span className="font-mono text-[11px] font-medium text-[var(--muted)]">
                  {humanToolName(tool.name, lang)} · {mediaItems.length}
                </span>
                <details className="text-[11px] text-[var(--muted)]">
                  <summary className="cursor-pointer select-none hover:text-[var(--text)]">
                    {ru ? "Детали" : "Details"}
                  </summary>
                  {tool.resultText && (
                    <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap rounded-lg bg-[var(--surface-2)] p-2 font-mono text-[11px] text-[var(--text-2)]">
                      {tool.resultText}
                    </pre>
                  )}
                </details>
              </div>
              <div className={`grid gap-2.5 ${mediaItems.length > 1 ? "grid-cols-1 sm:grid-cols-2" : "grid-cols-1"}`}>
                {mediaItems.map((item) => (
                  <div
                    key={item.name}
                    className="overflow-hidden rounded-xl border border-[var(--border)] bg-[var(--surface-2)]"
                  >
                    {item.kind === "video" ? (
                      <video
                        src={item.url}
                        controls
                        playsInline
                        preload="metadata"
                        className="max-h-[420px] w-full bg-black object-contain"
                      />
                    ) : (
                      <a href={item.url} target="_blank" rel="noopener noreferrer" className="block">
                        <img
                          src={item.url}
                          alt={item.name}
                          className="max-h-[420px] w-full bg-black/15 object-contain transition-opacity hover:opacity-95"
                        />
                      </a>
                    )}
                    <div className="flex items-center justify-between gap-2 border-t border-[var(--border)] px-2.5 py-1.5 font-mono text-[11px] text-[var(--muted)]">
                      <span className="truncate" title={item.name}>
                        {item.name}
                      </span>
                      <div className="flex shrink-0 items-center gap-1.5">
                        <a
                          href={item.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          aria-label={ru ? "Открыть в браузере" : "Open in browser"}
                          title={ru ? "Открыть в браузере" : "Open in browser"}
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[var(--text-2)] hover:bg-[var(--surface)] hover:text-[var(--accent)]"
                        >
                          <Eye className="h-3 w-3" />
                        </a>
                        <a
                          href={item.url}
                          download={item.name}
                          aria-label={ru ? `Скачать ${item.name}` : `Download ${item.name}`}
                          title={ru ? "Скачать" : "Download"}
                          className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[var(--text-2)] hover:bg-[var(--surface)] hover:text-[var(--accent)]"
                        >
                          <Download className="h-3 w-3" />
                        </a>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          );
        }
        const innerErr = isInnerToolError(tool.resultText);
        if (innerErr) {
          return (
            <div key={tool.id} className="text-xs">
              <details className="rounded-lg border border-[var(--warn)]/40 bg-[var(--surface-2)]/60 px-3 py-2 text-[var(--text-2)]">
                <summary className="cursor-pointer list-none font-mono text-[11px] text-[var(--warn)]">
                  {humanToolName(tool.name, lang)} · {innerErr}
                </summary>
                {tool.resultText && (
                  <pre className="mt-2 max-h-40 overflow-auto whitespace-pre-wrap border-t border-[var(--border)] pt-2 font-mono text-[11px] text-[var(--muted)]">
                    {tool.resultText}
                  </pre>
                )}
              </details>
            </div>
          );
        }
        return (
          <div
            key={tool.id}
            className={`rounded-xl border p-3 font-mono text-xs ${
              tool.ok === false
                ? "border-[var(--danger)] bg-[var(--accent-soft)] text-[var(--danger)]"
                : "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
            }`}
          >
            <div className="flex items-center gap-2 font-semibold">
              {isStreaming && tool.resultText === undefined && <span className="miyori-breathe-dot" aria-hidden="true" />}
              <span>{humanToolName(tool.name, lang)}</span>
            </div>
            {tool.resultText && <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap">{tool.resultText}</pre>}
          </div>
        );
      })}

      {mcpWidgets.length > 0 && <McpWidgetRenderer widgets={mcpWidgets} lang={lang} />}

      {visibleWorkspaceMedia.length > 0 && !isStreaming && (
        <div className={`grid gap-2.5 ${visibleWorkspaceMedia.length > 1 ? "sm:grid-cols-2" : "grid-cols-1"}`}>
          {visibleWorkspaceMedia.map((m) => (
            <div
              key={m.path}
              className="overflow-hidden rounded-xl border border-[var(--accent-border)] bg-[var(--surface)]"
            >
              {m.kind === "video" ? (
                <video
                  src={m.url}
                  controls
                  playsInline
                  preload="metadata"
                  onError={() => setFailedMediaPaths((prev) => new Set(prev).add(m.path))}
                  className="max-h-96 w-full bg-black object-contain"
                />
              ) : (
                <a href={m.url} target="_blank" rel="noopener noreferrer" className="block bg-black/5">
                  <img
                    src={m.url}
                    alt={m.name}
                    onError={() => setFailedMediaPaths((prev) => new Set(prev).add(m.path))}
                    className="max-h-96 w-full object-contain"
                  />
                </a>
              )}
              <div className="flex items-center justify-between gap-2 px-2.5 py-1.5 font-mono text-[11px] text-[var(--muted)]">
                <button
                  type="button"
                  onClick={() => onOpenProjectFiles(m.path)}
                  className="truncate text-left hover:text-[var(--accent)]"
                >
                  {m.path}
                </button>
                <div className="flex shrink-0 items-center gap-1.5">
                  <a
                    href={m.url}
                    target="_blank"
                    rel="noopener noreferrer"
                    aria-label={ru ? "Открыть в браузере" : "Open in browser"}
                    title={ru ? "Открыть в браузере" : "Open in browser"}
                    className="inline-flex min-h-6 min-w-6 items-center justify-center gap-1 rounded px-1.5 py-0.5 text-[var(--text-2)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
                  >
                    <Eye className="h-3 w-3" />
                  </a>
                  <a
                    href={m.downloadUrl}
                    download={m.name}
                    aria-label={ru ? `Скачать ${m.name}` : `Download ${m.name}`}
                    className="inline-flex min-h-6 min-w-6 items-center justify-center gap-1 rounded px-1.5 py-0.5 text-[var(--text-2)] hover:bg-[var(--surface-2)] hover:text-[var(--accent)]"
                    title={ru ? "Скачать" : "Download"}
                  >
                    <Download className="h-3 w-3" />
                  </a>
                </div>
              </div>
            </div>
          ))}
        </div>
      )}

      {msg.compaction && (
        <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--text-2)]">
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs font-medium text-[var(--accent)]">
            <Minimize2 className="h-3.5 w-3.5" />
            <span>
              {ru
                ? `Контекст ${msg.compaction.mode === "auto" ? "авто-сжат" : "сжат"} (${msg.compaction.tier}): было ${msg.compaction.before_tokens.toLocaleString()}, стало ${msg.compaction.after_tokens.toLocaleString()} tok`
                : `Context ${msg.compaction.mode === "auto" ? "auto-compressed" : "compacted"} (${msg.compaction.tier}): ${msg.compaction.before_tokens.toLocaleString()} to ${msg.compaction.after_tokens.toLocaleString()} tok`}
            </span>
          </div>
        </div>
      )}

      {msg.catalog?.filters && <CatalogFilters result={msg.catalog} ru={ru} />}
      {msg.text.trim() ? (
        <div className="miyori-assistant-card px-1 py-1">
          <MarkdownView
            text={msg.text}
            streaming={isStreaming}
            lang={lang}
            onOpenArtifact={onOpenArtifact}
            onOpenWorkspaceFile={onOpenProjectFiles}
            workspaceFilePaths={stableCreatedFilePaths}
            activeProjectId={activeProjectId}
          />
        </div>
      ) : (
        !isStreaming &&
        !msg.error &&
        !(msg.tools && msg.tools.length) &&
        !msg.compaction &&
        !msg.reasoning && (
          <div className="px-1 py-1 text-xs text-[var(--muted)]">
            {t.emptyResponse}
          </div>
        )
      )}

      {createdFiles.length > 0 && !isStreaming && (
        <div className="space-y-1.5 pt-0.5">
          {createdFiles.map((f) => {
            const isSheet = /^(XLSX?|ODS|CSV|TSV)$/i.test(f.ext);
            const isDoc = /^(DOCX?|PPTX?|PDF|MD|TXT|RTF|ODT)$/i.test(f.ext);
            return (
              <div
                key={f.path}
                className="flex items-center justify-between gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--surface)] px-2.5 py-2 shadow-xs"
              >
                <button
                  type="button"
                  onClick={() => onOpenProjectFiles(f.path)}
                  className="flex min-w-0 flex-1 cursor-pointer items-center gap-2.5 text-left"
                >
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent)]">
                    {isSheet ? (
                      <FileSpreadsheet className="h-4 w-4" />
                    ) : isDoc ? (
                      <FileText className="h-4 w-4" />
                    ) : (
                      <FileCode2 className="h-4 w-4" />
                    )}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-xs font-semibold text-[var(--text)]">{f.name}</span>
                    <span className="block truncate font-mono text-[10px] text-[var(--muted)]">
                      {f.ext}
                      {f.bytes ? ` · ${formatBytes(f.bytes)}` : ""}
                    </span>
                  </span>
                </button>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => onOpenProjectFiles(f.path)}
                    aria-label={ru ? `Открыть ${f.name}` : `Open ${f.name}`}
                    className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent-soft)] px-2.5 text-xs font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
                  >
                    <Eye className="h-3.5 w-3.5 shrink-0" />
                    <span>{ru ? "Открыть" : "Open"}</span>
                  </button>
                  <a
                    href={buildDownloadUrl(f.path)}
                    download={f.name}
                    aria-label={ru ? `Скачать ${f.name}` : `Download ${f.name}`}
                    title={ru ? "Скачать файл" : "Download file"}
                    className="inline-flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] transition-colors hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  >
                    <Download className="h-3.5 w-3.5" />
                  </a>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {builtFiles && createdFiles.length === 0 && !isStreaming && (
        <button
          type="button"
          onClick={() => onOpenProjectFiles()}
          className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
        >
          <FolderArchive className="h-3.5 w-3.5" />
          <span>{t.openProjectFilesCard}</span>
        </button>
      )}

      {msg.traceId && (
        <RequestStage traceId={msg.traceId} stage={isStreaming && !msg.error ? msg.stage : undefined} ru={ru} />
      )}
      {isStreaming && !msg.error && !hasAnswerText && !msg.stage && (
        <div className="flex items-center gap-2.5 px-2 py-1 text-xs">
          <span className="miyori-breathe-dot" aria-hidden="true" />
          <span className="miyori-shimmer-text font-mono text-[12px] font-medium">
            {hasRunningTool
              ? (() => {
                  const activeTool = [...regularTools].reverse().find((tool) => tool.resultText === undefined);
                  return activeTool
                    ? `${ru ? "Выполняется" : "Running"}: ${humanToolName(activeTool.name, lang)}`
                    : t.workingStatus;
                })()
              : msg.statusNote && !/^step \d+:/i.test(msg.statusNote)
                ? msg.statusNote
                : msg.reasoning
                  ? ru
                    ? `Размышляет · ${msg.reasoning.length.toLocaleString()} симв.`
                    : `Reasoning · ${msg.reasoning.length.toLocaleString()} chars`
                  : regularTools.length > 0
                    ? `${ru ? "Шаг" : "Step"} ${regularTools.length}: ${humanToolName(regularTools[regularTools.length - 1].name, lang)}…`
                    : ru
                      ? "Генерирует ответ…"
                      : "Generating response…"}
          </span>
        </div>
      )}

      {!isStreaming && regularTools.length > 0 && (
        <details className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)]/55 text-xs text-[var(--text-2)]">
          <summary className="flex cursor-pointer select-none items-center justify-between gap-2 px-3 py-1.5 text-[12px] text-[var(--muted)] hover:text-[var(--text)]">
            <span className="truncate font-mono">
              {pluralToolSteps(regularTools.length, t)} · {humanToolName(regularTools[regularTools.length - 1].name, lang)}
            </span>
            {regularTools.some((tool) => tool.ok === false) && (
              <span className="shrink-0 rounded bg-[var(--danger)]/15 px-1.5 py-0.5 font-mono text-[10px] text-[var(--danger)]">
                {ru ? "есть ошибки" : "has errors"}
              </span>
            )}
          </summary>
          <div className="space-y-1.5 border-t border-[var(--border)] px-3 py-2">
            {regularTools.map((tool, idx) => (
              <details key={tool.id || `${tool.name}_${idx}`} className="rounded-lg border border-[var(--border)]/80 bg-[var(--surface)] px-2.5 py-1.5">
                <summary className="flex cursor-pointer select-none items-center justify-between gap-2 font-mono text-[11px]">
                  <span className="truncate text-[var(--text)]">
                    {idx + 1}. {humanToolName(tool.name, lang)}
                  </span>
                  <span className={tool.ok === false ? "shrink-0 text-[var(--danger)]" : "shrink-0 text-[var(--ok)]"}>
                    {tool.ok === false ? (ru ? "ошибка" : "error") : "ok"}
                  </span>
                </summary>
                {tool.argsText && (
                  <pre className="mt-1.5 max-h-28 overflow-auto whitespace-pre-wrap break-all rounded bg-[var(--surface-2)] p-2 font-mono text-[11px] text-[var(--muted)]">
                    {tool.argsText.slice(0, 1200)}
                  </pre>
                )}
                {tool.resultText && (
                  <pre className="mt-1.5 max-h-40 overflow-auto whitespace-pre-wrap break-words rounded bg-[var(--surface-2)] p-2 font-mono text-[11px] text-[var(--text-2)]">
                    {tool.resultText.slice(0, 2000)}
                    {tool.resultText.length > 2000 ? "\n…" : ""}
                  </pre>
                )}
              </details>
            ))}
          </div>
        </details>
      )}

      {msg.reasoning && (
        <div className="text-xs">
          <button
            type="button"
            aria-expanded={showThinkBody}
            onClick={() => {
              const next = !showThinkBody;
              setThinkUserToggled(true);
              setThinkOpen(next);
            }}
            className={`group flex w-full cursor-pointer items-center gap-2 rounded-lg px-2 py-1.5 text-left text-[13px] transition-colors duration-150 ${
              showThinkBody
                ? "bg-[var(--surface-2)]/60 text-[var(--text-2)]"
                : "text-[var(--muted)] hover:bg-[var(--surface-2)]/80 hover:text-[var(--text)]"
            }`}
          >
            {isStreaming && !hasAnswerText && <span className="miyori-breathe-dot" aria-hidden="true" />}
            <span className={isStreaming && !hasAnswerText ? "miyori-shimmer-text font-medium" : "font-normal"}>
              {t.thinkingChars} · {msg.reasoning.length.toLocaleString()} {ru ? "симв." : "chars"}
              {isStreaming && !hasAnswerText ? (ru ? " · в процессе" : " · live") : ""}
            </span>
            <ChevronRight
              className={`h-3.5 w-3.5 shrink-0 text-[var(--muted)] transition-transform duration-200 group-hover:text-[var(--text)] ${
                showThinkBody ? "rotate-90" : ""
              }`}
            />
          </button>
          <div
            className={`grid transition-[grid-template-rows,opacity] duration-200 ease-[cubic-bezier(0.23,1,0.32,1)] ${
              showThinkBody ? "grid-rows-[1fr] opacity-100" : "grid-rows-[0fr] opacity-0"
            }`}
          >
            <div className="overflow-hidden">
              <pre
                ref={thinkPreRef}
                className="ml-2 mt-1 max-h-44 overflow-y-auto whitespace-pre-wrap border-l border-[var(--border)] pl-3 py-1 font-mono text-[12px] leading-relaxed text-[var(--muted)]"
              >
                {msg.reasoning}
              </pre>
            </div>
          </div>
        </div>
      )}

      {msg.error && (
        <div
          role="alert"
          className={
            msg.stepLimitReached
              ? "flex flex-wrap items-center justify-between gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3.5 py-2.5 text-sm text-[var(--text)]"
              : "rounded-xl border border-[var(--danger)] bg-[var(--accent-soft)] px-3.5 py-2.5 text-sm text-[var(--danger)]"
          }
        >
          <span>{msg.error}</span>
          {msg.stepLimitReached && onContinueStepLimit && (
            <button
              type="button"
              disabled={isStreaming}
              onClick={onContinueStepLimit}
              className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--accent)] px-3 py-1 text-xs font-medium text-[var(--on-accent)] hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
            >
              {ru ? "Продолжить" : "Continue"}
            </button>
          )}
        </div>
      )}

      {/* Actions row */}
      <div className="flex flex-wrap items-center justify-end gap-1 px-1 text-[11px] text-[var(--muted)] sm:text-xs">
        {!isStreaming && (msg.text.trim() || msg.error) && (
          <div className="flex flex-wrap items-center gap-0.5 sm:gap-1">
            {msg.text.trim() && ttsEnabled && (
              <button
                type="button"
                onClick={toggleSpeak}
                aria-label={speaking ? (ru ? "Остановить озвучку" : "Stop reading") : ru ? "Озвучить" : "Read aloud"}
                title={speaking ? (ru ? "Стоп" : "Stop") : ru ? "Озвучить" : "Read"}
                className={`inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] hover:bg-[var(--surface-2)] sm:py-1 ${
                  speaking ? "text-[var(--accent)]" : "hover:text-[var(--text)]"
                }`}
              >
                {speaking ? <VolumeX className="h-3.5 w-3.5 sm:h-3 sm:w-3" /> : <Volume2 className="h-3.5 w-3.5 sm:h-3 sm:w-3" />}
                <span className="hidden sm:inline">{speaking ? (ru ? "Стоп" : "Stop") : ru ? "Озвучить" : "Read"}</span>
              </button>
            )}
            {msg.text.trim() && (
              <button
                type="button"
                onClick={async () => {
                  const ok = await copyText(msg.text);
                  if (ok) toast.success(String(t.copied));
                  else toast.error(ru ? "Не удалось скопировать" : "Copy failed");
                }}
                aria-label={String(t.copy)}
                title={String(t.copy)}
                className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)] sm:py-1"
              >
                <Copy className="h-3.5 w-3.5 sm:h-3 sm:w-3" />
                <span className="hidden sm:inline">{t.copy}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => onRegenerate(msg.id)}
              aria-label={String(t.regenerate)}
              title={String(t.regenerate)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)] sm:py-1"
            >
              <RefreshCw className="h-3.5 w-3.5 sm:h-3 sm:w-3" />
              <span className="hidden sm:inline">{t.regenerate}</span>
            </button>
            {msg.text.trim() && (
              <>
                <button
                  type="button"
                  onClick={() => onPinMemory(msg.text)}
                  aria-label={String(t.pinMemory)}
                  title={String(t.pinMemory)}
                  className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1.5 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)] sm:py-1"
                >
                  <BookmarkPlus className="h-3.5 w-3.5 sm:h-3 sm:w-3" />
                  <span className="hidden sm:inline">{t.pinMemory}</span>
                </button>
                <button
                  type="button"
                  onClick={() =>
                    onOpenArtifact({
                      title: "response.md",
                      language: "markdown",
                      content: msg.text,
                    })
                  }
                  aria-label={String(t.toCanvas)}
                  title={String(t.toCanvas)}
                  className="hidden cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)] sm:inline-flex"
                >
                  <Code2 className="h-3 w-3" />
                  <span>{t.toCanvas}</span>
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  );
});

interface MsgSnap {
  msg?: UiChatMessage;
  isLast: boolean;
  isStreaming: boolean;
}

const EMPTY_MSG_SNAP: MsgSnap = { msg: undefined, isLast: false, isStreaming: false };

interface ChatMsgStore {
  subscribe: (id: string, listener: () => void) => () => void;
  getSnapshot: (id: string) => MsgSnap;
  sync: (messages: UiChatMessage[], isRunning: boolean) => string[];
  notify: (changedIds: string[]) => void;
}

function createChatMsgStore(initialMessages: UiChatMessage[] = [], initialRunning = false): ChatMsgStore {
  const snaps = new Map<string, MsgSnap>();
  const listeners = new Map<string, Set<() => void>>();

  const store: ChatMsgStore = {
    subscribe(id, listener) {
      let set = listeners.get(id);
      if (!set) {
        set = new Set();
        listeners.set(id, set);
      }
      set.add(listener);
      return () => {
        const cur = listeners.get(id);
        if (!cur) return;
        cur.delete(listener);
        if (cur.size === 0) listeners.delete(id);
      };
    },
    getSnapshot(id) {
      return snaps.get(id) ?? EMPTY_MSG_SNAP;
    },
    sync(messages, isRunning) {
      const changed: string[] = [];
      const seen = new Set<string>();
      const lastIdx = messages.length - 1;
      for (let i = 0; i < messages.length; i++) {
        const m = messages[i];
        seen.add(m.id);
        const isLast = i === lastIdx;
        const isStreaming = isRunning && isLast;
        const prev = snaps.get(m.id);
        if (!prev || prev.msg !== m || prev.isLast !== isLast || prev.isStreaming !== isStreaming) {
          snaps.set(m.id, { msg: m, isLast, isStreaming });
          changed.push(m.id);
        }
      }
      for (const existingId of Array.from(snaps.keys())) {
        if (!seen.has(existingId)) {
          snaps.delete(existingId);
          changed.push(existingId);
        }
      }
      return changed;
    },
    notify(changedIds) {
      for (const id of changedIds) {
        const set = listeners.get(id);
        if (set) {
          set.forEach((fn) => fn());
        }
      }
    },
  };
  if (initialMessages.length > 0) {
    store.sync(initialMessages, initialRunning);
  }
  return store;
}

interface ChatStableContextValue {
  lang: UiLang;
  t: ReturnType<typeof dict>;
  autoExpandThinking: boolean;
  ttsEnabled: boolean;
  ttsRate: number;
  ttsVoice: string;
  activeProjectId?: string;
  updateDraft: (val: string) => void;
  onLoadMessageForEdit: (msg: UiChatMessage) => void;
  onEditResend?: (userText: string) => void;
  onRegenerate: (assistantMsgId: string) => void;
  onContinueStepLimit?: () => void;
  onPinMemory: (text: string) => void;
  onOpenArtifact: (art: ArtifactItem) => void;
  onOpenProjectFiles: (targetPath?: string) => void;
  textareaRef: React.RefObject<HTMLTextAreaElement | null>;
}

const ChatStableContext = createContext<ChatStableContextValue | null>(null);
const ChatMsgStoreContext = createContext<ChatMsgStore | null>(null);

function useMessageSnapshot(id: string): MsgSnap {
  const store = useContext(ChatMsgStoreContext);
  const subscribe = useCallback(
    (onStoreChange: () => void) => (store ? store.subscribe(id, onStoreChange) : () => {}),
    [store, id],
  );
  const getSnapshot = useCallback(
    () => (store ? store.getSnapshot(id) : EMPTY_MSG_SNAP),
    [store, id],
  );
  return useSyncExternalStore(subscribe, getSnapshot, getSnapshot);
}

const StableUserMessage = React.memo(function StableUserMessage({ id }: { id: string }) {
  const ctx = useContext(ChatStableContext);
  const snap = useMessageSnapshot(id);
  if (!ctx) return null;
  const raw = snap.msg;
  const cleanText = raw?.text || "";
  const isDeferred = !snap.isLast && !snap.isStreaming;
  return (
    <div
      className={`group mb-2.5 flex flex-col items-end gap-1 sm:mb-4 ${isDeferred ? "miyori-msg-deferred" : ""}`}
    >
      <div className="miyori-card max-w-[88%] border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-2 text-[var(--text)] sm:max-w-[85%] sm:px-4 sm:py-2.5">
        {raw?.images && raw.images.length > 0 && (
          <div className="mb-2 flex flex-wrap gap-2">
            {raw.images.map((src, idx) => (
              <img
                key={idx}
                src={src}
                alt="user upload"
                className="max-h-40 max-w-full rounded-lg border border-[var(--border)] bg-[var(--surface)]/70 p-1 object-contain"
              />
            ))}
          </div>
        )}
        {raw?.attachments && raw.attachments.length > 0 && (
          <div className="mb-2 space-y-2">
            {raw.attachments.map((att, idx) =>
              att.kind === "video" && att.preview_url ? (
                <div key={`${att.saved_name}-${idx}`} className="overflow-hidden rounded-xl border border-[var(--border)] bg-black/90">
                  <video
                    src={att.preview_url}
                    controls
                    playsInline
                    preload="metadata"
                    className="max-h-56 w-full object-contain"
                  />
                  <div className="flex items-center justify-between gap-2 bg-[var(--surface)]/90 px-2.5 py-1 font-mono text-[11px] text-[var(--muted)]">
                    <span className="truncate">{att.name}</span>
                    <span>{formatBytes(att.size)}</span>
                  </div>
                </div>
              ) : (
                <div
                  key={`${att.saved_name}-${idx}`}
                  className="inline-flex max-w-full items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)]/80 px-2.5 py-1.5 text-xs text-[var(--text)]"
                >
                  {att.kind === "video" ? (
                    <Film className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                  ) : att.kind === "audio" ? (
                    <Music className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                  ) : (
                    <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                  )}
                  <span className="truncate font-medium">{att.name}</span>
                  <span className="shrink-0 font-mono text-[10px] text-[var(--muted)]">{formatBytes(att.size)}</span>
                </div>
              ),
            )}
          </div>
        )}
        <div className="miyori-chat-prose whitespace-pre-wrap break-words text-[15px]">
          {cleanText || raw?.error || " "}
        </div>
      </div>
      <div className="flex items-center gap-1 opacity-100 transition-opacity lg:opacity-0 lg:group-hover:opacity-100 lg:group-focus-within:opacity-100">
        <button
          type="button"
          onClick={async () => {
            const ok = await copyText(cleanText);
            if (ok) toast.success(String(ctx.t.copied));
            else toast.error(ctx.lang !== "en" ? "Не удалось скопировать" : "Copy failed");
          }}
          aria-label={String(ctx.t.copy)}
          title={String(ctx.t.copy)}
          className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-[var(--muted)] hover:text-[var(--text)]"
        >
          <Copy className="h-3 w-3" />
          <span className="hidden sm:inline">{ctx.t.copy}</span>
        </button>
        <button
          type="button"
          onClick={() => {
            if (raw) ctx.onLoadMessageForEdit(raw);
            else ctx.updateDraft(cleanText);
            ctx.onEditResend?.(cleanText);
          }}
          aria-label={String(ctx.t.editResend)}
          title={String(ctx.t.editResend)}
          className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-[var(--muted)] hover:text-[var(--text)]"
        >
          <Pencil className="h-3 w-3" />
          <span className="hidden sm:inline">{ctx.t.editResend}</span>
        </button>
      </div>
    </div>
  );
});

const StableAssistantMessage = React.memo(function StableAssistantMessage({ id }: { id: string }) {
  const ctx = useContext(ChatStableContext);
  const snap = useMessageSnapshot(id);
  if (!ctx) return null;
  const raw = snap.msg;
  const isStreaming = snap.isStreaming;
  const isDeferred = !snap.isLast && !isStreaming;
  if (!raw) return null;
  return (
    <div className={`mb-3 sm:mb-4 ${isDeferred ? "miyori-msg-deferred" : ""}`}>
      <MiyoriAssistantMessage
        msg={raw}
        lang={ctx.lang}
        isStreaming={isStreaming}
        autoExpandThinking={ctx.autoExpandThinking}
        ttsEnabled={ctx.ttsEnabled}
        ttsRate={ctx.ttsRate}
        ttsVoice={ctx.ttsVoice}
        activeProjectId={ctx.activeProjectId}
        onRegenerate={ctx.onRegenerate}
        onContinueStepLimit={ctx.onContinueStepLimit}
        onPinMemory={ctx.onPinMemory}
        onOpenArtifact={ctx.onOpenArtifact}
        onOpenProjectFiles={ctx.onOpenProjectFiles}
      />
    </div>
  );
});

const SUGGESTION_AIMS: ReadonlyArray<{ x: number; y: number }> = [
  { x: -0.35, y: 0.2 },
  { x: 0.35, y: 0.2 },
  { x: -0.35, y: 0.35 },
  { x: 0.35, y: 0.35 },
];

export function ChatView(props: ChatViewProps) {
  const {
    sessionKey,
    messages,
    isRunning,
    isCompacting = false,
    models,
    selectedModel,
    onSelectModel,
    isAdmin = false,
    switchingModelId = "",
    onSwitchLocalModel,
    onContinueStepLimit,
    onOpenProvidersSettings,
    activeProject,
    ephemeralChat,
    onOpenPermissionSettings,
    queuedFollowUp,
    onQueueFollowUp,
    onSendNow,
    onSendMessage,
    onCancelRun,
    onRegenerate,
    onEditResend,
    onPinMemory,
    onOpenArtifact,
    onOpenProjectFiles,
    onSlashCommand,
  } = props;

  const {
    lang,
    thinking,
    effort,
    useOrchestrator,
    orchestratorModel,
    agentMode,
    workerModel,
    reviewModel,
    autoReviewTrigger,
    autoReviewMaxRounds,
    chatWidth,
    sendKey,
    autoScroll,
    autoExpandThinking,
    permissionMode,
    sttAutoSend,
    ttsEnabled,
    ttsRate,
    ttsVoice,
    promptHistory,
  } = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      thinking: s.thinking,
      effort: s.effort,
      useOrchestrator: s.useOrchestrator,
      orchestratorModel: s.orchestratorModel,
      agentMode: s.agentMode,
      workerModel: s.workerModel,
      reviewModel: s.reviewModel,
      autoReviewTrigger: s.autoReviewTrigger,
      autoReviewMaxRounds: s.autoReviewMaxRounds,
      chatWidth: s.chatWidth,
      sendKey: s.sendKey,
      autoScroll: s.autoScroll,
      autoExpandThinking: s.autoExpandThinking,
      permissionMode: s.permissionMode,
      sttAutoSend: s.sttAutoSend,
      ttsEnabled: s.ttsEnabled,
      ttsRate: s.ttsRate,
      ttsVoice: s.ttsVoice,
      promptHistory: s.promptHistory,
    })),
  );

  const t = useMemo(() => dict(lang), [lang]);
  const ru = lang !== "en";

  const onToggleThinking = useCallback(() => {
    const st = usePrefsStore.getState();
    st.setPref("thinking", !st.thinking);
  }, []);
  const onChangeEffort = useCallback((lv: EffortLevel) => {
    usePrefsStore.getState().setPref("effort", lv);
  }, []);
  const onChangeAgentMode = useCallback(
    (m: AgentMode) => {
      const st = usePrefsStore.getState();
      st.patchPrefs({ agentMode: m, useOrchestrator: m === "orchestrator" });
      if (isAdmin && st.orchestratorModel) {
        void api.setOrchestrator(st.orchestratorModel, m === "orchestrator").catch((err) => {
          toast.error(err instanceof Error ? err.message : ru ? "Ошибка сохранения оркестратора" : "Failed to save orchestrator");
        });
      }
    },
    [isAdmin, ru],
  );
  const onChangeOrchestratorModel = useCallback(
    (m: string) => {
      const st = usePrefsStore.getState();
      st.setPref("orchestratorModel", m);
      if (isAdmin) {
        void api.setOrchestrator(m, Boolean(m) && st.agentMode === "orchestrator").catch((err) => {
          toast.error(err instanceof Error ? err.message : ru ? "Ошибка сохранения оркестратора" : "Failed to save orchestrator");
        });
      }
    },
    [isAdmin, ru],
  );
  const onChangeWorkerModel = useCallback((m: string) => {
    usePrefsStore.getState().setPref("workerModel", m);
  }, []);
  const onChangeReviewModel = useCallback(
    (m: string) => {
      usePrefsStore.getState().setPref("reviewModel", m);
      if (isAdmin) {
        void api.setReviewModel(m).catch((err) => {
          toast.error(err instanceof Error ? err.message : ru ? "Ошибка сохранения ревьюера" : "Failed to save reviewer");
        });
      }
    },
    [isAdmin, ru],
  );
  const onChangeAutoReviewTrigger = useCallback((tr: AutoReviewTrigger) => {
    usePrefsStore.getState().setPref("autoReviewTrigger", tr);
  }, []);
  const onChangeAutoReviewMaxRounds = useCallback((r: 1 | 2 | 3) => {
    usePrefsStore.getState().setPref("autoReviewMaxRounds", r);
  }, []);
  const brand = useBrand();
  const activeModelCard = useMemo(
    () => models.find((m) => m.id === selectedModel) || null,
    [models, selectedModel],
  );
  const activeThinkingMode: ThinkingMode = activeModelCard?.thinking_mode ?? "toggle";
  const [draft, setDraft] = useState("");
  const [pendingImages, setPendingImages] = useState<string[]>([]);
  const [pendingAttachments, setPendingAttachments] = useState<ChatAttachment[]>([]);
  const [uploadingCount, setUploadingCount] = useState(0);
  const [isDragging, setIsDragging] = useState(false);
  const [annotateIndex, setAnnotateIndex] = useState<number | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [mobileToolsOpen, setMobileToolsOpen] = useState(false);
  const [agentMenuOpen, setAgentMenuOpen] = useState(false);
  const [slashIdx, setSlashIdx] = useState(0);
  const [slashDismissed, setSlashDismissed] = useState(false);
  const [showScrollBtn, setShowScrollBtn] = useState(false);
  const [listening, setListening] = useState(false);
  const [holoImpulse, setHoloImpulse] = useState(0);
  const [composerFocused, setComposerFocused] = useState(false);
  const [aimOffset, setAimOffset] = useState<{ x: number; y: number } | null>(null);
  const [flightState, setFlightState] = useState<{
    fromX: number;
    fromY: number;
    fromR: number;
    canvasSize: number;
    startScale: number;
    toX: number;
    toY: number;
    endScale: number;
  } | null>(null);
  const recognitionRef = useRef<{ stop: () => void } | null>(null);
  const voiceStartingRef = useRef(false);
  const voiceCancelledRef = useRef(false);
  const mountedRef = useRef(true);
  const sessionKeyRef = useRef(sessionKey);
  sessionKeyRef.current = sessionKey;
  const isRunningRef = useRef(isRunning);
  isRunningRef.current = isRunning;
  const isCompactingRef = useRef(isCompacting);
  isCompactingRef.current = isCompacting;
  const sttAutoSendRef = useRef(sttAutoSend);
  sttAutoSendRef.current = sttAutoSend;
  const triggerSendRef = useRef<(overrideText?: string) => Promise<void>>(async () => {});
  const fileRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const agentMenuRef = useRef<HTMLDivElement>(null);
  const historyRef = useRef<HTMLDivElement>(null);
  const mobileToolsRef = useRef<HTMLDivElement>(null);
  const heroStageWrapRef = useRef<HTMLDivElement>(null);
  const heroMetricsRef = useRef<HoloSphereMetrics | null>(null);
  const [composerOrbSlotEl, setComposerOrbSlotEl] = useState<HTMLDivElement | null>(null);
  const flightElRef = useRef<HTMLDivElement>(null);
  const lastHeroSphereRef = useRef<{ cx: number; cy: number; r: number } | null>(null);
  const pendingHeroFlightRef = useRef(false);

  const bumpHolo = useCallback(() => setHoloImpulse((n) => n + 1), []);
  const isHeroStage = messages.length === 0 && !isRunning;

  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(el.scrollHeight, 144)}px`;
  }, [draft]);

  useEffect(() => {
    if (messages.length === 0) {
      setShowScrollBtn(false);
    }
  }, [messages.length]);

  const captureFullStageOrigin = useCallback(() => {
    const wrapRect = heroStageWrapRef.current?.getBoundingClientRect();
    const m = heroMetricsRef.current;
    if (wrapRect && wrapRect.width > 0 && m && m.r > 0) {
      lastHeroSphereRef.current = {
        cx: wrapRect.left + m.cx,
        cy: wrapRect.top + m.cy,
        r: m.r,
      };
    }
  }, []);

  useEffect(() => {
    if (!isHeroStage) return;
    captureFullStageOrigin();
    const id = window.requestAnimationFrame(captureFullStageOrigin);
    return () => window.cancelAnimationFrame(id);
  }, [isHeroStage, captureFullStageOrigin, draft.length, pendingImages.length, pendingAttachments.length]);

  useLayoutEffect(() => {
    if (isHeroStage) {
      pendingHeroFlightRef.current = false;
      return;
    }
    if (!pendingHeroFlightRef.current) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      pendingHeroFlightRef.current = false;
      return;
    }
    if (!composerOrbSlotEl) return;
    pendingHeroFlightRef.current = false;
    const from = lastHeroSphereRef.current;
    const to = composerOrbSlotEl.getBoundingClientRect();
    if (!from || !to || from.r <= 0 || to.width <= 0) return;
    const canvasSize = Math.min(620, Math.max(240, Math.round(from.r / 0.34)));
    const flyBaseR = canvasSize * 0.34;
    const toR = to.width * 0.36;
    setFlightState({
      fromX: from.cx,
      fromY: from.cy,
      fromR: from.r,
      canvasSize,
      startScale: from.r / flyBaseR,
      toX: to.left + to.width / 2,
      toY: to.top + to.height / 2,
      endScale: toR / flyBaseR,
    });
  }, [isHeroStage, composerOrbSlotEl]);

  useLayoutEffect(() => {
    if (!flightState || !flightElRef.current) return;
    const el = flightElRef.current;
    const dx = flightState.toX - flightState.fromX;
    const dy = flightState.toY - flightState.fromY;
    const anim = el.animate(
      [
        { transform: `translate3d(-50%, -50%, 0) scale(${flightState.startScale})`, opacity: 1 },
        {
          transform: `translate3d(calc(-50% + ${dx}px), calc(-50% + ${dy}px), 0) scale(${flightState.endScale})`,
          opacity: 1,
        },
      ],
      { duration: 240, easing: "cubic-bezier(0.22, 1, 0.36, 1)", fill: "forwards" },
    );
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      setFlightState(null);
    };
    anim.onfinish = finish;
    const timer = window.setTimeout(finish, 280);
    return () => {
      done = true;
      window.clearTimeout(timer);
      anim.cancel();
    };
  }, [flightState]);

  useEffect(() => {
    if (!agentMenuOpen && !historyOpen && !mobileToolsOpen) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (agentMenuOpen && agentMenuRef.current && !agentMenuRef.current.contains(target)) {
        setAgentMenuOpen(false);
      }
      if (historyOpen && historyRef.current && !historyRef.current.contains(target)) {
        setHistoryOpen(false);
      }
      if (mobileToolsOpen && mobileToolsRef.current && !mobileToolsRef.current.contains(target)) {
        setMobileToolsOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setAgentMenuOpen(false);
        setHistoryOpen(false);
        setMobileToolsOpen(false);
      }
    };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [agentMenuOpen, historyOpen, mobileToolsOpen]);

  const shortModelLabel = (id: string) => {
    const clean = (id || "").trim();
    if (!clean) return ru ? "Авто" : "Auto";
    const card = models.find((m) => m.id === clean);
    const raw = card?.label || clean.replace(/^api:[^/]+\//, "");
    const parts = raw.split("·");
    return (parts[parts.length - 1] || raw).trim();
  };

  const apiModels = useMemo(() => models.filter((m) => m.id.startsWith("api:")), [models]);
  const localModels = useMemo(() => models.filter((m) => !m.id.startsWith("api:")), [models]);
  const defaultLocalId = localModels[0]?.id || "qwen4-35b-a3b";

  const switchAgentMode = (next: AgentMode) => {
    bumpHolo();
    onChangeAgentMode(next);
    if (next === "orchestrator" && !orchestratorModel && apiModels.length > 0) {
      onChangeOrchestratorModel(apiModels[0].id);
    }
    if (next === "orchestrator" && !workerModel) {
      onChangeWorkerModel(defaultLocalId);
    }
    if (next === "auto_review" && !reviewModel && apiModels.length > 0) {
      onChangeReviewModel(apiModels[0].id);
    }
  };
  const viewportRef = useRef<HTMLDivElement>(null);
  const draftRef = useRef("");
  const isNearBottomRef = useRef(true);
  const prevMsgCountRef = useRef(messages.length);
  const dragDepthRef = useRef(0);

  const draftStorageKey = `miyori-draft:${sessionKey || "new"}`;
  const draftStorageKeyRef = useRef(draftStorageKey);
  const prevDraftKeyRef = useRef(draftStorageKey);
  draftStorageKeyRef.current = draftStorageKey;

  useEffect(() => {
    try {
      const saved = localStorage.getItem(draftStorageKey) || "";
      draftRef.current = saved;
      setDraft(saved);
    } catch {
      draftRef.current = "";
      setDraft("");
    }
    if (prevDraftKeyRef.current !== draftStorageKey) {
      prevDraftKeyRef.current = draftStorageKey;
      setPendingImages([]);
      setPendingAttachments([]);
    }
  }, [draftStorageKey]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      voiceCancelledRef.current = true;
      voiceStartingRef.current = false;
      if (recognitionRef.current) {
        try {
          recognitionRef.current.stop();
        } catch {
          // ignore stop errors on unmount
        }
        recognitionRef.current = null;
      }
    };
  }, []);

  const updateDraft = useCallback((val: string) => {
    if (val !== draftRef.current) {
      setSlashDismissed(false);
      setSlashIdx(0);
    }
    draftRef.current = val;
    setDraft(val);
    try {
      const key = draftStorageKeyRef.current;
      if (val) localStorage.setItem(key, val);
      else localStorage.removeItem(key);
    } catch {
      // ignore storage quota errors
    }
  }, []);

  const loadMessageForEdit = useCallback((raw: UiChatMessage) => {
    const cleanText = raw.text === "[image]" ? "" : raw.text || "";
    updateDraft(cleanText);
    setPendingImages(raw.images ? [...raw.images] : []);
    setPendingAttachments(raw.attachments ? [...raw.attachments] : []);
    toast.info(ru ? "Сообщение загружено в поле ввода" : "Message loaded into composer");
    requestAnimationFrame(() => textareaRef.current?.focus());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ru, draftStorageKey]);

  const SLASH_COMMANDS = useMemo(
    () => [
      {
        cmd: "/build",
        desc: ru
          ? "Собрать готовый проект (файлы .html/.js/.py на сервере + превью)"
          : "Build full runnable project files on server + live preview",
        insertOnly: true,
      },
      { cmd: "/compact", desc: ru ? "Сжать историю диалога с сохранением фактов" : "Compact thread & preserve facts" },
      { cmd: "/plan", desc: ru ? "Составить пошаговый план задачи" : "Draft a step-by-step plan", insertOnly: true },
      { cmd: "/orchestrate", desc: ru ? "Переключить режим API-оркестратора" : "Toggle API orchestrator mode" },
      { cmd: "/memory", desc: ru ? "Открыть вкладку Память" : "Open Memory tab" },
      { cmd: "/export", desc: ru ? "Скачать диалог в Markdown (.md)" : "Export chat as Markdown" },
      { cmd: "/help", desc: ru ? "Показать список доступных команд" : "Show available slash commands" },
      { cmd: "/clear", desc: ru ? "Начать новый чат" : "Start a fresh chat" },
    ],
    [ru],
  );

  const slashOpen = !slashDismissed && draft.startsWith("/") && !draft.includes(" ") && !draft.includes("\n");
  const filteredSlash = useMemo(() => {
    if (!slashOpen) return [];
    const q = draft.toLowerCase();
    return SLASH_COMMANDS.filter((s) => s.cmd.startsWith(q));
  }, [slashOpen, draft, SLASH_COMMANDS]);

  const runSlashItem = (item: (typeof SLASH_COMMANDS)[number]) => {
    if (item.insertOnly) {
      updateDraft(`${item.cmd} `);
      requestAnimationFrame(() => textareaRef.current?.focus());
      return;
    }
    if (item.cmd === "/compact" && isRunning) {
      toast.info(ru ? "Дождитесь завершения ответа перед сжатием истории" : "Wait for the current turn to finish before compacting");
      return;
    }
    updateDraft("");
    onSlashCommand(item.cmd);
  };

  const msgStoreRef = useRef<ChatMsgStore | null>(null);
  if (!msgStoreRef.current) {
    msgStoreRef.current = createChatMsgStore(messages, isRunning);
  }
  useLayoutEffect(() => {
    const store = msgStoreRef.current;
    if (!store) return;
    const changed = store.sync(messages, isRunning);
    if (changed.length > 0) {
      store.notify(changed);
    }
  }, [messages, isRunning]);

  const msgDescriptorsRef = useRef<Array<{ id: string; role: UiChatMessage["role"] }>>([]);
  const messageDescriptors = useMemo(() => {
    const prev = msgDescriptorsRef.current;
    if (
      prev.length === messages.length &&
      prev.every((d, i) => d.id === messages[i].id && d.role === messages[i].role)
    ) {
      return prev;
    }
    const next = messages.map((m) => ({ id: m.id, role: m.role }));
    msgDescriptorsRef.current = next;
    return next;
  }, [messages]);

  const triggerSend = async (explicitText?: string) => {
    let raw = (explicitText !== undefined ? explicitText : draft).trim();
    const imgs = [...pendingImages];
    const atts = [...pendingAttachments];
    if (uploadingCount > 0) {
      toast.info(ru ? "Дождитесь завершения загрузки файлов…" : "Please wait for file upload to finish…");
      return;
    }
    if (!raw && imgs.length === 0 && atts.length === 0) return;

    if (raw.startsWith("/")) {
      const m = raw.match(/^(\/[a-zA-Z0-9_-]+)(?:\s+([\s\S]*))?$/);
      const head = m?.[1]?.toLowerCase() || raw.split(/\s+/)[0].toLowerCase();
      const rest = (m?.[2] || "").trim();
      if (["/compact", "/orchestrate", "/memory", "/export", "/clear", "/help"].includes(head)) {
        if (head === "/compact" && isRunning) {
          toast.info(ru ? "Дождитесь завершения ответа перед сжатием истории" : "Wait for the current turn to finish before compacting");
          return;
        }
        updateDraft("");
        onSlashCommand(head);
        return;
      }
      if (head === "/build" && rest) {
        raw = ru
          ? `Собери готовый запускаемый проект в файлах рабочей директории (при необходимости с превью .html/.js/.py) по задаче:\n\n${rest}`
          : `Build a complete runnable project in workspace files (with previewable .html/.js/.py where applicable) for:\n\n${rest}`;
      } else if (head === "/plan" && rest) {
        raw = ru
          ? `Составь подробный пошаговый план выполнения задачи (пока без внесения изменений):\n\n${rest}`
          : `Draft a clear step-by-step plan for this task (do not modify files yet):\n\n${rest}`;
      }
    }

    if (isCompacting) {
      toast.info(ru ? "Дождитесь завершения сжатия истории" : "Wait for history compaction to finish");
      return;
    }

    if (isRunning) {
      if (raw || imgs.length > 0 || atts.length > 0) {
        onQueueFollowUp(raw, imgs, atts);
        updateDraft("");
        setPendingImages([]);
        setPendingAttachments([]);
        toast.info(ru ? "Добавлено в очередь — отправится после ответа" : "Queued for next turn");
      }
      return;
    }

    if (isHeroStage) {
      captureFullStageOrigin();
      pendingHeroFlightRef.current = true;
    }
    setAimOffset(null);
    updateDraft("");
    setPendingImages([]);
    setPendingAttachments([]);
    await onSendMessage(raw, imgs, atts);
  };
  triggerSendRef.current = triggerSend;

  const captureHeroAndSend = async (prompt: string) => {
    if (isHeroStage) {
      captureFullStageOrigin();
      pendingHeroFlightRef.current = true;
    }
    setAimOffset(null);
    await onSendMessage(prompt, []);
  };

  const handleFiles = async (input: FileList | File[] | null) => {
    if (!input) return;
    const allFiles = Array.from(input);
    if (allFiles.length > 6) {
      toast.info(ru ? "Можно прикрепить не более 6 файлов за раз" : "Up to 6 files can be attached at once");
    }
    const list = allFiles.slice(0, 6);
    if (list.length === 0) return;
    const uploadSessionKey = draftStorageKey;
    bumpHolo();

    for (const f of list) {
      if (f.size > 60 * 1024 * 1024) {
        toast.error(ru ? `Файл слишком большой (лимит 60 МБ): ${f.name}` : `File too large (60 MB limit): ${f.name}`);
        continue;
      }
      if (f.type.startsWith("image/")) {
        const reader = new FileReader();
        reader.onload = () => {
          if (draftStorageKeyRef.current !== uploadSessionKey) return;
          if (typeof reader.result === "string") {
            setPendingImages((prev) => [...prev.slice(0, 5), reader.result as string]);
          }
        };
        reader.readAsDataURL(f);
        continue;
      }
      setUploadingCount((c) => c + 1);
      try {
        const uploaded = await api.uploadWorkspaceFile(f, activeProject?.id);
        if (draftStorageKeyRef.current === uploadSessionKey) {
          setPendingAttachments((prev) => [...prev.slice(0, 7), uploaded]);
        }
      } catch (err) {
        toast.error(
          `${f.name}: ${err instanceof Error ? err.message : ru ? "ошибка загрузки" : "upload failed"}`,
        );
      } finally {
        setUploadingCount((c) => Math.max(0, c - 1));
      }
    }
  };

  const handlePaste = (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    const dt = e.clipboardData;
    if (!dt) return;
    const rawFiles =
      dt.files && dt.files.length > 0
        ? Array.from(dt.files)
        : Array.from(dt.items || [])
            .filter((item) => item.kind === "file")
            .map((item) => item.getAsFile())
            .filter((f): f is File => f !== null);
    const collected: File[] = [];
    const seen = new Set<string>();
    for (const f of rawFiles) {
      const key = `${f.type}:${f.size}:${f.name}`;
      if (!seen.has(key)) {
        seen.add(key);
        collected.push(f);
      }
    }
    if (collected.length > 0) {
      e.preventDefault();
      void handleFiles(collected);
    }
  };

  const toggleVoice = async () => {
    // Barge-in: starting mic or stopping mic cancels any active speech synthesis
    stopGlobalTts();
    if (voiceStartingRef.current) {
      voiceCancelledRef.current = true;
      return;
    }
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
    const startSessionKey = sessionKeyRef.current;
    voiceStartingRef.current = true;
    voiceCancelledRef.current = false;
    try {
      const st = await fetch("/agent/api/voice/status", { credentials: "include" });
      if (!mountedRef.current || voiceCancelledRef.current) return;
      if (st.ok) {
        const info = (await st.json()) as { asr_configured?: boolean };
        if (!mountedRef.current || voiceCancelledRef.current) return;
        if (info.asr_configured && typeof MediaRecorder !== "undefined" && navigator.mediaDevices?.getUserMedia) {
          const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
          if (!mountedRef.current || voiceCancelledRef.current) {
            stream.getTracks().forEach((tr) => tr.stop());
            return;
          }
          const rec = new MediaRecorder(stream);
          const chunks: BlobPart[] = [];
          const handleObj = {
            stop: () => {
              try {
                if (rec.state !== "inactive") rec.stop();
              } catch {
                // ignore stop error
              }
              stream.getTracks().forEach((tr) => tr.stop());
            },
          };
          rec.ondataavailable = (ev) => {
            if (ev.data.size > 0) chunks.push(ev.data);
          };
          rec.onstop = async () => {
            stream.getTracks().forEach((tr) => tr.stop());
            if (mountedRef.current && recognitionRef.current === handleObj) {
              recognitionRef.current = null;
              setListening(false);
            }
            const blob = new Blob(chunks, { type: rec.mimeType || "audio/webm" });
            if (blob.size === 0 || !mountedRef.current) return;
            try {
              const res = await fetch(`/agent/api/voice/transcribe?filename=voice.webm&language=${ru ? "ru" : "en"}`, {
                method: "POST",
                credentials: "include",
                headers: {
                  "Content-Type": blob.type || "audio/webm",
                  "X-Miyori-Request": "1",
                },
                body: blob,
              });
              if (!mountedRef.current) return;
              if (res.ok) {
                const body = (await res.json()) as { text?: string };
                const said = (body.text || "").trim();
                if (said) {
                  if (sessionKeyRef.current !== startSessionKey) {
                    try {
                      const sk = `miyori-draft:${startSessionKey}`;
                      const prev = localStorage.getItem(sk) || "";
                      localStorage.setItem(sk, prev ? `${prev} ${said}` : said);
                    } catch {
                      // ignore storage quota errors
                    }
                    toast.info(ru ? "Диктовка сохранена в черновик исходного чата" : "Dictation saved to original thread draft");
                  } else if (sttAutoSendRef.current && !isRunningRef.current && !isCompactingRef.current) {
                    void triggerSendRef.current(said);
                  } else {
                    updateDraft((draftRef.current ? `${draftRef.current} ` : "") + said);
                  }
                }
              } else {
                let errDetail = `HTTP ${res.status}`;
                try {
                  const errBody = (await res.json()) as { detail?: string; error?: string };
                  if (errBody?.detail || errBody?.error) errDetail = String(errBody.detail || errBody.error);
                } catch {
                  // keep HTTP status
                }
                toast.error(ru ? `Ошибка распознавания речи: ${errDetail}` : `Speech transcription failed: ${errDetail}`);
              }
            } catch {
              toast.error(ru ? "Не удалось отправить запись на распознавание речи" : "Failed to transcribe speech");
            }
          };
          try {
            rec.start();
          } catch {
            stream.getTracks().forEach((tr) => tr.stop());
            if (mountedRef.current) setListening(false);
            toast.error(ru ? "Не удалось запустить запись с микрофона" : "Failed to start microphone recording");
            return;
          }
          recognitionRef.current = handleObj;
          setListening(true);
          return;
        }
      }
    } catch {
      if (!mountedRef.current || voiceCancelledRef.current) return;
      // Fall back to Web Speech API
    } finally {
      voiceStartingRef.current = false;
    }
    if (!mountedRef.current || voiceCancelledRef.current) return;
    const w = window as unknown as {
      SpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
        onend: () => void;
        onerror: () => void;
        start: () => void;
        stop: () => void;
      };
      webkitSpeechRecognition?: new () => {
        lang: string;
        interimResults: boolean;
        onresult: (ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void;
        onend: () => void;
        onerror: () => void;
        start: () => void;
        stop: () => void;
      };
    };
    const Rec = w.SpeechRecognition || w.webkitSpeechRecognition;
    if (!Rec) {
      toast.error(String(t.voiceUnsupported));
      return;
    }
    const rec = new Rec();
    rec.lang = ru ? "ru-RU" : "en-US";
    rec.interimResults = false;
    rec.onresult = (ev) => {
      if (!mountedRef.current) return;
      const said = Array.from(ev.results)
        .map((r) => r[0]?.transcript || "")
        .join(" ")
        .trim();
      if (said) {
        if (sessionKeyRef.current !== startSessionKey) {
          try {
            const sk = `miyori-draft:${startSessionKey}`;
            const prev = localStorage.getItem(sk) || "";
            localStorage.setItem(sk, prev ? `${prev} ${said}` : said);
          } catch {
            // ignore storage quota errors
          }
        } else if (sttAutoSendRef.current && !isRunningRef.current && !isCompactingRef.current) {
          void triggerSendRef.current(said);
        } else {
          const cur = draftRef.current;
          updateDraft((cur ? `${cur} ` : "") + said);
        }
      }
    };
    rec.onend = () => {
      if (mountedRef.current && recognitionRef.current === rec) {
        recognitionRef.current = null;
        setListening(false);
      }
    };
    rec.onerror = () => {
      if (mountedRef.current && recognitionRef.current === rec) {
        recognitionRef.current = null;
        setListening(false);
      }
    };
    try {
      rec.start();
    } catch {
      if (mountedRef.current) setListening(false);
      toast.error(String(t.voiceUnsupported));
      return;
    }
    recognitionRef.current = rec;
    setListening(true);
  };

  const scrollRafRef = useRef<number | null>(null);
  useEffect(() => {
    return () => {
      if (scrollRafRef.current !== null) {
        cancelAnimationFrame(scrollRafRef.current);
        scrollRafRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    const prevCount = prevMsgCountRef.current;
    prevMsgCountRef.current = messages.length;
    if (!autoScroll || !viewportRef.current) return;
    const addedMessage = messages.length > prevCount;
    if (!addedMessage && !(isRunning && isNearBottomRef.current)) return;
    if (addedMessage) {
      isNearBottomRef.current = true;
    }
    if (isRunning) {
      if (scrollRafRef.current === null) {
        scrollRafRef.current = requestAnimationFrame(() => {
          scrollRafRef.current = null;
          const el = viewportRef.current;
          if (el && isNearBottomRef.current) {
            el.scrollTop = el.scrollHeight;
          }
        });
      }
      return;
    }
    const el = viewportRef.current;
    el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages, autoScroll, isRunning]);

  const chatStableCtxValue = useMemo<ChatStableContextValue>(
    () => ({
      lang,
      t,
      autoExpandThinking,
      ttsEnabled,
      ttsRate,
      ttsVoice,
      activeProjectId: activeProject?.id,
      updateDraft,
      onLoadMessageForEdit: loadMessageForEdit,
      onEditResend,
      onRegenerate,
      onContinueStepLimit,
      onPinMemory,
      onOpenArtifact,
      onOpenProjectFiles,
      textareaRef,
    }),
    [
      lang,
      t,
      autoExpandThinking,
      ttsEnabled,
      ttsRate,
      ttsVoice,
      activeProject?.id,
      updateDraft,
      loadMessageForEdit,
      onEditResend,
      onRegenerate,
      onContinueStepLimit,
      onPinMemory,
      onOpenArtifact,
      onOpenProjectFiles,
    ],
  );

  const selectedOnline = Boolean(models.find((m) => m.id === selectedModel)?.online);
  const holoReaction = useMemo<HoloReaction>(
    () => ({
      impulseTick: holoImpulse,
      attentive: composerFocused || draft.trim().length > 0,
      listening,
      attracting: isDragging || uploadingCount > 0,
      aimOffset,
    }),
    [holoImpulse, composerFocused, draft, listening, isDragging, uploadingCount, aimOffset],
  );

  const hadActiveRunRef = useRef(false);
  const liveSessionKeyRef = useRef(sessionKey);
  if (liveSessionKeyRef.current !== sessionKey) {
    liveSessionKeyRef.current = sessionKey;
    hadActiveRunRef.current = isRunning;
  } else if (isRunning) {
    hadActiveRunRef.current = true;
  }

  const livePhaseAnnouncement = useMemo(() => {
    const last = messages.length > 0 ? messages[messages.length - 1] : null;
    if (!last || last.role !== "assistant") return "";
    if (!isRunning) {
      if (!hadActiveRunRef.current) return "";
      if (last.error) return ru ? "Завершено с ошибкой." : "Response finished with error.";
      return last.text.trim() ? (ru ? "Ответ готов." : "Response ready.") : "";
    }
    const activeTool = (last.tools || []).find((tool) => tool.resultText === undefined);
    if (activeTool) {
      const label = humanToolName(activeTool.name, lang);
      return ru ? `Выполняется инструмент: ${label}.` : `Running tool: ${label}.`;
    }
    if (last.text.trim()) return ru ? "Генерируется ответ." : "Generating response.";
    if (last.reasoning) return ru ? "Модель размышляет." : "Model is thinking.";
    if (last.stage) return last.stage;
    return ru ? "Подключение к модели." : "Connecting to model.";
  }, [messages, isRunning, lang, ru, sessionKey]);

  return (
    <ChatMsgStoreContext.Provider value={msgStoreRef.current}>
      <ChatStableContext.Provider value={chatStableCtxValue}>
      <div className="sr-only" aria-live="polite" aria-atomic="true">
        {livePhaseAnnouncement}
      </div>
      <div
        className="relative flex h-full min-h-0 flex-col bg-transparent"
        onDragEnter={(e) => {
          if (e.dataTransfer?.types?.includes("Files")) {
            e.preventDefault();
            dragDepthRef.current += 1;
            setIsDragging(true);
          }
        }}
        onDragOver={(e) => {
          if (e.dataTransfer?.types?.includes("Files")) {
            e.preventDefault();
            e.dataTransfer.dropEffect = "copy";
          }
        }}
        onDragLeave={() => {
          if (dragDepthRef.current > 0) dragDepthRef.current -= 1;
          if (dragDepthRef.current === 0) setIsDragging(false);
        }}
        onDrop={(e) => {
          e.preventDefault();
          dragDepthRef.current = 0;
          setIsDragging(false);
          void handleFiles(e.dataTransfer?.files ?? null);
        }}
      >
        {isDragging && (
          <div className="pointer-events-none absolute inset-3 z-40 flex flex-col items-center justify-center rounded-2xl border-2 border-dashed border-[var(--accent)] bg-[var(--surface)]/90 text-center backdrop-blur-sm">
            <Paperclip className="mb-2 h-8 w-8 text-[var(--accent)]" />
            <div className="text-sm font-semibold text-[var(--text)]">
              {ru ? "Отпустите файлы, чтобы прикрепить" : "Drop files to attach"}
            </div>
            <div className="mt-1 text-xs text-[var(--muted)]">
              {ru ? "Фото, видео (.mp4/.webm), PDF, Word, Excel и код" : "Images, videos (.mp4/.webm), PDF, Office docs & code"}
            </div>
          </div>
        )}
        {isHeroStage && (
          <div
            ref={heroStageWrapRef}
            className="absolute inset-0 z-0 overflow-hidden"
          >
            <DynamicMorphOrb
              fullStage
              centerYRatio={0.39}
              sphereMetricsRef={heroMetricsRef}
              mode={listening ? "listening" : "idle"}
              variant="hero"
              interactive
              greetOnMount
              greetKey={sessionKey}
              reaction={holoReaction}
            />
          </div>
        )}
        <div
          ref={viewportRef}
          onScroll={(e) => {
            const el = e.currentTarget;
            const dist = el.scrollHeight - el.scrollTop - el.clientHeight;
            isNearBottomRef.current = dist < 140;
            setShowScrollBtn(messages.length > 0 && dist > 180);
          }}
          className={`flex-1 overflow-y-auto px-2.5 pt-2.5 sm:px-6 sm:pt-5 ${
            isHeroStage ? "pointer-events-none relative z-10 flex flex-col pb-3 sm:pb-5" : "pb-4 sm:pb-14"
          }`}
        >
          <div
            className={`mx-auto w-full ${isHeroStage ? "mt-auto" : ""}`}
            style={{ maxWidth: `${chatWidth}px` }}
          >
            {messages.length === 0 && (
              <div className="pointer-events-auto mx-auto flex w-full max-w-2xl flex-col items-center rounded-2xl px-2 pt-3 pb-1 text-center">
                <div className="mb-2 inline-flex max-w-full items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)]/80 px-3 py-1 font-mono text-[11px] text-[var(--text-2)] backdrop-blur-md sm:text-xs">
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      selectedOnline ? "bg-[var(--ok)]" : "bg-[var(--muted)]"
                    }`}
                  />
                  <span className="truncate">
                    {activeProject
                      ? `${ru ? "Проект" : "Project"} · ${activeProject.name}${activeProject.kind === "remote" ? " (SSH)" : ""}`
                      : t.heroBadgeDefault}
                  </span>
                </div>
                <h1 className="text-xl font-semibold tracking-tight text-[var(--text)] drop-shadow-xs sm:text-3xl">
                  {activeProject ? activeProject.name : brand.brandName}
                </h1>
                <p className="mt-1 max-w-md px-2 text-xs text-[var(--muted)] sm:mt-1.5 sm:text-sm">
                  {ru ? (brand.heroSubtitleRu || t.heroSubtitle) : (brand.heroSubtitleEn || t.heroSubtitle)}
                </p>
                <div className="mt-3.5 grid w-full max-w-xl grid-cols-1 gap-2 sm:mt-4 sm:grid-cols-2">
                  {(t.suggestions as readonly string[]).map((s, idx) => (
                    <button
                      key={s}
                      type="button"
                      onMouseEnter={() => setAimOffset(SUGGESTION_AIMS[idx % SUGGESTION_AIMS.length])}
                      onMouseLeave={() => setAimOffset(null)}
                      onClick={() => void captureHeroAndSend(s)}
                      className={`miyori-card cursor-pointer border border-[var(--border)]/85 bg-[var(--surface)]/74 px-3 py-2 text-left text-xs text-[var(--text-2)] backdrop-blur-md transition-colors hover:border-[var(--accent)] hover:bg-[var(--surface)]/92 hover:text-[var(--text)] sm:px-3.5 sm:py-2.5 ${
                        idx >= 2 ? "hidden sm:block" : ""
                      }`}
                    >
                      <span className="line-clamp-2">{s}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {messageDescriptors.map((item) =>
              item.role === "user" ? (
                <StableUserMessage key={item.id} id={item.id} />
              ) : (
                <StableAssistantMessage key={item.id} id={item.id} />
              ),
            )}
          </div>
        </div>

        {/* Unified Composer */}
        <div className="relative z-20 px-2.5 pb-[max(8px,env(safe-area-inset-bottom))] pt-1 sm:px-6 sm:pb-[calc(12px+env(safe-area-inset-bottom))] sm:pt-2">
          {/* Scroll-to-bottom floating pill (only when thread is scrolled up) */}
          {showScrollBtn && messages.length > 0 && (
            <button
              type="button"
              aria-label={String(t.scrollLatest)}
              onClick={() => viewportRef.current?.scrollTo({ top: viewportRef.current.scrollHeight, behavior: "smooth" })}
              className="absolute -top-9 left-1/2 z-20 inline-flex -translate-x-1/2 cursor-pointer items-center gap-1.5 rounded-full border border-[var(--accent-border)] bg-[var(--surface)]/95 px-3 py-1 text-xs font-medium text-[var(--accent)] shadow-md backdrop-blur-sm transition-colors hover:border-[var(--accent)]"
            >
              <ListEnd className="h-3.5 w-3.5" />
              <span>{isRunning ? t.workingStatus : t.scrollLatest}</span>
            </button>
          )}

          <div className="relative mx-auto w-full" style={{ maxWidth: `${chatWidth}px` }}>
            {props.catalogUrl && (
              <CatalogStatus key={selectedModel} model={selectedModel} url={props.catalogUrl} ru={ru} />
            )}
            {/* Queued follow-up pill */}
            {queuedFollowUp && (
              <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs">
                <span className="truncate text-[var(--text)]">
                  <strong className="text-[var(--accent)]">{t.queuedBadge}:</strong> {queuedFollowUp}
                </span>
                <div className="flex shrink-0 items-center gap-1.5">
                  {onSendNow && (
                    <button
                      type="button"
                      onClick={() => onSendNow()}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 py-1 text-[11px] font-medium text-[var(--on-accent)] hover:bg-[var(--accent-hover)]"
                    >
                      <Zap className="h-3 w-3" />
                      <span>{ru ? "Отправить сейчас" : "Send now"}</span>
                    </button>
                  )}
                  <button
                    type="button"
                    onClick={() => onQueueFollowUp("")}
                    aria-label={ru ? "Убрать из очереди" : "Remove from queue"}
                    className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            )}

            {/* Slash command palette */}
            {filteredSlash.length > 0 && (
              <div
                role="listbox"
                aria-label={ru ? "Слэш-команды" : "Slash commands"}
                className="absolute bottom-full left-0 right-0 z-30 mb-2 overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] shadow-xl"
              >
                {filteredSlash.map((item, idx) => (
                  <button
                    key={item.cmd}
                    type="button"
                    role="option"
                    aria-selected={idx === slashIdx}
                    onMouseEnter={() => setSlashIdx(idx)}
                    onClick={() => runSlashItem(item)}
                    className={`flex w-full cursor-pointer items-center justify-between gap-3 border-b border-[var(--border)] px-3.5 py-2 text-left text-xs last:border-b-0 ${
                      idx === slashIdx ? "bg-[var(--accent-soft)]" : "hover:bg-[var(--surface-2)]"
                    }`}
                  >
                    <span className="font-mono font-semibold text-[var(--accent)]">{item.cmd}</span>
                    <span className="truncate text-[var(--text-2)]">{item.desc}</span>
                  </button>
                ))}
              </div>
            )}

            {/* Prompt History Popover */}
            {historyOpen && (
              <div ref={historyRef} className="miyori-pop-up-left absolute bottom-full left-0 z-30 mb-2 w-80 max-w-full rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-2 shadow-xl">
                <div className="mb-1 flex items-center justify-between px-2 text-xs font-medium text-[var(--muted)]">
                  <span>{ru ? "Недавние запросы" : "Prompt history"}</span>
                  <button
                    type="button"
                    aria-label={ru ? "Закрыть историю запросов" : "Close prompt history"}
                    onClick={() => setHistoryOpen(false)}
                    className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--text)]"
                  >
                    <X className="h-3.5 w-3.5" />
                  </button>
                </div>
                {promptHistory.length === 0 ? (
                  <div className="px-2 py-2 text-xs text-[var(--muted)]">{t.historyEmpty}</div>
                ) : (
                  <div className="max-h-48 space-y-1 overflow-y-auto">
                    {promptHistory.map((h, i) => (
                      <button
                        key={i}
                        type="button"
                        onClick={() => {
                          updateDraft(h);
                          setHistoryOpen(false);
                        }}
                        className="w-full cursor-pointer truncate rounded-lg px-2 py-1.5 text-left text-xs text-[var(--text-2)] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
                      >
                        {h}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            {/* Pending Attachments (videos, documents, audio) */}
            {(pendingAttachments.length > 0 || uploadingCount > 0) && (
              <div className="mb-2 flex flex-wrap gap-1.5">
                {pendingAttachments.map((att, idx) => (
                  <div
                    key={`${att.saved_name}-${idx}`}
                    className="inline-flex max-w-full items-center gap-1.5 rounded-xl border border-[var(--accent-border)] bg-[var(--surface)] px-2.5 py-1 text-xs text-[var(--text)] shadow-xs"
                  >
                    {att.kind === "video" ? (
                      <Film className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                    ) : att.kind === "audio" ? (
                      <Music className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                    ) : (
                      <FileText className="h-3.5 w-3.5 shrink-0 text-[var(--accent)]" />
                    )}
                    <span className="max-w-[180px] truncate font-medium" title={att.workspace_path}>
                      {att.name}
                    </span>
                    <span className="font-mono text-[10px] text-[var(--muted)]">{formatBytes(att.size)}</span>
                    <button
                      type="button"
                      onClick={() => setPendingAttachments((p) => p.filter((_, i) => i !== idx))}
                      className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-full p-0.5 text-[var(--muted)] hover:text-[var(--danger)]"
                      aria-label={ru ? "Убрать файл" : "Remove file"}
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
                {uploadingCount > 0 && (
                  <div className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-1 text-xs text-[var(--muted)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--accent)]" />
                    <span>{ru ? "Загрузка файла…" : "Uploading…"}</span>
                  </div>
                )}
              </div>
            )}

            {/* Pending Images with Rudex Annotator trigger */}
            {pendingImages.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-2">
                {pendingImages.map((src, i) => (
                  <div key={i} className="group relative">
                    <img
                      src={src}
                      alt="attachment preview"
                      className="h-16 w-16 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-0.5 object-contain"
                    />
                    <button
                      type="button"
                      aria-label={String(t.annotateImage)}
                      title={String(t.annotateImage)}
                      onClick={() => setAnnotateIndex(i)}
                      className="absolute bottom-1 left-1 inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded bg-black/75 p-1 text-white hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      aria-label={ru ? "Убрать изображение" : "Remove image"}
                      onClick={() => setPendingImages((p) => p.filter((_, idx) => idx !== i))}
                      className="absolute -right-1.5 -top-1.5 inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded-full bg-[var(--text)] p-0.5 text-[var(--surface)]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <div className="@container miyori-card miyori-composer-box border border-[var(--border-strong)] bg-[var(--surface)] p-2 shadow-sm transition-colors focus-within:border-[var(--accent)] sm:p-2.5">
              {!isHeroStage && (
                <DynamicHoloProgressBar
                  embedded
                  orbSlotRef={setComposerOrbSlotEl}
                  orbHidden={Boolean(flightState)}
                  reaction={holoReaction}
                  activeMsg={messages.length > 0 && messages[messages.length - 1]?.role === "assistant" ? messages[messages.length - 1] : null}
                  lang={lang}
                  isRunning={isRunning}
                />
              )}
              {/* Top status & full-width model strip (prevents crowded/clipped dropdown on phones) */}
              <div className="mb-1 flex flex-wrap items-center justify-between gap-1.5 border-b border-[var(--border)]/70 pb-1 sm:mb-1.5 sm:pb-1.5">
                <ModelPicker
                  lang={lang}
                  models={models}
                  selectedModel={selectedModel}
                  isAdmin={isAdmin}
                  switchingModelId={switchingModelId}
                  onSelectModel={(m) => {
                    bumpHolo();
                    onSelectModel(m);
                  }}
                  onSwitchLocalModel={onSwitchLocalModel || (async () => {})}
                />

                <div className="flex shrink-0 flex-wrap items-center gap-1">
                  {/* Agent Mode / Orchestrator / Auto-Review Popover */}
                  <div ref={agentMenuRef} className="relative">
                    <button
                      type="button"
                      aria-expanded={agentMenuOpen}
                      onClick={() => {
                        bumpHolo();
                        setAgentMenuOpen((v) => !v);
                      }}
                      className={`inline-flex h-7 cursor-pointer items-center gap-1 rounded-lg border px-2 text-[11px] font-medium transition-colors ${
                        agentMode === "orchestrator"
                          ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : agentMode === "auto_review"
                            ? "border-[var(--ok)]/60 bg-[var(--ok)]/10 text-[var(--ok)]"
                            : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                      }`}
                      title={ru ? "Режим агента: Обычный / Оркестратор / Авто-ревью" : "Agent Mode"}
                    >
                      {agentMode === "auto_review" ? (
                        <ShieldCheck className="h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <GitBranch className="h-3.5 w-3.5 shrink-0" />
                      )}
                      <span className="sm:hidden">
                        {agentMode === "orchestrator"
                          ? ru
                            ? "Оркестратор"
                            : "Orchestrator"
                          : agentMode === "auto_review"
                            ? ru
                              ? "Авто-ревью"
                              : "Auto-Review"
                            : ru
                              ? "Обычный"
                              : "Direct"}
                      </span>
                      <span className="hidden max-w-[190px] truncate sm:inline">
                        {agentMode === "orchestrator"
                          ? `${ru ? "Оркестратор" : "Orchestrator"}: ${shortModelLabel(orchestratorModel)} · ${shortModelLabel(workerModel || defaultLocalId)}`
                          : agentMode === "auto_review"
                            ? `${ru ? "Авто-ревью" : "Auto-Review"}: ${shortModelLabel(selectedModel)} · ${shortModelLabel(reviewModel)}`
                            : ru
                              ? "Обычный"
                              : "Direct"}
                      </span>
                    </button>

                    {agentMenuOpen && (
                      <div className="miyori-pop-up-right fixed inset-x-3 bottom-20 z-50 max-h-[70dvh] w-auto overflow-y-auto overscroll-contain rounded-2xl border border-[var(--border-strong)] bg-[var(--surface)] p-3 text-xs shadow-2xl sm:absolute sm:inset-x-auto sm:bottom-full sm:right-0 sm:mb-2 sm:w-80 sm:max-w-[92vw]">
                        <div className="mb-2 flex items-center justify-between">
                          <span className="font-semibold text-[var(--text)]">
                            {ru ? "Режим работы агента" : "Agent Mode"}
                          </span>
                          <button
                            type="button"
                            aria-label={ru ? "Закрыть меню режима агента" : "Close agent mode menu"}
                            onClick={() => setAgentMenuOpen(false)}
                            className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-0.5 text-[var(--muted)] hover:text-[var(--text)]"
                          >
                            <X className="h-3.5 w-3.5" />
                          </button>
                        </div>

                        <div className="grid grid-cols-3 gap-1 rounded-xl bg-[var(--surface-2)] p-1">
                          {(
                            [
                              ["direct", ru ? "Обычный" : "Direct"],
                              ["orchestrator", ru ? "Оркестратор" : "Orchestrator"],
                              ["auto_review", ru ? "Авто-ревью" : "Auto-Review"],
                            ] as const
                          ).map(([id, label]) => (
                            <button
                              key={id}
                              type="button"
                              onClick={() => switchAgentMode(id)}
                              className={`cursor-pointer rounded-lg px-2 py-1.5 text-[11px] font-medium transition-colors ${
                                agentMode === id
                                  ? "bg-[var(--surface)] text-[var(--accent)] shadow-xs"
                                  : "text-[var(--muted)] hover:text-[var(--text)]"
                              }`}
                            >
                              {label}
                            </button>
                          ))}
                        </div>

                        {agentMode === "direct" && (
                          <p className="mt-2.5 text-[11px] leading-relaxed text-[var(--muted)]">
                            {ru
                              ? "Выбранная модель отвечает напрямую и сама вызывает инструменты без субагентов и пост-ревью."
                              : "The selected model handles the turn directly with tools."}
                          </p>
                        )}

                        {agentMode === "orchestrator" && (
                          <div className="mt-2.5 space-y-2">
                            <div className="rounded-lg border border-[var(--accent-border)] bg-[var(--accent-soft)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--accent)]">
                              {ru
                                ? "Лид (план) · Субагент (файлы, Shell, MCP)"
                                : "Lead (plan) · Subagent (files, Shell, MCP)"}
                            </div>
                            <label className="block space-y-1">
                              <span className="text-[11px] text-[var(--muted)]">
                                {ru ? "Оркестратор (Лид)" : "Orchestrator (Lead)"}
                              </span>
                              <select
                                value={orchestratorModel}
                                disabled={!isAdmin}
                                onChange={(e) => onChangeOrchestratorModel(e.target.value)}
                                className="h-8 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text)] disabled:opacity-50"
                              >
                                <option value="">{ru ? "— Выберите модель —" : "— Select model —"}</option>
                                {models.map((m) => (
                                  <option key={m.id} value={m.id}>
                                    {m.label}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <label className="block space-y-1">
                              <span className="text-[11px] text-[var(--muted)]">
                                {ru ? "Субагент (Воркер)" : "Subagent (Worker)"}
                              </span>
                              <select
                                value={workerModel || defaultLocalId}
                                onChange={(e) => onChangeWorkerModel(e.target.value)}
                                className="h-8 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text)]"
                              >
                                {models.map((m) => (
                                  <option key={m.id} value={m.id}>
                                    {m.label}
                                  </option>
                                ))}
                              </select>
                            </label>
                          </div>
                        )}

                        {agentMode === "auto_review" && (
                          <div className="mt-2.5 space-y-2">
                            <div className="rounded-lg border border-[var(--ok)]/40 bg-[var(--ok)]/10 px-2.5 py-1.5 text-[11px] font-medium text-[var(--ok)]">
                              {ru
                                ? "Исполнитель · Ревьюер · Исправления"
                                : "Worker · Reviewer · Fixes"}
                            </div>
                            <label className="block space-y-1">
                              <span className="text-[11px] text-[var(--muted)]">
                                {ru ? "Модель-ревьюер" : "Reviewer model"}
                              </span>
                              <select
                                value={reviewModel}
                                disabled={!isAdmin}
                                onChange={(e) => onChangeReviewModel(e.target.value)}
                                className="h-8 w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text)] disabled:opacity-50"
                              >
                                <option value="">{ru ? "— Выберите ревьюера —" : "— Select reviewer —"}</option>
                                {models.map((m) => (
                                  <option key={m.id} value={m.id}>
                                    {m.label}
                                  </option>
                                ))}
                              </select>
                            </label>
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[11px] text-[var(--muted)]">{ru ? "Запуск:" : "Trigger:"}</span>
                              <div className="flex rounded-lg bg-[var(--surface-2)] p-0.5 text-[11px]">
                                <button
                                  type="button"
                                  onClick={() => onChangeAutoReviewTrigger("after_edits")}
                                  className={`cursor-pointer rounded-md px-2 py-0.5 ${
                                    autoReviewTrigger === "after_edits"
                                      ? "bg-[var(--surface)] text-[var(--accent)] font-medium"
                                      : "text-[var(--muted)]"
                                  }`}
                                >
                                  {ru ? "После правок" : "After edits"}
                                </button>
                                <button
                                  type="button"
                                  onClick={() => onChangeAutoReviewTrigger("always")}
                                  className={`cursor-pointer rounded-md px-2 py-0.5 ${
                                    autoReviewTrigger === "always"
                                      ? "bg-[var(--surface)] text-[var(--accent)] font-medium"
                                      : "text-[var(--muted)]"
                                  }`}
                                >
                                  {ru ? "Всегда" : "Always"}
                                </button>
                              </div>
                            </div>
                            <div className="flex items-center justify-between gap-2">
                              <span className="text-[11px] text-[var(--muted)]">{ru ? "Макс. кругов:" : "Max rounds:"}</span>
                              <div className="flex rounded-lg bg-[var(--surface-2)] p-0.5 text-[11px]">
                                {([1, 2, 3] as const).map((r) => (
                                  <button
                                    key={r}
                                    type="button"
                                    onClick={() => onChangeAutoReviewMaxRounds(r)}
                                    className={`cursor-pointer rounded-md px-2 py-0.5 ${
                                      autoReviewMaxRounds === r
                                        ? "bg-[var(--surface)] text-[var(--accent)] font-medium"
                                        : "text-[var(--muted)]"
                                    }`}
                                  >
                                    {r} {ru ? (r === 1 ? "круг" : "круга") : r === 1 ? "round" : "rounds"}
                                  </button>
                                ))}
                              </div>
                            </div>
                          </div>
                        )}

                        <div className="mt-2.5 border-t border-[var(--border)] pt-2">
                          <button
                            type="button"
                            onClick={() => {
                              setAgentMenuOpen(false);
                              onOpenProvidersSettings();
                            }}
                            className="cursor-pointer rounded-md px-1.5 py-0.5 text-[11px] font-medium text-[var(--accent)] transition-colors hover:bg-[var(--accent-soft)]"
                          >
                            {ru ? "Настроить API-провайдеры…" : "Configure API providers…"}
                          </button>
                        </div>
                      </div>
                    )}
                  </div>

                  {ephemeralChat && (
                    <span className="inline-flex items-center gap-1 rounded-md border border-[var(--accent-border)] bg-[var(--accent-soft)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--accent)]">
                      <Ghost className="h-3 w-3" />
                      <span>{ru ? "Временный" : "Incognito"}</span>
                    </span>
                  )}
                  {permissionMode === "ask" && (
                    <button
                      type="button"
                      onClick={onOpenPermissionSettings}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--warn)]/50 bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--warn)]"
                    >
                      <Shield className="h-3 w-3" />
                      <span>{ru ? "Подтверждение" : "Ask Mode"}</span>
                    </button>
                  )}
                  {permissionMode === "safe_read" && (
                    <button
                      type="button"
                      onClick={onOpenPermissionSettings}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--warn)]/50 bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--warn)]"
                    >
                      <Lock className="h-3 w-3" />
                      <span>{ru ? "Только чтение" : "Read-Only"}</span>
                    </button>
                  )}
                  {permissionMode === "no_shell" && (
                    <button
                      type="button"
                      onClick={onOpenPermissionSettings}
                      className="inline-flex cursor-pointer items-center gap-1 rounded-md border border-[var(--warn)]/50 bg-[var(--surface-2)] px-1.5 py-0.5 text-[10px] font-medium text-[var(--warn)]"
                    >
                      <Shield className="h-3 w-3" />
                      <span>{ru ? "Без shell" : "No-Shell"}</span>
                    </button>
                  )}
                  {useOrchestrator && orchestratorModel && (
                    <span
                      title={orchestratorModel}
                      className="inline-flex items-center gap-1 rounded-md border border-[var(--accent-border)] bg-[var(--accent-soft)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--accent)]"
                    >
                      <SlidersHorizontal className="h-3 w-3" />
                      <span className="hidden sm:inline">{t.orchestratorActive}</span>
                    </span>
                  )}
                </div>
              </div>

              <textarea
                ref={textareaRef}
                aria-label={ru ? `Сообщение для ${brand.agentNameRu}` : `Message for ${brand.agentNameEn}`}
                value={draft}
                onFocus={() => setComposerFocused(true)}
                onBlur={() => setComposerFocused(false)}
                onChange={(e) => updateDraft(e.target.value)}
                onKeyDown={(e) => {
                  if (e.nativeEvent.isComposing || e.keyCode === 229) return;
                  if (filteredSlash.length > 0) {
                    if (e.key === "ArrowDown") {
                      e.preventDefault();
                      setSlashIdx((i) => (i + 1) % filteredSlash.length);
                      return;
                    }
                    if (e.key === "ArrowUp") {
                      e.preventDefault();
                      setSlashIdx((i) => (i - 1 + filteredSlash.length) % filteredSlash.length);
                      return;
                    }
                    if (e.key === "Escape") {
                      e.preventDefault();
                      setSlashDismissed(true);
                      return;
                    }
                    if (e.key === "Tab") {
                      e.preventDefault();
                      const picked = filteredSlash[slashIdx % filteredSlash.length];
                      if (picked) {
                        updateDraft(`${picked.cmd} `);
                        setSlashDismissed(true);
                      }
                      return;
                    }
                    if (e.key === "Enter" && !e.shiftKey) {
                      e.preventDefault();
                      const picked = filteredSlash[slashIdx % filteredSlash.length];
                      if (picked) runSlashItem(picked);
                      return;
                    }
                  }
                  if (e.key === "Enter") {
                    if (sendKey === "ctrl_enter") {
                      if (e.ctrlKey || e.metaKey) {
                        e.preventDefault();
                        void triggerSend();
                      }
                    } else if (!e.shiftKey) {
                      e.preventDefault();
                      void triggerSend();
                    }
                  }
                }}
                onPaste={handlePaste}
                rows={1}
                placeholder={
                  sendKey === "ctrl_enter"
                    ? ru
                      ? `Напишите ${brand.agentNameDativeRu}… (Ctrl+Enter, / команды)`
                      : `Message ${brand.agentNameEn}… (Ctrl+Enter, / commands)`
                    : ru
                      ? `Напишите ${brand.agentNameDativeRu}… (/ команды)`
                      : `Message ${brand.agentNameEn}… (/ commands)`
                }
                className="max-h-36 min-h-[36px] w-full resize-none rounded-lg bg-transparent px-1.5 py-1 text-[16px] leading-snug text-[var(--text)] placeholder:text-[var(--muted)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:min-h-[44px] sm:text-[15px]"
              />

              {/* Responsive bottom action bar (compacts cleanly when side drawer narrows chat) */}
              <div className="relative mt-1 flex flex-wrap items-center justify-between gap-1.5 border-t border-[var(--border)] pt-1.5 sm:mt-1.5 sm:pt-2">
                <div className="flex min-w-0 flex-1 flex-wrap items-center gap-1 sm:gap-1.5">
                  <input
                    ref={fileRef}
                    type="file"
                    accept="image/*,video/*,audio/*,.pdf,.doc,.docx,.xls,.xlsx,.ppt,.pptx,.odt,.ods,.rtf,.csv,.tsv,.txt,.md,.json,.xml,.yaml,.yml,.py,.js,.ts,.tsx,.jsx,.html,.css,.sql,.zip"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      void handleFiles(e.target.files);
                      e.currentTarget.value = "";
                    }}
                  />
                  <button
                    type="button"
                    aria-label={ru ? "Прикрепить файл" : "Attach file"}
                    onClick={() => fileRef.current?.click()}
                    title={
                      ru
                        ? "Прикрепить фото, видео (.mp4) или документ (или перетащите / Ctrl+V)"
                        : "Attach photo, video (.mp4), or document (or drag / Ctrl+V)"
                    }
                    className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  >
                    <Paperclip className="h-4 w-4" />
                  </button>

                  <button
                    type="button"
                    aria-label={listening ? String(t.voiceStop) : String(t.voiceStart)}
                    onClick={toggleVoice}
                    title={listening ? String(t.voiceStop) : String(t.voiceStart)}
                    className={`inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border ${
                      listening
                        ? "border-[var(--danger)] bg-[var(--accent-soft)] text-[var(--danger)]"
                        : "border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)]"
                    }`}
                  >
                    {listening ? <MicOff className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
                  </button>

                  {/* Thinking mode control: toggleable button, always-on badge, or hidden */}
                  {activeThinkingMode === "toggle" && (
                    <button
                      type="button"
                      aria-pressed={thinking}
                      aria-label={String(t.thinkingLabel)}
                      onClick={() => {
                        bumpHolo();
                        onToggleThinking();
                      }}
                      title={thinking ? String(t.thinkingOnTitle) : String(t.thinkingOffTitle)}
                      className={`inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors sm:px-2.5 ${
                        thinking
                          ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                          : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                      }`}
                    >
                      <Brain className="h-3.5 w-3.5 shrink-0" />
                      <span className="hidden @sm:inline">{t.thinkingLabel}</span>
                    </button>
                  )}
                  {activeThinkingMode === "always" && (
                    <span
                      role="status"
                      title={String(t.thinkingAlwaysTitle)}
                      aria-label={String(t.thinkingAlwaysTitle)}
                      className="inline-flex h-8 shrink-0 cursor-default select-none items-center gap-1 rounded-lg border border-[var(--accent)]/40 bg-[var(--accent-soft)]/60 px-2 text-xs font-medium text-[var(--accent)] sm:px-2.5"
                    >
                      <Brain className="h-3.5 w-3.5 shrink-0" />
                      <span className="hidden @sm:inline">{t.thinkingAlwaysLabel}</span>
                    </span>
                  )}

                  {/* Effort selector */}
                  <div className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-1.5 text-xs text-[var(--text-2)] sm:px-2">
                    <Zap className="h-3 w-3 shrink-0 text-[var(--accent)]" />
                    <select
                      aria-label={String(t.effortLabel)}
                      value={effort}
                      onChange={(e) => {
                        bumpHolo();
                        onChangeEffort(e.target.value as EffortLevel);
                      }}
                      className="cursor-pointer rounded bg-transparent text-xs text-[var(--text)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
                    >
                      {(["low", "medium", "high", "max"] as EffortLevel[]).map((lv) => (
                        <option key={lv} value={lv} className="bg-[var(--surface)] text-[var(--text)]">
                          {effortLabel(lv, lang)}
                        </option>
                      ))}
                    </select>
                  </div>

                  {/* Desktop History & Files */}
                  <button
                    type="button"
                    aria-label={String(t.historyBtn)}
                    aria-expanded={historyOpen}
                    onClick={() => setHistoryOpen((v) => !v)}
                    title={String(t.historyBtn)}
                    className="hidden h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] @sm:inline-flex"
                  >
                    <History className="h-3.5 w-3.5" />
                  </button>

                  <button
                    type="button"
                    onClick={() => onOpenProjectFiles()}
                    title={String(t.filesDrawerBtn)}
                    className="hidden h-8 shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] px-2 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)] @sm:inline-flex"
                  >
                    <FolderArchive className="h-3.5 w-3.5" />
                    <span className="hidden @md:inline">{ru ? "Файлы" : "Files"}</span>
                  </button>

                  {/* Compact mobile / narrow-pane overflow menu for History & Files */}
                  <button
                    type="button"
                    onClick={() => setMobileToolsOpen((v) => !v)}
                    aria-label={ru ? "Дополнительно" : "More tools"}
                    className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] @sm:hidden"
                  >
                    <MoreHorizontal className="h-4 w-4" />
                  </button>
                </div>

                {mobileToolsOpen && (
                  <div ref={mobileToolsRef} className="miyori-pop-up-left absolute bottom-full left-0 z-30 mb-2 w-48 rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-1 shadow-xl @sm:hidden">
                    <button
                      type="button"
                      onClick={() => {
                        setMobileToolsOpen(false);
                        setHistoryOpen((v) => !v);
                      }}
                      className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs text-[var(--text)] hover:bg-[var(--surface-2)]"
                    >
                      <History className="h-3.5 w-3.5 text-[var(--accent)]" />
                      <span>{t.historyBtn}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => {
                        setMobileToolsOpen(false);
                        onOpenProjectFiles();
                      }}
                      className="flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs text-[var(--text)] hover:bg-[var(--surface-2)]"
                    >
                      <FolderArchive className="h-3.5 w-3.5 text-[var(--accent)]" />
                      <span>{t.filesDrawerBtn}</span>
                    </button>
                  </div>
                )}

                <div className="ml-auto flex shrink-0 items-center gap-1.5">
                  {isRunning ? (
                    <>
                      {(draft.trim() || pendingImages.length > 0 || pendingAttachments.length > 0) && (
                        <>
                          <button
                            type="button"
                            aria-label={String(t.queueBtn)}
                            onClick={() => void triggerSend()}
                            className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--accent)] bg-[var(--accent-soft)] px-2 text-xs font-medium text-[var(--accent)] @sm:px-2.5"
                          >
                            <ListPlus className="h-3.5 w-3.5" />
                            <span className="hidden @sm:inline">{t.queueBtn}</span>
                          </button>
                          {onSendNow && (
                            <button
                              type="button"
                              aria-label={ru ? "Отправить сейчас" : "Send now"}
                              onClick={() => {
                                const txt = draft.trim();
                                const imgs = [...pendingImages];
                                const atts = [...pendingAttachments];
                                if (!txt && imgs.length === 0 && atts.length === 0) return;
                                updateDraft("");
                                setPendingImages([]);
                                setPendingAttachments([]);
                                onSendNow(txt, imgs, atts);
                              }}
                              className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2 text-xs font-medium text-[var(--on-accent)] transition-transform duration-100 hover:bg-[var(--accent-hover)] active:scale-[0.97] @sm:px-2.5"
                            >
                              <Zap className="h-3.5 w-3.5" />
                              <span className="hidden @sm:inline">{ru ? "Сейчас" : "Now"}</span>
                            </button>
                          )}
                        </>
                      )}
                      <button
                        type="button"
                        aria-label={String(t.stopBtn)}
                        onClick={onCancelRun}
                        className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 text-xs font-medium text-[var(--on-accent)] transition-transform duration-100 hover:bg-[var(--accent-hover)] active:scale-[0.97] @sm:px-3"
                      >
                        <Square className="h-3.5 w-3.5 fill-current" />
                        <span className="hidden @sm:inline">{t.stopBtn}</span>
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      aria-label={String(t.sendBtn)}
                      disabled={
                        isCompacting ||
                        uploadingCount > 0 ||
                        (!draft.trim() && pendingImages.length === 0 && pendingAttachments.length === 0)
                      }
                      onClick={() => void triggerSend()}
                      className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 text-xs font-medium text-[var(--on-accent)] transition-transform duration-100 hover:bg-[var(--accent-hover)] active:scale-[0.97] disabled:opacity-45 disabled:active:scale-100 @sm:px-3.5"
                    >
                      <Send className="h-3.5 w-3.5" />
                      <span className="hidden @sm:inline">{t.sendBtn}</span>
                    </button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* Seamless FLIP glide overlay from Full-Page Hero Sphere to Composer Progress Bar */}
      {flightState && (
        <div
          ref={flightElRef}
          aria-hidden="true"
          style={{
            left: flightState.fromX,
            top: flightState.fromY,
            width: flightState.canvasSize,
            height: flightState.canvasSize,
            transformOrigin: "center center",
          }}
          className="pointer-events-none fixed z-50 flex items-center justify-center"
        >
          <DynamicMorphOrb
            mode="solving"
            size={flightState.canvasSize}
            variant="hero"
            interactive={false}
          />
        </div>
      )}

      {annotateIndex !== null && (
        <ImageAnnotatorModal
          open={true}
          src={pendingImages[annotateIndex] || ""}
          lang={lang}
          onClose={() => setAnnotateIndex(null)}
          onSave={(editedUrl) => {
            setPendingImages((prev) => prev.map((item, idx) => (idx === annotateIndex ? editedUrl : item)));
          }}
        />
      )}
      </ChatStableContext.Provider>
    </ChatMsgStoreContext.Provider>
  );
}
