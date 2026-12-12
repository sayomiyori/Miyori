"use client";

import React from "react";
import { useTheme } from "next-themes";
import { Moon, SlidersHorizontal, Sun, X } from "lucide-react";
import { usePrefsStore } from "@/store/prefs";
import type { AccentTone, FontChoice, TonePreset } from "@/lib/types";

export function SettingsDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { theme, setTheme } = useTheme();
  const prefs = usePrefsStore();

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-dialog-title"
        className="w-full max-w-lg rounded-2xl border border-[var(--border)] bg-[var(--surface)] p-5 shadow-xl"
      >
        <div className="flex items-center justify-between border-b border-[var(--border)] pb-3">
          <div id="settings-dialog-title" className="flex items-center gap-2 font-semibold text-[var(--text)]">
            <SlidersHorizontal className="h-4 w-4 text-[var(--accent)]" />
            <span>Studio Appearance &amp; Agent Customization</span>
          </div>
          <button
            type="button"
            aria-label="Close settings"
            onClick={onClose}
            className="cursor-pointer rounded-lg p-1 text-[var(--muted)] hover:text-[var(--text)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="mt-4 space-y-4 text-sm">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-2)]">Theme Mode</label>
            <div className="grid grid-cols-3 gap-2">
              {(["light", "dark", "system"] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTheme(t)}
                  className={`flex cursor-pointer items-center justify-center gap-1.5 rounded-xl border py-2 text-xs font-medium capitalize ${
                    theme === t
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                      : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
                  }`}
                >
                  {t === "light" && <Sun className="h-3.5 w-3.5" />}
                  {t === "dark" && <Moon className="h-3.5 w-3.5" />}
                  <span>{t}</span>
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-2)]">Accent Tone</label>
            <div className="grid grid-cols-4 gap-2">
              {(
                [
                  { id: "crimson", label: "Muted Red", swatch: "#B24C4A" },
                  { id: "rose", label: "Dusty Rose", swatch: "#A85468" },
                  { id: "terracotta", label: "Terracotta", swatch: "#B45D44" },
                  { id: "graphite", label: "Graphite", swatch: "#4C4646" },
                ] as const
              ).map((a) => (
                <button
                  key={a.id}
                  type="button"
                  onClick={() => prefs.setPref("accent", a.id as AccentTone)}
                  className={`flex cursor-pointer items-center gap-1.5 rounded-xl border px-2.5 py-2 text-xs ${
                    prefs.accent === a.id
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                      : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
                  }`}
                >
                  <span className="h-3 w-3 rounded-full" style={{ backgroundColor: a.swatch }} />
                  <span className="truncate">{a.label}</span>
                </button>
              ))}
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">Typography</label>
              <select
                value={prefs.fontChoice}
                onChange={(e) => prefs.setPref("fontChoice", e.target.value as FontChoice)}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text)]"
              >
                <option value="ibm">IBM Plex Sans</option>
                <option value="inter">Inter</option>
                <option value="system">System UI</option>
                <option value="mono">JetBrains Mono</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
                Font Size ({prefs.fontSize}px)
              </label>
              <input
                type="range"
                min={13}
                max={18}
                value={prefs.fontSize}
                onChange={(e) => prefs.setPref("fontSize", Number(e.target.value))}
                className="mt-2 w-full accent-[var(--accent)]"
              />
            </div>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div>
              <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">Thread Width</label>
              <select
                value={prefs.chatWidth}
                onChange={(e) => prefs.setPref("chatWidth", Number(e.target.value) as 680 | 780 | 960)}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text)]"
              >
                <option value={680}>Compact (680px)</option>
                <option value={780}>Balanced (780px)</option>
                <option value={960}>Wide (960px)</option>
              </select>
            </div>
            <div>
              <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">Default Mood</label>
              <select
                value={prefs.defaultTone}
                onChange={(e) => prefs.setPref("defaultTone", e.target.value as TonePreset)}
                className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs text-[var(--text)]"
              >
                <option value="balanced">Balanced</option>
                <option value="concise">Concise</option>
                <option value="technical">Engineering</option>
                <option value="business_1c">1C Business</option>
                <option value="creative">Creative</option>
              </select>
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              Custom Agent Instructions / Persona Override
            </label>
            <textarea
              rows={2}
              value={prefs.customTone}
              onChange={(e) => prefs.setPref("customTone", e.target.value)}
              placeholder="Optional custom persona instructions applied to every message..."
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none"
            />
          </div>

          <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text-2)]">
            <input
              type="checkbox"
              checked={prefs.showTelemetry}
              onChange={(e) => prefs.setPref("showTelemetry", e.target.checked)}
              className="accent-[var(--accent)]"
            />
            <span>Show live tok/s, prompt tokens, and cache hit telemetry under replies</span>
          </label>

          <label className="flex cursor-pointer items-start gap-2 text-xs text-[var(--text-2)]">
            <input
              type="checkbox"
              checked={prefs.autoCompact}
              onChange={(e) => prefs.setPref("autoCompact", e.target.checked)}
              className="mt-0.5 accent-[var(--accent)]"
            />
            <span>
              Auto-compress context before 512K overflow (explicit notification: masks stale tool outputs,
              checkpoints structured summary, saves durable memories)
            </span>
          </label>
        </div>
      </div>
    </div>
  );
}
