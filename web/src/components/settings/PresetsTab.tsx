"use client";

import React, { useState } from "react";
import { Download, Plus, RotateCcw, Trash2, Upload } from "lucide-react";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
import { STARTER_PRESETS } from "@/lib/presets";
import { extractSyncablePrefs, usePrefsStore } from "@/store/prefs";

export function PresetsTab() {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      savedPresets: s.savedPresets,
      setPref: s.setPref,
      patchPrefs: s.patchPrefs,
      resetAppearance: s.resetAppearance,
      exportProfileJson: s.exportProfileJson,
    })),
  );
  const ru = prefs.lang !== "en";
  const [presetName, setPresetName] = useState("");

  const handleSavePreset = () => {
    const clean = presetName.trim();
    if (!clean) return;
    const st = usePrefsStore.getState();
    const next = [
      {
        id: `rp_${Date.now()}`,
        name: clean,
        created: Date.now(),
        data: extractSyncablePrefs(st),
      },
      ...st.savedPresets,
    ].slice(0, 12);
    prefs.setPref("savedPresets", next);
    setPresetName("");
    toast.success(ru ? `Пресет «${clean}» сохранён` : `Preset "${clean}" saved`);
  };

  const handleExportProfile = () => {
    const blob = new Blob([prefs.exportProfileJson()], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "miyori-rudex-profile.json";
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleImportProfile = (file: File | undefined) => {
    if (!file) return;
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const parsed = JSON.parse(String(reader.result || "{}"));
        if (parsed && typeof parsed === "object") {
          prefs.patchPrefs(parsed);
          toast.success(ru ? "Профиль оформления импортирован" : "Profile imported");
        }
      } catch {
        toast.error(ru ? "Некорректный JSON-файл профиля" : "Invalid profile JSON");
      }
    };
    reader.readAsText(file);
  };

  return (
    <div className="space-y-5">
      <div className="rounded-xl border border-[var(--accent-border)] bg-[var(--accent-soft)] px-4 py-3 text-xs text-[var(--text)]">
        <div className="font-semibold">
          {ru ? "Что такое пресеты (рабочие профили)?" : "What are Workspace Presets?"}
        </div>
        <p className="mt-1 leading-relaxed text-[var(--text-2)]">
          {ru
            ? "Пресет — это готовый профиль окружения в 1 клик. Он одновременно переключает визуальную тему Rudex, стиль интерфейса, манеру ответа агента, температуру генерации, виджет телеметрии и уровень прав доступа (например, «Только чтение»)."
            : "A preset switches your entire Miyori workspace in one click: Rudex visual theme, layout style, conversational demeanor, temperature, telemetry HUD and execution permissions."}
        </p>
      </div>

      <div>
        <div className="mb-2 text-xs font-medium text-[var(--muted)]">
          {ru ? "Готовые рабочие профили" : "Starter Profiles"}
        </div>
        <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {STARTER_PRESETS.map((sp) => (
            <div
              key={sp.id}
              className="flex flex-col justify-between rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-xs"
            >
              <div>
                <div className="flex items-center justify-between gap-2">
                  <div className="flex items-center gap-2 font-semibold text-[var(--text)]">
                    <span
                      aria-hidden="true"
                      className="inline-block h-3 w-3 shrink-0 rounded-full border border-black/15"
                      style={{ backgroundColor: sp.accentHex }}
                    />
                    <span>{ru ? sp.nameRu : sp.nameEn}</span>
                  </div>
                </div>
                <p className="mt-1 text-[11px] leading-relaxed text-[var(--text-2)]">
                  {ru ? sp.descRu : sp.descEn}
                </p>
                <div className="mt-2 flex flex-wrap gap-1">
                  {(ru ? sp.badges : sp.badgesEn).map((b) => (
                    <span
                      key={b}
                      className="rounded-md border border-[var(--border)] bg-[var(--surface)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--muted)]"
                    >
                      {b}
                    </span>
                  ))}
                </div>
              </div>
              <div className="mt-3 flex justify-end">
                <button
                  type="button"
                  onClick={() => {
                    prefs.patchPrefs(sp.patch);
                    toast.success(ru ? `Применён профиль «${sp.nameRu}»` : `Applied "${sp.nameEn}"`);
                  }}
                  className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--surface)] px-3 py-1 font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)]"
                >
                  {ru ? "Применить" : "Apply"}
                </button>
              </div>
            </div>
          ))}
        </div>
      </div>

      {/* Save Custom Preset */}
      <div className="space-y-3 border-t border-[var(--border)] pt-4">
        <div className="text-xs font-medium text-[var(--muted)]">
          {ru ? "Мои сохранённые профили" : "My Saved Presets"}
        </div>
        <div className="flex flex-wrap gap-2">
          <input
            aria-label={ru ? "Название сохранённого профиля" : "Custom preset name"}
            value={presetName}
            onChange={(e) => setPresetName(e.target.value)}
            placeholder={ru ? "Название своего профиля..." : "Custom preset name..."}
            className="min-w-0 flex-1 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs"
          />
          <button
            type="button"
            disabled={!presetName.trim()}
            onClick={handleSavePreset}
            className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl bg-[var(--accent)] px-3.5 py-2 text-xs font-medium text-[var(--on-accent)] disabled:opacity-45"
          >
            <Plus className="h-3.5 w-3.5" />
            <span>{ru ? "Сохранить текущее окружение" : "Save current setup"}</span>
          </button>
        </div>

        {prefs.savedPresets.length > 0 && (
          <div className="space-y-2">
            {prefs.savedPresets.map((pr) => (
              <div
                key={pr.id}
                className="flex items-center justify-between rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-xs"
              >
                <span className="font-medium text-[var(--text)]">{pr.name}</span>
                <div className="flex items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      prefs.patchPrefs(pr.data);
                      toast.success(ru ? `Применён пресет «${pr.name}»` : `Applied "${pr.name}"`);
                    }}
                    className="cursor-pointer rounded-lg border border-[var(--accent-border)] bg-[var(--surface)] px-2.5 py-1 text-[var(--accent)]"
                  >
                    {ru ? "Применить" : "Apply"}
                  </button>
                  <button
                    type="button"
                    aria-label={ru ? `Удалить пресет ${pr.name}` : `Delete preset ${pr.name}`}
                    onClick={() =>
                      prefs.setPref(
                        "savedPresets",
                        prefs.savedPresets.filter((x) => x.id !== pr.id),
                      )
                    }
                    className="inline-flex min-h-6 min-w-6 cursor-pointer items-center justify-center rounded p-1 text-[var(--muted)] hover:text-[var(--danger)]"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-2 border-t border-[var(--border)] pt-4 text-xs">
        <button
          type="button"
          onClick={handleExportProfile}
          className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-[var(--text)]"
        >
          <Download className="h-3.5 w-3.5" />
          <span>{ru ? "Экспорт профиля (.json)" : "Export profile (.json)"}</span>
        </button>
        <label className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] px-3 py-2 text-[var(--text)] focus-within:ring-2 focus-within:ring-[var(--accent)]">
          <Upload className="h-3.5 w-3.5" />
          <span>{ru ? "Импорт (.json)" : "Import (.json)"}</span>
          <input
            type="file"
            accept="application/json,.json"
            className="sr-only"
            onChange={(e) => {
              handleImportProfile(e.target.files?.[0]);
              e.currentTarget.value = "";
            }}
          />
        </label>
        <button
          type="button"
          onClick={() => {
            prefs.resetAppearance();
            toast.info(ru ? "Оформление сброшено на стандартное" : "Appearance reset to defaults");
          }}
          className="ml-auto inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-[var(--border)] px-3 py-2 text-[var(--danger)]"
        >
          <RotateCcw className="h-3.5 w-3.5" />
          <span>{ru ? "Сброс внешнего вида" : "Reset appearance"}</span>
        </button>
      </div>
    </div>
  );
}
