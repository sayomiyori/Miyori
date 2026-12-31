"use client";

import { create } from "zustand";
import type { LiveStreamStats, TelemetrySample, TelemetrySnapshot } from "@/lib/types";

export const INITIAL_LIVE_STREAM: LiveStreamStats = {
  active: false,
  tps: 0,
  tokens: 0,
  ttftS: null,
  elapsedS: 0,
};

interface RuntimeStoreState {
  liveStream: LiveStreamStats;
  telemetrySnapshot: TelemetrySnapshot | null;
  telemetryHistory: TelemetrySample[];
  telemetryPaused: boolean;
  setLiveStream: (next: LiveStreamStats | ((prev: LiveStreamStats) => LiveStreamStats)) => void;
  patchLiveStream: (patch: Partial<LiveStreamStats>) => void;
  resetLiveStream: () => void;
  resetRuntime: () => void;
  setTelemetrySnapshot: (snap: TelemetrySnapshot | null) => void;
  pushTelemetrySample: (sample: TelemetrySample) => void;
  setTelemetryPaused: (paused: boolean) => void;
  toggleTelemetryPaused: () => void;
}

export const useRuntimeStore = create<RuntimeStoreState>()((set) => ({
  liveStream: INITIAL_LIVE_STREAM,
  telemetrySnapshot: null,
  telemetryHistory: [],
  telemetryPaused: false,
  setLiveStream: (next) =>
    set((state) => ({
      liveStream: typeof next === "function" ? next(state.liveStream) : next,
    })),
  patchLiveStream: (patch) =>
    set((state) => ({
      liveStream: { ...state.liveStream, ...patch },
    })),
  resetLiveStream: () => set({ liveStream: INITIAL_LIVE_STREAM }),
  resetRuntime: () =>
    set({
      liveStream: INITIAL_LIVE_STREAM,
      telemetrySnapshot: null,
      telemetryHistory: [],
      telemetryPaused: false,
    }),
  setTelemetrySnapshot: (telemetrySnapshot) => set({ telemetrySnapshot }),
  pushTelemetrySample: (sample) =>
    set((state) => ({
      telemetryHistory: [...state.telemetryHistory.slice(-59), sample],
    })),
  setTelemetryPaused: (telemetryPaused) => set({ telemetryPaused }),
  toggleTelemetryPaused: () => set((state) => ({ telemetryPaused: !state.telemetryPaused })),
}));
