"use client";

import { useCallback, useEffect, useRef } from "react";
import { api, createTraceparent } from "@/lib/api";
import { dict, humanToolName } from "@/lib/i18n";
import type {
  ChatAttachment,
  ModelCard,
  PendingApproval,
  UiChatMessage,
} from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";
import { useRuntimeStore } from "@/store/runtime";

const LIVE_STREAM_THROTTLE_MS = 250;

export interface QueuedChatPayload {
  text: string;
  images: string[];
  attachments: ChatAttachment[];
}

export interface UseChatStreamParams {
  sid: string;
  setSid: (sid: string) => void;
  ephemeralChat: boolean;
  selectedModel: string;
  models: ModelCard[];
  effectiveProjectId: string;
  messages: UiChatMessage[];
  setMessages: React.Dispatch<React.SetStateAction<UiChatMessage[]>>;
  messagesRef: React.MutableRefObject<UiChatMessage[]>;
  isRunning: boolean;
  setIsRunning: React.Dispatch<React.SetStateAction<boolean>>;
  isCompacting: boolean;
  setBgTurnId: React.Dispatch<React.SetStateAction<string>>;
  setPromptTokens: React.Dispatch<React.SetStateAction<number>>;
  queuedFollowUp: string;
  setQueuedFollowUp: React.Dispatch<React.SetStateAction<string>>;
  queuedPayloadRef: React.MutableRefObject<QueuedChatPayload | null>;
  setPendingApprovals: React.Dispatch<React.SetStateAction<PendingApproval[]>>;
  setFilesRefreshTick: React.Dispatch<React.SetStateAction<number>>;
  abortRef: React.MutableRefObject<AbortController | null>;
  activeTurnIdRef: React.MutableRefObject<string>;
  runIdRef: React.MutableRefObject<number>;
  ru: boolean;
  mapStoredMessages: (
    rows: { role: string; content: string; extra: Record<string, unknown>; created: number }[],
  ) => UiChatMessage[];
  applyBackgroundStatus: (
    mapped: UiChatMessage[],
    activeTurn?: { id: string; trace_id?: string; stage?: string } | null,
  ) => UiChatMessage[];
  refreshSessions: () => Promise<boolean>;
  refreshMemories: () => Promise<boolean>;
  refreshTelemetry: () => Promise<void>;
  broadcastSync: (type: "sessions_changed") => void;
  playDoneChime: () => void;
}

export function useChatStream({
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
}: UseChatStreamParams) {
  const sendMessageRef = useRef<(text: string, images: string[], attachments?: ChatAttachment[]) => Promise<void>>(
    async () => {},
  );

  const detachActiveStream = useCallback(() => {
    const nextRun = ++runIdRef.current;
    abortRef.current?.abort();
    abortRef.current = null;
    activeTurnIdRef.current = "";
    setBgTurnId("");
    setPendingApprovals([]);
    useRuntimeStore.getState().patchLiveStream({ active: false });
    return nextRun;
  }, [abortRef, activeTurnIdRef, runIdRef, setBgTurnId, setPendingApprovals]);

  const cancelActiveRun = useCallback(
    async (keepQueue = false) => {
      const tid = activeTurnIdRef.current;
      const hadLocalStream = abortRef.current !== null;
      activeTurnIdRef.current = "";
      setBgTurnId("");
      if (!keepQueue) {
        queuedPayloadRef.current = null;
        setQueuedFollowUp("");
      }
      setPendingApprovals([]);
      useRuntimeStore.getState().patchLiveStream({ active: false });
      abortRef.current?.abort();
      if (!hadLocalStream) {
        abortRef.current = null;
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
    },
    [
      abortRef,
      activeTurnIdRef,
      ephemeralChat,
      queuedPayloadRef,
      ru,
      setBgTurnId,
      setIsRunning,
      setMessages,
      setPendingApprovals,
      setQueuedFollowUp,
    ],
  );

  const queueFollowUp = useCallback(
    (text: string, images: string[] = [], attachments: ChatAttachment[] = []) => {
      if (!text.trim() && images.length === 0 && attachments.length === 0) {
        queuedPayloadRef.current = null;
        setQueuedFollowUp("");
        return;
      }
      queuedPayloadRef.current = { text, images, attachments };
      setQueuedFollowUp(text || (attachments.length > 0 ? attachments.map((a) => a.name).join(", ") : "[image]"));
    },
    [queuedPayloadRef, setQueuedFollowUp],
  );

  const handleSendNow = useCallback(
    async (explicitText?: string, explicitImages?: string[], explicitAttachments?: ChatAttachment[]) => {
      const hasExplicit =
        explicitText !== undefined || explicitImages !== undefined || explicitAttachments !== undefined;
      const prev = queuedPayloadRef.current;
      const target = (explicitText !== undefined ? explicitText : (prev ? prev.text : queuedFollowUp)).trim();
      const imgs = hasExplicit ? (explicitImages ?? []) : (prev?.images ?? []);
      const atts = hasExplicit ? (explicitAttachments ?? []) : (prev?.attachments ?? []);
      if (!target && imgs.length === 0 && atts.length === 0) return;
      const label =
        target || (atts.length > 0 ? atts.map((a) => a.name).join(", ") : "[image]");
      queuedPayloadRef.current = { text: target, images: imgs, attachments: atts };
      setQueuedFollowUp(label);
      await cancelActiveRun(true);
    },
    [queuedFollowUp, queuedPayloadRef, setQueuedFollowUp, cancelActiveRun],
  );

  const handleSendMessage = async (text: string, images: string[], attachments: ChatAttachment[] = []) => {
    if (isRunning || isCompacting) return;
    const prefs = usePrefsStore.getState();
    const t = dict(prefs.lang);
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
    let lastLiveStreamFlush = 0;
    let streamChars = 0;
    let streamModelId = effectiveTurnModelId;
    useRuntimeStore
      .getState()
      .setLiveStream({ active: true, tps: 0, tokens: 0, ttftS: null, elapsedS: 0, modelId: effectiveTurnModelId });

    const resetStreamStats = (modelId: string) => {
      startedPerf = performance.now();
      firstTokPerf = null;
      lastLiveStreamFlush = 0;
      streamChars = 0;
      streamModelId = modelId;
      useRuntimeStore
        .getState()
        .setLiveStream({ active: true, tps: 0, tokens: 0, ttftS: null, elapsedS: 0, modelId });
    };

    const bumpStreamStats = (addedChars: number) => {
      if (addedChars <= 0) return;
      const now = performance.now();
      const isFirst = firstTokPerf === null;
      if (isFirst) firstTokPerf = now;
      const firstTok = firstTokPerf!;
      streamChars += addedChars;
      if (!isFirst && now - lastLiveStreamFlush < LIVE_STREAM_THROTTLE_MS) return;
      lastLiveStreamFlush = now;
      const elapsedS = (now - startedPerf) / 1000;
      const decodeS = Math.max(0.05, (now - firstTok) / 1000);
      const estTok = Math.max(1, Math.round(streamChars / 3.8));
      useRuntimeStore.getState().setLiveStream((prev) => ({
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

    // RAF-batched delta buffer so 100-600 tok/s streams commit to React at most once per frame.
    let pendingText = "";
    let pendingTextBreak = false;
    let pendingReasoning = "";
    let pendingReasoningBreak = false;
    let deltaRafId: number | null = null;

    const cancelDeltaRaf = () => {
      if (deltaRafId !== null && typeof cancelAnimationFrame === "function") {
        cancelAnimationFrame(deltaRafId);
        deltaRafId = null;
      }
    };

    const flushPendingDeltas = () => {
      cancelDeltaRaf();
      if (!pendingText && !pendingReasoning) return;
      if (runIdRef.current !== myRun) {
        pendingText = "";
        pendingTextBreak = false;
        pendingReasoning = "";
        pendingReasoningBreak = false;
        return;
      }
      const textChunk = pendingText;
      const textBreak = pendingTextBreak;
      const reasoningChunk = pendingReasoning;
      const reasoningBreak = pendingReasoningBreak;
      pendingText = "";
      pendingTextBreak = false;
      pendingReasoning = "";
      pendingReasoningBreak = false;
      patchAssistant((cur) => ({
        ...cur,
        ...(reasoningChunk
          ? {
              reasoning: cur.reasoning
                ? reasoningBreak
                  ? `${cur.reasoning}\n\n${reasoningChunk}`
                  : `${cur.reasoning}${reasoningChunk}`
                : reasoningChunk,
            }
          : {}),
        ...(textChunk
          ? {
              text: cur.text
                ? textBreak
                  ? `${cur.text}\n\n${textChunk}`
                  : `${cur.text}${textChunk}`
                : textChunk,
              statusNote: undefined,
            }
          : {}),
      }));
    };

    const scheduleDeltaFlush = () => {
      if (deltaRafId !== null) return;
      if (typeof requestAnimationFrame === "function") {
        deltaRafId = requestAnimationFrame(() => {
          deltaRafId = null;
          flushPendingDeltas();
        });
      } else {
        flushPendingDeltas();
      }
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
          usePrefsStore.getState().setPref("activeProjectId", "");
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

          if (kind === "reasoning_delta") {
            const chunk = String(ev.text || "");
            if (chunk) {
              bumpStreamStats(chunk.length);
              if (!pendingReasoning && needReasoningBreak) {
                pendingReasoningBreak = true;
              }
              needReasoningBreak = false;
              pendingReasoning += chunk;
              scheduleDeltaFlush();
            }
            continue;
          }
          if (kind === "assistant_delta") {
            const chunk = String(ev.text || "");
            if (chunk) {
              bumpStreamStats(chunk.length);
              if (!pendingText && needAssistantBreak) {
                pendingTextBreak = true;
              }
              needAssistantBreak = false;
              pendingText += chunk;
              scheduleDeltaFlush();
            }
            continue;
          }

          // Preserve strict event ordering before any non-delta SSE event mutates state.
          flushPendingDeltas();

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
                session_id: String(ev.session_id || streamSid || sid || ""),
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
            if (
              typeof ev.model === "string" &&
              ev.model &&
              (typeof current === "number" || ev.model !== streamModelId)
            ) {
              resetStreamStats(ev.model);
            }
            patchAssistant((cur) => ({
              ...cur,
              statusNote: String(ev.text || ""),
              turnStep:
                typeof current === "number" && typeof limit === "number" && limit > 0
                  ? { current, limit }
                  : cur.turnStep,
            }));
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
            const label = humanToolName(tname, usePrefsStore.getState().lang);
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
            useRuntimeStore.getState().setLiveStream((prev) => ({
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
            if (usePrefsStore.getState().soundOnDone) playDoneChime();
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
      flushPendingDeltas();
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
      flushPendingDeltas();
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
          const msg = err instanceof Error ? err.message : ru ? "Ошибка запроса" : "Request failed";
          patchAssistant((cur) => ({ ...cur, error: cur.error || msg, statusNote: undefined }));
        } else {
          const rec = await reconcileInterruptedTurn(streamSid);
          if (rec === "none" && runIdRef.current === myRun) {
            const msg = err instanceof Error ? err.message : ru ? "Ошибка запроса" : "Request failed";
            patchAssistant((cur) => ({ ...cur, error: cur.error || msg, statusNote: undefined }));
          } else if (rec === "synced" && !isEphem) {
            void refreshSessions();
            broadcastSync("sessions_changed");
          }
        }
      }
    } finally {
      cancelDeltaRaf();
      if (runIdRef.current === myRun) {
        if (abortRef.current === ac) abortRef.current = null;
        useRuntimeStore.getState().patchLiveStream({ active: false });
        if (!handedToBg) {
          setIsRunning(false);
          setPendingApprovals([]);
          activeTurnIdRef.current = "";
        }
      }
    }
  };

  sendMessageRef.current = handleSendMessage;

  // Auto-dispatch queued follow-up once streaming and compaction both end
  useEffect(() => {
    if (!isRunning && !isCompacting && (queuedFollowUp.trim() || queuedPayloadRef.current)) {
      const payload = queuedPayloadRef.current || { text: queuedFollowUp, images: [], attachments: [] };
      queuedPayloadRef.current = null;
      setQueuedFollowUp("");
      void sendMessageRef.current(payload.text, payload.images, payload.attachments);
    }
  }, [isRunning, isCompacting, queuedFollowUp, queuedPayloadRef, setQueuedFollowUp]);

  const handleRegenerate = useCallback(
    (assistantMsgId: string) => {
      const cur = messagesRef.current;
      const idx = cur.findIndex((m) => m.id === assistantMsgId);
      for (let i = idx - 1; i >= 0; i--) {
        if (cur[i].role === "user") {
          void sendMessageRef.current(cur[i].text, cur[i].images || [], cur[i].attachments || []);
          return;
        }
      }
    },
    [messagesRef],
  );

  const handleContinueStepLimit = useCallback(() => {
    void sendMessageRef.current(
      ru
        ? "Продолжай с последнего чекпоинта и заверши оставшиеся шаги."
        : "Continue from the last checkpoint and finish the remaining steps.",
      [],
    );
  }, [ru]);

  return {
    detachActiveStream,
    cancelActiveRun,
    queueFollowUp,
    handleSendNow,
    handleSendMessage,
    handleRegenerate,
    handleContinueStepLimit,
  };
}
