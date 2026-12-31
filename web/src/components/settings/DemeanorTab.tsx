"use client";

import React, { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { useShallow } from "zustand/react/shallow";
import { api } from "@/lib/api";
import { toneLabel } from "@/lib/i18n";
import type { AccountPromptProfile, ModelCard, PromptCatalogResponse, TonePreset } from "@/lib/types";
import { usePrefsStore } from "@/store/prefs";

interface DemeanorTabProps {
  models: ModelCard[];
  isAdmin: boolean;
}

export function DemeanorTab({ models, isAdmin }: DemeanorTabProps) {
  const prefs = usePrefsStore(
    useShallow((s) => ({
      lang: s.lang,
      accountProfile: s.accountProfile,
      modelPrompts: s.modelPrompts,
      aboutUser: s.aboutUser,
      defaultTone: s.defaultTone,
      traits: s.traits,
      customTone: s.customTone,
      memoryEnabled: s.memoryEnabled,
      autoExtractMemory: s.autoExtractMemory,
      setPref: s.setPref,
    })),
  );
  const ru = prefs.lang !== "en";

  const [promptCatalog, setPromptCatalog] = useState<PromptCatalogResponse | null>(null);
  const [promptModelId, setPromptModelId] = useState("qwen4-35b-a3b");
  const [promptSaveBusy, setPromptSaveBusy] = useState(false);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
    };
  }, []);

  const loadPromptsCatalog = useCallback(async () => {
    try {
      const res = await api.getPromptsCatalog();
      if (!mountedRef.current) return;
      setPromptCatalog(res);
    } catch {
      // ignore offline races
    }
  }, []);

  useEffect(() => {
    void loadPromptsCatalog();
  }, [loadPromptsCatalog]);

  useEffect(() => {
    const selectable = models.filter((m) => m.id.startsWith("api:") || m.backend !== "external");
    if (selectable.length > 0 && !selectable.some((m) => m.id === promptModelId)) {
      setPromptModelId(selectable[0].id);
    }
  }, [models, promptModelId]);

  return (
    <div className="space-y-5">
      {/* Account & Per-Model System Prompts (T-6.6) */}
      <div className="space-y-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <div>
          <div className="text-xs font-semibold text-[var(--text)]">
            {ru ? "Профиль системного промпта аккаунта" : "Account System Prompt Profile"}
          </div>
          <p className="mt-0.5 text-[11px] text-[var(--muted)]">
            {ru
              ? "Аккаунты team/member автоматически получают бизнес-профиль HARD-PRO Studio без технических правил репозитория."
              : "team/member accounts automatically receive the HARD-PRO Studio business profile."}
          </p>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
          {([
            { id: "auto", title: ru ? "Авто (по роли)" : "Auto (by role)", desc: ru ? "team/member: Команда · admin: Инженер" : "team/member: Team · admin: Engineering" },
            { id: "team", title: ru ? "Команда (team)" : "Team", desc: ru ? "Документы, 1С, дизайн, медиа, чистый русский" : "Docs, 1C, design, media" },
            { id: "engineering", title: ru ? "Инженерный" : "Engineering", desc: ru ? "Код, сервер, тесты, AGENTS.md" : "Code, ops, tests, AGENTS.md" },
          ] as { id: AccountPromptProfile; title: string; desc: string }[]).map((ap) => (
            <button
              key={ap.id}
              type="button"
              onClick={() => prefs.setPref("accountProfile", ap.id)}
              className={`cursor-pointer rounded-xl border p-2.5 text-left ${
                prefs.accountProfile === ap.id
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--text)]"
                  : "border-[var(--border)] bg-[var(--surface)] text-[var(--text-2)]"
              }`}
            >
              <div className="text-xs font-semibold">{ap.title}</div>
              <div className="mt-0.5 text-[10px] opacity-80">{ap.desc}</div>
            </button>
          ))}
        </div>

        <div className="space-y-2 border-t border-[var(--border)] pt-3">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label htmlFor="settings-model-prompt-select" className="text-xs font-semibold text-[var(--text)]">
              {ru ? "Системный промпт под модель" : "Per-Model System Prompt"}
            </label>
            <select
              id="settings-model-prompt-select"
              value={promptModelId}
              onChange={(e) => setPromptModelId(e.target.value)}
              className="rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-xs text-[var(--text)]"
            >
              {models
                .filter((m) => !(m.backend === "external" && (m.context?.max ?? 0) === 0))
                .map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label || m.id}
                  </option>
                ))}
            </select>
          </div>
          {promptCatalog?.resolved?.[promptModelId] && (
            <div className="rounded-lg border border-[var(--border)] bg-[var(--surface)] p-2 text-[11px] text-[var(--text-2)]">
              <span className="font-mono font-semibold text-[var(--accent)]">
                [{promptCatalog.resolved[promptModelId].adapter_key}]
              </span>{" "}
              {promptCatalog.resolved[promptModelId].builtin_prompt}
            </div>
          )}
          <textarea
            aria-label={ru ? "Дополнительный системный промпт для выбранной модели" : "Custom prompt for selected model"}
            rows={3}
            value={prefs.modelPrompts[promptModelId] || ""}
            onChange={(e) =>
              prefs.setPref("modelPrompts", {
                ...prefs.modelPrompts,
                [promptModelId]: e.target.value,
              })
            }
            placeholder={
              ru
                ? "Дополнительные инструкции именно для этой модели (стиль, формат вывода, ограничения)..."
                : "Extra instructions specifically for this model..."
            }
            className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent)]"
          />
          <div className="flex flex-wrap items-center gap-2">
            {(prefs.modelPrompts[promptModelId] || "").trim() && (
              <button
                type="button"
                onClick={() => {
                  const next = { ...prefs.modelPrompts };
                  delete next[promptModelId];
                  prefs.setPref("modelPrompts", next);
                }}
                className="cursor-pointer rounded-lg border border-[var(--border)] bg-[var(--surface)] px-2.5 py-1 text-[11px] text-[var(--text-2)] hover:border-[var(--accent)]"
              >
                {ru ? "Очистить для модели" : "Clear model override"}
              </button>
            )}
            {isAdmin && (
              <button
                type="button"
                disabled={promptSaveBusy}
                onClick={async () => {
                  setPromptSaveBusy(true);
                  try {
                    const nextSrv = {
                      ...(promptCatalog?.server_defaults?.model_prompts || {}),
                      ...prefs.modelPrompts,
                    };
                    await api.savePromptDefaults({ model_prompts: nextSrv });
                    await loadPromptsCatalog();
                    toast.success(ru ? "Серверные промпты моделей сохранены (вкл. team)" : "Server model prompts saved");
                  } catch (e) {
                    toast.error(e instanceof Error ? e.message : String(e));
                  } finally {
                    setPromptSaveBusy(false);
                  }
                }}
                className="cursor-pointer rounded-lg border border-[var(--accent)]/50 bg-[var(--accent-soft)] px-2.5 py-1 text-[11px] font-medium text-[var(--accent)] hover:bg-[var(--accent)] hover:text-[var(--on-accent)] disabled:opacity-50"
              >
                {ru ? "Сохранить как серверный дефолт (вкл. team)" : "Save as server default"}
              </button>
            )}
          </div>
        </div>
      </div>

      <div className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-4">
        <label htmlFor="settings-about-user" className="block text-xs font-medium text-[var(--muted)]">
          {ru ? "О вас, компании и вашей роли (Custom Instructions)" : "About You & Your Role"}
        </label>
        <p className="text-[11px] text-[var(--muted)]">
          {ru
            ? "Miyori учитывает этот контекст во всех ваших сессиях (должность, конфигурации 1С, серверы, предпочитаемый стек)."
            : "Miyori keeps this context in system prompt across sessions (role, 1C setup, preferred stack)."}
        </p>
        <textarea
          id="settings-about-user"
          rows={3}
          value={prefs.aboutUser}
          onChange={(e) => prefs.setPref("aboutUser", e.target.value)}
          placeholder={
            ru
              ? "Например: Архитектор 1С и DevOps. Работаю с 1С УТ 11.5, Postgres 16 и Linux сервером hardpro-llm..."
              : "E.g., Senior Python & 1C architect working with FastAPI and Next.js..."
          }
          className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
        />
      </div>

      <div>
        <div className="mb-2 block text-xs font-medium text-[var(--muted)]">
          {ru ? "Настроение и манера общения агента" : "Conversational Demeanor"}
        </div>
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-3">
          {(["balanced", "warm", "concise", "formal", "mentor", "witty", "technical", "business_1c", "creative"] as TonePreset[]).map((toneId) => (
            <button
              key={toneId}
              type="button"
              onClick={() => prefs.setPref("defaultTone", toneId)}
              className={`cursor-pointer rounded-xl border px-3 py-2 text-left text-xs font-medium ${
                prefs.defaultTone === toneId
                  ? "border-[var(--accent)] bg-[var(--accent-soft)] text-[var(--accent)]"
                  : "border-[var(--border)] bg-[var(--surface-2)] text-[var(--text-2)] hover:border-[var(--accent)]"
              }`}
            >
              {toneLabel(toneId, prefs.lang)}
            </button>
          ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
          <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Теплота общения" : "Warmth"}</div>
          <div className="grid grid-cols-3 gap-1">
            {([
              { v: "restrained", l: ru ? "Сдержанно" : "Restrained" },
              { v: "default", l: ru ? "Обычно" : "Default" },
              { v: "warm", l: ru ? "Тепло" : "Warm" },
            ] as const).map((opt) => (
              <button
                key={opt.v}
                type="button"
                onClick={() => prefs.setPref("traits", { ...prefs.traits, warmth: opt.v })}
                className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                  prefs.traits.warmth === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                }`}
              >
                {opt.l}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
          <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Краткость ответов" : "Brevity"}</div>
          <div className="grid grid-cols-3 gap-1">
            {([
              { v: "short", l: ru ? "Кратко" : "Concise" },
              { v: "balanced", l: ru ? "Баланс" : "Balanced" },
              { v: "detailed", l: ru ? "Подробно" : "Detailed" },
            ] as const).map((opt) => (
              <button
                key={opt.v}
                type="button"
                onClick={() => prefs.setPref("traits", { ...prefs.traits, brevity: opt.v })}
                className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                  prefs.traits.brevity === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                }`}
              >
                {opt.l}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
          <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Структура и списки" : "Structure"}</div>
          <div className="grid grid-cols-3 gap-1">
            {([
              { v: "prose", l: ru ? "Абзацами" : "Prose" },
              { v: "balanced", l: ru ? "Смешанная" : "Balanced" },
              { v: "lists", l: ru ? "Списками" : "Lists" },
            ] as const).map((opt) => (
              <button
                key={opt.v}
                type="button"
                onClick={() => prefs.setPref("traits", { ...prefs.traits, structure: opt.v })}
                className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                  prefs.traits.structure === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                }`}
              >
                {opt.l}
              </button>
            ))}
          </div>
        </div>

        <div className="rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3">
          <div className="mb-1.5 text-xs font-medium text-[var(--text-2)]">{ru ? "Эмодзи в ответах" : "Emoji usage"}</div>
          <div className="grid grid-cols-3 gap-1">
            {([
              { v: "none", l: ru ? "Выкл" : "Off" },
              { v: "rare", l: ru ? "Редко" : "Rare" },
              { v: "moderate", l: ru ? "Уместно" : "Moderate" },
            ] as const).map((opt) => (
              <button
                key={opt.v}
                type="button"
                onClick={() => prefs.setPref("traits", { ...prefs.traits, emoji: opt.v })}
                className={`cursor-pointer rounded-lg py-1.5 text-xs ${
                  prefs.traits.emoji === opt.v ? "bg-[var(--accent)] text-[var(--on-accent)]" : "bg-[var(--surface)] text-[var(--text-2)]"
                }`}
              >
                {opt.l}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div>
        <label htmlFor="settings-custom-tone" className="mb-1 block text-xs font-medium text-[var(--text-2)]">
          {ru ? "Как Miyori должна отвечать (свободные инструкции)" : "Custom Response Instructions"}
        </label>
        <textarea
          id="settings-custom-tone"
          rows={3}
          value={prefs.customTone}
          onChange={(e) => prefs.setPref("customTone", e.target.value)}
          placeholder={ru ? "Например: Всегда обращайся на «Вы», сначала пиши вывод и команды, затем детали..." : "How should Miyori format & frame answers..."}
          className="w-full rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-2.5 text-xs text-[var(--text)] focus:border-[var(--accent)] focus-visible:ring-2 focus-visible:ring-[var(--accent)] focus:outline-none"
        />
      </div>

      <div className="space-y-2 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3.5 text-xs">
        <div className="font-semibold text-[var(--text)]">{ru ? "Память аккаунта" : "Account Memory"}</div>
        <label className="flex cursor-pointer items-center justify-between gap-2">
          <span>{ru ? "Использовать сохранённые факты Памяти в новых ответах" : "Reference saved Memory facts in responses"}</span>
          <input type="checkbox" checked={prefs.memoryEnabled} onChange={(e) => prefs.setPref("memoryEnabled", e.target.checked)} className="accent-[var(--accent)]" />
        </label>
        <label className="flex cursor-pointer items-center justify-between gap-2">
          <span>{ru ? "Автоматически сохранять ключевые факты при /compact сжатии" : "Auto-extract durable facts during compaction"}</span>
          <input type="checkbox" checked={prefs.autoExtractMemory} onChange={(e) => prefs.setPref("autoExtractMemory", e.target.checked)} className="accent-[var(--accent)]" />
        </label>
      </div>
    </div>
  );
}
