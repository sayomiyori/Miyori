"use client";

import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { AccentTone, FontChoice, TonePreset } from "@/lib/types";

interface PrefsState {
  accent: AccentTone;
  fontChoice: FontChoice;
  fontSize: number;
  chatWidth: 680 | 780 | 960;
  showTelemetry: boolean;
  defaultTone: TonePreset;
  customTone: string;
  activeProjectId: string;
  autoCompact: boolean;
  setPref: <K extends keyof Omit<PrefsState, "setPref">>(key: K, val: PrefsState[K]) => void;
}

export const usePrefsStore = create<PrefsState>()(
  persist(
    (set) => ({
      accent: "crimson",
      fontChoice: "ibm",
      fontSize: 15,
      chatWidth: 780,
      showTelemetry: true,
      defaultTone: "balanced",
      customTone: "",
      activeProjectId: "",
      autoCompact: true,
      setPref: (key, val) => set({ [key]: val } as Partial<PrefsState>),
    }),
    { name: "miyori-studio-prefs-v1" },
  ),
);
