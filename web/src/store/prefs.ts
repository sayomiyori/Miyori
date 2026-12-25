"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type {
  AccountPromptProfile,
  AgentMode,
  AgentTraits,
  AutoReviewTrigger,
  BgGradientId,
  EffortLevel,
  FontChoice,
  PermissionMode,
  SavedRudexPreset,
  SendKeyMode,
  TelemetryHudMode,
  TonePreset,
  UiLang,
  UiStyleId,
} from "@/lib/types";

export interface PrefsData {
  lang: UiLang;
  themePreset: string;
  customBg: string;
  customSurface: string;
  customText: string;
  customAccent: string;
  uiStyle: UiStyleId;
  cornerRadius: 0 | 6 | 12 | 16 | 24;
  bgGradient: BgGradientId;
  wallpaperUrl: string;
  glassBlur: number;
  surfaceOpacity: number;
  atmosphereSnow: boolean;
  zenMode: boolean;
  uiFont: FontChoice;
  chatFont: FontChoice;
  codeFont: FontChoice;
  fontSize: number;
  chatWidth: 680 | 780 | 960;
  showTelemetry: boolean;
  // Chat behavior & telemetry HUD
  sendKey: SendKeyMode;
  autoScroll: boolean;
  autoExpandThinking: boolean;
  autoExpandTools: boolean;
  soundOnDone: boolean;
  telemetryHudEnabled: boolean;
  telemetryHudMode: TelemetryHudMode;
  telemetryHudCollapsed: boolean;
  telemetryHudPos: { x: number; y: number };
  grafanaEmbedUrl: string;
  // Personalization & Memory
  aboutUser: string;
  accountProfile: AccountPromptProfile;
  modelPrompts: Record<string, string>;
  defaultTone: TonePreset;
  traits: AgentTraits;
  customTone: string;
  memoryEnabled: boolean;
  autoExtractMemory: boolean;
  // Model & Context 512K
  thinking: boolean;
  effort: EffortLevel;
  temperature: number;
  topP: number;
  maxSteps: number;
  maxStepsSchema?: number;
  cachePrompt: boolean;
  autoCompact: boolean;
  autoCompactThreshold: number;
  ctxExternalizeChars: number;
  // Tools & Security Permissions
  permissionMode: PermissionMode;
  disabledTools: string[];
  // Voice & Audio
  sttAutoSend: boolean;
  ttsEnabled: boolean;
  ttsRate: number;
  ttsVoice: string;
  // Workspace / API
  activeProjectId: string;
  useOrchestrator: boolean;
  orchestratorModel: string;
  agentMode: AgentMode;
  workerModel: string;
  reviewModel: string;
  autoReviewTrigger: AutoReviewTrigger;
  autoReviewMaxRounds: 1 | 2 | 3;
  savedPresets: SavedRudexPreset[];
  promptHistory: string[];
}

export const DEFAULT_PREFS: PrefsData = {
  lang: "ru",
  themePreset: "miyori-light",
  customBg: "#faf9f7",
  customSurface: "#ffffff",
  customText: "#1b1717",
  customAccent: "#b24c4a",
  uiStyle: "antigravity",
  cornerRadius: 16,
  bgGradient: "none",
  wallpaperUrl: "",
  glassBlur: 0,
  surfaceOpacity: 100,
  atmosphereSnow: false,
  zenMode: false,
  uiFont: "ibm",
  chatFont: "ibm",
  codeFont: "mono",
  fontSize: 15,
  chatWidth: 780,
  showTelemetry: true,
  sendKey: "enter",
  autoScroll: true,
  autoExpandThinking: false,
  autoExpandTools: false,
  soundOnDone: false,
  telemetryHudEnabled: true,
  telemetryHudMode: "docked",
  telemetryHudCollapsed: false,
  telemetryHudPos: { x: 24, y: 84 },
  grafanaEmbedUrl: "",
  aboutUser: "",
  accountProfile: "auto",
  modelPrompts: {},
  defaultTone: "balanced",
  traits: {
    warmth: "default",
    brevity: "balanced",
    structure: "balanced",
    emoji: "none",
  },
  customTone: "",
  memoryEnabled: true,
  autoExtractMemory: true,
  thinking: false,
  effort: "medium",
  temperature: 0.6,
  topP: 0.95,
  maxSteps: 0,
  maxStepsSchema: 2,
  cachePrompt: true,
  autoCompact: true,
  autoCompactThreshold: 85,
  ctxExternalizeChars: 16000,
  permissionMode: "auto",
  disabledTools: [],
  sttAutoSend: false,
  ttsEnabled: true,
  ttsRate: 1.0,
  ttsVoice: "",
  activeProjectId: "",
  useOrchestrator: false,
  orchestratorModel: "",
  agentMode: "direct",
  workerModel: "",
  reviewModel: "",
  autoReviewTrigger: "after_edits",
  autoReviewMaxRounds: 2,
  savedPresets: [],
  promptHistory: [],
};

interface PrefsState extends PrefsData {
  setPref: <K extends keyof PrefsData>(key: K, val: PrefsData[K]) => void;
  patchPrefs: (partial: Partial<PrefsData>) => void;
  pushPromptHistory: (prompt: string) => void;
  resetAppearance: () => void;
  exportProfileJson: () => string;
}

export function extractSyncablePrefs(state: PrefsData): Partial<PrefsData> {
  return {
    lang: state.lang,
    themePreset: state.themePreset,
    customBg: state.customBg,
    customSurface: state.customSurface,
    customText: state.customText,
    customAccent: state.customAccent,
    uiStyle: state.uiStyle,
    cornerRadius: state.cornerRadius,
    bgGradient: state.bgGradient,
    wallpaperUrl: state.wallpaperUrl,
    glassBlur: state.glassBlur,
    surfaceOpacity: state.surfaceOpacity,
    atmosphereSnow: state.atmosphereSnow,
    uiFont: state.uiFont,
    chatFont: state.chatFont,
    codeFont: state.codeFont,
    fontSize: state.fontSize,
    chatWidth: state.chatWidth,
    showTelemetry: state.showTelemetry,
    sendKey: state.sendKey,
    autoScroll: state.autoScroll,
    autoExpandThinking: state.autoExpandThinking,
    autoExpandTools: state.autoExpandTools,
    soundOnDone: state.soundOnDone,
    telemetryHudEnabled: state.telemetryHudEnabled,
    telemetryHudMode: state.telemetryHudMode,
    telemetryHudCollapsed: state.telemetryHudCollapsed,
    telemetryHudPos: state.telemetryHudPos,
    grafanaEmbedUrl: state.grafanaEmbedUrl,
    aboutUser: state.aboutUser,
    accountProfile: state.accountProfile,
    modelPrompts: state.modelPrompts,
    defaultTone: state.defaultTone,
    traits: state.traits,
    customTone: state.customTone,
    memoryEnabled: state.memoryEnabled,
    autoExtractMemory: state.autoExtractMemory,
    thinking: state.thinking,
    effort: state.effort,
    temperature: state.temperature,
    topP: state.topP,
    maxSteps: state.maxSteps,
    maxStepsSchema: state.maxStepsSchema ?? 2,
    cachePrompt: state.cachePrompt,
    autoCompact: state.autoCompact,
    autoCompactThreshold: state.autoCompactThreshold,
    ctxExternalizeChars: state.ctxExternalizeChars,
    permissionMode: state.permissionMode,
    disabledTools: state.disabledTools,
    sttAutoSend: state.sttAutoSend,
    ttsEnabled: state.ttsEnabled,
    ttsRate: state.ttsRate,
    ttsVoice: state.ttsVoice,
    useOrchestrator: state.useOrchestrator,
    orchestratorModel: state.orchestratorModel,
    agentMode: state.agentMode,
    workerModel: state.workerModel,
    reviewModel: state.reviewModel,
    autoReviewTrigger: state.autoReviewTrigger,
    autoReviewMaxRounds: state.autoReviewMaxRounds,
    savedPresets: state.savedPresets,
  };
}

export function sanitizePrefsPatch(raw: unknown): Partial<PrefsData> {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) return {};
  const src = raw as Record<string, unknown>;
  const out: Partial<PrefsData> = {};

  const boolKeys: (keyof PrefsData)[] = [
    "atmosphereSnow", "zenMode", "showTelemetry", "autoScroll",
    "autoExpandThinking", "autoExpandTools", "soundOnDone",
    "telemetryHudEnabled", "telemetryHudCollapsed", "memoryEnabled",
    "autoExtractMemory", "thinking", "cachePrompt", "autoCompact",
    "sttAutoSend", "ttsEnabled", "useOrchestrator",
  ];
  for (const k of boolKeys) {
    if (typeof src[k] === "boolean") {
      (out as Record<string, unknown>)[k] = src[k];
    }
  }

  const strKeys: (keyof PrefsData)[] = [
    "themePreset", "customBg", "customSurface", "customText", "customAccent",
    "wallpaperUrl", "grafanaEmbedUrl", "aboutUser", "customTone", "ttsVoice",
    "activeProjectId", "orchestratorModel", "workerModel", "reviewModel",
  ];
  for (const k of strKeys) {
    if (typeof src[k] === "string") {
      (out as Record<string, unknown>)[k] = src[k];
    }
  }

  const numBounds: [keyof PrefsData, number, number][] = [
    ["glassBlur", 0, 40],
    ["surfaceOpacity", 20, 100],
    ["fontSize", 11, 24],
    ["temperature", 0, 2],
    ["topP", 0, 1],
    ["maxSteps", 0, 500],
    ["maxStepsSchema", 0, 10],
    ["autoCompactThreshold", 30, 99],
    ["ctxExternalizeChars", 1000, 500000],
    ["ttsRate", 0.25, 3],
  ];
  for (const [k, min, max] of numBounds) {
    const v = src[k];
    if (typeof v === "number" && Number.isFinite(v)) {
      (out as Record<string, unknown>)[k] = Math.max(min, Math.min(max, v));
    }
  }

  if (src.cornerRadius === 0 || src.cornerRadius === 6 || src.cornerRadius === 12 || src.cornerRadius === 16 || src.cornerRadius === 24) {
    out.cornerRadius = src.cornerRadius;
  }
  if (src.chatWidth === 680 || src.chatWidth === 780 || src.chatWidth === 960) {
    out.chatWidth = src.chatWidth;
  }

  if (src.lang === "ru" || src.lang === "en") out.lang = src.lang;
  if (src.telemetryHudMode === "docked" || src.telemetryHudMode === "floating") out.telemetryHudMode = src.telemetryHudMode;
  if (src.sendKey === "enter" || src.sendKey === "ctrl_enter") out.sendKey = src.sendKey;
  if (src.effort === "low" || src.effort === "medium" || src.effort === "high" || src.effort === "max") out.effort = src.effort;
  if (src.permissionMode === "auto" || src.permissionMode === "ask" || src.permissionMode === "safe_read" || src.permissionMode === "no_shell") {
    out.permissionMode = src.permissionMode;
  }
  if (src.agentMode === "direct" || src.agentMode === "orchestrator" || src.agentMode === "auto_review") out.agentMode = src.agentMode;
  if (src.autoReviewTrigger === "after_edits" || src.autoReviewTrigger === "always") out.autoReviewTrigger = src.autoReviewTrigger;
  if (src.autoReviewMaxRounds === 1 || src.autoReviewMaxRounds === 2 || src.autoReviewMaxRounds === 3) out.autoReviewMaxRounds = src.autoReviewMaxRounds;
  if (src.uiStyle === "antigravity" || src.uiStyle === "claude" || src.uiStyle === "codex" || src.uiStyle === "opencode") {
    out.uiStyle = src.uiStyle;
  }
  if (
    src.bgGradient === "none" ||
    src.bgGradient === "warm-glow" ||
    src.bgGradient === "northern-mist" ||
    src.bgGradient === "crimson-aurora" ||
    src.bgGradient === "midnight-grid"
  ) {
    out.bgGradient = src.bgGradient;
  }
  if (src.uiFont === "ibm" || src.uiFont === "inter" || src.uiFont === "system" || src.uiFont === "mono") {
    out.uiFont = src.uiFont;
  }
  if (src.chatFont === "ibm" || src.chatFont === "inter" || src.chatFont === "system" || src.chatFont === "mono") {
    out.chatFont = src.chatFont;
  }
  if (src.codeFont === "ibm" || src.codeFont === "inter" || src.codeFont === "system" || src.codeFont === "mono") {
    out.codeFont = src.codeFont;
  }
  if (src.accountProfile === "auto" || src.accountProfile === "team" || src.accountProfile === "engineering") {
    out.accountProfile = src.accountProfile;
  }
  if (typeof src.defaultTone === "string") {
    out.defaultTone = src.defaultTone as TonePreset;
  }

  if (src.telemetryHudPos && typeof src.telemetryHudPos === "object" && !Array.isArray(src.telemetryHudPos)) {
    const p = src.telemetryHudPos as { x?: unknown; y?: unknown };
    if (typeof p.x === "number" && Number.isFinite(p.x) && typeof p.y === "number" && Number.isFinite(p.y)) {
      out.telemetryHudPos = { x: Math.round(p.x), y: Math.round(p.y) };
    }
  }

  if (Array.isArray(src.disabledTools)) {
    out.disabledTools = src.disabledTools.filter((x): x is string => typeof x === "string");
  }
  if (Array.isArray(src.promptHistory)) {
    out.promptHistory = src.promptHistory.filter((x): x is string => typeof x === "string").slice(0, 20);
  }
  if (Array.isArray(src.savedPresets)) {
    out.savedPresets = src.savedPresets.filter(
      (x): x is SavedRudexPreset =>
        Boolean(x) && typeof x === "object" && !Array.isArray(x) &&
        typeof (x as SavedRudexPreset).id === "string" &&
        typeof (x as SavedRudexPreset).name === "string",
    );
  }
  if (src.modelPrompts && typeof src.modelPrompts === "object" && !Array.isArray(src.modelPrompts)) {
    const cleanMp: Record<string, string> = {};
    for (const [k, v] of Object.entries(src.modelPrompts as Record<string, unknown>)) {
      if (typeof v === "string") cleanMp[k] = v;
    }
    out.modelPrompts = cleanMp;
  }
  if (src.traits && typeof src.traits === "object" && !Array.isArray(src.traits)) {
    const tr = src.traits as Record<string, unknown>;
    out.traits = {
      warmth: typeof tr.warmth === "string" ? (tr.warmth as AgentTraits["warmth"]) : DEFAULT_PREFS.traits.warmth,
      brevity: typeof tr.brevity === "string" ? (tr.brevity as AgentTraits["brevity"]) : DEFAULT_PREFS.traits.brevity,
      structure: typeof tr.structure === "string" ? (tr.structure as AgentTraits["structure"]) : DEFAULT_PREFS.traits.structure,
      emoji: typeof tr.emoji === "string" ? (tr.emoji as AgentTraits["emoji"]) : DEFAULT_PREFS.traits.emoji,
    };
  }
  return out;
}

export const usePrefsStore = create<PrefsState>()(
  persist(
    (set, get) => ({
      ...DEFAULT_PREFS,
      setPref: (key, val) =>
        set(
          key === "maxSteps"
            ? ({ maxSteps: val, maxStepsSchema: 2 } as Partial<PrefsState>)
            : ({ [key]: val } as Partial<PrefsState>),
        ),
      patchPrefs: (partial) => {
        const next: Partial<PrefsState> = sanitizePrefsPatch(partial);
        if (next.maxSteps === 32 && (next.maxStepsSchema ?? 0) < 2) {
          next.maxSteps = 0;
          next.maxStepsSchema = 2;
        }
        set(next);
      },
      pushPromptHistory: (prompt) => {
        const clean = prompt.trim();
        if (!clean) return;
        const next = [clean, ...get().promptHistory.filter((x) => x !== clean)].slice(0, 20);
        set({ promptHistory: next });
      },
      resetAppearance: () =>
        set({
          themePreset: DEFAULT_PREFS.themePreset,
          uiStyle: DEFAULT_PREFS.uiStyle,
          cornerRadius: DEFAULT_PREFS.cornerRadius,
          bgGradient: DEFAULT_PREFS.bgGradient,
          wallpaperUrl: "",
          glassBlur: 0,
          surfaceOpacity: 100,
          atmosphereSnow: false,
          zenMode: false,
          uiFont: DEFAULT_PREFS.uiFont,
          chatFont: DEFAULT_PREFS.chatFont,
          codeFont: DEFAULT_PREFS.codeFont,
          fontSize: DEFAULT_PREFS.fontSize,
          chatWidth: DEFAULT_PREFS.chatWidth,
        }),
      exportProfileJson: () => JSON.stringify(extractSyncablePrefs(get()), null, 2),
    }),
    {
      name: "miyori-studio-prefs-v2",
      version: 2,
      migrate: (persisted, version) => {
        const data = sanitizePrefsPatch(persisted);
        if (version < 2 && data.maxSteps === 32 && (data.maxStepsSchema ?? 0) < 2) {
          data.maxSteps = 0;
          data.maxStepsSchema = 2;
        }
        return data as PrefsState;
      },
      merge: (persisted, current) => ({
        ...current,
        ...sanitizePrefsPatch(persisted),
      }),
    },
  ),
);
