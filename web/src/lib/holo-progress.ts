import { catalogStageLabel, humanToolName } from "@/lib/i18n";
import type { UiChatMessage, UiLang } from "@/lib/types";
import type { BrandConfig } from "@/components/BrandProvider";

export interface HoloReaction {
  impulseTick?: number;
  attentive?: boolean;
  listening?: boolean;
  attracting?: boolean;
  aimOffset?: { x: number; y: number } | null;
}

export interface HoloSphereMetrics {
  cx: number;
  cy: number;
  r: number;
  vw: number;
  vh: number;
}

export type OrbMode =
  | "idle"
  | "listening"
  | "connecting"
  | "solving"
  | "searching"
  | "working"
  | "composing"
  | "breathing"
  | "complete"
  | "stopped"
  | "error";

export type OrbVariant = "compact" | "standard" | "hero";

const ORB_SEARCH_RE =
  /search|read|view|grep|find|list|glob|browse|inspect|resource|fetch|web|doc|wiki|drive|outline|symbol|lookup|query|onec|ctx_search|auto_review/i;
const ORB_CONNECT_RE = /subagent|swarm|agent|message|mcp|connect|sync|remote|ssh|device|quota|account|auth|login/i;

export function resolveOrbMode(
  activeMsg: UiChatMessage | null | undefined,
  isRunning: boolean,
  settleKind: "complete" | "error" | null,
  pendingApprovalsCount = 0,
  listening = false,
): OrbMode {
  if (pendingApprovalsCount > 0) return "breathing";
  if (!isRunning) {
    if (listening) return "listening";
    if (settleKind === "error") return "error";
    if (settleKind === "complete") return "complete";
    return "idle";
  }
  const statusNote = activeMsg?.statusNote || "";
  if (activeMsg?.stage === "eis") return "searching";
  if (activeMsg?.stage === "tool") return "working";
  if (/подтвержд|approval/i.test(statusNote)) return "breathing";
  const tools = activeMsg?.tools || [];
  const runningTool = [...tools].reverse().find((t) => t.resultText === undefined);
  if (runningTool) {
    const hint = `${runningTool.name} ${runningTool.argsText || ""}`;
    if (ORB_CONNECT_RE.test(hint)) return "connecting";
    if (ORB_SEARCH_RE.test(hint)) return "searching";
    return "working";
  }
  if (/подключ|connecting/i.test(statusNote)) return "connecting";
  if (activeMsg?.text && activeMsg.text.trim()) return "composing";
  return "solving";
}

export function computeHoloProgress({
  activeMsg,
  isRunning,
  settleKind,
  pendingApprovalsCount = 0,
  listening = false,
  lang,
  brand,
}: {
  activeMsg?: UiChatMessage | null;
  isRunning: boolean;
  settleKind: "complete" | "error" | null;
  pendingApprovalsCount?: number;
  listening?: boolean;
  lang: UiLang;
  brand: BrandConfig;
}) {
  const ru = lang !== "en";
  const tools = activeMsg?.tools || [];
  const completedTools = tools.filter((t) => t.resultText !== undefined).length;
  const runningTool = [...tools].reverse().find((t) => t.resultText === undefined);

  const orbMode = resolveOrbMode(activeMsg, isRunning, settleKind, pendingApprovalsCount, listening);
  const isIdle = orbMode === "idle" || orbMode === "listening";
  const isDone = orbMode === "complete";
  const isErr = orbMode === "error";

  const turnStep = activeMsg?.turnStep;
  const pct = isDone
    ? 100
    : isIdle || !turnStep || turnStep.limit <= 0
      ? 0
      : Math.max(0, Math.min(99, Math.floor(((turnStep.current - 1) / turnStep.limit) * 100)));

  const hasReasoning = Boolean(activeMsg?.reasoning?.trim());
  const customNote =
    activeMsg?.statusNote && !/^step \d+:/i.test(activeMsg.statusNote)
      ? activeMsg.statusNote
      : undefined;

  const catalogStage = isRunning && catalogStageLabel(activeMsg?.stage, ru);
  const modeLabel =
    orbMode === "listening"
      ? ru
        ? "Слушает голос…"
        : "Listening…"
      : isIdle
        ? ru
          ? `${brand.agentNameRu} ${brand.agentGenderRu === "m" ? "готов" : "готова"}`
          : `${brand.agentNameEn} ready`
        : orbMode === "complete"
          ? ru
            ? "Готово"
            : "Complete"
          : orbMode === "error"
            ? ru
              ? "Ошибка выполнения"
              : "Execution error"
            : orbMode === "breathing"
              ? ru
                ? "Ждёт подтверждения"
                : "Waiting for approval"
              : orbMode === "connecting"
                ? ru
                  ? "Подключение к модели / MCP"
                  : "Connecting"
                : orbMode === "searching"
                  ? ru
                    ? "Поиск и чтение данных"
                    : "Searching & reading"
                  : orbMode === "working"
                    ? runningTool
                      ? humanToolName(runningTool.name, lang)
                      : ru
                        ? "Выполнение инструмента"
                        : "Running tool"
                    : orbMode === "composing"
                      ? ru
                        ? "Формирует ответ"
                        : "Composing response"
                      : hasReasoning
                        ? ru
                          ? "Думает над задачей"
                          : "Solving & reasoning"
                        : customNote || tools.length > 0
                          ? ru
                            ? "Выполняет задачу"
                            : "Working on task"
                          : ru
                            ? "Генерирует ответ"
                            : "Generating response";

  const subtitle =
    orbMode === "listening"
      ? ru
        ? "Голосовой ввод активен"
        : "Voice input active"
      : isIdle
        ? ru
          ? "Ожидание запроса"
          : "Waiting for prompt"
        : isDone
          ? ru
            ? "Задача завершена"
            : "Task completed"
          : isErr
            ? activeMsg?.error || (ru ? "Выполнение прервано" : "Execution failed")
            : runningTool
              ? ru
                ? `Выполняется: ${humanToolName(runningTool.name, lang)}`
                : `Running: ${humanToolName(runningTool.name, lang)}`
              : activeMsg?.text?.trim()
                ? ru
                  ? "Потоковая запись ответа…"
                  : "Streaming response…"
                : customNote
                  ? customNote
                  : hasReasoning
                    ? ru
                      ? `Размышляет · ${activeMsg!.reasoning!.length.toLocaleString()} симв.`
                      : `Reasoning · ${activeMsg!.reasoning!.length.toLocaleString()} chars`
                    : tools.length > 0
                      ? ru
                        ? `Шаг выполнен: ${humanToolName(tools[tools.length - 1].name, lang)}`
                        : `Completed: ${humanToolName(tools[tools.length - 1].name, lang)}`
                      : ru
                        ? "Обработка запроса…"
                        : "Processing request…";

  return {
    orbMode,
    isIdle,
    isDone,
    isErr,
    pct,
    modeLabel: catalogStage || modeLabel,
    subtitle:
      catalogStage && activeMsg?.traceId
        ? `${ru ? "ID запроса" : "Request ID"} ${activeMsg.traceId}`
        : subtitle,
    tools,
    completedTools,
    totalTools: tools.length,
    runningTool,
  };
}
