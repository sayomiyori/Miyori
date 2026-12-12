"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type {
  AgentTraits,
  BgGradientId,
  EffortLevel,
  FontChoice,
  SavedRudexPreset,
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
  thinking: boolean;
  effort: EffortLevel;
  defaultTone: TonePreset;
  traits: AgentTraits;
  customTone: string;
  activeProjectId: string;
  autoCompact: boolean;
  useOrchestrator: boolean;
  orchestratorModel: string;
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
  thinking: false,
  effort: "medium",
  defaultTone: "balanced",
  traits: {
    warmth: "default",
    brevity: "balanced",
    structure: "balanced",
    emoji: "none",
  },
  customTone: "",
  activeProjectId: "",
  autoCompact: true,
  useOrchestrator: false,
  orchestratorModel: "",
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
    thinking: state.thinking,
    effort: state.effort,
    defaultTone: state.defaultTone,
    traits: state.traits,
    customTone: state.customTone,
    autoCompact: state.autoCompact,
    useOrchestrator: state.useOrchestrator,
    orchestratorModel: state.orchestratorModel,
    savedPresets: state.savedPresets,
  };
}

export const usePrefsStore = create<PrefsState>()(
  persist(
    (set, get) => ({
      ...DEFAULT_PREFS,
      setPref: (key, val) => set({ [key]: val } as Partial<PrefsState>),
      patchPrefs: (partial) => set({ ...partial } as Partial<PrefsState>),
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
    { name: "miyori-studio-prefs-v2" },
  ),
);
