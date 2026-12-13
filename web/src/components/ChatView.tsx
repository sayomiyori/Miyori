"use client";

import React, { useEffect, useMemo, useRef, useState } from "react";
import {
  AssistantRuntimeProvider,
  ComposerPrimitive,
  MessagePrimitive,
  ThreadPrimitive,
  useAuiState,
  useExternalStoreRuntime,
  type AppendMessage,
  type ThreadMessageLike,
} from "@assistant-ui/react";
import {
  ArrowDown,
  ArrowUp,
  BookmarkPlus,
  Brain,
  ChevronDown,
  ChevronRight,
  Code2,
  Copy,
  FolderArchive,
  Ghost,
  History,
  ImagePlus,
  Lock,
  Mic,
  MicOff,
  Minimize2,
  MoreHorizontal,
  Pencil,
  RefreshCw,
  Shield,
  Shuffle,
  SlidersHorizontal,
  Square,
  Volume2,
  VolumeX,
  Wrench,
  X,
  Zap,
} from "lucide-react";
import { toast } from "sonner";
import { dict, effortLabel, humanToolName, pluralSteps } from "@/lib/i18n";
import type {
  ArtifactItem,
  EffortLevel,
  ModelCard,
  PermissionMode,
  ProjectItem,
  SendKeyMode,
  UiChatMessage,
  UiLang,
} from "@/lib/types";
import { ImageAnnotatorModal } from "./ImageAnnotatorModal";
import { MarkdownView } from "./MarkdownView";

interface ChatViewProps {
  sessionKey: string;
  lang: UiLang;
  messages: UiChatMessage[];
  isRunning: boolean;
  models: ModelCard[];
  selectedModel: string;
  onSelectModel: (m: string) => void;
  thinking: boolean;
  onToggleThinking: () => void;
  effort: EffortLevel;
  onChangeEffort: (e: EffortLevel) => void;
  useOrchestrator: boolean;
  orchestratorModel: string;
  activeProject?: ProjectItem | null;
  chatWidth: number;
  showTelemetry: boolean;
  sendKey: SendKeyMode;
  autoScroll: boolean;
  autoExpandThinking: boolean;
  autoExpandTools: boolean;
  permissionMode: PermissionMode;
  ephemeralChat: boolean;
  sttAutoSend: boolean;
  ttsEnabled: boolean;
  ttsRate: number;
  ttsVoice: string;
  onOpenPermissionSettings: () => void;
  promptHistory: string[];
  queuedFollowUp: string;
  onQueueFollowUp: (txt: string) => void;
  onSendMessage: (text: string, images: string[]) => Promise<void>;
  onCancelRun: () => void;
  onRegenerate: (assistantMsgId: string) => void;
  onEditResend: (userText: string) => void;
  onPinMemory: (text: string) => void;
  onOpenArtifact: (art: ArtifactItem) => void;
  onOpenProjectFiles: () => void;
  onSlashCommand: (cmd: string) => void;
}

function formatUsage(m: UiChatMessage, ru: boolean): string {
  const u = m.usage;
  const parts: string[] = [];
  if (u?.prompt_tokens !== undefined) parts.push(`${u.prompt_tokens.toLocaleString()} ${ru ? "вх" : "in"}`);
  if (u?.completion_tokens !== undefined) parts.push(`${u.completion_tokens.toLocaleString()} ${ru ? "вых" : "out"}`);
  const cached = u?.prompt_tokens_details?.cached_tokens;
  if (u?.prompt_tokens && cached) {
    parts.push(`${Math.round((cached / u.prompt_tokens) * 100)}% ${ru ? "кэш" : "cached"}`);
  }
  if (m.wall_s !== undefined) parts.push(`${m.wall_s} ${ru ? "с" : "s"}`);
  if (m.tok_s && m.tok_s > 0) parts.push(`${m.tok_s} tok/s`);
  return parts.join(" · ");
}

function MiyoriAssistantMessage({
  msg,
  lang,
  isStreaming,
  showTelemetry,
  autoExpandThinking,
  autoExpandTools,
  ttsEnabled,
  ttsRate,
  ttsVoice,
  onRegenerate,
  onPinMemory,
  onOpenArtifact,
  onOpenProjectFiles,
}: {
  msg: UiChatMessage;
  lang: UiLang;
  isStreaming: boolean;
  showTelemetry: boolean;
  autoExpandThinking: boolean;
  autoExpandTools: boolean;
  ttsEnabled: boolean;
  ttsRate: number;
  ttsVoice: string;
  onRegenerate: () => void;
  onPinMemory: (text: string) => void;
  onOpenArtifact: (art: ArtifactItem) => void;
  onOpenProjectFiles: () => void;
}) {
  const t = dict(lang);
  const ru = lang !== "en";
  const [thinkOpen, setThinkOpen] = useState(autoExpandThinking);
  const [toolsOpen, setToolsOpen] = useState(autoExpandTools);
  const [memOpen, setMemOpen] = useState(false);
  const [speaking, setSpeaking] = useState(false);

  useEffect(() => {
    return () => {
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  const toggleSpeak = () => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) {
      toast.error(ru ? "Озвучивание не поддерживается браузером" : "TTS unsupported");
      return;
    }
    if (speaking) {
      window.speechSynthesis.cancel();
      setSpeaking(false);
      return;
    }
    window.speechSynthesis.cancel();
    const clean = msg.text.replace(/```[\s\S]*?```/g, " ").replace(/[#*_`>|]/g, " ").trim().slice(0, 3500);
    if (!clean) return;
    const u = new SpeechSynthesisUtterance(clean);
    u.rate = ttsRate || 1.0;
    u.lang = ru ? "ru-RU" : "en-US";
    const found = window.speechSynthesis.getVoices().find((v) => v.name === ttsVoice);
    if (found) u.voice = found;
    u.onend = () => setSpeaking(false);
    u.onerror = () => setSpeaking(false);
    setSpeaking(true);
    window.speechSynthesis.speak(u);
  };

  const regularTools = (msg.tools || []).filter((tool) => !tool.pinned);
  const pinnedTools = (msg.tools || []).filter((tool) => tool.pinned);
  const builtFiles = (msg.tools || []).some((tool) => /^(write_file|edit_file)$/.test(tool.name));
  const usageText = showTelemetry ? formatUsage(msg, ru) : "";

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

      {msg.reasoning && (
        <div className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--surface-2)] px-3 py-2 text-xs">
          <button
            type="button"
            onClick={() => setThinkOpen((v) => !v)}
            className="flex w-full cursor-pointer items-center gap-1.5 font-mono text-[var(--muted)] hover:text-[var(--text)]"
          >
            {thinkOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            <span>
              {t.thinkingChars} · {msg.reasoning.length.toLocaleString()} {ru ? "симв." : "chars"}
            </span>
          </button>
          {(thinkOpen || (isStreaming && !msg.text)) && (
            <pre className="mt-2 max-h-28 overflow-y-auto whitespace-pre-wrap font-mono text-[12px] text-[var(--muted)]">
              {msg.reasoning}
            </pre>
          )}
        </div>
      )}

      {regularTools.length > 0 && (
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs">
          <button
            type="button"
            onClick={() => setToolsOpen((v) => !v)}
            className="flex w-full cursor-pointer items-center gap-1.5 font-mono text-[var(--accent)]"
          >
            {toolsOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            <Wrench className="h-3.5 w-3.5" />
            <span>
              {regularTools.length} {pluralSteps(regularTools.length, lang)} · {t.toolLatest}:{" "}
              {humanToolName(regularTools[regularTools.length - 1].name, lang)}
            </span>
          </button>
          {toolsOpen && (
            <div className="mt-2 space-y-1.5">
              {regularTools.map((tool) => (
                <div
                  key={tool.id}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-2 font-mono text-xs"
                >
                  <div className="font-semibold text-[var(--text)]" title={tool.name}>
                    {humanToolName(tool.name, lang)}
                  </div>
                  {tool.argsText && <pre className="mt-1 overflow-x-auto text-[var(--muted)]">{tool.argsText}</pre>}
                  {tool.resultText && (
                    <pre className="mt-1 max-h-40 overflow-auto border-t border-[var(--border)] pt-1 text-[var(--text-2)]">
                      {tool.resultText}
                    </pre>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {pinnedTools.map((tool) => (
        <div
          key={tool.id}
          className={`rounded-xl border p-3 font-mono text-xs ${
            tool.ok === false
              ? "border-[var(--danger)] bg-[var(--accent-soft)] text-[var(--danger)]"
              : "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
          }`}
        >
          <div className="font-semibold">{humanToolName(tool.name, lang)}</div>
          {tool.resultText && <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap">{tool.resultText}</pre>}
        </div>
      ))}

      {msg.compaction && (
        <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--text-2)]">
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs font-medium text-[var(--accent)]">
            <Minimize2 className="h-3.5 w-3.5" />
            <span>
              {ru
                ? `Контекст ${msg.compaction.mode === "auto" ? "авто-сжат" : "сжат"} (${msg.compaction.tier}): ${msg.compaction.before_tokens.toLocaleString()} → ${msg.compaction.after_tokens.toLocaleString()} tok`
                : `Context ${msg.compaction.mode === "auto" ? "auto-compressed" : "compacted"} (${msg.compaction.tier}): ${msg.compaction.before_tokens.toLocaleString()} → ${msg.compaction.after_tokens.toLocaleString()} tok`}
            </span>
          </div>
        </div>
      )}

      {msg.text.trim() ? (
        <div className="miyori-card miyori-assistant-card border border-[var(--border)] border-l-2 border-l-[var(--accent)] bg-[var(--surface)] px-4 py-3">
          <MessagePrimitive.Parts
            components={{
              Text: ({ text }) => (
                <MarkdownView text={text} streaming={isStreaming} lang={lang} onOpenArtifact={onOpenArtifact} />
              ),
            }}
          />
        </div>
      ) : (
        !isStreaming &&
        !msg.error &&
        !(msg.tools && msg.tools.length) &&
        !msg.compaction &&
        !msg.reasoning && (
          <div className="miyori-card border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-xs text-[var(--muted)]">
            {t.emptyResponse}
          </div>
        )
      )}

      {builtFiles && !isStreaming && (
        <button
          type="button"
          onClick={onOpenProjectFiles}
          className="inline-flex cursor-pointer items-center gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-white"
        >
          <FolderArchive className="h-3.5 w-3.5" />
          <span>{t.openProjectFilesCard}</span>
        </button>
      )}

      {isStreaming && !msg.text && !msg.error && (
        <div className="flex items-center gap-2 px-1 font-mono text-xs text-[var(--muted)]">
          <span className="inline-block h-2 w-2 animate-pulse motion-reduce:animate-none rounded-full bg-[var(--accent)]" />
          <span>{msg.statusNote || t.workingStatus}</span>
        </div>
      )}

      {msg.error && (
        <div className="rounded-xl border border-[var(--danger)] bg-[var(--accent-soft)] px-3.5 py-2.5 text-sm text-[var(--danger)]">
          {msg.error}
        </div>
      )}

      {/* Telemetry + Actions row */}
      <div className="flex flex-wrap items-center justify-between gap-2 px-1 text-xs text-[var(--muted)]">
        <div className="flex flex-wrap items-center gap-2 font-mono tabular-nums">
          {usageText && <span>{usageText}</span>}
          {msg.memories && msg.memories.length > 0 && (
            <button
              type="button"
              onClick={() => setMemOpen((v) => !v)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2 py-0.5 text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              <Brain className="h-3 w-3 text-[var(--accent)]" />
              <span>
                {t.memoryCount} ({msg.memories.length})
              </span>
            </button>
          )}
        </div>

        {!isStreaming && msg.text.trim() && (
          <div className="flex flex-wrap items-center gap-1">
            {ttsEnabled && (
              <button
                type="button"
                onClick={toggleSpeak}
                className={`inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] ${
                  speaking ? "text-[var(--accent)]" : "hover:text-[var(--text)]"
                }`}
              >
                {speaking ? <VolumeX className="h-3 w-3" /> : <Volume2 className="h-3 w-3" />}
                <span>{speaking ? (ru ? "Стоп" : "Stop") : ru ? "Озвучить" : "Read"}</span>
              </button>
            )}
            <button
              type="button"
              onClick={() => {
                navigator.clipboard?.writeText(msg.text);
                toast.success(String(t.copied));
              }}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
            >
              <Copy className="h-3 w-3" />
              <span>{t.copy}</span>
            </button>
            <button
              type="button"
              onClick={onRegenerate}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
            >
              <RefreshCw className="h-3 w-3" />
              <span>{t.regenerate}</span>
            </button>
            <button
              type="button"
              onClick={() => onPinMemory(msg.text)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
            >
              <BookmarkPlus className="h-3 w-3" />
              <span>{t.pinMemory}</span>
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
              className="inline-flex cursor-pointer items-center gap-1 rounded-lg px-2 py-1 text-[11px] hover:bg-[var(--surface-2)] hover:text-[var(--text)]"
            >
              <Code2 className="h-3 w-3" />
              <span>{t.toCanvas}</span>
            </button>
          </div>
        )}
      </div>

      {memOpen && msg.memories && (
        <div className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface-2)] p-2 text-xs text-[var(--text-2)]">
          {msg.memories.map((m) => (
            <div key={m.id}>
              <span className="text-[var(--accent)]">[{m.scope}]</span> {m.content}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export function ChatView(props: ChatViewProps) {
  const {
    sessionKey,
    lang,
    messages,
    isRunning,
    models,
    selectedModel,
    onSelectModel,
    thinking,
    onToggleThinking,
    effort,
    onChangeEffort,
    useOrchestrator,
    orchestratorModel,
    activeProject,
    chatWidth,
    showTelemetry,
    sendKey,
    autoScroll,
    autoExpandThinking,
    autoExpandTools,
    permissionMode,
    ephemeralChat,
    sttAutoSend,
    ttsEnabled,
    ttsRate,
    ttsVoice,
    onOpenPermissionSettings,
    promptHistory,
    queuedFollowUp,
    onQueueFollowUp,
    onSendMessage,
    onCancelRun,
    onRegenerate,
    onEditResend,
    onPinMemory,
    onOpenArtifact,
    onOpenProjectFiles,
    onSlashCommand,
  } = props;

  const t = dict(lang);
  const ru = lang !== "en";
  const [draft, setDraft] = useState("");
  const [pendingImages, setPendingImages] = useState<string[]>([]);
  const [annotateIndex, setAnnotateIndex] = useState<number | null>(null);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [mobileToolsOpen, setMobileToolsOpen] = useState(false);
  const [listening, setListening] = useState(false);
  const recognitionRef = useRef<{ stop: () => void } | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const viewportRef = useRef<HTMLDivElement>(null);
  const draftRef = useRef("");

  const draftStorageKey = `miyori-draft:${sessionKey || "new"}`;

  useEffect(() => {
    try {
      const saved = localStorage.getItem(draftStorageKey) || "";
      draftRef.current = saved;
      setDraft(saved);
    } catch {
      draftRef.current = "";
      setDraft("");
    }
  }, [draftStorageKey]);

  const updateDraft = (val: string) => {
    draftRef.current = val;
    setDraft(val);
    try {
      if (val) localStorage.setItem(draftStorageKey, val);
      else localStorage.removeItem(draftStorageKey);
    } catch {
      // ignore storage quota errors
    }
  };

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
      { cmd: "/clear", desc: ru ? "Начать новый чат" : "Start a fresh chat" },
    ],
    [ru],
  );

  const slashOpen = draft.startsWith("/") && !draft.includes(" ") && !draft.includes("\n");
  const filteredSlash = useMemo(() => {
    if (!slashOpen) return [];
    const q = draft.toLowerCase();
    return SLASH_COMMANDS.filter((s) => s.cmd.startsWith(q));
  }, [slashOpen, draft, SLASH_COMMANDS]);

  const msgMap = useMemo(() => new Map(messages.map((m) => [m.id, m])), [messages]);

  const threadMessages = useMemo<ThreadMessageLike[]>(
    () =>
      messages.map((m) => ({
        id: m.id,
        role: m.role,
        content: [{ type: "text", text: m.text || (m.error ? m.error : " ") }],
      })),
    [messages],
  );

  const triggerSend = async (explicitText?: string) => {
    const raw = (explicitText !== undefined ? explicitText : draft).trim();
    const imgs = [...pendingImages];
    if (!raw && imgs.length === 0) return;

    if (raw.startsWith("/")) {
      const head = raw.split(/\s+/)[0].toLowerCase();
      if (["/compact", "/orchestrate", "/memory", "/export", "/clear"].includes(head)) {
        updateDraft("");
        onSlashCommand(head);
        return;
      }
    }

    if (isRunning) {
      if (raw) {
        onQueueFollowUp(raw);
        updateDraft("");
        toast.info(ru ? "Добавлено в очередь — отправится после ответа" : "Queued for next turn");
      }
      return;
    }

    updateDraft("");
    setPendingImages([]);
    await onSendMessage(raw, imgs);
  };

  const runtime = useExternalStoreRuntime<ThreadMessageLike>({
    messages: threadMessages,
    isRunning,
    convertMessage: (m) => m,
    onNew: async (append: AppendMessage) => {
      const txt = append.content
        .filter((p): p is { type: "text"; text: string } => p.type === "text")
        .map((p) => p.text)
        .join("\n")
        .trim();
      await triggerSend(txt || draft);
    },
    onCancel: async () => {
      onCancelRun();
    },
  });

  const handleFiles = (files: FileList | null) => {
    if (!files) return;
    Array.from(files)
      .slice(0, 4)
      .forEach((f) => {
        if (!f.type.startsWith("image/")) return;
        const reader = new FileReader();
        reader.onload = () => {
          if (typeof reader.result === "string") {
            setPendingImages((prev) => [...prev.slice(0, 5), reader.result as string]);
          }
        };
        reader.readAsDataURL(f);
      });
  };

  const toggleVoice = () => {
    if (listening && recognitionRef.current) {
      recognitionRef.current.stop();
      setListening(false);
      return;
    }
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
      const said = Array.from(ev.results)
        .map((r) => r[0]?.transcript || "")
        .join(" ")
        .trim();
      if (said) {
        if (sttAutoSend && !isRunning) {
          void triggerSend(said);
        } else {
          const cur = draftRef.current;
          updateDraft((cur ? `${cur} ` : "") + said);
        }
      }
    };
    rec.onend = () => setListening(false);
    rec.onerror = () => setListening(false);
    recognitionRef.current = rec;
    setListening(true);
    rec.start();
  };

  useEffect(() => {
    if (!autoScroll || !viewportRef.current) return;
    const el = viewportRef.current;
    el.scrollTo({ top: el.scrollHeight, behavior: isRunning ? "auto" : "smooth" });
  }, [messages, autoScroll, isRunning]);

  const selectedOnline = Boolean(models.find((m) => m.id === selectedModel)?.online);

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root
        className="flex h-full min-h-0 flex-col bg-transparent"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          handleFiles(e.dataTransfer?.files ?? null);
        }}
      >
        <ThreadPrimitive.Viewport ref={viewportRef} className="flex-1 overflow-y-auto px-3 pt-4 pb-8 sm:px-6 sm:pt-5 sm:pb-10">
          <div className="mx-auto w-full" style={{ maxWidth: `${chatWidth}px` }}>
            <ThreadPrimitive.Empty>
              <div className="flex min-h-[34vh] flex-col items-center justify-center py-4 text-center sm:min-h-[46vh] sm:py-8">
                <div className="mb-2.5 inline-flex max-w-full items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1 font-mono text-[11px] text-[var(--text-2)] sm:text-xs">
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
                <h1 className="text-xl font-semibold tracking-tight text-[var(--text)] sm:text-3xl">
                  {activeProject ? activeProject.name : t.appName}
                </h1>
                <p className="mt-1.5 max-w-md px-2 text-xs text-[var(--muted)] sm:mt-2 sm:text-sm">{t.heroSubtitle}</p>
                <div className="mt-4 grid w-full max-w-xl grid-cols-1 gap-2 sm:mt-6 sm:grid-cols-2">
                  {(t.suggestions as readonly string[]).map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => void onSendMessage(s, [])}
                      className="miyori-card cursor-pointer border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2.5 text-left text-xs text-[var(--text-2)] transition-colors hover:border-[var(--accent)] hover:text-[var(--text)]"
                    >
                      {s}
                    </button>
                  ))}
                </div>
              </div>
            </ThreadPrimitive.Empty>

            <ThreadPrimitive.Messages
              components={{
                UserMessage: () => {
                  const id = useAuiState((s) => s.message.id);
                  const raw = msgMap.get(id);
                  const cleanText = raw?.text || "";
                  return (
                    <MessagePrimitive.Root className="group mb-4 flex flex-col items-end gap-1">
                      <div className="miyori-card max-w-[85%] border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-2.5 text-[var(--text)]">
                        {raw?.images && raw.images.length > 0 && (
                          <div className="mb-2 flex flex-wrap gap-2">
                            {raw.images.map((src, idx) => (
                              <img
                                key={idx}
                                src={src}
                                alt="user upload"
                                className="max-h-32 rounded-lg border border-[var(--border)] object-cover"
                              />
                            ))}
                          </div>
                        )}
                        <div className="miyori-chat-prose whitespace-pre-wrap break-words text-[15px]">
                          <MessagePrimitive.Parts />
                        </div>
                      </div>
                      <div className="flex items-center gap-1 opacity-100 transition-opacity lg:opacity-0 lg:group-hover:opacity-100">
                        <button
                          type="button"
                          onClick={() => {
                            navigator.clipboard?.writeText(cleanText);
                            toast.success(String(t.copied));
                          }}
                          className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-[var(--muted)] hover:text-[var(--text)]"
                        >
                          <Copy className="h-3 w-3" />
                          <span>{t.copy}</span>
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            updateDraft(cleanText);
                            onEditResend(cleanText);
                            requestAnimationFrame(() => textareaRef.current?.focus());
                          }}
                          className="inline-flex cursor-pointer items-center gap-1 rounded px-1.5 py-0.5 text-[11px] text-[var(--muted)] hover:text-[var(--text)]"
                        >
                          <Pencil className="h-3 w-3" />
                          <span>{t.editResend}</span>
                        </button>
                      </div>
                    </MessagePrimitive.Root>
                  );
                },
                AssistantMessage: () => {
                  const id = useAuiState((s) => s.message.id);
                  const raw = msgMap.get(id);
                  const isLast = messages.length > 0 && messages[messages.length - 1]?.id === id;
                  if (!raw) {
                    return (
                      <MessagePrimitive.Root className="mb-4">
                        <div className="miyori-card border border-[var(--border)] border-l-2 border-l-[var(--accent)] bg-[var(--surface)] px-4 py-3">
                          <MessagePrimitive.Parts
                            components={{
                              Text: ({ text }) => (
                                <MarkdownView
                                  text={text}
                                  streaming={isRunning && isLast}
                                  lang={lang}
                                  onOpenArtifact={onOpenArtifact}
                                />
                              ),
                            }}
                          />
                        </div>
                      </MessagePrimitive.Root>
                    );
                  }
                  return (
                    <MessagePrimitive.Root className="mb-4">
                      <MiyoriAssistantMessage
                        msg={raw}
                        lang={lang}
                        isStreaming={isRunning && isLast}
                        showTelemetry={showTelemetry}
                        autoExpandThinking={autoExpandThinking}
                        autoExpandTools={autoExpandTools}
                        ttsEnabled={ttsEnabled}
                        ttsRate={ttsRate}
                        ttsVoice={ttsVoice}
                        onRegenerate={() => onRegenerate(raw.id)}
                        onPinMemory={onPinMemory}
                        onOpenArtifact={onOpenArtifact}
                        onOpenProjectFiles={onOpenProjectFiles}
                      />
                    </MessagePrimitive.Root>
                  );
                },
              }}
            />
          </div>
        </ThreadPrimitive.Viewport>

        {/* Scroll-to-bottom floating pill */}
        <ThreadPrimitive.ScrollToBottom asChild>
          <button
            type="button"
            aria-label={String(t.scrollLatest)}
            className="mx-auto -mt-8 mb-2 inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1 text-xs font-medium text-[var(--accent)] shadow-sm transition-colors hover:border-[var(--accent)] disabled:hidden"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            <span>{isRunning ? t.workingStatus : t.scrollLatest}</span>
          </button>
        </ThreadPrimitive.ScrollToBottom>

        {/* Unified Composer */}
        <div className="px-3 pb-[calc(12px+env(safe-area-inset-bottom))] pt-1 sm:px-6">
          <div className="relative mx-auto w-full" style={{ maxWidth: `${chatWidth}px` }}>
            {/* Queued follow-up pill */}
            {queuedFollowUp && (
              <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-1.5 text-xs">
                <span className="truncate text-[var(--text)]">
                  <strong className="text-[var(--accent)]">{t.queuedBadge}:</strong> {queuedFollowUp}
                </span>
                <button
                  type="button"
                  onClick={() => onQueueFollowUp("")}
                  className="cursor-pointer text-[var(--muted)] hover:text-[var(--danger)]"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}

            {/* Slash command palette */}
            {filteredSlash.length > 0 && (
              <div className="absolute bottom-full left-0 right-0 z-30 mb-2 overflow-hidden rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] shadow-xl">
                {filteredSlash.map((item) => (
                  <button
                    key={item.cmd}
                    type="button"
                    onClick={() => {
                      if (item.insertOnly) {
                        updateDraft(`${item.cmd} `);
                      } else {
                        updateDraft("");
                        onSlashCommand(item.cmd);
                      }
                    }}
                    className="flex w-full cursor-pointer items-center justify-between gap-3 border-b border-[var(--border)] px-3.5 py-2 text-left text-xs last:border-b-0 hover:bg-[var(--surface-2)]"
                  >
                    <span className="font-mono font-semibold text-[var(--accent)]">{item.cmd}</span>
                    <span className="truncate text-[var(--text-2)]">{item.desc}</span>
                  </button>
                ))}
              </div>
            )}

            {/* Prompt History Popover */}
            {historyOpen && (
              <div className="absolute bottom-full left-0 z-30 mb-2 w-80 max-w-full rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-2 shadow-xl">
                <div className="mb-1 flex items-center justify-between px-2 text-xs font-medium text-[var(--muted)]">
                  <span>{ru ? "Недавние запросы" : "Prompt history"}</span>
                  <button type="button" onClick={() => setHistoryOpen(false)} className="cursor-pointer">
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

            {/* Pending Images with Rudex Annotator trigger */}
            {pendingImages.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-2">
                {pendingImages.map((src, i) => (
                  <div key={i} className="group relative">
                    <img
                      src={src}
                      alt="attachment preview"
                      className="h-16 w-16 rounded-lg border border-[var(--border)] object-cover"
                    />
                    <button
                      type="button"
                      title={String(t.annotateImage)}
                      onClick={() => setAnnotateIndex(i)}
                      className="absolute bottom-1 left-1 cursor-pointer rounded bg-black/75 p-1 text-white hover:bg-[var(--accent)]"
                    >
                      <Pencil className="h-3 w-3" />
                    </button>
                    <button
                      type="button"
                      onClick={() => setPendingImages((p) => p.filter((_, idx) => idx !== i))}
                      className="absolute -right-1.5 -top-1.5 cursor-pointer rounded-full bg-[var(--text)] p-0.5 text-[var(--surface)]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <ComposerPrimitive.Root className="miyori-card miyori-composer-box border border-[var(--border-strong)] bg-[var(--surface)] p-2.5 shadow-sm transition-colors focus-within:border-[var(--accent)]">
              {/* Top status & full-width model strip (prevents crowded/clipped dropdown on phones) */}
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-1.5 border-b border-[var(--border)]/70 pb-1.5">
                <div className="flex min-w-0 flex-1 items-center gap-1.5">
                  <span
                    className={`h-2 w-2 shrink-0 rounded-full ${
                      selectedOnline ? "bg-[var(--ok)]" : "bg-[var(--muted)]"
                    }`}
                  />
                  <select
                    aria-label={ru ? "Модель" : "Model profile"}
                    value={selectedModel}
                    onChange={(e) => onSelectModel(e.target.value)}
                    className="h-7 min-w-0 max-w-full flex-1 cursor-pointer truncate rounded-lg bg-[var(--surface-2)] px-2 text-xs font-medium text-[var(--text)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:max-w-[260px]"
                  >
                    {models.length === 0 ? (
                      <option value="">qwen4-35b-a3b</option>
                    ) : (
                      models.map((m) => (
                        <option key={m.id} value={m.id}>
                          {m.label} {m.online ? "●" : ""}
                        </option>
                      ))
                    )}
                  </select>
                </div>

                <div className="flex shrink-0 flex-wrap items-center gap-1">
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
                aria-label={ru ? "Сообщение для Miyori" : "Message for Miyori"}
                value={draft}
                onChange={(e) => updateDraft(e.target.value)}
                onKeyDown={(e) => {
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
                onPaste={(e) => handleFiles(e.clipboardData?.files ?? null)}
                rows={2}
                placeholder={
                  sendKey === "ctrl_enter"
                    ? ru
                      ? "Напишите Miyori… (Ctrl+Enter — отправить, / — команды)"
                      : "Message Miyori… (Ctrl+Enter to send, / for commands)"
                    : String(t.composerPlaceholder)
                }
                className="max-h-40 min-h-[44px] w-full resize-none rounded-lg bg-transparent px-1.5 py-1 text-[16px] leading-snug text-[var(--text)] placeholder:text-[var(--muted)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)] sm:text-[15px]"
              />

              {/* Single-row responsive bottom action bar */}
              <div className="relative mt-1.5 flex flex-nowrap items-center justify-between gap-1.5 border-t border-[var(--border)] pt-2">
                <div className="flex min-w-0 flex-1 flex-nowrap items-center gap-1 sm:gap-1.5">
                  <input
                    ref={fileRef}
                    type="file"
                    accept="image/*"
                    multiple
                    className="hidden"
                    onChange={(e) => handleFiles(e.target.files)}
                  />
                  <button
                    type="button"
                    onClick={() => fileRef.current?.click()}
                    title={String(t.attachImage)}
                    className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  >
                    <ImagePlus className="h-4 w-4" />
                  </button>

                  <button
                    type="button"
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

                  {/* Thinking ON/OFF toggle */}
                  <button
                    type="button"
                    aria-pressed={thinking}
                    onClick={onToggleThinking}
                    title={thinking ? String(t.thinkingOnTitle) : String(t.thinkingOffTitle)}
                    className={`inline-flex h-8 shrink-0 cursor-pointer items-center gap-1 rounded-lg border px-2 text-xs font-medium transition-colors sm:px-2.5 ${
                      thinking
                        ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                        : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                    }`}
                  >
                    <Brain className="h-3.5 w-3.5 shrink-0" />
                    <span className="hidden min-[400px]:inline">{t.thinkingLabel}</span>
                  </button>

                  {/* Effort selector */}
                  <div className="inline-flex h-8 shrink-0 items-center gap-1 rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-1.5 text-xs text-[var(--text-2)] sm:px-2">
                    <Zap className="h-3 w-3 shrink-0 text-[var(--accent)]" />
                    <select
                      aria-label={String(t.effortLabel)}
                      value={effort}
                      onChange={(e) => onChangeEffort(e.target.value as EffortLevel)}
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
                    onClick={() => setHistoryOpen((v) => !v)}
                    title={String(t.historyBtn)}
                    className="hidden h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] sm:inline-flex"
                  >
                    <History className="h-3.5 w-3.5" />
                  </button>

                  <button
                    type="button"
                    onClick={onOpenProjectFiles}
                    title={String(t.filesDrawerBtn)}
                    className="hidden h-8 shrink-0 cursor-pointer items-center gap-1 rounded-lg border border-[var(--border)] px-2 text-xs text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)] sm:inline-flex"
                  >
                    <FolderArchive className="h-3.5 w-3.5" />
                    <span className="hidden md:inline">{ru ? "Файлы" : "Files"}</span>
                  </button>

                  {/* Compact mobile overflow menu for History & Files */}
                  <button
                    type="button"
                    onClick={() => setMobileToolsOpen((v) => !v)}
                    aria-label={ru ? "Дополнительно" : "More tools"}
                    className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] sm:hidden"
                  >
                    <MoreHorizontal className="h-4 w-4" />
                  </button>
                </div>

                {mobileToolsOpen && (
                  <div className="absolute bottom-full left-0 z-30 mb-2 w-48 rounded-xl border border-[var(--border-strong)] bg-[var(--surface)] p-1 shadow-xl sm:hidden">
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

                <div className="flex shrink-0 items-center gap-1.5">
                  {isRunning ? (
                    <>
                      {draft.trim() && (
                        <button
                          type="button"
                          onClick={() => void triggerSend()}
                          className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg border border-[var(--accent)] bg-[var(--accent-soft)] px-2 text-xs font-medium text-[var(--accent)] sm:px-2.5"
                        >
                          <ArrowUp className="h-3.5 w-3.5" />
                          <span className="hidden min-[420px]:inline">{t.queueBtn}</span>
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={onCancelRun}
                        className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 text-xs font-medium text-white hover:bg-[var(--accent-hover)] sm:px-3"
                      >
                        <Square className="h-3.5 w-3.5 fill-current" />
                        <span>{t.stopBtn}</span>
                      </button>
                    </>
                  ) : (
                    <button
                      type="button"
                      aria-label={String(t.sendBtn)}
                      disabled={!draft.trim() && pendingImages.length === 0}
                      onClick={() => void triggerSend()}
                      className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-2.5 text-xs font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-45 sm:px-3.5"
                    >
                      <ArrowUp className="h-3.5 w-3.5" />
                      <span className="hidden min-[390px]:inline">{t.sendBtn}</span>
                    </button>
                  )}
                </div>
              </div>
            </ComposerPrimitive.Root>
          </div>
        </div>
      </ThreadPrimitive.Root>

      <ImageAnnotatorModal
        open={annotateIndex !== null}
        src={annotateIndex !== null ? pendingImages[annotateIndex] || "" : ""}
        lang={lang}
        onClose={() => setAnnotateIndex(null)}
        onSave={(editedUrl) => {
          if (annotateIndex === null) return;
          setPendingImages((prev) => prev.map((item, idx) => (idx === annotateIndex ? editedUrl : item)));
        }}
      />
    </AssistantRuntimeProvider>
  );
}
