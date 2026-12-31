"use client";

import React from "react";
import { Check } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import {
  BG_GRADIENTS,
  CORNER_PRESETS,
  RUDEX_THEMES,
  UI_STYLE_OPTIONS,
} from "@/lib/rudex-themes";
import type { BgGradientId, FontChoice, UiStyleId } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

const APPEARANCE_BLOCK_TERMS = [
  ["тема", "цвет", "цвета", "theme", "color", "claude", "codex", "opencode", "tokyo", "miyori", "dark", "light", "hex"],
  ["стиль", "style", "layout", "antigravity", "claude", "codex", "opencode"],
  ["радиус", "скругл", "radius", "corner", "градиент", "граф", "gradient", "фон", "стекло", "glass", "обои", "wallpaper", "blur", "размыт", "плотность", "opacity", "снег", "snow", "дзен", "zen", "atmosphere", "атмосфера"],
  ["шрифт", "шрифты", "font", "size", "размер", "ширина", "width"],
];

interface AppearanceTabProps {
  searchQuery: string;
  currentTabMatches: boolean;
}

export function AppearanceTab({ searchQuery, currentTabMatches }: AppearanceTabProps) {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      themePreset: s.themePreset,
      customBg: s.customBg,
      customSurface: s.customSurface,
      customText: s.customText,
      customAccent: s.customAccent,
      uiStyle: s.uiStyle,
      cornerRadius: s.cornerRadius,
      bgGradient: s.bgGradient,
      wallpaperUrl: s.wallpaperUrl,
      glassBlur: s.glassBlur,
      surfaceOpacity: s.surfaceOpacity,
      atmosphereSnow: s.atmosphereSnow,
      zenMode: s.zenMode,
      uiFont: s.uiFont,
      chatFont: s.chatFont,
      codeFont: s.codeFont,
      fontSize: s.fontSize,
      chatWidth: s.chatWidth,
      setPref: s.setPref,
    })),
  );
  const ru = prefs.lang !== "en";
  const q = searchQuery;
  const appearanceHasTermMatch =
    !q || APPEARANCE_BLOCK_TERMS.some((terms) => terms.some((x) => x.toLowerCase().includes(q)));
  const matchAppearanceBlock = (idx: number) =>
    !q || !currentTabMatches || !appearanceHasTermMatch || APPEARANCE_BLOCK_TERMS[idx].some((x) => x.toLowerCase().includes(q));

  return (
    <div className="space-y-6">
      {matchAppearanceBlock(0) && (
        <div>
          <div className="mb-2 flex items-center justify-between">
            <span className="text-xs font-medium text-[var(--muted)]">
              {ru ? "Темы Rudex и Miyori" : "Rudex & Miyori Themes"}
            </span>
            <button
              type="button"
              onClick={() => prefs.setPref("themePreset", "custom")}
              className={`cursor-pointer rounded-lg border px-2.5 py-1 text-xs ${
                prefs.themePreset === "custom"
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)]"
              }`}
            >
              {ru ? "Своя тема (HEX)" : "Custom Hex"}
            </button>
          </div>

          <div className="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-5">
            {RUDEX_THEMES.map((th) => {
              const active = prefs.themePreset === th.id;
              return (
                <button
                  key={th.id}
                  type="button"
                  onClick={() => prefs.setPref("themePreset", th.id)}
                  className={`flex cursor-pointer flex-col gap-1.5 rounded-xl border p-2 text-left text-xs transition-colors ${
                    active
                      ? "border-[var(--accent)] ring-1 ring-[var(--accent)]"
                      : "border-[var(--border)] hover:border-[var(--accent)]"
                  }`}
                  style={{ backgroundColor: th.bg, color: th.text }}
                >
                  <div className="flex items-center justify-between">
                    <div className="flex items-center gap-1" aria-hidden="true">
                      <span className="h-3 w-3 rounded-full" style={{ backgroundColor: th.accent }} />
                      <span className="h-3 w-3 rounded-full border border-white/20" style={{ backgroundColor: th.surface }} />
                    </div>
                    {active && <Check className="h-3.5 w-3.5" style={{ color: th.accent }} />}
                  </div>
                  <span className="truncate font-medium">{ru ? th.nameRu : th.nameEn}</span>
                </button>
              );
            })}
          </div>

          {prefs.themePreset === "custom" && (
            <div className="mt-3 grid grid-cols-2 gap-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 sm:grid-cols-4">
              {([
                { k: "customBg", label: ru ? "Фон" : "Background" },
                { k: "customSurface", label: ru ? "Карточки" : "Surface" },
                { k: "customText", label: ru ? "Текст" : "Text" },
                { k: "customAccent", label: ru ? "Акцент" : "Accent" },
              ] as const).map((c) => (
                <label key={c.k} className="flex items-center justify-between gap-2 text-xs">
                  <span>{c.label}</span>
                  <input
                    type="color"
                    value={prefs[c.k]}
                    onChange={(e) => prefs.setPref(c.k, e.target.value)}
                    className="h-7 w-10 cursor-pointer rounded border border-[var(--border)] bg-transparent"
                  />
                </label>
              ))}
            </div>
          )}
        </div>
      )}

      {matchAppearanceBlock(1) && (
        <div>
          <div className="mb-2 block text-xs font-medium text-[var(--muted)]">
            {ru ? "Стиль интерфейса (UI Layout)" : "UI Layout Style"}
          </div>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4">
            {UI_STYLE_OPTIONS.map((st) => {
              const active = prefs.uiStyle === st.id;
              return (
                <button
                  key={st.id}
                  type="button"
                  onClick={() => prefs.setPref("uiStyle", st.id as UiStyleId)}
                  className={`cursor-pointer rounded-xl border p-2.5 text-left text-xs ${
                    active
                      ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                      : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
                  }`}
                >
                  <div className="font-semibold">{ru ? st.labelRu : st.labelEn}</div>
                  <div className="mt-1 text-[11px] opacity-80">{ru ? st.descRu : st.descEn}</div>
                </button>
              );
            })}
          </div>
        </div>
      )}

      {matchAppearanceBlock(2) && (
        <div className="grid grid-cols-1 gap-4 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3.5 sm:grid-cols-2">
          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-2)]">
              {ru ? "Скругление элементов" : "Corner Radius"}
            </label>
            <div className="flex flex-wrap gap-1.5">
              {CORNER_PRESETS.map((cr) => (
                <button
                  key={cr.value}
                  type="button"
                  onClick={() => prefs.setPref("cornerRadius", cr.value)}
                  className={`cursor-pointer rounded-lg border px-2 py-1 text-xs ${
                    prefs.cornerRadius === cr.value
                      ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                      : "border-[var(--border)] text-[var(--text-2)]"
                  }`}
                >
                  {ru ? cr.labelRu : cr.labelEn}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="mb-1.5 block text-xs font-medium text-[var(--text-2)]">
              {ru ? "Градиент / фон" : "Background Gradient"}
            </label>
            <div className="flex flex-wrap gap-1.5">
              {BG_GRADIENTS.map((bg) => (
                <button
                  key={bg.id}
                  type="button"
                  onClick={() => prefs.setPref("bgGradient", bg.id as BgGradientId)}
                  className={`cursor-pointer rounded-lg border px-2 py-1 text-xs ${
                    prefs.bgGradient === bg.id
                      ? "border-[var(--accent)] bg-[var(--surface)] text-[var(--accent)]"
                      : "border-[var(--border)] text-[var(--text-2)]"
                  }`}
                >
                  {ru ? bg.labelRu : bg.labelEn}
                </button>
              ))}
            </div>
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              {ru ? `Размытие стекла (${prefs.glassBlur}px)` : `Glass Blur (${prefs.glassBlur}px)`}
            </label>
            <input
              aria-label={ru ? "Размытие стекла" : "Glass Blur"}
              type="range"
              min={0}
              max={20}
              value={prefs.glassBlur}
              onChange={(e) => prefs.setPref("glassBlur", Number(e.target.value))}
              className="w-full accent-[var(--accent)]"
            />
          </div>

          <div>
            <label className="mb-1 block text-xs font-medium text-[var(--text-2)]">
              {ru ? `Плотность карточек (${prefs.surfaceOpacity}%)` : `Card Opacity (${prefs.surfaceOpacity}%)`}
            </label>
            <input
              aria-label={ru ? "Плотность карточек" : "Card Opacity"}
              type="range"
              min={75}
              max={100}
              value={prefs.surfaceOpacity}
              onChange={(e) => prefs.setPref("surfaceOpacity", Number(e.target.value))}
              className="w-full accent-[var(--accent)]"
            />
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 sm:col-span-2">
            <div className="min-w-0 flex-1">
              <input
                aria-label={ru ? "URL обоев фона" : "Background wallpaper URL"}
                value={prefs.wallpaperUrl}
                onChange={(e) => prefs.setPref("wallpaperUrl", e.target.value)}
                placeholder={ru ? "URL обоев фона (необязательно)..." : "Custom background wallpaper URL..."}
                className="w-full rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1.5 text-xs focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
              />
            </div>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text)]">
              <input type="checkbox" checked={prefs.atmosphereSnow} onChange={(e) => prefs.setPref("atmosphereSnow", e.target.checked)} className="accent-[var(--accent)]" />
              <span>{ru ? "Атмосфера / лёгкий снег" : "Subtle snow atmosphere"}</span>
            </label>
            <label className="flex cursor-pointer items-center gap-2 text-xs text-[var(--text)]">
              <input type="checkbox" checked={prefs.zenMode} onChange={(e) => prefs.setPref("zenMode", e.target.checked)} className="accent-[var(--accent)]" />
              <span>{ru ? "Дзен-режим (Ctrl+Alt+H)" : "Zen mode (Ctrl+Alt+H)"}</span>
            </label>
          </div>
        </div>
      )}

      {matchAppearanceBlock(3) && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          <div>
            <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Шрифт UI" : "UI Font"}</label>
            <select
              aria-label={ru ? "Шрифт UI" : "UI Font"}
              value={prefs.uiFont}
              onChange={(e) => prefs.setPref("uiFont", e.target.value as FontChoice)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
            >
              <option value="ibm">IBM Plex Sans</option>
              <option value="inter">Inter</option>
              <option value="system">System UI</option>
              <option value="mono">JetBrains Mono</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Шрифт чата" : "Chat Font"}</label>
            <select
              aria-label={ru ? "Шрифт чата" : "Chat Font"}
              value={prefs.chatFont}
              onChange={(e) => prefs.setPref("chatFont", e.target.value as FontChoice)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
            >
              <option value="ibm">IBM Plex Sans</option>
              <option value="inter">Inter</option>
              <option value="system">System UI</option>
              <option value="mono">JetBrains Mono</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Шрифт кода" : "Code Font"}</label>
            <select
              aria-label={ru ? "Шрифт кода" : "Code Font"}
              value={prefs.codeFont}
              onChange={(e) => prefs.setPref("codeFont", e.target.value as FontChoice)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
            >
              <option value="mono">JetBrains Mono</option>
              <option value="ibm">IBM Plex Sans</option>
              <option value="system">System Mono</option>
            </select>
          </div>
          <div>
            <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? `Размер (${prefs.fontSize}px)` : `Size (${prefs.fontSize}px)`}</label>
            <input
              aria-label={ru ? "Размер шрифта" : "Font size"}
              type="range"
              min={13}
              max={18}
              value={prefs.fontSize}
              onChange={(e) => prefs.setPref("fontSize", Number(e.target.value))}
              className="mt-2.5 w-full accent-[var(--accent)]"
            />
          </div>
          <div>
            <label className="mb-1 block text-xs text-[var(--text-2)]">{ru ? "Ширина ленты" : "Thread Width"}</label>
            <select
              aria-label={ru ? "Ширина ленты" : "Thread Width"}
              value={prefs.chatWidth}
              onChange={(e) => prefs.setPref("chatWidth", Number(e.target.value) as 680 | 780 | 960)}
              className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-2.5 py-2 text-xs"
            >
              <option value={680}>{ru ? "Узкая (680px)" : "Compact (680px)"}</option>
              <option value={780}>{ru ? "Средняя (780px)" : "Balanced (780px)"}</option>
              <option value={960}>{ru ? "Широкая (960px)" : "Wide (960px)"}</option>
            </select>
          </div>
        </div>
      )}
    </div>
  );
}
