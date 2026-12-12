"use client";

import React, { useMemo, useRef, useState } from "react";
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
  Brain,
  ChevronDown,
  ChevronRight,
  ImagePlus,
  Minimize2,
  Square,
  Wrench,
  X,
} from "lucide-react";
import { humanToolName } from "@/lib/api";
import type { ModelCard, ProjectItem, TonePreset, UiChatMessage } from "@/lib/types";
import { MarkdownView } from "./MarkdownView";

interface ChatViewProps {
  messages: UiChatMessage[];
  isRunning: boolean;
  models: ModelCard[];
  selectedModel: string;
  onSelectModel: (m: string) => void;
  tone: TonePreset;
  onChangeTone: (t: TonePreset) => void;
  activeProject?: ProjectItem | null;
  chatWidth: number;
  showTelemetry: boolean;
  onSendMessage: (text: string, images: string[]) => Promise<void>;
  onCancelRun: () => void;
}

const SUGGESTIONS = [
  "Check workspace files and active GPU status",
  "Summarize today's server logs cleanly",
  "Inspect 1C MCP connection status",
  "Help me prepare a ComfyUI image prompt for GPU 2",
];

function formatUsage(m: UiChatMessage): string {
  const u = m.usage;
  const parts: string[] = [];
  if (u?.prompt_tokens !== undefined) parts.push(`${u.prompt_tokens.toLocaleString()} in`);
  if (u?.completion_tokens !== undefined) parts.push(`${u.completion_tokens.toLocaleString()} out`);
  const cached = u?.prompt_tokens_details?.cached_tokens;
  if (u?.prompt_tokens && cached) {
    parts.push(`${Math.round((cached / u.prompt_tokens) * 100)}% cached`);
  }
  if (m.wall_s !== undefined) parts.push(`${m.wall_s} s`);
  if (m.tok_s && m.tok_s > 0) parts.push(`${m.tok_s} tok/s`);
  return parts.join(" · ");
}

function MiyoriAssistantMessage({
  msg,
  isStreaming,
  showTelemetry,
}: {
  msg: UiChatMessage;
  isStreaming: boolean;
  showTelemetry: boolean;
}) {
  const [thinkOpen, setThinkOpen] = useState(false);
  const [toolsOpen, setToolsOpen] = useState(false);
  const [memOpen, setMemOpen] = useState(false);

  const regularTools = (msg.tools || []).filter((t) => !t.pinned);
  const pinnedTools = (msg.tools || []).filter((t) => t.pinned);
  const usageText = showTelemetry ? formatUsage(msg) : "";

  return (
    <div className="w-full space-y-2 py-2">
      {msg.reasoning && (
        <div className="rounded-xl border border-dashed border-[var(--border-strong)] bg-[var(--surface-2)] px-3 py-2 text-xs">
          <button
            type="button"
            onClick={() => setThinkOpen((v) => !v)}
            className="flex w-full cursor-pointer items-center gap-1.5 font-mono text-[var(--muted)] hover:text-[var(--text)]"
          >
            {thinkOpen ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronRight className="h-3.5 w-3.5" />}
            <span>Thinking · {msg.reasoning.length.toLocaleString()} chars</span>
          </button>
          {(thinkOpen || (isStreaming && !msg.text)) && (
            <pre className="mt-2 max-h-20 overflow-y-auto whitespace-pre-wrap font-mono text-[12px] text-[var(--muted)]">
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
              {regularTools.length} tool {regularTools.length === 1 ? "step" : "steps"} · latest:{" "}
              {humanToolName(regularTools[regularTools.length - 1].name)}
            </span>
          </button>
          {toolsOpen && (
            <div className="mt-2 space-y-1.5">
              {regularTools.map((t) => (
                <div
                  key={t.id}
                  className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-2 font-mono text-xs"
                >
                  <div className="font-semibold text-[var(--text)]" title={t.name}>
                    {humanToolName(t.name)}
                  </div>
                  {t.argsText && <pre className="mt-1 overflow-x-auto text-[var(--muted)]">{t.argsText}</pre>}
                  {t.resultText && (
                    <pre className="mt-1 max-h-40 overflow-auto border-t border-[var(--border)] pt-1 text-[var(--text-2)]">
                      {t.resultText}
                    </pre>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {pinnedTools.map((t) => (
        <div
          key={t.id}
          className={`rounded-xl border p-3 font-mono text-xs ${
            t.ok === false
              ? "border-[var(--danger)] bg-[var(--accent-soft)] text-[var(--danger)]"
              : "border-[var(--accent-border)] bg-[var(--accent-soft)] text-[var(--text)]"
          }`}
        >
          <div className="font-semibold">{humanToolName(t.name)}</div>
          {t.resultText && <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap">{t.resultText}</pre>}
        </div>
      ))}

      {msg.compaction && (
        <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-3 py-2 text-xs text-[var(--text-2)]">
          <div className="flex flex-wrap items-center gap-1.5 font-mono text-xs font-medium text-[var(--accent)]">
            <Minimize2 className="h-3.5 w-3.5" />
            <span>
              Context {msg.compaction.mode === "auto" ? "auto-compressed" : "compacted"} ({msg.compaction.tier}):{" "}
              {msg.compaction.before_tokens.toLocaleString()} → {msg.compaction.after_tokens.toLocaleString()} tok
            </span>
            {msg.compaction.masked_tools ? <span>· {msg.compaction.masked_tools} tool outputs masked</span> : null}
          </div>
          {msg.compaction.saved_memories && msg.compaction.saved_memories.length > 0 && (
            <div className="mt-1 text-xs text-[var(--text-2)]">
              Saved {msg.compaction.saved_memories.length} durable{" "}
              {msg.compaction.saved_memories.length === 1 ? "memory" : "memories"} to Memory tab
            </div>
          )}
        </div>
      )}

      {msg.text.trim() ? (
        <div className="rounded-2xl border border-[var(--border)] border-l-2 border-l-[var(--accent)] bg-[var(--surface)] px-4 py-3">
          <MessagePrimitive.Parts
            components={{
              Text: ({ text }) => <MarkdownView text={text} streaming={isStreaming} />,
            }}
          />
        </div>
      ) : (
        !isStreaming &&
        !msg.error &&
        !(msg.tools && msg.tools.length) &&
        !msg.compaction &&
        !msg.reasoning && (
          <div className="rounded-2xl border border-[var(--border)] bg-[var(--surface)] px-4 py-3 text-xs text-[var(--muted)]">
            (empty response)
          </div>
        )
      )}

      {isStreaming && !msg.text && !msg.error && (
        <div className="flex items-center gap-2 px-1 text-xs font-mono text-[var(--muted)]">
          <span className="inline-block h-2 w-2 animate-pulse rounded-full bg-[var(--accent)]" />
          <span>{msg.statusNote || "Working…"}</span>
        </div>
      )}

      {msg.error && (
        <div className="rounded-xl border border-[var(--danger)] bg-[var(--accent-soft)] px-3.5 py-2.5 text-sm text-[var(--danger)]">
          {msg.error}
        </div>
      )}

      {(usageText || (msg.memories && msg.memories.length > 0)) && (
        <div className="flex flex-wrap items-center gap-2 px-1 text-xs font-mono tabular-nums text-[var(--muted)]">
          {usageText && <span>{usageText}</span>}
          {msg.memories && msg.memories.length > 0 && (
            <button
              type="button"
              onClick={() => setMemOpen((v) => !v)}
              className="inline-flex cursor-pointer items-center gap-1 rounded-full border border-[var(--border)] bg-[var(--surface-2)] px-2 py-0.5 text-[var(--text-2)] hover:border-[var(--accent)]"
            >
              <Brain className="h-3 w-3 text-[var(--accent)]" />
              <span>Memory ({msg.memories.length})</span>
            </button>
          )}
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
      )}
    </div>
  );
}

export function ChatView(props: ChatViewProps) {
  const {
    messages,
    isRunning,
    models,
    selectedModel,
    onSelectModel,
    tone,
    onChangeTone,
    activeProject,
    chatWidth,
    showTelemetry,
    onSendMessage,
    onCancelRun,
  } = props;

  const [pendingImages, setPendingImages] = useState<string[]>([]);
  const fileRef = useRef<HTMLInputElement>(null);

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
      const imgs = [...pendingImages];
      setPendingImages([]);
      if (!txt && imgs.length === 0) return;
      await onSendMessage(txt, imgs);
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

  const selectedOnline = Boolean(models.find((m) => m.id === selectedModel)?.online);

  return (
    <AssistantRuntimeProvider runtime={runtime}>
      <ThreadPrimitive.Root
        className="flex h-full min-h-0 flex-col bg-[var(--bg)]"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          handleFiles(e.dataTransfer?.files ?? null);
        }}
      >
        <ThreadPrimitive.Viewport className="flex-1 overflow-y-auto px-3 pt-5 pb-10 sm:px-6">
          <div className="mx-auto w-full" style={{ maxWidth: `${chatWidth}px` }}>
            <ThreadPrimitive.Empty>
              <div className="flex min-h-[46vh] flex-col items-center justify-center text-center">
                <div className="mb-3 inline-flex items-center gap-2 rounded-lg border border-[var(--border)] bg-[var(--surface)] px-3 py-1 font-mono text-xs text-[var(--text-2)]">
                  <span
                    className={`h-2 w-2 rounded-full ${
                      selectedOnline ? "bg-[var(--ok)]" : "bg-[var(--muted)]"
                    }`}
                  />
                  <span>
                    {activeProject ? `Project · ${activeProject.name}` : "512K context · GPU 0 seppia · Vision"}
                  </span>
                </div>
                <h1 className="text-2xl font-medium tracking-tight text-[var(--text)] sm:text-3xl">
                  {activeProject ? activeProject.name : "Miyori Studio"}
                </h1>
                <p className="mt-2 max-w-md text-sm text-[var(--muted)]">
                  Local Qwen4-35B-A3B workspace with{" "}
                  <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">1C</code>,{" "}
                  <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">Obscura</code>, and{" "}
                  <code className="rounded bg-[var(--surface-2)] px-1 py-0.5 font-mono text-xs">GPU 2</code> media
                  tools
                </p>
                <div className="mt-6 grid w-full max-w-xl grid-cols-1 gap-2 sm:grid-cols-2">
                  {SUGGESTIONS.map((s) => (
                    <button
                      key={s}
                      type="button"
                      onClick={() => onSendMessage(s, [])}
                      className="cursor-pointer rounded-xl border border-[var(--border)] bg-[var(--surface)] px-3.5 py-2.5 text-left text-xs text-[var(--text-2)] transition-colors hover:border-[var(--accent)] hover:text-[var(--text)]"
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
                  return (
                    <MessagePrimitive.Root className="mb-4 flex justify-end">
                      <div className="max-w-[85%] rounded-2xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-2.5 text-[var(--text)]">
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
                        <div className="whitespace-pre-wrap break-words text-[15px]">
                          <MessagePrimitive.Parts />
                        </div>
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
                        <div className="rounded-2xl border border-[var(--border)] border-l-2 border-l-[var(--accent)] bg-[var(--surface)] px-4 py-3">
                          <MessagePrimitive.Parts
                            components={{
                              Text: ({ text }) => <MarkdownView text={text} streaming={isRunning && isLast} />,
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
                        isStreaming={isRunning && isLast}
                        showTelemetry={showTelemetry}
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
            aria-label="Scroll to latest"
            className="mx-auto -mt-8 mb-2 inline-flex cursor-pointer items-center gap-1.5 rounded-full border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1 text-xs font-medium text-[var(--accent)] shadow-sm transition-colors hover:border-[var(--accent)] disabled:hidden"
          >
            <ArrowDown className="h-3.5 w-3.5" />
            <span>{isRunning ? "Working…" : "Latest"}</span>
          </button>
        </ThreadPrimitive.ScrollToBottom>

        {/* Unified assistant-ui Composer */}
        <div className="px-3 pb-[calc(12px+env(safe-area-inset-bottom))] pt-1 sm:px-6">
          <div className="mx-auto w-full" style={{ maxWidth: `${chatWidth}px` }}>
            {pendingImages.length > 0 && (
              <div className="mb-2 flex flex-wrap gap-2">
                {pendingImages.map((src, i) => (
                  <div key={i} className="relative">
                    <img
                      src={src}
                      alt="attachment preview"
                      className="h-14 w-14 rounded-lg border border-[var(--border)] object-cover"
                    />
                    <button
                      type="button"
                      onClick={() => setPendingImages((p) => p.filter((_, idx) => idx !== i))}
                      className="absolute -right-1.5 -top-1.5 rounded-full bg-[var(--text)] p-0.5 text-[var(--surface)]"
                    >
                      <X className="h-3 w-3" />
                    </button>
                  </div>
                ))}
              </div>
            )}

            <ComposerPrimitive.Root className="rounded-2xl border border-[var(--border-strong)] bg-[var(--surface)] p-2.5 shadow-sm transition-colors focus-within:border-[var(--accent)]">
              <ComposerPrimitive.Input
                placeholder="Message Miyori… (paste or drop images for GPU 0 Vision)"
                className="max-h-40 min-h-[44px] w-full resize-none bg-transparent px-2 py-1.5 text-[var(--text)] placeholder:text-[var(--muted)] focus:outline-none"
                onPaste={(e) => handleFiles(e.clipboardData?.files ?? null)}
              />

              <div className="mt-2 flex items-center justify-between gap-1.5 border-t border-[var(--border)] pt-2">
                <div className="flex min-w-0 flex-1 items-center gap-1.5">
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
                    title="Attach image for GPU 0 seppia --vision"
                    className="inline-flex h-8 w-8 shrink-0 cursor-pointer items-center justify-center rounded-lg border border-[var(--border)] text-[var(--text-2)] hover:border-[var(--accent)] hover:text-[var(--accent)]"
                  >
                    <ImagePlus className="h-4 w-4" />
                  </button>

                  <select
                    aria-label="Model profile"
                    value={selectedModel}
                    onChange={(e) => onSelectModel(e.target.value)}
                    className="h-8 min-w-0 max-w-[132px] cursor-pointer truncate rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none sm:max-w-[190px]"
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

                  <select
                    aria-label="Response mood and style"
                    value={tone}
                    onChange={(e) => onChangeTone(e.target.value as TonePreset)}
                    className="h-8 min-w-0 max-w-[112px] cursor-pointer truncate rounded-lg border border-[var(--border)] bg-[var(--surface-2)] px-2 text-xs text-[var(--text-2)] focus:border-[var(--accent)] focus:outline-none sm:max-w-none"
                  >
                    <option value="balanced">Mood: Balanced</option>
                    <option value="concise">Mood: Concise</option>
                    <option value="technical">Mood: Engineering</option>
                    <option value="business_1c">Mood: 1C Business</option>
                    <option value="creative">Mood: Creative</option>
                  </select>
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  {isRunning ? (
                    <ComposerPrimitive.Cancel
                      onPointerDown={(e) => e.preventDefault()}
                      className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-lg bg-[var(--accent)] px-3 text-xs font-medium text-white hover:bg-[var(--accent-hover)]"
                    >
                      <Square className="h-3.5 w-3.5 fill-current" />
                      <span>Stop</span>
                    </ComposerPrimitive.Cancel>
                  ) : (
                    <ComposerPrimitive.Send
                      onPointerDown={(e) => e.preventDefault()}
                      className="inline-flex h-8 cursor-pointer items-center gap-1 rounded-lg bg-[var(--accent)] px-3 text-xs font-medium text-white hover:bg-[var(--accent-hover)] disabled:opacity-45"
                    >
                      <ArrowUp className="h-3.5 w-3.5" />
                      <span>Send</span>
                    </ComposerPrimitive.Send>
                  )}
                </div>
              </div>
            </ComposerPrimitive.Root>
          </div>
        </div>
      </ThreadPrimitive.Root>
    </AssistantRuntimeProvider>
  );
}
